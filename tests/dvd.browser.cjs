const assert = require('node:assert/strict');
// Connect only to a disposable test server containing a playable DVD series.
const base = new URL(process.env.REEL_TEST_DVD_URL);
assert.equal(base.hostname, '127.0.0.1');
assert.match(base.protocol, /^https?:$/);
const series = process.env.REEL_TEST_DVD_SERIES || 'Kite Club';
const username = process.env.REEL_TEST_DVD_USER;
const password = process.env.REEL_TEST_DVD_PASSWORD;
assert.ok(username && password, 'Set the disposable DVD account in the test environment.');
const {chromium} = require(process.argv[2] || 'playwright');

(async () => {
  const browser = await chromium.launch({headless:true, executablePath: process.argv[3], args:['--autoplay-policy=no-user-gesture-required']});
  try {
    for (const width of [1280, 390]) {
      const context = await browser.newContext({viewport:{width,height:900}});
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.goto(base.origin);
      await page.locator('#username').fill(username);
      await page.locator('#password').fill(password);
      await page.locator('#login-button').click();
      await page.locator('#app').waitFor({state:'visible'});
      await page.locator('#reel-launch').waitFor({state:'detached'});
      await page.locator('[data-view="shows"]').click();
      await page.locator('[data-series]').filter({hasText: series}).first().click();
      await page.locator('.collection-grid .card').first().waitFor();
      assert.ok(await page.locator('.collection-grid .card').count() > 0);
      assert.match(await page.locator('.collection-grid .card').first().innerText(), /DVD · Title/);
      await page.locator('.collection-grid .card').first().click();
      await page.locator('#detail-play').waitFor({state:'visible'});
      assert.match(await page.locator('#detail-body').innerText(), /DVD title/);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
      await page.locator('#detail-play').click();
      await page.waitForFunction(() => {
        const video = document.querySelector('#video');
        return video.currentTime > 1 && video.videoWidth > 0 && !video.paused;
      }, null, {timeout:45000});
      if(width===1280){
        await page.locator('#quality').selectOption('original',{force:true});
        await page.waitForFunction(() => document.querySelector('#video').currentTime > 1 && !document.querySelector('#video').paused && document.querySelector('#playback-mode').textContent.includes('Compatible'),null,{timeout:45000});
      }
      await page.locator('#close-player').click({force:true});
      assert.deepEqual(errors, []);
      console.log('PASS',width+'px','DVD catalog, title details, real playback and no script errors');
      await context.close();
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode=1; });
