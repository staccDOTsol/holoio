'use strict';

const fs = require('node:fs');
const path = require('node:path');

const DEFAULT_TARGET_URL = 'https://aichat.fyi';
const SURFACE_ID = 'grokbot-desktop-alt';
const SURFACE_ROUTES = Object.freeze({
  index: 'https://aichat.fyi/',
  build: 'https://aichat.fyi/build',
  buildRun: 'https://aichat.fyi/api/build/run',
  buildCairn: 'https://aichat.fyi/api/build/cairn',
  mcp: 'https://aichat.fyi/mcp',
  a2a: 'https://aichat.fyi/a2a',
  models: 'https://aichat.fyi/v1/models',
  chat: 'https://aichat.fyi/v1/chat/completions',
  pricing: 'https://aichat.fyi/pricing',
  llms: 'https://aichat.fyi/llms.txt',
  openapi: 'https://aichat.fyi/openapi.json',
});
const OFFICIAL_VENDOR_HOSTS = Object.freeze([
  'cursor.sh',
  'cursor.com',
  'x.ai',
  'grok.com',
  'api.x.ai',
]);

function normalizeTargetUrl(raw) {
  const value = String(raw == null ? '' : raw).trim();
  if (!value) throw new Error('target URL is empty');
  let url;
  try {
    url = new URL(value);
  } catch {
    throw new Error(`invalid target URL: ${value}`);
  }
  if (url.username || url.password) throw new Error('target URL must not include credentials');
  const local = url.hostname === 'localhost' || url.hostname === '127.0.0.1' || url.hostname === '::1';
  if (url.protocol !== 'https:' && !(url.protocol === 'http:' && local)) {
    throw new Error(`target URL must be https (or http://localhost for dev): ${value}`);
  }
  return url.toString().replace(/\/$/, '') === 'https://aichat.fyi' ? 'https://aichat.fyi' : url.toString();
}

function isVendorHost(raw) {
  try {
    const host = new URL(String(raw)).hostname.toLowerCase();
    return OFFICIAL_VENDOR_HOSTS.some((h) => host === h || host.endsWith(`.${h}`));
  } catch {
    return false;
  }
}

function loadSurface(file = path.join(__dirname, '..', 'surface.json')) {
  const fallback = {
    schema: 'holoio/aichat-surface/1',
    surface: SURFACE_ID,
    targetUrl: DEFAULT_TARGET_URL,
    routes: { ...SURFACE_ROUTES },
  };
  try {
    const parsed = JSON.parse(fs.readFileSync(file, 'utf8'));
    const targetUrl = normalizeTargetUrl(parsed.targetUrl || DEFAULT_TARGET_URL);
    if (isVendorHost(targetUrl)) throw new Error(`refusing official vendor host: ${targetUrl}`);
    return {
      schema: String(parsed.schema || 'holoio/aichat-surface/1'),
      surface: String(parsed.surface || SURFACE_ID),
      targetUrl,
      routes: { ...SURFACE_ROUTES, ...(parsed.routes || {}), index: `${targetUrl}/` },
    };
  } catch (err) {
    if (err && err.code !== 'ENOENT') throw err;
    return fallback;
  }
}

function resolveConfig({ env = process.env, surfaceFile } = {}) {
  const fromEnv = env.GROKBOT_ALT_URL;
  if (fromEnv) {
    const targetUrl = normalizeTargetUrl(fromEnv);
    if (isVendorHost(targetUrl)) throw new Error(`refusing official vendor host: ${targetUrl}`);
    return {
      schema: 'holoio/aichat-surface/1',
      surface: SURFACE_ID,
      targetUrl,
      routes: { ...SURFACE_ROUTES, index: `${targetUrl}/` },
      source: 'env',
    };
  }
  return { ...loadSurface(surfaceFile), source: 'surface.json' };
}

function offlineFile() {
  return path.join(__dirname, '..', 'offline.html');
}

module.exports = {
  DEFAULT_TARGET_URL,
  SURFACE_ID,
  SURFACE_ROUTES,
  OFFICIAL_VENDOR_HOSTS,
  normalizeTargetUrl,
  isVendorHost,
  loadSurface,
  resolveConfig,
  offlineFile,
};
