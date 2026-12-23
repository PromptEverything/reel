"""Open Reel on stand-in Roku, LG webOS and Google TV control services on loopback.

Each stand-in speaks its platform's real wire protocol (ECP over HTTP, SSAP over a TLS
WebSocket, Android TV Remote v2 protobuf frames over mutual TLS) and records what Reel
asked it to do. No real TV is contacted.
"""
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

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import tv_control as tv
from tv_control import _Framed, _message, _parse, _minimal

checks = 0


def check(name):
    global checks
    checks += 1
    print('PASS', name)


def expect_error(run, fragment, kind=tv.LaunchError):
    try:
        run()
    except kind as error:
        assert fragment in str(error), (fragment, str(error))
        return error
    raise AssertionError('expected ' + kind.__name__ + ': ' + fragment)


def identity(folder, name):
    cert, key = tv.make_identity(name)
    paths = folder / (name + '.pem'), folder / (name + '.key')
    paths[0].write_bytes(cert)
    paths[1].write_bytes(key)
    return [str(path) for path in paths]


def listen(handler):
    server = socket.create_server(('127.0.0.1', 0))

    def accept():
        while True:
            try:
                connection, _ = server.accept()
            except OSError:
                return
            threading.Thread(target=handler, args=(connection,), daemon=True).start()
    threading.Thread(target=accept, daemon=True).start()
    return server, server.getsockname()[1]


# ------------------------------------------------------------------------ Roku

class FakeRoku(http.server.BaseHTTPRequestHandler):
    power, launch_status, launched = 'PowerOn', 200, []

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = ('<?xml version="1.0"?><device-info><model-name>TestModelA</model-name><power-mode>%s</power-mode>'
                '</device-info>' % FakeRoku.power).encode()
        self.send_response(200 if self.path == '/query/device-info' else 404)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        assert self.headers.get('Content-Length') == '0'
        FakeRoku.launched.append(self.path)
        self.send_response(FakeRoku.launch_status)
        self.send_header('Content-Length', '0')
        self.end_headers()


def roku_checks():
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), FakeRoku)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    roku = tv.Roku()
    roku.port = server.server_port
    try:
        assert roku.state('127.0.0.1') == 'on'
        FakeRoku.power = 'DisplayOff'
        assert roku.state('127.0.0.1') == 'off'
        FakeRoku.power = 'PowerOn'
        roku.launch('127.0.0.1')
        assert FakeRoku.launched == ['/launch/dev'], FakeRoku.launched
        FakeRoku.launch_status = 403
        expect_error(lambda: roku.launch('127.0.0.1'), 'Control by mobile apps')
        FakeRoku.launch_status = 404
        expect_error(lambda: roku.launch('127.0.0.1'), 'not installed')
        check('Roku: power mode read, sideloaded channel launched, refusals explained')
    finally:
        server.shutdown()
        server.server_close()
    roku.port = server.server_port  # Closed now.
    assert roku.state('127.0.0.1') == 'unreachable'
    expect_error(lambda: roku.launch('127.0.0.1'), 'stopped responding')
    check('Roku: an absent TV is unreachable and a launch reports it')


# ---------------------------------------------------------------------- LG SSAP

