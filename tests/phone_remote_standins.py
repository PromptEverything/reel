"""Stand-in Roku and LG webOS TVs for the phone remote's tests. No real TV is contacted.

Each speaks its platform's wire protocol as the phone sees it:
- Roku: External Control Protocol over HTTP (device-info, keypress, apps, launch), including the
  "Limited" mode in which Roku OS 14.1+ refuses buttons with 403.
- LG webOS: SSAP over a TLS WebSocket (3001) and optionally plain (3000): hello, the
  system-info request newer firmware wants first, registration with the on-screen Allow
  prompt (allowed, declined or left unanswered), the client key, requests, and the
  separate pointer-input socket that carries buttons as "type:button\\nname:X\\n\\n".
  Power as a real LG behaves: "off" first shuts down for a moment (still answering, and still
  saying "Active", as some firmware does) and ignores wake-ups meanwhile; then it is off: no
  connections, no SSDP answers. A wake-on-LAN packet for its Wi-Fi address (which a test
  forwards to /lg/wake, since a loopback test cannot broadcast to it) starts it again, unless
  "Turn on via Wi-Fi" is off.
- SSDP: answers M-SEARCH for roku:ecp, the LG second-screen service, and the LG's own device
  description (urn:lge:device:tv:1), which states its Wi-Fi and wired hardware addresses.

A control endpoint (HTTP, JSON) lets a test set modes and read what each TV was asked.
Run directly to serve on fixed ports for the emulator test:
    python tests/phone_remote_standins.py --host 127.0.0.1 --roku-port 8060 --lg-port 3001 --control-port 18098
"""
import argparse
import base64
import hashlib
import http.server
import json
import os
import pathlib
import socket
import ssl
import sys
import tempfile
import threading
import time

GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
ROOT = pathlib.Path(__file__).resolve().parents[1]


def self_signed(folder):
    """A throwaway certificate, as the TV presents: self-signed, not for any name the phone checks."""
    sys.path.insert(0, str(ROOT))
    import tv_control  # Standard-library certificate maker already used by Reel's server tests.
    cert, key = tv_control.make_identity('Stand-in LG webOS TV')
    paths = folder / 'lg.pem', folder / 'lg.key'
    paths[0].write_bytes(cert)
    paths[1].write_bytes(key)
    return [str(p) for p in paths]


class QuietServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


class Log:
    def __init__(self):
        self.lock = threading.Lock()
        self.events = []

    def add(self, kind, **data):
        with self.lock:
            self.events.append(dict(data, kind=kind, at=round(time.time(), 3)))

    def list(self):
        with self.lock:
            return list(self.events)

    def clear(self):
        with self.lock:
            self.events.clear()


# ------------------------------------------------------------------------ Roku

# Simulated app list with both exact and partial matches.
ROKU_APPS = {'12': 'Netflix', '837': 'YouTube', '291097': 'Disney Plus', '593099': 'Peacock TV', '31440': 'Paramount Plus',
             '151908': 'The Roku Channel', '606242': 'Kids & Family on The Roku Channel', 'dev': 'Reel'}

