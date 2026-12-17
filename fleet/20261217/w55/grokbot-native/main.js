const { app, BrowserWindow, ipcMain, clipboard, Menu, shell } = require('electron');
const { spawn } = require('node:child_process');
const path = require('node:path');

let serverProc = null;
let serverLog = '';
let serverUrl = null;
let quitting = false;

function serverScript() {
  return path.join(__dirname, 'server.mjs');
}

function startingPage() {
  return 'data:text/html;charset=utf-8,' + encodeURIComponent(
    '<!doctype html><html><head><meta charset="utf-8"><title>Holo Bot</title>' +
    '<style>html,body{margin:0;height:100%;background:#000;color:#8e8e93;' +
    'font:15px/1.45 -apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;' +
    'display:flex;align-items:center;justify-content:center}</style></head>' +
    '<body>starting...</body></html>'
  );
}

function failedPage(detail) {
  const msg = String(detail || 'local server failed to start').slice(0, 4000);
  const escaped = msg.replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
  return 'data:text/html;charset=utf-8,' + encodeURIComponent(
    '<!doctype html><html><head><meta charset="utf-8"><title>Holo Bot</title>' +
    '<style>html,body{margin:0;min-height:100%;background:#000;color:#c8c8c8;' +
    'font:14px/1.45 -apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;' +
    'padding:48px 28px}pre{white-space:pre-wrap;word-break:break-word;color:#f0c0c0}</style></head>' +
    '<body><div>Holo Bot could not start its local static server.</div>' +
    '<pre>' + escaped + '</pre></body></html>'
  );
}

function startServer() {
  if (serverProc) return;
  serverLog = '';
  serverUrl = null;
  serverProc = spawn(process.execPath, [serverScript()], {
    stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, ELECTRON_RUN_AS_NODE: '1', PORT: '0', HOST: '127.0.0.1' },
    windowsHide: true,
  });
  const take = (buf) => {
    const s = String(buf);
    serverLog += s;
    if (serverLog.length > 12000) serverLog = serverLog.slice(-12000);
    const m = s.match(/GROKBOT_NATIVE_URL=(\S+)/);
    if (m) serverUrl = m[1];
    try { process.stdout.write(s); } catch { /* ignore */ }
  };
  if (serverProc.stdout) serverProc.stdout.on('data', take);
  if (serverProc.stderr) serverProc.stderr.on('data', take);
  serverProc.on('error', (e) => {
    serverLog += (e && e.stack) ? e.stack : String(e);
  });
  serverProc.on('exit', (code, signal) => {
    serverProc = null;
    if (quitting) return;
    if (!serverLog.trim()) serverLog = `server.mjs exited code=${code} signal=${signal}`;
    setTimeout(() => {
      if (quitting || serverProc) return;
      startServer();
      void reloadOpenWindows();
    }, 250);
  });
}

function waitForServer(timeoutMs = 10000) {
  return new Promise((resolve) => {
    const started = Date.now();
    const timer = setInterval(() => {
      if (serverUrl) {
        clearInterval(timer);
        resolve(serverUrl);
      } else if (Date.now() - started > timeoutMs) {
        clearInterval(timer);
        resolve(null);
      }
    }, 100);
  });
}

function attachRendererGuards(win) {
  const reload = () => {
    if (quitting || win.isDestroyed()) return;
    if (!serverProc) startServer();
    win.loadURL(startingPage());
    void loadApp(win);
  };
  win.webContents.on('render-process-gone', (_event, details) => {
    console.error('[grokbot-native] renderer gone', details && details.reason, details && details.exitCode);
    reload();
  });
  win.webContents.on('unresponsive', () => {
    console.error('[grokbot-native] renderer unresponsive');
    reload();
  });
}

async function loadApp(win) {
  const url = await waitForServer();
  if (win.isDestroyed()) return;
  if (url) win.loadURL(url);
  else win.loadURL(failedPage(serverLog || 'server.mjs did not print GROKBOT_NATIVE_URL'));
}

async function reloadOpenWindows() {
  const url = await waitForServer();
  for (const win of BrowserWindow.getAllWindows()) {
    if (win.isDestroyed()) continue;
    if (url) win.loadURL(url);
    else win.loadURL(failedPage(serverLog || 'server.mjs did not start'));
  }
}

function createWindow() {
  const win = new BrowserWindow({
    width: 1180,
    height: 780,
    minWidth: 900,
    minHeight: 640,
    backgroundColor: '#000000',
    titleBarStyle: process.platform === 'darwin' ? 'hiddenInset' : 'default',
    title: 'Holo Bot',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      backgroundThrottling: false,
    },
  });
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  attachRendererGuards(win);
  win.loadURL(startingPage());
  void loadApp(win);
}

function buildAppMenu() {
  const isMac = process.platform === 'darwin';
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    ...(isMac ? [{
      label: app.name,
      submenu: [
        { role: 'about' },
        { type: 'separator' },
        { role: 'hide' },
        { role: 'hideOthers' },
        { role: 'unhide' },
        { type: 'separator' },
        { role: 'quit' },
      ],
    }] : []),
    {
      label: 'File',
      submenu: [isMac ? { role: 'close' } : { role: 'quit' }],
    },
    {
      label: 'Edit',
      submenu: [
        { role: 'undo' },
        { role: 'redo' },
        { type: 'separator' },
        { role: 'cut' },
        { role: 'copy' },
        { role: 'paste' },
        { role: 'pasteAndMatchStyle' },
        { role: 'delete' },
        { role: 'selectAll' },
      ],
    },
    {
      label: 'View',
      submenu: [
        { role: 'reload' },
        { role: 'forceReload' },
        { role: 'toggleDevTools' },
        { type: 'separator' },
        { role: 'resetZoom' },
        { role: 'zoomIn' },
        { role: 'zoomOut' },
        { type: 'separator' },
        { role: 'togglefullscreen' },
      ],
    },
    {
      label: 'Window',
      submenu: [
        { role: 'minimize' },
        { role: 'zoom' },
        ...(isMac ? [{ type: 'separator' }, { role: 'front' }] : [{ role: 'close' }]),
      ],
    },
  ]));
}

ipcMain.handle('copy-text', (_event, text) => {
  clipboard.writeText(String(text ?? ''));
  return true;
});

ipcMain.handle('open-external', (_event, url) => {
  const u = String(url ?? '');
  if (!/^https?:\/\//i.test(u)) return false;
  shell.openExternal(u);
  return true;
});

app.whenReady().then(() => {
  buildAppMenu();
  startServer();
  createWindow();
  app.on('activate', () => {
    if (quitting) return;
    if (!serverProc) startServer();
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

app.on('before-quit', () => {
  quitting = true;
  if (serverProc) {
    serverProc.kill();
    serverProc = null;
  }
});