class FakeLG:
    def __init__(self, cert):
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(*cert)
        self.key, self.power, self.decline, self.reject_signed = None, 'Active', False, True
        self.launched, self.prompts, self.permissions, self.signed_attempts = [], 0, None, 0
        self.server, self.port = listen(self.handle)

    def handle(self, connection):
        try:
            sock = self.context.wrap_socket(connection, server_side=True)
            head = b''
            while b'\r\n\r\n' not in head:
                head += sock.recv(4096)
            lines = head.split(b'\r\n\r\n')[0].decode().split('\r\n')
            headers = {k.strip().lower(): v.strip() for k, _, v in (line.partition(':') for line in lines[1:])}
            assert headers['upgrade'].lower() == 'websocket' and headers['sec-websocket-version'] == '13'
            accept = base64.b64encode(hashlib.sha1((headers['sec-websocket-key'] + tv._WEBSOCKET_GUID).encode()).digest()).decode()
            sock.sendall(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                          'Sec-WebSocket-Accept: %s\r\n\r\n' % accept).encode())
            self.session(sock)
        except (OSError, AssertionError, ValueError):
            pass
        finally:
            connection.close()

    @staticmethod
    def send(sock, value):
        data = json.dumps(value).encode()
        assert len(data) < 65536
        sock.sendall(bytes([0x81]) + (bytes([len(data)]) if len(data) < 126 else bytes([126]) + len(data).to_bytes(2, 'big')) + data)

    @staticmethod
    def receive(sock):
        def exact(size):
            data = b''
            while len(data) < size:
                chunk = sock.recv(size - len(data))
                if not chunk:
                    raise ConnectionError()
                data += chunk
            return data
        first, second = exact(2)
        assert second & 0x80, 'client frames must be masked'
        size = second & 0x7F
        if size == 126:
            size = int.from_bytes(exact(2), 'big')
        mask = exact(4)
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(exact(size)))
        return first & 0x0F, payload

    def session(self, sock):
        registered = False
        while True:
            opcode, payload = self.receive(sock)
            if opcode == 8:
                return
            message = json.loads(payload)
            kind, ident, uri = message.get('type'), message.get('id'), message.get('uri')
            if kind == 'hello':
                self.send(sock, {'type': 'hello', 'payload': {'protocolVersion': 1}})  # No id, as on some firmware.
            elif kind == 'register':
                manifest = message['payload']['manifest']
                if 'signed' in manifest:
                    self.signed_attempts += 1
                    if self.reject_signed:
                        self.send(sock, {'type': 'error', 'id': ident, 'error': '500 Application error', 'payload': {}})
                        continue
                self.permissions = manifest['permissions']
                if self.key and message['payload'].get('client-key') == self.key:
                    self.send(sock, {'type': 'registered', 'id': ident, 'payload': {'client-key': self.key}})
                    registered = True
                    continue
                self.prompts += 1
                self.send(sock, {'type': 'response', 'id': ident, 'payload': {'pairingType': 'PROMPT', 'returnValue': True}})
                time.sleep(0.2)
                if self.decline:
                    self.send(sock, {'type': 'error', 'id': ident, 'error': '403 User denied access', 'payload': {}})
                    continue
                self.key = 'key-' + os.urandom(4).hex()
                self.send(sock, {'type': 'registered', 'id': ident, 'payload': {'client-key': self.key}})
                registered = True
            elif not registered:
                self.send(sock, {'type': 'error', 'id': ident, 'error': '401 insufficient permissions (not registered)', 'payload': {}})
            elif uri == 'ssap://com.webos.service.tvpower/power/getPowerState':
                self.send(sock, {'type': 'response', 'id': ident, 'payload': {'returnValue': True, 'state': self.power}})
            elif uri == 'ssap://system.launcher/launch':
                self.launched.append(message['payload']['id'])
                self.send(sock, {'type': 'response', 'id': ident, 'payload': {'returnValue': True, 'id': message['payload']['id']}})
            else:
                self.send(sock, {'type': 'error', 'id': ident, 'error': '404 no such service or method', 'payload': {}})


def lg_checks(folder):
    fake = FakeLG(identity(folder, 'lg-tv'))
    lg = tv.LG()
    lg.ports = ((fake.port, True),)
    prompts = []
    key = lg.launch('127.0.0.1', None, lambda: prompts.append(1))
    assert key == fake.key and prompts == [1] and fake.prompts == 1, (key, prompts)
    assert fake.launched == ['com.reelmedia.tv'] and fake.signed_attempts == 0
    assert fake.permissions == ['LAUNCH', 'READ_POWER_STATE', 'READ_APP_STATUS', 'READ_RUNNING_APPS']
    check('LG: first launch shows the TV prompt once, uses no vendor signature and keeps the key')

    again = lg.launch('127.0.0.1', key, lambda: prompts.append(2))
    assert again == key and prompts == [1] and fake.launched == ['com.reelmedia.tv'] * 2
    fake.reject_signed = False
    lg.launch('127.0.0.1', key, lambda: prompts.append(3))
    assert prompts == [1] and len(fake.launched) == 3
    check('LG: a saved key opens Reel without asking again')

    fake.power = 'Active Standby'
    expect_error(lambda: lg.launch('127.0.0.1', key, lambda: None), 'is off')
    fake.power = 'Screen Saver'
    lg.launch('127.0.0.1', key, lambda: None)
    fake.power = 'Active'
    fake.decline = True
    expect_error(lambda: lg.launch('127.0.0.1', 'forgotten-key', lambda: None), 'did not allow')
    fake.decline = False
    assert len(fake.launched) == 4
    check('LG: a TV in standby or a declined prompt opens nothing and says why')

    assert lg.state('127.0.0.1') == 'on'
    fake.server.close()
    assert lg.state('127.0.0.1') == 'unreachable'
    expect_error(lambda: lg.launch('127.0.0.1', key, lambda: None), 'not answering')
    check('LG: on/off is a connection check only (no prompt), and an absent TV is reported')


