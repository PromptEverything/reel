// Real app.js + shared media UI in a non-rendering DOM. Media, fullscreen and
// Android are modeled explicitly: this suite is not a device or browser test.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {parseHTML} = require('linkedom');
const root = path.join(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'web/index.html'), 'utf8');
const app = fs.readFileSync(path.join(root, 'web/app.js'), 'utf8').replace(/\nboot\(\);\s*$/, '\n');
const ui = fs.readFileSync(path.join(root, 'web/player-fullscreen.js'), 'utf8');
const movie = (id = 'movie') => ({id, title:'A movie', series:'', year:2024, kind:'movies', image:'/api/items/movie/image', overview:'A story.', duration:200, position:40, watched:false, favorite:false, direct:true, width:1920, height:1080, video:'h264', audio:'aac', audioTracks:[{index:1,label:'English'},{index:2,label:'Commentary'}], subtitles:[{id:'en',label:'English'}]});
const deferred = () => {let resolve, reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
const flush = async () => {for(let i=0;i<16;i++)await Promise.resolve();};
let checks = 0;
async function check(name, fn) {await fn();checks++;console.log('PASS', name);}
function fixture({android=false, request, uiSource=ui, library=false}={}) {
  const {document, window:dom} = parseHTML(html);
  let focus = document.body;
  Object.defineProperty(document, 'activeElement', {get:()=>focus});
  const timers = new Map(), intervals = new Map(), calls = [], order = [];let timerId=0;
  // linkedom deliberately omits browser media/dialog/focus IDL and select setters.
  for(const node of document.querySelectorAll('dialog')) {
    Object.defineProperty(node,'open',{get(){return this.hasAttribute('open');}});
    node.showModal=()=>node.setAttribute('open','');node.close=()=>node.removeAttribute('open');
  }
  const originalCreate=document.createElement.bind(document);
  document.createElement=(name)=>{const node=originalCreate(name);if(name==='track')node.track={cues:[],mode:'disabled'};return node;};
  const proto=dom.HTMLElement.prototype, originalMatches=proto.matches;
  // Each fixture's elements inherit a focus function using their owning document.
  document._setFocus=node=>{focus=node;};
  proto.focus=function(){this.ownerDocument._setFocus(this);};
  if(!proto._reelMatches){proto._reelMatches=originalMatches;proto.matches=function(selector){return selector===':focus-visible'?!!this._keyboardFocus:proto._reelMatches.call(this,selector);};}
  const selectProto=dom.HTMLSelectElement.prototype;
  Object.defineProperty(selectProto,'value',{configurable:true,get(){const selected=Array.from(this.options).find(n=>n.hasAttribute('selected'));return selected?selected.value:this._emptySelection?'':this.options[0]?.value||'';},set(value){let matched=false;for(const n of this.options){const match=n.value===String(value);n.toggleAttribute('selected',match);matched ||= match;}this._emptySelection=!matched;}});
  const video=document.querySelector('#video');
  video.paused=true;video.ended=false;video.currentTime=0;video.playbackRate=1;video.error=null;
  Object.defineProperty(video,'src',{get(){return this.getAttribute('src')||'';},set(v){this.setAttribute('src',v);}});
  video.play=async()=>{video.paused=false;video.dispatchEvent(new dom.Event('playing'));};
  video.pause=()=>{if(!video.paused){video.paused=true;video.dispatchEvent(new dom.Event('pause'));}};
  video.load=()=>{video.currentTime=0;video.ended=false;};video.canPlayType=()=>'';
  const context=vm.createContext({document,console,Event:dom.Event,MutationObserver:dom.MutationObserver,AbortController,URLSearchParams,URL,location:{search:'',pathname:'/',origin:'http://127.0.0.1:8097'},history:{replaceState(){}},
    setTimeout:(fn,ms)=>{timers.set(++timerId,{fn,ms});return timerId;},clearTimeout:id=>timers.delete(id),setInterval:(fn,ms)=>{intervals.set(++timerId,{fn,ms});return timerId;},clearInterval:id=>intervals.delete(id),localStorage:{values:new Map(),getItem(k){return this.values.get(k)||null;},setItem(k,v){this.values.set(k,v);}},screen:{orientation:{lock:async()=>{order.push('lock');},unlock:()=>order.push('unlock')}},
    addEventListener:dom.addEventListener.bind(dom),scrollY:72,scrollTo:(x,y)=>order.push('scroll:'+y)});
  context.window=context;
  context.navigator={userAgent:android?'Android wv':'Test'};
  context.fetch=async()=>({ok:true}); // Activity reporting stays inside this fixture.
  if(android)document.documentElement.classList.add('reel-android-player');
  const shell=document.querySelector('#player-shell');
  shell.requestFullscreen=()=>{order.push('fullscreen');document.fullscreenElement=shell;document.dispatchEvent(new dom.Event('fullscreenchange'));return Promise.resolve();};
  document.exitFullscreen=async()=>{order.push('exit');document.fullscreenElement=null;document.dispatchEvent(new dom.Event('fullscreenchange'));};
  const q=s=>document.querySelector(s), run=source=>vm.runInContext(source,context);
  vm.runInContext(fs.readFileSync(path.join(root,'web/continuous.js'),'utf8'),context);
  vm.runInContext(app,context);
  context.testApi=async(url,method='GET',body,signal)=>{
    const call={url,method,body,signal};calls.push(call);order.push('api:'+url);
    if(request){const answer=request(call);if(answer!==undefined)return answer;}
    if(url.includes('/next'))return {item:null};
    if(url.endsWith('/play'))return {id:'stream'+calls.length,url:'/api/hls/test/index.m3u8',offset:body.position,mode:'Compatible'};
    if(method==='GET'&&url.startsWith('/api/items/'))return movie(url.split('/')[3]);
    return {};
  };
  run('api = testApi;');
  if(library) {
    for(const name of ['home.js','subsections.js','book-player.js'])run(fs.readFileSync(path.join(root,'web',name),'utf8'));
  } else run('loadView = async function(){window.refreshes=(window.refreshes||0)+1;};');
  vm.runInContext(uiSource,context);
  const fire=(node,type)=>node.dispatchEvent(new dom.Event(type,{bubbles:true,cancelable:true}));
  const click=selector=>fire(typeof selector==='string'?q(selector):selector,'click');
  const metadata=async()=>{fire(video,'loadedmetadata');await flush();};
  const play=async(id='movie',from)=>{await context.openPlayer(id,from);await metadata();};
  return {context,document,q,video,shell,timers,intervals,calls,order,run,fire,click,metadata,play,
    runTimers:()=>{const pending=[...timers.values()];timers.clear();pending.forEach(t=>t.fn());},reload:()=>vm.runInContext(ui,context)};
}
if(require.main===module) (async()=>{
  await check('Title opens immediately, then shows artwork, resume/restart and escaped metadata',async()=>{
    const gate=deferred(), f=fixture({request:()=>gate.promise});const opening=f.context.details('movie');
    assert.equal(f.q('#detail').open,true);assert.match(f.q('#detail-body').textContent,/Opening title/);
    gate.resolve({...movie(),title:'<img src=x onerror=evil()>',overview:'<script>evil()</script>'});await opening;
    assert.equal(f.q('#detail-title').textContent,'<img src=x onerror=evil()>');assert.equal(f.q('#detail-body script'),null);assert.equal(f.q('#detail-body img[onerror]'),null);
    assert.match(f.q('#detail-play').textContent,/Resume/);assert.ok(f.q('#from-start'));assert.equal(f.q('.reel-detail-art img').getAttribute('src'),movie().image);
  });
  await check('Play requests fullscreen before metadata can yield, and resumes the movie',async()=>{
    const f=fixture();const opening=f.context.openPlayer('movie');assert.equal(f.order[0],'fullscreen');assert.equal(f.q('#player').open,true);await opening;await f.metadata();
    assert.equal(f.video.currentTime,40);assert.equal(f.video.paused,false);assert.equal(f.document.fullscreenElement,f.shell);assert.equal(f.q('#duration').textContent,'−2:40');
  });
  await check('Resume from details avoids a second metadata round trip; restart begins at zero',async()=>{
    const f=fixture();await f.context.details('movie');f.click('#from-start');await flush();await f.metadata();
    assert.equal(f.video.currentTime,0);assert.equal(f.calls.filter(c=>c.method==='GET'&&c.url==='/api/items/movie').length,1);assert.equal(f.q('#detail').open,false);
  });
  await check('Home refetches the latest progress after a preview, including a completed title',async()=>{
    let position=34,watched=false;
    const f=fixture({request:c=>c.url==='/api/items/movie'?{...movie(),position,watched}:undefined});
    await f.context.details('movie');f.context.ReelPlayerUi.handleBack();
    position=92;
    const opening=f.context.playFromHome('movie');
    assert.equal(f.document.fullscreenElement,f.shell);
    await opening;await f.metadata();assert.equal(f.video.currentTime,92);
    await f.context.closePlayer(false);
    watched=true;
    await f.context.playFromHome('movie');await f.metadata();assert.equal(f.video.currentTime,0);
  });
  await check('Switching viewers never reuses favorite or DVD progress from the previous account',async()=>{
    let first=true;
    const f=fixture({request:c=>c.url==='/api/items/movie'?{
      ...movie(),title:first?'First preview':'New preview',favorite:first,position:first?92:19,
      movieParts:[{id:'movie',dvdDisc:'A',dvdTitle:1,duration:200,position:first?92:19},
        {id:'other',dvdDisc:'B',dvdTitle:2,duration:200,position:first?73:0}]
    }:undefined});
    f.run("me={id:'a',csrf:'a'}");await f.context.details('movie');
    assert.equal(f.q('#detail-favorite').getAttribute('aria-pressed'),'true');
    f.context.ReelPlayerUi.handleBack();f.run("showAuth();me={id:'b',csrf:'b'}");first=false;
    const opening=f.context.playFromHome('movie');
    assert.doesNotMatch(f.q('#player-title').textContent,/First/);
    await opening;await f.metadata();assert.equal(f.video.currentTime,19);
    f.video.currentTime=23;await f.context.closePlayer();
    assert.equal(f.q('#detail-favorite').getAttribute('aria-pressed'),'false');
    assert.match(f.q('[data-movie-part="movie"]').textContent,/0:23/);
    assert.doesNotMatch(f.q('[data-movie-part="other"]').textContent,/Resume/);
  });
  await check('A delayed save settles before a direct resume fetches the same viewer and title',async()=>{
    const gate=deferred();let position=31,reads=0;
    const f=fixture({request:c=>{
      if(c.url==='/api/items/movie'){reads++;return {...movie(),position};}
      if(c.url.endsWith('/progress'))return gate.promise.then(()=>{position=c.body.position;return {};});
    }});
    f.run("me={id:'a',csrf:'a'}");await f.play();f.video.currentTime=82;
    const closing=f.context.closePlayer(false);
    const opening=f.context.playFromHome('movie');await flush();
    assert.equal(f.q('#player').open,true);assert.equal(reads,1);
    gate.resolve();await Promise.all([closing,opening]);await f.metadata();
    assert.equal(reads,2);assert.equal(f.video.currentTime,82);
  });
  await check('An older Android player refreshes its title once and honors cancellation',async()=>{
    const gate=deferred();
    const f=fixture({android:true,request:c=>c.url==='/api/items/slow'?gate.promise:undefined});
    f.context.ReelPlayerUi={handleBack:f.context.ReelPlayerUi.handleBack};
    await f.context.playFromHome('movie');await flush();await f.metadata();
    assert.equal(f.video.currentTime,40);assert.equal(f.calls.filter(c=>c.url==='/api/items/movie').length,1);
    await f.context.closePlayer(false);
    const slow=f.context.playFromHome('slow');f.context.ReelPlayerUi.handleBack();
    gate.resolve(movie('slow'));await slow;await flush();
    assert.equal(f.q('#player').open,false);
  });
  await check('Close returns to the same title immediately while progress saving is slow',async()=>{
    const gate=deferred(), f=fixture({request:c=>c.url.endsWith('/progress')?gate.promise:undefined});await f.play();f.video.currentTime=82;
    const closing=f.context.closePlayer();assert.equal(f.q('#player').open,false);assert.equal(f.q('#detail').open,true);assert.match(f.q('.reel-resume-note').textContent,/1:22 watched/);assert.equal(f.video.paused,true);
    assert.equal(f.document.fullscreenElement,null);assert.equal(f.context.refreshes,undefined);await flush();assert.equal(f.calls.find(c=>c.url.endsWith('/progress')).body.position,82);gate.resolve({});await closing;
  });
  await check('Back dismisses settings, then playback, then title, before offering to leave',async()=>{
    const f=fixture({android:true});await f.play();f.click('#player-settings');assert.equal(f.q('#player-sheet').hidden,false);
    assert.equal(f.context.ReelPlayerUi.handleBack(),true);assert.equal(f.q('#player-sheet').hidden,true);assert.equal(f.q('#player').open,true);assert.equal(f.document.fullscreenElement,f.shell);
    assert.equal(f.context.ReelPlayerUi.handleBack(),true);assert.equal(f.q('#detail').open,true);
    assert.equal(f.context.ReelPlayerUi.handleBack(),true);assert.equal(f.q('#detail').open,false);assert.equal(f.context.ReelPlayerUi.handleBack(),false);await flush();assert.ok(f.order.includes('scroll:72'));
  });
  await check('Closing during a slow metadata request aborts it and prevents a late reopen',async()=>{
    const gate=deferred(), f=fixture({request:c=>c.method==='GET'?gate.promise:undefined});const opening=f.context.openPlayer('movie');const request=f.calls[0];f.context.closePlayer();
    assert.equal(request.signal.aborted,true);gate.resolve(movie());await opening;await flush();assert.equal(f.q('#player').open,false);assert.equal(f.run('active'),null);assert.equal(f.video.src,'');
  });
  await check('Rapid duplicate Play taps create only one metadata request',async()=>{
    const gate=deferred(),f=fixture({request:c=>c.method==='GET'?gate.promise:undefined});const first=f.context.openPlayer('movie');const second=f.context.openPlayer('movie');assert.equal(first,second);assert.equal(f.calls.length,1);gate.resolve(movie());await first;
  });
  await check('Switching titles ignores an older metadata response',async()=>{
    const gate=deferred(),f=fixture({request:c=>c.url==='/api/items/old'?gate.promise:undefined});const old=f.context.openPlayer('old');await f.context.openPlayer('new');gate.resolve(movie('old'));await old;await f.metadata();assert.equal(f.run('active.id'),'new');assert.match(f.video.src,/new\/stream/);
  });
  await check('Late title metadata cannot replace the player after Play or reopen dismissed details',async()=>{
    const gate=deferred(),f=fixture({request:c=>c.url==='/api/items/old'?gate.promise:undefined});const details=f.context.details('old');await f.play('new');gate.resolve(movie('old'));await details;assert.equal(f.q('#detail').open,false);assert.equal(f.run('active.id'),'new');
    const gate2=deferred(),g=fixture({request:()=>gate2.promise});const pending=g.context.details('movie');g.context.ReelPlayerUi.handleBack();gate2.resolve(movie());await pending;assert.equal(g.q('#detail').open,false);
  });
  await check('Settings select subtitles in place, without exiting fullscreen or restarting video',async()=>{
    const f=fixture();await f.play();const src=f.video.src;f.click('#subtitle-settings');f.click('[data-choice="en"]');assert.equal(f.q('#subtitles').value,'en');assert.match(f.q('#video track').src,/\/subtitles\/en$/);assert.equal(f.video.src,src);assert.equal(f.document.fullscreenElement,f.shell);assert.equal(f.q('#player-sheet').hidden,true);
  });
  await check('Picture Fit/Fill and speed options apply without restarting playback',async()=>{
    const f=fixture();await f.play();const src=f.video.src;f.click('#player-settings');f.click('[data-panel="picture"]');f.click('[data-choice="fill"]');assert.ok(f.shell.classList.contains('reel-fill'));f.click('[data-choice="fit"]');assert.ok(!f.shell.classList.contains('reel-fill'));f.click('[data-choice="rate:1.5"]');assert.equal(f.video.playbackRate,1.5);assert.equal(f.video.src,src);
  });
  await check('Quality change preserves time and paused state through compatible playback',async()=>{
    const f=fixture();f.video.canPlayType=()=> 'probably';await f.play();f.video.currentTime=62;f.video.pause();f.click('#player-settings');f.click('[data-panel="quality"]');f.click('[data-choice="720"]');await flush();await f.metadata();
    const c=f.calls.find(c=>c.url.endsWith('/play'));assert.equal(c.body.position,62);assert.equal(c.body.quality,'720');assert.equal(f.video.paused,true);assert.equal(f.context.position(),62);
  });
  await check('Audio choice requests the correct track and retains the playback position',async()=>{
    const f=fixture();f.video.canPlayType=()=> 'probably';await f.play();f.video.currentTime=91;f.click('#player-settings');f.click('[data-panel="audio"]');f.click('[data-choice="2"]');await flush();await f.metadata();const c=f.calls.find(c=>c.url.endsWith('/play'));assert.equal(c.body.audio,2);assert.equal(c.body.position,91);
  });
  await check('HLS startup and a cancelled conversion clean up the correct server job',async()=>{
    const gate=deferred(),f=fixture({request:c=>c.url.endsWith('/play')?gate.promise:undefined});
    f.context.localStorage.setItem('reel-quality','720');let manifest;
    function FakeHls(){this.handlers={};manifest=this;}FakeHls.isSupported=()=>true;FakeHls.Events={ERROR:'error'};FakeHls.prototype.on=function(k,v){this.handlers[k]=v;};FakeHls.prototype.loadSource=function(v){this.source=v;};FakeHls.prototype.attachMedia=function(v){this.media=v;};FakeHls.prototype.destroy=function(){};f.context.Hls=FakeHls;
    const opening=f.context.openPlayer('movie');await flush();f.context.closePlayer();gate.resolve({id:'late',url:'/api/hls/late/index.m3u8',offset:40,mode:'Compatible'});await opening;await flush();assert.ok(f.calls.some(c=>c.url==='/api/hls/late'&&c.method==='DELETE'));assert.equal(manifest,undefined);assert.equal(f.q('#player').open,false);
  });
  await check('Resume position survives closing before video metadata arrives',async()=>{
    const f=fixture();await f.context.openPlayer('movie');f.context.closePlayer();assert.match(f.q('.reel-resume-note').textContent,/0:40 watched/);await flush();assert.equal(f.calls.find(c=>c.url.endsWith('/progress')).body.position,40);
  });
  await check('HLS attaches to the same video and starts at the server offset',async()=>{
    const f=fixture();let instance;
    function FakeHls(){this.handlers={};instance=this;}FakeHls.isSupported=()=>true;FakeHls.Events={ERROR:'error'};
    FakeHls.prototype.on=function(k,v){this.handlers[k]=v;};FakeHls.prototype.loadSource=function(v){this.source=v;};FakeHls.prototype.attachMedia=function(v){this.media=v;};FakeHls.prototype.destroy=function(){this.destroyed=true;};
    f.context.Hls=FakeHls;f.context.localStorage.setItem('reel-quality','720');await f.play();
    assert.equal(instance.media,f.video);assert.match(instance.source,/index.m3u8/);assert.equal(f.video.paused,false);assert.equal(f.context.position(),40);
    const old=instance;f.context.closePlayer();await flush();assert.equal(old.destroyed,true);assert.ok(f.calls.some(c=>c.method==='DELETE'&&c.url.startsWith('/api/hls/')));
    old.handlers.error(null,{fatal:true});await flush();assert.equal(f.q('#player').open,false);
  });
  const hlsFixture=()=>{
    const f=fixture(),state={};
    function FakeHls(){this.handlers={};state.instance=this;}FakeHls.isSupported=()=>true;FakeHls.Events={ERROR:'error'};
    FakeHls.prototype.on=function(k,v){this.handlers[k]=v;};FakeHls.prototype.loadSource=function(v){this.source=v;};FakeHls.prototype.attachMedia=function(v){this.media=v;};
    FakeHls.prototype.destroy=function(){this.destroyed=true;};FakeHls.prototype.stopLoad=function(){this.stopped=true;};
    f.context.Hls=FakeHls;f.context.localStorage.setItem('reel-quality','720');
    const count=test=>f.calls.filter(test).length;
    return Object.assign(f,{state,tick:()=>[...f.intervals.values()].filter(t=>t.ms===5000).forEach(t=>t.fn()),
      deletes:()=>count(c=>c.method==='DELETE'&&c.url.startsWith('/api/hls/')),plays:()=>count(c=>c.url.endsWith('/play'))});
  };
  await check('A paused compatible stream releases its conversion, and Play starts a fresh one',async()=>{
    const f=hlsFixture();await f.play();
    f.tick();f.tick();f.tick();await flush();assert.equal(f.deletes(),0,'a playing stream is kept');
    f.click('#toggle-play');assert.equal(f.video.paused,true);
    f.tick();f.tick();await flush();assert.equal(f.deletes(),0,'a short pause keeps the stream');
    f.tick();await flush();assert.equal(f.deletes(),1);assert.equal(f.state.instance.stopped,true,'playlist polling stops');
    f.tick();await flush();assert.equal(f.deletes(),1,'released once');
    const old=f.state.instance,plays=f.plays();
    f.click('#toggle-play');await flush();
    assert.equal(f.plays(),plays+1);assert.equal(old.destroyed,true);assert.equal(f.deletes(),1,'a released stream is not deleted again');
    assert.equal(f.calls.filter(c=>c.url.endsWith('/play')).at(-1).body.position,40);
  });
  await check('A skip inside the buffered stream seeks locally; a seek beyond it starts a new conversion',async()=>{
    const f=hlsFixture();await f.play();
    Object.defineProperty(f.video,'buffered',{configurable:true,value:{length:1,start:()=>0,end:()=>50}});f.video.currentTime=30;
    const plays=f.plays();assert.equal(f.context.position(),70);
    await f.context.seek(f.context.position()-15);assert.equal(f.plays(),plays);assert.equal(f.video.currentTime,15);assert.equal(f.context.position(),55);
    await f.context.seek(f.context.position()+15);assert.equal(f.plays(),plays);assert.equal(f.video.currentTime,30);
    await f.context.seek(f.context.position()+20);assert.equal(f.plays(),plays+1,'less than a second left in the buffer');
  });
  await check('Pause during preparation prevents autoplay when metadata finally arrives',async()=>{
    const f=fixture();await f.context.openPlayer('movie');assert.equal(f.q('#toggle-play').getAttribute('aria-label'),'Pause');f.click('#toggle-play');await f.metadata();assert.equal(f.video.paused,true);assert.equal(f.context.position(),40);
  });
  await check('A playback failure clears the spinner and Play retries the requested position',async()=>{
    const f=fixture();await f.context.openPlayer('movie');f.context.playbackError(new Error('Decode failed'));assert.equal(f.shell.getAttribute('aria-busy'),'false');f.click('#toggle-play');await flush();await f.metadata();assert.equal(f.video.paused,false);assert.equal(f.video.currentTime,40);
  });
  await check('Pending progress requests are serialized so old saves cannot overwrite new ones',async()=>{
    const gate=deferred(),f=fixture({request:c=>c.url.endsWith('/progress')?gate.promise:undefined});await f.play();f.video.currentTime=60;f.context.saveProgress();await flush();f.video.currentTime=80;f.context.closePlayer();await flush();assert.equal(f.calls.filter(c=>c.url.endsWith('/progress')).length,1);gate.resolve({});await flush();assert.equal(f.calls.filter(c=>c.url.endsWith('/progress')).at(-1).body.position,80);
  });
  await check('Pause is immediate even when a progress request stalls',async()=>{
    const gate=deferred(),f=fixture({request:c=>c.url.endsWith('/progress')?gate.promise:undefined});await f.play();f.click('#toggle-play');assert.equal(f.video.paused,true);assert.equal(f.q('#toggle-play').getAttribute('aria-label'),'Play');gate.resolve({});
  });
  await check('Seek previews stay stable across time updates and commit the selected time',async()=>{
    const f=fixture();await f.play();f.q('#seek').value='750';f.fire(f.q('#seek'),'input');f.video.currentTime=41;f.fire(f.video,'timeupdate');assert.equal(f.q('#seek').value,'750');assert.equal(f.q('#elapsed').textContent,'2:30');f.fire(f.q('#seek'),'change');assert.equal(f.video.currentTime,150);
  });
  await check('Playing controls fade, reveal on tap, and remain visible while paused or in settings',async()=>{
    const f=fixture();await f.play();f.runTimers();assert.ok(f.shell.classList.contains('reel-controls-hidden'));f.click('.video-wrap');assert.ok(!f.shell.classList.contains('reel-controls-hidden'));f.video.pause();f.runTimers();assert.ok(!f.shell.classList.contains('reel-controls-hidden'));await f.video.play();f.click('#player-settings');f.runTimers();assert.ok(!f.shell.classList.contains('reel-controls-hidden'));
  });
  await check('Controls stay visible while dragging or using keyboard focus',async()=>{
    const f=fixture();await f.play();f.fire(f.q('.player-controls'),'pointerdown');f.runTimers();assert.ok(!f.shell.classList.contains('reel-controls-hidden'));f.fire(f.document,'pointerup');f.q('#fullscreen')._keyboardFocus=true;f.q('#fullscreen').focus();f.runTimers();assert.ok(!f.shell.classList.contains('reel-controls-hidden'));
  });
  await check('Repeated bundled injection is idempotent',async()=>{
    const f=fixture();f.reload();assert.equal(f.document.querySelectorAll('#player-sheet').length,1);assert.equal(f.document.querySelectorAll('.reel-transport').length,1);assert.equal(f.context.ReelPlayerUi.version,'2.1.4');
  });
  await check('Native Android owns orientation; browser fullscreen releases its lock',async()=>{
    const f=fixture({android:true});await f.play();await f.context.closePlayer();assert.ok(!f.order.includes('lock'));assert.ok(!f.order.includes('unlock'));
    const g=fixture();await g.play();g.context.closePlayer();await flush();assert.ok(g.order.includes('lock'));assert.ok(g.order.includes('unlock'));
  });
  await check('Unsupported fullscreen remains playable and offers a manual fullscreen action',async()=>{
    const f=fixture();f.shell.requestFullscreen=()=>Promise.reject(new Error('Denied'));await f.play();await flush();assert.equal(f.video.paused,false);assert.equal(f.q('#fullscreen-hint').hidden,false);
  });
  await check('A delayed fullscreen request exits if playback has already closed',async()=>{
    const gate=deferred(),f=fixture();f.shell.requestFullscreen=()=>gate.promise;await f.context.openPlayer('movie');f.context.closePlayer();f.document.fullscreenElement=f.shell;gate.resolve();await flush();assert.equal(f.document.fullscreenElement,null);
  });
  await check('A late browser orientation lock is released after exit',async()=>{
    const gate=deferred(),f=fixture();f.context.screen.orientation.lock=()=>gate.promise;await f.play();f.context.closePlayer();gate.resolve();await flush();assert.ok(f.order.includes('unlock'));
  });
  await check('A failed metadata request can be retried from the fullscreen player',async()=>{
    let fail=true;const f=fixture({request:c=>c.method==='GET'&&fail?Promise.reject(new Error('Connection lost')):undefined});await f.context.openPlayer('movie');assert.match(f.q('#player-message').textContent,/Connection lost/);assert.equal(f.q('#toggle-play').getAttribute('aria-label'),'Retry playback');fail=false;f.click('#toggle-play');await flush();await f.metadata();assert.equal(f.video.paused,false);
  });
  await check('Next episode remains fullscreen and closing returns to that episode',async()=>{
    const f=fixture({request:c=>c.url==='/api/items/movie'?{...movie(),kind:'tv',series:'A series'}:c.url.includes('/next')?{item:movie('episode2')}:undefined});await f.play();assert.equal(f.q('#next-episode').hidden,false);f.click('#next-episode');await flush();await f.metadata();assert.equal(f.run('active.id'),'episode2');assert.equal(f.document.fullscreenElement,f.shell);f.video.currentTime=35;await f.context.closePlayer();assert.equal(f.q('#detail').open,true);assert.match(f.q('#detail-play').textContent,/Resume/);
  });
  console.log(`${checks} media-flow DOM checks passed. Fullscreen, media decoding, layout and Android rotation are not rendered by this suite.`);
})().catch(error=>{console.error(error);process.exitCode=1;});

module.exports={fixture,movie,flush};
