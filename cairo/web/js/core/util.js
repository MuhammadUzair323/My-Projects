// Small DOM + id helpers shared across the HUD.

/** Fresh correlation id for request/response matching. */
export function uid() {
  if (globalThis.crypto && crypto.randomUUID) {
    return crypto.randomUUID();
  }
  // Fallback (no crypto): 16 random hex-ish bytes.
  let out = "";
  for (let i = 0; i < 16; i += 1) {
    out += Math.floor(Math.random() * 0x10000)
      .toString(16)
      .padStart(4, "0");
  }
  return out;
}

/** Create an element with attributes, classes and children. */
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value == null) {
      continue;
    }
    if (key === "class") {
      node.className = value;
    } else if (key === "dataset") {
      Object.assign(node.dataset, value);
    } else if (key.startsWith("on")) {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else {
      node.setAttribute(key, value);
    }
  }
  for (const child of children.flat()) {
    node.append(child);
  }
  return node;
}

/** Clamp a number into [lo, hi]. */
export function clamp(value, lo, hi) {
  return Math.max(lo, Math.min(hi, value));
}

/** HH:MM:SS timestamp for log lines. */
export function stamp() {
  return new Date().toISOString().slice(11, 19);
}
