// ════════════════════════════════════════════════════════
//  TAUN — Renderer Process
//  Canvas-based cat animation + all UI logic
// ════════════════════════════════════════════════════════

const canvas  = document.getElementById('cat-canvas');
const ctx     = canvas.getContext('2d');
const W = canvas.width;   // 120
const H = canvas.height;  // 140

// ── State ────────────────────────────────────────────────
const stats = { happy: 85, hunger: 72, hydration: 68, energy: 90 };
let birthDate = Date.now();
let catName   = 'Taun';

let state       = 'idle';
let stateTimer  = 200;
let idleCounter = 0;

let catX = W / 2;          // current draw X (center)
let targetX = W / 2;
let walkDir = 1;            // 1 = right, -1 = left
let screenX = 0;            // window screen position

// Animation tick counters
let tick        = 0;
let bodyBob     = 0;
let tailAngle   = 0;
let tailDir     = 1;
let earTick     = 0;
let groomPhase  = 0;
let pawPhase    = 0;
let purrPhase   = 0;
let blinkTimer  = 150;
let isBlinking  = false;
let eyeOffX     = 0;
let eyeOffY     = 0;
let jawOpen     = false;

let quietMode   = false;
let hidden      = false;
let screenW     = 1920;
let screenH     = 1080;

// ── DOM refs ─────────────────────────────────────────────
const contextMenu  = document.getElementById('context-menu');
const dashboard    = document.getElementById('dashboard');
const chatPanel    = document.getElementById('chat-panel');
const speechBubble = document.getElementById('speech-bubble');
const particles    = document.getElementById('particles');
const chatMessages = document.getElementById('chat-messages');
const chatInput    = document.getElementById('chat-input');

// ── Electron API (graceful fallback for browser testing) ─
const api = window.electronAPI || {
  saveData: () => {},
  moveWindow: () => {},
  resizeWindow: () => {},
  getScreenSize: async () => ({ width: 1920, height: 1080 }),
  getCursorPos: async () => ({ x: 60, y: 60 }),
  onLoadSave: () => {},
  onOpenDashboard: () => {},
  onToggleQuiet: () => {},
};

// ════════════════════════════════════════════════════════
//  DRAWING — Taun the tuxedo cat
// ════════════════════════════════════════════════════════
function drawCat() {
  ctx.clearRect(0, 0, W, H);

  const bob    = (state === 'sleep') ? 0 : Math.sin(bodyBob) * (isWalking() ? 2.5 : 1);
  const flip   = walkDir < 0;
  const grLift = (state === 'groom')     ? Math.abs(Math.sin(groomPhase)) * 12 : 0;
  const pawLft = (state === 'attention') ? Math.abs(Math.sin(pawPhase))   * 18 : 0;
  const shake  = (state === 'pet')       ? Math.sin(purrPhase * 4) * 1.2        : 0;
  const startY = (state === 'startled')  ? Math.sin(tick * 0.8) * -6 : 0;

  ctx.save();
  ctx.translate(W / 2, 0);
  if (flip) ctx.scale(-1, 1);
  ctx.translate(-W / 2, 0);

  // ── Tail ──
  drawTail(bob);

  // ── Body ──
  ctx.save();
  ctx.translate(0, bob + startY);
  drawBody();
  ctx.restore();

  // ── Head ──
  ctx.save();
  ctx.translate(shake, bob + startY);
  drawHead();
  ctx.restore();

  ctx.restore();

  // ── Sleep Zzz (above head, no flip) ──
  if (state === 'sleep' && tick % 90 < 45) {
    ctx.font = '13px sans-serif';
    ctx.fillStyle = 'rgba(170,190,255,0.85)';
    ctx.fillText('z', flip ? 25 : 78, 14 + Math.sin(tick * 0.05) * 3);
  }
}

function isWalking() { return state === 'walk' || state === 'run'; }

