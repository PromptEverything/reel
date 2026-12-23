"""Cast to TVs that are on but not running Reel, over HTTP, with stand-in TV controls.

The TV side is modelled in-process (tests/tv-launch.py covers the wire protocols), so
this exercises what the phone and the TVs' Reel receivers see: addresses learned from
the TV companion, which TVs are offered, opening Reel, pairing and delivery.
"""
import json
import pathlib
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import tv_control
from casting import Casting
from server import Artwork, Reel, Server, digest

checks = 0


def check(name):
    global checks
    checks += 1
    print('PASS', name)


class FakeRoku:
    def __init__(self):
        self.power, self.refuse, self.launched = 'on', None, []

    def state(self, address):
        return self.power

    def launch(self, address):
        if self.refuse:
            raise tv_control.LaunchError(self.refuse)
        self.launched.append(address)


class FakeLG:
    def __init__(self):
        self.key, self.launched, self.allow = None, [], threading.Event()

    def state(self, address):
        return 'on'

    def launch(self, address, key, on_prompt):
        if key != self.key or not key:
            on_prompt()
            if not self.allow.wait(10):
                raise tv_control.LaunchError('not allowed')
            self.key = 'lg-key'
        self.launched.append(address)
        return self.key


class FakePairing:
    def __init__(self, tv):
        self.tv, self.closed = tv, False

    def finish(self, code):
        if code != 'ABC123':
            return False
        self.tv.paired = True
        return True

    def close(self):
        self.closed = True


class FakeGoogleTV:
    def __init__(self):
        self.paired, self.launched, self.pairings = False, [], []

    def state(self, address, paired):
        return 'on' if self.paired and paired else 'pair'

    def launch(self, address):
        if not self.paired:
            raise tv_control.NeedsPairing('Pair this Google TV with Reel.')
        self.launched.append(address)

    def pair(self, address):
        pairing = FakePairing(self)
        self.pairings.append(pairing)
        return pairing

    def fingerprint(self):
        return 'client-fingerprint'


class FakeTVs:
    def __init__(self):
        self.roku, self.lg, self.googletv = FakeRoku(), FakeLG(), FakeGoogleTV()


def wait_for(read, test, seconds=8):
    deadline = time.monotonic() + seconds
    while True:
        value = read()
        if test(value):
            return value
        if time.monotonic() > deadline:
            raise AssertionError('timed out; last value: %r' % (value,))
        time.sleep(0.02)


