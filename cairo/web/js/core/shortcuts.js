// shortcuts.js - global keyboard registry
const handlers = new Map();

function normalize(e) {
  const parts = [];
  if (e.ctrlKey || e.metaKey) parts.push("Ctrl");
  if (e.shiftKey) parts.push("Shift");
  if (e.altKey) parts.push("Alt");
  if (e.key.length === 1) parts.push(e.key.toUpperCase());
  else parts.push(e.key);
  return parts.join("+");
}

export function register(key, handler, description = "") {
  handlers.set(key.toLowerCase(), { handler, description });
}

export function unregister(key) {
  handlers.delete(key.toLowerCase());
}

export function list() {
  return Array.from(handlers.entries()).map(([k, v]) => ({ key: k, description: v.description }));
}

document.addEventListener("keydown", (e) => {
  const norm = normalize(e).toLowerCase();
  const entry = handlers.get(norm);
  if (entry) {
    e.preventDefault();
    entry.handler(e);
  }
});

export function helpModal() {
  const items = list();
  const lines = items.map(i => `${i.key.padEnd(18)} ${i.description}`).join("\n");
  alert("Keyboard Shortcuts:\n\n" + lines);
}