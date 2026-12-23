const assert=require('node:assert/strict');
const fs=require('node:fs');
const {fixture,movie,flush}=require('./player-fullscreen.test.cjs');
const track=(index,language,label=language||'Audio')=>({index,language,label:label+' · aac'});
const make=(tracks,extra={})=>({...movie(),audioTracks:tracks,...extra});
const legacy=process.env.REEL_LEGACY_PLAYER&&fs.readFileSync(process.env.REEL_LEGACY_PLAYER,'utf8');
let checks=0;
async function check(name,fn){await fn();checks++;console.log('PASS',name);}
function setup(item,options={}){
 const f=fixture({...options,request:c=>c.url==='/api/items/movie'?item:undefined});
 f.video.canPlayType=()=> 'probably';
 return f;
}
(async()=>{
 for(const android of [false,true]){
  for(const [name,tracks,chosen,direct] of [
   ['Portuguese first / English second',[track(1,'por'),track(2,'eng')],2,false],
   ['English first',[track(1,'eng'),track(4,'por')],1,true],
   ['no English',[track(3,'spa'),track(7,'jpn')],3,true],
   ['missing language tags',[{index:3,label:'Audio · aac'},{index:7,label:'Audio · ac3'}],3,true],
   ['regional English tag',[track(3,'por'),track(7,'EN_us')],7,false],
   ['legacy API language labels',[{index:3,label:'por · aac'},{index:7,label:'eng · aac'}],7,false]
  ])await check(`${android?'Android model':'web'}: ${name}`,async()=>{
   const f=setup(make(tracks),{android});await f.play();
   assert.equal(Number(f.q('#audio').value),chosen);
   const posts=f.calls.filter(c=>c.url.endsWith('/play'));
   if(direct){assert.equal(posts.length,0);assert.match(f.video.src,/\/stream$/);}
   else{assert.equal(posts.length,1);assert.equal(posts[0].body.audio,chosen);assert.match(f.video.src,/index.m3u8$/);}
  });
 }
 await check('A dual-audio MKV uses English absolute index 2 through compatible playback',async()=>{
  const f=setup(make([track(1,'por'),track(2,'eng')],{direct:false,defaultAudioIndex:2}));await f.play();
  assert.equal(f.calls.find(c=>c.url.endsWith('/play')).body.audio,2);
 });
 await check('Original quality still uses HLS for selected non-first English',async()=>{
  const f=setup(make([track(1,'por'),track(5,'eng')]));f.context.localStorage.setItem('reel-quality','original');await f.play();
  const post=f.calls.find(c=>c.url.endsWith('/play'));assert.equal(post.body.audio,5);assert.equal(post.body.quality,'auto');
 });
 await check('Manual Portuguese remains selected across quality changes and seeking',async()=>{
  const f=setup(make([track(1,'por'),track(2,'eng')],{direct:false}));await f.play();
  f.video.currentTime=12;f.q('#audio').value='1';f.q('#audio').onchange();await flush();await f.metadata();
  f.q('#quality').value='720';f.q('#quality').onchange();await flush();await f.metadata();
  await f.context.seek(87);await f.metadata();
  const posts=f.calls.filter(c=>c.url.endsWith('/play'));assert.equal(posts[0].body.audio,2);
  assert.ok(posts.slice(1).every(c=>c.body.audio===1));assert.equal(posts.at(-1).body.position,87);
  assert.equal(f.q('#audio').value,'1');
  await f.context.closePlayer(false);await f.play();assert.equal(f.q('#audio').value,'2');
 });
 await check('No audio streams opens safely without manufacturing a track',async()=>{
  const f=setup(make([]));await f.play();assert.match(f.video.src,/\/stream$/);assert.equal(f.calls.filter(c=>c.url.endsWith('/play')).length,0);
 });
 if(legacy)for(const quality of ['auto','original'])await check(`Unchanged bundled Android UI: English selected before ${quality} playback`,async()=>{
  const f=setup(make([track(1,'por'),track(2,'eng')]),{android:true,uiSource:legacy});
  f.context.localStorage.setItem('reel-quality',quality);await f.play();
  assert.equal(f.q('#audio').value,'2');assert.equal(f.calls.find(c=>c.url.endsWith('/play')).body.audio,2);
  f.q('#audio').value='1';f.q('#audio').onchange();await flush();assert.equal(f.q('#audio').value,'1');
 });
 console.log(`${checks} audio-selection DOM checks passed; native decoding is not modeled.`);
})().catch(e=>{console.error(e);process.exitCode=1;});
