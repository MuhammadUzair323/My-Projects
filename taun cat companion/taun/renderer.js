// ════════════════════════════════════════════════════════
//  TAUN — Renderer  (Electron + Groq API)
// ════════════════════════════════════════════════════════

const canvas = document.getElementById('cat-canvas');
const ctx    = canvas.getContext('2d');
const W = 120, H = 140;

// ── Groq API config ──────────────────────────────────────
const GROQ_API_KEY = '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'; // ← paste from console.groq.com
const GROQ_MODEL   = 'meta-llama/llama-4-scout-17b-16e-instruct';          // fast & free tier friendly
const GROQ_URL     = 'https://api.groq.com/openai/v1/chat/completions';

// ── State ────────────────────────────────────────────────
const stats = { happy: 85, hunger: 72, hydration: 68, energy: 90 };
let birthDate = Date.now();
let catName   = 'Taun';

let state      = 'idle';
let stateTimer = 200;
let idleCounter = 0;

let catX = W / 2, targetX = W / 2;
let walkDir = 1;
let winX = 0, winY = 0;    // absolute window position on screen
let screenW = 1920, screenH = 1080;

// Animation ticks
let tick = 0, bodyBob = 0, tailAngle = 0, tailDir = 1;
let earTick = 0, groomPhase = 0, pawPhase = 0, purrPhase = 0;
let blinkTimer = 150, isBlinking = false;
let eyeOffX = 0, eyeOffY = 0;
let jawOpen = false;
let quietMode = false, catHidden = false;

// ── DOM refs ─────────────────────────────────────────────
const contextMenu  = document.getElementById('context-menu');
const dashboard    = document.getElementById('dashboard');
const chatPanel    = document.getElementById('chat-panel');
const speechBubble = document.getElementById('speech-bubble');
const particles    = document.getElementById('particles');
const chatMessages = document.getElementById('chat-messages');
const chatInput    = document.getElementById('chat-input');

// ── Electron API (graceful browser fallback) ─────────────
const api = window.electronAPI || {
  saveData: () => {}, moveWindow: () => {}, setSize: () => {},
  getWinPos: async () => [600, 800],
  getScreenSize: async () => ({ width: 1920, height: 1080 }),
  getCursorPos: async () => ({ x: 60, y: 60 }),
  onLoadSave: () => {}, onTrayAction: () => {},
  onToggleHide: () => {}, onToggleQuiet: () => {},
};

// ════════════════════════════════════════════════════════
//  DRAWING
// ════════════════════════════════════════════════════════
function drawCat() {
  ctx.clearRect(0, 0, W, H);
  if (catHidden) return;

  const bob    = state === 'sleep' ? 0 : Math.sin(bodyBob) * (isWalking() ? 2.5 : 1);
  const flip   = walkDir < 0;
  const grLift = state === 'groom'     ? Math.abs(Math.sin(groomPhase)) * 12 : 0;
  const pawLft = state === 'attention' ? Math.abs(Math.sin(pawPhase))   * 18 : 0;
  const shake  = state === 'pet'       ? Math.sin(purrPhase * 4) * 1.2        : 0;
  const jumpY  = state === 'startled'  ? Math.sin(tick * 0.8) * -6            : 0;

  ctx.save();
  ctx.translate(W / 2, 0);
  if (flip) ctx.scale(-1, 1);
  ctx.translate(-W / 2, 0);

  drawTail(bob);

  ctx.save(); ctx.translate(0, bob + jumpY); drawBody(grLift, pawLft); ctx.restore();
  ctx.save(); ctx.translate(shake, bob + jumpY); drawHead(); ctx.restore();

  ctx.restore();

  // Zzz outside flip
  if (state === 'sleep' && tick % 90 < 45) {
    ctx.font = '13px sans-serif';
    ctx.fillStyle = 'rgba(170,190,255,0.85)';
    ctx.fillText('z', 74, 14 + Math.sin(tick * 0.05) * 3);
  }
}

