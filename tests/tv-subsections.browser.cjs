// Invoked by tv-subsections.py. Drives the TV page with remote keys only, at both TV sizes.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require(process.argv[2] || 'playwright');
const config = JSON.parse(fs.readFileSync(process.argv[4], 'utf8'));

(async () => {
  const browser = await chromium.launch({headless: true, ...(process.argv[3] ? {executablePath: process.argv[3]} : {}), args: ['--disable-background-networking']});
  try {
    for (const [width, height] of [[1280, 720], [1920, 1080], [960, 540]]) {
      const context = await browser.newContext({viewport: {width, height}});
      const page = await context.newPage(), errors = [], requests = [], failed = [];
      await context.route('**/*', route => new URL(route.request().url()).origin === config.tv ? route.continue() : route.abort());
      page.on('pageerror', error => errors.push(error.message));
      page.on('request', request => { const url = new URL(request.url()); if (/^\/api\/(items|series)$/.test(url.pathname)) requests.push(url.pathname + url.search); });
      // A Connect heartbeat can overlap the explicit logout. Only that request
      // can legitimately lose its session while waiting for a response.
      let signingOut = false, heartbeat;
      const interrupted = new Set();
      page.on('request', request => {
        const path = new URL(request.url()).pathname;
        if (path === '/api/connect/poll') heartbeat = request;
        if (path === '/api/logout') signingOut = true;
        if (signingOut && heartbeat) interrupted.add(heartbeat);
      });
      page.on('response', response => {
        const path = new URL(response.url()).pathname;
        if (response.request() === heartbeat) heartbeat = undefined;
        if (response.status() === 401 && interrupted.has(response.request())) return;
        if (response.status() >= 400) failed.push(path + ' ' + response.status());
      });
      const sizes = () => page.evaluate(() => {
        const tabs = document.querySelector('.subsection-tabs').getBoundingClientRect(), grid = document.querySelector('#main .grid').getBoundingClientRect(), header = document.querySelector('header').getBoundingClientRect(), title = document.querySelector('#main h1').getBoundingClientRect(), card = document.querySelector('#main .card').getBoundingClientRect(), footer = document.querySelector('footer').getBoundingClientRect();
        const buttons = Array.from(document.querySelectorAll('.subsection-tabs button')).map(b => b.getBoundingClientRect());
        return {below: tabs.top >= header.bottom, above: tabs.bottom <= grid.top, beside: tabs.left > title.right, oneRow: new Set(buttons.map(b => Math.round(b.top))).size === 1, gaps: buttons.slice(1).every((b, i) => b.left - buttons[i].right >= 12), visible: buttons.every(b => b.top >= 0 && b.bottom <= innerHeight && b.right <= innerWidth && b.height >= 44), overflow: document.documentElement.scrollWidth <= innerWidth, rowHeight: Math.round(document.querySelector('.heading').getBoundingClientRect().height), copyHeight: Math.round(document.querySelector('.heading > div').getBoundingClientRect().height)};
      });
      const state = () => page.evaluate(() => {
        const e = document.activeElement, data = e.dataset || {};
        return {
          focus: data.subsection !== undefined ? 'tab:' + data.subsection : data.item ? 'card' : data.series !== undefined ? 'show:' + data.series : data.view ? 'nav:' + data.view : e.id || e.className || e.tagName,
          tabs: Array.from(document.querySelectorAll('#main [data-subsection]')).map(b => b.textContent + (b.getAttribute('aria-pressed') === 'true' ? '*' : '')).join(' '),
          heading: (document.querySelector('#main .heading p:not(.eyebrow)') || {}).textContent,
          cards: document.querySelectorAll('#main .card').length,
          empty: (document.querySelector('#main .empty h2') || {}).textContent || '',
        };
      });
      const press = async key => { await page.keyboard.press(key); };
      const settled = () => page.waitForFunction(() => !document.querySelector('#main .loading'));
      const open = async view => { await page.evaluate(v => document.querySelector('nav [data-view="' + v + '"]').focus(), view); await press('Enter'); await settled(); };
      const until = async (key, focus, limit = 12) => { for (let i = 0; i < limit; i++) { if ((await state()).focus === focus) return; await press(key); } assert.equal((await state()).focus, focus, key + ' reaches ' + focus); };

      await page.goto(config.tv + '/tv/');
      await page.locator('#username').fill(config.name); await page.locator('#password').fill(config.password);
      await press('Enter'); await page.locator('#app').waitFor({state: 'visible'}); await settled();
      assert.equal((await state()).tabs, '', 'Home has no subsection row');

      await open('movies');
      let now = await state();
      assert.deepEqual([now.tabs, now.heading, now.cards, now.focus], ['All* Kids Non-kids', '60 titles', 36, 'card']);
      const {rowHeight, copyHeight, ...layout} = await sizes();
      assert.deepEqual(layout, {below: true, above: true, beside: true, oneRow: true, gaps: true, visible: true, overflow: true});
      assert.equal(rowHeight, copyHeight, 'The row sits beside the heading and takes no height from the posters');
      if (config.screenshots) await page.screenshot({path: path.join(config.screenshots, `tv-movies-all-${width}.png`)});

      // Up from every poster of the first row stops on the row; Down returns to the posters.
      const columns = await page.evaluate(() => { const c = Array.from(document.querySelectorAll('#main .card')); return c.filter(x => x.offsetTop === c[0].offsetTop).length; });
      for (let i = 0; i < columns; i++) {
        await page.evaluate(n => document.querySelectorAll('#main .card')[n].focus(), i);
        await press('ArrowUp'); assert.equal((await state()).focus, 'tab:', 'Up from column ' + i);
        await press('ArrowDown'); assert.equal((await state()).focus, 'card', 'Down from the row');
      }
      await page.evaluate(n => document.querySelectorAll('#main .card')[n].focus(), columns);
      await press('ArrowUp'); assert.equal((await state()).focus, 'card', 'Up from the second row stays in the grid');
      for (const start of ['home', 'movies', 'shows', 'books', 'favorites']) {
        await page.evaluate(v => document.querySelector('nav [data-view="' + v + '"]').focus(), start);
        await press('ArrowDown'); assert.equal((await state()).focus, 'tab:', 'Down from ' + start);
      }
      await page.evaluate(() => document.querySelector('#search-open').focus());
      await press('ArrowDown'); assert.equal((await state()).focus, 'tab:', 'Down from Search');

      // Along the row.
      await press('ArrowLeft'); assert.equal((await state()).focus, 'tab:', 'Left stops at All');
      await press('ArrowRight'); await press('ArrowRight'); await press('ArrowRight');
      assert.equal((await state()).focus, 'tab:non-kids', 'Right stops at Non-kids');
      await press('ArrowLeft'); requests.length = 0;
      await press('Enter'); await settled(); now = await state();
      assert.deepEqual([now.tabs, now.heading, now.cards, now.focus], ['All Kids* Non-kids', '40 titles in Kids', 36, 'tab:kids']);
      assert.deepEqual(requests, ['/api/items?limit=36&offset=0&kind=movies&subsection=kids']);
      if (config.screenshots) await page.screenshot({path: path.join(config.screenshots, `tv-movies-kids-${width}.png`)});

      // Load more stays in Kids.
      await page.evaluate(() => document.querySelector('[data-more]').focus()); requests.length = 0;
      await press('Enter'); await page.waitForFunction(() => document.querySelectorAll('#main .card').length === 40);
      assert.deepEqual(requests, ['/api/items?limit=36&offset=36&kind=movies&subsection=kids']);

      // Non-kids, then details and back: still Non-kids, with the remote on a poster.
      await page.evaluate(() => document.querySelector('[data-subsection="kids"]').focus());
      await press('ArrowRight'); await press('Enter'); await settled(); now = await state();
      assert.deepEqual([now.tabs, now.heading, now.cards, now.focus], ['All Kids Non-kids*', '20 titles in Non-kids', 20, 'tab:non-kids']);
      await press('ArrowDown'); await press('Enter'); await page.locator('#overlay').waitFor({state: 'visible'});
      await press('Escape'); now = await state();
      assert.deepEqual([now.tabs, now.focus], ['All Kids Non-kids*', 'card']);

      // A reply that arrives after another choice is dropped, and the remote stays where it is.
      let release; const gate = new Promise(resolve => { release = resolve; });
      await page.route('**/api/items?*subsection=kids*', async route => { await gate; await route.continue(); });
      await page.evaluate(() => document.querySelector('[data-subsection="kids"]').focus());
      await press('Enter'); assert.equal((await state()).tabs, 'All Kids* Non-kids', 'The choice shows while titles load');
      await press('ArrowLeft'); assert.equal((await state()).focus, 'tab:', 'The row still moves while titles load');
      await press('Enter'); await settled(); release(); await page.waitForTimeout(400); now = await state();
      assert.deepEqual([now.tabs, now.heading, now.focus], ['All* Kids Non-kids', '60 titles', 'tab:']);
      await page.unroute('**/api/items?*subsection=kids*');

      // Moving along the row without choosing keeps that place when the titles arrive.
      await page.route('**/api/items?*subsection=kids*', async route => { await new Promise(r => setTimeout(r, 300)); await route.continue(); });
      await press('ArrowRight'); await press('Enter'); await press('ArrowRight'); await settled(); now = await state();
      assert.deepEqual([now.tabs, now.focus], ['All Kids* Non-kids', 'tab:non-kids']);
      await page.unroute('**/api/items?*subsection=kids*');

      // TV shows keep their own choice; a show's episodes have no row; Back keeps the choice.
      await open('shows'); now = await state();
      assert.deepEqual([now.tabs, now.heading, now.cards], ['All* Kids Non-kids', '3 in your collection', 3]);
      await press('ArrowUp'); await press('ArrowRight'); await press('Enter'); await settled(); now = await state();
      assert.deepEqual([now.tabs, now.heading, now.cards, now.focus], ['All Kids* Non-kids', '1 in Kids', 1, 'tab:kids']);
      if (config.screenshots) await page.screenshot({path: path.join(config.screenshots, `tv-shows-kids-${width}.png`)});
      await press('ArrowDown'); assert.equal((await state()).focus, 'show:Forest Friends');
      requests.length = 0; await press('Enter'); await settled(); now = await state();
      assert.deepEqual([now.tabs, now.cards], ['', 2]);
      assert.deepEqual(requests, ['/api/items?limit=36&offset=0&series=Forest+Friends']);
      await press('Escape'); await settled(); now = await state();
      assert.deepEqual([now.tabs, now.cards], ['All Kids* Non-kids', 1]);

      // Movies remembered Kids; a show opened from Home goes back to every show.
      await open('movies'); assert.equal((await state()).tabs, 'All Kids* Non-kids');
      await open('home');
      await page.evaluate(() => document.querySelector('#main [data-series="Harbor Nights"]').focus());
      await press('Enter'); await settled(); await press('Escape'); await settled(); now = await state();
      assert.deepEqual([now.tabs, now.cards], ['All* Kids Non-kids', 3]);

      // Other sections, search and settings have no row.
      for (const view of ['books', 'favorites']) { await open(view); assert.equal((await state()).tabs, '', view); }
      await page.evaluate(() => document.querySelector('#search-open').focus()); await press('Enter');
      await page.locator('#search-query').fill('Movie'); requests.length = 0; await press('Enter'); await settled();
      assert.equal((await state()).tabs, ''); assert.deepEqual(requests, ['/api/items?limit=36&offset=0&search=Movie']);

      // An empty subsection explains itself and leaves the remote on the row.
      await page.route('**/api/items?*subsection=kids*', route => route.fulfill({json: {items: [], offset: 0, total: 0}}));
      await open('movies'); now = await state();
      assert.deepEqual([now.empty, now.focus, now.heading], ['No Kids titles yet.', 'tab:kids', '0 titles in Kids']);
      await page.unroute('**/api/items?*subsection=kids*');
      // A failure can be retried and returns to the same choice.
      await page.route('**/api/items?*subsection=non-kids*', route => route.fulfill({status: 503, json: {error: 'Busy.'}}));
      await press('ArrowRight'); await press('Enter'); await page.locator('#main [data-refresh]').waitFor();
      assert.equal(await page.evaluate(() => document.activeElement.hasAttribute('data-refresh')), true, 'Try again has the remote');
      await page.unroute('**/api/items?*subsection=non-kids*');
      await press('Enter'); await settled(); now = await state();
      assert.deepEqual([now.tabs, now.heading, now.focus], ['All Kids Non-kids*', '20 titles in Non-kids', 'card']);

      // Back from the row goes Home, and a new sign-in starts on All.
      await press('ArrowUp'); assert.equal((await state()).focus, 'tab:non-kids', 'Up returns to the chosen subsection');
      await press('Escape'); await settled(); assert.equal((await state()).tabs, '');
      await page.evaluate(() => document.querySelector('#account').focus()); await press('Enter'); await settled();
      await page.evaluate(() => document.querySelector('[data-signout]').focus()); await press('Enter'); await page.locator('#auth').waitFor({state: 'visible'});
      signingOut = false;
      await page.locator('#username').fill(config.name); await page.locator('#password').fill(config.password);
      await press('Enter'); await page.locator('#app').waitFor({state: 'visible'}); await settled();
      await open('movies'); assert.equal((await state()).tabs, 'All* Kids Non-kids');

      assert.deepEqual(errors, []);
      // Signed-out /api/me, the 503 above, and the page's "stopped" report that follows a sign-out.
      const expected = ['/api/me 401', '/api/items 503', '/api/activity 401'];
      const older = '/api/subsections 404';
      assert.deepEqual(failed.filter(p => !expected.includes(p) && !(p === older && !config.relays)), []);
      assert.equal(failed.filter(p => p === '/api/activity 401').length, 1);
      assert.equal(failed.includes(older), !config.relays);
      console.log(`PASS ${width}x${height}, ${config.relays ? 'new' : 'older'} companion: row, remote focus, filters, paging, shows, search, empty, retry, sign-in`);
      await context.close();
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
