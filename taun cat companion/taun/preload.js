const { ipcRenderer } = require('electron');

window.electronAPI = {
  saveData:      (d)    => ipcRenderer.send('save-data', d),
  moveWindow:    (x, y) => ipcRenderer.send('move-window', { x, y }),
  setSize:       (w, h) => ipcRenderer.send('set-size', { w, h }),
  getWinPos:     ()     => ipcRenderer.invoke('get-win-pos'),
  getScreenSize: ()     => ipcRenderer.invoke('get-screen-size'),
  getCursorPos:  ()     => ipcRenderer.invoke('get-cursor-pos'),
  onLoadSave:    (cb)   => ipcRenderer.on('load-save',     (_, d) => cb(d)),
  onTrayAction:  (cb)   => ipcRenderer.on('tray-action',   (_, a) => cb(a)),
  onToggleHide:  (cb)   => ipcRenderer.on('toggle-hide',   (_, v) => cb(v)),
  onToggleQuiet: (cb)   => ipcRenderer.on('toggle-quiet',  (_, v) => cb(v)),
};