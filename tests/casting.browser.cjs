// Render the actual phone preview and TV picker with synthetic media and receivers.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require(process.argv[2] || 'playwright');
const root = path.join(__dirname, '..');
const movie = {id:'a'.repeat(32),title:'Test Movie',kind:'movies',series:'',year:'2000',duration:7200,position:900,watched:false,favorite:false,direct:true,subtitles:[],audioTracks:[],subsection:'non-kids',subsection_default:'non-kids'};
(async () => {
  const browser = await chromium.launch({headless:true, ...(process.argv[3] ? {executablePath:process.argv[3]} : {})});
  try {
    for (const width of [1280,390,320]) {
      const context = await browser.newContext({viewport:{width,height:844},isMobile:width<600,hasTouch:width<600});
      const page = await context.newPage(), errors = [], sends = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.route('**/*', async route => {
        const url = new URL(route.request().url()); let body;
        if (url.pathname === '/api/status') body={app:'ReelMedia',setupRequired:false};
        else if (url.pathname === '/api/me') body={id:'test',name:'Tester',admin:false,csrf:'fixture'};
        else if (url.pathname === '/api/subsections') body=[{id:'kids',name:'Kids'},{id:'non-kids',name:'Non-kids'}];
        else if (url.pathname === '/api/home') body={counts:{movies:1},resume:[movie],recent:[movie]};
        else if (url.pathname === '/api/items') body={items:[movie],offset:0,total:1};
        else if (url.pathname === '/api/items/'+movie.id) body=movie;
        else if (url.pathname === '/api/cast/devices') body={devices:[{id:'roku',name:'Roku TV',kind:'roku',available:true,detail:'Reel is open and ready'},{id:'lg',name:'LG TV',kind:'lg',available:false,detail:'Open Reel on this TV, then refresh.'}]};
        else if (url.pathname === '/api/cast/play') { sends.push(route.request().postDataJSON()); body={ok:true,message:'Sent to Roku TV.'}; }
        if (body !== undefined) return route.fulfill({json:body});
        const file = path.join(root,'web',url.pathname==='/'?'index.html':url.pathname.slice(1));
        if (!fs.existsSync(file)) return route.fulfill({status:404,body:''});
        return route.fulfill({contentType:file.endsWith('.html')?'text/html':file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'image/svg+xml',body:fs.readFileSync(file)});
      });
      await page.goto('http://reel.example.invalid/');
      await page.locator('#app').waitFor({state:'visible'});
      await page.locator('#reel-launch').waitFor({state:'detached'});
      await page.locator('[data-view="movies"]').click();
      await page.locator('.collection-grid .card').click();
      await page.locator('#detail .reel-cast-button').click();
      await page.locator('[data-cast-device="roku"]').waitFor();
      assert.equal(await page.locator('[data-cast-device="lg"]').isDisabled(),true);
      assert.match(await page.locator('#reel-cast-position').innerText(),/15:00/);
      const bounds = await page.locator('#reel-cast-picker').evaluate(node => ({scroll:node.scrollWidth,client:node.clientWidth,left:node.getBoundingClientRect().left,right:node.getBoundingClientRect().right}));
      assert.ok(bounds.scroll<=bounds.client+1 && bounds.left>=0 && bounds.right<=width,JSON.stringify(bounds));
      if (width===390) await page.screenshot({path:path.join(root,'diagnostics/casting-phone.png')});
      await page.locator('[data-cast-position="start"]').click();
      await page.locator('[data-cast-device="roku"]').click();
      await page.waitForFunction(()=>document.querySelector('#reel-cast-close').textContent==='Done');
      assert.deepEqual(sends,[{deviceId:'roku',itemId:movie.id,position:0}]);
      assert.equal(await page.locator('#player').evaluate(node=>node.open),false);
      await page.locator('#reel-cast-close').click();
      assert.equal(await page.locator('#detail').evaluate(node=>node.open),true);
      assert.deepEqual(errors,[]);
      console.log(`PASS ${width}px: preview, two TV states, resume/restart, exact send, no phone playback, no horizontal overflow or script errors`);
      await context.close();
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error);process.exitCode=1; });
