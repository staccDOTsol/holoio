'use strict';

const { contextBridge, ipcRenderer } = require('electron');

// Minimal, read-mostly bridge. Remote content loaded from aichat.fyi is never
// given Node access; the only action is retrying the configured URL.
contextBridge.exposeInMainWorld('grokbotAlt', Object.freeze({
  surface: 'grokbot-desktop-alt',
  getSurface: () => ipcRenderer.invoke('grokbot-alt:surface'),
  retry: () => ipcRenderer.send('grokbot-alt:retry'),
}));
