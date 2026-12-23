'use strict';
const $=selector=>document.querySelector(selector);
const escapeHTML=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const E=escapeHTML;
let me=null, view='home', search='', currentSeries='', currentBook='', pageOffset=0, renderVersion=0, setupRequired=false;
let collectionPage=null, collectionLoading=false, eveningMinutes=0, selectedSeason='';

function nextForPlayer(id,history){
 const selection=window.ReelSession?.next(id);
 return selection ? Promise.resolve(selection) : api('/api/items/'+id+'/next?continuous=1&exclude='+encodeURIComponent(history.join(',')));
}
function openFollowing(id,audio=false){
 const selected=window.ReelSession?.find(id);
 if(selected)audio=isAudio(selected);
 return audio ? window.ReelBooks.open(id,0,true) : openPlayer(id,0,true);
}
let setupKey=new URLSearchParams(location.search).get('setup')||'';
if(setupKey)history.replaceState(null,'',location.pathname);
let active=null, hls=null, stream=null, offset=0, playVersion=0, retries=0, subtitleOffset=0, pendingPlay=false;
let heartbeat=null, nextItem=null, toastTimer;
let selectionVersion=0,progressChain=Promise.resolve(),playbackFailed=false;
window.ReelActivity=(()=>{
 const bytes=new Uint8Array(12);if(window.crypto?.getRandomValues)crypto.getRandomValues(bytes);else for(let i=0;i<bytes.length;i++)bytes[i]=Math.floor(Math.random()*256);
 const clientId='web-'+Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
 let sequence=0;
 function report(item,state,keepalive=false){
  if(!me)return;
  const agent=navigator.userAgent||'';
  const device=/Android/i.test(agent)&&(/\bwv\b/i.test(agent)||document.documentElement.classList.contains('reel-android-player'))?'android':'web';
  const body={clientId,sequence:sequence=Math.max(Date.now(),sequence+1),state,device};
  if(state!=='stopped'&&item)body.itemId=item.id;
  fetch('/api/activity',{method:'POST',credentials:'same-origin',keepalive,headers:{'Content-Type':'application/json','X-Reel-Request':'1','X-Reel-CSRF':me.csrf},body:JSON.stringify(body)}).catch(()=>{});
 }
 return {report,stop:()=>report(null,'stopped',true)};
})();
function autoplayEnabled(){return ReelContinuous.preference(localStorage,'reel-autoplay-'+(me?.id||''));}
function syncAutoplay(){const enabled=autoplayEnabled();$('#autoplay').textContent='Autoplay: '+(enabled?'On':'Off');$('#autoplay').setAttribute('aria-pressed',String(enabled));}
const queue=new ReelContinuous.Queue({fetch:nextForPlayer,save:done=>saveProgress(done),autoplay:autoplayEnabled,blocked:()=>pendingPlay,open:id=>openFollowing(id),message:text=>{$('#player-message').textContent=text;},changed:state=>{nextItem=state.result;$('#next-episode').disabled=state.busy||pendingPlay;$('#next-episode').title=nextItem?'Play '+nextItem.title:'Find the next media';}});
const video=$('#video');
function preferredAudioIndex(item){
 const tracks=item?.audioTracks||[];
 if(tracks.some(track=>track.index===item.defaultAudioIndex))return item.defaultAudioIndex;
 const english=tracks.find(track=>['en','eng','english'].includes(String(track.language||track.label?.split(/\s/)[0]||'').trim().toLowerCase().replace(/_/g,'-').split('-')[0]));
 return (english||tracks[0])?.index;
}
let initializedAudioOptions=null;
function initializeAudioSelection(item){
 const select=$('#audio');
 if(!item||!select.firstElementChild||select.firstElementChild===initializedAudioOptions)return;
 initializedAudioOptions=select.firstElementChild;
 const preferred=preferredAudioIndex(item);
 if(preferred!==undefined)select.value=String(preferred);
}
// Existing Android APKs bundle the player UI. Its option rebuild runs before
// startPlayback's first await resumes; initialize it without changing user choices.
new MutationObserver(()=>initializeAudioSelection(active)).observe($('#audio'),{childList:true});

// Download the local HLS engine alongside the first stream request. Direct
// playback needs no engine. A failed download still allows native HLS and retry.
let loadingHls;
function prepareHls(){
 if(window.Hls)return;
 if(loadingHls)return loadingHls;
 loadingHls=new Promise(resolve=>{
  const script=document.createElement('script');
  script.src=document.documentElement.dataset.hlsSrc||'/vendor/hls.min.js';
  const finish=()=>{
   clearTimeout(timer);
   script.onload=script.onerror=null;
   script.remove();
   loadingHls=null;
   resolve();
  };
  const timer=setTimeout(finish,15000);
  script.onload=script.onerror=finish;
  document.head.append(script);
 });
 return loadingHls;
}
async function api(path,method='GET',body,signal){
 const headers={'X-Reel-Request':'1'};
 if(method!=='GET'){headers['Content-Type']='application/json';if(me)headers['X-Reel-CSRF']=me.csrf;}
 const engine=method==='POST'&&path.endsWith('/play')?prepareHls():null;
 const response=await fetch(path,{method,headers,body:body===undefined?undefined:JSON.stringify(body),credentials:'same-origin',signal});
 let value;try{value=await response.json();}catch{value={error:'The server returned an unreadable response.'};}
 if(!response.ok){const error=new Error(value.error||'The request failed.');error.status=response.status;throw error;}
 if(engine)await engine;
 return value;
}
function toast(message){$('#toast').textContent=message;$('#toast').hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('#toast').hidden=true,5500);}
function duration(seconds){seconds=Math.max(0,Math.floor(seconds||0));const h=Math.floor(seconds/3600),m=Math.floor(seconds%3600/60),s=seconds%60;return h?`${h}:${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`:`${m}:${String(s).padStart(2,'0')}`;}
function runtime(seconds){const minutes=Math.max(1,Math.round(seconds/60));return minutes>=60?`${Math.floor(minutes/60)}h ${minutes%60}m`:`${minutes}m`;}
function meta(item){
 if(item.kind==='music'){
  return `<span>${E(item.artist||'Unknown artist')}</span>
    ${item.duration?`<span class="track-time">${duration(item.duration)}</span>`:''}
    ${item.album?`<span class="track-album">${E(item.album)}</span>`:''}`;
 }
 return [item.year,item.moviePartCount?`${item.moviePartCount} DVD titles`:item.dvdTitle?`DVD · Title ${item.dvdTitle}`:item.kind==='tv'?`S${String(item.season||0).padStart(2,'0')} · E${String(item.episode||0).padStart(2,'0')}`:null,item.duration?runtime(item.duration):null].filter(Boolean).map(x=>`<span>${E(x)}</span>`).join('<span aria-hidden="true">·</span>');}
