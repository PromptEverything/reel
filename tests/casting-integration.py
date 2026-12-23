"""Exercise the local cast inbox over HTTP using disposable data and sessions."""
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
from server import Artwork, Reel, Server, digest


def main():
    with tempfile.TemporaryDirectory(prefix='casting-integration-') as temporary:
        with mock.patch.object(Artwork, 'start_upgrade'):
            app = Reel(pathlib.Path(temporary) / 'data')
        httpd = None
        try:
            # Separate phone / TV sessions on one profile and another profile.
            for user in ('family', 'guest'):
                app.write('INSERT INTO users VALUES (?,?,?,0)', (user, user, 'unused'))
            for token, user in [('phone', 'family'), ('tv', 'family'), ('other', 'guest'), ('renewed', 'family')]:
                app.write('INSERT INTO sessions VALUES (?,?,?,?)', (digest(token), user, token + '-csrf', time.time() + 3600))
            for index, kind in enumerate(('movies', 'tv', 'music', 'audiobooks'), 1):
                app.write('INSERT INTO libraries(id,name,path,kind) VALUES (?,?,?,?)', (index, kind, temporary + '/' + kind, kind))
                app.write('INSERT INTO items(id,library_id,path,title,series,episode,duration,unavailable) VALUES (?,?,?,?,?,?,?,0)',
                          (kind, index, temporary + '/' + kind + '/title.mp4', kind, 'Example' if kind == 'tv' else '', 1 if kind == 'tv' else 0, 120))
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
                    with urllib.request.urlopen(req, timeout=5) as response:
                        return response.status, json.loads(response.read())
                except urllib.error.HTTPError as error:
                    return error.code, json.loads(error.read())

            register = '/api/cast/receiver/register'
            poll = '/api/cast/receiver/poll'
            play = '/api/cast/play'
            devices = '/api/cast/devices'
            assert request(devices, token='missing')[0] == 401
            assert request(register, 'tv', {'name': 'LG TV', 'kind': 'lg'}, {'X-Reel-CSRF': 'wrong'})[0] == 403
            assert request(register, 'tv', {'name': 'LG TV', 'kind': 'lg'}, {'Origin': 'https://evil.example.invalid'})[0] == 403
            assert request(register, 'tv', {'name': 'LG TV', 'kind': 'lg'}, {'X-Reel-Request': ''})[0] == 403
            status, lg = request(register, 'tv', {'name': 'LG TV', 'kind': 'lg'})
            assert status == 201 and set(lg) == {'id', 'token'}, (status, lg)
            status, roku = request(register, 'tv', {'name': 'Roku TV', 'kind': 'roku'})
            assert status == 201
            status, listed = request(devices)
            assert status == 200 and len(listed['devices']) == 2
            assert all(row['available'] and row['launch'] is False and set(row) == {'id', 'name', 'kind', 'available', 'launch', 'detail'} for row in listed['devices'])
            assert lg['token'] not in json.dumps(listed) and app.one('SELECT token_hash FROM cast_receivers WHERE id=?', (lg['id'],))['token_hash'] != lg['token']
            assert request(devices, 'other') == (200, {'devices': []})

            command = {'deviceId': lg['id'], 'itemId': 'movies', 'position': 42}
            assert request(play, 'other', command)[0] == 404
            assert request(poll, 'other', lg)[0] == 404
            app.write('INSERT INTO cast_receiver_shares VALUES (?,?)', (lg['id'], 'guest'))
            shared = request(devices, 'other')[1]['devices']
            assert [row['id'] for row in shared] == [lg['id']] and shared[0]['available']
            assert request(play, 'other', {**command, 'deviceId': roku['id']})[0] == 404
            assert request(poll, 'other', lg)[0] == 404
            assert request(register, 'other', {**lg, 'kind': 'lg', 'name': 'Rename'})[0] == 404
            assert request(devices + '/' + lg['id'], 'other', {}, method='DELETE')[0] == 404
            status, shared_cast = request(play, 'other', command)
            assert status == 200
            expected = {'id': shared_cast['commandId'], 'itemId': 'movies', 'position': 42}
            assert request(poll, 'tv', lg)[1]['command'] == expected
            assert request(poll, 'tv', {**lg, 'ack': expected['id']})[1]['accepted'] == expected['id']
            app.write('DELETE FROM cast_receiver_shares WHERE receiver_id=? AND viewer_id=?', (lg['id'], 'guest'))
            assert request(devices, 'other') == (200, {'devices': []})
            assert request(play, 'other', command)[0] == 404
            assert request(poll, 'tv', {**lg, 'token': 'wrong-token-that-is-long-enough'})[0] == 403
            assert request(poll, 'phone', lg)[0] == 409
            assert request(play, 'phone', command, {'X-Reel-CSRF': 'wrong'})[0] == 403
            assert request(play, 'phone', {**command, 'itemId': 'missing'})[0] == 404
            for audio in ('music', 'audiobooks'):
                assert request(play, 'phone', {**command, 'itemId': audio})[0] == 400
            for value in (float('nan'), float('inf'), -float('inf'), True, '1', {}, 10 ** 400):
                assert request(play, 'phone', {**command, 'position': value})[0] == 400

            status, sent = request(play, 'phone', command)
            assert status == 200 and sent['ok'] and sent['message'] == 'Sent to LG TV'
            status, delivery = request(poll, 'tv', lg)
            expected = {'id': sent['commandId'], 'itemId': 'movies', 'position': 42}
            assert status == 200 and delivery == {'command': expected, 'accepted': None}
            assert request(poll, 'tv', lg)[1] == delivery, 'unacknowledged delivery must retry'
            assert request(poll, 'tv', roku)[1]['command'] is None, 'other TV must not receive it'
            ack = {**lg, 'ack': sent['commandId']}
            assert request(poll, 'tv', ack)[1] == {'command': None, 'accepted': sent['commandId']}
            assert request(poll, 'tv', ack)[1] == {'command': None, 'accepted': sent['commandId']}, 'ack retry must be idempotent'
            assert request(poll, 'tv', lg)[1]['command'] is None

            old = request(play, 'phone', command)[1]
            newer = request(play, 'phone', {**command, 'itemId': 'tv', 'position': 9999})[1]
            stale_ack = request(poll, 'tv', {**lg, 'ack': old['commandId']})[1]
            assert stale_ack['accepted'] is None and stale_ack['command'] == {'id': newer['commandId'], 'itemId': 'tv', 'position': 119}
            request(poll, 'tv', {**lg, 'ack': newer['commandId']})
            negative = request(play, 'phone', {**command, 'position': -500})[1]
            assert request(poll, 'tv', lg)[1]['command']['position'] == 0

            # A TV that reconnects before collecting a waiting selection (its page became
            # visible again) still receives it; the phone has already been told it was sent.
            assert request(register, 'tv', {**lg, 'name': 'LG TV', 'kind': 'lg'}) == (201, lg)
            assert request(poll, 'tv', lg)[1]['command']['id'] == negative['commandId'], 'reconnecting must not empty the inbox'

            # Advance the broker clock without sleeping or changing login validity.
            baseline = time.time()
            app.casting.clock = lambda: baseline + 31
            expired = request(poll, 'tv', {**lg, 'ack': negative['commandId']})[1]
            assert expired == {'command': None, 'accepted': None}, 'expired command must never start late'
            online = request(devices)[1]['devices']
            assert next(row for row in online if row['id'] == lg['id'])['available']
            assert not next(row for row in online if row['id'] == roku['id'])['available']
            assert request(play, 'phone', {**command, 'deviceId': roku['id']})[0] == 409

            # Logout immediately invalidates visibility and polling, preserving
            # the remembered label. Reconnection requires the receiver secret.
            assert request('/api/logout', 'tv', {})[0] == 200
            assert request(poll, 'tv', lg)[0] == 401
            assert all(not row['available'] for row in request(devices)[1]['devices'])
            assert request(register, 'renewed', {**lg, 'name': 'LG TV', 'kind': 'lg', 'token': 'bad'})[0] == 403
            status, rebound = request(register, 'renewed', {**lg, 'name': 'LG TV', 'kind': 'lg'})
            assert status == 201 and rebound == lg
            assert request(poll, 'renewed', lg)[1]['command'] is None

            # The saved registry and request queues have explicit resource limits.
            for i in range(6):
                assert request(register, 'renewed', {'name': 'Test TV ' + str(i), 'kind': 'web'})[0] == 201
            assert request(register, 'renewed', {'name': 'Overflow', 'kind': 'web'})[0] == 409
            assert request(devices + '/' + roku['id'], 'other', {}, method='DELETE')[0] == 404
            assert request(devices + '/' + roku['id'], 'phone', {}, method='DELETE')[0] == 200
            app.casting.clock = lambda: baseline + 100
            assert request(poll, 'renewed', lg)[0] == 200
            responses = [request(play, 'phone', command)[0] for _ in range(21)]
            assert responses[:20] == [200] * 20 and responses[-1] == 429, responses
            assert len(app.casting.pending) == 1

            # Reinitialization preserves registry labels, discards commands, and
            # requires a fresh heartbeat before a saved TV becomes available.
            from casting import Casting
            app.casting = Casting(app, app.casting.error)
            assert len(request(devices)[1]['devices']) == 7
            assert all(not row['available'] for row in request(devices)[1]['devices'])
            assert request(poll, 'renewed', lg)[1]['command'] is None
            print('Casting integration passed: auth/CSRF, per-TV sharing and revocation, receiver ownership, expiry, ack/retry, supersession, offline/reconnect, video-only media, bounds, persistence')
        finally:
            if httpd:
                httpd.shutdown()
                httpd.server_close()
            app.close()


if __name__ == '__main__':
    main()
