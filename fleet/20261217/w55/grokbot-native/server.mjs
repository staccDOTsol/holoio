import http from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const APP_DIR = path.join(__dirname, 'app');

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.icns': 'image/icns',
  '.txt': 'text/plain; charset=utf-8',
};

function send(res, status, body, contentType = 'text/plain; charset=utf-8') {
  res.writeHead(status, {
    'content-type': contentType,
    'cache-control': 'no-store',
    'x-content-type-options': 'nosniff',
  });
  res.end(body);
}

export function createStaticServer({ root = APP_DIR } = {}) {
  const rootDir = path.resolve(root);
  return http.createServer(async (req, res) => {
    try {
      if (req.method !== 'GET' && req.method !== 'HEAD') {
        send(res, 405, 'method not allowed');
        return;
      }
      const parsed = new URL(req.url || '/', 'http://127.0.0.1');
      let pathname;
      try { pathname = decodeURIComponent(parsed.pathname); }
      catch { send(res, 400, 'bad path'); return; }

      if (pathname === '/' || pathname === '/index.html') {
        res.writeHead(302, { location: '/app/index.html', 'cache-control': 'no-store' });
        res.end();
        return;
      }
      if (pathname === '/healthz') {
        send(res, 200, JSON.stringify({ ok: true, service: 'grokbot-native-static', root: 'app' }), 'application/json; charset=utf-8');
        return;
      }
      if (!pathname.startsWith('/app/')) {
        send(res, 404, 'not found');
        return;
      }
      const rel = pathname.slice('/app/'.length);
      if (!rel || rel.includes('\0')) {
        send(res, 404, 'not found');
        return;
      }
      const full = path.resolve(rootDir, rel);
      if (full !== rootDir && !full.startsWith(rootDir + path.sep)) {
        send(res, 403, 'forbidden');
        return;
      }
      let info;
      try { info = await stat(full); }
      catch { send(res, 404, 'not found'); return; }
      if (!info.isFile()) {
        send(res, 404, 'not found');
        return;
      }
      const data = await readFile(full);
      const type = MIME[path.extname(full).toLowerCase()] || 'application/octet-stream';
      res.writeHead(200, {
        'content-type': type,
        'content-length': data.length,
        'cache-control': 'no-store',
        'x-content-type-options': 'nosniff',
      });
      if (req.method === 'HEAD') res.end();
      else res.end(data);
    } catch (e) {
      send(res, 500, `server error: ${e && e.message ? e.message : e}`);
    }
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const port = Number(process.env.PORT ?? 4173);
  const host = process.env.HOST || '127.0.0.1';
  const server = createStaticServer();
  server.listen(port, host, () => {
    const actual = server.address().port;
    const url = `http://${host}:${actual}/app/index.html`;
    console.log(`GROKBOT_NATIVE_URL=${url}`);
    console.log(`grokbot-native static dev server on ${url}`);
  });
  const shutdown = () => {
    server.close(() => process.exit(0));
  };
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}
