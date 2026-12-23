"""Open Reel on a household TV that is switched on but showing another app.

Casting stays an inbox (casting.py): the TV's own Reel app, signed in on that
TV, fetches the title itself. This module only brings that app to the front so
it can collect a waiting cast. It contacts one TV at a time, at the private LAN
address the TV's own Reel receiver last connected from, on the TV platform's
fixed local control port:

- Roku: External Control Protocol over HTTP on 8060; opens the sideloaded
  ("dev") Reel channel. Nothing to pair.
- LG webOS: SSAP over a TLS WebSocket on 3001 (3000 as a fallback). The TV asks
  once, on screen, to allow the connection; the key it returns is kept.
- Google TV: Android TV Remote protocol v2 over TLS, 6467 to pair once with the
  code the TV shows and 6466 to open Reel for Google TV by its link.

Nothing about the catalogue, media or Reel accounts is sent to a TV.
Standard library only: the installed server runs on the embedded Python.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import http.client
import ipaddress
import json
import math
import os
import pathlib
import re
import secrets
import socket
import ssl
import threading
import time

LAN_NETWORKS = tuple(ipaddress.IPv4Network(value) for value in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))


def lan_address(value):
    """The canonical private IPv4 address in value, or None. Only these are ever contacted."""
    if not isinstance(value, str) or not 7 <= len(value) <= 15:
        return None
    try:
        address = ipaddress.IPv4Address(value)
    except ValueError:
        return None
    if str(address) != value or not any(address in network for network in LAN_NETWORKS):
        return None
    return value


class LaunchError(Exception):
    """A failure whose message is shown to the person casting."""


class NeedsPairing(LaunchError):
    pass


def _tls_context(cert=None, key=None):
    # TVs present self-signed certificates; the address itself is what is trusted.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with contextlib.suppress(ssl.SSLError):
        context.set_ciphers('DEFAULT:@SECLEVEL=1')
    if cert:
        context.load_cert_chain(cert, key)
    return context


def reachable(address, port, timeout):
    try:
        with socket.create_connection((address, port), timeout):
            return True
    except OSError:
        return False


# ---------------------------------------------------------------- Roku (ECP)

class Roku:
    port = 8060
    channel = 'dev'  # A sideloaded developer channel is always launched as "dev".

    def state(self, address, timeout=2.0):
        connection = http.client.HTTPConnection(address, self.port, timeout=timeout)
        try:
            connection.request('GET', '/query/device-info')
            response = connection.getresponse()
            body = response.read(256 * 1024)
        except (OSError, http.client.HTTPException):
            return 'unreachable'
        finally:
            connection.close()
        if response.status != 200:
            return 'unreachable'
        match = re.search(rb'<power-mode>([A-Za-z]{1,40})</power-mode>', body)
        # Streaming players report no screen state; Roku TVs report DisplayOff while in standby.
        return 'on' if not match or match.group(1) == b'PowerOn' else 'off'

    def launch(self, address, timeout=8.0):
        connection = http.client.HTTPConnection(address, self.port, timeout=timeout)
        try:
            connection.request('POST', '/launch/' + self.channel, body=b'')
            response = connection.getresponse()
            response.read(65536)
        except (OSError, http.client.HTTPException):
            raise LaunchError('The Roku stopped responding. Check that it is on, then try again.') from None
        finally:
            connection.close()
        if response.status in (401, 403):
            raise LaunchError('The Roku refused to open Reel. On the Roku, open Settings > System > Advanced system '
                              'settings > Control by mobile apps, and set Network access to Default or Enabled.')
        if response.status == 404:
            raise LaunchError('Reel is not installed on this Roku. Reinstall the Reel channel, then try again.')
        if not 200 <= response.status < 300:
            raise LaunchError('The Roku did not open Reel.')


# ------------------------------------------------------------- LG webOS (SSAP)

_WEBSOCKET_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'


class _WebSocket:
    """A minimal client: text messages only, no extensions, at most 1 MiB per message."""
    MAX = 1 << 20

    def __init__(self, sock, buffered):
        self.sock, self.buffer = sock, buffered

    @classmethod
    def connect(cls, address, port, secure, timeout):
        raw = socket.create_connection((address, port), timeout)
        try:
            sock = _tls_context().wrap_socket(raw) if secure else raw
            key = base64.b64encode(os.urandom(16)).decode()
            sock.sendall(('GET / HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                          'Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n' % (address, port, key)).encode())
            head = b''
            while b'\r\n\r\n' not in head:
                chunk = sock.recv(4096)
                if not chunk or len(head) > 16384:
                    raise ConnectionError('The TV closed the connection.')
                head += chunk
            head, rest = head.split(b'\r\n\r\n', 1)
            lines = head.decode('latin-1').split('\r\n')
            headers = {name.strip().lower(): value.strip() for name, _, value in (line.partition(':') for line in lines[1:])}
            accept = base64.b64encode(hashlib.sha1((key + _WEBSOCKET_GUID).encode()).digest()).decode()
            if lines[0].split(' ')[1:2] != ['101'] or headers.get('sec-websocket-accept') != accept:
                raise ConnectionError('The TV refused the connection.')
            return cls(sock, rest)
        except BaseException:
            raw.close()
            raise

    def _read(self, size):
        while len(self.buffer) < size:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError('The TV closed the connection.')
            self.buffer += chunk
        data, self.buffer = self.buffer[:size], self.buffer[size:]
        return data

    def _frame(self, opcode, payload):
        mask, size = os.urandom(4), len(payload)
        head = bytes([0x80 | opcode])
        if size < 126:
            head += bytes([0x80 | size])
        elif size < 65536:
            head += bytes([0x80 | 126]) + size.to_bytes(2, 'big')
        else:
            head += bytes([0x80 | 127]) + size.to_bytes(8, 'big')
        self.sock.sendall(head + mask + bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload)))

    def send(self, value):
        self._frame(1, json.dumps(value).encode())

    def receive(self, deadline):
        message = b''
        while True:
            self.sock.settimeout(max(0.05, deadline - time.monotonic()))
            first, second = self._read(2)
            opcode, size = first & 0x0F, second & 0x7F
            if size == 126:
                size = int.from_bytes(self._read(2), 'big')
            elif size == 127:
                size = int.from_bytes(self._read(8), 'big')
            if size > self.MAX or len(message) + size > self.MAX:
                raise ConnectionError('The TV sent an oversized message.')
            mask = self._read(4) if second & 0x80 else None
            payload = self._read(size)
            if mask:
                payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
            if opcode == 9:
                self._frame(10, payload)
            elif opcode == 8:
                raise ConnectionError('The TV closed the connection.')
            elif opcode in (0, 1, 2):
                message += payload
                if first & 0x80:
                    value = json.loads(message)
                    if not isinstance(value, dict):
                        raise ValueError('Unexpected message from the TV.')
                    return value

    def close(self):
        with contextlib.suppress(OSError):
            self._frame(8, b'\x03\xe8')
        with contextlib.suppress(OSError):
            self.sock.close()


class LG:
    ports = ((3001, True), (3000, False))
    app_id = 'com.reelmedia.tv'
    prompt_seconds = 60
    # Use the TV's prompt flow. Each TV issues its own client key after approval.
    # Only what Reel uses: open an app and read whether the screen is on.
    PERMISSIONS = ['LAUNCH', 'READ_POWER_STATE', 'READ_APP_STATUS', 'READ_RUNNING_APPS']
    AWAKE = ('Active', 'Screen Saver')

    def state(self, address, timeout=1.5):
        # Only a connection is attempted here: an SSAP registration could put a prompt on screen.
        for port, _ in self.ports:
            try:
                with socket.create_connection((address, port), timeout):
                    return 'on'
            except ConnectionRefusedError:
                continue  # Answering, but not on this port.
            except OSError:
                break  # Silent: off or away; do not wait again.
        return 'unreachable'

    def _connect(self, address):
        failure = None
        for port, secure in self.ports:
            try:
                return _WebSocket.connect(address, port, secure, 6)
            except TimeoutError as error:
                failure = error
                break  # Silent: off or away; do not wait again on the other port.
            except (OSError, ValueError) as error:
                failure = error
        raise LaunchError('The LG TV is not answering. Check that it is on, then try again.') from failure

    def _reply(self, socket_, ident, seconds, kind=None):
        deadline = time.monotonic() + seconds
        while True:
            message = socket_.receive(deadline)
            if message.get('id') == ident or kind and message.get('type') == kind:
                return message

    def _register(self, socket_, key, on_prompt):
        socket_.send({'id': 'hello', 'type': 'hello', 'payload': {}})
        with contextlib.suppress(TimeoutError):
            self._reply(socket_, 'hello', 5, 'hello')  # Some firmware does not answer.
        # Newer firmware expects this before registration; an unregistered refusal is expected.
        socket_.send({'id': 'info', 'type': 'request', 'uri': 'ssap://system/getSystemInfo', 'payload': {}})
        self._reply(socket_, 'info', 10)
        manifest = {'manifestVersion': 1, 'appVersion': '1.1', 'permissions': self.PERMISSIONS}
        payload = {'forcePairing': False, 'pairingType': 'PROMPT', 'manifest': manifest}
        if key:
            payload['client-key'] = key
        socket_.send({'type': 'register', 'id': 'register', 'payload': payload})
        reply = self._reply(socket_, 'register', 10)
        if reply.get('type') == 'response' and (reply.get('payload') or {}).get('pairingType') == 'PROMPT':
            on_prompt()
            try:
                reply = self._reply(socket_, 'register', self.prompt_seconds)
            except TimeoutError:
                raise LaunchError('The connection was not allowed on the LG TV in time. Cast again, then choose '
                                  'Allow on the TV with its remote.') from None
        if reply.get('type') != 'registered':
            raise LaunchError('The LG TV did not allow Reel to connect. Cast again, then choose Allow on the TV.')
        new_key = (reply.get('payload') or {}).get('client-key')
        return new_key if isinstance(new_key, str) and 1 <= len(new_key) <= 256 else key

    def _request(self, socket_, uri, payload, ident):
        socket_.send({'id': ident, 'type': 'request', 'uri': uri, 'payload': payload})
        reply = self._reply(socket_, ident, 15)
        result = reply.get('payload') if isinstance(reply.get('payload'), dict) else {}
        return reply.get('type') == 'response' and result.get('returnValue') is not False, result

    def launch(self, address, key, on_prompt):
        """Open Reel; return the TV's client key (new after the first, allowed connection)."""
        socket_ = self._connect(address)
        try:
            key = self._register(socket_, key, on_prompt)
            known, power = self._request(socket_, 'ssap://com.webos.service.tvpower/power/getPowerState', {}, 'power')
            if known and isinstance(power.get('state'), str) and power['state'] not in self.AWAKE:
                raise LaunchError('The LG TV is off or its screen is off. Turn it on, then try again.')
            launched, result = self._request(socket_, 'ssap://system.launcher/launch', {'id': self.app_id}, 'launch')
            if not launched:
                raise LaunchError('The LG TV could not open Reel. If Reel is missing from the TV, its Developer Mode '
                                  'session has expired and Reel needs to be installed again.')
            return key
        except (TimeoutError, ConnectionError, ValueError):
            raise LaunchError('The LG TV stopped responding while Reel was opening. Try again.') from None
        finally:
            socket_.close()


