const {
  app, BrowserWindow, Tray, Menu, ipcMain,
  screen, nativeImage, shell
} = require('electron');
const path = require('path');
const fs   = require('fs');

// ── Single instance lock ─────────────────────────────────
if (!app.requestSingleInstanceLock()) { app.quit(); process.exit(0); }

let mainWindow = null;
let tray       = null;
let isQuietMode = false;
let isHidden    = false;

const SAVE_PATH = path.join(app.getPath('userData'), 'taun-save.json');
const ICON_PATH = path.join(__dirname, 'assets', 'tray-icon.png');

// ── Persistence helpers ──────────────────────────────────
function loadSave() {
  try {
    if (fs.existsSync(SAVE_PATH))
      return JSON.parse(fs.readFileSync(SAVE_PATH, 'utf8'));
  } catch (_) {}
  return { happy: 85, hunger: 72, hydration: 68, energy: 90, birthDate: Date.now(), name: 'Taun' };
}

// ── Create transparent cat window ───────────────────────
function createCatWindow() {
  const { width, height } = screen.getPrimaryDisplay().workAreaSize;

  mainWindow = new BrowserWindow({
    width:       120,
    height:      140,
    x:           Math.floor(width / 2) - 60,
    y:           height - 150,
    transparent: true,
    frame:       false,
    alwaysOnTop: true,
    skipTaskbar: true,          // ← NOT in taskbar
    resizable:   false,
    movable:     false,         // we handle movement ourselves via IPC
    hasShadow:   false,
    focusable:   true,
    webPreferences: {
      nodeIntegration:  true,
      contextIsolation: false,
      preload: path.join(__dirname, 'preload.js'),
    },
  });

  mainWindow.loadFile('index.html');

  // Always on top — above everything including fullscreen
  mainWindow.setAlwaysOnTop(true, 'screen-saver');
  mainWindow.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });

  mainWindow.webContents.on('did-finish-load', () => {
    mainWindow.webContents.send('load-save', loadSave());
  });

  mainWindow.on('closed', () => { mainWindow = null; });
}

// ── System tray ──────────────────────────────────────────
function buildTrayMenu() {
  return Menu.buildFromTemplate([
    { label: '😸 Taun is here!', enabled: false },
    { type:  'separator' },
    {
      label: isHidden ? '👁️ Show Taun' : '👁️ Hide Taun',
      click: () => {
        isHidden = !isHidden;
        if (mainWindow) mainWindow.webContents.send('toggle-hide', isHidden);
        refreshTrayMenu();
      }
    },
    {
      label:   '🔇 Quiet Mode',
      type:    'checkbox',
      checked: isQuietMode,
      click:   (item) => {
        isQuietMode = item.checked;
        if (mainWindow) mainWindow.webContents.send('toggle-quiet', isQuietMode);
      }
    },
    { type: 'separator' },
    { label: '🍗 Feed Taun',        click: () => mainWindow?.webContents.send('tray-action', 'feed') },
    { label: '💧 Hydrate Taun',     click: () => mainWindow?.webContents.send('tray-action', 'hydrate') },
    { label: '🤚 Pet Taun',         click: () => mainWindow?.webContents.send('tray-action', 'pet') },
    { type: 'separator' },
    { label: '📊 Dashboard',        click: () => mainWindow?.webContents.send('tray-action', 'dashboard') },
    { label: '💬 Chat with Taun',   click: () => mainWindow?.webContents.send('tray-action', 'chat') },
    { type: 'separator' },
    { label: '⚙️ Settings',         click: () => mainWindow?.webContents.send('tray-action', 'settings') },
    { type: 'separator' },
    { label: '❌ Quit',             click: () => { app.isQuiting = true; app.quit(); } }
  ]);
}

function refreshTrayMenu() {
  if (tray) tray.setContextMenu(buildTrayMenu());
}

function createTray() {
  // Generate a simple 16x16 tray icon programmatically if no file exists
  let icon;
  if (fs.existsSync(ICON_PATH)) {
    icon = nativeImage.createFromPath(ICON_PATH).resize({ width: 16, height: 16 });
  } else {
    // Tiny fallback: empty image (Electron accepts it; real icon recommended)
    icon = nativeImage.createEmpty();
  }

  tray = new Tray(icon);
  tray.setToolTip('Taun 🐱 — Right-click to interact');
  tray.setContextMenu(buildTrayMenu());

  // Left-click on tray icon = toggle visibility
  tray.on('click', () => {
    isHidden = !isHidden;
    if (mainWindow) mainWindow.webContents.send('toggle-hide', isHidden);
    refreshTrayMenu();
  });
}

// ── Launch sequence ──────────────────────────────────────
app.whenReady().then(() => {
  // Auto-launch on Windows startup
  app.setLoginItemSettings({
    openAtLogin: true,
    name: 'Taun',
    path: process.execPath,
  });

  createCatWindow();
  createTray();
});

// Second instance — just focus existing
app.on('second-instance', () => {
  if (mainWindow) mainWindow.focus();
});

// Keep app alive when all windows closed (live in tray)
app.on('window-all-closed', (e) => {
  if (!app.isQuiting) e.preventDefault();   // stay in tray
});

app.on('before-quit', () => { app.isQuiting = true; });

// ── IPC handlers ─────────────────────────────────────────
ipcMain.on('save-data', (_, data) => {
  try { fs.writeFileSync(SAVE_PATH, JSON.stringify(data, null, 2)); } catch (_) {}
});

ipcMain.on('move-window', (_, { x, y }) => {
  if (!mainWindow) return;
  const { width, height } = screen.getPrimaryDisplay().workAreaSize;
  const b = mainWindow.getBounds();
  mainWindow.setPosition(
    Math.max(0, Math.min(width  - b.width,  x)),
    Math.max(0, Math.min(height - b.height, y))
  );
});

ipcMain.on('set-size', (_, { w, h }) => {
  if (mainWindow) mainWindow.setSize(w, h);
});

ipcMain.handle('get-win-pos',    () => mainWindow?.getPosition()  ?? [0, 0]);
ipcMain.handle('get-screen-size',() => screen.getPrimaryDisplay().workAreaSize);
ipcMain.handle('get-cursor-pos', () => {
  const c = screen.getCursorScreenPoint();
  const p = mainWindow?.getPosition() ?? [0, 0];
  return { x: c.x - p[0], y: c.y - p[1] };
});