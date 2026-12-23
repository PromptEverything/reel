// Run the real Home, video and audio handlers together with delayed item requests.
const assert=require('node:assert/strict');
const {fixture,movie,flush}=require('./player-fullscreen.test.cjs');
const song={...movie('song'),kind:'music',title:'Song',position:17,chapters:[],mime:'audio/mpeg'};
const next={...song,id:'second',title:'Next track',position:25};
const film=movie('film');

async function library() {
  let resolve,reject;
  const delayed=new Promise((done,fail)=>{resolve=done;reject=fail;});
  const f=fixture({library:true,request:c=>{
    if(c.url==='/api/home')return {counts:{music:2,movies:1},resume:[song],recent:[film,next]};
    if(c.url==='/api/items/song')return delayed;
    if(c.url==='/api/items/second')return next;
    if(c.url.startsWith('/api/items/song/next?'))return {item:next};
    if(c.url==='/api/activity')return [];
  }});
  for(const dialog of f.document.querySelectorAll('#book-detail,#book-player')){
    Object.defineProperty(dialog,'open',{get(){return this.hasAttribute('open');}});
    dialog.showModal=()=>dialog.setAttribute('open','');dialog.close=()=>dialog.removeAttribute('open');
  }
  const audio=f.q('#book-audio'),played=[];
  audio.canPlayType=()=> 'probably';
  audio.load=()=>{audio.currentTime=0;};
  audio.pause=()=>{audio.paused=true;};
  audio.play=async()=>{played.push([audio.src,audio.currentTime]);audio.paused=false;};
  const metadata=async()=>{await flush();f.fire(audio,'loadedmetadata');await flush();};
  f.run("me={id:'viewer',csrf:'session',name:'Viewer'}");
  await f.context.navigate('home');
  f.click('.spotlight .primary');await flush();
  const pending=f.calls.find(c=>c.url==='/api/items/song');
  assert.ok(pending,'Audio request started');
  return {...f,audio,played,metadata,pending,resolve,reject};
}

(async()=>{
  for(const [name,leave] of [
    ['a film preview',f=>f.click('[data-item="film"]')],
    ['another track',f=>f.click('[data-book-item="second"]')],
    ['the account view',f=>f.click('#account-button')],
    ['search input',f=>f.fire(f.q('#search'),'input')],
    ['signing out',f=>f.context.showAuth()]
  ]){
    const f=await library();
    leave(f);await flush();
    f.resolve(song);await f.metadata();
    if(name==='a film preview')assert.equal(f.q('#detail').open,true);
    if(name==='another track')assert.equal(f.q('#book-detail').open,true);
    assert.deepEqual(f.played,[],name+' must not trigger delayed playback');
    assert.equal(f.q('#book-player').open,false);
    assert.equal(f.pending.signal.aborted,true);
    console.log('PASS a delayed song yields to '+name);
  }
  {
    const f=await library();f.click('#settings-button');await flush();
    f.reject(new Error('Obsolete request failed'));await flush();
    assert.doesNotMatch(f.q('#toast').textContent,/Obsolete/);
    console.log('PASS stale errors stay silent after leaving Home');
  }
  {
    const f=await library();
    f.resolve(song);await f.metadata();
    assert.deepEqual(f.played,[['/api/items/song/stream',17]]);
    f.audio.currentTime=song.duration;
    f.fire(f.audio,'ended');await f.metadata();
    assert.deepEqual(f.played,[['/api/items/song/stream',17],['/api/items/second/stream',0]]);
    console.log('PASS a normal resume keeps the saved position and autoplay begins the next track at zero');
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
