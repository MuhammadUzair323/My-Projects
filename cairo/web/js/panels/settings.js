// settings.js - settings & diagnostics panel
import { Panel } from "../panels/panel.js";
import { el, escapeHtml } from "../core/util.js";
import { getRpcClient } from "../core/api.js";

export class SettingsPanel extends Panel {
  constructor(rpc) {
    super();
    this.rpc = rpc;
    this.build();
    this.bind();
  }

  build() {
    this.diagEl = el("pre", { class: "diag-output", id: "diag-output" });
    this.configEl = el("pre", { class: "diag-output", id: "config-output" });

    this.node = el("section", { class: "panel panel--tab" },
      el("div", { class: "panel__head" },
        el("h2", { class: "panel__title" }, "Settings & Diagnostics")
      ),
      el("div", { class: "panel__body settings-wrap" },
        el("div", { class: "settings-section" },
          el("h3", {}, "Connection"),
          el("div", { class: "kv" }, el("span", {}, "WS Host"), el("span", { id: "cfg-ws-host" }, "—")),
          el("div", { class: "kv" }, el("span", {}, "WS Port"), el("span", { id: "cfg-ws-port" }, "—")),
          el("div", { class: "kv" }, el("span", {}, "Heartbeat"), el("span", { id: "cfg-heartbeat" }, "—"))
        ),
        el("div", { class: "settings-section" },
          el("h3", {}, "Diagnostics"),
          el("button", { class: "btn", id: "settings-diag" }, "Run Diagnostics"),
          this.diagEl
        ),
        el("div", { class: "settings-section" },
          el("h3", {}, "Config Audit"),
          el("button", { class: "btn", id: "settings-config-audit" }, "Show Safe Config"),
          this.configEl
        )
      )
    );
  }

  bind() {
    this.node.querySelector("#settings-diag")?.addEventListener("click", () => this.runDiag());
    this.node.querySelector("#settings-config-audit")?.addEventListener("click", () => this.showConfig());
  }

  async mount() {
    try {
      const cfg = await this.rpc.settingsGet();
      this.node.querySelector("#cfg-ws-host").textContent = cfg.host || "—";
      this.node.querySelector("#cfg-ws-port").textContent = String(cfg.ws_port || "—");
      this.node.querySelector("#cfg-heartbeat").textContent = String(cfg.ws_heartbeat_interval || "—");
    } catch (e) { console.error("settings mount failed", e); }
  }

  async runDiag() {
    this.diagEl.textContent = "Running diagnostics…";
    try {
      const resp = await this.rpc.call("diagnostics.run", {});
      this.diagEl.textContent = JSON.stringify(resp.payload, null, 2);
    } catch (e) {
      this.diagEl.textContent = "Error: " + e;
    }
  }

  async showConfig() {
    this.configEl.textContent = "Loading…";
    try {
      const resp = await this.rpc.call("settings.get", {});
      const safe = { ...resp.payload };
      if (safe.groq_api_key) safe.groq_api_key = "***";
      this.configEl.textContent = JSON.stringify(safe, null, 2);
    } catch (e) {
      this.configEl.textContent = "Error: " + e;
    }
  }
}