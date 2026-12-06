// WebSocket client for the HUD. Fetches a one-time token, opens the socket
// on the upgrade URL, correlates request/response by req_id, and drives the
// auto-reconnect loop. Emits bus events for every panel that cares.

import { fetchConfig, fetchToken, wsUrl } from "./config.js";
import { emit } from "./bus.js";
import { uid } from "./util.js";

const STATES = ["idle", "connecting", "open", "closed"];

export class WsClient {
  constructor() {
    this.state = "idle";
    this.socket = null;
    this.config = null;
    this.rx = 0;
    this._lastFrame = null;
    this._pending = new Map(); // req_id -> { resolve, reject, timer }
    this._reconnect = null;
    this._intentionalClose = false;
  }

  /** Begin the connect -> handshake -> open flow. Idempotent. */
  async connect() {
    if (this.state === "connecting" || this.state === "open") {
      return;
    }
    this._intentionalClose = false;
    this._setState("connecting");
    try {
      this.config = await fetchConfig();
      const token = await fetchToken();
      const url = wsUrl(this.config);
      emit("ws.token", { token });
      this.socket = new WebSocket(`${url}?token=${encodeURIComponent(token)}`);
      this._bind();
    } catch (err) {
      this._setState("closed");
      emit("ws.error", { message: `connect failed: ${err.message}` });
      this._scheduleReconnect();
    }
  }

  _bind() {
    const s = this.socket;
    s.onopen = () => {
      this._setState("open");
      this.send({ type: "hud.hello", payload: { at: Date.now() } });
    };
    s.onmessage = (ev) => this._onMessage(ev);
    s.onclose = () => {
      this._setState("closed");
      this._rejectPending("connection closed");
      this._scheduleReconnect();
    };
    s.onerror = () => {
      emit("ws.error", { message: "socket error" });
    };
  }

  _onMessage(ev) {
    let obj;
    try {
      obj = JSON.parse(ev.data);
    } catch {
      return; // non-JSON payload; ignore
    }
    this.rx += 1;
    this._lastFrame = obj;
    emit("ws.frame", obj);

    if (obj.req_id && this._pending.has(obj.req_id)) {
      const entry = this._pending.get(obj.req_id);
      this._pending.delete(obj.req_id);
      clearTimeout(entry.timer);
      entry.resolve(obj);
    }
  }

  /** Fire-and-forget JSON frame. */
  send(obj) {
    if (this.socket?.readyState === WebSocket.OPEN) {
      this.socket.send(JSON.stringify(obj));
    }
  }

  /**
   * Send a request and await the matching response, keyed by req_id.
   * Resolves to the response frame; rejects on timeout or close.
   */
  request(type, payload = {}, timeoutMs = 5000) {
    const req_id = uid();
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this._pending.delete(req_id);
        reject(new Error(`request ${type} timed out`));
      }, timeoutMs);
      this._pending.set(req_id, { resolve, reject, timer });
      this.send({ type, payload, req_id });
    });
  }

  /** Close the socket intentionally (no reconnect). */
  close() {
    this._intentionalClose = true;
    if (this._reconnect) {
      clearTimeout(this._reconnect);
      this._reconnect = null;
    }
    this.socket?.close(1000);
    this._rejectPending("client closed");
  }

  get lastFrame() {
    return this._lastFrame;
  }

  _rejectPending(reason) {
    for (const [id, entry] of this._pending) {
      clearTimeout(entry.timer);
      entry.reject(new Error(reason));
      this._pending.delete(id);
    }
  }

  _scheduleReconnect() {
    if (this._intentionalClose || this._reconnect) {
      return;
    }
    this._reconnect = setTimeout(() => {
      this._reconnect = null;
      this.connect();
    }, 2000);
  }

  _setState(next) {
    if (STATES.indexOf(next) < 0) {
      return;
    }
    this.state = next;
    emit("ws.status", { state: next, rx: this.rx });
  }
}

export const wsStates = STATES;
