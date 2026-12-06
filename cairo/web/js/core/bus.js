// Tiny publish/subscribe bus so panels and the canvas stay decoupled.

const listeners = new Map();

function ensure(name) {
  if (!listeners.has(name)) {
    listeners.set(name, new Set());
  }
  return listeners.get(name);
}

/** Subscribe to an event; returns an unsubscribe function. */
export function on(name, fn) {
  ensure(name).add(fn);
  return () => listeners.get(name)?.delete(fn);
}

/** Emit an event to all subscribers of `name`. */
export function emit(name, data) {
  for (const fn of listeners.get(name) ?? []) {
    try {
      fn(data);
    } catch (err) {
      console.error(`bus listener for ${name} failed:`, err);
    }
  }
}

/** Remove a specific listener. */
export function off(name, fn) {
  listeners.get(name)?.delete(fn);
}
