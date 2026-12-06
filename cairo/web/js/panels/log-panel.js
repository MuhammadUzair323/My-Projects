// Event log: appends a line for every inbound WS frame and local bus event
// to the existing #log-list. Bounded so the DOM does not grow unbounded.

import { on, emit } from "../core/bus.js";
import { el, stamp } from "../core/util.js";

const MAX_LINES = 200;

export class LogPanel {
  constructor() {
    this.list = document.getElementById("log-list");
    this._empty = el("div", { class: "log-empty" }, "no events yet");
    this.list.append(this._empty);
    this._off = [
      on("ws.frame", (obj) => this.add(obj.type || "frame", obj)),
      on("hud.log", ({ message, kind }) => this.add(kind || "log", message)),
    ];
    document.getElementById("btn-clear")
      .addEventListener("click", () => this.clear());
  }

  add(type, body, isError = false) {
    this._empty.remove();
    const line = el(
      "div",
      { class: `log-line${isError ? " log-line--error" : ""}` },
      el("span", { class: "log-line__ts" }, stamp()),
      el("span", { class: "log-line__type" }, String(type)),
      el("span", { class: "log-line__body" }, this._renderBody(body)),
    );
    this.list.append(line);
    while (this.list.children.length > MAX_LINES) {
      this.list.firstElementChild.remove();
    }
    this.list.scrollTop = this.list.scrollHeight;
  }

  _renderBody(body) {
    if (body && typeof body === "object") {
      try {
        return JSON.stringify(body);
      } catch {
        return String(body);
      }
    }
    return String(body ?? "");
  }

  clear() {
    for (const child of [...this.list.children]) {
      child.remove();
    }
    this.list.append(this._empty);
  }

  destroy() {
    for (const off of this._off) {
      off();
    }
    this._off.length = 0;
  }
}
