// Optional rendered smoke test: node tests/catalog-pagination.browser.cjs [playwright module] [browser executable]
// Uses only synthetic API responses and a temporary browser profile.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {chromium}=require(process.argv[2]||'playwright');
const root=path.join(__dirname,'..');
const items=Array.from({length:123},(_,i)=>({id:String(i),title:'Test Movie '+String(i).padStart(3,'0'),kind:'movies',series:'',year:'2000',duration:120,position:0,watched:false,favorite:false,direct:true,subtitles:[],audioTracks:[],subsection:'non-kids',subsection_default:'non-kids'}));
(async()=>{
 const browser=await chromium.launch({headless:true,...(process.argv[3]?{executablePath:process.argv[3]}:{})});
 try{
  for(const width of [1280,390]){
   const context=await browser.newContext({viewport:{width,height:900},isMobile:width===390,hasTouch:width===390});
   const page=await context.newPage(),errors=[],offsets=[];
   const home={counts:{movies:123},resume:[{...items[0],position:33}],recent:items.slice(0,12)};
   page.on('pageerror',error=>errors.push(error.message));
   await page.route('**/*',async route=>{
    const url=new URL(route.request().url());let body;
    if(url.pathname==='/api/status')body={app:'ReelMedia',setupRequired:false};
    else if(url.pathname==='/api/me')body={id:'test',name:'Tester',admin:false};
    else if(url.pathname==='/api/subsections')body=[{id:'kids',name:'Kids'},{id:'non-kids',name:'Non-kids'}];
    else if(url.pathname==='/api/home')body=home;
    else if(url.pathname==='/api/items'){
     const offset=Number(url.searchParams.get('offset'));offsets.push(offset);
     if(url.searchParams.has('series')){
      const season=Number(url.searchParams.get('season'));
      const rows=items.filter(item=>item.kind==='tv'&&(!season||season===item.season));
      body={items:rows,offset,total:rows.length,seasons:[{season:1,gaps:[]},{season:2,gaps:[[2,4]]}]};
     }else body={items:items.slice(offset,offset+48),offset,total:items.length};
    }else if(url.pathname.startsWith('/api/items/'))body=items[Number(url.pathname.split('/')[3])];
    if(body!==undefined)return route.fulfill({json:body});
    const filename=path.join(root,'web',url.pathname==='/'?'index.html':url.pathname.slice(1));
    if(!fs.existsSync(filename))return route.fulfill({status:404,body:''});
    const type=filename.endsWith('.html')?'text/html':filename.endsWith('.js')?'application/javascript':filename.endsWith('.css')?'text/css':'image/svg+xml';
    return route.fulfill({contentType:type,body:fs.readFileSync(filename)});
   });
   await page.goto('http://reel.example.invalid/');
   await page.locator('#app').waitFor({state:'visible'});
   await page.locator('#reel-launch').waitFor({state:'detached'});
   assert.equal(await page.locator('.spotlight .primary').getAttribute('data-play'),'0');
   assert.equal(await page.locator('#home-recent [data-item="0"]').count(),0);
   assert.equal(await page.locator('#home-continue').count(),0);
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
   await page.locator('#home-recent .card').last().focus();
   await page.keyboard.press('ArrowLeft');
   assert.equal(await page.evaluate(()=>document.activeElement.dataset.item),'10');
   const scrolled=await page.locator('#home-recent').evaluate(row=>row.scrollLeft);
   assert.ok(scrolled>0);
   await page.keyboard.press('Enter');
   await page.locator('#detail[open] #detail-play').waitFor();
   await page.keyboard.press('Escape');
   await page.waitForFunction(()=>!document.querySelector('#detail').open&&!collectionLoading);
   assert.equal(await page.evaluate(()=>document.activeElement.dataset.item),'10');
   assert.equal(await page.locator('#home-recent').evaluate(row=>row.scrollLeft),scrolled);
   console.log('PASS '+width+'px: keyboard navigation and closing details retain the focused title and shelf offset');
   await page.setViewportSize({width,height:480});
   home.resume=items.slice(20,31).map(item=>({...item,position:33}));
   await page.evaluate(()=>loadView());
   await page.locator('#home-continue button').last().focus();
   await page.keyboard.press('ArrowLeft');
   await page.keyboard.press('Enter');
   await page.locator('#detail[open] #detail-play').press('Enter');
   await page.waitForFunction(()=>active?.id==='29'&&!pendingPlay);
   await page.locator('#player[open] #close-player').press('Enter');
   home.resume.unshift(...home.resume.splice(9,1));
   await page.locator('#detail[open] #close-detail').press('Enter');
   await page.waitForFunction(()=>!document.querySelector('#detail').open&&!collectionLoading);
   const focusVisible=async selector=>{
    await page.evaluate(()=>new Promise(requestAnimationFrame));
    const focused=await page.evaluate(selector=>{
     const el=document.activeElement,box=el.getBoundingClientRect();
     return {matches:el.matches(selector),keyboard:el.matches(':focus-visible'),
      visible:box.top>=document.querySelector('.topbar').getBoundingClientRect().bottom-1&&
       box.bottom<=innerHeight+1&&box.left>=-1&&box.right<=innerWidth+1};
    },selector);
    assert.deepEqual(focused,{matches:true,keyboard:true,visible:true},selector+' '+JSON.stringify(focused));
   };
   await focusVisible('.spotlight [data-item="29"]');
   await page.locator('.spotlight .primary').focus();
   home.resume.push(home.resume.shift());
   await page.evaluate(()=>loadView());
   await focusVisible('#home-continue [data-item="29"]');
   await page.locator('#search').focus();
   await page.evaluate(()=>loadView());
   assert.equal(await page.evaluate(()=>document.activeElement.id),'search');
   await page.setViewportSize({width,height:900});
   console.log('PASS '+width+'px: the focused title follows playback into the spotlight and back, leaving search alone');
   await page.locator('[data-view="movies"]').click();
   await page.waitForFunction(()=>document.querySelectorAll('.collection-grid .card').length===48&&!collectionLoading);
   await page.locator('[data-more]').click();
   await page.waitForFunction(()=>document.querySelectorAll('.collection-grid .card').length===96&&!collectionLoading);
   for(let i=0;i<3;i++){
    await page.locator('.collection-grid [data-item="60"]').click();
    await page.locator('#detail[open] #close-detail').click();
    await page.waitForFunction(()=>!collectionLoading);
    assert.equal(await page.locator('.collection-grid .card').count(),96);
   }
   await page.locator('[data-more]').click();
   await page.waitForFunction(()=>document.querySelectorAll('.collection-grid .card').length===123&&!collectionLoading);
   const ids=await page.locator('.collection-grid .card').evaluateAll(nodes=>nodes.map(n=>n.dataset.item));
   assert.equal(new Set(ids).size,123);assert.equal(await page.locator('[data-more]').count(),0);
   assert.deepEqual(offsets,[0,48,0,48,0,48,0,48,96]);assert.deepEqual(errors,[]);
   console.log('PASS '+width+'px: actual browser loads all 123 titles once, survives three detail closes, and stops paging; no script errors');
   const filtered=page.waitForRequest(req=>req.url().includes('minutesLeft=60'));
   await page.selectOption('#evening','60');await filtered;
   await page.waitForFunction(()=>!collectionLoading);
   for(let id=0;id<6;id++){
    await page.locator('.collection-grid [data-item="'+id+'"]').click();
    await page.getByRole('button',{name:'Add to queue'}).click();
    await page.locator('#close-detail').click();
    await page.waitForFunction(()=>!collectionLoading);
   }
   assert.equal(await page.evaluate(()=>window.ReelSession.next('1')),null,'Add alone leaves automatic playback unchanged');
   await page.locator('#open-queue').click();
   assert.equal(await page.locator('#library-tools-body section').count(),5);
   await page.getByRole('button',{name:'Remove',exact:true}).first().click();
   assert.equal(await page.locator('#library-tools-body section').count(),4);
   await page.route('**/api/items/1',route=>route.fulfill({status:503,json:{error:'Try again'}}),{times:1});
   await page.getByRole('button',{name:'Play queue'}).click();
   await page.getByRole('button',{name:'Retry playback'}).click({timeout:5000});
   await page.waitForFunction(()=>active?.id==='1'&&nextItem?.id==='2',null,{timeout:5000});
   assert.equal(await page.evaluate(()=>window.ReelSession.next('4').item),null);
   await page.evaluate(()=>closePlayer(false));
   Object.assign(items[6],{kind:'tv',series:'Example',season:1,episode:1});
   Object.assign(items[7],{kind:'tv',series:'Example',season:2,episode:1});
   await page.evaluate(()=>navigate('shows','Example'));
   await page.selectOption('#season-choice','2');
   await page.waitForFunction(()=>!collectionLoading&&document.querySelectorAll('.collection-grid .card').length===1);
   await page.getByText(/Possible gaps.*E2–4/).waitFor();
   await page.locator('.collection-grid .card').click();
   await page.locator('#detail-play').waitFor();await page.locator('#close-detail').click();
   await page.waitForFunction(()=>!collectionLoading&&document.activeElement.dataset.item==='7');
   assert.equal(await page.inputValue('#season-choice'),'2');
   Object.assign(items[8],{kind:'audiobooks',book:'Example',chapters:[],laterSeconds:180,mime:'audio/mpeg'});
   await page.evaluate(()=>window.ReelBooks.open('8',0));
   await page.selectOption('#book-speed','2');
   assert.equal(await page.textContent('#book-left'),'2:30 left in book');
   await page.evaluate(()=>window.ReelBooks.close(false));
   for(const n of [6,7,8])Object.assign(items[n],{kind:'movies',series:''});
   await page.evaluate(()=>showAuth());
   assert.equal(await page.locator('#open-queue').isVisible(),false);
   assert.equal(await page.evaluate(()=>window.ReelSession.next('1')),null);
   assert.deepEqual(errors,[]);
   console.log('PASS '+width+'px: evening, five-title queue, season gaps and focus, listening time and sign-out');
   await context.close();
  }
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