function watchProgress(item) {
 if (!(item.position>0 && item.duration>0)) return '';
 const percent=Math.min(100,item.position/item.duration*100);
 return `<progress class="watch-progress" max="100" value="${percent}" aria-label="Playback progress"></progress>`;
}
function isAudio(item) {
 return item.kind==='music' || item.kind==='audiobooks';
}
function poster(item,showStatus=true) {
 const title=item.title||item.series||'';
 const sound=isAudio(item);
 const badge=item.unavailable?'Offline':!sound&&item.height>=2160?'4K':item.watched?(sound?'Played':'Watched'):'';
 // Give unillustrated titles a stable cover even when the image fails to load.
 let tone=0;
 for(const char of title)tone=(tone*31+char.charCodeAt(0))%6;
 return `<div class="poster${sound?' sound-cover':''}">
   <div class="poster-fallback" data-tone="${tone}" aria-hidden="true"><span>${E(title)}</span></div>
   ${item.image?`<img src="${E(item.image)}" alt="" loading="lazy">`:''}
   ${showStatus&&badge?`<span class="badge">${badge}</span>`:''}
   ${showStatus?watchProgress(item):''}
 </div>`;
}
function card(item) {
 const title=item.kind==='tv'&&item.series?item.series+' · '+item.title:item.title;
 return `<button class="card${item.kind==='music'?' music-card':''}" ${homeTarget(item)} aria-label="Open ${E(title)}">
   ${poster(item)}<h3>${E(title)}</h3><div class="meta">${meta(item)}</div>
 </button>`;
}
function decorateMovieParts(item){
 if(!item.movieParts?.length)return;
 const body=$('#detail-body'),host=body.querySelector('.reel-detail-content')||body;
 const heading=body.querySelector('h1');if(heading)heading.textContent=item.movieTitle||item.title;
 const section=document.createElement('section');section.className='movie-parts';
 section.innerHTML=`<h2>DVD titles</h2><p class="small muted">Choose a part to play. Progress is saved separately for each title.</p><div class="movie-parts-list">${item.movieParts.map(part=>`<button class="secondary movie-part" data-movie-part="${E(part.id)}" aria-pressed="${part.id===item.id}"><span>${E(part.dvdDisc)} · Title ${Number(part.dvdTitle)}</span><span class="small muted">${E(runtime(part.duration))}${part.watched?' · Watched':part.position>5?' · Resume '+E(duration(part.position)):''}</span></button>`).join('')}</div>`;
 for(const button of section.querySelectorAll('[data-movie-part]'))button.onclick=()=>openPlayer(button.dataset.moviePart).catch(error=>toast(error.message));
 host.append(section);
}
function empty(title,copy,button=''){return `<section class="empty"><span class="symbol" aria-hidden="true">▷</span><h2>${E(title)}</h2><p>${E(copy)}</p>${button}</section>`;}
function legacyVideoPlayer() {
 return window.ReelPlayerUi && !window.ReelPlayerUi.freshDirectPlay;
}
async function playFromHome(id) {
 if (!legacyVideoPlayer()) return openPlayer(id);
 // Older APKs keep a private title cache. Their details request refreshes
 // that cache and retains any in-flight local saves before we start playback.
 const viewer=me;
 await details(id);
 if (viewer===me && $('#detail').open) $('#detail-play')?.click();
}
function showAuth(){
 eveningMinutes=0;
 window.ReelSession?.clear();
 window.ReelBooks?.cancelSelection?.();
 // Discard the private cache in older WebViews when the viewer signs out.
 if (me && window.ReelAppReady && legacyVideoPlayer()) { location.reload(); return; }
 me=null;$('#app').hidden=true;$('#auth').hidden=false;$('#auth-title').textContent=setupRequired?'Your cinema starts here.':'Welcome back.';$('#auth-copy').textContent=setupRequired?'Create the administrator account for this server.':'Sign in to your private media library.';$('#login-button').textContent=setupRequired?'Create my account':'Sign in';$('#password').autocomplete=setupRequired?'new-password':'current-password';$('#password').minLength=setupRequired?12:1;if(setupRequired&&!setupKey)$('#login-error').textContent='Open the setup link shown in the server launch window on your Windows computer.';}