class Roku:
    def __init__(self, host, port, log):
        self.mode, self.power, self.log = 'default', 'PowerOn', log
        self.drop = 0  # The next this many requests get no answer: the connection is just closed, as a busy Roku may.
        self.mac = '02:00:00:00:00:11'
        self.apps = dict(ROKU_APPS)
        self.list_apps = True  # False: /query/apps refused, as a Roku might
        roku = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *args):
                pass

            def reply(self, status, body=b'', kind='text/xml; charset="utf-8"'):
                self.send_response(status)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def dropped(self):
                if roku.drop <= 0:
                    return False
                roku.drop -= 1
                roku.log.add('roku-dropped', path=self.path)
                self.close_connection = True
                return True

            def do_GET(self):
                if self.dropped():
                    return
                if self.path == '/query/apps':
                    roku.log.add('roku-apps')
                    if not roku.list_apps:
                        return self.reply(403, b'Not allowed.', 'text/plain')
                    rows = ''.join('\t<app id="%s" type="appl" version="1.0.0">%s</app>\n'
                                   % (i, n.replace('&', '&amp;')) for i, n in roku.apps.items())
                    body = ('<?xml version="1.0" encoding="UTF-8" ?>\n<apps>\n'
                            '\t<app id="tvinput.hdmi1" type="tvin" version="1.0.0">Netflix</app>\n%s</apps>\n' % rows).encode()
                    return self.reply(200, body)
                if self.path != '/query/device-info':
                    return self.reply(404)
                body = ('<?xml version="1.0" encoding="UTF-8" ?>\n<device-info>\n\t<model-name>TestModelA</model-name>\n'
                        '\t<is-tv>true</is-tv>\n\t<wifi-mac>%s</wifi-mac>\n\t<friendly-device-name>Stand-in Roku</friendly-device-name>\n'
                        '\t<friendly-model-name>Sample&#8226;Roku TV</friendly-model-name>\n\t<ecp-setting-mode>%s</ecp-setting-mode>\n'
                        '\t<power-mode>%s</power-mode>\n</device-info>\n' % (roku.mac, roku.mode, roku.power)).encode()
                roku.log.add('roku-info')
                self.reply(200, body)

            def do_POST(self):
                length = self.headers.get('Content-Length')
                body_ok = length == '0'
                path = self.path
                if self.dropped():
                    return
                if path.startswith('/launch/'):
                    # Allowed in Limited mode too, which refuses only buttons.
                    app = path[len('/launch/'):]
                    if roku.mode == 'disabled':
                        roku.log.add('roku-refused', key='launch:' + app)
                        return self.reply(403, b'ECP disabled.', 'text/plain')
                    if app not in roku.apps:
                        roku.log.add('roku-launch-missing', app=app)
                        return self.reply(404)
                    roku.log.add('roku-launch', app=app, empty_body=body_ok, power=roku.power)
                    roku.power = 'PowerOn'
                    return self.reply(200)
                if not path.startswith('/keypress/'):
                    roku.log.add('roku-other', path=path)
                    return self.reply(404)
                key = path[len('/keypress/'):]
                if roku.mode in ('limited', 'disabled'):
                    roku.log.add('roku-refused', key=key)
                    return self.reply(403, b'ECP command not allowed in Limited mode.', 'text/plain')
                roku.log.add('roku-key', key=key, empty_body=body_ok)
                if key == 'PowerOff':
                    roku.power = 'DisplayOff'
                elif key == 'PowerOn':
                    roku.power = 'PowerOn'
                self.reply(200)

        self.server = QuietServer((host, port), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


# ---------------------------------------------------------------------- LG SSAP

# Launcher entries with known ids, apps found by title, and a YouTube lookalike.
LG_APPS = [('com.webos.app.hdmi1', 'HDMI 1'), ('youtube.kids.standin', 'YouTube Kids'), ('netflix', 'Netflix'),
           ('youtube.leanback.v4', 'YouTube'), ('com.disney.disneyplus-prod', 'Disney+'), ('com.standin.peacock', 'Peacock'),
           ('com.standin.paramountplus', 'Paramount+'), ('com.reelmedia.tv', 'Reel')]

def read_exact(sock, size):
    data = b''
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError('closed')
        data += chunk
    return data


def read_frame(sock):
    first, second = read_exact(sock, 2)
    if not second & 0x80:
        raise ValueError('client frames must be masked')
    size = second & 0x7F
    if size == 126:
        size = int.from_bytes(read_exact(sock, 2), 'big')
    elif size == 127:
        size = int.from_bytes(read_exact(sock, 8), 'big')
    mask = read_exact(sock, 4)
    payload = bytes(b ^ mask[i % 4] for i, b in enumerate(read_exact(sock, size)))
    return first, payload


def write_frame(sock, opcode, payload, lock):
    head = bytes([0x80 | opcode])
    size = len(payload)
    head += bytes([size]) if size < 126 else bytes([126]) + size.to_bytes(2, 'big')
    with lock:
        sock.sendall(head + payload)


class LG:
    def __init__(self, host, secure_port, plain_port, cert, log):
        self.log, self.key, self.power = log, None, 'Active'  # Active, Screen Off or Off
        self.prompt = 'auto'  # auto: allow after a moment; decline; manual: wait for /lg/allow or /lg/decline; ignore: never answer
        self.reject_signed = False
        self.decision = None
        self.decided = threading.Condition()
        self.input_paths = set()
        self.mac = '02:00:00:00:00:12'  # Wi-Fi, which it is on: the address that wakes it
        self.wired_mac = '02:00:00:00:00:13'  # Ethernet, unplugged: wake-ups to it go nowhere
        self.getinfo = 'answer'  # answer; refuse (some firmware, or the permissions granted)
        self.apps = list(LG_APPS)
        self.list_apps = True  # False: listLaunchPoints refused
        self.running = None
        self.wakeable = True  # The TV's "Turn on via Wi-Fi" setting
        self.shutdown_seconds, self.boot_seconds = 1.5, 1.0
        self.shutting = self.booting = False
        self.power_lock = threading.Lock()
        self.timers = []
        self.open = set()
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(*cert)
        self.listeners = []
        for port, secure in ((secure_port, True), (plain_port, False)):
            if port is None:
                continue
            server = socket.create_server((host, port))
            self.listeners.append(server)
            if secure:
                self.secure_port = server.getsockname()[1]
            else:
                self.plain_port = server.getsockname()[1]
            threading.Thread(target=self.accept, args=(server, secure), daemon=True).start()

    def accept(self, server, secure):
        while True:
            try:
                connection, _ = server.accept()
            except OSError:
                return
            if self.off():
                self.log.add('lg-refused', secure=secure)
                connection.close()
                continue
            threading.Thread(target=self.handle, args=(connection, secure), daemon=True).start()

    # Power. Timers stand in for the TV's own shutdown and start-up.

    def off(self):
        return self.power == 'Off' or self.booting

    def reported_power(self):
        return 'Shutting down' if self.shutting else 'Starting' if self.booting else self.power

    def later(self, seconds, action):
        timer = threading.Timer(seconds, action)
        timer.daemon = True
        self.timers.append(timer)
        timer.start()

    def turn_off(self):
        with self.power_lock:
            if self.shutting or self.off():
                return
            self.shutting = True
            self.later(self.shutdown_seconds, self.finish_shutdown)

    def finish_shutdown(self):
        with self.power_lock:
            if not self.shutting:
                return
            self.shutting, self.power = False, 'Off'
        self.drop_connections()
        self.log.add('lg-off')

    def wake(self, mac):
        with self.power_lock:
            accepted = (mac == self.mac and self.wakeable and self.power == 'Off' and not self.booting
                        and not self.shutting)
            if accepted:
                self.booting = True
                self.later(self.boot_seconds, self.finish_boot)
        self.log.add('lg-wake', mac=mac, accepted=accepted)

    def finish_boot(self):
        with self.power_lock:
            if not self.booting:
                return
            self.booting, self.power = False, 'Active'
        self.log.add('lg-on')

    def set_power(self, power):
        with self.power_lock:
            for timer in self.timers:
                timer.cancel()
            self.timers, self.shutting, self.booting, self.power = [], False, False, power
        if power == 'Off':
            self.drop_connections()

    def drop_connections(self):
        for sock in list(self.open):
            try:
                socket.socket.shutdown(sock, socket.SHUT_RDWR)  # The plain socket's own: unblocks a TLS read too.
            except OSError:
                pass

    def handle(self, connection, secure):
        lock = threading.Lock()
        sock = connection
        try:
            if secure:
                sock = self.context.wrap_socket(connection, server_side=True)
            self.open.add(sock)
            head = b''
            while b'\r\n\r\n' not in head:
                chunk = sock.recv(4096)
                if not chunk:
                    return
                head += chunk
            lines = head.split(b'\r\n\r\n')[0].decode().split('\r\n')
            path = lines[0].split(' ')[1]
            headers = {k.strip().lower(): v.strip() for k, _, v in (line.partition(':') for line in lines[1:])}
            if headers.get('upgrade', '').lower() != 'websocket' or headers.get('sec-websocket-version') != '13':
                sock.sendall(b'HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n')
                return
            accept = base64.b64encode(hashlib.sha1((headers['sec-websocket-key'] + GUID).encode()).digest()).decode()
            sock.sendall(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                          'Sec-WebSocket-Accept: %s\r\n\r\n' % accept).encode())
            host = headers.get('host', '127.0.0.1').rsplit(':', 1)[0]
            if path == '/':
                self.log.add('lg-connect', secure=secure)
                self.main(sock, lock, host, secure)
            elif path in self.input_paths:
                self.log.add('lg-input-connect', secure=secure)
                self.input(sock, lock)
            else:
                self.log.add('lg-bad-path', path=path)
        except (OSError, ValueError, ConnectionError, ssl.SSLError):
            pass
        finally:
            self.open.discard(sock)
            for each in (sock, connection):
                try:
                    each.close()
                except OSError:
                    pass

    def input(self, sock, lock):
        while True:
            first, payload = read_frame(sock)
            opcode = first & 0x0F
            if opcode == 8:
                write_frame(sock, 8, b'', lock)
                return
            if opcode == 9:
                write_frame(sock, 10, payload, lock)
                continue
            if opcode != 1:
                continue
            text = payload.decode()
            fields = dict(line.split(':', 1) for line in text.split('\n') if ':' in line)
            well_formed = text.endswith('\n\n') and fields.get('type') == 'button'
            self.log.add('lg-button', name=fields.get('name'), well_formed=well_formed)
            # A ping now and then, as a real TV may send: the phone must answer it.
            write_frame(sock, 9, b'stand-in', lock)

    def send(self, sock, lock, value):
        write_frame(sock, 1, json.dumps(value).encode(), lock)

    def main(self, sock, lock, host, secure):
        registered = False
        while True:
            first, payload = read_frame(sock)
            opcode = first & 0x0F
            if opcode == 8:
                write_frame(sock, 8, b'', lock)
                return
            if opcode == 9:
                write_frame(sock, 10, payload, lock)
                continue
            if opcode != 1:
                continue
            message = json.loads(payload)
            kind, ident, uri = message.get('type'), message.get('id'), message.get('uri', '')
            if kind == 'hello':
                self.send(sock, lock, {'type': 'hello', 'payload': {'protocolVersion': 1, 'deviceType': 'tv', 'deviceOS': 'webOS'}})
            elif kind == 'register':
                manifest = message['payload']['manifest']
                signed = 'signed' in manifest
                self.log.add('lg-register', signed=signed, with_key=bool(message['payload'].get('client-key')),
                             permissions=sorted(manifest.get('permissions', [])))
                if signed and self.reject_signed:
                    self.send(sock, lock, {'type': 'error', 'id': ident, 'error': '500 Application error', 'payload': {}})
                    continue
                if self.key and message['payload'].get('client-key') == self.key:
                    self.send(sock, lock, {'type': 'registered', 'id': ident, 'payload': {'client-key': self.key}})
                    registered = True
                    continue
                self.log.add('lg-prompt')
                self.send(sock, lock, {'type': 'response', 'id': ident, 'payload': {'pairingType': 'PROMPT', 'returnValue': True}})
                answer = self.await_decision()
                if answer == 'allow':
                    self.key = 'stand-in-key-' + os.urandom(6).hex()
                    self.send(sock, lock, {'type': 'registered', 'id': ident, 'payload': {'client-key': self.key}})
                    registered = True
                elif answer == 'decline':
                    self.send(sock, lock, {'type': 'error', 'id': ident, 'error': '403 User denied access', 'payload': {}})
                # 'ignore': no answer at all, as when nobody is at the TV.
            elif kind == 'request' and not registered:
                self.log.add('lg-request', uri=uri[len('ssap://'):], payload=message.get('payload') or {}, registered=False)
                self.send(sock, lock, {'type': 'error', 'id': ident, 'error': '401 insufficient permissions (not registered)',
                                       'payload': {}})
            elif kind == 'request':
                self.request(sock, lock, ident, uri, message.get('payload') or {}, host, secure)
                if uri == 'ssap://system/turnOff':
                    write_frame(sock, 8, b'', lock)
                    return

    def await_decision(self):
        mode = self.prompt
        if mode == 'auto':
            time.sleep(0.3)
            return 'allow'
        if mode in ('decline', 'ignore'):
            time.sleep(0.2)
            return mode
        with self.decided:
            self.decision = None
            self.decided.wait_for(lambda: self.decision is not None, timeout=150)
            return self.decision or 'ignore'

    def request(self, sock, lock, ident, uri, payload, host, secure):
        name = uri[len('ssap://'):]
        self.log.add('lg-request', uri=name, payload=payload)
        result = {'returnValue': True}
        if name == 'com.webos.service.networkinput/getPointerInputSocket':
            path = '/resources/%s/netinput.pointer.sock' % os.urandom(8).hex()
            self.input_paths.add(path)
            port = self.secure_port if secure else self.plain_port
            result['socketPath'] = '%s://%s:%d%s' % ('wss' if secure else 'ws', host, port, path)
        elif name == 'com.webos.service.tvpower/power/getPowerState':
            result['state'] = 'Active' if self.shutting else self.power  # Not yet updated while shutting down.
        elif name == 'system/turnOff':
            self.turn_off()
        elif name == 'com.webos.service.tvpower/power/turnOnScreen':
            self.power = 'Active'
        elif name == 'com.webos.service.connectionmanager/getinfo':
            if self.getinfo == 'refuse':
                self.send(sock, lock, {'type': 'error', 'id': ident, 'error': '401 insufficient permissions', 'payload': {}})
                return
            result.update(wifiInfo={'macAddress': self.mac}, wiredInfo={'macAddress': '00:00:00:00:00:00'},
                          p2pInfo={'macAddress': '02:00:00:00:02:01'})
        elif name == 'system/getSystemInfo':
            result.update(modelName='TestModelB')
        elif name == 'com.webos.applicationManager/listLaunchPoints':
            if not self.list_apps:
                self.send(sock, lock, {'type': 'error', 'id': ident, 'error': '401 insufficient permissions', 'payload': {}})
                return
            result['launchPoints'] = [{'id': i, 'title': t, 'launchPointId': i + '_default', 'icon': '/icons/' + i + '.png'}
                                      for i, t in self.apps]
        elif name == 'system.launcher/launch':
            app = payload.get('id')
            if app not in dict(self.apps):
                self.send(sock, lock, {'type': 'response', 'id': ident, 'payload': {
                    'returnValue': False, 'errorCode': -101, 'errorText': 'Application not found'}})
                return
            self.running = app
            result['id'] = app
        elif name.startswith('com.webos.service.ime/') or name.startswith('audio/') or name in ('system/turnOn',):
            pass
        else:
            self.send(sock, lock, {'type': 'error', 'id': ident, 'error': '404 no such service or method', 'payload': {}})
            return
        self.send(sock, lock, {'type': 'response', 'id': ident, 'payload': result})

    def decide(self, answer):
        with self.decided:
            self.decision = answer
            self.decided.notify_all()


