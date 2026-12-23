// Exercise the real app and click handlers in a DOM; no live account or media needed.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {parseHTML} = require('linkedom');
const root = path.join(__dirname, '..');
const source = fs.readFileSync(process.env.REEL_APP_SOURCE || path.join(root, 'web/app.js'), 'utf8').replace(/\nboot\(\);\s*$/, '\n');
const deferred = () => {let resolve, reject;const promise = new Promise((a,b) => {resolve=a;reject=b;});return {promise,resolve,reject};};
const flush = async () => {for(let i=0;i<100;i++)await Promise.resolve();};
const movie = id => ({id:String(id),title:'Movie '+id,kind:'movies',series:'',duration:120,position:0,subtitles:[]});
const movies = (count, start=0) => Array.from({length:count}, (_,i)=>movie(start+i));
const page = (items, offset, total) => ({items,offset,total});
function fixture({count=123,request,android=false,activity=[],home}={}) {
  const {document,window:dom}=parseHTML(fs.readFileSync(path.join(root,'web/index.html'),'utf8'));
  const calls=[],timers=new Map();let timerId=0;
  const context=vm.createContext({document,console,URLSearchParams,AbortController,Event:dom.Event,
    location:{search:'',pathname:'/'},history:{replaceState(){}},localStorage:{getItem(){return null;},setItem(){}},
    MutationObserver:class {observe(){}},addEventListener(){},
    setTimeout(fn){timers.set(++timerId,fn);return timerId;},clearTimeout(id){timers.delete(id);},setInterval(){},clearInterval(){}});
  context.window=context;
  for(const dialog of document.querySelectorAll('dialog')){dialog.close=()=>dialog.removeAttribute('open');dialog.showModal=()=>dialog.setAttribute('open','');}
  if(android)document.documentElement.classList.add('reel-android-player');
  const run=code=>vm.runInContext(code,context);
  for(const name of ['continuous.js','home.js','subsections.js'])run(fs.readFileSync(path.join(root,'web',name),'utf8'));
  run(source);
  context.testApi=async url=>{
    if(url.startsWith('/api/items?')){
      const q=new URLSearchParams(url.split('?')[1]),offset=Number(q.get('offset')),call={url,q,offset};calls.push(call);
      if(request){const result=request(call);if(result!==undefined)return result;}
      return page(movies(Math.max(0,Math.min(48,count-offset)),offset),offset,count);
    }
    if(url.startsWith('/api/items/'))return movie(url.split('/')[3]);
    if(url==='/api/home')return home||{counts:{},resume:[],recent:[]};
    if(url==='/api/activity')return activity;
    if(url==='/api/libraries'||url==='/api/admin/users')return [];
    if(url==='/api/admin/status')return {version:'test',ffmpeg:true,ffprobe:true,activeStreams:0,scan:{running:false,message:'Ready'}};
    if(url.startsWith('/api/series'))return [];
    throw Error('Unexpected request '+url);
  };
  run("api=testApi;me={id:'test',name:'Tester',admin:false};subsections=[{id:'kids',name:'Kids'},{id:'non-kids',name:'Non-kids'}];");
  const q=selector=>document.querySelector(selector);
  const click=selector=>{const node=typeof selector==='string'?q(selector):selector;assert.ok(node,'Missing button '+selector);node.dispatchEvent(new dom.Event('click',{bubbles:true}));};
  const ids=()=>Array.from(document.querySelectorAll('.collection-grid .card'),node=>node.dataset.item||node.dataset.bookItem);
  const offsets=()=>calls.map(c=>c.offset);
  const more=async()=>{click('[data-more]');await flush();};
  const unique=expected=>{const values=ids();assert.equal(values.length,expected);assert.equal(new Set(values).size,expected);};
  return {context,run,q,click,ids,offsets,calls,more,unique,timers,navigate:context.navigate,refresh:context.loadView};
}
let checks=0;
async function check(name,fn){await fn();checks++;console.log('PASS '+name);}
(async()=>{
  for(const kind of ['movies','tv','music','audiobooks']){
    await check(kind+' resumes the sole title without duplicating it or pinning a stale position',async()=>{
      const item={...movie('saved'),kind,title:'<img src=x>',series:kind==='tv'?'A series':'',position:67.25};
      const f=fixture({home:{counts:{},resume:[item],recent:[{...item}]}});
      const plays=[],play=(...args)=>plays.push(args);
      f.context.openPlayer=play;f.context.ReelBooks={open:play};
      await f.navigate('home');
      assert.equal(f.q('#home-continue'),null);
      assert.equal(f.q('#home-recent'),null);
      assert.equal(f.q('.home-section'),null);
      assert.equal(f.q('#featured-title img'),null);
      assert.match(f.q('.spotlight .primary').textContent,/Resume/);
      f.click('.spotlight .primary');await flush();
      assert.deepEqual(plays,[['saved']]);
    });
  }
  await check('A featured episode keeps the series link only if it offers more episodes',async()=>{
    const episode={...movie(14),kind:'tv',series:'The Archive',episode:1,position:29};
    const series={...episode,shelf_type:'series',count:1};
    const f=fixture({home:{counts:{},resume:[episode],recent:[series,movie(4)]}});
    await f.navigate('home');
    assert.equal(f.q('#home-recent [data-series]'),null);
    assert.equal(f.q('#home-recent .card').dataset.item,'4');
    series.count=2;await f.refresh();
    assert.equal(f.q('#home-recent [data-series]').dataset.series,episode.series);
  });
  await check('Home keeps every other resume item and sends grouped additions to the right destination',async()=>{
    const resume=movies(18).map(item=>({...item,position:30}));
    const recent=[{...movie(20),shelf_type:'series',series:'A "series"',count:2},{...movie(21),shelf_type:'book',book_key:'test-book',count:2}];
    const f=fixture({home:{counts:{},resume,recent}});
    await f.navigate('home');
    assert.deepEqual(Array.from(f.q('#home-continue').querySelectorAll('button'),n=>n.dataset.item),resume.slice(1).map(x=>x.id));
    assert.equal(f.q('#home-recent [data-series]').dataset.series,'A "series"');
    assert.equal(f.q('#home-recent [data-book]').dataset.book,'test-book');
    f.click('#home-recent [data-book]');await flush();
    assert.equal(f.calls[0].q.get('book'),'test-book');
    await f.navigate('home');f.click('#home-recent [data-series]');await flush();
    assert.equal(f.calls.at(-1).q.get('series'),'A "series"');
  });
  await check('Without a resume item a featured series opens episodes, not an arbitrary video',async()=>{
    const first={...movie(0),kind:'tv',shelf_type:'series',series:'First series',count:2};
    const f=fixture({home:{counts:{},resume:[],recent:[first,movie(1)]}});
    await f.navigate('home');
    assert.equal(f.q('.spotlight [data-play]'),null);
    assert.equal(f.q('#home-recent .card').dataset.item,'1');
    f.click('.spotlight .primary');await flush();
    assert.equal(f.calls[0].q.get('series'),'First series');
  });
  for(const android of [false,true]){
    await check((android?'Android-hosted':'Web')+' browsing advances 0, 48, 96 and stops at the last title',async()=>{
      const f=fixture({android});await f.navigate('movies');f.unique(48);await f.more();f.unique(96);await f.more();f.unique(123);
      assert.deepEqual(f.offsets(),[0,48,96]);assert.equal(f.q('[data-more]'),null);
      await f.refresh(true);assert.deepEqual(f.offsets(),[0,48,96]);
    });
  }
  await check('Settings shows active devices and escapes media titles',async()=>{
    const f=fixture({activity:[{device:'Roku TV',user:'kid',title:'<img src=x>',series:'Family show',kind:'tv',state:'playing'}]});
    await f.navigate('settings');await flush();
    assert.match(f.q('#activity-list').textContent,/Roku TV/);
    assert.match(f.q('#activity-list').textContent,/Family show · <img src=x>/);
    assert.equal(f.q('#activity-list img'),null);
    f.click('[data-refresh-activity]');await flush();
    assert.equal(f.q('.activity-row')?.querySelector('.activity-state')?.textContent,'Playing');
  });
  await check('Administrator Settings includes household activity',async()=>{
    const f=fixture({activity:[{device:'LG TV',user:'kid',title:'The Movie',series:'',kind:'movies',state:'paused'}]});
    f.run('me.admin=true;ReelSubsections.libraries=()=>{}');await f.navigate('settings');await flush();
    assert.match(f.q('.activity-panel').textContent,/across household accounts/);
    assert.match(f.q('#activity-list').textContent,/LG TV/);
    assert.match(f.q('#activity-list').textContent,/kid/);
    assert.match(f.q('#activity-list').textContent,/Paused/);
  });
  await check('Repeated title-detail closes refresh the loaded range without appending it again',async()=>{
    const f=fixture();await f.navigate('movies');await f.more();
    for(let i=0;i<4;i++){await f.context.details('60');f.click('#close-detail');await flush();f.unique(96);}
    await f.more();f.unique(123);assert.equal(f.q('[data-more]'),null);
  });
  await check('Refreshing the final page keeps the complete collection and no Load more button',async()=>{
    const f=fixture();await f.navigate('movies');await f.more();await f.more();await f.refresh();f.unique(123);
    assert.deepEqual(f.offsets(),[0,48,96,0,48,96]);assert.equal(f.q('[data-more]'),null);
  });
  await check('Rapid repeated clicks issue one request and do not skip a chunk',async()=>{
    const gate=deferred();let held=true;
    const f=fixture({request:c=>c.offset===48&&held?gate.promise:undefined});await f.navigate('movies');
    const button=f.q('[data-more]');f.click(button);f.click(button);f.click(button);
    assert.equal(button.disabled,true);assert.deepEqual(f.offsets(),[0,48]);f.unique(48);
    held=false;gate.resolve(page(movies(48,48),48,123));await flush();f.unique(96);await f.more();f.unique(123);
    assert.deepEqual(f.offsets(),[0,48,96]);
  });
  await check('Failed next page preserves titles and retries the same offset',async()=>{
    let fail=true;const f=fixture({request:c=>c.offset===48&&fail?Promise.reject(Error('Connection interrupted')):undefined});
    await f.navigate('movies');await f.more();f.unique(48);assert.equal(f.q('[data-more]').disabled,false);
    assert.match(f.q('#toast').textContent,/Connection interrupted/);fail=false;await f.more();f.unique(96);
    assert.deepEqual(f.offsets(),[0,48,48]);
  });
  await check('Failed multi-page refresh preserves the old grid and next offset',async()=>{
    let fail=false;const f=fixture({request:c=>c.offset===48&&fail?Promise.reject(Error('Refresh interrupted')):undefined});
    await f.navigate('movies');await f.more();fail=true;await f.refresh();f.unique(96);
    fail=false;await f.more();f.unique(123);assert.deepEqual(f.offsets(),[0,48,0,48,96]);
  });
  await check('Short pages advance by their actual size, including after refresh',async()=>{
    const f=fixture({request:c=>page(movies(Math.min(7,20-c.offset),c.offset),c.offset,20)});
    await f.navigate('movies');f.unique(7);await f.refresh();f.unique(7);await f.more();f.unique(14);await f.more();f.unique(20);
    assert.deepEqual(f.offsets(),[0,0,7,14]);assert.equal(f.q('[data-more]'),null);
  });
  await check('Overlapping pages append only new IDs while consuming the raw page size',async()=>{
    const f=fixture({count:120,request:c=>c.offset===48?page(movies(48,40),48,120):undefined});
    await f.navigate('movies');await f.more();f.unique(88);await f.more();f.unique(112);
    assert.deepEqual(f.offsets(),[0,48,96]);assert.equal(f.q('[data-more]'),null);
  });
  await check('Duplicates within the first page are shown once and still consume their row offsets',async()=>{
    const f=fixture({count:50,request:c=>c.offset===0?page([...movies(47),movie(0)],0,50):undefined});
    await f.navigate('movies');f.unique(47);await f.more();f.unique(49);assert.deepEqual(f.offsets(),[0,48]);
  });
  for(const repeated of [false,true])await check((repeated?'Duplicate-only':'Empty')+' next page stops paging even if total is stale',async()=>{
    const f=fixture({request:c=>c.offset===48?page(repeated?movies(48):[],48,9999):undefined});
    await f.navigate('movies');await f.more();f.unique(48);assert.equal(f.q('[data-more]'),null);
    await f.refresh(true);assert.deepEqual(f.offsets(),[0,48]);
  });
  await check('Wrong response offsets do not append or advance; a retry can recover',async()=>{
    let wrong=true;const f=fixture({request:c=>c.offset===48&&wrong?page(movies(48),0,123):undefined});
    await f.navigate('movies');await f.more();f.unique(48);assert.match(f.q('#toast').textContent,/wrong page/);
    wrong=false;await f.more();f.unique(96);assert.deepEqual(f.offsets(),[0,48,48]);
  });
  for(const reject of [false,true])await check('Late '+(reject?'failure':'response')+' from a previous collection cannot overwrite navigation',async()=>{
    const gate=deferred();const f=fixture({request:c=>c.q.get('kind')==='movies'&&c.offset===48?gate.promise:undefined});
    await f.navigate('movies');f.click('[data-more]');await f.navigate('music');const before=f.q('#main').innerHTML;
    if(reject)gate.reject(Object.assign(Error('Old authorization failed'),{status:401}));else gate.resolve(page(movies(48,48),48,123));
    await flush();assert.equal(f.q('#main').innerHTML,before);assert.equal(f.run('me.id'),'test');f.unique(48);
  });
  await check('Subsection changes reset paging and discard a previous in-flight chunk',async()=>{
    const gate=deferred();const f=fixture({request:c=>c.offset===48&&!c.q.get('subsection')?gate.promise:undefined});
    await f.navigate('movies');f.click('[data-more]');f.click('[data-subsection="kids"]');await flush();
    gate.resolve(page(movies(48,48),48,123));await flush();f.unique(48);await f.more();f.unique(96);
    assert.equal(f.calls.at(-1).q.get('subsection'),'kids');assert.equal(f.calls.at(-1).offset,48);
  });
  await check('Search starts at zero and keeps its scope for Load more',async()=>{
    const f=fixture();await f.navigate('movies');await f.more();f.q('#search').value='Movie';
    f.q('#search').dispatchEvent(new f.context.Event('input',{bubbles:true}));for(const fn of [...f.timers.values()])fn();await flush();f.unique(48);
    await f.more();f.unique(96);assert.equal(f.calls.at(-1).q.get('search'),'Movie');assert.equal(f.calls.at(-1).q.get('kind'),'movies');
    assert.deepEqual(f.offsets(),[0,48,0,48]);
  });
  await check('Refresh supersedes an in-flight Load more without consuming its offset',async()=>{
    const gate=deferred();let held=true;const f=fixture({request:c=>c.offset===48&&held?gate.promise:undefined});
    await f.navigate('movies');f.click('[data-more]');await f.refresh();f.unique(48);
    held=false;gate.resolve(page(movies(48,48),48,123));await flush();f.unique(48);await f.more();f.unique(96);
    assert.deepEqual(f.offsets(),[0,48,0,48]);
  });
  await check('Initial request failure can recover through the actual retry button',async()=>{
    let fail=true;const f=fixture({request:()=>fail?Promise.reject(Error('Offline')):undefined});
    await f.navigate('movies');assert.ok(f.q('[data-retry]'));fail=false;f.click('[data-retry]');await flush();f.unique(48);
    assert.deepEqual(f.offsets(),[0,0]);
  });
  for(const [view,series,book] of [['favorites','',''],['shows','Example Show',''],['audiobooks','','example-book'],['music','','']]){
    await check(view+' keeps its query scope across pages and refresh',async()=>{
      const f=fixture();await f.navigate(view,series,book);const first=f.calls[0].q;await f.more();await f.refresh();f.unique(96);
      for(const call of f.calls)for(const key of ['kind','view','series','book'])assert.equal(call.q.get(key),first.get(key));
      await f.more();f.unique(123);
    });
  }
  console.log(checks+' catalog pagination checks passed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