async function showApp(startup={}){
 subsections=startup.subsections??await api('/api/subsections');
 selectedSubsections.movies=selectedSubsections.shows='';
 setupRequired=false;setupKey='';$('#password').value='';
 $('#auth').hidden=true;$('#app').hidden=false;
 $('#account-name').textContent=me.name;
 $('#avatar').textContent=me.name.slice(0,1).toUpperCase();
 syncAutoplay();window.ReelHousehold?.signedIn();
 return navigate('home','','',startup.home);
}
$('#login-form').addEventListener('submit',async event=>{event.preventDefault();const button=$('#login-button');button.disabled=true;$('#login-error').textContent='';try{me=await api(setupRequired?'/api/setup':'/api/login','POST',{name:$('#username').value,password:$('#password').value,key:setupKey});await showApp();}catch(error){$('#login-error').textContent=error.message;}finally{button.disabled=false;}});
async function boot(){
 try{
  window.ReelBootStatus=api('/api/status');
  const status=await window.ReelBootStatus;
  if(status.app!=='ReelMedia')throw Error('This is not a Reel server.');
  setupRequired=status.setupRequired;
  if(!setupRequired){
   try{
    const {home,subsections,...account}=await api('/api/me?home=1').catch(error=>{
     if(error.status===401)throw error;
     // A failed shelf read should still leave the account and library retry available.
     return api('/api/me');
    });
    me=account;
    await showApp({home,subsections});
    return;
   }catch(error){if(error.status!==401)throw error;}
  }
  showAuth();
 }catch(error){
  showAuth();
  $('#login-error').textContent='Unable to reach Reel. Check that your server and mesh VPN are running.';
 }finally{
  window.ReelAppReady=true;
  window.dispatchEvent(new Event('reel:ready'));
 }
}
function navigate(next,series='',book='',initialHome){
 clearTimeout(searchTimer);
 if(series&&next!==view)selectedSubsections.shows='';
 view=next;currentSeries=series;currentBook=book;selectedSeason='';pageOffset=0;search='';$('#search').value='';
 syncSearchScope();
 document.querySelectorAll('[data-view]').forEach(button=>{
  const current=button.dataset.view===next;
  button.classList.toggle('active',current);
  if(current)button.setAttribute('aria-current','page');
  else button.removeAttribute('aria-current');
 });
 $('#settings-button').classList.toggle('active',next==='settings');
 if(next==='settings')$('#settings-button').setAttribute('aria-current','page');
 else $('#settings-button').removeAttribute('aria-current');
 window.scrollTo?.(0,0);
 return loadView(false,initialHome);
}
document.querySelectorAll('[data-view]').forEach(button=>button.addEventListener('click',()=>navigate(button.dataset.view)));
$('#settings-button').addEventListener('click',()=>navigate('settings'));
$('#account-button').addEventListener('click',()=>navigate('settings'));
let searchTimer;$('#search').addEventListener('input',()=>{
 window.ReelBooks?.cancelSelection?.();
 clearTimeout(searchTimer);
 searchTimer=setTimeout(()=>{search=$('#search').value.trim();pageOffset=0;loadView();},300);
});
function collectionTools(seasons) {
 if(view==='movies'){
  const options=[30,45,60,90,120,150,180].map(n=>`<option value="${n}" ${n===eveningMinutes?'selected':''}>${n} min left or less</option>`).join('');
  return `<label class="evening">Fits my evening <select id="evening"><option value="0">Any length</option>${options}</select></label>`;
 }
 if(!currentSeries||search||!seasons)return '';
 const missing=seasons.filter(s=>s.gaps?.length).map(s=>'Season '+s.season+' · '+s.gaps.map(([a,b])=>a===b?'E'+a:'E'+a+'–'+b).join(', '));
 let lastSeason=0;
 for(const {season} of seasons){
  if(season>lastSeason+1&&lastSeason>0)missing.push(season===lastSeason+2?'Season '+(lastSeason+1):'Seasons '+(lastSeason+1)+'–'+(season-1));
  if(season>0)lastSeason=season;
 }
 const options=seasons.map(s=>{
  const number=String(Number(s.season)||0);
  return `<option value="${number}" ${number===selectedSeason?'selected':''}>${number==='0'?'Specials':'Season '+number}</option>`;
 });
 const picker=seasons.length>1||selectedSeason?'<label class="evening">Season <select id="season-choice"><option value="">All seasons</option>'+options.join('')+'</select></label>':'';
 return picker+(missing.length?'<p class="small muted">Possible gaps · '+E(missing.join(' / '))+'</p>':'');
}
$('#main').addEventListener('change',event=>{
 if(event.target.id==='season-choice')selectedSeason=event.target.value;
 else if(event.target.id==='evening')eveningMinutes=Number(event.target.value);
 else return;
 pageOffset=0;loadView();
});
async function loadView(append=false,initialHome){
 if(!append)window.ReelBooks?.cancelSelection?.();
 // Only an explicit Load more request may append. Detail/player refreshes reload
 // the already browsed range, and offsets are committed only after success.
 if(append&&(collectionLoading||!collectionPage?.hasMore||!pageOffset))return;
 const version=++renderVersion,main=$('#main'),previousPage=collectionPage,previousOffset=pageOffset;
 const previousGrid=main.querySelector('.collection-grid');let queryKey='';
 collectionLoading=true;const button=main.querySelector('[data-more]');
 if(button){button.disabled=true;button.textContent='Loading…';}
 try{
 if(view==='settings'&&!search){$('#breadcrumb').textContent=me.admin?'Server settings':'Your account';return await settings(version);}
 const names={home:'Home',movies:'Movies',shows:'TV shows',audiobooks:'Audiobooks',music:'Music',favorites:'Favorites'};syncSearchScope();$('#breadcrumb').textContent=hasSubsections()?[names[view],subsectionName(currentSubsection()),search?'Search':''].filter(Boolean).join(' / '):search?'Search':names[view]||'Your library';
 if(view==='home'&&!search){
  const home=initialHome??await api('/api/home');if(version!==renderVersion)return;
  showHome(main,home);
  return;
 }
 if(view==='audiobooks'&&!currentBook&&!search){const books=await api('/api/books');if(version!==renderVersion)return;main.innerHTML=`<div class="page-heading"><div><h1>Audiobooks</h1><p class="muted">${books.length} book${books.length===1?'':'s'} in your collection</p></div>${me.admin?'<button class="secondary" data-settings>Add an audiobook library</button>':''}</div>`+(books.length?`<div class="grid">${books.map(shelfCard).join('')}</div>`:empty('Make room for a good listen.','Add an Audiobooks library in Settings. MP3, M4B, M4A, FLAC, OGG, and WAV are supported, with saved progress and chapter controls.',me.admin?'<button class="primary" data-settings>Add an audiobook library</button>':''));return;}
 if(view==='shows'&&!currentSeries&&!search){const series=await api('/api/series?'+new URLSearchParams(currentSubsection()?{subsection:currentSubsection()}:{}));if(version!==renderVersion)return;main.innerHTML=`<div class="page-heading"><div><h1>TV shows</h1><p class="muted">${series.length} series${currentSubsection()?' in '+E(subsectionName(currentSubsection())):' in your collection'}</p></div></div>`+subsectionTabs()+subsectionHelp()+(series.length?`<div class="grid">${series.map(s=>`<div class="series-card"><button class="card" data-series="${E(s.series)}">${poster(s)}<h3>${E(s.series)}</h3><p class="small muted">${s.count} episode${s.count===1?'':'s'}</p></button>${me.admin?`<button class="series-poster-action" data-poster="${E(s.id)}" data-poster-series="${E(s.series)}" aria-label="Change poster for ${E(s.series)}">Change poster</button>`:''}</div>`).join('')}</div>`:empty(currentSubsection()?'No '+subsectionName(currentSubsection())+' shows yet.':'A place for every episode.',currentSubsection()?'Browse All and open an episode to label its whole series, or set a library default in Settings.':'Add a TV folder in Settings to get started.',me.admin&&!currentSubsection()?'<button class="primary" data-settings>Add a library</button>':''));return;}
 const query=new URLSearchParams({limit:'48'});
 if(hasSubsections()){query.set('kind',view==='movies'?'movies':'tv');if(currentSubsection())query.set('subsection',currentSubsection());if(currentSeries)query.set('series',currentSeries);}
 if(search)query.set('search',search);else{if(view==='audiobooks')query.set('kind','audiobooks');if(view==='music')query.set('kind','music');if(currentBook)query.set('book',currentBook);if(view==='favorites')query.set('view','favorites');if(view==='home')query.set('sort','recent');}
 if(view==='movies'&&eveningMinutes)query.set('minutesLeft',String(eveningMinutes));
 if(currentSeries&&!search){
  query.set('seasonIndex','1');
  if(selectedSeason)query.set('season',selectedSeason);
 }
 let seasons;
 queryKey=query.toString();
 const sameCollection=previousPage?.key===queryKey&&previousOffset>0&&previousGrid;
 if(append&&!sameCollection)return;
 const ids=append?new Set(previousPage.ids):new Set(),items=[];
 const targetOffset=sameCollection?previousOffset:0;
 let nextOffset=append?previousOffset:0,total=0,hasMore=false;
 do{
  query.set('offset',String(nextOffset));
  const page=await api('/api/items?'+query);if(version!==renderVersion)return;
  if(Number(page.offset)!==nextOffset)throw Error('The server returned the wrong page. Please try again.');
  seasons=page.seasons || seasons;
  let added=0;
  for(const item of page.items){const id=String(item.id);if(ids.has(id))continue;ids.add(id);items.push(item);added++;}
  // Consume the raw page size, not the number of unique cards or a fixed 48.
  // A repeated/empty page must never leave an endless Load more button.
  nextOffset+=page.items.length;total=page.total;
  hasMore=page.items.length>0&&added>0&&nextOffset<total;
 }while(!append&&hasMore&&nextOffset<targetOffset);
 const data={items,total};
 collectionPage={key:queryKey,ids,hasMore};pageOffset=nextOffset;
 const more=hasMore?'<button class="secondary load-more" data-more>Load more</button>':'';
 if(append){previousGrid.insertAdjacentHTML('beforeend',items.map(card).join(''));main.querySelector('.load-more')?.remove();main.insertAdjacentHTML('beforeend',more);return;}
 if(!data.total&&view==='music'&&!search){main.innerHTML=`<div class="page-heading"><div><h1>Music</h1><p class="muted">Your tracks will appear here.</p></div>${musicTools()}</div>`+empty('Put on some music.','Upload audio tracks here, or add a Music folder in Settings. MP3, M4A, FLAC, OGG, and WAV are supported.');return;}
 if(!data.total&&currentSeries&&!search&&selectedSeason){
  main.innerHTML='<h1>'+E(currentSeries)+'</h1>'+collectionTools(seasons)+empty('No episodes in this season.','Choose All seasons to see the rest of this show.');return;
 }
 if(!data.total&&view==='movies'&&eveningMinutes){
  main.innerHTML='<h1>Movies</h1>'+subsectionTabs()+collectionTools()+empty('No movies fit that time.','Choose a longer evening or another subsection.');return;
 }
 if(!data.total){const sectionEmpty=hasSubsections()&&currentSubsection();main.innerHTML=(hasSubsections()?`<div class="page-heading"><div><h1>${E(search?'Search results':currentSeries||names[view])}</h1><p class="muted">0 titles${search?' matching “'+E(search)+'”':''}</p></div>${currentSeries?'<button class="secondary" data-shows>← TV shows</button>':''}</div>`+subsectionTabs()+subsectionHelp():'')+empty(search?'No matches yet.':sectionEmpty?'No '+subsectionName(currentSubsection())+' titles yet.':view==='favorites'?'Keep your favorites close.':'Your cinema starts here.',search?(hasSubsections()?'Try another title or choose a different subsection.':'Try another title or series name.'):sectionEmpty?'Browse All to label titles, or set a library default in Settings.':view==='favorites'?'Open any title and tap Favorite to save it here.':'Connect your media folders. Reel will keep the files on your NAS and build your private library.',me.admin&&!search&&!sectionEmpty&&view!=='favorites'?'<button class="primary" data-settings>＋ Add your first library</button>':'');return;}
 let html=`<div class="page-heading"><div><h1>${E(search?'Search results':currentSeries||(currentBook?data.items[0]?.book:'')||names[view]||'Your library')}</h1><p class="muted">${data.total} ${currentSeries?(data.total===1?'episode':'episodes'):currentBook?(data.total===1?'part':'parts'):view==='music'?(data.total===1?'track':'tracks'):(data.total===1?'title':'titles')}${search?' matching “'+E(search)+'”':''}</p></div>${view==='music'&&!search?musicTools():currentSeries?'<button class="secondary" data-shows>← TV shows</button>':currentBook?'<button class="secondary" data-browse="audiobooks">← All audiobooks</button>':''}</div>`;
 main.innerHTML=html+subsectionTabs()+subsectionHelp()+collectionTools(seasons)+`<div class="grid collection-grid">${data.items.map(card).join('')}</div>`+more;
 }catch(error){
  if(version!==renderVersion)return;
  if(error.status===401){showAuth();return;}
  if(previousGrid&&previousPage?.key===queryKey&&previousOffset>0){collectionPage=previousPage;pageOffset=previousOffset;toast(error.message);}
  else{collectionPage=null;pageOffset=0;main.innerHTML=empty('Couldn’t load your library.',error.message,'<button class="primary" data-retry>Try again</button>');}
 }finally{
  if(version===renderVersion){collectionLoading=false;const more=main.querySelector('[data-more]');if(more){more.disabled=false;more.textContent='Load more';}}
 }
}
$('#main').addEventListener('click',async event=>{
 const target=event.target.closest('button');
 if(!target)return;
 if(target.matches('[data-item],[data-play],[data-poster],[data-logout]'))window.ReelBooks?.cancelSelection?.();
 try{if(target.dataset.poster){await window.ReelArtwork?.open({id:target.dataset.poster,series:target.dataset.posterSeries,kind:'tv'},true);return;}if(target.dataset.browse){await navigate(target.dataset.browse);return;}if(target.dataset.book){await navigate('audiobooks','',target.dataset.book);return;}if(target.dataset.playAudio){await window.ReelBooks.open(target.dataset.playAudio);return;}if(target.dataset.bookItem){await window.ReelBooks.details(target.dataset.bookItem);return;}if(target.hasAttribute('data-music-upload')){document.querySelector('#music-files')?.click();return;}if(target.dataset.shelf){const row=document.getElementById(target.dataset.shelf);row?.scrollBy({left:Number(target.dataset.direction)*row.clientWidth*.85,behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});return;}if(target.dataset.item)await details(target.dataset.item);if(target.dataset.play)await playFromHome(target.dataset.play);if(target.dataset.series!==undefined){navigate('shows',target.dataset.series);}if(target.hasAttribute('data-settings'))navigate('settings');if(target.hasAttribute('data-shows'))navigate('shows');if(target.hasAttribute('data-more')){await loadView(true);}if(target.hasAttribute('data-retry'))loadView();if(target.hasAttribute('data-scan')||target.hasAttribute('data-rescan-library'))await startScan(target.hasAttribute('data-rescan-library')?Number(target.dataset.rescanLibrary):null);if(target.hasAttribute('data-logout')){await api('/api/logout','POST',{});showAuth();}if(target.dataset.removeLibrary&&confirm('Remove this library from Reel? Your media files will stay on the NAS.')){await api('/api/admin/libraries/'+target.dataset.removeLibrary,'DELETE',{});settings(++renderVersion);}if(target.dataset.removeUser&&confirm('Remove this account and revoke its sessions?')){await api('/api/admin/users/'+target.dataset.removeUser,'DELETE',{});settings(++renderVersion);}}catch(error){toast(error.message);}});

