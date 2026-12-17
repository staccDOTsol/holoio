'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {
  DEFAULT_TARGET_URL,
  SURFACE_ID,
  SURFACE_ROUTES,
  normalizeTargetUrl,
  isVendorHost,
  loadSurface,
  resolveConfig,
  offlineFile,
} = require('../lib/shell-config');

const ROOT = path.join(__dirname, '..');

test('default surface points at aichat.fyi as-is with build routes', () => {
  assert.equal(DEFAULT_TARGET_URL, 'https://aichat.fyi');
  assert.equal(SURFACE_ID, 'grokbot-desktop-alt');
  assert.equal(SURFACE_ROUTES.index, 'https://aichat.fyi/');
  assert.equal(SURFACE_ROUTES.build, 'https://aichat.fyi/build');
  assert.equal(SURFACE_ROUTES.buildRun, 'https://aichat.fyi/api/build/run');
  assert.equal(SURFACE_ROUTES.buildCairn, 'https://aichat.fyi/api/build/cairn');
  const surface = loadSurface();
  assert.equal(surface.targetUrl, 'https://aichat.fyi');
  assert.equal(surface.surface, 'grokbot-desktop-alt');
  assert.equal(surface.routes.build, 'https://aichat.fyi/build');
});

test('surface.json on disk matches the shell defaults', () => {
  const raw = JSON.parse(fs.readFileSync(path.join(ROOT, 'surface.json'), 'utf8'));
  assert.equal(raw.targetUrl, 'https://aichat.fyi');
  assert.equal(raw.surface, 'grokbot-desktop-alt');
  assert.equal(raw.routes.buildRun, 'https://aichat.fyi/api/build/run');
  assert.equal(raw.routes.buildCairn, 'https://aichat.fyi/api/build/cairn');
});

test('normalizeTargetUrl accepts https and localhost dev, rejects unsafe schemes and credentials', () => {
  assert.equal(normalizeTargetUrl('https://aichat.fyi'), 'https://aichat.fyi');
  assert.equal(normalizeTargetUrl('https://aichat.fyi/'), 'https://aichat.fyi');
  assert.equal(normalizeTargetUrl('http://localhost:4173'), 'http://localhost:4173/');
  for (const bad of ['', 'javascript:alert(1)', 'file:///etc/passwd', 'http://aichat.fyi', 'https://user:pass@aichat.fyi']) {
    assert.throws(() => normalizeTargetUrl(bad), /target URL|invalid/);
  }
});

test('resolves env override and refuses official vendor hosts', () => {
  const cfg = resolveConfig({ env: { GROKBOT_ALT_URL: 'http://localhost:4173' } });
  assert.equal(cfg.targetUrl, 'http://localhost:4173/');
  assert.equal(cfg.source, 'env');
  assert.equal(cfg.routes.build, 'https://aichat.fyi/build');
  assert.equal(isVendorHost('https://api.x.ai/v1'), true);
  assert.equal(isVendorHost('https://api2.cursor.sh'), true);
  assert.equal(isVendorHost('https://aichat.fyi'), false);
  assert.throws(() => resolveConfig({ env: { GROKBOT_ALT_URL: 'https://api.x.ai' } }), /vendor host/);
});

test('offline fallback file exists and is self-contained', () => {
  const file = offlineFile();
  assert.equal(fs.existsSync(file), true);
  const html = fs.readFileSync(file, 'utf8');
  assert.match(html, /offline fallback/i);
  assert.match(html, /grokbotAlt\.retry/);
  assert.match(html, /Content-Security-Policy/);
  assert.doesNotMatch(html, /https:\/\/[^"']*\.(js|css)/i);
});

test('main process loads configured target as-is and wires offline fallback', () => {
  const main = fs.readFileSync(path.join(ROOT, 'main.js'), 'utf8');
  assert.match(main, /normalizeTargetUrl|resolveConfig/);
  assert.match(main, /loadURL\(cfg\.targetUrl\)/);
  assert.match(main, /did-fail-load/);
  assert.match(main, /showOffline/);
  assert.match(main, /loadURL\(url\)/);
  assert.match(main, /contextIsolation: true/);
  assert.match(main, /nodeIntegration: false/);
  const preload = fs.readFileSync(path.join(ROOT, 'preload.js'), 'utf8');
  assert.match(preload, /contextBridge\.exposeInMainWorld\('grokbotAlt'/);
});

test('package.json declares mac, win, linux electron-builder targets', () => {
  const pkg = JSON.parse(fs.readFileSync(path.join(ROOT, 'package.json'), 'utf8'));
  assert.equal(pkg.main, 'main.js');
  assert.equal(pkg.build.appId, 'fun.holoio.grokbot.alt');
  for (const os of ['mac', 'win', 'linux']) {
    assert.ok(pkg.build[os], `missing ${os} build config`);
    const targets = pkg.build[os].target;
    assert.ok(Array.isArray(targets) && targets.length > 0, `missing ${os} targets`);
  }
  const macTargets = pkg.build.mac.target.map((t) => t.target);
  assert.ok(macTargets.includes('dmg') && macTargets.includes('zip'));
  const winTargets = pkg.build.win.target.map((t) => t.target);
  assert.ok(winTargets.includes('nsis'));
  const linuxTargets = pkg.build.linux.target.map((t) => t.target);
  assert.ok(linuxTargets.includes('AppImage') && linuxTargets.includes('deb'));
  assert.equal(pkg.scripts.test, 'node --test test/*.test.js');
});

test('standalone shell contains no interception or hijack recipe', () => {
  const files = ['main.js', 'preload.js', 'lib/shell-config.js', 'offline.html'];
  const all = files.map((f) => fs.readFileSync(path.join(ROOT, f), 'utf8')).join('\n');
  for (const forbidden of ['NODE_TLS_REJECT_UNAUTHORIZED', '/etc/hosts', 'api2.cursor.sh', 'tls.connect', 'createServer']) {
    assert.equal(all.includes(forbidden), false, `unexpected interception primitive: ${forbidden}`);
  }
});
