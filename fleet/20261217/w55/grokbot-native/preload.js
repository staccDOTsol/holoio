const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('electronAPI', {
  platform: process.platform,
  copyText: (text) => ipcRenderer.invoke('copy-text', String(text ?? '')),
  openExternal: (url) => ipcRenderer.invoke('open-external', String(url ?? '')),
});