function musicTools(){return me.admin?'<div class="music-actions"><button class="primary" data-music-upload>＋ Upload tunes</button><button class="secondary" data-settings>Add Music folder</button><input id="music-files" type="file" accept=".mp3,.m4a,.m4b,.aac,.flac,.ogg,.opus,.wav,.aiff,.aif,.wma" multiple hidden aria-label="Choose music files"></div>':'';}
async function uploadMusic(files){const button=document.querySelector('[data-music-upload]');if(button)button.disabled=true;try{let index=0;for(const file of files){index++;if(file.size>512*1024*1024)throw Error(file.name+' is larger than 512 MB.');if(button)button.textContent='Uploading '+index+' of '+files.length+'…';const response=await fetch('/api/admin/music/upload?name='+encodeURIComponent(file.name),{method:'POST',headers:{'X-Reel-Request':'1','X-Reel-CSRF':me.csrf},credentials:'same-origin',body:file});const result=await response.json().catch(()=>({error:'The server returned an unreadable response.'}));if(!response.ok)throw Error(result.error||'Upload failed.');}if(button)button.textContent='Adding tracks…';for(let i=0;i<120;i++){const status=await api('/api/admin/status');if(!status.scan.running)break;await new Promise(resolve=>setTimeout(resolve,1000));}toast(files.length+' track'+(files.length===1?'':'s')+' uploaded.');await loadView();}finally{if(button){button.disabled=false;button.textContent='＋ Upload tunes';}}}
$('#main').addEventListener('change',event=>{if(event.target.id!=='music-files'||!event.target.files.length)return;const files=[...event.target.files];event.target.value='';uploadMusic(files).catch(error=>toast(error.message));});
async function details(id){const item=await api('/api/items/'+id);$('#detail-body').innerHTML=`<div class="detail-top">${poster(item)}<div class="detail-copy"><p class="eyebrow">${E(item.series||'YOUR COLLECTION')}</p><h1>${E(item.title)}</h1><div class="meta">${meta(item)}</div><div class="actions"><button class="primary" id="detail-play">▶ ${item.position>5&&!item.watched?'Resume '+duration(item.position):'Play'}</button><button class="secondary" id="detail-favorite">${item.favorite?'♥ Saved':'♡ Favorite'}</button></div>${item.position>5?'<button class="secondary small" id="from-start" style="margin-top:10px">Start from beginning</button>':''}</div></div><p class="detail-overview">${E(item.overview||'Part of your private collection.')}</p><div class="detail-info"><div class="meta"><span>${E(item.width)} × ${E(item.height)}</span><span>${E(item.video?.toUpperCase())}</span><span>${E(item.audio?.toUpperCase()||'No audio')}</span><span>${item.subtitles.length} subtitle track${item.subtitles.length===1?'':'s'}</span></div></div>`;window.ReelArtwork?.decorate(item);decorateMovieParts(item);window.ReelOfflineDetail?.(item);$('#detail').showModal();$('#detail-play').onclick=()=>{openPlayer(item.id).catch(e=>toast(e.message));};$('#from-start')?.addEventListener('click',()=>openPlayer(item.id,0).catch(e=>toast(e.message)));$('#detail-favorite').onclick=async()=>{try{item.favorite=!item.favorite;await api('/api/items/'+id+'/favorite','POST',{favorite:item.favorite});$('#detail-favorite').textContent=item.favorite?'♥ Saved':'♡ Favorite';}catch(error){toast(error.message);}};}
$('#close-detail').onclick=()=>{$('#detail').close();loadView();};

