// panels/map-panel.js
export function registerPanels() {
  document.querySelectorAll('.panel-close').forEach(btn => {
    btn.addEventListener('click', (e) => {
      e.target.closest('.cairo-panel').remove();
    });
  });
}

// Map-specific behavior
export async function showMapPanel(data) {
  // Would use map-renderer.js here
}
