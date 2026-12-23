'use strict';
window.ReelBooks=(()=>{
 const detail=document.createElement('dialog');detail.id='book-detail';detail.setAttribute('aria-label','Audiobook details');
 const player=document.createElement('dialog');player.id='book-player';player.setAttribute('aria-label','Audiobook player');
 detail.innerHTML='<button class="icon close" aria-label="Close audiobook details">×</button><div id="book-detail-body"></div>';
 player.innerHTML='<button class="icon close" aria-label="Close audiobook player">×</button><audio id="book-audio" preload="metadata"></audio><div id="book-now" class="book-listener"></div><div class="book-seek"><span id="book-elapsed">0:00</span><input id="book-seek" type="range" min="0" max="1000" value="0" aria-label="Seek through audiobook"><span id="book-duration">0:00</span></div><p class="small muted" id="book-left"></p><div class="book-transport"><button class="icon" id="book-back" aria-label="Back 15 seconds">−15</button><button class="primary" id="book-toggle" aria-label="Play audiobook">▶</button><button class="icon" id="book-forward" aria-label="Forward 15 seconds">+15</button></div><div class="book-options"><button id="book-autoplay" class="secondary" aria-pressed="true">Autoplay: On</button><label class="book-speed-option">Listening speed<select id="book-speed"><option value="0.5">0.5×</option><option value="0.75">0.75×</option><option value="1" selected>1× · Normal</option><option value="1.25">1.25×</option><option value="1.5">1.5×</option><option value="1.75">1.75×</option><option value="2">2×</option><option value="2.5">2.5×</option><option value="3">3×</option></select></label><label class="book-sleep-option">Sleep timer<select id="book-sleep"><option value="0">Off</option><option value="15">15 minutes</option><option value="30">30 minutes</option><option value="60">60 minutes</option></select></label><label>Playback<select id="book-format"><option value="auto">Auto</option><option value="original">Original</option><option value="compatible">Compatible audio</option></select></label><label>Volume<input id="book-volume" aria-label="Audiobook volume" type="range" min="0" max="1" step="0.05" value="1"></label></div><label class="book-chapters" id="book-chapter-label" hidden>Chapters<select id="book-chapters"></select></label><p id="book-message" class="book-player-message" role="status"></p><button id="book-next" class="secondary book-next" aria-label="Skip to next media">Next</button>';
 document.body.append(detail,player);
 const q=s=>player.querySelector(s),audio=q('#book-audio');
 let current=null,next=null,job=null,hls=null,offset=0,epoch=0,ready=false,loading=false,heartbeat=null,sleepTimer=null,writeChain=Promise.resolve(),lastRequested=0;
 let pendingSelection=null,playbackFailed=false,sleepExpired=false;
 // A tap on Home can still be waiting for metadata when another title opens.
 // Check ownership after each await, even if a response raced the abort.
 function cancelSelection(){
  pendingSelection?.abort();
  pendingSelection=null;
 }
 function beginSelection(){
  cancelSelection();
  pendingSelection=new AbortController();
  const {signal}=pendingSelection,viewer=me;
  return {signal,current:()=>!signal.aborted && viewer===me};
 }
 const queue=new ReelContinuous.Queue({
  fetch:nextForPlayer,
  save,autoplay:()=>autoplayEnabled()&&!sleepExpired,blocked:()=>loading,
  open:id=>openFollowing(id,true),message:text=>message(text),
  changed:state=>{next=state.result;q('#book-next').disabled=state.busy||loading;q('#book-next').title=next?'Play '+next.title:'Find the next media';}
 });
 const at=()=>current?Math.min(current.duration,Math.max(0,ready?offset+(audio.currentTime||0):lastRequested)):0;
 const message=text=>{q('#book-message').textContent=text;};
 function sync(){
  const remaining=q('#book-left');
  remaining.hidden=current?.kind!=='audiobooks';
  if(!remaining.hidden)remaining.textContent=duration(Math.ceil((Math.max(0,current.duration-at())+(current.laterSeconds||0))/(Number(q('#book-speed').value)||1)))+' left in book';
  q('#book-toggle').textContent=audio.paused?'▶':'Ⅱ';q('#book-toggle').setAttribute('aria-label',(audio.paused?'Play ':'Pause ')+(current?.kind==='music'?'track':'audiobook'));q('#book-elapsed').textContent=duration(at());q('#book-duration').textContent=duration(current?.duration||0);q('#book-seek').value=String(Math.round(at()/(current?.duration||1)*1000));q('#book-seek').setAttribute('aria-valuetext',duration(at())+' of '+duration(current?.duration||0));if(current?.chapters?.length){const index=current.chapters.findLastIndex(c=>c.start<=at());if(index>=0)q('#book-chapters').value=String(index);}}
 function save(ended=false){
  if(!current||!ready||playbackFailed)return writeChain;
  const item=current,position=at(),owner=me?.id,csrf=me?.csrf;item.position=position;item.watched=ended||position>=item.duration-Math.min(30,item.duration*.05);
  writeChain=writeChain.catch(()=>{}).then(()=>{if(!me||me.id!==owner||me.csrf!==csrf)return;return api('/api/items/'+item.id+'/progress','POST',{position,watched:ended});}).catch(()=>{message('Progress could not be saved. Check the server connection.');});return writeChain;
 }
 async function dispose(){ready=false;window.ReelActivity?.stop();audio.pause();if(hls){hls.destroy();hls=null;}audio.removeAttribute('src');audio.load();if(job){const old=job;job=null;await api('/api/hls/'+old.id,'DELETE',{}).catch(()=>{});}}
 async function playFrom(position=0,shouldPlay=true){
  if(!current)return;const version=++epoch,item=current;lastRequested=Math.min(Math.max(0,position),Math.max(0,item.duration-.1));loading=true;playbackFailed=false;queue.notify();message(item.kind==='music'?'Preparing your track…':'Preparing your audiobook…');
  await dispose();if(version!==epoch)return;
  const mode=q('#book-format').value,direct=mode==='original'||mode==='auto'&&item.direct&&!!audio.canPlayType(item.mime);
  const begin=()=>{if(version!==epoch||current!==item)return;if(direct)audio.currentTime=lastRequested;ready=true;loading=false;queue.notify();audio.playbackRate=Number(q('#book-speed').value);message('');sync();if(shouldPlay)audio.play().catch(()=>message('Press Play to start listening.'));};
  try{
   audio.addEventListener('loadedmetadata',begin,{once:true});
   if(direct){offset=0;audio.src='/api/items/'+item.id+'/stream';}
   else{const created=await api('/api/items/'+item.id+'/play','POST',{position:lastRequested,quality:'auto',audio:item.audioTracks[0]?.index});if(version!==epoch){api('/api/hls/'+created.id,'DELETE',{}).catch(()=>{});return;}job=created;offset=created.offset;
    if(window.Hls&&Hls.isSupported()){hls=new Hls({startPosition:0,liveSyncDuration:30,maxBufferLength:60,backBufferLength:60});hls.on(Hls.Events.ERROR,(_,error)=>{if(error.fatal&&version===epoch){loading=false;playbackFailed=true;queue.notify();message('Audio playback stopped. Press Play to retry.');}});hls.loadSource(created.url);hls.attachMedia(audio);}
    else if(audio.canPlayType('application/vnd.apple.mpegurl'))audio.src=created.url;
    else throw new Error('Compatible audio is unavailable in this browser. Try Original playback.');
   }
  }catch(error){if(version===epoch){loading=false;playbackFailed=true;queue.notify();message(error.message);}}
 }
 async function showDetails(id){
  const selection=beginSelection();
  let item;
  try{item=await api('/api/items/'+id,'GET',undefined,selection.signal);}
  catch(error){if(selection.current())throw error;return;}
  if(!selection.current()||!isAudio(item))return;
  const music=item.kind==='music';detail.classList.toggle('is-music',music);detail.setAttribute('aria-label',music?'Music details':'Audiobook details');detail.querySelector('.close').setAttribute('aria-label',music?'Close music details':'Close audiobook details');
  document.querySelector('#book-detail-body').innerHTML=`<div class="book-heading">${poster({...item,title:music?item.title:item.book||item.title})}<div><p class="eyebrow">${music?'MUSIC':'AUDIOBOOK'}</p><h1>${E(music?item.title:item.book||item.title)}</h1><p>${E(item.author||(music?'Unknown artist':'Your audiobook collection'))}</p><p>${music&&item.book?E(item.book)+' · ':!music?E(item.title)+' · ':''}${E(music?duration(item.duration):runtime(item.duration))}</p></div></div>${item.overview?`<p class="book-description">${E(item.overview)}</p>`:''}<div class="actions"><button class="primary" id="book-detail-play">▶ ${item.position>5&&!item.watched?'Resume at '+E(duration(item.position)):music?'Play track':'Listen now'}</button><button class="secondary" id="book-favorite">${item.favorite?'♥ Saved':'♡ Favorite'}</button>${item.position>5?'<button class="secondary" id="book-start">Start from beginning</button>':''}</div><p class="small muted" style="margin-top:20px">${!music&&item.chapters.length?item.chapters.length+' chapters · ':''}Your listening position is saved to your account.</p>`;
  window.ReelSession?.decorate(item,detail.querySelector('.actions'));
  if(!detail.open)detail.showModal();document.querySelector('#book-detail-play').onclick=()=>open(item.id);document.querySelector('#book-start')?.addEventListener('click',()=>open(item.id,0));document.querySelector('#book-favorite').onclick=async()=>{try{item.favorite=!item.favorite;await api('/api/items/'+item.id+'/favorite','POST',{favorite:item.favorite});document.querySelector('#book-favorite').textContent=item.favorite?'♥ Saved':'♡ Favorite';}catch(error){toast(error.message);}};
 }
 async function open(id,from,continuing=false,queued=false){
  if(!continuing)window.ReelSession?.select(queued);
  const selection=beginSelection();
  try{
   if(!continuing)await writeChain;
   if(!selection.current())return;
   const item=await api('/api/items/'+id,'GET',undefined,selection.signal);
   if(!selection.current()||!isAudio(item))return;
   if(active)await closePlayer(false);
   if(!selection.current())return;
   const saved=save();await dispose();if(!continuing)await saved;
   if(!selection.current())return;
   current=item;loading=true;queue.set(id,!continuing);queue.load().catch(()=>{});if(!continuing)sleepExpired=false;syncBookAutoplay();next=null;detail.close();const music=item.kind==='music';player.classList.toggle('is-music',music);player.setAttribute('aria-label',music?'Music player':'Audiobook player');player.querySelector('.close').setAttribute('aria-label',music?'Close music player':'Close audiobook player');q('#book-seek').setAttribute('aria-label',music?'Seek through track':'Seek through audiobook');q('#book-volume').setAttribute('aria-label',music?'Music volume':'Audiobook volume');q('#book-toggle').setAttribute('aria-label',music?'Play track':'Play audiobook');q('#book-now').innerHTML=`${poster({...item,title:music?item.title:item.book||item.title})}<p class="eyebrow">NOW ${music?'PLAYING':'LISTENING'}</p><h2>${E(music?item.title:item.book||item.title)}</h2><p>${E(item.author||'Unknown artist')}</p>${item.book&&music?`<p>${E(item.book)}</p>`:!music?`<p>${E(item.title)}</p>`:''}`;
   q('#book-chapter-label').hidden=music||!item.chapters.length;q('#book-chapters').innerHTML=item.chapters.map((c,i)=>`<option value="${i}">${E(c.title)} · ${E(duration(c.start))}</option>`).join('');q('#book-next').hidden=false;
   try{q('#book-speed').value=localStorage.getItem('reel-book-speed')||'1';}catch{}if(!q('#book-speed').value)q('#book-speed').value='1';
   if(music)q('#book-speed').value='1';if(!player.open)player.showModal();
   clearInterval(heartbeat);heartbeat=setInterval(()=>{if(current&&ready&&!loading&&!playbackFailed&&!audio.ended){if(!audio.paused)save();window.ReelActivity?.report(current,audio.paused?'paused':'playing');}},10000);await playFrom(from??(item.watched?0:item.position||0));
  }catch(error){if(selection.current())toast(error.message);}
 }
 async function close(refresh=true){cancelSelection();++epoch;queue.clear();await save();clearInterval(heartbeat);clearTimeout(sleepTimer);q('#book-sleep').value='0';await dispose();current=null;player.close();if(refresh)loadView();}
 async function seekTo(value){if(!current)return;const target=Math.min(Math.max(0,value),Math.max(0,current.duration-.1));if(job||!ready)await playFrom(target,!audio.paused);else{audio.currentTime=target;sync();}}
 detail.querySelector('.close').onclick=()=>{detail.close();loadView();};detail.addEventListener('cancel',()=>loadView());player.querySelector('.close').onclick=close;player.addEventListener('cancel',event=>{event.preventDefault();close();});
 q('#book-toggle').onclick=async()=>{try{if(audio.paused){if(!ready||audio.error||playbackFailed)await playFrom(at());else await audio.play();}else audio.pause();}catch(error){message(error.message);}sync();};
 q('#book-back').onclick=()=>seekTo(at()-15);q('#book-forward').onclick=()=>seekTo(at()+15);q('#book-seek').onchange=()=>seekTo(Number(q('#book-seek').value)/1000*(current?.duration||0));
 q('#book-speed').onchange=()=>{audio.playbackRate=Number(q('#book-speed').value);sync();try{localStorage.setItem('reel-book-speed',q('#book-speed').value);}catch{}};
 q('#book-format').onchange=()=>playFrom(at(),!audio.paused);q('#book-volume').oninput=()=>{audio.volume=Number(q('#book-volume').value);};q('#book-chapters').onchange=()=>seekTo(current.chapters[Number(q('#book-chapters').value)].start);
 q('#book-sleep').onchange=()=>{clearTimeout(sleepTimer);const minutes=Number(q('#book-sleep').value);sleepExpired=false;if(minutes)sleepTimer=setTimeout(()=>{sleepExpired=true;audio.pause();q('#book-sleep').value='0';message('Sleep timer finished. Your place is saved.');},minutes*60000);};
 function syncBookAutoplay(){const enabled=autoplayEnabled();q('#book-autoplay').textContent='Autoplay: '+(enabled?'On':'Off');q('#book-autoplay').setAttribute('aria-pressed',String(enabled));}
 q('#book-autoplay').onclick=()=>{ReelContinuous.preference(localStorage,'reel-autoplay-'+me.id,!autoplayEnabled());syncBookAutoplay();syncAutoplay();};
 q('#book-next').onclick=()=>queue.advance(false);audio.addEventListener('timeupdate',sync);audio.addEventListener('playing',()=>{playbackFailed=false;if(current&&ready&&!loading)window.ReelActivity?.report(current,'playing');message('');sync();queue.notify();});audio.addEventListener('pause',()=>{if(ready){save();if(current&&!audio.ended)window.ReelActivity?.report(current,'paused');}sync();});audio.addEventListener('waiting',()=>{if(current)message('Buffering…');});audio.addEventListener('ended',()=>{if(!current||!ready||loading||playbackFailed)return;window.ReelActivity?.stop();if(current.duration>0&&at()<current.duration*.95){playbackFailed=true;message('Playback ended early. Press Play or Next.');return;}queue.advance(true);});audio.addEventListener('error',()=>{if(current){window.ReelActivity?.stop();loading=false;playbackFailed=true;queue.notify();message('This file could not play. Choose Compatible audio or Next.');}});
 document.addEventListener('keydown',event=>{if(player.open&&event.key==='MediaTrackNext'){event.preventDefault();queue.advance(false);}});
 document.addEventListener('visibilitychange',()=>{if(document.hidden)save();});
 return {details:showDetails,open,close,cancelSelection};
})();