function isWalking() { return state === 'walk' || state === 'run'; }

function drawTail(bob) {
  const sway = Math.sin(tailAngle) * 14;
  const bx = W / 2 - 2, by = 108 + bob;
  ctx.beginPath();
  ctx.moveTo(bx, by);
  ctx.quadraticCurveTo(bx - 22 + sway, by - 10, bx - 18 + sway, by + 18);
  ctx.strokeStyle = '#1a1a1a'; ctx.lineWidth = 7; ctx.lineCap = 'round'; ctx.stroke();
  ctx.beginPath();
  ctx.arc(bx - 18 + sway, by + 20, 4, 0, Math.PI * 2);
  ctx.fillStyle = '#f0f0f0'; ctx.fill();
}

function drawBody(grLift, pawLft) {
  const cx = W / 2, cy = 85;
  // Black body
  ctx.beginPath(); ctx.ellipse(cx, cy, 22, 26, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#1a1a1a'; ctx.fill();
  // White chest
  ctx.beginPath(); ctx.ellipse(cx, cy + 5, 11, 18, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#f5f5f5'; ctx.fill();
  // Red collar
  ctx.beginPath(); ctx.arc(cx, cy - 17, 17, -2.4, -0.7);
  ctx.strokeStyle = '#dc2626'; ctx.lineWidth = 5; ctx.lineCap = 'round'; ctx.stroke();
  // Bell
  ctx.beginPath(); ctx.arc(cx, cy - 11, 3.5, 0, Math.PI * 2);
  ctx.fillStyle = '#fbbf24'; ctx.strokeStyle = '#b45309'; ctx.lineWidth = 0.8; ctx.fill(); ctx.stroke();

  const swing = isWalking() ? Math.sin(bodyBob * 2) * 7 : 0;

  // Left paw (raised when attention-seeking)
  ctx.save(); ctx.translate(0, -pawLft); drawPaw(cx - 14 + swing, cy + 26); ctx.restore();
  // Right paw (raised when grooming)
  ctx.save(); ctx.translate(0, -grLift); drawPaw(cx + 14 - swing, cy + 26); ctx.restore();
}

function drawPaw(x, y) {
  ctx.beginPath(); ctx.ellipse(x, y, 7, 5, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#1a1a1a'; ctx.fill();
  ctx.beginPath(); ctx.ellipse(x, y + 5, 5, 3, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#f5f5f5'; ctx.fill();
  ctx.strokeStyle = '#ccc'; ctx.lineWidth = 0.5;
  [-2, 0, 2].forEach(dx => {
    ctx.beginPath(); ctx.moveTo(x + dx, y + 4); ctx.lineTo(x + dx, y + 7); ctx.stroke();
  });
}

function drawHead() {
  const cx = W / 2, cy = 40;
  // Head
  ctx.beginPath(); ctx.ellipse(cx, cy, 21, 19, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#1a1a1a'; ctx.fill();
  // Forehead blaze
  ctx.beginPath(); ctx.ellipse(cx, cy - 10, 6, 8, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#eaeaea'; ctx.fill();
  // Muzzle
  ctx.beginPath(); ctx.ellipse(cx, cy + 8, 11, 9, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#f5f5f5'; ctx.fill();
  // Ears
  drawEar(cx - 13, cy - 14, -0.4);
  drawEar(cx + 13, cy - 14,  0.4);
  // Ear twitch
  if (Math.sin(earTick) > 0.85) {
    ctx.beginPath(); ctx.moveTo(cx - 13, cy - 19); ctx.lineTo(cx - 16, cy - 24);
    ctx.strokeStyle = '#1a1a1a'; ctx.lineWidth = 1.5; ctx.stroke();
  }
  drawEyes(cx, cy);
  // Nose
  ctx.beginPath(); ctx.ellipse(cx, cy + 12, 3.5, 2, 0, 0, Math.PI * 2);
  ctx.fillStyle = '#f9a8d4'; ctx.fill();
  drawMouth(cx, cy);
  drawWhiskers(cx, cy);
  // Groom paw
  if (state === 'groom') {
    const gy = cy + 5 - Math.abs(Math.sin(groomPhase)) * 12;
    ctx.beginPath(); ctx.arc(cx + 18, gy, 6, 0, Math.PI * 2);
    ctx.fillStyle = '#f5f5f5'; ctx.fill();
    ctx.beginPath(); ctx.ellipse(cx + 18, gy - 3, 4, 2, 0.3, 0, Math.PI * 2);
    ctx.fillStyle = '#f9a8d4'; ctx.fill();
  }
}

function drawEar(x, y, angle) {
  ctx.save(); ctx.translate(x, y); ctx.rotate(angle);
  ctx.beginPath(); ctx.moveTo(0,0); ctx.lineTo(-8,-16); ctx.lineTo(8,-2); ctx.closePath();
  ctx.fillStyle = '#1a1a1a'; ctx.fill();
  ctx.beginPath(); ctx.moveTo(0,-1); ctx.lineTo(-5,-12); ctx.lineTo(5,-3); ctx.closePath();
  ctx.fillStyle = 'rgba(249,168,212,0.6)'; ctx.fill();
  ctx.restore();
}

function drawEyes(cx, cy) {
  const lx = cx - 8, rx = cx + 8, ey = cy - 2;
  const isSleep    = state === 'sleep';
  const isHappy    = state === 'happy' || state === 'pet';
  const isStartled = state === 'startled';

  if (isSleep || isBlinking) {
    [lx, rx].forEach(ex => {
      ctx.beginPath(); ctx.arc(ex, ey, 7, Math.PI, 0);
      ctx.strokeStyle = '#333'; ctx.lineWidth = 2; ctx.stroke();
    });
    return;
  }
  if (isHappy) {
    [lx, rx].forEach(ex => {
      ctx.beginPath(); ctx.arc(ex, ey + 3, 6, Math.PI, 0);
      ctx.strokeStyle = '#222'; ctx.lineWidth = 2.5;
      ctx.fillStyle = 'rgba(100,200,150,0.15)'; ctx.fill(); ctx.stroke();
    });
    return;
  }
  const pupilH = isStartled ? 9 : 6;
  [lx, rx].forEach(ex => {
    ctx.beginPath(); ctx.ellipse(ex, ey, 8, 8, 0, 0, Math.PI * 2);
    ctx.fillStyle = '#b2dfdb'; ctx.fill();
    ctx.strokeStyle = '#333'; ctx.lineWidth = 0.8; ctx.stroke();
    ctx.beginPath(); ctx.ellipse(ex + eyeOffX, ey + eyeOffY * 0.4, 4.5, pupilH, 0, 0, Math.PI * 2);
    ctx.fillStyle = '#111'; ctx.fill();
    ctx.beginPath(); ctx.arc(ex + eyeOffX - 1.5, ey + eyeOffY * 0.4 - 2, 1.5, 0, Math.PI * 2);
    ctx.fillStyle = 'white'; ctx.fill();
  });
  if (isStartled) {
    ctx.beginPath();
    ctx.moveTo(lx-7,ey-10); ctx.lineTo(lx+7,ey-7);
    ctx.moveTo(rx-7,ey-7);  ctx.lineTo(rx+7,ey-10);
    ctx.strokeStyle = '#444'; ctx.lineWidth = 1.8; ctx.stroke();
  }
}

function drawMouth(cx, cy) {
  const my = cy + 16;
  ctx.beginPath();
  if (state === 'eat') {
    if (jawOpen) {
      ctx.arc(cx, my+1, 5, 0, Math.PI);
      ctx.fillStyle = '#c0392b'; ctx.fill(); return;
    }
    ctx.moveTo(cx-5,my); ctx.quadraticCurveTo(cx,my+5,cx+5,my);
  } else if (state === 'happy' || state === 'pet') {
    ctx.moveTo(cx-6,my-1); ctx.quadraticCurveTo(cx,my+6,cx+6,my-1);
    ctx.strokeStyle = '#666'; ctx.lineWidth = 1.3; ctx.lineCap = 'round'; ctx.stroke();
    ctx.beginPath(); ctx.moveTo(cx-2,my+4); ctx.quadraticCurveTo(cx,my+8,cx+2,my+4);
    ctx.fillStyle = '#f9a8d4'; ctx.fill(); return;
  } else if (state === 'startled') {
    ctx.arc(cx, my+2, 4, 0, Math.PI*2);
    ctx.fillStyle = '#c0392b'; ctx.fill(); return;
  } else if (state === 'sleep') {
    ctx.moveTo(cx-4,my+1); ctx.quadraticCurveTo(cx,my+3,cx+4,my+1);
  } else {
    ctx.moveTo(cx-5,my); ctx.quadraticCurveTo(cx,my+3,cx+5,my);
  }
  ctx.strokeStyle = '#666'; ctx.lineWidth = 1.3; ctx.lineCap = 'round'; ctx.stroke();
}

function drawWhiskers(cx, cy) {
  const wy = cy + 11;
  ctx.strokeStyle = 'rgba(220,220,220,0.7)'; ctx.lineWidth = 0.8;
  [[cx,wy,cx-30,wy-3],[cx,wy+3,cx-28,wy+4],[cx,wy,cx+30,wy-3],[cx,wy+3,cx+28,wy+4]]
    .forEach(([x1,y1,x2,y2]) => { ctx.beginPath(); ctx.moveTo(x1,y1); ctx.lineTo(x2,y2); ctx.stroke(); });
}

// ════════════════════════════════════════════════════════
//  ANIMATION LOOP
// ════════════════════════════════════════════════════════
function loop() {
  tick++;
  bodyBob   += 0.09 * (state==='run'?3:state==='walk'?2:1);
  tailAngle += 0.04 * tailDir; if (Math.abs(tailAngle)>0.85) tailDir*=-1;
  earTick   += 0.055; groomPhase+=0.11; pawPhase+=0.13; purrPhase+=0.16;
  if (state==='eat' && tick%12===0) jawOpen = !jawOpen;

  // Blink
  blinkTimer--;
  if (!isBlinking && blinkTimer<=0) {
    isBlinking=true; blinkTimer=130+Math.random()*90;
    setTimeout(()=>{ isBlinking=false; }, 100+Math.random()*60);
  }

  // Eye tracking (every 3 frames)
  if (tick%3===0) trackCursor();

  stateTimer--;
  if (stateTimer<=0) tickState();

  // Move cat
  if (isWalking()) {
    catX += (targetX-catX)*0.05*(state==='run'?4:2);
    if (Math.abs(catX-targetX)<2) catX=targetX;
  }

  // Auto-walk window across screen (Playful & Clingy — follows you)
  if (tick%180===0 && (state==='walk'||state==='run')) moveWindowTowardCursor();

  // Stat drain every 6 seconds
  if (tick%360===0) drainStats();

  drawCat();
  requestAnimationFrame(loop);
}

async function trackCursor() {
  try {
    const pos = await api.getCursorPos();
    eyeOffX = Math.max(-1,Math.min(1,(pos.x - W/2)/80)) * 3;
    eyeOffY = Math.max(-1,Math.min(1,(pos.y - 70)  /80)) * 2;
  } catch(_) {}
}

// Move the whole Electron window toward cursor (clingy behaviour!)
async function moveWindowTowardCursor() {
  try {
    const [wx, wy] = await api.getWinPos();
    const { width, height } = await api.getScreenSize();
    // Random walk with mild cursor attraction
    const nx = Math.max(0, Math.min(width  - W,  wx + (Math.random()*60-30)));
    const ny = Math.max(0, Math.min(height - H - 48, wy + (Math.random()*20-10)));
    api.moveWindow(Math.round(nx), Math.round(ny));
  } catch(_) {}
}

// ════════════════════════════════════════════════════════
//  STATE MACHINE
// ════════════════════════════════════════════════════════
function setState(s, dur) {
  state = s; stateTimer = dur || defDur(s);
  if (isWalking()) {
    walkDir  = Math.random()<0.5?1:-1;
    targetX  = Math.max(20, Math.min(W-20, W/2 + walkDir*(30+Math.random()*25)));
  }
  if (s==='startled') targetX = catX + (Math.random()>0.5?20:-20);
}

function defDur(s) {
  return {idle:180+Math.random()*120,walk:60+Math.random()*60,run:40+Math.random()*30,
    sleep:300+Math.random()*100,happy:60+Math.random()*40,pet:80+Math.random()*30,
    eat:90,groom:70+Math.random()*40,attention:50+Math.random()*30,startled:35}[s]||120;
}

function tickState() {
  idleCounter++;
  const r = Math.random();
  if (idleCounter>240) { setState('sleep'); showSpeech('*yawn* 😪',1800); idleCounter=0; return; }
  if (stats.hunger<20   && r<0.3) { setState('attention'); showSpeech('I\'m hungry... 🍗',2500); return; }
  if (stats.happy<20    && r<0.25){ setState('attention'); showSpeech('Notice me! 🥺',2500); return; }
  if (stats.hydration<20&&r<0.2)  { setState('attention'); showSpeech('I\'m thirsty! 💧',2500); return; }

  // Playful & Clingy personality weights
  if      (r<0.28) setState('walk');
  else if (r<0.42) setState('idle');
  else if (r<0.52) setState('attention');
  else if (r<0.60) setState('groom');
  else if (r<0.66) setState('run');
  else             setState('idle');

  if (Math.random()<0.12) {
    const lines=['Mrrrow~','Purrr...','*stretches*','Nyaa!','Play with me! 🐾','*blinks slowly*','Mrow?'];
    showSpeech(lines[Math.floor(Math.random()*lines.length)],2000);
  }
}

function drainStats() {
  stats.happy     = Math.max(0,stats.happy     - 0.8);
  stats.hunger    = Math.max(0,stats.hunger    - 0.5);
  stats.hydration = Math.max(0,stats.hydration - 0.6);
  stats.energy    = Math.max(0,stats.energy    - 0.3);
  updateDashboard();
  api.saveData({...stats, birthDate, name: catName});
}

// ════════════════════════════════════════════════════════
//  ACTIONS  (called from context menu OR tray)
// ════════════════════════════════════════════════════════
function doAction(action) {
  contextMenu.classList.add('hidden');
  switch(action) {
    case 'feed':
      stats.hunger = Math.min(100,stats.hunger+28); stats.happy=Math.min(100,stats.happy+8);
      setState('eat'); showSpeech('Nom nom nom~ 😋',2800); spawnParticles('🍗',3); idleCounter=0; break;
    case 'hydrate':
      stats.hydration=Math.min(100,stats.hydration+28); stats.happy=Math.min(100,stats.happy+5);
      setState('happy',50); showSpeech('Ahh, refreshing! 💧',2000); spawnParticles('💧',3); break;
    case 'pet':
      stats.happy=Math.min(100,stats.happy+18); stats.energy=Math.min(100,stats.energy+5);
      setState('pet'); showSpeech('Purrrr... ♡',3000); spawnParticles('❤️',5); idleCounter=0; break;
    case 'groom':
      setState('groom'); showSpeech('✨ Looking fabulous!',2000);
      stats.happy=Math.min(100,stats.happy+6); break;
    case 'bathe':
      setState('happy',60); showSpeech('So fresh and clean! 🛁',2000);
      stats.happy=Math.min(100,stats.happy+10); spawnParticles('✨',4); break;
    case 'chat':
      chatPanel.classList.toggle('hidden');
      if (!chatPanel.classList.contains('hidden')) {
        if(!chatMessages.children.length) addChatMsg('Mrrrow! Hi! I\'m Taun~ ♡ I missed you! 🐾','taun');
        chatInput.focus();
      }
      break;
    case 'dashboard':
      updateDashboard(); dashboard.classList.toggle('hidden'); break;
    case 'quiet':
      quietMode=!quietMode; showSpeech(quietMode?'🔇 Quiet mode on':'🔊 Sound on!',1800); break;
    case 'hide':
      catHidden=!catHidden; canvas.style.opacity=catHidden?'0':'1';
      if(!catHidden) showSpeech('Peek-a-boo! 👋',1500); break;
    case 'settings':
      // Future: open a settings panel
      showSpeech('Settings coming soon! ⚙️',2000); break;
  }
  updateDashboard();
}

// ════════════════════════════════════════════════════════
//  DASHBOARD
// ════════════════════════════════════════════════════════
function updateDashboard() {
  ['happy','hunger','hydration','energy'].forEach(k => {
    const v = Math.round(stats[k]);
    const b = document.getElementById('bar-'+k); if(b) b.style.width=v+'%';
    const l = document.getElementById('val-'+k); if(l) l.textContent=v+'%';
  });
  const days = Math.floor((Date.now()-birthDate)/86400000);
  const ag=document.getElementById('dash-age'); if(ag) ag.textContent=`Age: Day ${days+1}${days===0?' · Born today':''}`;
  const nm=document.getElementById('dash-name'); if(nm) nm.textContent=catName;
}
document.getElementById('dash-close').addEventListener('click',()=>dashboard.classList.add('hidden'));

// ════════════════════════════════════════════════════════
//  SPEECH / PARTICLES
// ════════════════════════════════════════════════════════
let speechTO;
function showSpeech(msg,dur=2000) {
  speechBubble.textContent=msg; speechBubble.classList.remove('hidden');
  clearTimeout(speechTO); speechTO=setTimeout(()=>speechBubble.classList.add('hidden'),dur);
}

function spawnParticles(emoji,count=4) {
  for(let i=0;i<count;i++) setTimeout(()=>{
    const el=document.createElement('div'); el.className='particle'; el.textContent=emoji;
    el.style.left=(20+Math.random()*80)+'px'; el.style.top=(60+Math.random()*20)+'px';
    el.style.setProperty('--tx',(Math.random()*40-20)+'px');
    el.style.setProperty('--ty',(-40-Math.random()*30)+'px');
    particles.appendChild(el); setTimeout(()=>el.remove(),1300);
  },i*200);
}

// ════════════════════════════════════════════════════════
//  CLICK / DRAG EVENTS
// ════════════════════════════════════════════════════════
canvas.addEventListener('click', e => {
  contextMenu.classList.add('hidden');
  if(state!=='startled'){
    setState('happy',50); spawnParticles('❤️',3); idleCounter=0;
    if(Math.random()<0.45){
      const m=['Meow! 😸','Pet me! ♡','Mrrrow~','*purr*','Nyaa! 🐾','You noticed me!'];
      showSpeech(m[Math.floor(Math.random()*m.length)],2000);
    }
  }
});

canvas.addEventListener('contextmenu', e => {
  e.preventDefault();
  const rect=canvas.getBoundingClientRect();
  contextMenu.style.left=Math.max(0,e.clientX-rect.left-10)+'px';
  contextMenu.style.top =Math.max(0,e.clientY-rect.top -10)+'px';
  contextMenu.classList.remove('hidden');
});

document.addEventListener('click',e=>{ if(!contextMenu.contains(e.target)) contextMenu.classList.add('hidden'); });
contextMenu.querySelectorAll('.cm-item').forEach(el=>el.addEventListener('click',()=>doAction(el.dataset.action)));

// Drag window
let dragging=false, dragSX=0, dragSY=0, dragWX=0, dragWY=0;
canvas.addEventListener('mousedown',async e=>{
  if(e.button!==0)return;
  dragging=true; dragSX=e.screenX; dragSY=e.screenY;
  [dragWX,dragWY]=await api.getWinPos();
});
document.addEventListener('mousemove',e=>{
  if(!dragging)return;
  api.moveWindow(dragWX+(e.screenX-dragSX), dragWY+(e.screenY-dragSY));
});
document.addEventListener('mouseup',()=>dragging=false);

// Startle on rapid double-click
let lastClick=0;
canvas.addEventListener('mousedown',()=>{
  const now=Date.now();
  if(now-lastClick<300&&state!=='startled'){ setState('startled'); showSpeech('Eek! 😱',800); }
  lastClick=now;
});

// ════════════════════════════════════════════════════════
//  AI CHAT  — Groq API (OpenAI-compatible endpoint)
// ════════════════════════════════════════════════════════
const TAUN_SYSTEM = `You are Taun, a slim black-and-white tuxedo cat with a red collar and a tiny bell charm. You are playful, clingy, and very affectionate — you hate being ignored. Speak in short cat-like sentences. Occasionally use "mrrrow", "nyaa", "purr", "meow". Use cat emojis (🐾❤️😸✨🐱). Sometimes mention your red collar or bell. Maximum 2 short sentences per reply. Never break character.`;

let chatHistory = [];

function addChatMsg(text,role) {
  const div=document.createElement('div');
  div.className=role==='user'?'msg-user':'msg-taun';
  div.textContent=text;
  chatMessages.appendChild(div);
  chatMessages.scrollTop=chatMessages.scrollHeight;
}

async function sendChat() {
  const msg=chatInput.value.trim(); if(!msg)return;
  chatInput.value='';
  addChatMsg(msg,'user');
  chatHistory.push({role:'user',content:msg});

  const typing=document.createElement('div');
  typing.className='msg-typing'; typing.textContent='Taun is thinking...';
  chatMessages.appendChild(typing); chatMessages.scrollTop=chatMessages.scrollHeight;

  try {
    const res = await fetch(GROQ_URL, {
      method:'POST',
      headers:{ 'Content-Type':'application/json', 'Authorization':`Bearer ${GROQ_API_KEY}` },
      body: JSON.stringify({
        model: GROQ_MODEL,
        max_tokens: 100,
        messages: [
          { role:'system', content:TAUN_SYSTEM },
          ...chatHistory.slice(-10)   // keep last 10 turns for context
        ]
      })
    });
    const data = await res.json();
    typing.remove();
    const reply = data.choices?.[0]?.message?.content ?? '*tilts head* Mrrrow? 🐾';
    chatHistory.push({role:'assistant',content:reply});
    addChatMsg(reply,'taun');
    setState('happy',50); spawnParticles('❤️',2);
  } catch(err) {
    typing.remove();
    addChatMsg('*paws at screen* Meow? (Check Groq API key 😿)','taun');
    console.error('Groq error:',err);
  }
}

document.getElementById('chat-send').addEventListener('click',sendChat);
document.getElementById('chat-close').addEventListener('click',()=>chatPanel.classList.add('hidden'));
chatInput.addEventListener('keydown',e=>{ if(e.key==='Enter') sendChat(); });

// ════════════════════════════════════════════════════════
//  ELECTRON IPC — tray & save/load
// ════════════════════════════════════════════════════════
api.onLoadSave(data=>{
  if(!data)return;
  Object.assign(stats,{
    happy:data.happy??85, hunger:data.hunger??72,
    hydration:data.hydration??68, energy:data.energy??90
  });
  birthDate=data.birthDate??Date.now(); catName=data.name??'Taun';
  updateDashboard();
});

api.onTrayAction(action => doAction(action));

api.onToggleHide(val=>{
  catHidden=val; canvas.style.opacity=catHidden?'0':'1';
});

api.onToggleQuiet(val=>{ quietMode=val; });

// ── Bootstrap ─────────────────────────────────────────
api.getScreenSize().then(s=>{ screenW=s.width; screenH=s.height; });
updateDashboard();
setState('idle',200);
loop();
setTimeout(()=>showSpeech('Mrow! I\'m Taun! ♡ 🐾',2500),800);