// app.js - Core application entry point
import { registerPanels } from './panels/map-panel.js';
import { startOrb } from './canvas/orb-context.js';
import { connectWebSocket } from './utils/socket-manager.js';

// Initialize the Cairo Orbi canvas
window.addEventListener('DOMContentLoaded', () => {
  // Start central orb rendering
  startOrb(document.getElementById('cairo-orb-canvas'));
  
  // Register panel handlers (weather, map, etc.)
  registerPanels();
  
  // Connect to Python server via WebSocket
  connectWebSocket();
});
