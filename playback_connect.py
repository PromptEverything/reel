"""Short-lived, account-scoped playback sessions and acknowledged handoffs."""
import hashlib
import math
import re
import secrets
import threading
import time


class PlaybackConnect:
    def __init__(self, error):
        self.error = error
        self.screens = {}
        self.lock = threading.RLock()

    def prune(self):
        now = time.monotonic()
        for key, row in list(self.screens.items()):
            if now - row['seen'] > 35:
                del self.screens[key]
            else:
                row['commands'] = [c for c in row['commands'] if c['expires'] > now]

    def lookup(self, user, key):
        row = self.screens.get(key) if isinstance(key, str) else None
        if not row or row['user'] != user['user_id']:
            raise self.error(404, 'That screen is no longer connected.')
        return row

    @staticmethod
    def clock(row):
        elapsed = time.monotonic() - row['seen'] if row['state'] == 'playing' else 0
        return min(row['duration'], row['position'] + elapsed)

    def poll(self, user, body):
        client = body.get('client', '')
        if not isinstance(client, str) or not re.fullmatch(r'[\w-]{1,90}', client):
            raise self.error(400, 'Invalid screen identifier.')
        key = hashlib.sha256((user['token'] + ':' + client).encode()).hexdigest()[:32]
        item = body.get('item') or ''
        state = body.get('state', 'idle')
        if state not in ('idle', 'playing', 'paused', 'loading') or not isinstance(item,str) or (item and not re.fullmatch('[a-f0-9]{32}', item)):
            raise self.error(400, 'Invalid playback state.')
        with self.lock:
            self.prune()
            if key not in self.screens and sum(r['user'] == user['user_id'] for r in self.screens.values()) >= 32:
                raise self.error(429, 'Too many connected screens.')
            row = self.screens.setdefault(key, dict(user=user['user_id'], commands=[], leader=None))
            row.update(name=str(body.get('name','Screen'))[:60], item=item, state=state,
                       seen=time.monotonic(), position=number(body.get('position')), duration=number(body.get('duration')),
                       audio=str(body.get('audio',''))[:20], subtitles=str(body.get('subtitles',''))[:80])
            queue = row['commands']
            if queue and body.get('ack') == queue[0]['id']:
                command = queue.pop(0)
                source = self.screens.get(command.get('from'))
                if source and source['item'] == command.get('item') and item == source['item'] and state in ('playing','paused'):
                    self.enqueue(source, 'stop', item=item)
                    source['leader'] = None
            leader = self.screens.get(row['leader'])
            sync = None
            if leader and leader['state'] in ('playing', 'paused') and leader['item']:
                sync = dict(item=leader['item'], position=self.clock(leader), state=leader['state'])
            elif not leader or leader['state'] == 'idle':
                row['leader'] = None
            return dict(id=key, command=queue[0] if queue else None, sync=sync)

    def list(self, user):
        with self.lock:
            self.prune()
            return [dict(id=k, name=r['name'], item=r['item'], state=r['state'], position=self.clock(r),
                         duration=r['duration'], audio=r['audio'], subtitles=r['subtitles'], leader=r['leader'])
                    for k,r in self.screens.items() if r['user'] == user['user_id']]

    def enqueue(self, row, action, **fields):
        if len(row['commands']) >= 12:
            raise self.error(409, 'This screen is still handling earlier commands.')
        row['commands'].append(dict(id=secrets.token_hex(10), action=action, expires=time.monotonic()+30, **fields))

    def control(self, user, body):
        with self.lock:
            self.prune()
            row = self.lookup(user, body.get('screen'))
            action = body.get('action')
            if action == 'leave':
                row['leader'] = None
            elif action in ('move','join'):
                dest = self.lookup(user, body.get('to'))
                if row is dest or not row['item'] or row['state'] not in ('playing','paused'):
                    raise self.error(409, 'Choose a playing source and a different destination.')
                if action == 'join' and row['leader']:
                    raise self.error(409, 'Select the leading screen.')
                self.enqueue(dest, 'open', item=row['item'], position=self.clock(row), paused=row['state']=='paused',
                             **({'from':body['screen']} if action == 'move' else {}))
                dest['leader'] = body['screen'] if action == 'join' else None
            elif action in ('play','pause','next','seek','audio','subtitles') and row['item']:
                if row['leader'] and action in ('play','pause','next','seek'):
                    row = self.lookup(user, row['leader'])
                self.enqueue(row, action, item=row['item'], value=number(body.get('value')) if action=='seek' else str(body.get('value',''))[:80])
            else:
                raise self.error(400, 'Choose an available playback control.')
            return {'ok':True}


def number(value):
    if type(value) in (float,int) and math.isfinite(value):
        return min(10**7, max(0, value))
    return 0