# ------------------------------------------------------------- Google TV remote

class FakeGoogleTV:
    def __init__(self, cert, client_pem):
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(*cert)
        self.context.verify_mode = ssl.CERT_REQUIRED  # The TV insists on a client certificate.
        self.context.load_verify_locations(cadata=client_pem.decode())
        self.server_numbers = tv.rsa_public_numbers(ssl.PEM_cert_to_DER_cert(pathlib.Path(cert[0]).read_text()))
        self.paired, self.on, self.links, self.features, self.code = set(), True, [], None, None
        self.code_ready = threading.Event()
        self.pairing_server, self.pairing_port = listen(lambda c: self.guard(self.pairing, c))
        self.remote_server, self.remote_port = listen(lambda c: self.guard(self.remote, c))

    def guard(self, handler, connection):
        try:
            sock = self.context.wrap_socket(connection, server_side=True)
            handler(sock, _Framed(sock), hashlib.sha256(sock.getpeercert(binary_form=True)).hexdigest())
        except (OSError, AssertionError, ValueError):
            pass
        finally:
            connection.close()

    def pairing(self, sock, channel, client):
        deadline = lambda: time.monotonic() + 30
        outer = lambda field, payload: channel.send(_message((1, 2), (2, 200), (field, payload)))
        request = channel.receive(deadline())
        assert request[1] == [2] and request[2] == [200]
        assert _parse(request[10][0]) == {1: [b'atvremote'], 2: [b'Reel']}
        outer(11, _message((1, 'Test display')))
        options = _parse(channel.receive(deadline())[20][0])
        assert _parse(options[1][0]) == {1: [3], 2: [6]} and options[3] == [1]
        outer(20, _message((1, _message((1, 3), (2, 6))), (3, 1)))
        configuration = _parse(channel.receive(deadline())[30][0])
        assert _parse(configuration[1][0]) == {1: [3], 2: [6]} and configuration[2] == [1]
        outer(31, b'')
        client_numbers = tv.rsa_public_numbers(sock.getpeercert(binary_form=True))
        while True:
            nonce = os.urandom(2)
            digest = hashlib.sha256(b''.join(_minimal(v) for v in (*client_numbers, *self.server_numbers)) + nonce).digest()
            self.code = '%02X%s' % (digest[0], nonce.hex().upper())
            self.code_ready.set()
            secret = _parse(channel.receive(deadline())[40][0])[1][0]
            if secret == digest:
                self.paired.add(client)
                outer(41, _message((1, secret)))
                return
            channel.send(_message((1, 2), (2, 402)))
            return

    def remote(self, sock, channel, client):
        if client not in self.paired:
            return  # An unknown certificate is dropped before anything is configured.
        deadline = lambda: time.monotonic() + 5
        channel.send(_message((1, _message((1, 639), (2, _message((1, 'Google TV'), (2, 'Google')))))))
        configured = _parse(channel.receive(deadline())[1][0])
        self.features = configured[1][0]
        assert _parse(configured[2][0])[5] == [b'atvremote']
        channel.send(_message((2, _message((1, 1)))))
        assert 2 in channel.receive(deadline())
        channel.send(_message((8, _message((1, 7), (2, 9)))))
        assert _parse(channel.receive(deadline())[9][0]) == {1: [7]}
        channel.send(_message((40, _message((1, int(self.on))))))
        try:
            message = channel.receive(deadline())
        except (OSError, ValueError):
            return
        if 90 in message:
            self.links.append(_parse(message[90][0])[1][0].decode())


