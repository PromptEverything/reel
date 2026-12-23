const assert=require('node:assert/strict');
const {chromium}=require(process.env.REEL_TEST_PLAYWRIGHT);
(async()=>{
  const [core,companion]=process.argv.slice(2);
  const browser=await chromium.launch({headless:true,executablePath:process.env.REEL_CHROMIUM||undefined,args:['--autoplay-policy=no-user-gesture-required']});
  const errors=[];
  try {
    async function device(url,options){
      const context=await browser.newContext(options);
      await context.addCookies([{name:'reel_session',value:'viewer',url:new URL(url).origin}]);
      const page=await context.newPage();page.setDefaultTimeout(12000);
      page.on('console',m=>{if(m.type()==='error')console.error(m.text());});
      page.on('response',r=>{if(r.status()>=400)console.error(r.status(),new URL(r.url()).pathname);});
      page.on('pageerror',e=>errors.push(String(e)));
      await page.goto(url);try{await page.locator('#app').waitFor({state:'visible'});}catch(e){console.error('Boot failed',url,errors,await page.locator('#login-error').textContent());throw e;}return page;
    }
    const tv=await device(companion+'/tv/',{viewport:{width:1280,height:720}});
    const phone=await device(core,{viewport:{width:390,height:844},isMobile:true,hasTouch:true,userAgent:'Android ReelOffline/1'});
    await phone.getByRole('button',{name:'Search dialogue'}).click();
    await phone.getByRole('searchbox',{name:'Quote'}).fill('silver compass');
    await phone.locator('#library-tools form button').click();
    await phone.locator('#library-tools-body button').filter({hasText:'silver compass'}).first().click();
    await phone.waitForFunction(()=>document.querySelector('#video').currentTime>=1.9);
    assert.ok(await phone.locator('#video').evaluate(v=>v.currentTime<6.9),'start five seconds before the 7s line');
    await phone.waitForFunction(()=>document.querySelector('#video').currentTime>=7);
    await phone.getByRole('button',{name:'Skip intro'}).click();
    await phone.waitForFunction(()=>document.querySelector('#video').currentTime>23);
    await phone.locator('#seek').evaluate(s=>{s.value='500';s.dispatchEvent(new Event('input',{bubbles:true}));});
    await phone.waitForFunction(()=>document.querySelector('#seek-frame').naturalWidth>=160);
    await phone.locator('#player-connect').click();
    await phone.getByRole('button',{name:'Move to TV browser'}).click();
    try{await tv.waitForFunction(()=>!document.querySelector('#video').paused&&document.querySelector('#video').readyState>=2,{},{timeout:25000});}catch(e){console.error('TV playback state',await tv.evaluate(()=>[document.querySelector('#player').hidden,document.querySelector('#player-message').textContent,document.querySelector('#video').readyState,document.querySelector('#video').currentSrc]),errors);throw e;}
    await phone.waitForFunction(()=>!document.querySelector('#player').open);
    const remote=phone.locator('#library-tools-body section').filter({has:phone.getByRole('heading',{name:'TV browser',exact:true})});
    await remote.getByRole('button',{name:'Pause',exact:true}).click();
    await tv.waitForFunction(()=>document.querySelector('#video').paused);
    await remote.getByRole('button',{name:'Play',exact:true}).waitFor();
    await remote.getByRole('button',{name:'Continue here'}).click();
    await phone.waitForFunction(()=>document.querySelector('#player').open && document.querySelector('#video').paused && document.querySelector('#video').readyState>=2);
    await tv.waitForFunction(()=>document.querySelector('#player').hidden);
    await phone.locator('#player-connect').click();
    const local=phone.locator('#library-tools-body section').filter({has:phone.getByRole('heading',{name:/this screen/})});
    await local.getByRole('button',{name:'Play',exact:true}).click();
    await phone.waitForFunction(()=>!document.querySelector('#video').paused);
    await local.getByRole('button',{name:'Watch together on TV browser'}).click();
    await tv.waitForFunction(()=>!document.querySelector('#video').paused&&document.querySelector('#video').readyState>=2,{},{timeout:30000});
    const until=Date.now()+35000;let drift=Infinity;
    while(Date.now()<until){
      const a=await phone.locator('#elapsed').textContent(),b=await tv.locator('#elapsed').textContent();
      const secs=t=>t.split(':').reduce((acc,v)=>acc*60+Number(v),0);
      drift=Math.abs(secs(a)-secs(b));if(drift<=2)break;
      await new Promise(resolve=>setTimeout(resolve,500));
    }
    assert.ok(drift<=2,'Watch-together drift was '+drift+' seconds');
    await local.getByRole('button',{name:'Pause',exact:true}).click();
    await tv.waitForFunction(()=>document.querySelector('#video').paused);
    await phone.locator('#tools-close').click();
    await phone.locator('#close-player').click();
    await phone.getByRole('button',{name:'Download to phone'}).waitFor();
    await phone.locator('#close-detail').click();
    await phone.getByRole('button',{name:'Search dialogue'}).click();
    assert.equal(await phone.getByRole('searchbox',{name:'Quote'}).inputValue(),'silver compass');
    await phone.locator('#tools-close').click();
    await phone.locator('[data-view="shows"]').click();
    await phone.locator('#main [data-series]').first().click();
    const episodes=phone.locator('.collection-grid [data-item]');
    await episodes.first().waitFor();
    const order=await episodes.evaluateAll(nodes=>nodes.map(el=>el.dataset.item).reverse());
    assert.equal(order.length,2);
    for(const id of order){
      await phone.locator('[data-item="'+id+'"]').click();
      await phone.getByRole('button',{name:'Add to queue'}).click();
      await phone.locator('#close-detail').click();
      await phone.waitForFunction(()=>!collectionLoading);
    }
    await phone.locator('#open-queue').click();
    await phone.getByRole('button',{name:'Play queue'}).click();
    const playing=id=>phone.waitForFunction(id=>active?.id===id&&!pendingPlay&&!document.querySelector('#video').paused,id);
    await playing(order[0]);
    await phone.waitForFunction(()=>nextItem?.series===active.series);
    await phone.evaluate(()=>seek(active.markers.credits[0]+0.25));
    await playing(order[1]);
    await phone.locator('#next-episode').click();
    await phone.waitForFunction(()=>document.querySelector('#player-message').textContent.includes('No other media'));
    assert.equal(await phone.evaluate(()=>active.id),order[1]);
    console.log('PASS two real videos in reverse order, stop at queue end');
    assert.deepEqual(errors,[]);
    console.log('Mobile and TV browser: quote-to-play, skip intro, seek preview, move, remote pause, continue here, watch-together drift and pause, and Android download entry passed.');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
