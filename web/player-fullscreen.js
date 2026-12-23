/* Reel media UI, shared with the APK. Compatible with the app.js contract in
 * Reel 2.0.0+. Only the existing authenticated API is used; no native bridge.
 * Global function replacements let the bundled APK update an older server UI. */
(() => {
  'use strict';
  const VERSION = '2.1.4';
  const player = document.querySelector('#player');
  const shell = document.querySelector('#player-shell');
  const detail = document.querySelector('#detail');
  if (!player || !shell || !detail || typeof api !== 'function' || player.dataset.reelPlayerUi === VERSION) return;
  player.dataset.reelPlayerUi = VERSION;
  player.classList.add('reel-player-ready');
  detail.classList.add('reel-detail-ready');
  player.setAttribute('aria-label', 'Video player');
  detail.setAttribute('aria-label', 'Title details');
  const q = selector => shell.querySelector(selector);
  const fullscreen = q('#fullscreen'), controls = q('.player-controls'), header = q('.player-header');
  const message = q('#player-message'), playButton = q('#toggle-play'), seekBar = q('#seek');
  const icons = {
    play: '<path d="m9 5 11 7-11 7Z" fill="currentColor" stroke="none"/>',
    pause: '<path d="M8 5v14M16 5v14" stroke-width="4"/>',
    close: '<path d="m6 6 12 12M18 6 6 18"/>',
    back: '<path d="m14 5-7 7 7 7M7 12h14"/>',
    settings: '<path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="3" fill="#151b24"/><circle cx="16" cy="17" r="3" fill="#151b24"/>',
    subtitles: '<rect x="3" y="5" width="18" height="14" rx="3"/><path d="M6 11h4m3 0h5M6 15h7m3 0h2"/>',
    fullscreen: '<path d="M8 3H3v5m13-5h5v5M3 16v5h5m13-5v5h-5"/>',
    check: '<path d="m5 12 4 4L19 6"/>',
    chevron: '<path d="m9 5 7 7-7 7"/>',
    rewind: '<path d="M6 8a8 8 0 1 1-2 7M6 3v5H1"/><text x="12" y="16" text-anchor="middle" stroke="none" fill="currentColor" font-size="9" font-weight="600">15</text>',
    forward: '<path d="M18 8a8 8 0 1 0 2 7m-2-12v5h5"/><text x="12" y="16" text-anchor="middle" stroke="none" fill="currentColor" font-size="9" font-weight="600">15</text>'
  };
  const icon = name => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[name]}</svg>`;
  function button(id, label, glyph) {
    const node = document.createElement('button');
    node.id = id; node.className = 'icon'; node.type = 'button';
    node.setAttribute('aria-label', label); node.title = label; node.innerHTML = icon(glyph);
    return node;
  }
  q('#picture-fit')?.remove();
  q('#close-player').innerHTML = icon('close');
  header.append(q('#close-player'));
  q('#skip-back').innerHTML = icon('rewind');
  q('#skip-forward').innerHTML = icon('forward');
  fullscreen.innerHTML = icon('fullscreen');
  const transport = document.createElement('div');
  transport.className = 'reel-transport'; transport.setAttribute('aria-label', 'Playback controls');
  transport.append(q('#skip-back'), playButton, q('#skip-forward'));
  shell.append(transport);
  const settingsButton = button('player-settings', 'Playback settings', 'settings');
  const subtitleButton = button('subtitle-settings', 'Subtitles', 'subtitles');
  for (const node of [settingsButton, subtitleButton]) {
    node.setAttribute('aria-haspopup', 'dialog'); node.setAttribute('aria-controls', 'player-sheet');
  }
  q('.player-options').append(subtitleButton, settingsButton, fullscreen);
  const hint = document.createElement('span'); hint.id = 'fullscreen-hint'; hint.className = 'small'; hint.hidden = true;
  hint.textContent = 'Tap Fullscreen to expand'; q('.control-row').prepend(hint);
  const sheet = document.createElement('div'); sheet.id = 'player-sheet'; sheet.hidden = true;
  sheet.innerHTML = `<button class="reel-sheet-shade" aria-label="Close playback settings"></button><section class="reel-sheet-panel" role="dialog" aria-modal="true" aria-labelledby="player-sheet-title" tabindex="-1"><div class="reel-sheet-handle" aria-hidden="true"></div><header><button id="sheet-back" class="icon" aria-label="Back to playback settings">${icon('back')}</button><h2 id="player-sheet-title">Playback settings</h2><button id="sheet-close" class="icon" aria-label="Close playback settings">${icon('close')}</button></header><div id="player-sheet-body"></div></section>`;
  shell.append(sheet);
  const panel = q('.reel-sheet-panel'), sheetBody = q('#player-sheet-body');
  let timer = 0, dragging = false, seekPreview = null, sheetPage = '', sheetTrigger = null;
  let orientationEpoch = 0, ownsOrientation = false, fullRequest = null;
  let flowEpoch = 0, detailEpoch = 0, openTask = null, openingId = '', loadingMetadata = false;
  let itemFetch = null, detailFetch = null, detailItem = null, libraryScroll = 0, libraryFocus = null;
  let requestedPosition = 0, awaitingMedia = false, playOnReady = true, playbackRate = 1;
  let lastFrom, metadataError = false, playbackFailed = false;
  const continuousQueue = typeof queue === 'undefined' ? null : queue;
  if (continuousQueue) continuousQueue.options.blocked = () => pendingPlay || loadingMetadata || awaitingMedia && !playbackFailed;
  let detailViewer = null;
  const progressWrites = new Map();
  const fullscreenElement = () => document.fullscreenElement || document.webkitFullscreenElement;
  const inFullscreen = () => fullscreenElement() === shell;
  const safePosition = (item, at) => Math.min(Math.max(0, Number(at) || 0), Math.max(0, item.duration - .5));
  // Home may stay open while another device plays. Obtain fresh metadata after
  // this viewer's last local write, without delaying fullscreen or dialog close.
  async function fetchTitle(id, signal) {
    const viewer = me, pending = progressWrites.get(id);
    if (pending && pending.viewer === viewer) await pending.settled;
    if (signal.aborted || viewer !== me) return;
    const item = await api('/api/items/' + id, 'GET', undefined, signal);
    if (viewer === me) return item;
  }
  function showControls() {
    clearTimeout(timer); shell.classList.remove('reel-controls-hidden');
    if (player.open && !video.paused && !video.ended && !sheetPage) timer = setTimeout(hideControls, 3000);
  }
  function hideControls() {
    clearTimeout(timer);
    const focused = document.activeElement;
    if (!player.open || video.paused || video.ended || dragging || sheetPage ||
        (focused && shell.contains(focused) && focused.matches(':focus-visible'))) return;
    shell.classList.add('reel-controls-hidden');
  }
  function syncPlaybackUi() {
    if (continuousQueue) q('#next-episode').disabled = continuousQueue.busy || loadingMetadata || awaitingMedia && !playbackFailed || !active;
    const running = !playbackFailed && (awaitingMedia ? playOnReady : !video.paused && !video.ended);
    playButton.innerHTML = icon(running ? 'pause' : 'play');
    playButton.setAttribute('aria-label', metadataError ? 'Retry playback' : running ? 'Pause' : 'Play');
    playButton.disabled = loadingMetadata;
    seekBar.disabled = !active;
    q('#skip-back').disabled = q('#skip-forward').disabled = !active;
    settingsButton.disabled = subtitleButton.disabled = !active;
    shell.setAttribute('aria-busy', String(loadingMetadata || awaitingMedia && !playbackFailed));
    renderTime();
  }
  function renderTime() {
    const at = seekPreview === null ? position() : seekPreview;
    const total = active?.duration || 0;
    q('#elapsed').textContent = duration(at);
    q('#duration').textContent = '−' + duration(Math.max(0, total - at));
    q('#duration').setAttribute('aria-label', duration(Math.max(0, total - at)) + ' remaining');
    seekBar.value = String(Math.round(at / total * 1000) || 0);
    seekBar.setAttribute('aria-valuetext', duration(at) + ' of ' + duration(total));
  }
  async function exitFullscreen() {
    if (!inFullscreen()) return;
    try {
      if (document.exitFullscreen) await document.exitFullscreen();
      else if (document.webkitExitFullscreen) document.webkitExitFullscreen();
    } catch (_) { /* Android may have already exited. */ }
  }
  function enterFullscreen() {
    if (inFullscreen() || fullRequest) return;
    try {
      // This call must remain before any await/API request in openPlayer.
      let request;
      if (shell.requestFullscreen) request = shell.requestFullscreen({ navigationUI: 'hide' });
      else if (shell.webkitRequestFullscreen) request = shell.webkitRequestFullscreen();
      else throw new Error('Fullscreen unavailable');
      fullRequest = Promise.resolve(request).then(() => {
        hint.hidden = true;
        if (!player.open) exitFullscreen();
      }).catch(() => { if (player.open) hint.hidden = false; }).finally(() => { fullRequest = null; });
    } catch (_) { hint.hidden = false; }
  }
  fullscreen.onclick = () => { if (inFullscreen()) exitFullscreen(); else enterFullscreen(); showControls(); };
  async function fullscreenChanged() {
    const epoch = ++orientationEpoch;
    fullscreen.setAttribute('aria-label', inFullscreen() ? 'Exit fullscreen' : 'Fullscreen');
    fullscreen.setAttribute('aria-pressed', String(inFullscreen()));
    showControls();
    // The Activity owns Android rotation and restores it on leaving fullscreen.
    if (document.documentElement.classList.contains('reel-android-player')) return;
    const orientation = screen.orientation;
    if (inFullscreen() && orientation?.lock) {
      try {
        await orientation.lock('landscape'); ownsOrientation = true;
        if (epoch !== orientationEpoch || !inFullscreen()) { orientation.unlock(); ownsOrientation = false; }
      } catch (_) { /* Desktop and some browsers cannot lock orientation. */ }
    } else if (ownsOrientation && orientation?.unlock) { orientation.unlock(); ownsOrientation = false; }
  }
  document.addEventListener('fullscreenchange', fullscreenChanged);
  document.addEventListener('webkitfullscreenchange', fullscreenChanged);

  function closeSheet(restoreFocus = true) {
    if (!sheetPage) return;
    sheetPage = ''; sheet.hidden = true; shell.classList.remove('reel-sheet-open');
    for (const area of [header, controls, transport]) area.inert = false;
    if (restoreFocus && player.open) sheetTrigger?.focus({ preventScroll: true });
    showControls();
  }
  function choice(label, value, selected, note = '') {
    return `<button class="reel-sheet-choice" data-choice="${E(value)}" aria-pressed="${selected}"><span><strong>${E(label)}</strong>${note ? `<small>${E(note)}</small>` : ''}</span>${selected ? icon('check') : '<span class="reel-choice-space"></span>'}</button>`;
  }
  function selectedText(id) {
    const select = q('#' + id);
    return Array.from(select.options).find(option => option.value === select.value)?.textContent || 'None';
  }
  function openSheet(page, trigger = settingsButton) {
    if (!active) return;
    if (!sheetPage) sheetTrigger = trigger;
    sheetPage = page; sheet.hidden = false; shell.classList.add('reel-sheet-open'); showControls();
    for (const area of [header, controls, transport]) area.inert = true;
    const titles = {settings: 'Playback settings', quality: 'Quality', audio: 'Audio', subtitles: 'Subtitles', picture: 'Picture & speed'};
    q('#player-sheet-title').textContent = titles[page];
    q('#sheet-back').hidden = page === 'settings';
    if (page === 'settings') {
      sheetBody.innerHTML = [['quality','Quality',selectedText('quality')], ['subtitles','Subtitles',selectedText('subtitles')], ['audio','Audio',selectedText('audio')], ['picture','Picture & speed',(shell.classList.contains('reel-fill') ? 'Fill' : 'Fit') + ' · ' + playbackRate + '×']].map(([key,label,value]) => `<button class="reel-setting-row" data-panel="${key}"><span><strong>${label}</strong><small>${E(value)}</small></span>${icon('chevron')}</button>`).join('');
    } else if (page === 'picture') {
      const fill = shell.classList.contains('reel-fill');
      sheetBody.innerHTML = '<p class="reel-sheet-caption">Picture</p>' + choice('Fit', 'fit', !fill, 'Show the whole picture') + choice('Fill', 'fill', fill, 'Fill the screen; crop the edges') + '<p class="reel-sheet-caption">Playback speed</p>' + [0.75,1,1.25,1.5,2].map(rate => choice(rate === 1 ? 'Normal · 1×' : rate + '×', 'rate:' + rate, playbackRate === rate)).join('');
    } else {
      const select = q('#' + page);
      sheetBody.innerHTML = Array.from(select.options).map(option => choice(option.textContent, option.value, option.value === select.value)).join('');
      if (page === 'subtitles' && select.options.length === 1) sheetBody.innerHTML += '<p class="reel-sheet-note">No subtitle tracks are available for this title.</p>';
    }
    sheetBody.scrollTop = 0;
    panel.focus({ preventScroll: true });
  }
  settingsButton.onclick = () => openSheet('settings', settingsButton);
  subtitleButton.onclick = () => openSheet('subtitles', subtitleButton);
  q('#sheet-close').onclick = () => closeSheet();
  q('.reel-sheet-shade').onclick = () => closeSheet();
  q('#sheet-back').onclick = () => openSheet('settings');
  sheetBody.addEventListener('click', event => {
    const row = event.target.closest('button');
    if (!row) return;
    if (row.dataset.panel) { openSheet(row.dataset.panel); return; }
    if (!row.hasAttribute('data-choice')) return;
    const value = row.dataset.choice;
    if (sheetPage === 'picture') {
      if (value === 'fit' || value === 'fill') shell.classList.toggle('reel-fill', value === 'fill');
      else if (value.startsWith('rate:')) { playbackRate = Number(value.slice(5)); video.playbackRate = playbackRate; }
      openSheet('picture');
    } else {
      const select = q('#' + sheetPage);
      if (select.value !== value) { select.value = value; select.dispatchEvent(new Event('change', { bubbles: true })); }
      closeSheet();
    }
  });
  sheet.addEventListener('keydown', event => {
    if (event.key !== 'Tab') return;
    const nodes = Array.from(panel.querySelectorAll('button')).filter(node => !node.hidden && !node.disabled);
    const first = nodes[0], last = nodes[nodes.length - 1], focused = document.activeElement;
    if (event.shiftKey && (focused === first || focused === panel)) { event.preventDefault(); last?.focus(); }
    else if (!event.shiftKey && (focused === last || focused === panel)) { event.preventDefault(); first?.focus(); }
  });

  function renderDetails(item) {
    detailViewer = me;
    detailItem = item;
    const resumable = item.position > 5 && !item.watched;
    document.querySelector('#detail-body').innerHTML = `<div class="reel-detail-art" aria-hidden="true">${(item.backdrop || item.image) ? `<img src="${E(item.backdrop || item.image)}" alt="">` : '<div class="reel-art-fallback"></div>'}</div><div class="reel-detail-content"><p class="eyebrow">${E(item.series || 'YOUR COLLECTION')}</p><h1 id="detail-title">${E(item.title)}</h1><div class="meta">${meta(item)}${item.height ? `<span class="tag">${item.height >= 2160 ? '4K' : item.height >= 1080 ? '1080p' : item.height + 'p'}</span>` : ''}</div>${resumable ? `<p class="reel-resume-note">${E(runtime(Math.max(0,item.duration-item.position)))} left · ${E(duration(item.position))} watched</p><progress class="reel-detail-progress" max="${Number(item.duration) || 1}" value="${Number(item.position) || 0}" aria-label="Watch progress"></progress>` : ''}<div class="reel-detail-actions"><button id="detail-play" class="primary">${icon('play')}<span>${resumable ? 'Resume' : 'Play'}</span></button>${resumable ? '<button id="from-start" class="secondary">Start from beginning</button>' : ''}</div><button id="detail-favorite" class="secondary reel-favorite" aria-pressed="${!!item.favorite}">${item.favorite ? '♥ Saved to favorites' : '♡ Add to favorites'}</button><p class="detail-overview">${E(item.overview || 'Part of your private collection.')}</p><div class="detail-info"><div class="meta"><span>${E(item.width)} × ${E(item.height)}</span><span>${E(item.video?.toUpperCase())}</span><span>${E(item.audio?.toUpperCase() || 'No audio')}</span><span>${item.subtitles.length} subtitle track${item.subtitles.length === 1 ? '' : 's'}</span></div></div></div>`;
    window.ReelArtwork?.decorate(item);
    decorateMovieParts(item);
    window.ReelOfflineDetail?.(item);
    detail.setAttribute('aria-labelledby', 'detail-title');
    document.querySelector('#detail-play').onclick = () => openPlayer(item.id);
    document.querySelector('#from-start')?.addEventListener('click', () => openPlayer(item.id, 0));
    document.querySelector('#detail-favorite').onclick = async event => {
      const node = event.currentTarget, favorite = !item.favorite; node.disabled = true;
      try {
        await api('/api/items/' + item.id + '/favorite', 'POST', { favorite });
        item.favorite = favorite; node.textContent = favorite ? '♥ Saved to favorites' : '♡ Add to favorites';
        node.setAttribute('aria-pressed', String(favorite));
      } catch (error) { toast(error.message); }
      finally { node.disabled = false; }
    };
  }
  function rememberLibrary() {
    libraryScroll = window.scrollY;
    const target = document.activeElement;
    libraryFocus = target?.matches(':focus-visible') && target.closest('#main') ? target : null;
  }
  details = async function(id) {
    const epoch = ++detailEpoch; detailFetch?.abort(); detailFetch = new AbortController();
    if (!detail.open) rememberLibrary();
    detailItem = null; detail.removeAttribute('aria-labelledby');
    document.querySelector('#detail-body').innerHTML = '<div class="reel-detail-loading" role="status">Opening title…</div>';
    if (!detail.open) detail.showModal();
    detail.scrollTop = 0;
    try {
      const item = await fetchTitle(id, detailFetch.signal);
      if (epoch !== detailEpoch || !detail.open) return;
      if (!item) { detail.close(); return; }
      renderDetails(item);
    } catch (error) {
      if (epoch !== detailEpoch || error.name === 'AbortError') return;
      document.querySelector('#detail-body').innerHTML = `<div class="reel-detail-loading"><h2>Couldn’t open this title</h2><p>${E(error.message)}</p><button id="retry-detail" class="primary">Try again</button></div>`;
      document.querySelector('#retry-detail').onclick = () => details(id);
    }
  };
  function closeDetails() {
    ++detailEpoch; detailFetch?.abort(); detail.close();
    // Closing a fullscreen dialog can leave the browser without a return target.
    if (document.activeElement === document.body || detail.contains(document.activeElement)) {
      libraryFocus?.focus({ preventScroll: true });
    }
    libraryFocus = null;
    const scroll = libraryScroll, target = document.activeElement;
    const episode = detailItem?.kind==='tv' ? detailItem.id : null;
    Promise.resolve(loadView()).then(() => {
      if (detail.open || player.open || (document.activeElement!==target && document.activeElement!==document.body)) return;
      window.scrollTo(0, scroll);
      if (episode && typeof currentSeries!=='undefined' && currentSeries) {
        const card=Array.from(document.querySelectorAll('.collection-grid [data-item]')).find(el=>el.dataset.item===episode);
        card?.focus({preventScroll:true});
        card?.scrollIntoView({block:'nearest'});
      }
    });
  }
  document.querySelector('#close-detail').innerHTML = icon('back');
  document.querySelector('#close-detail').onclick = closeDetails;
  detail.addEventListener('cancel', event => { event.preventDefault(); event.stopImmediatePropagation(); closeDetails(); }, true);

  // Capture progress before teardown. Serial writes prevent a slow pause request
  // from overwriting a later close/seek position. UI navigation never awaits it.
  position = function() {
    return active ? Math.min(active.duration, Math.max(0, awaitingMedia ? requestedPosition : offset + (Number.isFinite(video.currentTime) ? video.currentTime : 0))) : 0;
  };
  saveProgress = function(watched = false) {
    if (!active || pendingPlay || playbackFailed) return Promise.resolve();
    watched = watched || window.ReelCreditsFinished === active;
    const item = active, at = watched ? active.duration : position(), owner = me?.id, csrf = me?.csrf;
    item.position = at; item.watched = watched || at >= item.duration * .95;
    const part = item.movieParts?.find(part => part.id === item.id);
    if (part) Object.assign(part, { position: at, watched: item.watched });
    const pending = progressWrites.get(item.id);
    const previous = pending && pending.viewer === me ? pending.settled : Promise.resolve();
    const request = previous.catch(() => {}).then(() => { if (me?.id !== owner || me?.csrf !== csrf) return; return api('/api/items/' + item.id + '/progress', 'POST', { position: at, watched }); });
    const settled = request.catch(() => {}).finally(() => { if (progressWrites.get(item.id)?.settled === settled) progressWrites.delete(item.id); });
    progressWrites.set(item.id, {viewer: me, settled}); return settled;
  };
  startPlayback = async function(at = 0, shouldPlay = true) {
    if (!active) return;
    const version = ++playVersion, item = active;
    requestedPosition = safePosition(item, at); playOnReady = shouldPlay; awaitingMedia = true; pendingPlay = true; playbackFailed = false;
    message.textContent = 'Preparing your video…'; syncPlaybackUi();
    await destroyStream();
    if (version !== playVersion || active !== item) return;
    const quality = q('#quality').value, audio = Number(q('#audio').value), firstAudio = item.audioTracks[0]?.index;
    const direct = !item.dvdTitle && (quality === 'original' || quality === 'auto' && item.direct) && (!item.audioTracks.length || audio === firstAudio);
    const current = () => version === playVersion && active === item;
    const begin = () => {
      if (!current()) return;
      if (direct) video.currentTime = requestedPosition;
      video.playbackRate = playbackRate;
      // Keep the black loading cover until playback has a frame to show.
      if (playOnReady) video.play().catch(() => { if (current()) { awaitingMedia = false; message.textContent = 'Press Play to begin.'; syncPlaybackUi(); showControls(); } });
      else { awaitingMedia = false; message.textContent = ''; syncPlaybackUi(); showControls(); }
    };
    try {
      if (direct) {
        offset = 0; subtitleOffset = 0;
        video.addEventListener('loadedmetadata', begin, { once: true });
        video.src = '/api/items/' + item.id + '/stream'; q('#playback-mode').textContent = 'Original · direct playback';
      } else {
        const request = { position: requestedPosition, quality: quality === 'original' ? 'auto' : quality, audio };
        const created = await api('/api/items/' + item.id + '/play', 'POST', window.ReelStreamOptions ? window.ReelStreamOptions(request) : request);
        if (!current()) { api('/api/hls/' + created.id, 'DELETE', {}).catch(() => {}); return; }
        stream = created; offset = created.offset; subtitleOffset = offset; q('#playback-mode').textContent = created.mode;
        video.addEventListener('loadedmetadata', begin, { once: true });
        if (window.Hls && Hls.isSupported()) {
          // 60 s of back buffer keeps a skip back of 15 or 30 seconds local (see seek).
          hls = new Hls({ startPosition: 0, liveSyncDuration: 30, maxLiveSyncPlaybackRate: 1, backBufferLength: 60, maxBufferLength: 30, enableWorker: true });
          hls.on(Hls.Events.ERROR, (_, data) => {
            if (!data.fatal || !current()) return;
            if (retries < 2) { retries++; startPlayback(position(), playOnReady); }
            else playbackError(new Error('The stream stopped. Check the NAS or mesh VPN connection, then press Play to retry.'));
          });
          hls.loadSource(created.url); hls.attachMedia(video);
        } else if (video.canPlayType('application/vnd.apple.mpegurl')) video.src = created.url;
        else throw new Error('This browser cannot play compatible streams. Update Android System WebView or Chrome.');
      }
      addSubtitle(); pendingPlay = false; syncPlaybackUi();
    } catch (error) { if (current()) { pendingPlay = false; playbackError(error); } }
  };
  playbackError = function(error) { message.textContent = error.message; pendingPlay = false; playOnReady = false; playbackFailed = true; syncPlaybackUi(); showControls(); };
  openPlayer = function(id, from, continuing = false, queued = false) {
    if (!continuing) window.ReelSession?.select(queued);
    if (loadingMetadata && openingId === id) return openTask;
    const epoch = ++flowEpoch; ++detailEpoch; detailFetch?.abort(); itemFetch?.abort(); itemFetch = new AbortController();
    const audioClosed = window.ReelBooks?.close(false);
    if (continuousQueue) continuousQueue.set(id,!continuing);
    saveProgress(); ++playVersion; active = null; pendingPlay = true; clearInterval(heartbeat);
    const disposed = destroyStream();
    openingId = id; lastFrom = from; metadataError = false; playbackFailed = false; loadingMetadata = true;
    awaitingMedia = false; seekPreview = null; offset = 0;
    // Reuse only the title on the viewer's open details screen.
    const known = detail.open && detailViewer === me && detailItem?.id === id ? detailItem : null;
    detailItem = known;
    if (!detail.open && !player.open) rememberLibrary();
    detail.close(); closeSheet(false);
    q('#player-title').textContent = known ? (known.series ? known.series + ' · ' : '') + known.title : 'Opening your video…';
    q('#playback-mode').textContent = ''; q('#next-episode').hidden = !continuousQueue; nextItem = null;
    message.textContent = 'Preparing your video…'; hint.hidden = true;
    if (!player.open) player.showModal();
    // Enter during the user's Play tap, before metadata/network work yields.
    enterFullscreen(); showControls(); syncPlaybackUi();
    openTask = (async () => {
      try {
        const item = known || await fetchTitle(id, itemFetch.signal);
        if (epoch !== flowEpoch || !player.open) return;
        if (!item) return closePlayer(false);
        active = item; detailItem = item; loadingMetadata = false; retries = 0;
        q('#player-title').textContent = (item.series ? item.series + ' · ' : '') + item.title;
        let quality = 'auto'; try { quality = localStorage.getItem('reel-quality') || 'auto'; } catch (_) {}
        q('#quality').value = quality; if (!q('#quality').value) q('#quality').value = 'auto';
        q('#audio').innerHTML = item.audioTracks.map(track => `<option value="${Number(track.index)}">${E(track.label)}</option>`).join('') || '<option value="">No audio</option>';
        if(typeof initializeAudioSelection==='function')initializeAudioSelection(item);
        q('#subtitles').innerHTML = '<option value="">Off</option>' + item.subtitles.map(track => `<option value="${E(track.id)}">${E(track.label)}</option>`).join('');
        if (continuousQueue) { continuousQueue.load().catch(() => {}); syncAutoplay(); }
        else if (item.kind === 'tv') api('/api/items/' + id + '/next').then(data => { if (epoch === flowEpoch && active === item) { nextItem = data.item; q('#next-episode').hidden = !nextItem; } }).catch(() => {});
        await audioClosed;
        await disposed;
        if (epoch !== flowEpoch || !player.open) return;
        heartbeat = setInterval(() => { if (active && !video.paused) saveProgress(); }, 10000);
        await startPlayback(from ?? (item.watched ? 0 : item.position || 0));
      } catch (error) {
        if (epoch !== flowEpoch || error.name === 'AbortError') return;
        loadingMetadata = false; pendingPlay = false; metadataError = true;
        message.textContent = 'Couldn’t open this video. ' + error.message + ' Tap Play to retry.';
        syncPlaybackUi(); showControls();
      }
    })();
    return openTask;
  };
  closePlayer = function(returnToDetails = true) {
    if (continuousQueue) continuousQueue.clear();
    if (!player.open) return Promise.resolve();
    ++flowEpoch; itemFetch?.abort(); loadingMetadata = false; openingId = '';
    const item = active || detailItem, saved = saveProgress();
    ++playVersion; active = null; pendingPlay = false; awaitingMedia = false;
    clearInterval(heartbeat); heartbeat = null; closeSheet(false);
    const disposed = destroyStream(); offset = 0; seekPreview = null;
    player.close(); clearTimeout(timer); exitFullscreen();
    if (item && returnToDetails) { renderDetails(item); if (!detail.open) detail.showModal(); document.querySelector('#detail-play').focus({ preventScroll: true }); }
    return Promise.allSettled([saved, disposed]);
  };
  q('#close-player').onclick = () => closePlayer();
  function handleBack() {
    if (sheetPage) { closeSheet(); return true; }
    if (player.open) { closePlayer(); return true; }
    if (detail.open) { closeDetails(); return true; }
    return false;
  }
  window.ReelPlayerUi = Object.freeze({ version: VERSION, handleBack, freshDirectPlay: true });
  player.addEventListener('cancel', event => { event.preventDefault(); event.stopImmediatePropagation(); handleBack(); }, true);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && (player.open || detail.open)) { event.preventDefault(); event.stopImmediatePropagation(); handleBack(); }
    else if (sheetPage && (event.code === 'Space' || event.key.startsWith('Arrow')) && !event.target.closest('button')) event.stopImmediatePropagation();
  }, true);
  playButton.onclick = async () => {
    if (loadingMetadata) return;
    if (!active) { if (metadataError) openPlayer(openingId, lastFrom, true); return; }
    try {
      if (awaitingMedia && !playbackFailed) { playOnReady = !playOnReady; syncPlaybackUi(); return; }
      if (video.paused || video.ended || playbackFailed) {
        retries = 0;
        if (stream || !video.src || video.error || awaitingMedia || video.ended || playbackFailed) await startPlayback(video.ended ? 0 : position());
        else await video.play();
      } else { playOnReady = false; video.pause(); }
    } catch (error) { playbackError(error); }
    syncPlaybackUi(); showControls();
  };
  const keepPlaying = () => awaitingMedia ? playOnReady : !video.paused;
  q('#quality').onchange = () => { try { localStorage.setItem('reel-quality', q('#quality').value); } catch (_) {} retries = 0; startPlayback(position(), keepPlaying()); };
  q('#audio').onchange = () => { retries = 0; startPlayback(position(), keepPlaying()); };
  // A compatible stream's video time starts at its offset. A target the player already
  // holds (with a second to spare) seeks locally instead of starting a new conversion.
  const holds = streamTime => {
    const ranges = video.buffered;
    for (let i = 0; ranges && i < ranges.length; i++) if (streamTime >= ranges.start(i) && streamTime <= ranges.end(i) - 1) return true;
    return false;
  };
  seek = async function(at) {
    if (!active) return;
    at = safePosition(active, at); retries = 0;
    if (stream && !stream.released && !awaitingMedia && !pendingPlay && holds(at - offset)) video.currentTime = at - offset;
    else if (stream || awaitingMedia || !video.src) await startPlayback(at, keepPlaying());
    else video.currentTime = at;
    renderTime(); showControls();
  };
  // Play restarts a compatible stream, so a paused one only holds a conversion slot.
  // After 10-15 s of pause, stop polling it and let the server end the conversion.
  let pausedTicks = 0;
  setInterval(() => {
    if (!stream || stream.released || !video.paused || pendingPlay || awaitingMedia || playbackFailed) { pausedTicks = 0; return; }
    if (++pausedTicks < 3) return;
    stream.released = true; if (hls && hls.stopLoad) hls.stopLoad();
    api('/api/hls/' + stream.id, 'DELETE', {}).catch(() => {});
  }, 5000);
  seekBar.oninput = () => { seekPreview = Number(seekBar.value) / 1000 * (active?.duration || 0); renderTime(); showControls(); };
  seekBar.onchange = () => { const at = Number(seekBar.value) / 1000 * (active?.duration || 0); seekPreview = null; seek(at); };
  q('.video-wrap').addEventListener('click', () => { if (shell.classList.contains('reel-controls-hidden') || video.paused) showControls(); else hideControls(); });
  shell.addEventListener('pointermove', event => { if (event.pointerType === 'mouse') showControls(); });
  for (const area of [controls, header, transport]) {
    area.addEventListener('pointerdown', () => { dragging = true; showControls(); });
    area.addEventListener('input', showControls);
  }
  document.addEventListener('pointerup', () => { if (dragging) { dragging = false; showControls(); } });
  document.addEventListener('pointercancel', () => { dragging = false; seekPreview = null; showControls(); });
  shell.addEventListener('focusin', showControls); shell.addEventListener('focusout', showControls);
  for (const event of ['playing','pause','ended','error','waiting']) video.addEventListener(event, () => {
    if (event === 'pause' && !pendingPlay && !awaitingMedia) playOnReady = false;
    if (event === 'playing') { playOnReady = true; awaitingMedia = false; playbackFailed = false; }
    syncPlaybackUi(); showControls();
  });
  video.addEventListener('timeupdate', renderTime);
  video.addEventListener('ended', event => {
    event.stopImmediatePropagation(); if (!active) return;
    if (continuousQueue) {
      if (pendingPlay || awaitingMedia || playbackFailed) return;
      if (active.duration > 0 && position() < active.duration * .95) { playbackError(Error('Playback ended early. Press Play or Next.')); return; }
      continuousQueue.advance(true); syncPlaybackUi(); showControls(); return;
    }
    saveProgress(position() >= active.duration * .95); syncPlaybackUi(); showControls();
    message.textContent = nextItem ? 'Episode finished. Next episode is ready.' : 'Playback finished.';
  }, true);
  new MutationObserver(() => { if (!player.open) { clearTimeout(timer); shell.classList.remove('reel-controls-hidden'); exitFullscreen(); } }).observe(player, { attributes: true, attributeFilter: ['open'] });
  window.addEventListener('pagehide', () => { clearTimeout(timer); itemFetch?.abort(); detailFetch?.abort(); exitFullscreen(); });
  syncPlaybackUi();
})();
