# 🐱 Taun — Personal Desktop Cat Companion

Taun is a slim black-and-white tuxedo cat that lives on your desktop.
She sits, walks, sleeps, eats, and chats — always on top of your other windows.

---

## 🚀 Quick Setup (Windows / Mac / Linux)

### Step 1 — Install Node.js
Download from https://nodejs.org (choose the LTS version)

### Step 2 — Open this folder in a terminal

```
cd taun
```

### Step 3 — Install dependencies

```
npm install
```

### Step 4 — Add your Anthropic API key (for AI chat)

Open `renderer.js` and find this line near the top of the AI CHAT section:

```js
const ANTHROPIC_API_KEY = 'YOUR_ANTHROPIC_API_KEY_HERE';
```

Replace `YOUR_ANTHROPIC_API_KEY_HERE` with your key from https://console.anthropic.com

You can skip this step — everything works except the "Chat with Me" feature.

### Step 5 — Run Taun!

```
npm start
```

Taun will appear at the bottom-center of your screen.

---

## 🎮 How to Use

| Action | What to do |
|--------|-----------|
| Move Taun | Click and drag her anywhere |
| Pet / interact | Left-click on her |
| Context menu | Right-click on her |
| Feed | Right-click → 🍗 Feed |
| Dashboard | Right-click → 📊 My Dashboard |
| AI Chat | Right-click → 💬 Chat with Me |
| Quiet mode | Right-click → 🔇 Quiet Mode |
| Hide | Right-click → 👁️ Hide Me |

---

## 📦 Build an Installer (Optional)

To create a standalone `.exe` (Windows) or `.dmg` (Mac):

```
npm run build-win    # Windows installer
npm run build-mac    # Mac DMG
npm run build-linux  # Linux AppImage
```

Output goes into the `dist/` folder.

---

## 🧠 Taun's Behaviours

| State | Trigger |
|-------|---------|
| Idle | Default — sits, blinks, tail sways |
| Walking | Random movement, follows cursor area |
| Running | Excited state |
| Sleeping | After ~3 mins of inactivity |
| Happy | After petting, feeding, bathing |
| Eating | After feeding |
| Grooming | Random — licks paw, wipes face |
| Attention-seeking | When hungry or lonely |
| Startled | Double-click near her |
| Petted | Right-click → Pet |

---

## 📊 Stats

Stats decay over real time and are saved to disk automatically.

| Stat | Refill with |
|------|------------|
| ❤️ Happiness | Pet, Play, Chat |
| 🍗 Hunger | Feed |
| 💧 Hydration | Hydrate |
| ⚡ Energy | Letting her sleep |

Save file location:
- **Windows:** `%APPDATA%\taun-cat\taun-save.json`
- **Mac:** `~/Library/Application Support/taun-cat/taun-save.json`

---

## 🗂️ File Structure

```
taun/
├── main.js        ← Electron main process (window, tray, IPC)
├── preload.js     ← Secure bridge between main & renderer
├── index.html     ← Cat UI layout
├── style.css      ← All styles (dark, transparent)
├── renderer.js    ← Cat drawing, animation, AI chat, all logic
├── package.json   ← Dependencies & build config
└── assets/
    └── sounds/    ← (optional) Add .mp3 files here
```

---

## 🔊 Adding Sound (Optional)

Place `.mp3` files in `assets/sounds/`:
- `meow.mp3`
- `purr.mp3`
- `eat.mp3`
- `yawn.mp3`

Then in `renderer.js`, add:

```js
function playSound(name) {
  if (quietMode) return;
  new Audio(`assets/sounds/${name}.mp3`).play().catch(() => {});
}
```

Call `playSound('meow')` wherever appropriate.

---

## 💡 Troubleshooting

**Taun doesn't appear:** Make sure `npm install` finished without errors.

**White background instead of transparent:** Your GPU may not support Electron transparency. Try adding `--disable-gpu` flag.

**Chat says API error:** Check your API key is correct and has credits.

**App crashes on start:** Make sure you're running Node.js 18 or newer.
