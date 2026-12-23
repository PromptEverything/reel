const {test} = require('node:test');
const assert = require('node:assert/strict');
const {create} = require('../tv-companion/web/cast-receiver.js');
const flush = () => new Promise(resolve => setImmediate(resolve));
function fixture(responses) {
  const calls = [], plays = [], timers = [], storage = new Map();
  const receiver = create({name:'LG TV',kind:'lg',
    storage:{getItem:key => storage.get(key),setItem:(key,value) => storage.set(key,value),removeItem:key => storage.delete(key)},
    api:async (path, method, body) => { calls.push({path,body}); const next = responses.shift(); if (next instanceof Error) throw next; return typeof next === 'function' ? next() : next; },
    play:async (...args) => plays.push(args),setTimeout:callback => (timers.push(callback),timers.length),clearTimeout:() => {}
  });
  return {receiver,calls,plays,timers,storage};
}
const identity = {id:'receiver',token:'private-token'};
const command = {id:'command',itemId:'movie',position:123};
test('acknowledges the selected title before playing and keeps one poll loop', async () => {
  const f = fixture([identity,{command},{accepted:'command'},{command:null}]);
  f.receiver.start('viewer-a'); await flush();
  assert.deepEqual(f.plays.map(args => args.slice(0,2)),[['movie',123]]);
  assert.equal(f.calls[2].body.ack,'command');
  assert.deepEqual(JSON.parse(f.storage.get('reel-cast-receiver-viewer-a')),identity);
  f.timers.shift()(); await flush();
  assert.equal(f.calls.filter(c => c.path.endsWith('/register')).length,1);
  assert.equal(f.timers.length,1);
});
test('does not play expired or superseded commands', async () => {
  const f = fixture([identity,{command},{accepted:null}]);
  f.receiver.start('viewer-a'); await flush(); assert.equal(f.plays.length,0);
});
test('a repeated delivered command does not restart playback', async () => {
  const f = fixture([identity,{command},{accepted:'command'},{command}]);
  f.receiver.start('viewer-a'); await flush(); f.timers.shift()(); await flush();
  assert.equal(f.plays.length,1); assert.equal(f.calls.length,4);
});
test('sign out discards an in-flight command', async () => {
  let release; const pending = new Promise(resolve => { release=resolve; });
  const f = fixture([identity,() => pending]);
  f.receiver.start('viewer-a'); await flush(); f.receiver.stop(); release({command}); await flush();
  assert.equal(f.plays.length,0); assert.equal(f.timers.length,0);
});
test('reconnects with the saved account identity after a session change', async () => {
  const conflict = Object.assign(Error('session'),{status:409});
  const f = fixture([identity,conflict,identity,{command:null}]);
  f.receiver.start('viewer-a'); await flush(); f.timers.shift()(); await flush();
  assert.deepEqual(f.calls[2].body,{name:'LG TV',kind:'lg',...identity});
});
test('expired authentication stops heartbeats', async () => {
  const f = fixture([Object.assign(Error('sign in'),{status:401})]);
  f.receiver.start('viewer-a'); await flush(); assert.equal(f.timers.length,0);
});
test('failed acknowledgment does not start playback and can safely retry', async () => {
  const f = fixture([identity,{command},Error('network'),{accepted:'command'}]);
  f.receiver.start('viewer-a'); await flush(); assert.equal(f.plays.length,0);
  f.timers.shift()(); await flush(); assert.equal(f.plays.length,1);
  assert.equal(f.calls[3].body.ack,'command');
});
test('a forgotten receiver registers afresh, while an older server stops polling', async () => {
  const gone = Object.assign(Error('gone'),{status:404});
  const f = fixture([identity,gone,identity,{command:null}]);
  f.receiver.start('viewer-a'); await flush(); f.timers.shift()(); await flush();
  assert.deepEqual(f.calls[2].body,{name:'LG TV',kind:'lg'});
  const old = fixture([gone]); old.receiver.start('viewer-a'); await flush();
  assert.equal(old.timers.length,0);
});
test('playback receives a lifecycle guard that becomes false on sign out', async () => {
  const f = fixture([identity,{command},{accepted:'command'}]);
  f.receiver.start('viewer-a'); await flush();
  const current = f.plays[0][2]; assert.equal(current(),true);
  f.receiver.stop(); assert.equal(current(),false);
});
test('invalid saved identity is cleared before registering again', async () => {
  const f = fixture([identity,Object.assign(Error('identity'),{status:403}),identity,{command:null}]);
  f.receiver.start('viewer-a'); await flush(); f.timers.shift()(); await flush();
  assert.deepEqual(f.calls[2].body,{name:'LG TV',kind:'lg'});
});
