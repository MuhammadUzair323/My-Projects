// chat.js - streaming chat console with correlation
import { Panel } from "../panels/panel.js";
import { on, emit } from "../core/bus.js";
import { el, stamp, uid } from "../core/util.js";
import { getRpcClient } from "../core/api.js";
import { WsClient } from "../core/ws.js";

export class ChatPanel extends Panel {
  constructor(ws) {
    super();
    this.ws = ws;
    this.rpc = getRpcClient(ws);
    this.build();
    this.bind();
  }

  build() {
    this.messagesEl = el("div", { class: "chat-messages" });
    this.inputEl = el("input", { type: "text", placeholder: "Message… (Enter=send, Shift+Enter=newline)", autocomplete: "off" });
    this.formEl = el("form", { class: "chat-input-row" },
      this.inputEl,
      el("button", { type: "submit", class: "btn" }, "Send")
    );
    this.node = el("section", { class: "panel panel--tab" },
      el("div", { class: "panel__head" },
        el("h2", { class: "panel__title" }, "Chat"),
        el("span", { class: "panel__meta", id: "chat-meta" }, "disconnected")
      ),
      el("div", { class: "panel__body chat-wrap" },
        this.messagesEl,
        this.formEl
      )
    );
  }

  bind() {
    this.formEl.addEventListener("submit", (e) => {
      e.preventDefault();
      const text = this.inputEl.value.trim();
      if (!text) return;
      this.send(text);
      this.inputEl.value = "";
    });

    // WS frames for chat.reply (async response)
    on("ws.frame", (frame) => {
      if (frame.type === "chat.reply" && frame.payload) {
        this.handleReply(frame.payload);
      } else if (frame.type === "chat.ack" && frame.payload) {
        this.handleAck(frame.payload);
      }
    });

    on("ws.status", ({ state }) => {
      const meta = this.node.querySelector("#chat-meta");
      if (meta) meta.textContent = state === "open" ? "connected" : state;
    });
  }

  async send(text) {
    const tempId = uid();
    this.addMessage({ role: "user", content: text, tempId, pending: true });
    try {
      const resp = await this.rpc.chatSend(text, this.sessionId || undefined);
      if (resp.accepted) {
        this.sessionId = resp.turnId;
        this.pending.set(resp.turnId, { sentAt: Date.now(), text });
        this.updateMessage(tempId, { pending: false, turnId: resp.turnId });
      } else {
        this.addMessage({ role: "assistant", content: "⚠️ Not accepted", error: true });
      }
    } catch (err) {
      this.addMessage({ role: "assistant", content: `⚠️ Error: ${err}`, error: true });
    }
  }

  handleAck(payload) {
    if (payload.turn_id) {
      const entry = this.pending.get(payload.turn_id);
      if (entry) {
        entry.sentAt = Date.now();
      }
    }
  }

  handleReply(payload) {
    const turnId = payload.turn_id;
    const entry = this.pending.get(turnId);
    const latency = entry ? Date.now() - entry.sentAt : null;
    this.addMessage({
      role: "assistant",
      content: payload.text,
      turnId,
      latency,
      provider: payload.provider,
      level: payload.level,
    });
    this.pending.delete(turnId);
  }

  addMessage(msg) {
    const div = document.createElement("div");
    div.className = `chat-msg chat-msg--${msg.role}${msg.error ? " chat-msg--error" : ""}`;
    div.dataset.tempId = msg.tempId || "";
    div.dataset.turnId = msg.turnId || "";
    const meta = [];
    if (msg.latency) meta.push(`${msg.latency}ms`);
    if (msg.provider) meta.push(msg.provider);
    if (msg.level) meta.push(msg.level);
    div.innerHTML = `
      <span class="chat-msg__role">${msg.role}</span>
      <span class="chat-msg__meta">${meta.join(" · ")}</span>
      <pre class="chat-msg__text">${escapeHtml(msg.content)}</pre>
    `;
    this.messagesEl.appendChild(div);
    this.messagesEl.scrollTop = this.messagesEl.scrollHeight;
  }

  updateMessage(tempId, patch) {
    const el = this.messagesEl.querySelector(`[data-temp-id="${tempId}"]`);
    if (el) {
      if (patch.turnId) el.dataset.turnId = patch.turnId;
      if (patch.pending === false) el.classList.remove("chat-msg--pending");
    }
  }
}

function escapeHtml(s) {
  return s.replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}