# ------------------------------------------- Google TV (Android TV Remote v2)

def _varint(value):
    out = bytearray()
    while True:
        byte, value = value & 0x7F, value >> 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _field(number, value):
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, int):
        return _varint(number << 3) + _varint(value)
    if isinstance(value, str):
        value = value.encode()
    return _varint(number << 3 | 2) + _varint(len(value)) + value


def _message(*fields):
    return b''.join(_field(number, value) for number, value in fields)


def _read_varint(data, index):
    value = shift = 0
    while True:
        if index >= len(data) or shift > 63:
            raise ValueError('Truncated message from the TV.')
        byte = data[index]
        index += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            return value, index


def _parse(data):
    """Decode one protobuf message into {field number: [int or bytes, ...]}."""
    fields, index = {}, 0
    while index < len(data):
        key, index = _read_varint(data, index)
        wire = key & 7
        if wire == 0:
            value, index = _read_varint(data, index)
        elif wire == 2:
            size, index = _read_varint(data, index)
            value = data[index:index + size]
            if len(value) != size:
                raise ValueError('Truncated message from the TV.')
            index += size
        elif wire in (1, 5):
            size = 8 if wire == 1 else 4
            value, index = data[index:index + size], index + size
        else:
            raise ValueError('Unsupported message from the TV.')
        fields.setdefault(key >> 3, []).append(value)
    return fields


