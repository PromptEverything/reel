(function (root) {
  'use strict';
  // Receiver credentials belong to one Reel account and never leave this origin.
  function create(options) {
    var generation = 0, timer = null, identity = null, userId = '', lastPlayed = '', pendingCommand = null;
    var later = options.setTimeout || setTimeout, cancel = options.clearTimeout || clearTimeout;
    function saved(value) {
      try {
        var key = 'reel-cast-receiver-' + userId;
        if (value === undefined) return JSON.parse(options.storage.getItem(key) || 'null');
        if (value) options.storage.setItem(key, JSON.stringify(value));
        else options.storage.removeItem(key);
      } catch (e) {}
      return null;
    }
    function valid(value) { return value && typeof value.id === 'string' && typeof value.token === 'string'; }
    function stop() { ++generation; if (timer !== null) cancel(timer); timer = null; identity = null; pendingCommand = null; userId = ''; }
    function start(id) {
      stop(); userId = String(id); lastPlayed = ''; identity = saved();
      if (!valid(identity)) identity = null;
      tick(generation, true);
    }
    async function tick(mine, register) {
      if (mine !== generation || !userId) return;
      var again = true, registering = register || !identity;
      try {
        if (register || !identity) {
          var body = {name:options.name,kind:options.kind};
          if (identity) { body.id = identity.id; body.token = identity.token; }
          var registered = await options.api('/api/cast/receiver/register', 'POST', body);
          if (mine !== generation) return;
          if (!valid(registered)) throw Error('Invalid receiver registration');
          identity = {id:registered.id,token:registered.token}; saved(identity);
          register = false;
        }
        if (!pendingCommand) {
          var response = await options.api('/api/cast/receiver/poll', 'POST', identity);
          if (mine !== generation) return;
          pendingCommand = response.command;
        }
        var command = pendingCommand;
        if (command && typeof command.id === 'string' && typeof command.itemId === 'string' && command.id !== lastPlayed) {
          var accepted = await options.api('/api/cast/receiver/poll', 'POST', {id:identity.id,token:identity.token,ack:command.id});
          if (mine !== generation) return;
          pendingCommand = null;
          // Expired or superseded commands must not start playback after acknowledgment.
          if (accepted.accepted === command.id) {
            lastPlayed = command.id;
            await options.play(command.itemId, Math.max(0, Number(command.position) || 0), function () { return mine === generation; });
          }
        } else pendingCommand = null;
      } catch (error) {
        if (mine !== generation) return;
        if (error.status === 401 || error.status === 404 && registering && !identity) again = false;
        else if (error.status === 403 || error.status === 404) { identity = null; pendingCommand = null; saved(null); }
        else if (error.status === 409) { pendingCommand = null; register = true; }
      }
      if (mine === generation && again) timer = later(function () { tick(mine, register); }, 3000);
    }
    return {start:start,stop:stop};
  }
  root.ReelCastReceiver = {create:create};
  if (typeof module !== 'undefined' && module.exports) module.exports = root.ReelCastReceiver;
})(typeof window !== 'undefined' ? window : globalThis);
