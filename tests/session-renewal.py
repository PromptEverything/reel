"""Sessions renew while used, so TVs and phones are not signed out every week.

Runs an isolated loopback server on a free port with a temporary database.
Run: python tests/session-renewal.py
"""
import http.client
import json
import pathlib
import secrets
import sys
import tempfile
import threading
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import Reel, Server, SESSION_SECONDS, digest, password_hash

PASSWORD = secrets.token_urlsafe(24)


class SessionRenewal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='session-renewal-')
        cls.app = Reel(pathlib.Path(cls.temp.name) / 'data')
        cls.app.write('INSERT INTO users VALUES (?,?,?,0)', (secrets.token_hex(16), 'viewer-test', password_hash(PASSWORD)))
        cls.httpd = Server(('127.0.0.1', 0), cls.app)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.app.close()
        cls.temp.cleanup()

    def connect(self):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        self.addCleanup(connection.close)
        return connection

    def call(self, connection, method, path, token=None, body=None, csrf=None):
        headers = {'Cookie': 'reel_session=' + token} if token else {}
        if body is not None:
            headers.update({'Content-Type': 'application/json', 'X-Reel-Request': '1'})
            if csrf:
                headers['X-Reel-CSRF'] = csrf
        connection.request(method, path, body=None if body is None else json.dumps(body), headers=headers)
        response = connection.getresponse()
        return response.status, response.getheader('Set-Cookie'), json.loads(response.read())

    def login(self):
        status, cookie, user = self.call(self.connect(), 'POST', '/api/login', body={'name': 'viewer-test', 'password': PASSWORD})
        self.assertEqual(status, 200)
        self.assertIn('Max-Age=%d' % SESSION_SECONDS, cookie)
        return cookie.split(';')[0].split('=', 1)[1], user['csrf']

    def age(self, token, remaining):
        self.app.write('UPDATE sessions SET expires=? WHERE token=?', (time.time() + remaining, digest(token)))

    def expires(self, token):
        return self.app.one('SELECT expires FROM sessions WHERE token=?', (digest(token),))['expires']

    def test_fresh_session_is_not_rewritten_on_every_request(self):
        token, _ = self.login()
        before = self.expires(token)
        status, cookie, _ = self.call(self.connect(), 'GET', '/api/me', token)
        self.assertEqual((status, cookie), (200, None))
        self.assertEqual(self.expires(token), before)

    def test_session_in_use_renews_and_resends_the_same_cookie(self):
        token, _ = self.login()
        self.age(token, 2 * 86400)
        connection = self.connect()
        status, cookie, _ = self.call(connection, 'GET', '/api/me', token)
        self.assertEqual(status, 200)
        self.assertTrue(cookie.startswith('reel_session=' + token + ';'), 'the token itself does not change')
        self.assertIn('Max-Age=%d' % SESSION_SECONDS, cookie)
        self.assertGreater(self.expires(token), time.time() + SESSION_SECONDS - 60)
        # The next request on the same keep-alive connection must not inherit that cookie.
        status, cookie, _ = self.call(connection, 'GET', '/api/status')
        self.assertEqual((status, cookie), (200, None))
        status, cookie, _ = self.call(connection, 'GET', '/api/me', token)
        self.assertEqual((status, cookie), (200, None), 'renewed at most once a day')

    def test_expired_session_is_not_revived(self):
        token, _ = self.login()
        self.age(token, -1)
        status, cookie, _ = self.call(self.connect(), 'GET', '/api/me', token)
        self.assertEqual((status, cookie), (401, None))
        self.assertLess(self.expires(token), time.time())

    def test_logout_clears_the_cookie_even_when_renewal_was_due(self):
        token, csrf = self.login()
        self.age(token, 86400)
        status, cookie, _ = self.call(self.connect(), 'POST', '/api/logout', token, {}, csrf)
        self.assertEqual(status, 200)
        self.assertIn('reel_session=;', cookie)
        self.assertIn('Max-Age=0', cookie)
        self.assertIsNone(self.app.one('SELECT token FROM sessions WHERE token=?', (digest(token),)))


if __name__ == '__main__':
    unittest.main(verbosity=2)