function householdUserRows(users){
 return users.map(user=>{
  const name=E(user.name),id=E(user.id);
  if(user.admin)return `<div class="status-line"><b>${name}</b><span>Administrator</span></div>`;
  return `<div class="household-viewer">
   <div class="status-line"><b>${name}</b><div class="household-actions">
    <button class="secondary small" type="button" data-open-reset aria-expanded="false" aria-controls="reset-${id}">Reset password</button>
    <button class="secondary small" type="button" data-remove-user="${id}">Remove account</button>
   </div></div>
   <form id="reset-${id}" data-reset-viewer="${id}" hidden>
    <label>New password for ${name}<input type="password" name="password" autocomplete="new-password" minlength="12" maxlength="256" required></label>
    <p class="small muted">Use 12–256 characters. Saving signs ${name} out on all devices.</p>
    <button type="submit" class="secondary small">Save password</button>
   </form><p class="small" data-reset-status role="status" hidden></p>
  </div>`;
 }).join('');
}
function bindViewerPasswordResets(list){
 list.addEventListener('click',event=>{
  const toggle=event.target.closest('[data-open-reset]');
  if(!toggle)return;
  const row=toggle.closest('.household-viewer'),form=row.querySelector('form');
  row.querySelector('[data-reset-status]').hidden=true;
  form.hidden=!form.hidden;
  toggle.setAttribute('aria-expanded',String(!form.hidden));
  if(form.hidden)form.reset();
  else form.elements.password.focus();
 });
 list.addEventListener('submit',async event=>{
  const form=event.target.closest('[data-reset-viewer]');
  if(!form)return;
  event.preventDefault();
  const row=form.closest('.household-viewer'),toggle=row.querySelector('[data-open-reset]');
  const status=row.querySelector('[data-reset-status]'),save=form.querySelector('[type=submit]');
  if(save.disabled)return;
  save.disabled=toggle.disabled=true;
  status.hidden=false;
  status.textContent='Saving password…';
  try{
   await api('/api/admin/users/'+encodeURIComponent(form.dataset.resetViewer)+'/password','POST',{password:form.elements.password.value});
   form.reset();form.hidden=true;
   toggle.setAttribute('aria-expanded','false');
   status.textContent='Password saved. '+row.querySelector('b').textContent+' can sign in with the new password.';
  }catch(error){status.textContent=error.message;}
  finally{save.disabled=toggle.disabled=false;}
  if(form.hidden)toggle.focus();
 });
}
function bindViewerAccountForm(form){
 const button=form.querySelector('button'),status=form.querySelector('[role=status]'),list=$('#household-users');
 form.addEventListener('invalid',event=>{
  if(event.target!==form.querySelector(':invalid'))return;
  status.hidden=false;
  status.textContent=event.target.name==='name'?'Enter a username.':'Use a password between 12 and 256 characters.';
 },true);
 form.addEventListener('submit',async event=>{
  event.preventDefault();
  if(button.disabled)return;
  const fields=Object.fromEntries(new FormData(form));
  button.disabled=true;
  status.hidden=false;
  status.textContent='Creating viewer account…';
  try{
   await api('/api/admin/users','POST',fields);
   form.reset();
   status.textContent=`Viewer account created for ${fields.name.trim()}.`;
   try{list.innerHTML=householdUserRows(await api('/api/admin/users'));}
   catch{status.textContent+=' Reopen Settings to refresh the account list.';}
  }catch(error){status.textContent=error.message;}
  finally{button.disabled=false;}
 });
}
async function settings(version){const [libraries,status,users]=me.admin?await Promise.all([api('/api/libraries'),api('/api/admin/status'),api('/api/admin/users')]):[[],null,[]];if(version!==renderVersion)return;
 const activityPanel='<section class="panel activity-panel"><div class="activity-heading"><h2>Currently playing</h2><button class="secondary small" type="button" data-refresh-activity>Refresh</button></div><p>See what Reel is playing on your devices'+(me.admin?' and across household accounts':'')+'. Paused players appear here too.</p><div id="activity-list" role="status">Checking devices…</div></section>';
 const account=`<section class="panel"><h2>Your account</h2><p>Signed in as ${E(me.name)}. Each account has its own playback progress and favorites.</p><form id="password-form"><label>Current password<input name="current" type="password" autocomplete="current-password" required></label><label>New password<input name="password" type="password" autocomplete="new-password" minlength="12" maxlength="256" required></label><button class="secondary">Change password and sign out everywhere</button></form><button class="secondary" data-logout style="margin-top:18px">Sign out</button></section>`;
 let html=`<div class="page-heading"><h1>${me.admin?'Server settings':'Settings'}</h1>${me.admin?'<button class="secondary" data-scan>↻ Rescan all libraries</button>':''}</div>`;
 if(me.admin)html+=activityPanel+`<div class="settings-grid"><div><section class="panel"><h2>Media libraries</h2><p>Rescan a saved library after adding or changing files. Reel reads your media without moving it.</p>${libraries.map(l=>`<div class="library-row" data-library-row="${l.id}"><strong>${E(l.name)} <span class="small muted" data-library-count>· ${l.count} titles</span></strong><code>${E(l.path)}</code><p class="small muted" data-library-last-scan>${E(lastScanText(l.last_scan))}</p><div class="library-actions"><button class="primary small" data-rescan-library="${l.id}" aria-label="Rescan ${E(l.name)}">↻ Rescan library</button><button class="secondary small" data-remove-library="${l.id}">Remove library</button></div><p class="small" data-library-scan-status role="status" hidden></p><p class="error" data-library-error ${l.error?'':'hidden'}>${E(l.error||'')}</p></div>`).join('')}<form id="library-form" style="margin-top:20px"><label>Library name<input name="name" placeholder="Movies" maxlength="100" required></label><label>Content type<select name="kind"><option value="movies">Movies</option><option value="tv">TV shows</option><option value="audiobooks">Audiobooks</option><option value="music">Music</option></select></label><label>Folder path<input name="path" placeholder="Absolute path to your media" required></label><button class="primary">＋ Add library and scan</button><p id="library-error" class="error" role="alert"></p></form></section><section class="panel"><h2>Household accounts</h2><p>New accounts can stream all libraries. They cannot change server settings or add folders.</p><div id="household-users">${householdUserRows(users)}</div>
 <form id="user-form">
 <label>Username<input name="name" autocomplete="off" maxlength="60" required></label>
 <label>Password (12–256 characters)<input name="password" type="password" autocomplete="new-password" minlength="12" maxlength="256" required></label>
 <button class="secondary" type="submit">Create viewer account</button>
 <p class="small" role="status" hidden></p></form></section></div><div><section class="panel"><h2>Server status</h2><div class="status-line"><span>Reel Media</span><b>${E(status.version)}</b></div><div class="status-line"><span>Video conversion</span><b>${status.ffmpeg?'Ready':'FFmpeg missing'}</b></div><div class="status-line"><span>Media inspection</span><b>${status.ffprobe?'Ready':'FFprobe missing'}</b></div><div class="status-line"><span>Active conversions</span><b>${status.activeStreams} / 2</b></div><p id="scan-status" class="small" role="status">${E(status.scan.message)}</p></section><section class="panel"><h2>Watch over mesh VPN</h2><p>Enable mesh VPN on your Windows server and phone. Run Enable-MeshVpn.ps1 on Windows, then enter your Windows mesh VPN address in the Reel Android app.</p><div class="notice">Use the Windows server address and port 8097. Your phone does not need NAS credentials.</div><p class="small">No router port forwarding is needed. Remote access is controlled by your firewall and mesh VPN permissions.</p></section>${account}</div></div>`;
 else html+=`<div class="settings-grid viewer-settings"><div>${account}</div><div>${activityPanel}</div></div>`;
 $('#main').innerHTML=html;
 refreshActivity();
 if(status)updateScanStatus(status.scan);
 window.ReelHousehold?.settings($('#main'));
 window.ReelArtwork?.settings(version);
 window.ReelSubsections?.libraries(libraries);
 $('#library-form')?.addEventListener('submit',async event=>{event.preventDefault();const form=event.currentTarget,button=form.querySelector('button');button.disabled=true;$('#library-error').textContent='';try{await api('/api/admin/libraries','POST',Object.fromEntries(new FormData(form)));toast('Library added. Scanning your files…');settings(++renderVersion);}catch(error){$('#library-error').textContent=error.message;}finally{button.disabled=false;}});
 if(me.admin){
  bindViewerAccountForm($('#user-form'));
  bindViewerPasswordResets($('#household-users'));
 }
 $('#password-form').addEventListener('submit',async event=>{event.preventDefault();try{await api('/api/password','POST',Object.fromEntries(new FormData(event.currentTarget)));showAuth();toast('Password changed. Sign in with your new password.');}catch(error){toast(error.message);}});
}
let activityRefreshVersion=0;
async function refreshActivity(){
 const list=$('#activity-list');if(!list||view!=='settings'||!me)return;
 const version=++activityRefreshVersion;
 try{
  const rows=await api('/api/activity');if(version!==activityRefreshVersion||list!==$('#activity-list')||view!=='settings')return;
  list.innerHTML=rows.length?rows.map(row=>`<div class="activity-row"><div><strong>${E(row.device)}</strong><span class="small muted">${E(row.user)} · ${E(row.kind==='audiobooks'?'Audiobook':row.kind==='music'?'Music':row.kind==='tv'?'TV show':'Movie')}</span></div><div><span class="activity-state">${row.state==='paused'?'Paused':'Playing'}</span><p>${E(row.series?row.series+' · '+row.title:row.title)}</p></div></div>`).join(''):'<p class="small muted">Nothing is playing right now.</p>';
 }catch(error){if(version===activityRefreshVersion&&list===$('#activity-list'))list.textContent=error.status===401?'Sign in to see device activity.':'Device activity could not load. Try Refresh.';}
}
setInterval(()=>{if(me&&view==='settings'&&$('#activity-list'))refreshActivity();},5000);
$('#main').addEventListener('click',event=>{if(event.target.closest('[data-refresh-activity]'))refreshActivity();});
let scanRequestPending=false,scanPollVersion=0;
function lastScanText(timestamp){return timestamp?'Last scanned '+new Date(timestamp*1000).toLocaleString():'Not scanned yet';}
function updateScanStatus(scan){
 const busy=scanRequestPending||scan.running;
 if($('#scan-status'))$('#scan-status').textContent=scan.message+(scan.running?' · '+scan.count+' updated':'');
 document.querySelectorAll('[data-scan],[data-rescan-library],[data-remove-library]').forEach(button=>{button.disabled=busy;});
 const allButton=document.querySelector('[data-scan]');
 if(allButton)allButton.textContent=scan.running&&scan.libraryId==null?'↻ Scanning all libraries…':'↻ Rescan all libraries';
 document.querySelectorAll('[data-library-row]').forEach(row=>{
  const active=scan.running&&(scan.libraryId==null||Number(row.dataset.libraryRow)===scan.libraryId);
  row.querySelector('[data-rescan-library]').textContent=active?'↻ Scanning…':'↻ Rescan library';
  const message=row.querySelector('[data-library-scan-status]');
  message.hidden=!active;message.textContent=active?scan.message:'';
 });
}
async function startScan(libraryId){
 if(scanRequestPending)return;
 scanRequestPending=true;++scanPollVersion;
 document.querySelectorAll('[data-scan],[data-rescan-library],[data-remove-library]').forEach(button=>{button.disabled=true;});
 try{
  const result=await api('/api/admin/scan','POST',libraryId==null?{}:{libraryId});
  toast(result.started?'Library rescan started.':'A scan is running. Another full scan is queued.');
 }finally{scanRequestPending=false;await pollStatus();}
}
async function pollStatus(){
 if(!me?.admin||view!=='settings')return;
 const version=++scanPollVersion;
 try{
  const [status,libraries]=await Promise.all([api('/api/admin/status'),api('/api/libraries')]);
  if(version!==scanPollVersion||view!=='settings')return;
  updateScanStatus(status.scan);
  for(const library of libraries){
   const row=document.querySelector('[data-library-row="'+library.id+'"]');if(!row)continue;
   row.querySelector('[data-library-count]').textContent='· '+library.count+' titles';
   row.querySelector('[data-library-last-scan]').textContent=lastScanText(library.last_scan);
   const error=row.querySelector('[data-library-error]');error.hidden=!library.error;error.textContent=library.error||'';
  }
 }catch{}
}
setInterval(pollStatus,4000);

