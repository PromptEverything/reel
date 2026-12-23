"""Sign-in throttling, the Host check on writes, and paging bounds.

Runs an isolated loopback server on a free port with a temporary database.
Run: python tests/request-guards.py
"""
import http.client
import json
import pathlib
import secrets
import sys
import tempfile
import threading
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import Reel, Server, password_hash, private_host

PASSWORD = secrets.token_urlsafe(24)


class RequestGuards(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='request-guards-')
        cls.app = Reel(pathlib.Path(cls.temp.name) / 'data')
        for name, admin in (('admin-test', 1), ('viewer-test', 0)):
            cls.app.write('INSERT INTO users VALUES (?,?,?,?)', (secrets.token_hex(16), name, password_hash(PASSWORD), admin))
        cls.httpd = Server(('127.0.0.1', 0), cls.app)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.app.close()
        cls.temp.cleanup()

    def setUp(self):
        self.app.attempts.clear()

    def call(self, method, path, token=None, body=None, csrf=None, host=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=20)
        self.addCleanup(connection.close)
        headers = {'Cookie': 'reel_session=' + token} if token else {}
        if host:
            headers.update({'Host': host, 'Origin': 'http://' + host})
        if body is not None:
            headers.update({'Content-Type': 'application/json', 'X-Reel-Request': '1'})
            if csrf:
                headers['X-Reel-CSRF'] = csrf
        connection.request(method, path, body=None if body is None else json.dumps(body), headers=headers)
        response = connection.getresponse()
        cookie = response.getheader('Set-Cookie')
        return response.status, cookie.split(';')[0].split('=', 1)[1] if cookie else None, json.loads(response.read())

    def sign_in(self, name, password=PASSWORD, host=None):
        return self.call('POST', '/api/login', body={'name': name, 'password': password}, host=host)

    def test_another_accounts_sign_in_does_not_forgive_guesses(self):
        for guess in range(7):
            self.assertEqual(self.sign_in('admin-test', 'wrong-guess-%d' % guess)[0], 401)
        self.assertEqual(self.sign_in('viewer-test')[0], 200)
        self.assertEqual(self.sign_in('admin-test', 'wrong-guess-8')[0], 401, 'the eighth counted attempt')
        self.assertEqual(self.sign_in('admin-test', 'wrong-guess-9')[0], 429)
        self.assertEqual(self.sign_in('admin-test')[0], 429, 'the right password waits out the minute too')

    def test_a_sign_in_forgives_that_accounts_own_mistakes(self):
        for guess in range(3):
            self.assertEqual(self.sign_in('viewer-test', 'mistyped-%d' % guess)[0], 401)
        self.assertEqual(self.sign_in('viewer-test')[0], 200)
        self.assertEqual(self.app.attempts, {})

    def test_guesses_at_unknown_names_are_counted(self):
        statuses = [self.sign_in('nobody-%d' % guess, 'wrong')[0] for guess in range(9)]
        self.assertEqual(statuses, [401] * 8 + [429])

    def test_names_only_a_private_network_resolves(self):
        for host in ('127.0.0.1', '127.0.0.1:8097', '10.23.45.22:8097', '100.64.0.8:8097', '[::1]:8097', '[fe80::1]', '::1',
                     'localhost:8097', 'mediapc', 'MEDIA_PC:8097', 'example.nord:8097', 'tv.local', 'nas.home.arpa:8097', 'server.lan.'):
            self.assertTrue(private_host(host), host)
        for host in ('evil.example.invalid', 'evil.example.invalid:8097', 'reel.example.invalid', 'local.evil.example.invalid', 'nord.example.invalid',
                     '127.0.0.1.evil.example.invalid', 'x.localhost.evil.example.invalid', 'evil.example.invalid.:80', 'evil.example.invalid@127.0.0.1',
                     'a..b', 'bad host', ''):
            self.assertFalse(private_host(host), host)

    def test_writes_are_refused_under_another_sites_name(self):
        rebound = 'evil.example.invalid:%d' % self.port
        status, token, data = self.sign_in('viewer-test', host=rebound)
        self.assertEqual((status, token), (403, None), data)
        self.assertEqual(self.app.attempts, {}, 'refused before the password is examined')
        self.assertEqual(self.call('POST', '/api/setup', body={'name': 'x', 'password': PASSWORD, 'key': 'x'}, host=rebound)[0], 403)
        self.assertEqual(self.call('GET', '/api/status', host=rebound)[0], 200, 'public reads are unaffected')
        for host in ('mediapc:%d', 'example.nord:%d', 'localhost:%d'):
            status, token, _ = self.sign_in('viewer-test', host=host % self.port)
            self.assertEqual(status, 200, host)
            self.assertTrue(token, host)

    def test_oversized_paging_values_are_bounded(self):
        _, token, me = self.sign_in('admin-test')
        for query in ('kind=tv&offset=1e30', 'kind=tv&offset=1e308', 'offset=1e30', 'kind=tv&offset=-5', 'kind=tv&limit=1e30', 'kind=tv&offset=abc'):
            status, _, data = self.call('GET', '/api/items?' + query, token)
            self.assertEqual((status, data.get('items')), (200, []), query)
        status, _, data = self.call('POST', '/api/admin/scan', token, {'libraryId': 10 ** 30}, me['csrf'])
        self.assertEqual(status, 400, data)


if __name__ == '__main__':
    unittest.main(verbosity=2)
