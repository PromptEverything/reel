"""Authenticated, local Reel TV receiver inboxes.

Receivers keep their own normal Reel login and fetch the media themselves. A
phone can submit a catalogue ID to its own receivers and those shared with it.
No network destinations, media URLs, or login credentials cross the inbox.

A receiver whose TV is switched on but showing another app can still be chosen:
the cast waits in its inbox while tv_control opens Reel on that TV, at the
private address its receiver last connected from, and Reel collects it there.
"""
from __future__ import annotations

import collections
import concurrent.futures
import hashlib
import hmac
import logging
import math
import re
import secrets
import threading
import time

import tv_control

LOG = logging.getLogger('reel')


class Casting:
    ONLINE_SECONDS = 15
    COMMAND_SECONDS = 30
    LAUNCH_SECONDS = 90   # For a TV to open Reel and collect the cast once it has been told to.
    CODE_SECONDS = 180    # For someone to type the code a Google TV device shows while pairing.
    STATE_SECONDS = 5     # A TV's on/off answer is reused this long.
    RECORD_SECONDS = 600
    MAX_DEVICES_PER_USER = 8
    MAX_DEVICES = 256
    MAX_OPENING = 8
    KINDS = ('roku', 'lg', 'web', 'googletv')
    LAUNCHABLE = ('roku', 'lg', 'googletv')
    FINAL = ('delivered', 'failed', 'expired')
    # Used for sender discovery and playback only. Receiver operations require ownership.
    CAN_CAST = ('(r.user_id=:user_id OR EXISTS (SELECT 1 FROM cast_receiver_shares g '
                'WHERE g.receiver_id=r.id AND g.viewer_id=:user_id))')

    def __init__(self, app, error_type, clock=None, tv=None):
        self.app = app
        self.error = error_type
        self.clock = clock or time.time
        self.tv = tv or tv_control.TVControl(app.data / 'tv-remote')
        self.pending = {}
        self.accepted = {}
        self.launches = {}   # command id -> what the person casting sees while a TV opens Reel
        self.opening = {}    # device id -> command id, while a launch is running
        self.states = {}     # (platform, address) -> (monotonic time, state)
        self.state_lock = threading.Lock()
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=6, thread_name_prefix='reel-tv-state')
        self.rates = collections.OrderedDict()
        with app.db_lock, app.db:
            app.db.execute('''CREATE TABLE IF NOT EXISTS cast_receivers(
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                session_token TEXT REFERENCES sessions(token) ON DELETE SET NULL,
                token_hash TEXT NOT NULL,
                name TEXT NOT NULL,
                kind TEXT NOT NULL,
                last_seen REAL NOT NULL DEFAULT 0)''')
            app.db.execute('CREATE INDEX IF NOT EXISTS cast_receiver_user ON cast_receivers(user_id)')
            app.db.execute('''CREATE TABLE IF NOT EXISTS cast_receiver_shares(
                receiver_id TEXT NOT NULL REFERENCES cast_receivers(id) ON DELETE CASCADE,
                viewer_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                PRIMARY KEY(receiver_id, viewer_id))''')
            # Separate tables, so an earlier Reel still reads cast_receivers unchanged.
            app.db.execute('''CREATE TABLE IF NOT EXISTS cast_receiver_hosts(
                receiver_id TEXT PRIMARY KEY REFERENCES cast_receivers(id) ON DELETE CASCADE,
                address TEXT NOT NULL)''')
            app.db.execute('''CREATE TABLE IF NOT EXISTS cast_tv_links(
                platform TEXT NOT NULL,
                address TEXT NOT NULL,
                credential TEXT NOT NULL,
                PRIMARY KEY(platform, address))''')
            # A restart never makes a remembered, disconnected TV look online.
            app.db.execute('UPDATE cast_receivers SET last_seen=0')

    @staticmethod
    def _hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def _identifier(self, value, label):
        if not isinstance(value, str) or not 1 <= len(value) <= 128:
            raise self.error(400, 'Choose a valid ' + label + '.')
        return value

    def _prune(self, now):
        for mapping in (self.pending, self.accepted):
            for key, value in list(mapping.items()):
                if value['expires'] <= now:
                    del mapping[key]
        for key, record in list(self.launches.items()):
            if record['created'] + self.RECORD_SECONDS <= now and self.opening.get(record['device_id']) != key:
                del self.launches[key]

    def _rate(self, user, action, limit, seconds=60):
        now = self.clock()
        key = (user['user_id'], action)
        hits = self.rates.setdefault(key, collections.deque())
        self.rates.move_to_end(key)
        while hits and hits[0] <= now - seconds:
            hits.popleft()
        if len(hits) >= limit:
            raise self.error(429, 'Too many cast requests. Wait a moment and try again.')
        hits.append(now)
        while len(self.rates) > 1024:
            self.rates.popitem(last=False)

    def _receiver(self, user, device_id, *, for_cast=False):
        access = self.CAN_CAST if for_cast else 'r.user_id=:user_id'
        receiver = self.app.one('SELECT r.*,s.expires AS session_expires,h.address FROM cast_receivers r '
                                'LEFT JOIN sessions s ON s.token=r.session_token '
                                'LEFT JOIN cast_receiver_hosts h ON h.receiver_id=r.id WHERE r.id=:device_id AND ' + access,
                                {'device_id': device_id, 'user_id': user['user_id']})
        if not receiver:
            raise self.error(404, 'TV not found for this profile.')
        return receiver

    def _proof(self, receiver, token):
        if not isinstance(token, str) or not 20 <= len(token) <= 128 or not hmac.compare_digest(receiver['token_hash'], self._hash(token)):
            raise self.error(403, 'Reconnect this TV to Reel.')

    def _online(self, receiver, now):
        return bool(self._signed_in(receiver, now) and receiver['last_seen'] > now - self.ONLINE_SECONDS)

    @staticmethod
    def _signed_in(receiver, now):
        return bool(receiver['session_expires'] and receiver['session_expires'] > now)

    def _target(self, receiver, now):
        """(platform, address) when Reel can be opened on this receiver's TV."""
        address = tv_control.lan_address(receiver['address'])
        if receiver['kind'] in self.LAUNCHABLE and address and self._signed_in(receiver, now):
            return receiver['kind'], address
        return None

    def _link(self, platform, address):
        row = self.app.one('SELECT credential FROM cast_tv_links WHERE platform=? AND address=?', (platform, address))
        return row['credential'] if row else None

    def _save_link(self, platform, address, credential):
        with self.app.db_lock, self.app.db:
            if credential:
                self.app.db.execute('INSERT INTO cast_tv_links VALUES (?,?,?) ON CONFLICT(platform,address) '
                                    'DO UPDATE SET credential=excluded.credential', (platform, address, credential))
            else:
                self.app.db.execute('DELETE FROM cast_tv_links WHERE platform=? AND address=?', (platform, address))

    # ---------------------------------------------------------------- TV state

    def _probe(self, platform, address, paired):
        try:
            if platform == 'roku':
                state = self.tv.roku.state(address)
            elif platform == 'lg':
                state = self.tv.lg.state(address)
            else:
                state = self.tv.googletv.state(address, paired)
        except Exception:
            LOG.exception('TV state check failed')
            state = 'unreachable'
        with self.state_lock:
            self.states[platform, address] = (time.monotonic(), state)
        return state

    def _states(self, targets):
        """{(platform, address): 'on' | 'pair' | 'off' | 'unreachable'}, checked together, briefly."""
        results, futures, now = {}, {}, time.monotonic()
        with self.state_lock:
            for platform, address, paired in targets:
                cached = self.states.get((platform, address))
                if cached and now - cached[0] < self.STATE_SECONDS:
                    results[platform, address] = cached[1]
        for platform, address, paired in targets:
            if (platform, address) not in results and (platform, address) not in futures:
                futures[platform, address] = self.pool.submit(self._probe, platform, address, paired)
        if futures:
            done, _ = concurrent.futures.wait(futures.values(), timeout=4)
            for key, future in futures.items():
                results[key] = future.result() if future in done else 'unreachable'
        return results

    def _describe(self, row, now, state, paired):
        if self._online(row, now):
            return True, False, 'Ready to play'
        if state is None:
            if not self._signed_in(row, now):
                return False, False, 'Sign back in to the TV’s Reel account, then refresh.'
            return False, False, 'Open Reel on this TV, then refresh.'
        if state == 'on':
            if row['kind'] == 'lg' and not paired:
                return True, True, 'TV is on. Reel will open on it. The first time, allow the connection on the TV.'
            return True, True, 'TV is on. Reel will open on it.'
        if state == 'pair':
            return True, True, 'TV is on. Reel will open on it. The first time, enter the code the TV shows.'
        if state == 'off':
            return False, False, 'TV is off or asleep. Turn it on, then refresh.'
        return False, False, 'Not responding. Turn the TV on, or open Reel on it, then refresh.'

    def devices(self, user):
        now = self.clock()
        with self.app.db_lock:
            self._prune(now)
            rows = self.app.rows('SELECT r.id,r.user_id,r.name,r.kind,r.last_seen,s.expires AS session_expires,h.address '
                                 'FROM cast_receivers r LEFT JOIN sessions s ON s.token=r.session_token '
                                 'LEFT JOIN cast_receiver_hosts h ON h.receiver_id=r.id '
                                 'WHERE ' + self.CAN_CAST + ' ORDER BY r.name COLLATE NOCASE,r.id', {'user_id': user['user_id']})
            links = {(row['platform'], row['address']) for row in self.app.rows('SELECT platform,address FROM cast_tv_links')}
        targets = {}
        for row in rows:
            target = None if self._online(row, now) else self._target(row, now)
            if target:
                targets[row['id']] = target
        # TVs are asked outside the database lock: a TV that is off makes its check wait.
        states = self._states({(*target, target in links) for target in targets.values()})
        devices = []
        for row in rows:
            target = targets.get(row['id'])
            available, launch, detail = self._describe(row, now, states.get(target) if target else None, target in links)
            if row['user_id'] != user['user_id'] and available:
                detail += ' · Progress saves to the TV’s account.'
            devices.append(dict(id=row['id'], name=row['name'], kind=row['kind'], available=available, launch=launch, detail=detail))
        return {'devices': devices}

    # ------------------------------------------------------------ TV receivers

    def register(self, user, data, address=None):
        name, kind = data.get('name'), data.get('kind')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60 or any(ord(char) < 32 for char in name):
            raise self.error(400, 'Give this TV a name between 1 and 60 characters.')
        if kind not in self.KINDS:
            raise self.error(400, 'Choose a supported Reel TV receiver.')
        address = tv_control.lan_address(address)
        now = self.clock()
        with self.app.db_lock, self.app.db:
            self._rate(user, 'register', 30)
            if data.get('id') or data.get('token'):
                device_id = self._identifier(data.get('id'), 'TV')
                receiver = self._receiver(user, device_id)
                self._proof(receiver, data.get('token'))
                # Retain the capability on reconnect so retrying a lost response
                # cannot strand the receiver with a rotated, unknown token.
                token = data['token']
                self.app.db.execute('UPDATE cast_receivers SET session_token=?,name=?,kind=?,last_seen=? WHERE id=?',
                                    (user['token'], name.strip(), kind, now, device_id))
                # A TV also reconnects when its page becomes visible again. A selection that is
                # still waiting was made for this TV and profile moments ago, so it stays in
                # the inbox until it is delivered or expires; one already handed over does not.
                self.accepted.pop(device_id, None)
            else:
                count = self.app.one('SELECT COUNT(*) AS count FROM cast_receivers WHERE user_id=?', (user['user_id'],))['count']
                total = self.app.one('SELECT COUNT(*) AS count FROM cast_receivers')['count']
                if count >= self.MAX_DEVICES_PER_USER or total >= self.MAX_DEVICES:
                    raise self.error(409, 'The saved TV limit has been reached. Remove an unused TV before adding another.')
                device_id, token = secrets.token_hex(16), secrets.token_urlsafe(32)
                self.app.db.execute('INSERT INTO cast_receivers VALUES (?,?,?,?,?,?,?)',
                                    (device_id, user['user_id'], user['token'], self._hash(token), name.strip(), kind, now))
            if address:
                # Where this TV can be reached to open Reel later: the address it connected from.
                self.app.db.execute('INSERT INTO cast_receiver_hosts VALUES (?,?) ON CONFLICT(receiver_id) '
                                    'DO UPDATE SET address=excluded.address', (device_id, address))
            waiting = self.pending.get(device_id)
            record = self.launches.get(waiting['id']) if waiting else None
            if record and record['launched'] and record['state'] not in self.FINAL:
                record.update(state='opening', message='Reel is open on ' + record['name'] + '. Starting your title…')
            return {'id': device_id, 'token': token}

    def poll(self, user, data):
        device_id = self._identifier(data.get('id'), 'TV')
        now = self.clock()
        with self.app.db_lock, self.app.db:
            receiver = self._receiver(user, device_id)
            self._proof(receiver, data.get('token'))
            if receiver['session_token'] != user['token']:
                raise self.error(409, 'Reconnect this TV after signing in again.')
            self._rate(user, 'poll:' + device_id, 30, 10)
            self._prune(now)
            self.app.db.execute('UPDATE cast_receivers SET last_seen=? WHERE id=?', (now, device_id))
            accepted = None
            ack = data.get('ack')
            if ack is not None:
                self._identifier(ack, 'cast command')
                command = self.pending.get(device_id)
                previous = self.accepted.get(device_id)
                if command and command['id'] == ack:
                    self.accepted[device_id] = {'id': ack, 'expires': now + self.COMMAND_SECONDS}
                    del self.pending[device_id]
                    accepted = ack
                    record = self.launches.get(ack)
                    if record and record['state'] not in self.FINAL:
                        record.update(state='delivered', message='Playing on ' + record['name'] + '.')
                        record['event'].set()  # Someone opened Reel by hand: stop waiting for a pairing code.
                elif previous and previous['id'] == ack:
                    accepted = ack
            command = self.pending.get(device_id)
            return {'command': {key: command[key] for key in ('id', 'itemId', 'position')} if command else None,
                    'accepted': accepted}

    # ------------------------------------------------------------------- casts

    def play(self, user, data):
        device_id = self._identifier(data.get('deviceId'), 'TV')
        item_id = self._identifier(data.get('itemId'), 'title')
        position = data.get('position', 0)
        try:
            valid_position = not isinstance(position, bool) and isinstance(position, (int, float)) and math.isfinite(position)
        except OverflowError:
            valid_position = False
        if not valid_position:
            raise self.error(400, 'Choose a valid playback position.')
        now = self.clock()
        with self.app.db_lock:
            self._rate(user, 'play', 20)
            self._prune(now)
            receiver = self._receiver(user, device_id, for_cast=True)
            online = self._online(receiver, now)
            target = None if online else self._target(receiver, now)
            if not online and not target:
                raise self.error(409, 'This TV is offline. Open Reel on it and check that the TV is signed in.')
            if target and device_id in self.opening:
                raise self.error(409, 'Reel is already opening on this TV. Wait a moment, then try again.')
            if target and len(self.opening) >= self.MAX_OPENING:
                raise self.error(429, 'Too many TVs are opening Reel at once. Wait a moment and try again.')
            item = self.app.item(item_id)
            if item['kind'] not in ('movies', 'tv'):
                raise self.error(400, 'Cast is available for movies and TV episodes.')
            if item.get('unavailable'):
                raise self.error(503, 'This media file is offline or unavailable. Check the NAS connection.')
            if target:
                self._rate(user, 'launch', 10)
            duration = item.get('duration') or 0
            duration = duration if isinstance(duration, (int, float)) and math.isfinite(duration) else 0
            position = min(max(0, position), max(0, duration - 1))
            command_id = secrets.token_hex(16)
            # One inbox slot per TV: a newer selection replaces an unaccepted one.
            self.pending[device_id] = dict(id=command_id, itemId=item_id, position=position,
                                           expires=now + (self.LAUNCH_SECONDS if target else self.COMMAND_SECONDS))
            if not target:
                return {'ok': True, 'message': 'Sent to ' + receiver['name'], 'commandId': command_id}
            record = dict(id=command_id, user_id=user['user_id'], device_id=device_id, name=receiver['name'],
                          platform=target[0], address=target[1], created=now, state='opening', launched=False,
                          message='Opening Reel on ' + receiver['name'] + '…', code=None, event=threading.Event())
            self.launches[command_id] = record
            self.opening[device_id] = command_id
            reply = {'ok': True, 'message': record['message'], 'commandId': command_id, 'launching': True}
        threading.Thread(target=self._launch, args=(record,), name='reel-tv-launch', daemon=True).start()
        return reply

    def _progress(self, record, state, message, until=None, launched=False):
        """Show a launch step and keep its cast waiting in the inbox for the step that follows."""
        now = self.clock()
        with self.app.db_lock:
            if record['state'] in self.FINAL:
                return False
            record.update(state=state, message=message, launched=record['launched'] or launched)
            command = self.pending.get(record['device_id'])
            if command and command['id'] == record['id']:
                command['expires'] = max(command['expires'], until or now + self.LAUNCH_SECONDS)
            return True

    def _finish(self, record, state, message):
        with self.app.db_lock:
            if record['state'] not in self.FINAL:
                record.update(state=state, message=message)
                command = self.pending.get(record['device_id'])
                if state == 'failed' and command and command['id'] == record['id']:
                    del self.pending[record['device_id']]

    def _launch(self, record):
        platform, address, name = record['platform'], record['address'], record['name']
        try:
            if platform == 'roku':
                state = self.tv.roku.state(address)
                if state == 'off':
                    raise tv_control.LaunchError(name + ' is off. Turn it on, then try again.')
                if state != 'on':
                    raise tv_control.LaunchError(name + ' is not answering. Check that it is on, then try again.')
                self.tv.roku.launch(address)
            elif platform == 'lg':
                key = self._link('lg', address)
                prompt = (name + ' is asking whether to allow a connection. Choose Allow on the TV with its remote. '
                          'It asks only the first time.')
                new_key = self.tv.lg.launch(address, key, lambda: self._progress(record, 'allow', prompt))
                if new_key != key:
                    self._save_link('lg', address, new_key)
            else:
                try:
                    self.tv.googletv.launch(address)
                except tv_control.NeedsPairing:
                    self._save_link('googletv', address, None)
                    self._pair(record, address)
                    self.tv.googletv.launch(address)
            self._progress(record, 'opening', 'Reel is opening on ' + name + '…', launched=True)
        except tv_control.LaunchError as error:
            self._finish(record, 'failed', str(error))
        except Exception:
            LOG.exception('Opening Reel on a TV failed')
            self._finish(record, 'failed', 'Reel could not be opened on ' + name + '. Try again.')
        finally:
            with self.app.db_lock:
                if self.opening.get(record['device_id']) == record['id']:
                    del self.opening[record['device_id']]

    def _pair(self, record, address):
        pairing = self.tv.googletv.pair(address)
        try:
            deadline = time.monotonic() + self.CODE_SECONDS
            message = 'Enter the code shown on ' + record['name'] + '.'
            for _ in range(5):
                with self.app.db_lock:
                    record['code'] = None
                    record['event'].clear()
                if not self._progress(record, 'code', message, until=self.clock() + self.CODE_SECONDS + self.LAUNCH_SECONDS):
                    raise tv_control.LaunchError('This cast was cancelled.')
                record['event'].wait(max(0, deadline - time.monotonic()))
                with self.app.db_lock:
                    code = record['code']
                if not code:
                    raise tv_control.LaunchError('No code was entered in time. Cast again to get a new code on the TV.')
                if pairing.finish(code):
                    break
                message = 'That code does not match. Check the code on the TV and enter it again.'
            else:
                raise tv_control.LaunchError('The code did not match. Cast again to get a new code on the TV.')
        finally:
            pairing.close()
        self._save_link('googletv', address, self.tv.googletv.fingerprint())
        self._progress(record, 'opening', 'Paired. Opening Reel on ' + record['name'] + '…')

    def _record(self, user, command_id):
        record = self.launches.get(self._identifier(command_id, 'cast'))
        if not record or record['user_id'] != user['user_id']:
            raise self.error(404, 'This cast is no longer available.')
        return record

    def launch_status(self, user, command_id):
        now = self.clock()
        with self.app.db_lock:
            self._prune(now)
            record = self._record(user, command_id)
            command = self.pending.get(record['device_id'])
            if record['state'] not in self.FINAL and not (command and command['id'] == record['id']):
                if record['launched']:
                    record.update(state='expired', message='Reel opened on ' + record['name'] + ' but did not start the title. '
                                  'Check that the TV is signed in to its Reel account, then try again.')
                else:
                    record.update(state='expired', message='This cast was replaced or timed out. Try again.')
            return {'state': record['state'], 'message': record['message']}

    def launch_code(self, user, command_id, data):
        code = data.get('code')
        code = code.strip().upper() if isinstance(code, str) else ''
        if not re.fullmatch(r'[0-9A-F]{6}', code):
            raise self.error(400, 'Enter the 6 letters and numbers shown on the TV.')
        with self.app.db_lock:
            self._rate(user, 'code', 15)
            record = self._record(user, command_id)
            if record['state'] != 'code':
                raise self.error(409, 'The TV is not waiting for a code.')
            record.update(code=code, state='pairing', message='Checking the code…')
            record['event'].set()
            return {'state': record['state'], 'message': record['message']}

    def forget(self, user, device_id):
        device_id = self._identifier(device_id, 'TV')
        with self.app.db_lock, self.app.db:
            self._receiver(user, device_id)
            self.app.db.execute('DELETE FROM cast_receivers WHERE id=? AND user_id=?', (device_id, user['user_id']))
            self.pending.pop(device_id, None)
            self.accepted.pop(device_id, None)
        return {'ok': True}
