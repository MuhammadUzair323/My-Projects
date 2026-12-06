// Connection panel: mirrors the WsClient state into the existing DOM and the
// header status pill. Reuses fixed ids from index.html rather than building
// its own tree.

import { on } from "../core/bus.js";
import { stamp } from "../core/util.js";

export class ConnectionPanel {
  constructor(wsClient) {
    this.ws = wsClient;
    this.$ = (id) => document.getElementById(id);
    this.lastToken = "";
    this._off = [
      on("ws.status", this._onStatus),
      on("ws.frame", this._onFrame),
      on("ws.error", this._onError),
    ];
  }

  _onStatus = ({ state, rx }) => {
    this.$("conn-state").textContent = state;
    this.$("conn-rx").textContent = String(rx);
    this.$("status-label").textContent = state;
    this.$("status-pill").querySelector(".hud__dot").dataset.state =
      state === "open" ? "open" : state === "closed" ? "closed" : "idle";
    if (state === "open") {
      this.$("canvas-meta").textContent = "live";
    }
  };

  _onFrame = (obj) => {
    this.$("conn-pong").textContent = stamp();
    if (obj.type && obj.type !== "hud.hello") {
      this.$("canvas-meta").textContent = obj.type;
    }
  };

  _onError = ({ message }) => {
    this.$("conn-state").textContent = "error";
    this.$("status-label").textContent = "error";
    this.$("status-pill")
      .querySelector(".hud__dot")
      .setAttribute("data-state", "closed");
  };

  /** Show a freshly-minted token (shortened) when a connection is made. */
  showToken(token) {
    this.lastToken = token ? `${token.slice(0, 6)}…` : "—";
    this.$("conn-token").textContent = this.lastToken;
  }

  destroy() {
    for (const off of this._off) {
      off();
    }
    this._off.length = 0;
  }
}
