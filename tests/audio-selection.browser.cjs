// Actual Edge DOM and microtask scheduling, with all HTTP and media mocked.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium}=require(process.argv[2]||'playwright');
const root=path.resolve(__dirname,'..');
const legacy=process.env.REEL_LEGACY_PLAYER || path.join(root,'web/player-fullscreen.js');
const tvRoot=process.env.REEL_AUDIO_TV_ROOT || path.join(root,'tv-companion/web');
const tvPayload=process.env.REEL_AUDIO_TV_PAYLOAD || path.join(tvRoot,'app.js');
const movie=(english=true)=>({id:'movie',title:'Synthetic multilingual movie',kind:'movies',series:'',duration:120,position:0,direct:true,subtitles:[],audioTracks:[{index:1,label:'por · aac'},{index:2,label:(english?'eng':'spa')+' · aac'}]});
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.argv[3]});let checks=0;
 try{
  for(const kind of ['web','bundled-android','lg'])for(const quality of ['auto','original']){
   const tv=kind==='lg',context=await browser.newContext({viewport:{width:390,height:844}}),page=await context.newPage(),posts=[],errors=[];
   page.on('pageerror',e=>errors.push(e.message));
   await page.addInitScript(({quality,tv})=>{
    localStorage.setItem(tv?'reel-tv-quality':'reel-quality',tv&&quality==='original'?'direct':quality);
    const proto=HTMLMediaElement.prototype;
    proto.play=function(){this.dispatchEvent(new Event('playing'));return Promise.resolve();};proto.pause=function(){};proto.load=function(){};proto.canPlayType=()=> 'probably';
   },{quality,tv});
   await page.route('**/*',async route=>{
    const request=route.request(),url=new URL(request.url());let body;
    if(url.pathname==='/api/items/movie')body=movie();
    else if(url.pathname.includes('/next'))body={item:null};
    else if(url.pathname.endsWith('/play')){posts.push(request.postDataJSON());body={id:'synthetic',url:'/api/hls/synthetic/index.m3u8',offset:0,mode:'Compatible'};}
    else if(url.pathname.startsWith('/api/'))body={};
    if(body!==undefined)return route.fulfill({json:body});
    if(url.pathname==='/'){
     let html=fs.readFileSync(path.join(tv?tvRoot:path.join(root,'web'),'index.html'),'utf8').replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi,'');
     html=html.replace('</body>',(tv?'<script src="/logic.js"></script><script src="/cast-receiver.js"></script>':'<script src="/continuous.js"></script>')+'<script src="/app.js"></script>'+(tv?'':'<script src="/player-fullscreen.js"></script>')+'</body>');
     return route.fulfill({contentType:'text/html',body:html});
    }
    if(url.pathname==='/app.js'){
     let js=fs.readFileSync(tv?tvPayload:path.join(root,'web/app.js'),'utf8');
     js=tv?js.replace(/\bboot\(\);/g,'window.audioTest={openPlayer:openPlayer};'):js.replace(/\nboot\(\);\s*$/,'\n');
     return route.fulfill({contentType:'application/javascript',body:js});
    }
    if(url.pathname==='/player-fullscreen.js'&&kind==='bundled-android')return route.fulfill({contentType:'application/javascript',body:fs.readFileSync(legacy,'utf8')});
    const file=path.join(tv?tvRoot:path.join(root,'web'),url.pathname.slice(1));
    if(fs.existsSync(file))return route.fulfill({body:fs.readFileSync(file),contentType:file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/plain'});
    return route.fulfill({status:404,body:''});
   });
   await page.goto('http://audio.example.invalid/');
   await page.evaluate(async tv=>{if(tv)await window.audioTest.openPlayer('movie');else await openPlayer('movie');},tv);
   await page.waitForFunction(tv=>tv?document.querySelector('#video').getAttribute('src')?.includes('index.m3u8'):document.querySelector('#audio').value==='2',tv);
   assert.ok(posts.length>0,kind+' did not request compatible playback');assert.equal(posts[0].audio,2);assert.equal(posts[0].quality,'auto');
   if(!tv){await page.evaluate(()=>{document.querySelector('#audio').value='1';document.querySelector('#audio').onchange();});await page.waitForTimeout(30);assert.equal(await page.locator('#audio').inputValue(),'1');}
   assert.deepEqual(errors,[]);checks++;console.log('PASS actual Edge',kind,quality,'selects English stream 2');await context.close();
  }
  console.log(`${checks} Edge audio checks passed. Media and HTTP are mocked; physical TVs/phones are not tested.`);
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