# -------------------------------------------------------------------------- SSDP

class Ssdp:
    """Answers M-SEARCH sent to it directly (multicast does not reach a loopback test)."""

    def __init__(self, host, roku, lg, log):
        self.description = None  # Set once the control endpoint, which serves the LG's descriptions, is up.
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((host, 0))
        self.port = self.sock.getsockname()[1]
        self.host, self.roku, self.lg, self.log = host, roku, lg, log
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                data, sender = self.sock.recvfrom(2048)
            except OSError:
                return
            text = data.decode('latin-1')
            st = next((line.split(':', 1)[1].strip() for line in text.split('\r\n') if line.lower().startswith('st:')), '')
            self.log.add('ssdp-search', st=st, well_formed=text.startswith('M-SEARCH * HTTP/1.1\r\n') and 'ssdp:discover' in text)
            if st.startswith('urn:lge') and self.lg.off():
                continue  # An LG that is off says nothing.
            if st == 'roku:ecp':
                answer = ('HTTP/1.1 200 OK\r\nCache-Control: max-age=3600\r\nST: roku:ecp\r\nUSN: uuid:roku:ecp:X00STANDIN01\r\n'
                          'Ext: \r\nServer: Roku/1.0.0 UPnP/1.0 Roku/1.0.0\r\nLOCATION: http://%s:%d/\r\n\r\n' % (self.host, self.roku.port))
            elif st == 'urn:lge-com:service:webos-second-screen:1':
                answer = ('HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=1800\r\nEXT:\r\nLOCATION: http://%s:%s\r\n'
                          'SERVER: WebOS/1.0.0 UPnP/1.0 webOSTV/1.0\r\nST: urn:lge-com:service:webos-second-screen:1\r\n'
                          'USN: uuid:00000001-standin-lg::urn:lge-com:service:webos-second-screen:1\r\n\r\n' % (self.host, self.description))
            elif st == 'urn:lge:device:tv:1':
                answer = ('HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=1800\r\nEXT:\r\nLOCATION: http://%s:%s\r\n'
                          'SERVER: Linux/1.0.0 UPnP/1.0 LGE_DLNA_SDK/1.0.0\r\nST: urn:lge:device:tv:1\r\n'
                          'USN: uuid:00000002-standin-lg::urn:lge:device:tv:1\r\n\r\n'
                          % (self.host, self.description.replace('lg-description', 'lg-tv-description')))
            else:
                continue
            self.sock.sendto(answer.encode(), sender)