function position(){return active?Math.min(active.duration,Math.max(0,offset+(Number.isFinite(video.currentTime)?video.currentTime:0))):0;}
async function saveProgress(watched=false){if(!active||pendingPlay||playbackFailed)return progressChain;watched=watched||window.ReelCreditsFinished===active;const id=active.id,at=watched?active.duration:position(),owner=me?.id,csrf=me?.csrf;progressChain=progressChain.catch(()=>{}).then(()=>{if(!me||me.id!==owner||me.csrf!==csrf)return;return api('/api/items/'+id+'/progress','POST',{position:at,watched});}).catch(()=>toast('Progress could not sync.'));return progressChain;}
async function destroyStream(){if(hls){hls.destroy();hls=null;}video.pause();video.removeAttribute('src');video.load();if(stream){const {id,released}=stream;stream=null;if(!released)try{await api('/api/hls/'+id,'DELETE',{});}catch{}}}
function addSubtitle(){video.querySelectorAll('track').forEach(track=>track.remove());if(!active||!$('#subtitles').value)return;const track=document.createElement('track');track.kind='subtitles';track.label='Subtitles';track.srclang='en';track.default=true;track.src='/api/items/'+active.id+'/subtitles/'+encodeURIComponent($('#subtitles').value);const shift=subtitleOffset;track.addEventListener('load',()=>{for(const cue of Array.from(track.track.cues||[])){const start=cue.startTime-shift,end=cue.endTime-shift;cue.startTime=start;cue.endTime=end;}track.track.mode='showing';});video.append(track);track.track.mode='showing';}
async function startPlayback(at=0){if(!active)return;const version=++playVersion;const item=active;pendingPlay=true;playbackFailed=false;window.ReelActivity.stop();queue.notify();$('#player-message').textContent='Preparing your video…';await destroyStream();if(version!==playVersion)return;const quality=$('#quality').value,audio=Number($('#audio').value);const firstAudio=item.audioTracks[0]?.index;const direct=!item.dvdTitle&&(quality==='original'||quality==='auto'&&item.direct)&&(!item.audioTracks.length||audio===firstAudio);
 try{if(direct){offset=0;subtitleOffset=0;video.src='/api/items/'+item.id+'/stream';$('#playback-mode').textContent='Original · direct playback';video.addEventListener('loadedmetadata',()=>{if(version!==playVersion)return;video.currentTime=Math.min(at,Math.max(0,item.duration-.5));video.play().catch(()=>$('#player-message').textContent='Press Play to begin.');},{once:true});}
 else{const request={position:at,quality:quality==='original'?'auto':quality,audio};const created=await api('/api/items/'+item.id+'/play','POST',window.ReelStreamOptions?window.ReelStreamOptions(request):request);if(version!==playVersion){api('/api/hls/'+created.id,'DELETE',{}).catch(()=>{});return;}stream=created;offset=created.offset;subtitleOffset=offset;$('#playback-mode').textContent=created.mode;
 if(window.Hls&&Hls.isSupported()){hls=new Hls({startPosition:0,liveSyncDuration:30,maxLiveSyncPlaybackRate:1,backBufferLength:30,maxBufferLength:30,enableWorker:true});hls.on(Hls.Events.ERROR,(_,data)=>{if(data.fatal&&version===playVersion){if(retries<2){retries++;const resume=position();startPlayback(resume).catch(playbackError);}else playbackError(new Error('The stream stopped. Check the NAS or mesh VPN connection, then press Play to retry.'));}});hls.loadSource(created.url);hls.attachMedia(video);hls.on(Hls.Events.MANIFEST_PARSED,()=>video.play().catch(()=>$('#player-message').textContent='Press Play to begin.'));}
 else if(video.canPlayType('application/vnd.apple.mpegurl')){video.src=created.url;video.addEventListener('loadedmetadata',()=>video.play().catch(()=>{}),{once:true});}else throw new Error('This browser cannot play compatible streams. Update Android System WebView or Chrome.');}
 addSubtitle();pendingPlay=false;$('#duration').textContent=duration(item.duration);
 }catch(error){pendingPlay=false;playbackError(error);}}
