(function (root) {
  'use strict';
  function escape(value) { return String(value == null ? '' : value).replace(/[&<>"']/g, function (c) { return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]; }); }
  function duration(value) { var n = Math.max(0, Math.floor(Number(value) || 0)); return (n >= 3600 ? Math.floor(n / 3600) + ':' : '') + (n >= 3600 && Math.floor(n % 3600 / 60) < 10 ? '0' : '') + Math.floor(n % 3600 / 60) + ':' + ('0' + n % 60).slice(-2); }
  function clampPosition(value, total) { return Math.max(0, Math.min(Number(value) || 0, Math.max(0, (Number(total) || 0) - 1))); }
  function normalizeServer(value) { var url; try { url = new URL(String(value).trim()); } catch (e) { throw Error('Enter the TV companion URL including its port'); } if (!/^https?:$/.test(url.protocol) || url.username || url.password || url.search || url.hash || !/^\/?(?:tv\/?)?$/.test(url.pathname)) throw Error('Use your Reel TV companion address, without a password or extra path.'); return url.origin; }
  function safeMediaPath(value) { return typeof value === 'string' && /^\/api\/(art|items|hls)\/[a-zA-Z0-9_/-]+(?:\.m3u8)?(?:\?v=[a-f0-9]{1,64})?$/.test(value) ? value : ''; }
  function nextFocus(current, candidates, direction) {
    var vertical = direction === 'up' || direction === 'down', sign = direction === 'left' || direction === 'up' ? -1 : 1;
    var cx = current.left + current.width / 2, cy = current.top + current.height / 2, best = null, bestScore = Infinity;
    candidates.forEach(function (box) { var x = box.left + box.width / 2 - cx, y = box.top + box.height / 2 - cy, primary = (vertical ? y : x) * sign, cross = Math.abs(vertical ? x : y); if (primary <= 2) return; var overlap = vertical ? Math.abs(x) < (current.width + box.width) / 2 : Math.abs(y) < (current.height + box.height) / 2; var score = primary + cross * 2 + (overlap ? 0 : 10000); if (score < bestScore) { bestScore = score; best = box.id; } }); return best;
  }
  var api = {escape:escape, duration:duration, clampPosition:clampPosition, normalizeServer:normalizeServer, safeMediaPath:safeMediaPath, nextFocus:nextFocus};
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.ReelLogic = api;
}(this));
