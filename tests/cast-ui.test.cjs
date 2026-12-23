// Real casting and artwork-hook scripts, with browser dialog/network APIs modeled.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const {parseHTML}=require('linkedom');
const root=path.join(__dirname,'..');
const source=fs.readFileSync(path.join(root,'web/cast.js'),'utf8');
const artwork=fs.readFileSync(path.join(root,'web/artwork-ui.js'),'utf8');
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
const flush=async()=>{for(let i=0;i<16;i++)await Promise.resolve();};
const movie=(extra={})=>({id:'movie',kind:'movies',title:'Movie',position:42,duration:500,watched:false,...extra});
const devices={devices:[{id:'display-a',name:'Display A',kind:'Roku',available:true,detail:'Ready to play'},{id:'display-b',name:'Display B',kind:'Roku',available:true}]};
let checks=0;
async function check(name,run){await run();checks++;console.log('PASS',name);}
function fixture(request){
  const {document,window:dom}=parseHTML('<body><dialog id="detail" open><div id="detail-body"><div class="reel-detail-content"><div class="reel-detail-actions"><button id="detail-play">Play</button></div></div></div></dialog><video id="video"></video></body>');
  let focus=document.querySelector('#detail-play'),backCalls=0;
  Object.defineProperty(document,'activeElement',{get:()=>focus});document._setFocus=node=>{focus=node;};
  dom.HTMLElement.prototype.focus=function(){this.ownerDocument._setFocus(this);};
  const setupDialog=node=>{Object.defineProperty(node,'open',{get(){return node.hasAttribute('open');}});node.showModal=()=>node.setAttribute('open','');node.close=()=>{node.removeAttribute('open');node.dispatchEvent(new dom.Event('close'));};return node;};
  setupDialog(document.querySelector('dialog'));
  const create=document.createElement.bind(document);document.createElement=name=>name==='dialog'?setupDialog(create(name)):create(name);
  Object.defineProperty(dom.HTMLSelectElement.prototype,'value',{configurable:true,get(){return [...this.options].find(option=>option.hasAttribute('selected'))?.value || this.options[0]?.value || '';},set(value){for(const option of this.options)option.toggleAttribute('selected',option.value===value);}});
  const calls=[],handlers=[],timers=new Map();let timer=0;
  const context=vm.createContext({document,console,AbortController,me:null,setTimeout:(fn)=>{timers.set(++timer,fn);return timer;},clearTimeout:id=>timers.delete(id),addEventListener:(...args)=>handlers.push(args),ReelPlayerUi:Object.freeze({version:'old-apk',handleBack:()=>{backCalls++;document.querySelector('#detail').close();return true;}}),openPlayer:()=>{throw new Error('Casting must never open the phone player');},api:async(url,method='GET',body,signal)=>{const call={url,method,body,signal};calls.push(call);if(request){const value=request(call);if(value!==undefined)return value;}return method==='GET'?devices:{ok:true,message:'Request sent to your TV.'};}});
  context.window=context;vm.runInContext(source,context);vm.runInContext(artwork,context);
  const q=selector=>document.querySelector(selector);
  const fire=(node,type)=>node.dispatchEvent(new dom.Event(type,{bubbles:true,cancelable:true}));
  const click=selector=>fire(typeof selector==='string'?q(selector):selector,'click');
  const open=async(item=movie())=>{context.ReelArtwork.decorate(item);click('.reel-cast-button');await flush();};
  return {context,document,q,calls,handlers,timers,click,fire,open,backCalls:()=>backCalls};
}
(async()=>{
  await check('Existing artwork hook adds Cast beside Play for all video users, only once',async()=>{
    const f=fixture();f.context.ReelArtwork.decorate(movie());f.context.ReelArtwork.decorate(movie());
    assert.equal(f.q('#detail-play').nextElementSibling.className,'secondary reel-cast-button');assert.equal(f.document.querySelectorAll('.reel-cast-button').length,1);
    const audio=fixture();audio.context.ReelArtwork.decorate(movie({kind:'audiobooks'}));audio.context.ReelArtwork.decorate(movie({kind:'music'}));assert.equal(audio.q('.reel-cast-button'),null);
    const tv=fixture();tv.context.ReelArtwork.decorate(movie({kind:'tv'}));assert.ok(tv.q('.reel-cast-button'));
    const index=fs.readFileSync(path.join(root,'web/index.html'),'utf8');assert.match(index,/src="\/cast.js" defer/);assert.match(index,/href="\/cast.css"/);assert.ok(index.indexOf('src="/cast.js"')<index.indexOf('src="/artwork-ui.js"'));
  });
  await check('Two TVs are selectable and Resume casts only the selected item to selected TV',async()=>{
    const f=fixture();await f.open();assert.equal(f.q('#reel-cast-picker').open,true);assert.equal(f.document.querySelectorAll('[data-cast-device]').length,2);
    assert.match(f.q('[data-cast-position="resume"]').textContent,/0:42/);f.click('[data-cast-device="display-b"]');await flush();
    assert.deepEqual(JSON.parse(JSON.stringify(f.calls.find(call=>call.method==='POST').body)),{deviceId:'display-b',itemId:'movie',position:42});
    assert.match(f.q('#reel-cast-status').textContent,/Request sent to your TV/);assert.equal(f.q('#reel-cast-close').textContent,'Done');assert.equal(f.q('#video').getAttribute('src'),null);assert.equal(f.q('#detail').open,true);
    f.click('#reel-cast-close');assert.equal(f.q('#reel-cast-picker').open,false);assert.equal(f.document.activeElement,f.q('.reel-cast-button'));
  });
  await check('Restart and watched items cast at zero',async()=>{
    const f=fixture();await f.open();f.click('[data-cast-position="start"]');assert.equal(f.q('[data-cast-position="start"]').getAttribute('aria-pressed'),'true');f.click('[data-cast-device="display-a"]');await flush();assert.equal(f.calls.find(call=>call.method==='POST').body.position,0);
    const g=fixture();await g.open(movie({watched:true}));assert.equal(g.q('[data-cast-position="resume"]'),null);g.click('[data-cast-device="display-a"]');await flush();assert.equal(g.calls.find(call=>call.method==='POST').body.position,0);
  });
  await check('DVD part selection uses exact part identity and its own progress',async()=>{
    const f=fixture();await f.open(movie({id:'a',movieTitle:'The Beacon',movieParts:[{id:'a',dvdDisc:'Disc A',dvdTitle:1,position:42},{id:'b',dvdDisc:'Disc B <script>bad()</script>',dvdTitle:2,position:90}]}));
    const select=f.q('#reel-cast-part');select.value='b';f.fire(select,'change');assert.match(f.q('[data-cast-position="resume"]').textContent,/1:30/);assert.equal(f.q('#reel-cast-picker script'),null);
    f.click('[data-cast-device="display-a"]');await flush();assert.deepEqual(JSON.parse(JSON.stringify(f.calls.find(call=>call.method==='POST').body)),{deviceId:'display-a',itemId:'b',position:90});
  });
  await check('Unavailable TVs cannot receive requests; TV names and server messages remain text',async()=>{
    const f=fixture(call=>call.method==='GET'?{message:'<script>message()</script>',devices:[{id:'offline',name:'<img src=x onerror=bad()>',detail:'<script>detail()</script>',available:false}]}:undefined);
    await f.open(movie({title:'<script>title()</script>'}));assert.equal(f.q('#reel-cast-picker script'),null);assert.equal(f.q('#reel-cast-picker img'),null);assert.equal(f.q('[data-cast-device]').disabled,true);
    assert.match(f.q('[data-cast-device] strong').textContent,/<img/);f.click('[data-cast-device]');await flush();assert.equal(f.calls.filter(call=>call.method==='POST').length,0);
  });
  await check('Repeated taps and closing/reopening cannot duplicate an in-flight cast',async()=>{
    const gate=deferred(),f=fixture(call=>call.method==='POST'?gate.promise:undefined);await f.open();f.click('[data-cast-device="display-a"]');f.click('[data-cast-device="display-a"]');f.click('[data-cast-device="display-b"]');
    assert.equal(f.calls.filter(call=>call.method==='POST').length,1);assert.equal(f.q('#reel-cast-refresh').disabled,true);f.click('#reel-cast-close');f.context.ReelCast.open(movie({id:'different',title:'Other movie'}));
    assert.equal(f.q('#reel-cast-item').textContent,'Movie');assert.equal(f.q('[data-cast-device="display-a"]').disabled,true);gate.resolve({ok:true});await flush();assert.equal(f.calls.filter(call=>call.method==='POST').length,1);assert.equal(f.q('#reel-cast-close').textContent,'Done');
  });
  await check('Discovery errors allow refresh; cast errors explain uncertain delivery and allow retry',async()=>{
    let failGet=true,failPost=true;const f=fixture(call=>{if(call.method==='GET'&&failGet)return Promise.reject(new Error('Server unreachable'));if(call.method==='POST'&&failPost)return Promise.reject(new Error('TV unavailable'));});
    await f.open();assert.match(f.q('#reel-cast-error').textContent,/Server unreachable/);assert.equal(f.q('#reel-cast-refresh').disabled,false);failGet=false;f.click('#reel-cast-refresh');await flush();f.click('[data-cast-device="display-a"]');await flush();
    assert.match(f.q('#reel-cast-error').textContent,/TV unavailable.*Check the TV/);assert.equal(f.q('[data-cast-device="display-a"]').disabled,false);failPost=false;f.click('[data-cast-device="display-a"]');await flush();assert.equal(f.q('#reel-cast-error').textContent,'');assert.equal(f.q('#reel-cast-close').textContent,'Done');
  });
  await check('Empty device list provides a refresh path',async()=>{
    const f=fixture(()=>({devices:[]}));await f.open();assert.match(f.q('#reel-cast-status').textContent,/No TVs found.*open Reel.*your account/);assert.equal(f.q('#reel-cast-refresh').disabled,false);
  });
  await check('A stalled send times out without retrying and tells the user to check the TV',async()=>{
    const f=fixture(call=>call.method==='POST'?new Promise((resolve,reject)=>call.signal.addEventListener('abort',()=>reject(new Error('Aborted')))):undefined);await f.open();f.click('[data-cast-device="display-a"]');
    assert.equal(f.calls.filter(call=>call.method==='POST').length,1);for(const fn of [...f.timers.values()])fn();await flush();
    assert.match(f.q('#reel-cast-error').textContent,/timed out.*Check the TV/);assert.equal(f.q('[data-cast-device="display-a"]').disabled,false);assert.equal(f.calls.filter(call=>call.method==='POST').length,1);
  });
  await check('Late discovery is discarded after close and cannot replace a new title list',async()=>{
    const gate=deferred();let count=0;const f=fixture(call=>call.method==='GET'&&++count===1?gate.promise:undefined);await f.open();const signal=f.calls[0].signal;f.click('#reel-cast-close');assert.equal(signal.aborted,true);
    f.context.ReelCast.open(movie({id:'new',title:'New title'}));await flush();gate.resolve({devices:[{id:'stale',name:'Stale TV'}]});await flush();assert.equal(f.q('#reel-cast-item').textContent,'New title');assert.equal(f.q('[data-cast-device="stale"]'),null);
  });
  await check('Existing Android Back hook closes picker first and keeps preview open',async()=>{
    const f=fixture();await f.open();assert.equal(f.context.ReelPlayerUi.version,'old-apk');assert.equal(f.context.ReelPlayerUi.handleBack(),true);assert.equal(f.q('#reel-cast-picker').open,false);assert.equal(f.q('#detail').open,true);assert.equal(f.backCalls(),0);
    assert.equal(f.context.ReelPlayerUi.handleBack(),true);assert.equal(f.backCalls(),1);
  });
  await check('Escape is captured before underlying player; dialog cancellation restores focus',async()=>{
    const f=fixture();await f.open();let prevented=0,stopped=0;const handler=f.handlers.find(([name])=>name==='keydown');assert.equal(handler[2],true);handler[1]({key:'Escape',preventDefault(){prevented++;},stopImmediatePropagation(){stopped++;}});
    assert.equal(prevented,1);assert.equal(stopped,1);assert.equal(f.q('#detail').open,true);assert.equal(f.q('#reel-cast-picker').open,false);await f.open();const cancel=new f.document.defaultView.Event('cancel',{cancelable:true});f.q('#reel-cast-picker').dispatchEvent(cancel);assert.equal(cancel.defaultPrevented,true);assert.equal(f.document.activeElement,f.q('.reel-cast-button'));
  });
  const tick=async f=>{for(const [id,fn] of [...f.timers]){f.timers.delete(id);fn();}await flush();};
  const launching=(states,devicesValue)=>{const seen=[];return {seen,handler:call=>{
    if(call.url==='/api/cast/devices')return devicesValue||{devices:[{id:'lg',name:'LG TV',available:true,launch:true,detail:'TV is on. Reel will open on it.'},{id:'off',name:'Roku',available:false,launch:false,detail:'TV is off or asleep. Turn it on, then refresh.'}]};
    if(call.url==='/api/cast/play')return {ok:true,launching:true,commandId:'cmd 1',message:'Opening Reel on LG TV…'};
    if(call.url.startsWith('/api/cast/launch/')){seen.push(call);if(call.method==='POST')return {state:'pairing',message:'Checking the code…'};return states.shift()||{state:'opening',message:'Reel is opening on LG TV…'};}
  }};};
  await check('A TV that is on but not running Reel is offered as Open & play; an off TV stays unavailable',async()=>{
    const route=launching([]),f=fixture(route.handler);await f.open();
    assert.equal(f.q('[data-cast-device="lg"] .reel-cast-device-state').textContent,'Open & play');assert.equal(f.q('[data-cast-device="lg"]').disabled,false);
    assert.equal(f.q('[data-cast-device="off"] .reel-cast-device-state').textContent,'Unavailable');assert.equal(f.q('[data-cast-device="off"]').disabled,true);
    assert.match(f.q('[data-cast-device="off"] small').textContent,/off or asleep/);assert.match(f.q('.reel-cast-help').textContent,/open Reel on a TV that is showing another app/);
    const g=fixture();await g.open();assert.equal(g.q('[data-cast-device="display-a"] .reel-cast-device-state').textContent,'Play');
  });
  await check('Opening Reel on a TV is followed until the title starts there',async()=>{
    const route=launching([{state:'allow',message:'LG TV is asking whether to allow a connection.'},{state:'opening',message:'Reel is open on LG TV. Starting your title…'},{state:'delivered',message:'Playing on LG TV.'}]);
    const f=fixture(route.handler);await f.open();f.click('[data-cast-device="lg"]');await flush();
    assert.match(f.q('#reel-cast-status').textContent,/Opening Reel on LG TV/);assert.equal(f.q('#reel-cast-close').textContent,'Close');assert.equal(f.q('[data-cast-device="lg"]').disabled,true);
    await tick(f);assert.match(f.q('#reel-cast-status').textContent,/asking whether to allow/);assert.equal(route.seen[0].url,'/api/cast/launch/cmd%201');
    await tick(f);assert.match(f.q('#reel-cast-status').textContent,/Starting your title/);assert.equal(f.q('#reel-cast-code').hidden,true);
    await tick(f);assert.equal(f.q('#reel-cast-status').textContent,'Playing on LG TV.');assert.equal(f.q('#reel-cast-close').textContent,'Done');assert.equal(f.q('#reel-cast-error').textContent,'');
    assert.equal(f.calls.filter(call=>call.url==='/api/cast/play').length,1);assert.equal(f.q('#video').getAttribute('src'),null);
    const polls=route.seen.length;await tick(f);assert.equal(route.seen.length,polls,'following stops once the title plays');
  });
  await check('A Google TV code is typed on the phone, checked for shape, and sent once',async()=>{
    const route=launching([{state:'code',message:'Enter the code shown on Google TV.'},{state:'code',message:'That code does not match.'},{state:'delivered',message:'Playing on Google TV.'}]);
    const f=fixture(route.handler);await f.open();f.click('[data-cast-device="lg"]');await flush();await tick(f);
    const form=f.q('#reel-cast-code'),input=f.q('#reel-cast-code-input');assert.equal(form.hidden,false);assert.equal(f.document.activeElement,input);assert.equal(input.disabled,false);
    input.value='12';f.fire(form,'submit');await flush();assert.match(f.q('#reel-cast-error').textContent,/6 letters and numbers/);assert.equal(route.seen.filter(call=>call.method==='POST').length,0);
    input.value=' ab12cd ';f.fire(form,'submit');await flush();const post=route.seen.find(call=>call.method==='POST');
    assert.equal(post.url,'/api/cast/launch/cmd%201/code');assert.deepEqual(JSON.parse(JSON.stringify(post.body)),{code:'AB12CD'});assert.equal(form.hidden,true);assert.equal(f.q('#reel-cast-error').textContent,'');
    await tick(f);assert.equal(form.hidden,false);assert.equal(input.value,'');assert.match(f.q('#reel-cast-status').textContent,/does not match/);
    await tick(f);assert.equal(form.hidden,true);assert.equal(f.q('#reel-cast-close').textContent,'Done');
  });
  await check('A TV that cannot open Reel explains why and can be tried again',async()=>{
    const route=launching([{state:'failed',message:'The Roku refused to open Reel.'}]);const f=fixture(route.handler);await f.open();f.click('[data-cast-device="lg"]');await flush();await tick(f);
    assert.equal(f.q('#reel-cast-status').textContent,'Unable to start playback on the TV.');assert.match(f.q('#reel-cast-error').textContent,/refused to open Reel.*Check the TV/);
    assert.equal(f.q('[data-cast-device="lg"]').disabled,false);assert.equal(f.q('#reel-cast-close').textContent,'Close');assert.equal(f.q('#reel-cast-refresh').disabled,false);
    const lost=launching([]),g=fixture(call=>call.url.startsWith('/api/cast/launch/')?Promise.reject(Object.assign(new Error('gone'),{status:404})):lost.handler(call));
    await g.open();g.click('[data-cast-device="lg"]');await flush();await tick(g);assert.match(g.q('#reel-cast-error').textContent,/no longer available/);
  });
  console.log(`Casting UI: ${checks} checks passed.`);
})().catch(error=>{console.error(error);process.exitCode=1;});