# ----------------------------------------------------------------------- control

class Standins:
    def __init__(self, host='127.0.0.1', roku_port=0, lg_port=0, lg_plain_port=None, control_port=0):
        self.folder = pathlib.Path(tempfile.mkdtemp(prefix='reel-remote-standins-'))
        self.log = Log()
        self.roku = Roku(host, roku_port, self.log)
        self.lg = LG(host, lg_port, lg_plain_port, self_signed(self.folder), self.log)
        self.ssdp = Ssdp(host, self.roku, self.lg, self.log)
        standins = self

        class Control(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self, value):
                body = json.dumps(value).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == '/state':
                    return self.answer(standins.state())
                if self.path == '/lg-tv-description.xml':
                    if standins.lg.off():
                        self.send_response(503)
                        self.end_headers()
                        return
                    body = ('<?xml version="1.0"?><root xmlns="urn:schemas-upnp-org:device-1-0" xmlns:lge="http://www.lge.com">'
                            '<device><deviceType>urn:lge:device:tv:1</deviceType><friendlyName>[LG] webOS TV Sample</friendlyName>'
                            '<lge:wifiMac>%s</lge:wifiMac><lge:wiredMac>%s</lge:wiredMac>'
                            '<lge:bluetoothMac>02:00:00:00:02:02</lge:bluetoothMac></device></root>'
                            % (standins.lg.mac, standins.lg.wired_mac)).encode()
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    return self.wfile.write(body)
                if self.path == '/lg-description.xml':
                    body = ('<?xml version="1.0"?><root xmlns="urn:schemas-upnp-org:device-1-0"><device>'
                            '<friendlyName>[LG] webOS TV Sample</friendlyName><modelName>TestModelB</modelName>'
                            '</device></root>').encode()
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    return self.wfile.write(body)
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
                if self.path == '/set':
                    standins.set(**data)
                elif self.path == '/clear':
                    standins.log.clear()
                elif self.path == '/lg/allow':
                    standins.lg.decide('allow')
                elif self.path == '/lg/decline':
                    standins.lg.decide('decline')
                elif self.path == '/lg/forget':
                    standins.lg.key = None
                elif self.path == '/lg/wake':
                    standins.lg.wake(data.get('mac'))
                self.answer(standins.state())

        self.control = QuietServer((host, control_port), Control)
        self.control.daemon_threads = True
        threading.Thread(target=self.control.serve_forever, daemon=True).start()
        self.ssdp.description = '%d/lg-description.xml' % self.control.server_address[1]

    def set(self, roku_mode=None, roku_power=None, roku_drop=None, lg_prompt=None, lg_reject_signed=None, lg_power=None, lg_getinfo=None,
            lg_wakeable=None, lg_shutdown_seconds=None, lg_boot_seconds=None, roku_apps=None, roku_list_apps=None, lg_apps=None,
            lg_list_apps=None, reset_apps=None):
        if reset_apps:
            self.roku.apps, self.roku.list_apps, self.lg.apps, self.lg.list_apps = dict(ROKU_APPS), True, list(LG_APPS), True
        if roku_apps is not None:
            self.roku.apps = dict(roku_apps)
        if roku_list_apps is not None:
            self.roku.list_apps = roku_list_apps
        if lg_apps is not None:
            self.lg.apps = [tuple(each) for each in lg_apps]
        if lg_list_apps is not None:
            self.lg.list_apps = lg_list_apps
        if roku_mode is not None:
            self.roku.mode = roku_mode
        if roku_power is not None:
            self.roku.power = roku_power
        if roku_drop is not None:
            self.roku.drop = roku_drop
        if lg_prompt is not None:
            self.lg.prompt = lg_prompt
        if lg_reject_signed is not None:
            self.lg.reject_signed = lg_reject_signed
        if lg_power is not None:
            self.lg.set_power(lg_power)
        if lg_getinfo is not None:
            self.lg.getinfo = lg_getinfo
        if lg_wakeable is not None:
            self.lg.wakeable = lg_wakeable
        if lg_shutdown_seconds is not None:
            self.lg.shutdown_seconds = lg_shutdown_seconds
        if lg_boot_seconds is not None:
            self.lg.boot_seconds = lg_boot_seconds

    def state(self):
        return {'events': self.log.list(), 'roku': {'mode': self.roku.mode, 'power': self.roku.power},
                'lg': {'key': self.lg.key, 'power': self.lg.reported_power(), 'prompt': self.lg.prompt, 'running': self.lg.running}}

    def ports(self):
        return {'roku': self.roku.port, 'lg_secure': self.lg.secure_port, 'lg_plain': getattr(self.lg, 'plain_port', 0),
                'ssdp': self.ssdp.port, 'control': self.control.server_address[1]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--roku-port', type=int, default=8060)
    parser.add_argument('--lg-port', type=int, default=3001)
    parser.add_argument('--lg-plain-port', type=int)
    parser.add_argument('--control-port', type=int, default=18098)
    args = parser.parse_args()
    standins = Standins(args.host, args.roku_port, args.lg_port, args.lg_plain_port, args.control_port)
    print(json.dumps(standins.ports()), flush=True)
    while True:
        time.sleep(3600)


if __name__ == '__main__':
    main()
