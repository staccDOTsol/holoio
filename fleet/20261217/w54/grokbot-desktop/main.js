'use strict';

const { app, BrowserWindow, Menu, ipcMain, shell } = require('electron');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { resolveConfig, offlineFile } = require('./lib/shell-config');

let mainWindow = null;
let cfg = null;

function createWindow() {
  cfg = cfg || resolveConfig();
  mainWindow = new BrowserWindow({
    width: 1160,
    height: 820,
    minWidth: 640,
    minHeight: 480,
    backgroundColor: '#0b0d12',
    title: 'Grok Bot Alt',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
      spellcheck: true,
    },
  });

  const wc = mainWindow.webContents;
  wc.setWindowOpenHandler(({ url }) => {
    try {
      const u = new URL(url);
      if (u.protocol === 'https:' || u.protocol === 'http:') shell.openExternal(url);
    } catch { /* ignore malformed target */ }
    return { action: 'deny' };
  });

  wc.on('will-navigate', (event, url) => {
    try {
      const target = new URL(url);
      const origin = new URL(cfg.targetUrl).origin;
      if (target.origin !== origin) {
        event.preventDefault();
        if (target.protocol === 'https:') shell.openExternal(url);
      }
    } catch {
      event.preventDefault();
    }
  });

  wc.on('did-fail-load', (_event, errorCode, errorDescription, validatedURL, isMainFrame) => {
    if (!isMainFrame || errorCode === -3) return;
    showOffline(errorDescription || `load error ${errorCode}`, validatedURL || cfg.targetUrl);
  });

  mainWindow.on('closed', () => { mainWindow = null; });
  wc.loadURL(cfg.targetUrl).catch((err) => {
    showOffline(err && err.message ? err.message : String(err), cfg.targetUrl);
  });
}

function showOffline(reason, attemptedUrl) {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  const file = offlineFile();
  const q = new URLSearchParams({
    target: attemptedUrl || (cfg && cfg.targetUrl) || 'https://aichat.fyi',
    reason: String(reason || 'offline').slice(0, 200),
  });
  const url = `${pathToFileURL(file).href}?${q.toString()}`;
  mainWindow.loadURL(url).catch(() => mainWindow.loadFile(file));
}

function buildMenu() {
  const isMac = process.platform === 'darwin';
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    ...(isMac ? [{
      label: app.name,
      submenu: [
        { role: 'about' }, { type: 'separator' },
        { role: 'hide' }, { role: 'hideOthers' }, { role: 'unhide' },
        { type: 'separator' }, { role: 'quit' },
      ],
    }] : []),
    { label: 'File', submenu: [isMac ? { role: 'close' } : { role: 'quit' }] },
    {
      label: 'Edit',
      submenu: [
        { role: 'undo' }, { role: 'redo' }, { type: 'separator' },
        { role: 'cut' }, { role: 'copy' }, { role: 'paste' }, { role: 'selectAll' },
      ],
    },
    {
      label: 'View',
      submenu: [
        { role: 'reload' }, { role: 'forceReload' }, { role: 'toggleDevTools' },
        { type: 'separator' }, { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' },
        { type: 'separator' }, { role: 'togglefullscreen' },
      ],
    },
    { label: 'Window', submenu: [{ role: 'minimize' }, ...(isMac ? [{ role: 'front' }] : [{ role: 'close' }])] },
  ]));
}

ipcMain.handle('grokbot-alt:surface', () => ({
  surface: cfg ? cfg.surface : 'grokbot-desktop-alt',
  targetUrl: cfg ? cfg.targetUrl : 'https://aichat.fyi',
  routes: cfg ? cfg.routes : {},
}));

ipcMain.on('grokbot-alt:retry', () => {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (!cfg) cfg = resolveConfig();
  mainWindow.webContents.loadURL(cfg.targetUrl).catch((err) => {
    showOffline(err && err.message ? err.message : String(err), cfg.targetUrl);
  });
});

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });

  app.whenReady().then(() => {
    cfg = resolveConfig();
    app.setAppUserModelId('fun.holoio.grokbot.alt');
    buildMenu();
    createWindow();
    app.on('activate', () => {
      if (BrowserWindow.getAllWindows().length === 0) createWindow();
    });
  });

  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') app.quit();
  });
}
