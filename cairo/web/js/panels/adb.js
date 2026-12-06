// adb.js - Android fleet status
import { Panel } from "../panels/panel.js";
import { el, escapeHtml } from "../core/util.js";
import { getRpcClient } from "../core/api.js";

export class AdbPanel extends Panel {
  constructor(rpc) {
    super();
    this.rpc = rpc;
    this.build();
    this.bind();
  }

  build() {
    this.listEl = el("div", { class: "adb-devices", id: "adb-devices" });
    this.node = el("section", { class: "panel panel--tab" },
      el("div", { class: "panel__head" },
        el("h2", { class: "panel__title" }, "Android Fleet"),
        el("div", { class: "panel__actions" },
          el("button", { class: "btn btn--ghost", id: "adb-refresh" }, "Refresh")
        )
      ),
      el("div", { class: "panel__body adb-wrap" }, this.listEl)
    );
  }

  bind() {
    this.node.querySelector("#adb-refresh")?.addEventListener("click", () => this.refresh());
  }

  async mount() { await this.refresh(); }

  async refresh() {
    try {
      const devices = await this.rpc.adbList();
      this.render(devices);
    } catch (e) { console.error("adb refresh failed", e); }
  }

  render(devices) {
    this.listEl.innerHTML = "";
    if (!devices.length) {
      this.listEl.append(el("div", { class: "adb-empty" }, "No devices"));
      return;
    }
    for (const d of devices) {
      this.listEl.append(this.deviceCard(d));
    }
  }

  deviceCard(d) {
    const card = el("div", { class: "adb-card", "data-serial": d.serial });
    const battery = d.battery != null ? `${d.battery}%` : "?";
    const status = d.online ? "🟢 Online" : "🔴 Offline";
    card.innerHTML = `
      <div class="adb-header">
        <span class="adb-serial">${escapeHtml(d.serial)}</span>
        <span class="adb-status">${status}</span>
      </div>
      <div class="adb-meta">
        <span>Model: ${escapeHtml(d.model || "?")}</span>
        <span>Android: ${escapeHtml(d.android_version || "?")}</span>
        <span>Battery: ${battery}</span>
      </div>
    `;
    return card;
  }
}