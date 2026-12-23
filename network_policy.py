"""Shared, fail-closed Reel network policy and process-bound runtime snapshots.

Saved peers are individual, canonical mesh VPN IPv4 hosts. The legacy scalar is
read only when the array is absent; migration is performed by the Windows tools.
"""
import ctypes
import datetime
import ipaddress
import json
import os
import pathlib
import re
import time


MESH_RANGE = ipaddress.IPv4Network('100.64.0.0/10')
LAN_CIDRS = ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')
_IMPORTED_UNIX = time.time()


def validate_peer_mesh_ips(values):
    if type(values) is not list:
        raise ValueError('PeerMeshIps must be a JSON array of exact mesh VPN IPv4 addresses')
    peers = []
    for value in values:
        if type(value) is not str:
            raise ValueError('Every mesh VPN peer must be an exact IPv4 address string')
        try:
            address = ipaddress.IPv4Address(value)
        except ipaddress.AddressValueError as exc:
            raise ValueError('Every mesh VPN peer must be an exact canonical IPv4 address, without a subnet') from exc
        if str(address) != value or address not in MESH_RANGE:
            raise ValueError('Every mesh VPN peer must be a canonical IPv4 address in 100.64.0.0/10')
        if value not in peers:
            peers.append(value)
    return peers


def validate_network_config(config):
    if type(config) is not dict:
        raise ValueError('Reel network configuration must be a JSON object')
    port = config.get('Port')
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError('Invalid Reel port: use an integer from 1024 through 65535')
    lan = config.get('AllowLan', False)
    if type(lan) is not bool:
        raise ValueError('AllowLan must be a boolean')
    if 'PeerMeshIps' in config:
        peers = validate_peer_mesh_ips(config['PeerMeshIps'])
    else:
        legacy = config.get('PeerMeshIp', '')
        peers = validate_peer_mesh_ips([] if legacy == '' else [legacy])
    bind = config.get('BindAddress')
    expected = '0.0.0.0' if peers else '127.0.0.1'
    if bind != expected:
        raise ValueError('BindAddress must be %s for the saved peer list' % expected)
    if lan and not peers:
        raise ValueError('LAN access requires at least one saved mesh VPN peer')
    return dict(Port=port, BindAddress=bind, PeerMeshIps=peers, AllowLan=lan)


def read_network_config(path):
    return validate_network_config(json.loads(pathlib.Path(path).read_text(encoding='utf-8-sig')))


def _network_lock_held(path):
    """Check the PowerShell FileShare.None lock without creating a lock file."""
    if os.name != 'nt':
        raise OSError('Pending Windows network transactions cannot be verified on this platform')
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    # Request read access only (the service may not have install-directory write
    # access). Sharing everything avoids mistaking an ordinary shared reader for
    # an exclusive transaction; FileShare.None still rejects this read probe.
    handle = kernel.CreateFileW(str(path), 0x80000000, 7, None, 3, 0x80, None)
    if handle != ctypes.c_void_p(-1).value:
        kernel.CloseHandle(handle)
        return False
    error = ctypes.get_last_error()
    if error == 32:  # ERROR_SHARING_VIOLATION, not ACCESS_DENIED or other errors.
        return True
    if error in (2, 3):
        return False
    raise OSError(error, 'Cannot verify the exclusive network transaction lock')


def assert_network_start_allowed(config_path):
    """Block crash/reboot startup unless the live transaction is starting Reel.

    The marker names a unique, never-reused lease file held FileShare.None by
    its transaction. Crashes and reboots release that lease. Another transaction
    uses a new filename, so it cannot revive this marker. This works across the
    restricted service account without inspecting an elevated process. There
    is intentionally no environment or CLI bypass.
    """
    install = pathlib.Path(config_path).resolve().parent
    marker_path = install / '.reel-network.pending.json'
    try:
        marker_path.lstat()
    except FileNotFoundError:
        return
    try:
        marker = json.loads(marker_path.read_text(encoding='utf-8-sig'))
        if type(marker) is not dict or marker.get('Phase') not in ('Starting', 'Restoring'):
            raise ValueError('The pending network operation is not in a startup phase')
        lease = marker.get('StartupLeaseFile')
        if type(lease) is not str or re.fullmatch(r'\.reel-network\.start-[0-9a-f]{32}\.lock', lease) is None:
            raise ValueError('The pending network operation has no valid unique startup lease')
        if not _network_lock_held(install / lease):
            raise ValueError('The pending network operation no longer holds its unique startup lease')
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError('Reel startup blocked by an incomplete network operation. '
                         'Recover the pending operation before starting Reel.') from exc


def allowed_networks(peers, allow_lan=False):
    if type(allow_lan) is not bool:
        raise ValueError('AllowLan must be a boolean')
    hosts = validate_peer_mesh_ips(list(peers))
    if allow_lan and not hosts:
        raise ValueError('LAN access requires at least one saved mesh VPN peer')
    return [ipaddress.ip_network(value) for value in
            ('127.0.0.0/8', '::1/128', *hosts, *(LAN_CIDRS if allow_lan else ()))]


def process_started_unix():
    """Use Windows' actual process creation time, not the time policy was read."""
    if os.name == 'nt':
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetCurrentProcess.argtypes = []
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        kernel.GetProcessTimes.restype = wintypes.BOOL
        created, exited, system, user = (wintypes.FILETIME() for _ in range(4))
        if not kernel.GetProcessTimes(kernel.GetCurrentProcess(), ctypes.byref(created),
                                      ctypes.byref(exited), ctypes.byref(system), ctypes.byref(user)):
            raise OSError(ctypes.get_last_error(), 'Cannot identify the Reel process creation time')
        return ((created.dwHighDateTime << 32) | created.dwLowDateTime) / 10000000 - 11644473600
    # Linux is supported for offline tests/development. Windows above is the
    # production identity checked against Get-Process.StartTime by PowerShell.
    try:
        stat = pathlib.Path('/proc/self/stat').read_text().rsplit(')', 1)[1].split()
        boot = next(line.split()[1] for line in pathlib.Path('/proc/stat').read_text().splitlines()
                    if line.startswith('btime '))
        return int(boot) + int(stat[19]) / os.sysconf('SC_CLK_TCK')
    except (OSError, ValueError, StopIteration, IndexError, AttributeError):
        return _IMPORTED_UNIX


def runtime_snapshot(network, mode):
    snapshot = validate_network_config(network)
    started = process_started_unix()
    snapshot.update(Pid=os.getpid(), StartedUnix=started,
                    Started=datetime.datetime.fromtimestamp(started, datetime.timezone.utc).isoformat(), Mode=mode)
    return snapshot


def write_runtime(path, snapshot):
    path = pathlib.Path(path)
    temporary = path.with_name(path.name + '.%s.tmp' % os.getpid())
    try:
        temporary.write_text(json.dumps(snapshot, indent=2), encoding='utf-8')
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def remove_runtime(path, snapshot):
    """Never remove the status file belonging to a replacement server."""
    path = pathlib.Path(path)
    try:
        current = json.loads(path.read_text(encoding='utf-8'))
        if current.get('Pid') == snapshot['Pid'] and current.get('StartedUnix') == snapshot['StartedUnix']:
            path.unlink(missing_ok=True)
    except (OSError, ValueError, AttributeError):
        pass
