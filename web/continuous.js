(function (root) {
  'use strict';
  // One transition owns the player until the next selection is prepared.
  function Queue(options) {
    this.options = options; this.id = null; this.history = []; this.version = 0;
    this.busy = false; this.result = null; this.lookup = null;
  }
  Queue.prototype.set = function (id, reset) {
    ++this.version; this.id = id; this.result = null; this.lookup = null;
    if (reset) this.history = [];
    this.history = this.history.filter(function (value) { return value !== id; });
    this.history.push(id); this.history = this.history.slice(-32);
    this.notify();
  };
  Queue.prototype.clear = function () { this.set(null, true); this.history = []; };
  Queue.prototype.notify = function () { if (this.options.changed) this.options.changed(this); };
  Queue.prototype.load = function () {
    var queue = this, version = this.version;
    if (!this.id) return Promise.resolve(null);
    if (!this.lookup) this.lookup = this.options.fetch(this.id, this.history.slice()).then(function (value) {
      if (version !== queue.version) return null;
      queue.result = value && value.item && value.item.id !== queue.id ? value.item : null;
      queue.notify(); return queue.result;
    }).catch(function (error) { if (version === queue.version) { queue.lookup = null; queue.result = null; queue.notify(); } throw error; });
    return this.lookup;
  };
  Queue.prototype.advance = async function (finished) {
    if (!this.id || this.busy || this.options.blocked && this.options.blocked()) return false;
    var version = this.version; this.busy = true; this.notify();
    try {
      // Capture progress synchronously, but never make Next wait for a stalled
      // write. Each player serializes its own captured records in the background.
      Promise.resolve(this.options.save(!!finished)).catch(function () {});
      if (version !== this.version) return false;
      if (finished && !this.options.autoplay()) { this.options.message('Finished. Select Next to continue.'); return false; }
      var next = await this.load();
      if (version !== this.version) return false;
      if (!next) {
        this.lookup = null;
        this.options.message('Finished. No other media is available.'); return false;
      }
      await this.options.open(next.id); return true;
    } catch (error) { if (version === this.version) this.options.message('Could not load the next media. Press Next to retry.'); return false; }
    finally { this.busy = false; this.notify(); }
  };
  function preference(storage, key, value) {
    try { if (value === undefined) return storage.getItem(key) !== 'off'; storage.setItem(key,value ? 'on' : 'off'); } catch (e) {}
    return value === undefined ? true : value;
  }
  var api = {Queue:Queue, preference:preference};
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.ReelContinuous = api;
}(this));
