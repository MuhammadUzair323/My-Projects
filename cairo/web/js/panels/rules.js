// rules.js - automation rule builder
import { Panel } from "../panels/panel.js";
import { el, escapeHtml } from "../core/util.js";
import { getRpcClient } from "../core/api.js";

export class RulesPanel extends Panel {
  constructor(rpc) {
    super();
    this.rpc = rpc;
    this.build();
    this.bind();
  }

  build() {
    this.listEl = el("div", { class: "rules-list", id: "rules-list" });
    this.node = el("section", { class: "panel panel--tab" },
      el("div", { class: "panel__head" },
        el("h2", { class: "panel__title" }, "Automation Rules"),
        el("div", { class: "panel__actions" },
          el("button", { class: "btn btn--ghost", id: "rules-refresh" }, "Refresh"),
          el("button", { class: "btn btn--ghost", id: "rules-new" }, "New Rule")
        )
      ),
      el("div", { class: "panel__body rules-wrap" }, this.listEl)
    );
  }

  bind() {
    this.node.querySelector("#rules-refresh")?.addEventListener("click", () => this.refresh());
    this.node.querySelector("#rules-new")?.addEventListener("click", () => this.newRule());
  }

  async mount() { await this.refresh(); }

  async refresh() {
    try {
      const items = await this.rpc.rulesList();
      this.render(items);
    } catch (e) { console.error("rules refresh failed", e); }
  }

  render(items) {
    this.listEl.innerHTML = "";
    if (!items.length) {
      this.listEl.append(el("div", { class: "rules-empty" }, "No rules"));
      return;
    }
    for (const r of items) {
      this.listEl.append(this.ruleCard(r));
    }
  }

  ruleCard(r) {
    const card = el("div", { class: "rule-card", "data-id": r.id });
    const trigger = r.trigger ? `${r.trigger.type}:${r.trigger.spec || ""}` : "—";
    card.innerHTML = `
      <div class="rule-header">
        <span class="rule-title">${escapeHtml(r.name || r.id)}</span>
        <span class="rule-enabled">${r.enabled ? "✅" : "⏸"}</span>
      </div>
      <div class="rule-meta">
        <span class="rule-trigger">Trigger: ${escapeHtml(trigger)}</span>
        <span class="rule-actions">Actions: ${(r.actions || []).map(a => a.type).join(", ")}</span>
      </div>
    `;
    card.addEventListener("click", () => this.editRule(r));
    return card;
  }

  async editRule(r) {
    if (confirm(`Delete rule "${r.name}"?`)) {
      try {
        await this.rpc.rulesDelete(r.id);
        this.refresh();
      } catch (e) { alert("Failed: " + e); }
    }
  }

  async newRule() {
    const name = prompt("Rule name:");
    if (!name) return;
    const triggerType = prompt("Trigger type (cron/on_startup/on_event):", "cron");
    if (!triggerType) return;
    const triggerSpec = prompt("Trigger spec (cron expression):", "0 9 * * *");
    if (!triggerSpec) return;
    try {
      await this.rpc.rulesCreate({
        name,
        trigger: { type: triggerType, spec: triggerSpec },
        actions: [{ type: "notify", params: { message: "Rule triggered!" } }],
        enabled: true,
      });
      this.refresh();
    } catch (e) { alert("Failed: " + e); }
  }
}