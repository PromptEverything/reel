// Run with node tests/viewer-account.browser.cjs [Playwright module] [browser] [Python].
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const path = require('node:path');
const { createInterface } = require('node:readline');
const { chromium } = require(process.argv[2] || 'playwright');

const fixture = `
import pathlib, sys, tempfile, threading
sys.path.insert(0, str(pathlib.Path.cwd()))
from server import Reel, Server
with tempfile.TemporaryDirectory(prefix='reel-viewer-') as folder:
    app = Reel(pathlib.Path(folder))
    with Server(('127.0.0.1', 0), app) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f'http://127.0.0.1:{server.server_port}/?setup={app.setup_key}', flush=True)
        sys.stdin.readline()
        server.shutdown()
    app.close()
`;

async function main() {
    const server = spawn(process.argv[4] || 'python', ['-c', fixture], {
        cwd: path.resolve(__dirname, '..'), stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true
    });
    const finished = once(server, 'close');
    const lines = createInterface({ input: server.stdout });
    let browser;
    try {
        const { value: setupUrl } = await lines[Symbol.asyncIterator]().next();
        assert.ok(setupUrl, 'Disposable server failed to start');
        browser = await chromium.launch({ executablePath: process.argv[3], headless: true });
        const admin = await browser.newPage({ viewport: { width: 390, height: 844 }, hasTouch: true });
        admin.setDefaultTimeout(5000);
        await admin.goto(setupUrl);
        await admin.locator('#username').fill('test-admin');
        await admin.locator('#password').fill('Disposable admin password');
        await admin.locator('#login-button').click();
        await admin.locator('#settings-button').click();
        const form = admin.locator('#user-form');
        const submit = form.getByRole('button', { name: 'Create viewer account' });
        const username = form.locator('[name=name]');
        const password = form.locator('[name=password]');
        const viewerName = 'Test Viewer';
        const viewerPassword = 'Disposable viewer password';
        await username.fill(viewerName);
        await password.fill(viewerPassword);
        const created = admin.waitForResponse(r => r.url().endsWith('/api/admin/users') && r.request().method() === 'POST');
        await submit.tap();
        assert.equal((await created).status(), 201);
        await form.getByRole('status').getByText(/created/i).waitFor();
        assert.equal(await username.inputValue(), '');
        assert.equal(await password.inputValue(), '');
        await admin.locator('#main .status-line b').getByText(viewerName, { exact: true }).waitFor();

        await username.fill(viewerName);
        await password.fill('short');
        await submit.tap();
        await form.getByRole('status').getByText(/12/).waitFor();
        await password.fill(viewerPassword);
        await submit.tap();
        await form.getByRole('status').getByText(/already exists/i).waitFor();
        assert.equal(await username.inputValue(), viewerName);
        assert.equal(await password.inputValue(), viewerPassword);

        const viewer = await browser.newPage();
        await viewer.goto(new URL('/', setupUrl).href);
        await viewer.locator('#username').fill(viewerName);
        await viewer.locator('#password').fill(viewerPassword);
        await viewer.locator('#login-button').click();
        await viewer.locator('#settings-button').waitFor();
        const account = await (await viewer.request.get(new URL('/api/me', setupUrl).href)).json();
        assert.equal(account.name, viewerName);
        assert.equal(account.admin, false);
        console.log('PASS viewer creation, confirmation, list refresh, password validation, duplicate feedback and independent viewer sign-in');

        const adminAccount = await (await admin.request.get(new URL('/api/me', setupUrl).href)).json();
        const resetUrl = new URL('/api/admin/users/' + account.id + '/password', setupUrl).href;
        const newPassword = 'Chosen new viewer password';
        const postOptions = csrf => ({ data: { password: newPassword }, headers: { 'X-Reel-Request': '1', 'X-Reel-CSRF': csrf } });
        assert.equal((await viewer.request.post(resetUrl, postOptions(account.csrf))).status(), 403);
        assert.equal((await admin.request.post(resetUrl, postOptions(''))).status(), 403);
        const adminResetUrl = new URL('/api/admin/users/' + adminAccount.id + '/password', setupUrl).href;
        assert.equal((await admin.request.post(adminResetUrl, postOptions(adminAccount.csrf))).status(), 400);

        const row = admin.locator('.household-viewer').filter({ hasText: viewerName });
        const reset = row.getByRole('button', { name: 'Reset password' });
        await reset.tap();
        const field = row.getByLabel('New password for ' + viewerName);
        await field.fill('short');
        await row.getByRole('button', { name: 'Save password' }).tap();
        assert.equal(await field.evaluate(el => el.validity.tooShort), true);
        await field.fill(newPassword);
        await row.getByRole('button', { name: 'Save password' }).tap();
        await row.getByRole('status').getByText(/password saved/i).waitFor();
        assert.equal(await reset.getAttribute('aria-expanded'), 'false');
        assert.equal((await viewer.request.get(new URL('/api/me', setupUrl).href)).status(), 401);
        assert.equal((await admin.request.get(new URL('/api/me', setupUrl).href)).status(), 200);
        await viewer.reload();
        await viewer.locator('#username').fill(viewerName);
        await viewer.locator('#password').fill(viewerPassword);
        await viewer.locator('#login-button').click();
        await viewer.locator('#login-error').getByText(/incorrect/i).waitFor();
        await viewer.locator('#password').fill(newPassword);
        await viewer.locator('#login-button').click();
        await viewer.locator('#settings-button').click();
        const after = await (await viewer.request.get(new URL('/api/me', setupUrl).href)).json();
        assert.equal(after.id, account.id);
        assert.equal(after.admin, false);
        assert.equal(await viewer.locator('[data-open-reset]').count(), 0);
        const ownForm = viewer.locator('#password-form');
        await ownForm.getByLabel('Current password').fill(newPassword);
        await ownForm.getByLabel('New password').fill(viewerPassword);
        await ownForm.getByRole('button').click();
        await viewer.locator('#login-button').waitFor();
        console.log('PASS chosen viewer password, role and request checks, session revocation, sign-in and own password change');
    } finally {
        server.stdin.end();
        if (browser) await browser.close();
        assert.equal((await finished)[0], 0);
    }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
