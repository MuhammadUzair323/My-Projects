// Minimal panel base: owns a DOM node and the bus subscriptions it drops
// on destroy.

import { on as busOn } from "../core/bus.js";

export class Panel {
  constructor() {
    this.node = null;
    this._unsub = [];
  }

  /** Register a bus subscription; `destroy` cleans it up. */
  subscribe(name, fn) {
    this._unsub.push(busOn(name, fn));
  }

  /** Attach the panel body to a container; subclasses override. */
  mount(container) {
    container.append(this.node);
  }

  /** Tear down DOM + bus subscriptions. */
  destroy() {
    for (const off of this._unsub) {
      off();
    }
    this._unsub.length = 0;
    this.node?.remove();
    this.node = null;
  }
}