def _first(fields, number, default=None):
    return fields.get(number, [default])[0]


class _Framed:
    """Varint length-prefixed protobuf messages over a TLS socket."""
    MAX = 65536

    def __init__(self, sock):
        self.sock = sock

    def send(self, payload):
        self.sock.sendall(_varint(len(payload)) + payload)

    def _exact(self, size):
        data = b''
        while len(data) < size:
            chunk = self.sock.recv(size - len(data))
            if not chunk:
                raise ConnectionError('The TV closed the connection.')
            data += chunk
        return data

    def receive(self, deadline):
        self.sock.settimeout(max(0.05, deadline - time.monotonic()))
        size = shift = 0
        while True:
            byte = self._exact(1)[0]
            size |= (byte & 0x7F) << shift
            shift += 7
            if not byte & 0x80:
                break
            if shift > 28:
                raise ValueError('Invalid message length from the TV.')
        if size > self.MAX:
            raise ValueError('Oversized message from the TV.')
        return _parse(self._exact(size))

    def close(self):
        with contextlib.suppress(OSError):
            self.sock.close()


# A self-signed client certificate, made with the standard library alone.

def _probable_prime(bits):
    small = [prime for prime in range(3, 2000, 2) if all(prime % factor for factor in range(3, int(prime ** .5) + 1, 2))]
    while True:
        candidate = secrets.randbits(bits) | (3 << bits - 2) | 1
        if any(candidate % prime == 0 for prime in small):
            continue
        odd, twos = candidate - 1, 0
        while not odd & 1:
            odd >>= 1
            twos += 1
        for _ in range(40):
            witness = pow(secrets.randbelow(candidate - 3) + 2, odd, candidate)
            if witness in (1, candidate - 1):
                continue
            for _ in range(twos - 1):
                witness = pow(witness, 2, candidate)
                if witness == candidate - 1:
                    break
            else:
                break
        else:
            return candidate