def googletv_checks(folder):
    gtv = tv.GoogleTV(folder / 'tv-remote')
    client_pem = gtv.certificate()
    assert gtv.certificate() == client_pem, 'the client identity is made once and kept'
    assert (folder / 'tv-remote' / 'client.key').read_bytes().startswith(b'-----BEGIN RSA PRIVATE KEY-----')
    fake = FakeGoogleTV(identity(folder, 'google-tv'), client_pem)
    gtv.remote_port, gtv.pairing_port = fake.remote_port, fake.pairing_port
    assert gtv.state('127.0.0.1', paired=False) == 'pair'
    assert gtv.state('127.0.0.1', paired=True) == 'pair', 'a TV that forgot Reel asks for pairing again'
    expect_error(lambda: gtv.launch('127.0.0.1'), 'Pair', tv.NeedsPairing)
    check('Google TV: an unpaired Google TV is offered for pairing, not launched')

    pairing = gtv.pair('127.0.0.1')
    try:
        assert fake.code_ready.wait(5)
        wrong = '%02X%s' % ((int(fake.code[:2], 16) + 1) % 256, fake.code[2:])
        assert pairing.finish(wrong) is False and pairing.finish('XYZ123') is False and pairing.finish('12345') is False
        assert pairing.finish(fake.code.lower()) is True
    finally:
        pairing.close()
    assert len(fake.paired) == 1
    check('Google TV: the code the TV shows pairs Reel; mistyped codes are caught before anything is sent')

    assert gtv.state('127.0.0.1', paired=True) == 'on'
    fake.on = False
    assert gtv.state('127.0.0.1', paired=True) == 'off'
    expect_error(lambda: gtv.launch('127.0.0.1'), 'asleep')
    assert fake.links == []
    fake.on = True
    gtv.launch('127.0.0.1')
    assert fake.links == ['reeltv://open'] and fake.features == 611 & 639, (fake.links, fake.features)
    check('Google TV: a paired, awake Google TV opens Reel by its link; an asleep one is left alone')

    fake.remote_server.close()
    fake.pairing_server.close()
    assert gtv.state('127.0.0.1', paired=True) == 'unreachable'
    expect_error(lambda: gtv.launch('127.0.0.1'), 'not answering')
    expect_error(lambda: gtv.pair('127.0.0.1'), 'not answering')
    check('Google TV: an absent Google TV is reported, for pairing and launching alike')


def address_checks():
    for value in ('10.23.45.11', '192.168.123.4', '172.16.23.13', '172.31.255.253'):
        assert tv.lan_address(value) == value, value
    for value in ('127.0.0.1', '203.0.113.19', '172.32.0.13', '169.254.1.2', '100.64.0.15', '0.0.0.0', '192.168.000.1',
                  ' 10.23.45.1', '10.23.45.1:80', '::1', 'fe80::1', 'localhost', '', None, 5, ['10.23.45.1'], '192.168.0.256'):
        assert tv.lan_address(value) is None, value
    check('Only private LAN IPv4 addresses are ever contacted')


def companion_checks():
    import http.client
    import importlib.util
    spec = importlib.util.spec_from_file_location('reel_tv_gateway', ROOT / 'tv-companion' / 'gateway.py')
    gateway = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gateway)
    seen = []

    class Upstream(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get('Content-Length', 0)))
            seen.append((self.path, self.headers.get_all('X-Reel-TV-Peer')))
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', '2')
            self.end_headers()
            self.wfile.write(b'{}')

    upstream = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Upstream)
    companion = gateway.TVServer(('127.0.0.1', 0), 'http://127.0.0.1:%d' % upstream.server_port)
    for server in (upstream, companion):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for path in ('/api/cast/receiver/register', '/api/cast/receiver/poll'):
            connection = http.client.HTTPConnection('127.0.0.1', companion.server_port, timeout=5)
            connection.request('POST', path, body=b'{}', headers={'X-Reel-Request': '1', 'Content-Type': 'application/json',
                                                                   'X-Reel-TV-Peer': '10.23.45.99'})
            assert connection.getresponse().status == 200
            connection.close()
        assert seen == [('/api/cast/receiver/register', ['127.0.0.1']), ('/api/cast/receiver/poll', None)], seen
    finally:
        for server in (companion, upstream):
            server.shutdown()
            server.server_close()
    check('The TV companion names the TV it relays on registration only; a TV cannot name another address')


def identity_checks(folder):
    cert, key = identity(folder, 'check')
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)  # Raises if the key does not match the certificate.
    modulus, exponent = tv.rsa_public_numbers(ssl.PEM_cert_to_DER_cert(pathlib.Path(cert).read_text()))
    assert modulus.bit_length() == 2048 and exponent == 65537
    check('A certificate made without third-party packages loads with its key (2048-bit RSA)')


def main():
    with tempfile.TemporaryDirectory(prefix='tv-launch-') as temporary:
        folder = pathlib.Path(temporary)
        address_checks()
        companion_checks()
        identity_checks(folder)
        roku_checks()
        lg_checks(folder)
        googletv_checks(folder)
    print('TV launch protocols: %d checks passed.' % checks)


if __name__ == '__main__':
    main()
