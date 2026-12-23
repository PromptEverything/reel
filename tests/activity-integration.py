"""Playback activity across household sessions, using a disposable Reel server."""
import importlib.util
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
    with tempfile.TemporaryDirectory(prefix='activity-') as temporary:
        with mock.patch.object(Artwork, 'start_upgrade'):
            app = Reel(pathlib.Path(temporary) / 'data')
        server = gateway = None
        try:
            for user, admin in [('parent', 1), ('kid', 0), ('sibling', 0)]:
                app.write('INSERT INTO users VALUES (?,?,?,?)', (user, user, 'unused', admin))
                app.write('INSERT INTO sessions VALUES (?,?,?,?)', (digest(user), user, user+'-csrf', time.time()+3600))
            app.write('INSERT INTO libraries(id,name,path,kind) VALUES (1,?,?,?)', ('Movies', temporary+'/media', 'movies'))
            app.write('INSERT INTO items(id,library_id,path,title,series,duration) VALUES (?,?,?,?,?,?)',
                      ('movie', 1, temporary+'/media/movie.mp4', 'The Movie', '', 120))
            server = Server(('127.0.0.1', 0), app)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            spec = importlib.util.spec_from_file_location('reel_gateway', ROOT/'tv-companion'/'gateway.py')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            gateway = module.TVServer(('127.0.0.1', 0), 'http://127.0.0.1:'+str(server.server_port))
            threading.Thread(target=gateway.serve_forever, daemon=True).start()
            direct = 'http://127.0.0.1:'+str(server.server_port)
            tv = 'http://127.0.0.1:'+str(gateway.server_port)

            def request(origin, token='kid', body=None, headers=None):
                supplied = {'Cookie':'reel_session='+token}
                if body is not None:
                    supplied.update({'X-Reel-Request':'1', 'X-Reel-CSRF':token+'-csrf', 'Content-Type':'application/json'})
                supplied.update(headers or {})
                req = urllib.request.Request(origin+'/api/activity', headers=supplied,
                                             data=None if body is None else json.dumps(body).encode())
                try:
                    with urllib.request.urlopen(req, timeout=5) as response:
                        return response.status, json.loads(response.read())
                except urllib.error.HTTPError as error:
                    return error.code, json.loads(error.read())

            playing = {'clientId':'roku-one', 'sequence':1, 'state':'playing', 'device':'roku', 'itemId':'movie'}
            assert request(direct, 'missing')[0] == 401
            assert request(direct, 'kid', playing, {'X-Reel-CSRF':'bad'})[0] == 403
            assert request(direct, 'kid', {**playing, 'itemId':'missing'})[0] == 404
            assert request(direct, 'kid', {**playing, 'clientId':'../bad'})[0] == 400
            assert request(tv, 'kid', playing)[0] == 200, 'TV gateway must forward Roku reports'
            assert request(direct, 'parent')[1] == [{'device':'Roku TV','user':'kid','title':'The Movie',
                    'series':'','kind':'movies','state':'playing','updated':app.activity[(digest('kid'),'roku-one')]['updated']}]
            assert len(request(direct, 'kid')[1]) == 1
            assert request(direct, 'sibling')[1] == []
            assert request(direct, 'kid', {**playing, 'sequence':2, 'state':'paused'})[0] == 200
            assert request(direct, 'kid')[1][0]['state'] == 'paused'
            assert request(direct, 'kid', playing)[0] == 200
            assert request(direct, 'kid')[1][0]['state'] == 'paused', 'late reports must not overwrite a newer state'
            assert request(direct, 'kid', {**playing, 'sequence':3, 'state':'stopped'})[0] == 200
            assert request(direct, 'kid', {**playing, 'sequence':2})[0] == 200
            assert request(direct, 'parent')[1] == [], 'late play after stop must stay hidden'
            assert request(direct, 'kid', {**playing, 'sequence':4})[0] == 200
            app.activity[(digest('kid'),'roku-one')]['updated'] -= 46
            assert request(direct, 'parent')[1] == [], 'silent devices expire'
            assert request(direct, 'kid', {**playing, 'sequence':5})[0] == 200
            app.write('DELETE FROM sessions WHERE token=?', (digest('kid'),))
            assert request(direct, 'parent')[1] == [], 'signing out removes activity immediately'
            print('Playback activity integration passed.')
        finally:
            if gateway:
                gateway.shutdown();gateway.server_close()
            if server:
                server.shutdown();server.server_close()
            app.close()


if __name__ == '__main__':
    main()
