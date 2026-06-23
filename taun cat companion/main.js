const { app, BrowserWindow, Tray, Menu, ipcMain, screen, nativeImage } = require('electron');
const path = require('path');
const fs = require('fs');

let mainWindow;
let tray;
let isQuietMode = false;

const SAVE_PATH = path.join(app.getPath('userData'), 'taun-save.json');

function loadSave() {
  try {
    if (fs.existsSync(SAVE_PATH)) {
      return JSON.parse(fs.readFileSync(SAVE_PATH, 'utf8'));
    }
  } catch (e) {}
  return {
    happy: 85, hunger: 72, hydration: 68, energy: 90,
    birthDate: Date.now(), name: 'Taun'
  };
}

function createWindow() {
  const { width, height } = screen.getPrimaryDisplay().workAreaSize;

  mainWindow = new BrowserWindow({
    width: 120,
    height: 140,
    x: Math.floor(width / 2),
    y: height - 140,
    transparent: true,
    frame: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    resizable: false,
    hasShadow: false,
    webPreferences: {
      nodeIntegration: true,
      contextIsolation: false,
      preload: path.join(__dirname, 'preload.js')
    }
  });

  mainWindow.loadFile('index.html');
  mainWindow.setIgnoreMouseEvents(false);

  // Keep always on top even over fullscreen apps
  mainWindow.setAlwaysOnTop(true, 'screen-saver');
  mainWindow.setVisibleOnAllWorkspaces(true);
}

function createTray() {
  // Use a simple 16x16 tray icon (we'll generate a basic one)
  const icon = nativeImage.createEmpty();
  tray = new Tray(icon);

  const contextMenu = Menu.buildFromTemplate([
    { label: 'Show Taun', click: () => mainWindow.show() },
    { label: 'Dashboard', click: () => mainWindow.webContents.send('open-dashboard') },
    { label: 'Quiet Mode', type: 'checkbox', checked: isQuietMode, click: (item) => {
      isQuietMode = item.checked;
      mainWindow.webContents.send('toggle-quiet', isQuietMode);
    }},
    { type: 'separator' },
    { label: 'Quit', click: () => app.quit() }
  ]);

  tray.setToolTip('Taun — Your Cat Companion');
  tray.setContextMenu(contextMenu);
}

app.whenReady().then(() => {
  createWindow();
  createTray();

  // Send saved data to renderer
  const saveData = loadSave();
  mainWindow.webContents.on('did-finish-load', () => {
    mainWindow.webContents.send('load-save', saveData);
  });
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

// IPC handlers
ipcMain.on('save-data', (event, data) => {
  try {
    fs.writeFileSync(SAVE_PATH, JSON.stringify(data, null, 2));
  } catch (e) {
    console.error('Save failed:', e);
  }
});

ipcMain.on('move-window', (event, { dx, dy }) => {
  const pos = mainWindow.getPosition();
  const { width, height } = screen.getPrimaryDisplay().workAreaSize;
  const winBounds = mainWindow.getBounds();
  const newX = Math.max(0, Math.min(width - winBounds.width, pos[0] + dx));
  const newY = Math.max(0, Math.min(height - winBounds.height, pos[1] + dy));
  mainWindow.setPosition(newX, newY);
});

ipcMain.on('resize-window', (event, { width, height }) => {
  mainWindow.setSize(width, height);
});

ipcMain.handle('get-screen-size', () => {
  return screen.getPrimaryDisplay().workAreaSize;
});

ipcMain.handle('get-cursor-pos', () => {
  const cursor = screen.getCursorScreenPoint();
  const winPos = mainWindow.getPosition();
  return {
    x: cursor.x - winPos[0],
    y: cursor.y - winPos[1]
  };
});
