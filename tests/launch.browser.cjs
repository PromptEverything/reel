// Measure signed-in launch against the real HTTP service, including asset transfers.
// node tests/launch.browser.cjs [Playwright module] [Chromium executable] [Python] [--benchmark source-directory]
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {createInterface} = require('node:readline');
const {chromium} = require(process.argv[2] || 'playwright');

// Home promotes its newest series to the spotlight. Older benchmark builds
// put all twelve series on the shelf. Each series must appear exactly once.
async function checkHome(page) {
  const titles = await page.locator('.spotlight [data-series], #home-recent .card[data-series]')
    .evaluateAll(buttons => buttons.map(button => button.dataset.series));
  assert.equal(titles.length, 12);
  assert.equal(new Set(titles).size, 12);
}

const fixture = String.raw`
import pathlib, sys, tempfile, threading, time
sys.path.insert(0, str(pathlib.Path.cwd()))
from server import Reel, Server, digest
with tempfile.TemporaryDirectory() as folder:
    app = Reel(folder)
    with app.db:
        app.db.execute("INSERT INTO users VALUES ('viewer','Viewer','-',0)")
        app.db.execute("INSERT INTO sessions VALUES (?,'viewer','test',?)", (digest('launch'), time.time()+300))
        app.db.execute("INSERT INTO libraries(id,name,path,kind) VALUES (1,'Shows','fixture','tv')")
        app.db.executemany("""INSERT INTO items(id,library_id,path,title,series,season,episode,added,duration)
            VALUES (?,1,?,'Pilot',?,1,?,?,1200)""",
            [(f'{n:032x}',str(n),'Show '+str(n//100),n%100+1,n) for n in range(1200)])
    with Server(('127.0.0.1', 0), app) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f'http://127.0.0.1:{server.server_port}', flush=True)
        sys.stdin.readline()
        server.shutdown()
    app.close()
`;

async function main() {
  const benchmark = process.argv[5] === '--benchmark';
  const cwd = benchmark ? process.argv[6] : require('node:path').join(__dirname, '..');
  assert.ok(cwd, 'Provide the Reel source directory to benchmark');
  const server = spawn(process.argv[4] || 'python', ['-c', fixture],
    {cwd, stdio:['pipe','pipe','inherit']});
  const lines = createInterface({input:server.stdout});
  let browser;
  try {
    const [url] = await once(lines, 'line');
    browser = await chromium.launch({headless:true, executablePath:process.argv[3]});
    const samples = [];
    const widths = [1280, 390];
    for (const width of benchmark ? [...widths, ...widths, ...widths] : widths) {
      const context = await browser.newContext({viewport:{width,height:850}, isMobile:width===390, hasTouch:width===390});
      await context.addCookies([{url, name:'reel_session',value:'launch'}]);
      const page = await context.newPage(), errors = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.addInitScript(() => {
        window.addEventListener('reel:ready', () => { window.readyAt = performance.now(); });
        new MutationObserver(() => {
          if (window.readyAt && !window.usableAt && !document.querySelector('#reel-launch:not(.is-leaving)')) {
            window.usableAt = performance.now();
          }
        }).observe(document,{subtree:true,childList:true,attributes:true});
      });
      for (let run = 0; run < 4; run++) {
        await page.goto(url);
        await page.waitForFunction(() => window.ReelLaunchReady, null, {timeout:5000});
        const sample = await page.evaluate(() => ({
          usable: Math.round(window.usableAt),
          blocked: Math.round(window.usableAt-window.readyAt),
          bytes: performance.getEntriesByType('resource').reduce((n,r)=>n+(r.transferSize ? r.encodedBodySize : 0),0),
          bootRequests: performance.getEntriesByType('resource').filter(r =>
            ['/api/status','/api/me','/api/subsections','/api/home'].includes(new URL(r.name).pathname)).length
        }));
        await checkHome(page);
        await page.locator('[data-browse="shows"]').click();
        await page.locator('.series-card').first().waitFor({timeout:3000});
        assert.deepEqual(errors, []);
        console.log(width,run ? 'warm' : 'cold',sample);
        samples.push(sample);
      }
      await context.close();
    }
    // Old releases can run the same timing and navigation checks without
    // depending on new endpoints, the HLS loader or the new request budget.
    if (benchmark) return;
    const page = await browser.newPage();
    await page.context().addCookies([{url,name:'reel_session',value:'launch'}]);
    await page.route('**/api/me?home=1', route=>route.fulfill({status:409,json:{error:'Library changed'}}));
    await page.goto(url);
    await page.waitForFunction(()=>window.ReelAppReady,null,{timeout:5000});
    await checkHome(page);
    await page.unroute('**/api/me?home=1');
    // Browsing and direct playback do not require the streaming engine.
    assert.equal(await page.evaluate(()=>typeof window.Hls),'undefined');
    let loads=0;
    await page.route('**/vendor/hls.min.js*', route=>++loads===1 ? route.abort() : route.continue());
    await page.route('**/api/items/test/play', route=>route.fulfill({json:{id:'stream'}}));
    const prepare = () => api('/api/items/test/play','POST',{});
    assert.equal((await page.evaluate(prepare)).id,'stream','Native HLS must still be available on script failure');
    assert.equal(loads,1);
    await Promise.all([page.evaluate(prepare),page.evaluate(prepare)]);
    assert.equal(loads,2,'Concurrent playback requests share a single retry');
    assert.equal(await page.evaluate(()=>typeof window.Hls?.isSupported),'function');
    // A cached session can finish rendering before the pairing script arrives.
    let resume;
    const gate = new Promise(resolve=>{resume=resolve;});
    await page.route('**/household.js*', async route=>{await gate; await route.continue();});
    await page.goto(url+'/?test=pair#pair=ABCDEF12',{waitUntil:'commit'});
    await page.waitForFunction(()=>window.ReelAppReady,null,{timeout:5000});
    resume();
    await page.waitForLoadState('load');
    assert.equal(await page.locator('.household-dialog[open] input').inputValue({timeout:3000}),'ABCDEF12');
    // Detect an intentional splash delay, independent of machine or network speed.
    assert.ok(samples.every(s => s.blocked < 300), 'Splash blocks the ready library');
    assert.ok(samples.every(s => s.bootRequests <= 2), 'Signed-in startup needs extra network trips');
  } finally {
    server.stdin.end();
    if (browser) await browser.close();
  }
}
main().catch(error => { console.error(error); process.exitCode=1; });