function playbackError(error){playbackFailed=true;window.ReelActivity.stop();$('#player-message').textContent=error.message;$('#toggle-play').textContent='▶';pendingPlay=false;queue.notify();}
async function openPlayer(id,from,continuing=false,queued=false){if(!continuing)window.ReelSession?.select(queued);const selection=++selectionVersion;const item=await api('/api/items/'+id);if(selection!==selectionVersion)return;if(active)await closePlayer(false,true);if(window.ReelBooks)await window.ReelBooks.close(false);if(selection!==selectionVersion)return;active=item;retries=0;nextItem=null;$('#detail').close();$('#player-title').textContent=(active.series?active.series+' · ':'')+active.title;$('#quality').value=localStorage.getItem('reel-quality')||'auto';if(!$('#quality').value)$('#quality').value='auto';$('#audio').innerHTML=active.audioTracks.map(s=>`<option value="${s.index}">${E(s.label)}</option>`).join('')||'<option>No audio</option>';initializeAudioSelection(active);$('#subtitles').innerHTML='<option value="">Off</option>'+active.subtitles.map(s=>`<option value="${E(s.id)}">${E(s.label)}</option>`).join('');$('#player').showModal();$('#next-episode').hidden=false;queue.set(id,!continuing);queue.load().catch(()=>{});syncAutoplay();
 clearInterval(heartbeat);heartbeat=setInterval(()=>{if(active&&!video.ended){if(!video.paused)saveProgress();if(!pendingPlay&&!playbackFailed)window.ReelActivity.report(active,video.paused?'paused':'playing');}},10000);await startPlayback(from??(active.watched?0:active.position||0));}