def main():
    with tempfile.TemporaryDirectory(prefix='casting-launch-') as temporary:
        with mock.patch.object(Artwork, 'start_upgrade'):
            app = Reel(pathlib.Path(temporary) / 'data')
        httpd = None
        try:
            for user in ('family', 'guest'):
                app.write('INSERT INTO users VALUES (?,?,?,0)', (user, user, 'unused'))
            for token, user in [('phone', 'family'), ('lg', 'family'), ('roku', 'family'), ('cc', 'family'), ('pc', 'family'), ('other', 'guest')]:
                app.write('INSERT INTO sessions VALUES (?,?,?,?)', (digest(token), user, token + '-csrf', time.time() + 3600))
            app.write('INSERT INTO libraries(id,name,path,kind) VALUES (1,?,?,?)', ('movies', temporary + '/movies', 'movies'))
            app.write('INSERT INTO items(id,library_id,path,title,series,episode,duration,unavailable) VALUES (?,?,?,?,?,?,?,0)',
                      ('movie', 1, temporary + '/movies/title.mp4', 'Movie', '', 0, 600))
            tvs = FakeTVs()
            app.casting = Casting(app, app.casting.error, tv=tvs)
            httpd = Server(('127.0.0.1', 0), app)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            base = 'http://127.0.0.1:' + str(httpd.server_port)

            def request(path, token='phone', data=None, headers=None, method=None):
                supplied = {'Cookie': 'reel_session=' + token}
                if data is not None:
                    supplied.update({'Content-Type': 'application/json', 'X-Reel-Request': '1', 'X-Reel-CSRF': token + '-csrf'})
                supplied.update(headers or {})
                req = urllib.request.Request(base + path, data=None if data is None else json.dumps(data).encode(),
                                             headers=supplied, method=method or ('POST' if data is not None else 'GET'))
                try:
                    with urllib.request.urlopen(req, timeout=10) as response:
                        return response.status, json.loads(response.read())
                except urllib.error.HTTPError as error:
                    return error.code, json.loads(error.read())

            def register(token, name, kind, peer=None, identity=None):
                status, value = request('/api/cast/receiver/register', token, {**(identity or {}), 'name': name, 'kind': kind},
                                        {'X-Reel-TV-Peer': peer} if peer else None)
                assert status == 201, (status, value)
                return value

            def listed(token='phone'):
                return {row['name']: row for row in request('/api/cast/devices', token)[1]['devices']}

            def status(command, token='phone'):
                return request('/api/cast/launch/' + command, token)[1]

            def address(receiver):
                row = app.one('SELECT address FROM cast_receiver_hosts WHERE receiver_id=?', (receiver['id'],))
                return row and row['address']

            # The TV companion names each TV it relays; only private LAN addresses are kept.
            lg = register('lg', 'LG TV', 'lg', '10.23.45.12')
            roku = register('roku', 'Roku TV', 'roku', '10.23.45.11')
            google_tv = register('cc', 'Google TV', 'googletv', '10.23.45.14')
            browser = register('pc', 'Reel TV browser', 'web')
            assert (address(lg), address(roku), address(google_tv), address(browser)) == ('10.23.45.12', '10.23.45.11', '10.23.45.14', None)
            for spoof in ('203.0.113.19', '127.0.0.1', '10.23.45.1:80', 'not-an-address'):
                register('pc', 'Reel TV browser', 'web', spoof, browser)
                assert address(browser) is None, spoof
            assert request('/api/cast/receiver/register', 'pc', {'name': 'X', 'kind': 'samsung'})[0] == 400
            check('Receivers record the LAN address the companion relayed them from; anything else is ignored')

            rows = listed()
            assert all(row['available'] and not row['launch'] and row['detail'] == 'Ready to play' for row in rows.values())
            check('TVs with Reel open are offered as before, without opening anything')

            # Every TV's Reel goes quiet (each TV switched to another app).
            baseline = time.time()
            app.casting.clock = lambda: baseline + 20
            rows = listed()
            for name in ('LG TV', 'Roku TV', 'Google TV'):
                assert rows[name]['available'] and rows[name]['launch'], rows[name]
            assert 'allow the connection' in rows['LG TV']['detail']
            assert rows['Roku TV']['detail'] == 'TV is on. Reel will open on it.'
            assert 'enter the code' in rows['Google TV']['detail']
            assert not rows['Reel TV browser']['available'] and not rows['Reel TV browser']['launch']
            assert rows['Reel TV browser']['detail'] == 'Open Reel on this TV, then refresh.'
            assert request('/api/cast/play', 'phone', {'deviceId': browser['id'], 'itemId': 'movie'})[0] == 409
            assert listed('other') == {}
            check('TVs that are on but showing another app can be chosen; a plain browser cannot')

            # The shared Roku can also be opened from the guest's phone.
            app.write('INSERT INTO cast_receiver_shares VALUES (?,?)', (roku['id'], 'guest'))
            shared = listed('other')
            assert set(shared) == {'Roku TV'} and shared['Roku TV']['launch']
            sent = request('/api/cast/play', 'other', {'deviceId': roku['id'], 'itemId': 'movie', 'position': 42})[1]
            assert sent['ok'] and sent['launching'] and sent['message'] == 'Opening Reel on Roku TV…', sent
            wait_for(lambda: status(sent['commandId'], 'other'), lambda value: tvs.roku.launched)
            assert tvs.roku.launched == ['10.23.45.11']
            wait_for(lambda: status(sent['commandId'], 'other'), lambda value: value['message'] == 'Reel is opening on Roku TV…')
            assert request('/api/cast/launch/' + sent['commandId'], 'phone')[0] == 404
            register('roku', 'Roku TV', 'roku', '10.23.45.11', roku)  # Reel starts on the TV and reconnects.
            assert status(sent['commandId'], 'other')['message'] == 'Reel is open on Roku TV. Starting your title…'
            command = request('/api/cast/receiver/poll', 'roku', roku)[1]['command']
            assert command == {'id': sent['commandId'], 'itemId': 'movie', 'position': 42}
            assert request('/api/cast/receiver/poll', 'roku', {**roku, 'ack': command['id']})[1]['accepted'] == command['id']
            assert status(sent['commandId'], 'other') == {'state': 'delivered', 'message': 'Playing on Roku TV.'}
            check('Roku: Reel opens on the TV, collects the waiting title, and the phone sees it playing')

            # A refusal from the TV is shown, and the cast does not linger to start later.
            app.casting.clock = lambda: baseline + 40
            tvs.roku.refuse = 'The Roku refused to open Reel.'
            sent = request('/api/cast/play', 'phone', {'deviceId': roku['id'], 'itemId': 'movie'})[1]
            assert wait_for(lambda: status(sent['commandId']), lambda value: value['state'] == 'failed')['message'] == 'The Roku refused to open Reel.'
            assert roku['id'] not in app.casting.pending
            tvs.roku.refuse, tvs.roku.power = None, 'off'
            app.casting.states.clear()
            rows = listed()
            assert not rows['Roku TV']['available'] and rows['Roku TV']['detail'] == 'TV is off or asleep. Turn it on, then refresh.'
            sent = request('/api/cast/play', 'phone', {'deviceId': roku['id'], 'itemId': 'movie'})[1]
            assert 'is off' in wait_for(lambda: status(sent['commandId']), lambda value: value['state'] == 'failed')['message']
            assert tvs.roku.launched == ['10.23.45.11']
            tvs.roku.power = 'unreachable'
            app.casting.states.clear()
            assert listed()['Roku TV']['detail'].startswith('Not responding')
            check('A TV that refuses, is off or does not answer is not offered or opened, and the phone is told why')

            # LG: the first launch waits for "Allow" on the TV; the key is kept for next time.
            sent = request('/api/cast/play', 'phone', {'deviceId': lg['id'], 'itemId': 'movie', 'position': 5})[1]
            asking = wait_for(lambda: status(sent['commandId']), lambda value: value['state'] == 'allow')
            assert 'Choose Allow on the TV' in asking['message']
            assert request('/api/cast/play', 'phone', {'deviceId': lg['id'], 'itemId': 'movie'})[0] == 409, 'one opening at a time per TV'
            tvs.lg.allow.set()
            wait_for(lambda: status(sent['commandId']), lambda value: value['state'] == 'opening' and tvs.lg.launched)
            assert app.one("SELECT credential FROM cast_tv_links WHERE platform='lg' AND address='10.23.45.12'")['credential'] == 'lg-key'
            app.casting.states.clear()
            assert listed()['LG TV']['detail'] == 'TV is on. Reel will open on it.'
            # Reel opened but its page never asked for the title (for example, signed out there).
            app.casting.clock = lambda: baseline + 40 + app.casting.LAUNCH_SECONDS + 1
            expired = status(sent['commandId'])
            assert expired['state'] == 'expired' and 'signed in to its Reel account' in expired['message'], expired
            check('LG: the first cast waits for Allow on the TV, keeps its key, and explains a title that was never collected')

            # Google TV: paired once with the code the TV shows, typed on the phone.
            app.casting.clock = lambda: baseline + 200
            sent = request('/api/cast/play', 'phone', {'deviceId': google_tv['id'], 'itemId': 'movie'})[1]
            code = '/api/cast/launch/' + sent['commandId'] + '/code'
            asking = wait_for(lambda: status(sent['commandId']), lambda value: value['state'] == 'code')
            assert asking['message'] == 'Enter the code shown on Google TV.'
            assert request(code, 'phone', {'code': 'nope'})[0] == 400
            assert request(code, 'other', {'code': 'ABC123'})[0] == 404
            assert request(code, 'phone', {'code': 'FFFFFF'})[1]['state'] == 'pairing'
            retry = wait_for(lambda: status(sent['commandId']), lambda value: value['state'] == 'code' and 'does not match' in value['message'])
            assert request(code, 'phone', {'code': ' abc123 '})[1] == {'state': 'pairing', 'message': 'Checking the code…'}
            wait_for(lambda: status(sent['commandId']), lambda value: tvs.googletv.launched)
            assert request(code, 'phone', {'code': 'ABC123'})[0] == 409, 'no code is wanted any more'
            assert tvs.googletv.launched == ['10.23.45.14'] and tvs.googletv.pairings[0].closed
            assert app.one("SELECT credential FROM cast_tv_links WHERE platform='googletv'")['credential'] == 'client-fingerprint'
            register('cc', 'Google TV', 'googletv', '10.23.45.14', google_tv)
            command = request('/api/cast/receiver/poll', 'cc', google_tv)[1]['command']
            request('/api/cast/receiver/poll', 'cc', {**google_tv, 'ack': command['id']})
            assert status(sent['commandId'])['state'] == 'delivered'
            app.casting.states.clear()
            app.casting.clock = lambda: baseline + 300
            assert listed()['Google TV']['detail'] == 'TV is on. Reel will open on it.'
            sent = request('/api/cast/play', 'phone', {'deviceId': google_tv['id'], 'itemId': 'movie'})[1]
            wait_for(lambda: status(sent['commandId']), lambda value: len(tvs.googletv.launched) == 2)
            assert len(tvs.googletv.pairings) == 1, 'paired once'
            check('Google TV: paired once with the code from the TV, then opened directly; mistyped codes can be retried')

            # A signed-out TV cannot collect a cast, so Reel is not opened for it.
            app.write('DELETE FROM sessions WHERE token=?', (digest('lg'),))
            rows = listed()
            assert not rows['LG TV']['available'] and 'Sign back in' in rows['LG TV']['detail']
            assert request('/api/cast/play', 'phone', {'deviceId': lg['id'], 'itemId': 'movie'})[0] == 409
            # Forgetting a TV forgets its address too.
            assert request('/api/cast/devices/' + roku['id'], 'phone', {}, method='DELETE')[0] == 200
            assert app.one('SELECT COUNT(*) AS n FROM cast_receiver_hosts WHERE receiver_id=?', (roku['id'],))['n'] == 0
            assert listed('other') == {}
            check('A signed-out TV is not opened, and a forgotten TV loses its saved address')

            # Rolling back to an earlier Reel still reads the receivers table unchanged.
            columns = [row['name'] for row in app.rows('PRAGMA table_info(cast_receivers)')]
            assert columns == ['id', 'user_id', 'session_token', 'token_hash', 'name', 'kind', 'last_seen'], columns
            check('The receivers table keeps its 2.5 columns; addresses and TV keys live in their own tables')
            print('Casting launch: %d checks passed.' % checks)
        finally:
            if httpd:
                httpd.shutdown()
                httpd.server_close()
            app.close()


if __name__ == '__main__':
    main()