function drawTail(bob) {
  const sway = Math.sin(tailAngle) * 14;
  const baseX = W / 2 - 2;
  const baseY = 108 + bob;
  const cpX   = baseX - 22 + sway;
  const cpY   = baseY - 10;
  const tipX  = baseX - 18 + sway;
  const tipY  = baseY + 18;

  ctx.beginPath();
  ctx.moveTo(baseX, baseY);
  ctx.quadraticCurveTo(cpX, cpY, tipX, tipY);
  ctx.strokeStyle = '#1a1a1a';
  ctx.lineWidth   = 7;
  ctx.lineCap     = 'round';
  ctx.stroke();

  // White tip
  ctx.beginPath();
  ctx.arc(tipX, tipY + 2, 4, 0, Math.PI * 2);
  ctx.fillStyle = '#f0f0f0';
  ctx.fill();
}

function drawBody() {
  const cx = W / 2, cy = 85;

  // Black body
  ctx.beginPath();
  ctx.ellipse(cx, cy, 22, 26, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#1a1a1a';
  ctx.fill();

  // White chest/belly
  ctx.beginPath();
  ctx.ellipse(cx, cy + 5, 11, 18, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#f5f5f5';
  ctx.fill();

  // Red collar
  ctx.beginPath();
  ctx.arc(cx, cy - 17, 17, -2.4, -0.7);
  ctx.strokeStyle = '#dc2626';
  ctx.lineWidth   = 5;
  ctx.lineCap     = 'round';
  ctx.stroke();

  // Bell/charm
  ctx.beginPath();
  ctx.arc(cx, cy - 11, 3.5, 0, Math.PI * 2);
  ctx.fillStyle   = '#fbbf24';
  ctx.strokeStyle = '#b45309';
  ctx.lineWidth   = 0.8;
  ctx.fill();
  ctx.stroke();

  // Walk leg swing
  const swing = isWalking() ? Math.sin(bodyBob * 2) * 7 : 0;

  // Left paw
  ctx.save();
  ctx.translate(0, state === 'attention' ? -Math.abs(Math.sin(pawPhase)) * 18 : 0);
  drawPaw(cx - 14 + swing, cy + 26);
  ctx.restore();

  // Right paw
  ctx.save();
  ctx.translate(0, state === 'groom' ? -Math.abs(Math.sin(groomPhase)) * 12 : 0);
  drawPaw(cx + 14 - swing, cy + 26);
  ctx.restore();
}

function drawPaw(x, y) {
  // Leg
  ctx.beginPath();
  ctx.ellipse(x, y, 7, 5, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#1a1a1a';
  ctx.fill();
  // Toe beans
  ctx.beginPath();
  ctx.ellipse(x, y + 5, 5, 3, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#f5f5f5';
  ctx.fill();
  // Toe lines
  ctx.strokeStyle = '#ddd';
  ctx.lineWidth   = 0.5;
  [-2, 0, 2].forEach(dx => {
    ctx.beginPath();
    ctx.moveTo(x + dx, y + 4);
    ctx.lineTo(x + dx, y + 7);
    ctx.stroke();
  });
}

function drawHead() {
  const cx = W / 2, cy = 40;

  // Head black base
  ctx.beginPath();
  ctx.ellipse(cx, cy, 21, 19, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#1a1a1a';
  ctx.fill();

  // Forehead white blaze
  ctx.beginPath();
  ctx.ellipse(cx, cy - 10, 6, 8, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#eaeaea';
  ctx.fill();

  // White muzzle patch
  ctx.beginPath();
  ctx.ellipse(cx, cy + 8, 11, 9, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#f5f5f5';
  ctx.fill();

  // Ears
  drawEar(cx - 13, cy - 14, -0.4);
  drawEar(cx + 13, cy - 14,  0.4);

  // Ear twitch
  if (Math.sin(earTick) > 0.85) {
    ctx.beginPath();
    ctx.moveTo(cx - 13, cy - 19);
    ctx.lineTo(cx - 16, cy - 24);
    ctx.strokeStyle = '#1a1a1a';
    ctx.lineWidth   = 1.5;
    ctx.stroke();
  }

  // Eyes
  drawEyes(cx, cy);

  // Nose
  ctx.beginPath();
  ctx.ellipse(cx, cy + 12, 3.5, 2, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#f9a8d4';
  ctx.fill();

  // Mouth
  drawMouth(cx, cy);

  // Whiskers
  drawWhiskers(cx, cy);

  // Groom paw-lick
  if (state === 'groom') {
    ctx.beginPath();
    ctx.arc(cx + 18, cy + 5 - Math.abs(Math.sin(groomPhase)) * 12, 6, 0, Math.PI * 2);
    ctx.fillStyle = '#f5f5f5';
    ctx.fill();
    ctx.beginPath();
    ctx.ellipse(cx + 18, cy + 2 - Math.abs(Math.sin(groomPhase)) * 12, 4, 2, 0.3, 0, Math.PI * 2);
    ctx.fillStyle = '#f9a8d4';
    ctx.fill();
  }
}

function drawEar(x, y, angle) {
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(angle);
  ctx.beginPath();
  ctx.moveTo(0, 0);
  ctx.lineTo(-8, -16);
  ctx.lineTo(8, -2);
  ctx.closePath();
  ctx.fillStyle = '#1a1a1a';
  ctx.fill();
  // Inner pink
  ctx.beginPath();
  ctx.moveTo(0, -1);
  ctx.lineTo(-5, -12);
  ctx.lineTo(5, -3);
  ctx.closePath();
  ctx.fillStyle = 'rgba(249,168,212,0.6)';
  ctx.fill();
  ctx.restore();
}

function drawEyes(cx, cy) {
  const lx = cx - 8, rx = cx + 8, ey = cy - 2;
  const offX = eyeOffX, offY = eyeOffY;
  const isSleep    = state === 'sleep';
  const isHappy    = state === 'happy' || state === 'pet';
  const isStartled = state === 'startled';

  if (isSleep || isBlinking) {
    // Closed eyes (arc)
    [lx, rx].forEach(ex => {
      ctx.beginPath();
      ctx.arc(ex, ey, 7, Math.PI, 0);
      ctx.strokeStyle = '#333';
      ctx.lineWidth   = 2;
      ctx.stroke();
    });
    return;
  }

  if (isHappy) {
    // Happy arc eyes (^_^)
    [lx, rx].forEach(ex => {
      ctx.beginPath();
      ctx.arc(ex, ey + 3, 6, Math.PI, 0);
      ctx.strokeStyle = '#222';
      ctx.lineWidth   = 2.5;
      ctx.fillStyle   = 'rgba(100,200,150,0.2)';
      ctx.fill();
      ctx.stroke();
    });
    return;
  }

  // Open eyes
  const pupilH = isStartled ? 9 : 6;

  [lx, rx].forEach(ex => {
    // Sclera
    ctx.beginPath();
    ctx.ellipse(ex, ey, 8, 8, 0, 0, Math.PI * 2);
    ctx.fillStyle = '#b2dfdb';
    ctx.fill();
    ctx.strokeStyle = '#333';
    ctx.lineWidth   = 0.8;
    ctx.stroke();

    // Pupil
    ctx.beginPath();
    ctx.ellipse(ex + offX, ey + offY * 0.4, 4.5, pupilH, 0, 0, Math.PI * 2);
    ctx.fillStyle = '#111';
    ctx.fill();

    // Catchlight
    ctx.beginPath();
    ctx.arc(ex + offX - 1.5, ey + offY * 0.4 - 2, 1.5, 0, Math.PI * 2);
    ctx.fillStyle = 'white';
    ctx.fill();
  });

  if (isStartled) {
    // Alarm brows
    ctx.beginPath();
    ctx.moveTo(lx - 7, ey - 10);
    ctx.lineTo(lx + 7, ey - 7);
    ctx.moveTo(rx - 7, ey - 7);
    ctx.lineTo(rx + 7, ey - 10);
    ctx.strokeStyle = '#444';
    ctx.lineWidth   = 1.8;
    ctx.stroke();
  }
}

function drawMouth(cx, cy) {
  const my = cy + 16;
  ctx.beginPath();
  if (state === 'eat') {
    if (jawOpen) {
      ctx.arc(cx, my + 1, 5, 0, Math.PI);
      ctx.fillStyle = '#c0392b';
      ctx.fill();
    } else {
      ctx.moveTo(cx - 5, my);
      ctx.quadraticCurveTo(cx, my + 5, cx + 5, my);
    }
  } else if (state === 'happy' || state === 'pet') {
    ctx.moveTo(cx - 6, my - 1);
    ctx.quadraticCurveTo(cx, my + 6, cx + 6, my - 1);
    // Little tongue
    ctx.moveTo(cx - 2, my + 4);
    ctx.quadraticCurveTo(cx, my + 8, cx + 2, my + 4);
    ctx.fillStyle = '#f9a8d4';
    ctx.fill();
  } else if (state === 'startled') {
    ctx.arc(cx, my + 2, 4, 0, Math.PI * 2);
    ctx.fillStyle = '#c0392b';
    ctx.fill();
    return;
  } else if (state === 'sleep') {
    ctx.moveTo(cx - 4, my + 1);
    ctx.quadraticCurveTo(cx, my + 3, cx + 4, my + 1);
  } else {
    ctx.moveTo(cx - 5, my);
    ctx.quadraticCurveTo(cx, my + 3, cx + 5, my);
  }
  ctx.strokeStyle = '#666';
  ctx.lineWidth   = 1.3;
  ctx.lineCap     = 'round';
  ctx.stroke();
}

function drawWhiskers(cx, cy) {
  const wy = cy + 11;
  ctx.strokeStyle = 'rgba(220,220,220,0.7)';
  ctx.lineWidth   = 0.8;
  const whiskers  = [
    [cx, wy,     cx - 30, wy - 3],
    [cx, wy + 3, cx - 28, wy + 4],
    [cx, wy,     cx + 30, wy - 3],
    [cx, wy + 3, cx + 28, wy + 4],
  ];
  whiskers.forEach(([x1,y1,x2,y2]) => {
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
  });
}

// ════════════════════════════════════════════════════════
//  ANIMATION LOOP
// ════════════════════════════════════════════════════════
function loop() {
  tick++;
  bodyBob    += 0.09 * (state === 'run' ? 3 : state === 'walk' ? 2 : 1);
  tailAngle  += 0.04 * tailDir;
  earTick    += 0.055;
  groomPhase += 0.11;
  pawPhase   += 0.13;
  purrPhase  += 0.16;

  if (Math.abs(tailAngle) > 0.85) tailDir *= -1;

  // Blink
  blinkTimer--;
  if (!isBlinking && blinkTimer <= 0) {
    isBlinking = true;
    blinkTimer = 130 + Math.random() * 90;
    setTimeout(() => { isBlinking = false; }, 100 + Math.random() * 60);
  }

  // Jaw animation when eating
  if (state === 'eat' && tick % 12 === 0) jawOpen = !jawOpen;

  // Eye tracking via cursor
  trackCursor();

  // State logic
  stateTimer--;
  if (stateTimer <= 0) tick_state();

  // Cat position
  if (isWalking()) {
    const speed = state === 'run' ? 4 : 2;
    catX += (targetX - catX) * 0.05 * speed;
    if (Math.abs(catX - targetX) < 2) catX = targetX;
  }

  // Drain stats over time
  if (tick % 360 === 0) drainStats();

  drawCat();
  requestAnimationFrame(loop);
}

async function trackCursor() {
  if (tick % 4 !== 0) return; // only every 4 frames
  try {
    const pos = await api.getCursorPos();
    const dx  = Math.max(-1, Math.min(1, (pos.x - catX) / 80));
    const dy  = Math.max(-1, Math.min(1, (pos.y - 70)   / 80));
    eyeOffX = dx * 3;
    eyeOffY = dy * 2;
  } catch (_) {}
}

// ════════════════════════════════════════════════════════
//  STATE MACHINE
// ════════════════════════════════════════════════════════
function setState(s, duration) {
  state      = s;
  stateTimer = duration || defaultDuration(s);
  if (isWalking()) {
    // Walk toward current cursor area
    const dir = (Math.random() < 0.5) ? 1 : -1;
    walkDir  = dir;
    targetX  = Math.max(20, Math.min(W - 20, W / 2 + dir * (30 + Math.random() * 30)));
  }
  if (s === 'startled') {
    targetX = catX + (Math.random() > 0.5 ? 20 : -20);
  }
}

function defaultDuration(s) {
  const map = {
    idle: 180 + Math.random() * 120,
    walk: 60  + Math.random() * 60,
    run:  40  + Math.random() * 30,
    sleep: 300 + Math.random() * 100,
    happy: 60  + Math.random() * 40,
    pet:   80  + Math.random() * 30,
    eat:   90,
    groom: 70  + Math.random() * 40,
    attention: 50 + Math.random() * 30,
    startled: 35,
  };
  return map[s] || 120;
}

function tick_state() {
  idleCounter++;
  const roll = Math.random();

  if (idleCounter > 240) {
    setState('sleep');
    showSpeech('*yawn* 😪', 1800);
    idleCounter = 0;
    return;
  }

  if (stats.hunger < 20 && roll < 0.3) {
    setState('attention');
    showSpeech('I\'m hungry... 🍗', 2500);
    return;
  }
  if (stats.happy < 20 && roll < 0.25) {
    setState('attention');
    showSpeech('Pay attention to me! 🥺', 2500);
    return;
  }

  // Playful & Clingy — walks toward cursor frequently
  if (roll < 0.25)      setState('walk');
  else if (roll < 0.38) setState('idle');
  else if (roll < 0.46) setState('attention');
  else if (roll < 0.54) setState('groom');
  else                  setState('idle');

  // Random idle chatter
  if (Math.random() < 0.12) {
    const lines = ['Mrrrow~', 'Purrr...', '*stretches*', 'Nyaa!', 'Play with me! 🐾', '*blinks slowly*'];
    showSpeech(lines[Math.floor(Math.random() * lines.length)], 2000);
  }
}

function drainStats() {
  stats.happy      = Math.max(0, stats.happy      - 0.8);
  stats.hunger     = Math.max(0, stats.hunger     - 0.5);
  stats.hydration  = Math.max(0, stats.hydration  - 0.6);
  stats.energy     = Math.max(0, stats.energy     - 0.3);
  updateDashboard();
  api.saveData({ ...stats, birthDate, name: catName });
}

// ════════════════════════════════════════════════════════
//  UI — Speech bubble, toasts, particles
// ════════════════════════════════════════════════════════
let speechTimeout;
function showSpeech(msg, dur = 2000) {
  speechBubble.textContent = msg;
  speechBubble.classList.remove('hidden');
  clearTimeout(speechTimeout);
  speechTimeout = setTimeout(() => speechBubble.classList.add('hidden'), dur);
}

function spawnParticles(emoji, count = 4) {
  for (let i = 0; i < count; i++) {
    setTimeout(() => {
      const el   = document.createElement('div');
      el.className = 'particle';
      el.textContent = emoji;
      el.style.left = (20 + Math.random() * 80) + 'px';
      el.style.top  = (60 + Math.random() * 20) + 'px';
      el.style.setProperty('--tx', (Math.random() * 40 - 20) + 'px');
      el.style.setProperty('--ty', (-40 - Math.random() * 30) + 'px');
      particles.appendChild(el);
      setTimeout(() => el.remove(), 1300);
    }, i * 200);
  }
}

// ════════════════════════════════════════════════════════
//  DASHBOARD
// ════════════════════════════════════════════════════════
function updateDashboard() {
  ['happy', 'hunger', 'hydration', 'energy'].forEach(k => {
    const v = Math.round(stats[k]);
    const bar = document.getElementById('bar-' + k);
    const val = document.getElementById('val-' + k);
    if (bar) bar.style.width = v + '%';
    if (val) val.textContent = v + '%';
  });
  const days = Math.floor((Date.now() - birthDate) / 86400000);
  const el   = document.getElementById('dash-age');
  if (el) el.textContent = `Age: Day ${days + 1}${days === 0 ? ' · Born today' : ''}`;
  const nm = document.getElementById('dash-name');
  if (nm) nm.textContent = catName;
}

document.getElementById('dash-close').addEventListener('click', () => {
  dashboard.classList.add('hidden');
});

// ════════════════════════════════════════════════════════
//  CONTEXT MENU ACTIONS
// ════════════════════════════════════════════════════════
function doAction(action) {
  contextMenu.classList.add('hidden');
  switch (action) {
    case 'feed':
      stats.hunger    = Math.min(100, stats.hunger    + 28);
      stats.happy     = Math.min(100, stats.happy     + 8);
      setState('eat');
      showSpeech('Nom nom nom~ 😋', 2800);
      spawnParticles('🍗', 3);
      break;

    case 'hydrate':
      stats.hydration = Math.min(100, stats.hydration + 28);
      stats.happy     = Math.min(100, stats.happy     + 5);
      setState('happy', 50);
      showSpeech('Ahh, refreshing! 💧', 2000);
      spawnParticles('💧', 3);
      break;

    case 'pet':
      stats.happy     = Math.min(100, stats.happy     + 18);
      stats.energy    = Math.min(100, stats.energy    + 5);
      setState('pet');
      showSpeech('Purrrr... ♡', 3000);
      spawnParticles('❤️', 5);
      idleCounter = 0;
      break;

    case 'groom':
      setState('groom');
      showSpeech('✨ Looking fabulous!', 2000);
      stats.happy     = Math.min(100, stats.happy     + 6);
      break;

    case 'bathe':
      setState('happy', 60);
      showSpeech('So fresh and clean! 🛁', 2000);
      stats.happy     = Math.min(100, stats.happy     + 10);
      spawnParticles('✨', 4);
      break;

    case 'chat':
      chatPanel.classList.toggle('hidden');
      if (!chatPanel.classList.contains('hidden')) {
        if (chatMessages.children.length === 0) {
          addChatMsg('Mrrrow! Hi there! I\'m Taun~ ♡ I missed you so much! 🐾', 'taun');
        }
        chatInput.focus();
      }
      break;

    case 'dashboard':
      updateDashboard();
      dashboard.classList.toggle('hidden');
      break;

    case 'quiet':
      quietMode = !quietMode;
      showSpeech(quietMode ? '🔇 Quiet mode on' : '🔊 Sound on!', 1800);
      break;

    case 'hide':
      hidden = !hidden;
      canvas.style.opacity = hidden ? '0' : '1';
      if (!hidden) showSpeech('Peek-a-boo! 👋', 1500);
      break;
  }
  updateDashboard();
}

// ════════════════════════════════════════════════════════
//  CLICK / RIGHT-CLICK EVENTS
// ════════════════════════════════════════════════════════
canvas.addEventListener('click', e => {
  contextMenu.classList.add('hidden');
  if (state !== 'startled') {
    setState('happy', 50);
    spawnParticles('❤️', 3);
    idleCounter = 0;
    if (Math.random() < 0.45) {
      const msgs = ['Meow! 😸', 'Pet me! ♡', 'Mrrrow~', '*purr*', 'Nyaa! 🐾', 'You noticed me!'];
      showSpeech(msgs[Math.floor(Math.random() * msgs.length)], 2000);
    }
  }
});

canvas.addEventListener('contextmenu', e => {
  e.preventDefault();
  const rect = canvas.getBoundingClientRect();
  let x = e.clientX - rect.left - window.screenX;
  let y = e.clientY - rect.top  - window.screenY;
  contextMenu.style.left = Math.max(0, x - 10) + 'px';
  contextMenu.style.top  = Math.max(0, y - 10) + 'px';
  contextMenu.classList.remove('hidden');
});

document.addEventListener('click', e => {
  if (!contextMenu.contains(e.target)) {
    contextMenu.classList.add('hidden');
  }
});

contextMenu.querySelectorAll('.cm-item').forEach(el => {
  el.addEventListener('click', () => doAction(el.dataset.action));
});

// ── Drag to move window ──────────────────────────────────
let dragging = false, dragStartX = 0, dragStartY = 0;
canvas.addEventListener('mousedown', e => {
  if (e.button !== 0) return;
  dragging   = true;
  dragStartX = e.screenX;
  dragStartY = e.screenY;
});
document.addEventListener('mousemove', e => {
  if (!dragging) return;
  const dx = e.screenX - dragStartX;
  const dy = e.screenY - dragStartY;
  api.moveWindow(dx, dy);
  dragStartX = e.screenX;
  dragStartY = e.screenY;
});
document.addEventListener('mouseup', () => { dragging = false; });

// Startle on rapid nearby click
let lastClick = 0;
document.addEventListener('mousedown', e => {
  const now = Date.now();
  if (now - lastClick < 300 && state !== 'startled') {
    setState('startled');
    showSpeech('Eek! 😱', 800);
  }
  lastClick = now;
});

// ════════════════════════════════════════════════════════
//  AI CHAT (Claude API)
// ════════════════════════════════════════════════════════
const ANTHROPIC_API_KEY = 'YOUR_ANTHROPIC_API_KEY_HERE'; // ← paste your key

const TAUN_SYSTEM = `You are Taun, a slim black-and-white tuxedo cat with a red collar and a small bell. You are playful, clingy, and affectionate. You speak in short cat-like messages with occasional "mrrrow", "nyaa", "purr", and "meow" sounds. You use lots of cat emojis (🐾❤️😸✨). You sometimes mention your red collar, your bell, or your desire to be petted. Keep responses to 1-3 short sentences. Never break character.`;

let chatHistory = [];

function addChatMsg(text, role) {
  const div = document.createElement('div');
  div.className = role === 'user' ? 'msg-user' : 'msg-taun';
  div.textContent = text;
  chatMessages.appendChild(div);
  chatMessages.scrollTop = chatMessages.scrollHeight;
}

async function sendChat() {
  const msg = chatInput.value.trim();
  if (!msg) return;
  chatInput.value = '';

  addChatMsg(msg, 'user');
  chatHistory.push({ role: 'user', content: msg });

  // Typing indicator
  const typing = document.createElement('div');
  typing.className = 'msg-typing';
  typing.textContent = 'Taun is thinking...';
  chatMessages.appendChild(typing);
  chatMessages.scrollTop = chatMessages.scrollHeight;

  try {
    const response = await fetch('https://api.anthropic.com/v1/messages', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'x-api-key': ANTHROPIC_API_KEY,
        'anthropic-version': '2023-06-01',
        'anthropic-dangerous-direct-browser-access': 'true',
      },
      body: JSON.stringify({
        model: 'claude-sonnet-4-6',
        max_tokens: 150,
        system: TAUN_SYSTEM,
        messages: chatHistory,
      }),
    });

    const data = await response.json();
    typing.remove();

    if (data.content && data.content[0]) {
      const reply = data.content[0].text;
      chatHistory.push({ role: 'assistant', content: reply });
      addChatMsg(reply, 'taun');

      // React to chat
      setState('happy', 50);
      spawnParticles('❤️', 2);
    } else {
      addChatMsg('*tilts head* Mrrrow? 🐾', 'taun');
    }
  } catch (err) {
    typing.remove();
    addChatMsg('*paws at screen* Meow? (API error 😿)', 'taun');
    console.error('Chat error:', err);
  }
}

document.getElementById('chat-send').addEventListener('click', sendChat);
document.getElementById('chat-close').addEventListener('click', () => chatPanel.classList.add('hidden'));
chatInput.addEventListener('keydown', e => { if (e.key === 'Enter') sendChat(); });

// ════════════════════════════════════════════════════════
//  ELECTRON IPC LISTENERS
// ════════════════════════════════════════════════════════
api.onLoadSave(data => {
  if (!data) return;
  Object.assign(stats, {
    happy:      data.happy      ?? 85,
    hunger:     data.hunger     ?? 72,
    hydration:  data.hydration  ?? 68,
    energy:     data.energy     ?? 90,
  });
  birthDate = data.birthDate ?? Date.now();
  catName   = data.name      ?? 'Taun';
  updateDashboard();
});

api.onOpenDashboard(() => {
  updateDashboard();
  dashboard.classList.toggle('hidden');
});

api.onToggleQuiet(val => { quietMode = val; });

// ── Bootstrap ────────────────────────────────────────────
api.getScreenSize().then(size => {
  screenW = size.width;
  screenH = size.height;
});

updateDashboard();
setState('idle', 200);
loop();

setTimeout(() => showSpeech('Mrow! I\'m Taun! ♡ 🐾', 2500), 800);
