'use strict';
(function () {
  var $ = function (selector) { return document.querySelector(selector); };
  var E = ReelLogic.escape, D = ReelLogic.duration;
  var me = null, view = 'home', group = '', query = '', offset = 0, version = 0, returnFocus = null;
  var active = null, job = null, hls = null, mediaOffset = 0, playVersion = 0, pending = false, nextItem = null;
  var video = $('#video'), toastTimer, controlsTimer, controlsVisible = true, progressBusy = false, statusReady = false, playbackFailed = false, retryAt = 0, requestedAt = 0;
  var quality = 'auto';
  try { quality = localStorage.getItem('reel-tv-quality') || 'auto'; } catch (e) {}
  if (['auto','720','1080','direct'].indexOf(quality) < 0) quality = 'auto';
  $('#quality').value = quality;
  var isLG = /Web0S|webOS|NetCast/i.test(navigator.userAgent);
  // Reel for Google TV opens this page and provides only a way to close the app.
  var androidTV = window.ReelAndroidTV && typeof window.ReelAndroidTV.exit === 'function' ? window.ReelAndroidTV : null;
  var activityId = 'tv-' + Date.now().toString(36) + '-' + Math.floor(Math.random()*2147483647).toString(36), activitySequence = 0;
  var castStorage; try { castStorage = localStorage; } catch (e) {}
  var receiver = ReelCastReceiver.create({api:api,play:openPlayer,storage:castStorage,name:isLG ? 'LG TV' : androidTV ? 'Google TV' : 'Reel TV browser',kind:isLG ? 'lg' : androidTV ? 'googletv' : 'web'});
  // All / Kids / Non-kids. These names are used until the companion relays the server's own list.
  var subsections = [{id:'kids',name:'Kids'},{id:'non-kids',name:'Non-kids'}], chosen = {movies:'',shows:''};
  function refreshReceiver() { if (me && !document.hidden) receiver.start(me.id); else receiver.stop(); }
  window.addEventListener('pagehide', function () { reportActivity('stopped',true); receiver.stop(); });
  window.addEventListener('pageshow', function (event) { if (event.persisted) refreshReceiver(); });
  document.addEventListener('visibilitychange', refreshReceiver);

  async function api(path, method, body) {
    var abort = new AbortController();
    var timer = setTimeout(function () { abort.abort(); }, 28000);
    var headers = {'X-Reel-Request':'1'};
    if (method && method !== 'GET') { headers['Content-Type'] = 'application/json'; if (me) headers['X-Reel-CSRF'] = me.csrf; }
    try {
      var response = await fetch(path, {method:method || 'GET',headers:headers,credentials:'same-origin',body:body === undefined ? undefined : JSON.stringify(body),signal:abort.signal});
      var value; try { value = await response.json(); } catch (e) { value = {error:'Reel returned an unreadable response.'}; }
      if (!response.ok) { var error = Error(value.error || 'The request failed.'); error.status = response.status; throw error; }
      return value;
    } catch (error) { if (error.name === 'AbortError') throw Error('Reel took too long to respond. Check your server and try again.'); throw error; }
    finally { clearTimeout(timer); }
  }
var creditsFinishedItem, tvAudio, skipAuto = false;
  try { skipAuto = localStorage.getItem('reel-credits-auto') !== 'off'; } catch (e) { skipAuto = true; }
  function creditsPreference() { $('#credits-auto').textContent='Autoplay: '+(skipAuto?'On':'Off'); }
  if ($('#credits-auto')) {
    creditsPreference();
    $('#credits-auto').onclick=function(){skipAuto=!skipAuto;try{localStorage.setItem('reel-credits-auto',skipAuto?'on':'off');}catch(e){} creditsPreference();};
  }
  async function advanceCredits() {
    creditsFinishedItem=active;
    try {if(nextItem&&nextItem.series&&nextItem.series===active.series) await openPlayer(nextItem.id,0); else await closePlayer(false);}
    finally {creditsFinishedItem=null;}
  }
  if(window.ReelMarkers) ReelMarkers({video:video,item:function(){return active;},position:position,seek:seek,
    ready:function(){return !pending&&!video.paused&&!!nextItem&&!!active.series&&nextItem.series===active.series;},auto:function(){return skipAuto;},finish:advanceCredits});
  if(window.ReelScreen) ReelScreen({
    name:isLG?'LG TV':androidTV?'Google TV':'TV browser',video:video,api:api,user:function(){return me && me.id;},
    state:function(){return {item:active?active.id:'',duration:active?active.duration:0,position:position(),
      state:!active?'idle':pending||playbackFailed||video.readyState<2?'loading':video.paused?'paused':'playing',
      audio:tvAudio,subtitles:$('#subtitles').value};},
    open:openPlayer,stop:closePlayer,play:function(){return video.play();},pause:function(){video.pause();},seek:seek,
    next:function(){if(nextItem)return openPlayer(nextItem.id,0);},
    track:async function(kind,value){
      if(kind==='subtitles'){$('#subtitles').value=value;attachSubtitle();}
      else if(active.audioTracks.some(function(t){return String(t.index)===value;})){tvAudio=Number(value);await startPlayback(position());}
    }
  });

  function reportActivity(state, keepalive) {
    if (!me) return;
    var body = {clientId:activityId,sequence:activitySequence=Math.max(Date.now(),activitySequence+1),state:state,device:isLG?'lg':'web'};
    if (state !== 'stopped' && active) body.itemId = active.id;
    if (state !== 'stopped' && !active) return;
    if (keepalive) fetch('/api/activity',{method:'POST',credentials:'same-origin',keepalive:true,headers:{'Content-Type':'application/json','X-Reel-Request':'1','X-Reel-CSRF':me.csrf},body:JSON.stringify(body)}).catch(function () {});
    else api('/api/activity','POST',body).catch(function () {});
  }
  function toast(text) { $('#toast').textContent = text; $('#toast').hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(function () { $('#toast').hidden = true; }, 6000); }
  function focus(element) { if (element) { element.focus(); try { element.scrollIntoView({block:'nearest',inline:'nearest'}); } catch (e) {} } }
  function errorMessage(error) { return error.status ? error.message : 'Connection lost. Check that Reel and the TV companion are running.'; }
  function showAuth() { reportActivity('stopped'); receiver.stop(); me = null; ++version; $('#app').hidden = true; $('#auth').hidden = false; $('#overlay').hidden = true; focus($('#username')); }
  async function boot() {
    $('#connection-status').textContent = 'Connecting to your library…'; $('#sign-in').disabled = true;
    try {
      var status = await api('/api/status');
      if (status.app !== 'ReelMedia') throw Error('Wrong server');
      if (status.setupRequired) { $('#login-error').textContent = 'Create your Reel account on the server computer first.'; return; }
      $('#qr-start').hidden=!(status.features&&status.features.screenPairing);
      statusReady = true; $('#connection-status').textContent = 'Connected to Reel ' + status.version; $('#sign-in').disabled = false; $('#login-error').textContent = '';
      try { me = await api('/api/me'); await showApp(); } catch (e) { if (e.status !== 401) throw e; showAuth(); }
    } catch (e) { statusReady = false; $('#login-error').textContent = errorMessage(e); $('#connection-status').textContent = 'Server unavailable'; focus($('#auth-retry')); }
  }
  async function showApp() { ++pairEpoch; $('#qr-pair').hidden=true; $('#password').value = ''; $('#auth').hidden = true; $('#app').hidden = false; $('#account').textContent = me.name.slice(0,1).toUpperCase(); chosen = {movies:'',shows:''}; loadSubsections(); refreshReceiver(); await navigate('home'); }
  var pairEpoch=0;
  $('#qr-start').onclick=async function(){
    var mine=++pairEpoch;
    $('#qr-pair').hidden=true;
    $('#login-error').textContent='';
    try{
      var pairing=await api('/api/pair/start','POST',{device:isLG?'LG TV':androidTV?'Google TV':'TV'});
      if(mine!==pairEpoch||me)return;
      $('#qr-pair').hidden=false;$('#qr-image').src=pairing.image;
      $('#qr-code').textContent='Scan with your phone camera or enter '+pairing.code+' in Reel Settings → Sign a TV in.';
      while(mine===pairEpoch&&!me){
        await new Promise(function(done){setTimeout(done,2500);});
        if(mine!==pairEpoch||me)return;
        var answer=await api('/api/pair/poll','POST',{code:pairing.code,secret:pairing.secret});
        if(mine!==pairEpoch||me)return;
        if(!answer.pending){me=answer;await showApp();return;}
      }
    }catch(e){if(mine===pairEpoch){$('#qr-pair').hidden=true;$('#login-error').textContent=errorMessage(e);}}
  };
  $('#auth-retry').onclick = boot;
  $('#login-form').onsubmit = async function (event) {
    event.preventDefault(); if (!statusReady) return; $('#sign-in').disabled = true; $('#login-error').textContent = '';
    try { me = await api('/api/login','POST',{name:$('#username').value.trim(),password:$('#password').value}); await showApp(); }
    catch (e) { $('#login-error').textContent = errorMessage(e); focus($('#password')); }
    finally { $('#sign-in').disabled = false; }
  };
  function resumeTime(value) { var n = Math.max(0, Math.floor(Number(value) || 0)); return Math.floor(n / 60) + ':' + ('0' + n % 60).slice(-2); }
  function meta(item) { return [item.kind === 'tv' && item.episode ? 'S' + item.season + ' · E' + item.episode : item.author || item.year, item.duration ? Math.max(1,Math.round(item.duration/60)) + ' min' : ''].filter(Boolean).join(' · '); }
  function poster(item) {
    var image = ReelLogic.safeMediaPath(item.image);
    return '<div class="poster"><span class="poster-fallback">' + E(item.title || item.series) + '</span>' + (image ? '<img src="'+E(image)+'" alt="" loading="lazy">' : '') + (item.watched ? '<span class="badge">WATCHED</span>' : item.height >= 2160 ? '<span class="badge">4K SOURCE</span>' : '') + (item.position > 5 && item.duration ? '<progress class="progress" aria-label="Watch progress" max="'+E(item.duration)+'" value="'+E(item.position)+'"></progress>' : '') + '</div>';
  }
  function card(item) {
    var action = item.shelf_type === 'series' || (!item.title && item.series) ? 'data-series="'+E(item.series)+'"' : item.shelf_type === 'book' ? 'data-book="'+E(item.book_key)+'"' : 'data-item="'+E(item.id)+'"';
    var title = item.shelf_type === 'series' || !item.title ? item.series : item.title;
    var grouped = item.shelf_type === 'series' || item.shelf_type === 'book' || !item.title && item.series;
    return '<button class="card" '+action+' aria-label="Open '+E(title)+'">'+poster(item)+'<h3>'+E(title)+'</h3><div class="meta">'+E(grouped ? item.count + (item.shelf_type === 'book' ? ' parts' : ' episodes') : meta(item))+'</div></button>';
  }
  function shelf(title, copy, items) { return '<section><div class="shelf-heading"><h2>'+E(title)+'</h2><span>'+E(copy)+'</span></div>'+(items.length ? '<div class="shelf">'+items.map(card).join('')+'</div>' : '<div class="empty">Your next story starts here. Play a title to pick it up later.</div>')+'</section>'; }
  // An older companion does not relay the list; the built-in names above then stay in use.
  function loadSubsections() { api('/api/subsections').then(function (list) { if (Array.isArray(list) && list.length) subsections = list; }).catch(function () {}); }
  function hasSubsections() { return (view === 'movies' || view === 'shows') && !group; }
  function subsectionName() { var found = subsections.filter(function (s) { return s.id === chosen[view]; })[0]; return found ? found.name : ''; }
  function inSubsection() { return hasSubsections() && subsectionName() ? ' in ' + subsectionName() : ''; }
  function subsectionTabs() {
    if (!hasSubsections()) return '';
    return '<div class="subsection-tabs" role="group" aria-label="'+(view === 'movies' ? 'Movie' : 'TV show')+' subsections">'+[{id:'',name:'All'}].concat(subsections).map(function (s) { return '<button class="secondary" data-subsection="'+E(s.id)+'" aria-pressed="'+(chosen[view] === s.id)+'">'+E(s.name)+'</button>'; }).join('')+'</div>';
  }
  function subsectionTab(id) { return Array.from(document.querySelectorAll('#main [data-subsection]')).filter(function (b) { return b.dataset.subsection === id; })[0]; }
  function emptySubsection() { return '<div class="empty"><h2>No '+E(subsectionName())+' '+(view === 'shows' ? 'shows' : 'titles')+' yet.</h2><p>Choose All to see everything. Titles are labeled in Reel on your phone or computer.</p></div>'; }
  async function chooseSubsection(id) { if (!hasSubsections()) return; chosen[view] = id; offset = 0; await load(); }
  async function navigate(next, selectedGroup) {
    // A show opened from elsewhere returns to every show, as in the phone app.
    if (selectedGroup && next !== view) chosen.shows = '';
    view = next; group = selectedGroup || ''; query = ''; offset = 0;
    document.querySelectorAll('[data-view]').forEach(function (button) { button.classList.toggle('active',button.dataset.view === view); });
    await load();
  }
  function titleForView() { return group || {home:'Your library',movies:'Movies',shows:'TV shows',books:'Audiobooks',favorites:'Favorites',search:'Search results',settings:'Your Reel'}[view] || 'Your library'; }
  function heading(title, copy) { return '<div class="heading"><div><p class="eyebrow">YOUR COLLECTION, YOUR TIME</p><h1>'+E(title)+'</h1><p>'+E(copy || '')+'</p></div>'+(group ? '<button class="secondary" data-parent>← All '+(view === 'shows' ? 'shows' : 'books')+'</button>' : '')+subsectionTabs()+'</div>'; }
  async function load(append) {
    var mine = ++version, main = $('#main');
    var loading = '<p class="loading" role="status">Finding your next story…</p>', tabs = main.querySelector('.subsection-tabs');
    // Choosing All / Kids / Non-kids keeps the row, and the remote's place on it, while titles load.
    if (!append && hasSubsections() && tabs && tabs.contains(document.activeElement)) {
      tabs.querySelectorAll('button').forEach(function (b) { b.setAttribute('aria-pressed',String(b.dataset.subsection === chosen[view])); });
      var top = tabs.parentNode; top.querySelector('p:not(.eyebrow)').textContent = ' ';
      while (top.nextSibling) main.removeChild(top.nextSibling);
      top.insertAdjacentHTML('afterend',loading);
    } else if (!append) main.innerHTML = loading;
    try {
      var html = '', result;
      if (view === 'settings') {
        html = heading('Your Reel','Made for the big screen.')+'<div class="panel"><h2>'+E(me.name)+'</h2><p>Connected to '+E(location.host)+'. Movies, favorites, and progress sync with your existing Reel account.</p><p>Use the arrows and OK on your remote. Back returns to the previous screen. During playback, use Play/Pause or Left/Right to skip when the controls are hidden.</p><p>Reel’s computer and the TV companion must stay on while you watch.</p><div class="actions"><button class="secondary" data-refresh>Refresh library</button><button class="secondary" data-signout>Sign out</button><button class="secondary" data-exit>Exit app</button></div></div>';
      } else if (view === 'home') {
        result = await api('/api/home'); if (mine !== version) return;
        html = heading('What are you in the mood for?','Watch something great. Or get lost in a good book.')+'<div class="categories">';
        [['movies','Movies','▱','movies'],['shows','TV shows','▣','shows'],['books','Audiobooks','♫','audiobooks'],['favorites','Favorites','♡','favorites']].forEach(function (c) { html += '<button class="category" data-browse="'+c[0]+'"><span aria-hidden="true">'+c[2]+'</span><strong>'+c[1]+'</strong><small>'+result.counts[c[3]]+' in your collection</small></button>'; });
        html += '</div>'+shelf('Continue watching','PICK UP WHERE YOU LEFT OFF',result.resume)+shelf('Recently added','ONE CARD PER SHOW OR BOOK',result.recent);
      } else if ((view === 'shows' || view === 'books') && !group) {
        result = await api(view === 'books' ? '/api/books' : '/api/series'+(chosen.shows ? '?'+new URLSearchParams({subsection:chosen.shows}).toString() : '')); if (mine !== version) return;
        html = heading(titleForView(),result.length+(inSubsection() || ' in your collection')) + (result.length ? '<div class="grid">'+result.map(card).join('')+'</div>' : inSubsection() ? emptySubsection() : '<div class="empty">Add a '+(view === 'shows' ? 'TV' : 'Audiobooks')+' library in Reel on your computer.</div>');
      } else {
        var params = new URLSearchParams({limit:'36',offset:String(offset)});
        if (view === 'movies') { params.set('kind','movies'); if (chosen.movies) params.set('subsection',chosen.movies); }
        if (view === 'favorites') params.set('view','favorites');
        if (view === 'search') params.set('search',query);
        if (group) params.set(view === 'shows' ? 'series' : 'book',group);
        result = await api('/api/items?'+params.toString()); if (mine !== version) return;
        var cards = result.items.map(card).join('');
        var more = offset + result.items.length < result.total ? '<button class="secondary load-more" data-more>Load more</button>' : '';
        if (append) { var old = main.querySelector('[data-more]'); if (old) old.remove(); var container = main.querySelector('.grid'); var oldCount = container.children.length; container.insertAdjacentHTML('beforeend',cards); main.insertAdjacentHTML('beforeend',more); focus(container.children[oldCount]); return; }
        html = heading(view === 'books' && group && result.items.length ? result.items[0].book : titleForView(),view === 'search' ? result.total+' results for “'+query+'”' : result.total+' titles'+inSubsection()) + (result.items.length ? '<div class="grid">'+cards+'</div>'+more : inSubsection() ? emptySubsection() : '<div class="empty"><h2>'+ (view === 'favorites' ? 'Keep your favorites close.' : 'No titles here yet.')+'</h2><p>'+(view === 'search' ? 'Try another title, author, or series.' : view === 'favorites' ? 'Open a title and choose Save to favorites.' : 'Add media to your library in Reel on your computer.')+'</p></div>');
      }
      if (mine !== version) return;
      var held = document.activeElement && main.contains(document.activeElement) ? document.activeElement.dataset.subsection : undefined;
      main.innerHTML = html; bindImages();
      focus((hasSubsections() ? held !== undefined && subsectionTab(held) || main.querySelector('.card') || subsectionTab(chosen[view]) : main.querySelector('button')) || document.querySelector('nav .active'));
    } catch (e) {
      if (mine !== version) return;
      if (e.status === 401) { showAuth(); $('#login-error').textContent = 'Your session expired. Sign in again.'; return; }
      if (append) offset = Math.max(0,offset-36);
      else main.innerHTML = heading('Couldn’t load your library.',errorMessage(e))+'<button class="primary" data-refresh>Try again</button>';
      toast(errorMessage(e)); focus(main.querySelector(append ? '.card' : '[data-refresh]'));
    }
  }
  function bindImages() { document.querySelectorAll('.poster img').forEach(function (img) { img.onerror = function () { img.hidden = true; }; }); }
  function openOverlay(html) { returnFocus = document.activeElement; $('#overlay-body').innerHTML = html; $('#overlay').hidden = false; bindImages(); focus($('#overlay-body').querySelector('input,button')); }
  function closeOverlay() { $('#overlay').hidden = true; focus(returnFocus && returnFocus.isConnected ? returnFocus : $('#main button')); }
  async function details(id) {
    try {
      var item = await api('/api/items/'+encodeURIComponent(id));
      openOverlay('<div class="detail">'+poster(item)+'<div class="detail-copy"><p class="eyebrow">'+E(item.series || item.book || 'FROM YOUR COLLECTION')+'</p><h1 id="overlay-title">'+E(item.title)+'</h1><p class="meta">'+E(meta(item))+'</p><p class="overview">'+E(item.overview || 'Part of your private Reel collection.')+'</p><div class="actions"><button class="primary" data-play="'+E(id)+'">'+(item.position > 5 && !item.watched ? 'Resume '+resumeTime(item.position)+(item.duration > 0 && isFinite(item.duration) ? ' / '+resumeTime(item.duration) : '') : 'Play now')+'</button><button class="secondary" data-favorite="'+E(id)+'" data-saved="'+(item.favorite ? '1' : '0')+'">'+(item.favorite ? '♥ Saved' : '♡ Save to favorites')+'</button>'+(item.position > 5 ? '<button class="secondary" data-start="'+E(id)+'">Start over</button>' : '')+'<button class="secondary" data-close>Back</button></div></div></div>');
    } catch (e) { toast(errorMessage(e)); }
  }
  document.addEventListener('click', async function (event) {
    var b = event.target.closest('button'); if (!b) return;
    try {
      if (b.dataset.view) await navigate(b.dataset.view);
      else if (b.dataset.browse) await navigate(b.dataset.browse);
      else if (b.dataset.subsection !== undefined) await chooseSubsection(b.dataset.subsection);
      else if (b.dataset.series !== undefined) await navigate('shows',b.dataset.series);
      else if (b.dataset.book) await navigate('books',b.dataset.book);
      else if (b.dataset.item) await details(b.dataset.item);
      else if (b.dataset.play) await openPlayer(b.dataset.play);
      else if (b.dataset.start) await openPlayer(b.dataset.start,0);
      else if (b.dataset.favorite) { var saved = b.dataset.saved !== '1'; b.disabled = true; try { await api('/api/items/'+b.dataset.favorite+'/favorite','POST',{favorite:saved}); b.dataset.saved = saved ? '1' : '0'; b.textContent = saved ? '♥ Saved' : '♡ Save to favorites'; } finally { b.disabled = false; focus(b); } }
      else if (b.hasAttribute('data-close')) { closeOverlay(); if (view === 'favorites') load(); }
      else if (b.hasAttribute('data-parent')) await navigate(view);
      else if (b.hasAttribute('data-more')) { b.disabled = true; offset += 36; await load(true); b.disabled = false; }
      else if (b.hasAttribute('data-refresh')) { offset = 0; await load(); }
      else if (b.hasAttribute('data-signout')) { receiver.stop(); await api('/api/logout','POST',{}); showAuth(); }
      else if (b.hasAttribute('data-exit')) exitPrompt();
      else if (b.hasAttribute('data-confirm-exit')) { if (androidTV) androidTV.exit(); else if (window.webOS && window.webOS.platformBack) window.webOS.platformBack(); else if (/Web0S|webOS|NetCast/i.test(navigator.userAgent)) window.close(); else if (history.length > 1 && sessionStorage.getItem('reel-tv-from-launcher')) history.back(); else { closeOverlay(); toast('You can close this browser tab or press Home on your TV remote.'); } }
    } catch (e) { toast(errorMessage(e)); }
  });
  $('#search-open').onclick = function () { openOverlay('<h2 id="overlay-title">Find a good story</h2><label for="search-query">Title, TV show, or author</label><input id="search-query" maxlength="200" placeholder="Search your library"><div class="actions"><button id="search-go" class="primary">Search</button><button class="secondary" data-close>Cancel</button></div>'); $('#search-go').onclick = search; $('#search-query').onkeydown = function (e) { if (e.key === 'Enter') { e.preventDefault(); search(); } }; };
  function search() { var text = $('#search-query').value.trim(); if (!text) { focus($('#search-query')); return; } closeOverlay(); view = 'search'; group = ''; query = text; offset = 0; document.querySelectorAll('nav button').forEach(function (b) { b.classList.remove('active'); }); load(); }
  function exitPrompt() { openOverlay('<h2 id="overlay-title">Done for now?</h2><p>Your progress is saved to your Reel account.</p><div class="actions"><button class="primary" data-close>Keep browsing</button><button class="secondary" data-confirm-exit>Exit Reel</button></div>'); }
  function position() { return ReelLogic.clampPosition(mediaOffset + (video.currentTime || 0), active ? active.duration : 0); }
  async function saveProgress(watched) {
    if (!active || pending || playbackFailed || progressBusy) return;
    progressBusy = true; var id = active.id, at = position();
    try { await api('/api/items/'+id+'/progress','POST',{position:at,watched:!!watched||creditsFinishedItem===active}); }
    catch (e) { toast('Progress could not sync. Check your server connection.'); }
    finally { progressBusy = false; }
  }
  async function releaseJob() { var old = job; job = null; if (old) { try { await api('/api/hls/'+old.id,'DELETE',{}); } catch (e) {} } }
  function clearMedia() { video.pause(); if (hls) { hls.destroy(); hls = null; } video.removeAttribute('src'); while (video.firstChild) video.removeChild(video.firstChild); video.load(); }
  async function openPlayer(id, start, current) {
    try {
      var item = await api('/api/items/'+id);
      if (current && !current()) return;
      if (active) await closePlayer(false);
      if (current && !current()) return;
      active = item; tvAudio=preferredAudioIndex(item); nextItem = null; $('#next').hidden = true; $('#overlay').hidden = true; $('#player').hidden = false;
      $('#quality').value = item.dvdTitle && quality === 'direct' ? 'auto' : quality;
      $('#quality option[value="direct"]').disabled = !!item.dvdTitle;
      $('#player-title').textContent = item.title; $('#audio-title').textContent = item.book || item.title; $('#audio-art').hidden = item.kind !== 'audiobooks';
      $('#duration').textContent = D(item.duration); $('#subtitles').innerHTML = '<option value="">Subtitles off</option>'+(item.subtitles || []).map(function (s) { return '<option value="'+E(s.id)+'">'+E(s.label)+'</option>'; }).join('');
      $('#subtitles').hidden = !(item.subtitles || []).length;
      api('/api/items/'+id+'/next').then(function (r) { if (active && active.id === id) { nextItem = r.item; $('#next').hidden = !r.item; } }).catch(function () {});
      await startPlayback(start === undefined ? item.watched ? 0 : item.position || 0 : start, current);
    } catch (e) { toast(errorMessage(e)); }
  }
  function preferredAudioIndex(item) {
    var tracks = item && item.audioTracks || [], i, track, language;
    for (i = 0; i < tracks.length; i++) if (tracks[i].index === item.defaultAudioIndex) return item.defaultAudioIndex;
    for (i = 0; i < tracks.length; i++) {
      track = tracks[i]; language = String(track.language || String(track.label || '').split(/\s/)[0]).trim().toLowerCase().replace(/_/g,'-').split('-')[0];
      if (language === 'eng' || language === 'en' || language === 'english') return track.index;
    }
    return tracks.length ? tracks[0].index : undefined;
  }
  function usesOriginal() {
    var tracks = active && active.audioTracks || [];
    return quality === 'direct' && active && !active.dvdTitle && (!tracks.length || tvAudio === tracks[0].index);
  }
  async function startPlayback(at, current, shouldPlay) {
    if (!active) return;
    var mine = ++playVersion, id = active.id; pending = true; playbackFailed = false; reportActivity('stopped'); at = ReelLogic.clampPosition(at,active.duration); requestedAt = at;
    clearMedia(); await releaseJob(); mediaOffset = 0; $('#player-message').textContent = 'Getting your story ready…'; $('#elapsed').textContent = D(at); showControls();
    if (current && !current()) return;
    function playWhenReady() {
      if (mine !== playVersion) return;
      if (shouldPlay !== false && !document.hidden) return video.play();
      $('#play-pause').textContent = 'Play';
      $('#player-message').textContent = '';
    }
    try {
      if (usesOriginal()) {
        video.src = '/api/items/'+id+'/stream';
        video.onloadedmetadata = function () { if (mine === playVersion) { video.currentTime = at; pending = false; attachSubtitle(); Promise.resolve(playWhenReady()).catch(playError); } };
        video.load();
      } else {
        var request={position:at,quality:quality === 'direct' ? 'auto' : quality,audio:tvAudio};
        var started = await api('/api/items/'+id+'/play','POST',window.ReelStreamOptions?window.ReelStreamOptions(request):request);
        if (mine !== playVersion || current && !current()) { api('/api/hls/'+started.id,'DELETE',{}).catch(function () {}); return; }
        job = started; mediaOffset = started.offset || 0; video.onloadedmetadata = function () { if (mine === playVersion) { pending = false; attachSubtitle(); } };
        if (video.canPlayType('application/vnd.apple.mpegurl') && /Web0S|webOS|NetCast/i.test(navigator.userAgent)) { video.src = started.url; video.load(); await playWhenReady(); }
        else if (window.Hls && Hls.isSupported()) {
          hls = new Hls({startPosition:0,enableWorker:true,maxBufferLength:30,maxLiveSyncPlaybackRate:1});
          hls.on(Hls.Events.ERROR,function (event,data) { if (data.fatal && mine === playVersion) playError(Error('Playback interrupted. Press Play to reconnect, or choose another quality.')); });
          hls.loadSource(started.url); hls.attachMedia(video);
          hls.on(Hls.Events.MANIFEST_PARSED,function () { Promise.resolve(playWhenReady()).catch(playError); });
        } else if (video.canPlayType('application/vnd.apple.mpegurl')) { video.src = started.url; video.load(); await playWhenReady(); }
        else throw Error('Compatible streaming is unavailable in this browser. Try Original for an H.264/AAC MP4.');
      }
      focus($('#play-pause'));
    } catch (e) { if (mine === playVersion) { pending = false; playError(e); } }
  }
  function playError(error) { retryAt = video.readyState ? position() : requestedAt; playbackFailed = true; pending = false; reportActivity('stopped'); $('#play-pause').textContent = 'Retry'; $('#player-message').textContent = error.message || 'Cannot play this file. Try compatible quality.'; showControls(); }
  async function closePlayer(refresh) {
    ++playVersion; reportActivity('stopped'); await saveProgress(false); reportActivity('stopped'); pending = true; clearMedia(); await releaseJob(); active = null; pending = false;
    $('#player').hidden = true; clearTimeout(controlsTimer); if (refresh !== false) await load();
  }
  async function seek(at, shouldPlay) { if (!active || pending) return; at = ReelLogic.clampPosition(at,active.duration); if (usesOriginal()) video.currentTime = at; else { await saveProgress(false); await startPlayback(at, null, shouldPlay); } showControls(); }
  async function togglePlay() { if (!active || pending) return; if (playbackFailed) await startPlayback(retryAt); else if (!video.paused) video.pause(); else if (!usesOriginal()) await startPlayback(position()); else video.play().catch(playError); showControls(); }
  function showControls() { controlsVisible = true; $('#player-ui').style.opacity = '1'; clearTimeout(controlsTimer); controlsTimer = setTimeout(function () { if (!video.paused && !pending && $('#audio-art').hidden) { controlsVisible = false; $('#player-ui').style.opacity = '0'; } }, 5500); }
  $('#player-back').onclick = function () { closePlayer(); }; $('#play-pause').onclick = togglePlay;
  $('#rewind').onclick = function () { seek(position()-30); }; $('#forward').onclick = function () { seek(position()+30); };
  $('#seek').onchange = function () { if (active) seek(Number(this.value)/1000*active.duration); };
  $('#quality').onchange = async function () { var at = position(); quality = this.value; try { localStorage.setItem('reel-tv-quality',quality); } catch (e) {} await startPlayback(at); };
  $('#next').onclick = function () { if (nextItem) openPlayer(nextItem.id,0); };
  $('#fullscreen').onclick = function () { var promise = document.fullscreenElement ? document.exitFullscreen() : $('#player').requestFullscreen ? $('#player').requestFullscreen() : null; if (promise && promise.catch) promise.catch(function () { toast('Full screen is controlled by your TV.'); }); };
  $('#subtitles').onchange = attachSubtitle;
  function attachSubtitle() {
    while (video.firstChild) video.removeChild(video.firstChild);
    if (!active || !$('#subtitles').value) return;
    var track = document.createElement('track'); track.kind = 'subtitles'; track.label = 'Subtitles'; track.srclang = 'en'; track.default = true; track.src = '/api/items/'+active.id+'/subtitles/'+encodeURIComponent($('#subtitles').value);
    var shift = mediaOffset;
    track.onload = function () { var cues = Array.from(track.track.cues || []); cues.forEach(function (cue) { if (cue.endTime <= shift) track.track.removeCue(cue); else { cue.startTime = Math.max(0,cue.startTime-shift); cue.endTime = Math.max(0,cue.endTime-shift); } }); track.track.mode = 'showing'; };
    track.onerror = function () { toast('This subtitle track could not be loaded.'); }; video.appendChild(track);
  }
  video.addEventListener('playing',function () { pending = false; playbackFailed = false; reportActivity('playing'); $('#player-message').textContent = ''; $('#play-pause').textContent = 'Pause'; showControls(); });
  video.addEventListener('pause',function () { $('#play-pause').textContent = 'Play'; if (active && !pending) { saveProgress(false); if (!video.ended) reportActivity('paused'); } showControls(); });
  video.addEventListener('waiting',function () { if (active) $('#player-message').textContent = 'Buffering…'; });
  video.addEventListener('timeupdate',function () { if (active && !pending) { $('#elapsed').textContent = D(position()); $('#seek').value = Math.round(position()/active.duration*1000) || 0; } });
  video.addEventListener('error',function () { if (active) playError(Error('This format could not play. Select compatible quality and try again.')); });
  video.addEventListener('ended',async function () { if (!active) return; reportActivity('stopped'); await saveProgress(position() >= active.duration*.95); $('#player-message').textContent = nextItem ? 'Finished. Your next episode or part is ready.' : 'Thanks for watching.'; showControls(); if (nextItem) focus($('#next')); });
  $('#player').addEventListener('mousemove',showControls);
  document.addEventListener('visibilitychange',function () { if (document.hidden && active) { saveProgress(false); video.pause(); } });
  window.addEventListener('pagehide',function () { if (!active || pending || !me) return; fetch('/api/items/'+active.id+'/progress',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-Reel-Request':'1','X-Reel-CSRF':me.csrf},body:JSON.stringify({position:position()}),keepalive:true}).catch(function () {}); });
  setInterval(function () { if (active && !pending && !playbackFailed && !video.ended) { if (!video.paused) saveProgress(false); reportActivity(video.paused?'paused':'playing'); } },10000);
  function activeScope() { return !$('#player').hidden ? $('#player') : !$('#overlay').hidden ? $('#overlay') : !$('#auth').hidden ? $('#auth') : $('#app'); }
  function focusables() { return Array.from(activeScope().querySelectorAll('button:not(:disabled),input:not(:disabled),select,a[href]')).filter(function (e) { return !!e.getClientRects().length && !e.closest('[hidden]'); }); }
  function back() { if (!$('#player').hidden) { closePlayer(); return; } if (!$('#overlay').hidden) { closeOverlay(); return; } if (group) { navigate(view); return; } if (view !== 'home' && me) { navigate('home'); return; } if (me) exitPrompt(); }
  // The All / Kids / Non-kids row is narrower than the posters under it, so Up and Down between the
  // menu and the posters always stop there, and Left and Right do not leave it.
  function throughTabs(from, to, direction) {
    var tabs = $('#main .subsection-tabs'), grid = $('#main .grid'), header = $('#app header');
    if (!tabs) return to;
    if (tabs.contains(from)) return /left|right/.test(direction) && !tabs.contains(to) ? from : to;
    if (direction === 'up' && grid && grid.contains(from) && !grid.contains(to) || direction === 'down' && header.contains(from) && !header.contains(to)) return subsectionTab(chosen[view]) || to;
    return to;
  }
  document.addEventListener('keydown',function (event) {
    var code = event.keyCode, key = event.key, input = document.activeElement;
    if (key === 'Escape' || key === 'BrowserBack' || code === 461 || (key === 'Backspace' && !/INPUT|TEXTAREA/.test(input.tagName))) { event.preventDefault(); back(); return; }
    if (!$('#player').hidden) {
      if (key === 'MediaPlayPause' || key === ' ' && input.tagName !== 'SELECT' || code === 179 || code === 415 || code === 19) { event.preventDefault(); if (code === 415 && !video.paused || code === 19 && video.paused) return; togglePlay(); return; }
      if (code === 417 || code === 412) { event.preventDefault(); seek(position()+(code === 417 ? 30 : -30)); return; }
      if (code === 413) { event.preventDefault(); closePlayer(); return; }
      if (!controlsVisible) { event.preventDefault(); if (key === 'ArrowLeft' || key === 'ArrowRight') seek(position()+(key === 'ArrowRight' ? 30 : -30)); else if (key === 'Enter') togglePlay(); else { showControls(); focus($('#play-pause')); } return; }
      showControls();
    }
    if (key === 'Tab') { var list = focusables(), index = list.indexOf(input); event.preventDefault(); focus(list[(index+(event.shiftKey ? -1 : 1)+list.length)%list.length]); return; }
    if (!/^Arrow/.test(key)) return;
    if (input.tagName === 'SELECT' || input.tagName === 'INPUT' && (key === 'ArrowLeft' || key === 'ArrowRight')) return;
    event.preventDefault(); var candidates = focusables(); if (candidates.indexOf(input) < 0) { focus(candidates[0]); return; }
    var rect = input.getBoundingClientRect(); var boxes = candidates.filter(function (x) { return x !== input; }).map(function (x) { var r = x.getBoundingClientRect(); return {id:x,left:r.left,top:r.top,width:r.width,height:r.height}; });
    var direction = key.slice(5).toLowerCase(); focus(throughTabs(input,ReelLogic.nextFocus(rect,boxes,direction),direction));
  });
  function clock() { $('#clock').textContent = new Date().toLocaleTimeString([], {hour:'numeric',minute:'2-digit'}); }
  clock(); setInterval(clock,60000); boot();
}());
