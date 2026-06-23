const { ipcRenderer } = require('electron');

window.electronAPI = {
  saveData: (data) => ipcRenderer.send('save-data', data),
  moveWindow: (dx, dy) => ipcRenderer.send('move-window', { dx, dy }),
  resizeWindow: (w, h) => ipcRenderer.send('resize-window', { width: w, height: h }),
  getScreenSize: () => ipcRenderer.invoke('get-screen-size'),
  getCursorPos: () => ipcRenderer.invoke('get-cursor-pos'),
  onLoadSave: (cb) => ipcRenderer.on('load-save', (e, data) => cb(data)),
  onOpenDashboard: (cb) => ipcRenderer.on('open-dashboard', () => cb()),
  onToggleQuiet: (cb) => ipcRenderer.on('toggle-quiet', (e, val) => cb(val)),
};
