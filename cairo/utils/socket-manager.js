// utils/socket-manager.js
import { handlePanelData } from './theme-toggler.js';

export function connectWebSocket() {
  const ws = new WebSocket(`ws://${location.host}/cairo/ws`);
  
  ws.onopen = () => console.log('WebSocket connected');
  
  ws.onmessage = (event) => {
    try {
      const data = JSON.parse(event.data);
      if (data.panel) {
        // Example panel handling
        const panelHandlers = {
          map: createMapPanel,
          weather: createWeatherPanel
        };
        
        const handler = panelHandlers[data.panel.type];
        if (handler) {
          const panel = handler(data.panel);
          document.body.appendChild(panel);
          animatePanel(panel);
        }
      }
    } catch (err) {
      console.error('WS Error:', err);
    }
  };
}

// Simple panel factory
function createMapPanel(data) {
  const p = document.createElement('div');
  p.className = 'cairo-panel';
  p.innerHTML = `
    <div class="panel-eyebrow">MAP</div>
    <div class="panel-title">${data.location}</div>
    <div class="panel-sub">${data.population}</div>
    <button class="panel-close">✕</button>
  `;
  return p;
}

async function animatePanel(panel) {
  panel.style.opacity = '1';
  panel.style.transform = 'translateY(-3px)';
}
