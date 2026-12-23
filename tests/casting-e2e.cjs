// Invoked by casting-e2e.py: no API, receiver, media, or player mocks.
// Runs the staged LG/TV companion in Edge's browser/Hls.js mode. Native webOS
// HLS and a television's autoplay policy still require physical-device testing.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const {chromium}=require(process.argv[2] || 'playwright');
const config=JSON.parse(fs.readFileSync(process.argv[4],'utf8'));
const seconds=text=>text.split(':').reduce((total,part)=>total*60+Number(part),0);
(async()=>{
  const browser=await chromium.launch({headless:true,...(process.argv[3]?{executablePath:process.argv[3]}:{}),args:['--disable-background-networking']});
  const errors=[],network=[],phoneSends=[],tvPlays=[],acknowledgments=[],registrations=[];
  let phone,tv;
  try{
    const phoneContext=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true});
    const tvContext=await browser.newContext({viewport:{width:1280,height:720}});
    for(const context of [phoneContext,tvContext])await context.route('**/*',route=>{
      const url=new URL(route.request().url());
      if(![config.core,config.tv].includes(url.origin))return route.abort();
      return route.continue();
    });
    phone=await phoneContext.newPage();tv=await tvContext.newPage();
    for(const [name,page] of [['phone',phone],['tv',tv]]){
      page.on('pageerror',error=>errors.push(name+': '+error.message));
      page.on('response',response=>{const url=new URL(response.url());if(url.pathname.startsWith('/api/'))network.push({page:name,path:url.pathname,status:response.status()});});
      page.on('request',request=>{
        if(request.method()!=='POST')return;
        const path=new URL(request.url()).pathname;
        if(name==='phone'&&path==='/api/cast/play')phoneSends.push(request.postDataJSON());
        if(name==='tv'&&/^\/api\/items\/[^/]+\/play$/.test(path))tvPlays.push({path,...request.postDataJSON()});
        if(name==='tv'&&path==='/api/cast/receiver/register')registrations.push(request.postDataJSON());
        if(name==='tv'&&path==='/api/cast/receiver/poll'){
          const body=request.postDataJSON();if(body.ack)acknowledgments.push(body.ack);
        }
      });
    }
    async function signIn(page,url,button,name){
      await page.goto(url);
      await page.locator('#username').fill(name);await page.locator('#password').fill(config.password);
      await page.locator(button).click();await page.locator('#app').waitFor({state:'visible'});
    }
    await tv.addInitScript(receiver=>localStorage.setItem('reel-cast-receiver-fixture-tv',JSON.stringify(receiver)),config.receiver);
    const registered=tv.waitForResponse(r=>r.url().endsWith('/api/cast/receiver/register')&&r.status()===201);
    await signIn(tv,config.tv+'/tv/','#sign-in',config.tvName);
    await registered;
    await signIn(phone,config.core+'/','#login-button',config.name);
    await phone.locator('#reel-launch').waitFor({state:'detached'});
    assert.equal(registrations.length,1);assert.equal(registrations[0].kind,'web');assert.equal(registrations[0].name,'Reel TV browser');
    const identity=await tv.evaluate(()=>JSON.parse(localStorage.getItem(Object.keys(localStorage).find(key=>key.startsWith('reel-cast-receiver-')))));
    async function assertIdlePhone(){
      const state=await phone.locator('#video').evaluate(video=>({paused:video.paused,source:video.getAttribute('src'),time:video.currentTime,playerOpen:document.querySelector('#player').open}));
      assert.deepEqual(state,{paused:true,source:null,time:0,playerOpen:false});
      assert.equal(network.filter(row=>row.page==='phone'&&(/\/stream$|\/play$|\/api\/hls\//.test(row.path))&&row.path!=='/api/cast/play').length,0);
    }
    async function cast(itemId,start,expectedPosition){
      await phone.locator('.collection-grid .card[data-item="'+itemId+'"]').click();
      await phone.locator('.reel-cast-button').click();
      const device=phone.locator('[data-cast-device="'+identity.id+'"]');await device.waitFor();
      assert.match(await device.innerText(),/Reel TV browser/);assert.equal(await device.isDisabled(),false);
      assert.match(await device.innerText(),/Progress saves to the TV/);
      if(start)await phone.locator('[data-cast-position="start"]').click();
      await device.click();await phone.waitForFunction(()=>document.querySelector('#reel-cast-close').textContent==='Done');
      await tv.waitForFunction(start=>{const video=document.querySelector('#video'),elapsed=document.querySelector('#elapsed').textContent.split(':').reduce((n,part)=>n*60+Number(part),0);return video.error || !document.querySelector('#player').hidden&&video.videoWidth>0&&video.currentTime>5&&!video.paused&&elapsed>=start+5;},expectedPosition,{timeout:60000});
      const playback=await tv.locator('#video').evaluate(video=>({time:video.currentTime,width:video.videoWidth,height:video.videoHeight,paused:video.paused,elapsed:document.querySelector('#elapsed').textContent,quality:document.querySelector('#quality').value,error:video.error?.message,source:video.currentSrc}));
      assert.equal(playback.error,undefined);assert.equal(playback.paused,false);assert.ok(playback.time>5);assert.match(playback.source,/^blob:/);
      assert.equal(playback.quality,'auto');assert.equal(playback.width,320);assert.equal(playback.height,180);
      assert.ok(seconds(playback.elapsed)>=expectedPosition+5&&seconds(playback.elapsed)<expectedPosition+20,JSON.stringify(playback));
      assert.deepEqual(phoneSends.at(-1),{deviceId:identity.id,itemId,position:expectedPosition});
      const {audio,client,...tvPlay}=tvPlays.at(-1);assert.match(client,/^screen-/);assert.deepEqual(tvPlay,{path:'/api/items/'+itemId+'/play',position:expectedPosition,quality:'auto'});assert.ok(Number.isInteger(audio),'the TV sends its preferred audio track');
      assert.equal(acknowledgments.length,phoneSends.length);
      assert.ok(network.some(row=>row.page==='tv'&&/\/api\/hls\/[^/]+\/index\.m3u8$/.test(row.path)&&row.status===200));
      assert.ok(network.some(row=>row.page==='tv'&&/\/api\/hls\/[^/]+\/\d+\.ts$/.test(row.path)&&row.status===200));
      await assertIdlePhone();
      await tv.locator('#player-back').click({force:true});await tv.locator('#player').waitFor({state:'hidden'});
      await phone.locator('#reel-cast-close').click();await phone.locator('#close-detail').click();
      console.log('PASS staged TV receiver in Edge/Hls.js:',JSON.stringify({kind:expectedPosition?'movie resume':'episode restart',requested:expectedPosition,elapsed:playback.elapsed,videoTime:Number(playback.time.toFixed(2)),decoded:playback.width+'x'+playback.height}));
    }
    await phone.locator('[data-view="movies"]').click();
    await cast(config.movieId,false,12);
    await phone.locator('[data-view="shows"]').click();await phone.locator('[data-series="Synthetic Show"]').click();
    await cast(config.episodeId,true,0);
    assert.equal(phoneSends.length,2);assert.equal(tvPlays.length,2);assert.equal(new Set(acknowledgments).size,2);
    assert.deepEqual(errors,[]);
    assert.equal(network.filter(row=>row.status>=400&&!(row.path==='/api/me'&&row.status===401)).length,0,JSON.stringify(network.filter(row=>row.status>=400)));
    console.log('PASS authenticated phone selection -> broker delivery/ack -> staged gateway -> TV receiver -> decoded HLS; phone remained idle.');
  }catch(error){
    for(const [name,page] of [['phone',phone],['tv',tv]])if(page){
      console.error(name+' state',await page.evaluate(()=>({title:document.title,authError:document.querySelector('#login-error')?.textContent,castError:document.querySelector('#reel-cast-error')?.textContent,playerMessage:document.querySelector('#player-message')?.textContent,video:document.querySelector('#video')?{time:document.querySelector('#video').currentTime,ready:document.querySelector('#video').readyState,error:document.querySelector('#video').error?.message}:null})).catch(()=>null));
    }
    console.error('Recent HTTP results',network.slice(-18));console.error('Script errors',errors);throw error;
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