def _der(tag, body):
    size = len(body)
    length = bytes([size]) if size < 128 else bytes([0x80 | (size.bit_length() + 7) // 8]) + size.to_bytes((size.bit_length() + 7) // 8, 'big')
    return bytes([tag]) + length + body


def _der_int(value):
    return _der(0x02, value.to_bytes(value.bit_length() // 8 + 1, 'big'))


def _der_seq(*parts):
    return _der(0x30, b''.join(parts))


_RSA = bytes.fromhex('06092a864886f70d010101')
_SHA256_RSA = bytes.fromhex('06092a864886f70d01010b')
_SHA256 = bytes.fromhex('0609608648016503040201')
_COMMON_NAME = bytes.fromhex('0603550403')
_NULL = b'\x05\x00'


def _pem(label, der):
    text = base64.b64encode(der).decode()
    return ('-----BEGIN %s-----\n%s\n-----END %s-----\n' % (label, '\n'.join(text[i:i + 64] for i in range(0, len(text), 64)), label)).encode()


def make_identity(name='Reel', bits=2048, now=None):
    """Return (certificate PEM, PKCS#1 private key PEM) for a new RSA key."""
    exponent = 65537
    while True:
        p, q = _probable_prime(bits // 2), _probable_prime(bits // 2)
        if p != q and math.gcd(exponent, (p - 1) * (q - 1)) == 1 and (p * q).bit_length() == bits:
            break
    modulus = p * q
    private = pow(exponent, -1, (p - 1) * (q - 1))
    subject = _der_seq(_der(0x31, _der_seq(_COMMON_NAME, _der(0x0C, name.encode()))))
    start = time.gmtime((now or time.time()) - 86400)
    end = time.gmtime((now or time.time()) + 10 * 365 * 86400)
    when = lambda moment: _der(0x17, time.strftime('%y%m%d%H%M%SZ', moment).encode()) if moment.tm_year < 2050 else _der(0x18, time.strftime('%Y%m%d%H%M%SZ', moment).encode())
    public = _der_seq(_der_seq(_RSA, _NULL), _der(0x03, b'\x00' + _der_seq(_der_int(modulus), _der_int(exponent))))
    signature_algorithm = _der_seq(_SHA256_RSA, _NULL)
    body = _der_seq(_der(0xA0, _der_int(2)), _der_int(secrets.randbits(63) | 1), signature_algorithm, subject,
                    _der_seq(when(start), when(end)), subject, public)
    digest_info = _der_seq(_der_seq(_SHA256, _NULL), _der(0x04, hashlib.sha256(body).digest()))
    size = (modulus.bit_length() + 7) // 8
    padded = b'\x00\x01' + b'\xff' * (size - 3 - len(digest_info)) + b'\x00' + digest_info
    signature = pow(int.from_bytes(padded, 'big'), private, modulus).to_bytes(size, 'big')
    certificate = _der_seq(body, signature_algorithm, _der(0x03, b'\x00' + signature))
    key = _der_seq(_der_int(0), _der_int(modulus), _der_int(exponent), _der_int(private), _der_int(p), _der_int(q),
                   _der_int(private % (p - 1)), _der_int(private % (q - 1)), _der_int(pow(q, -1, p)))
    return _pem('CERTIFICATE', certificate), _pem('RSA PRIVATE KEY', key)


def _der_item(data, index):
    tag, size = data[index], data[index + 1]
    index += 2
    if size & 0x80:
        count = size & 0x7F
        if not 1 <= count <= 4:
            raise ValueError('Unsupported certificate.')
        size, index = int.from_bytes(data[index:index + count], 'big'), index + count
    if index + size > len(data):
        raise ValueError('Truncated certificate.')
    return tag, index, index + size


def rsa_public_numbers(certificate):
    """(modulus, exponent) of the RSA key in a DER certificate."""
    _, index, _ = _der_item(certificate, 0)            # Certificate
    _, index, _ = _der_item(certificate, index)        # TBSCertificate
    tag, _, end = _der_item(certificate, index)
    if tag == 0xA0:                                    # [0] version
        index = end
    for _ in range(5):                                 # serial, signature, issuer, validity, subject
        _, _, index = _der_item(certificate, index)
    _, index, _ = _der_item(certificate, index)        # SubjectPublicKeyInfo
    _, start, end = _der_item(certificate, index)      # AlgorithmIdentifier
    if certificate[start:start + len(_RSA)] != _RSA:
        raise ValueError('The TV does not use an RSA key.')
    _, start, end = _der_item(certificate, end)        # BIT STRING
    key = certificate[start + 1:end]
    _, index, _ = _der_item(key, 0)
    _, start, end = _der_item(key, index)
    modulus = int.from_bytes(key[start:end], 'big')
    _, start, end = _der_item(key, end)
    return modulus, int.from_bytes(key[start:end], 'big')


def _minimal(value):
    return value.to_bytes((value.bit_length() + 7) // 8, 'big')


def pairing_secret(client, server, code):
    """The 32-byte secret for a 6-hex-digit code, or None if the code cannot be right."""
    if not isinstance(code, str) or not re.fullmatch(r'[0-9A-Fa-f]{6}', code):
        return None
    digest = hashlib.sha256(b''.join(_minimal(value) for value in (*client, *server)) + bytes.fromhex(code[2:])).digest()
    return digest if digest[0] == int(code[:2], 16) else None


class GoogleTVPairing:
    """One pairing attempt: the TV shows a code until finish() succeeds or this closes."""

    def __init__(self, tv, address):
        self.tv, self.client = tv, rsa_public_numbers(ssl.PEM_cert_to_DER_cert(tv.certificate().decode()))
        try:
            raw = socket.create_connection((address, tv.pairing_port), 6)
        except OSError:
            raise LaunchError('The Google TV is not answering. Check that it is on, then try again.') from None
        try:
            sock = tv.context().wrap_socket(raw)
            self.server = rsa_public_numbers(sock.getpeercert(binary_form=True))
        except (OSError, ValueError):
            raw.close()
            raise LaunchError('The Google TV refused to pair. Try again.') from None
        self.channel = _Framed(sock)
        try:
            self._step(10, _message((1, 'atvremote'), (2, 'Reel')), 11)
            encoding = _message((1, 3), (2, 6))  # Hexadecimal, six symbols
            self._step(20, _message((1, encoding), (3, 1)), 20)
            self._step(30, _message((1, encoding), (2, 1)), 31)
        except BaseException:
            self.close()
            raise

    def _step(self, field, payload, expected):
        self.channel.send(_message((1, 2), (2, 200), (field, payload)))
        try:
            reply = self.channel.receive(time.monotonic() + 15)
        except (OSError, ValueError):
            raise LaunchError('The Google TV stopped responding while pairing. Try again.') from None
        if _first(reply, 2) != 200 or expected not in reply:
            raise LaunchError('The Google TV did not accept the pairing request. Try again.')

    def finish(self, code):
        """True once paired; False if the code does not match what the TV shows."""
        secret = pairing_secret(self.client, self.server, code.strip().upper() if isinstance(code, str) else code)
        if not secret:
            return False
        self._step(40, _message((1, secret)), 41)
        return True

    def close(self):
        if hasattr(self, 'channel'):
            self.channel.close()


class GoogleTV:
    remote_port = 6466
    pairing_port = 6467
    link = 'reeltv://open'  # Reel for Google TV 1.0.1 opens for this link.
    features = 1 | 2 | 32 | 64 | 512  # ping, key, power, volume, app link

    def __init__(self, folder):
        self.folder = pathlib.Path(folder)
        self.lock = threading.Lock()

    def _paths(self):
        return self.folder / 'client.pem', self.folder / 'client.key'

    def certificate(self):
        cert, key = self._paths()
        with self.lock:
            if not (cert.is_file() and key.is_file()):
                self.folder.mkdir(parents=True, exist_ok=True)
                pem, private = make_identity()
                for path, data in ((key, private), (cert, pem)):
                    temporary = path.with_suffix('.tmp')
                    temporary.write_bytes(data)
                    os.replace(temporary, path)
            return cert.read_bytes()

    def fingerprint(self):
        return hashlib.sha256(ssl.PEM_cert_to_DER_cert(self.certificate().decode())).hexdigest()

    def context(self):
        self.certificate()
        return _tls_context(*map(str, self._paths()))

    def pair(self, address):
        return GoogleTVPairing(self, address)

    def _remote(self, address, seconds):
        """Open the remote channel and return (channel, screen on?). NeedsPairing if the TV does not know Reel."""
        deadline = time.monotonic() + seconds
        try:
            raw = socket.create_connection((address, self.remote_port), min(seconds, 6))
        except OSError:
            raise LaunchError('The Google TV is not answering. Check that it is on, then try again.') from None
        try:
            channel = _Framed(self.context().wrap_socket(raw))
        except (OSError, ValueError):
            raw.close()
            raise NeedsPairing('Pair this Google TV with Reel.') from None
        try:
            while True:
                message = channel.receive(deadline)
                if 1 in message:
                    offered = _first(_parse(message[1][0]), 1, 0)
                    info = _message((3, 1), (4, '1'), (5, 'atvremote'), (6, '1.0.0'))
                    channel.send(_message((1, _message((1, self.features & offered), (2, info)))))
                elif 2 in message:
                    channel.send(_message((2, _message((1, self.features)))))
                elif 8 in message:
                    channel.send(_message((9, _message((1, _first(_parse(message[8][0]), 1, 0))))))
                elif 40 in message:
                    return channel, bool(_first(_parse(message[40][0]), 1, 0))
        except ssl.SSLError:
            channel.close()
            raise NeedsPairing('Pair this Google TV with Reel.') from None
        except ConnectionError:
            channel.close()
            # A TV that has not paired this certificate ends the session before configuring it.
            raise NeedsPairing('Pair this Google TV with Reel.') from None
        except (OSError, ValueError):
            channel.close()
            raise LaunchError('The Google TV stopped responding. Try again.') from None

    def state(self, address, paired, timeout=2.5):
        if not paired:
            return 'pair' if reachable(address, self.remote_port, timeout) else 'unreachable'
        try:
            channel, on = self._remote(address, timeout)
        except NeedsPairing:
            return 'pair'
        except LaunchError:
            return 'unreachable'
        channel.close()
        return 'on' if on else 'off'

    def launch(self, address):
        channel, on = self._remote(address, 8)
        try:
            if not on:
                raise LaunchError('The Google TV device is asleep. Turn the TV on, then try again.')
            channel.send(_message((90, _message((1, self.link)))))
            # Stay briefly so the TV acts on the link before the session closes.
            deadline = time.monotonic() + 1.0
            with contextlib.suppress(OSError, ValueError):
                while time.monotonic() < deadline:
                    message = channel.receive(deadline)
                    if 8 in message:
                        channel.send(_message((9, _message((1, _first(_parse(message[8][0]), 1, 0))))))
        finally:
            channel.close()


class TVControl:
    def __init__(self, folder):
        self.roku, self.lg, self.googletv = Roku(), LG(), GoogleTV(folder)
