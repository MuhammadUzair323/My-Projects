// metrics.js - metrics & audit panel with sparkline
import { Panel } from "../panels/panel.js";
import { on } from "../core/bus.js";
import { el, escapeHtml } from "../core/util.js";
import { getRpcClient } from "../core/api.js";
import { sparkline } from "../core/chart.js";

export class MetricsPanel extends Panel {
  constructor(rpc) {
    super();
    this.rpc = rpc;
    this.build();
    this.bind();
  }

  build() {
    this.summaryEl = el("div", { class: "metrics-summary", id: "metrics-summary" });
    this.auditEl = el("div", { class: "audit-feed", id: "audit-feed" });
    this.canvas = el("canvas", { id: "metrics-sparkline", width: "400", height: "120" });
    this.autoCb = el("input", { type: "checkbox", id: "metrics-auto" });

    this.node = el("section", { class: "panel panel--tab" },
      el("div", { class: "panel__head" },
        el("h2", { class: "panel__title" }, "Metrics & Audit"),
        el("div", { class: "panel__actions" },
          el("button", { class: "btn btn--ghost", id: "metrics-refresh" }, "Refresh"),
          el("label", { class: "checkbox" }, this.autoCb, " Auto")
        )
      ),
      el("div", { class: "panel__body metrics-wrap" },
        this.summaryEl,
        el("div", { class: "metrics-charts" }, this.canvas),
        this.auditEl
      )
    );
  }

  bind() {
    this.node.querySelector("#metrics-refresh")?.addEventListener("click", () => this.refresh());
    this.autoCb.addEventListener("change", () => {
      if (this.autoCb.checked) this.startAuto();
      else this.stopAuto();
    });
    on("ws.frame", (frame) => {
      if (frame.type === "metrics.update" && frame.payload) {
        this.updateMetrics(frame.payload);
      }
    });
  }

  async mount() {
    await this.refresh();
    if (this.autoCb.checked) this.startAuto();
  }

  autoTimer = null;
  startAuto() { this.stopAuto(); this.autoTimer = window.setInterval(() => this.refresh(), 15000); }
  stopAuto() { if (this.autoTimer) { clearInterval(this.autoTimer); this.autoTimer = null; } }

  async refresh() {
    try {
      const data = await this.rpc.metricsGet();
      this.updateMetrics(data);
    } catch (e) { console.error("metrics refresh failed", e); }
  }

  updateMetrics(data) {
    this.history.push(data?.audit?.events_last_minute || 0);
    if (this.history.length > 60) this.history.shift();
    sparkline(this.canvas, this.history, "#46e0b0");

    this.summaryEl.innerHTML = "";
    const sections = [
      { label: "Audit", value: data?.audit?.total_events || 0 },
      { label: "RAG", value: data?.rag?.documents || 0 },
      { label: "Knowledge", value: data?.knowledge?.nodes || 0 },
      { label: "Routines", value: data?.routines?.active || 0 },
      { label: "Snippets", value: data?.snippets?.total || 0 },
      { label: "Rules", value: data?.rules?.total || 0 },
      { label: "Tasks", value: data?.tasks?.total || 0 },
      { label: "Context", value: data?.context?.tokens || 0 },
    ];
    for (const s of sections) {
      this.summaryEl.append(el("div", { class: "metric-item" },
        el("span", { class: "metric-label" }, s.label),
        el("span", { class: "metric-value" }, String(s.value))
      ));
    }

    // audit feed
    const events = data?.audit?.recent_events || [];
    this.auditEl.innerHTML = "";
    if (!events.length) {
      this.auditEl.append(el("div", { class: "audit-empty" }, "No recent events"));
    } else {
      for (const e of events.slice(0, 20)) {
        this.auditEl.append(el("div", { class: `audit-line ${e.ok ? "ok" : "err"}` },
          el("span", { class: "audit-time" }, new Date(e.ts * 1000).toLocaleTimeString()),
          el("span", { class: "audit-method" }, e.method),
          el("span", { class: "audit-status" }, e.ok ? "✅" : "❌"),
          el("span", { class: "audit-params" }, JSON.stringify(e.params).slice(0, 80))
        ));
      }
    }
  }
}