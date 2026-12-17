import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { readFileSync, readdirSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createStaticServer } from '../server.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..');

async function withServer(fn) {
  const server = createStaticServer();
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port;
  const base = `http://127.0.0.1:${port}`;
  try {
    await fn(base);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}

test('static server redirects root and serves the native app assets', async () => {
  await withServer(async (base) => {
    const root = await fetch(`${base}/`, { redirect: 'manual' });
    assert.equal(root.status, 302);
    assert.equal(root.headers.get('location'), '/app/index.html');

    const index = await fetch(`${base}/app/index.html`);
    assert.equal(index.status, 200);
    assert.match(index.headers.get('content-type'), /text\/html/);
    const html = await index.text();
    assert.match(html, /id="view-chat"/);
    assert.match(html, /id="view-build"/);
    assert.match(html, /id="view-compute"/);
    assert.match(html, /id="view-status"/);
    assert.match(html, /sandbox="allow-scripts allow-forms allow-popups"/);
    assert.match(html, /type="module" src="\.\/app\.js"/);

    const js = await fetch(`${base}/app/app.js`);
    assert.equal(js.status, 200);
    assert.match(js.headers.get('content-type'), /javascript/);
    assert.match(await js.text(), /requestChatCompletion/);

    const core = await fetch(`${base}/app/core.mjs`);
    assert.equal(core.status, 200);
    assert.match(core.headers.get('content-type'), /javascript/);
    assert.match(await core.text(), /buildComputeGoodUrl/);

    const css = await fetch(`${base}/app/styles.css`);
    assert.equal(css.status, 200);
    assert.match(css.headers.get('content-type'), /text\/css/);
    const styles = await css.text();
    assert.match(styles, /#262626/);
    assert.match(styles, /#57575c/);

    const health = await fetch(`${base}/healthz`);
    assert.equal(health.status, 200);
    const healthJson = await health.json();
    assert.equal(healthJson.ok, true);
  });
});

test('static server blocks traversal, missing files and non-GET methods', async () => {
  await withServer(async (base) => {
    const missing = await fetch(`${base}/app/nope.js`);
    assert.equal(missing.status, 404);
    const outside = await fetch(`${base}/app/%2e%2e/package.json`);
    assert.ok([403, 404].includes(outside.status));
    const post = await fetch(`${base}/app/index.html`, { method: 'POST' });
    assert.equal(post.status, 405);
    const head = await fetch(`${base}/app/styles.css`, { method: 'HEAD' });
    assert.equal(head.status, 200);
  });
});

test('package.json declares electron and electron-builder targets for mac, win and linux', () => {
  const pkg = JSON.parse(readFileSync(path.join(ROOT, 'package.json'), 'utf8'));
  assert.match(pkg.main, /main\.js/);
  assert.ok(pkg.devDependencies.electron);
  assert.ok(pkg.devDependencies['electron-builder']);
  assert.equal(pkg.scripts.start, 'electron .');
  assert.ok(pkg.build.mac.target.some((t) => t.target === 'dmg' && t.arch.includes('arm64') && t.arch.includes('x64')));
  assert.ok(pkg.build.win.target.some((t) => t.target === 'nsis' && t.arch.includes('arm64') && t.arch.includes('x64')));
  assert.ok(pkg.build.linux.target.some((t) => t.target === 'AppImage' && t.arch.includes('arm64') && t.arch.includes('x64')));
  assert.equal(pkg.build.asar, false);
  assert.ok(pkg.build.files.includes('server.mjs'));
  assert.ok(pkg.build.files.includes('app/**/*'));
});

test('all JavaScript files pass node --check', () => {
  const files = [
    'main.js',
    'preload.js',
    'server.mjs',
    'app/core.mjs',
    'app/app.js',
    'tests/core.test.mjs',
    'tests/server.test.mjs',
    'tests/live_probe.mjs',
  ];
  for (const rel of files) {
    const full = path.join(ROOT, rel);
    const res = spawnSync(process.execPath, ['--check', full], { encoding: 'utf8' });
    assert.equal(res.status, 0, `${rel} failed node --check: ${res.stderr}`);
  }
});

test('UI copy and code avoid em and en dashes', () => {
  const files = ['app/index.html', 'app/app.js', 'app/styles.css', 'app/core.mjs', 'main.js', 'preload.js', 'server.mjs', 'package.json'];
  for (const rel of files) {
    const text = readFileSync(path.join(ROOT, rel), 'utf8');
    assert.equal(/[\u2013\u2014]/.test(text), false, `${rel} contains an em or en dash`);
  }
});

test('app files exist and no interception code or forbidden paths are present', () => {
  const appFiles = readdirSync(path.join(ROOT, 'app')).sort();
  assert.deepEqual(appFiles, ['app.js', 'core.mjs', 'index.html', 'styles.css']);
  const all = ['main.js', 'preload.js', 'server.mjs', 'app/app.js', 'app/core.mjs', 'app/index.html']
    .map((f) => readFileSync(path.join(ROOT, f), 'utf8'))
    .join('\n');
  assert.equal(all.includes('.grokbot'), false);
  assert.equal(all.includes('/Applications'), false);
  assert.equal(/mitm|intercept|hijack/i.test(all), false);
});
