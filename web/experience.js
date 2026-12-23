/* The library is usable as soon as its controls are ready. Posters fill in
 * over their title fallbacks, even if the artwork server is slow. */
(() => {
  'use strict';
  const cover = document.querySelector('#reel-launch');
  if (!cover) return;
  function reveal() {
    clearTimeout(deadline);
    cover.remove();
    document.documentElement.classList.add('reel-launched');
    window.ReelLaunchReady = true;
  }
  const deadline = setTimeout(() => {
    if (!window.ReelAppReady) {
      const error = document.querySelector('#login-error');
      if (error && !document.querySelector('#auth').hidden) error.textContent = 'The server is taking longer than expected. Check your mesh VPN and your Windows server, then reload Reel.';
    }
    reveal();
  }, 9000);
  if (window.ReelAppReady) reveal();
  else window.addEventListener('reel:ready', reveal, { once: true });
  // An existing phone may supply its own player markup. Use the actual image
  // dimensions, so a portrait poster is never cropped into a wide backdrop.
  document.addEventListener('load', event => {
    const img = event.target;
    if (img.tagName !== 'IMG' || img.naturalWidth >= img.naturalHeight ||
        !img.matches('.reel-detail-art > img:not(.detail-cover)')) return;
    const cover = img.cloneNode();
    cover.className = 'detail-cover';
    img.classList.add('detail-wash');
    img.after(cover);
  }, true);
  // Keep the title visible even if a local or cached poster later becomes unreadable.
  document.addEventListener('error', event => {
    const img = event.target;
    if (img.tagName === 'IMG' && img.closest('.poster, .spotlight, .reel-detail-art')) img.remove();
  }, true);
})();

// Existing Android APKs bundle their own player CSS and script. The server can
// still give them the softer loading cover until a newly signed APK is installed.
(() => {
  const player = document.querySelector('#player');
  if (!document.documentElement.classList.contains('reel-android-player') ||
      !player?.classList.contains('reel-player-ready') ||
      player.dataset.reelPlayerUi === '2.1.2') return;
  const shell = document.querySelector('#player-shell');
  const message = document.querySelector('#player-message');
  const video = document.querySelector('#video');
  const show = () => shell.classList.add('reel-soft-loading');
  const hide = () => shell.classList.remove('reel-soft-loading');
  const sync = () => {
    if (!player.open) { hide(); return; }
    const text = message.textContent.trim();
    if (text === 'Preparing your video…') show();
    else if ((!text && video.paused) || text.startsWith('Press Play') ||
             text.startsWith('Couldn’t') || text.startsWith('The stream stopped')) hide();
  };
  new MutationObserver(sync).observe(player, { attributes: true, attributeFilter: ['open'] });
  new MutationObserver(sync).observe(message, { childList: true, characterData: true, subtree: true });
  video.addEventListener('playing', hide);
  video.addEventListener('error', hide);
  video.addEventListener('ended', hide);
  sync();
})();