async function closePlayer(refresh=true,transitioning=false){if(!transitioning){++selectionVersion;queue.clear();}window.ReelActivity.stop();await saveProgress();window.ReelActivity.stop();++playVersion;active=null;clearInterval(heartbeat);await destroyStream();offset=0;$('#player').close();if(refresh)loadView();}
$('#close-player').onclick=()=>closePlayer();$('#player').addEventListener('cancel',event=>{event.preventDefault();closePlayer();});$('#detail').addEventListener('cancel',()=>loadView());
$('#toggle-play').onclick=async()=>{try{if(video.paused){retries=0;if(stream||!video.src||video.error)await startPlayback(position());else await video.play();}else{await saveProgress();video.pause();}}catch(error){playbackError(error);}};
$('#quality').onchange=()=>{localStorage.setItem('reel-quality',$('#quality').value);retries=0;startPlayback(position());};$('#audio').onchange=()=>{retries=0;startPlayback(position());};$('#subtitles').onchange=addSubtitle;
$('#volume').oninput=()=>{video.volume=Number($('#volume').value);};
async function seek(at){if(!active)return;at=Math.min(Math.max(0,at),Math.max(0,active.duration-1));retries=0;if(stream)await startPlayback(at);else video.currentTime=at;}
$('#seek').onchange=()=>seek(Number($('#seek').value)/1000*(active?.duration||0));$('#skip-back').onclick=()=>seek(position()-15);$('#skip-forward').onclick=()=>seek(position()+15);
$('#next-episode').onclick=()=>queue.advance(false);
$('#autoplay').onclick=()=>{ReelContinuous.preference(localStorage,'reel-autoplay-'+me.id,!autoplayEnabled());syncAutoplay();};
$('#fullscreen').onclick=async()=>{try{if(document.fullscreenElement)await document.exitFullscreen();else if($('#player-shell').requestFullscreen)await $('#player-shell').requestFullscreen();else if(video.webkitEnterFullscreen)video.webkitEnterFullscreen();}catch{toast('Fullscreen is not available in this browser.');}};
video.addEventListener('playing',()=>{pendingPlay=false;playbackFailed=false;if(active)window.ReelActivity.report(active,'playing');queue.notify();$('#player-message').textContent='';$('#toggle-play').textContent='Ⅱ';});video.addEventListener('pause',()=>{$('#toggle-play').textContent='▶';if(active&&!pendingPlay){saveProgress();if(!video.ended)window.ReelActivity.report(active,'paused');}});video.addEventListener('waiting',()=>{if(active)$('#player-message').textContent='Buffering…';});
video.addEventListener('timeupdate',()=>{if(!active)return;$('#elapsed').textContent=duration(position());$('#seek').value=String(Math.round(position()/active.duration*1000)||0);});video.addEventListener('ended',()=>{if(!active||pendingPlay||playbackFailed)return;window.ReelActivity.stop();if(active.duration>0&&position()<active.duration*.95){playbackError(Error('Playback ended early. Press Play or Next.'));return;}queue.advance(true);});
video.addEventListener('error',()=>{if(active&&!pendingPlay&&!hls)playbackError(new Error('This file cannot play directly here. Select Auto, 1080p, or 720p for compatible playback.'));});
document.addEventListener('keydown',event=>{if($('#player').open&&event.key==='MediaTrackNext'){event.preventDefault();queue.advance(false);return;}if(!$('#player').open||/INPUT|SELECT|BUTTON/.test(document.activeElement.tagName))return;if(event.code==='Space'){event.preventDefault();$('#toggle-play').click();}if(event.key==='ArrowRight'){event.preventDefault();seek(position()+15);}if(event.key==='ArrowLeft'){event.preventDefault();seek(position()-15);}});
document.addEventListener('visibilitychange',()=>{if(document.hidden)saveProgress();});
window.addEventListener('pagehide',()=>window.ReelActivity.stop());
// The server forgets a device 45 seconds after its last report. The player script (and the
// copy bundled in the Android app) replaces openPlayer and its heartbeat, so the regular
// report lives here: only while the video player shows media that is playing or paused.
setInterval(()=>{
 if(!active||!$('#player').open||pendingPlay||video.ended||video.error)return;
 if(video.paused?video.readyState>0:video.readyState>2)window.ReelActivity.report(active,video.paused?'paused':'playing');
},10000);
// Closing the player ends the report at once. The dialog's own close event waits for the next
// drawn frame, which a page in the background never gets; its open attribute changes immediately.
new MutationObserver(()=>{if(!$('#player').open)window.ReelActivity.stop();}).observe($('#player'),{attributes:true,attributeFilter:['open']});
boot();
