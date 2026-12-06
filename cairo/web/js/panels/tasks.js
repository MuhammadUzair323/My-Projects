// tasks.js - kanban-style task manager
import { Panel } from "../panels/panel.js";
import { on } from "../core/bus.js";
import { el, stamp, uid } from "../core/util.js";
import { getRpcClient } from "../core/api.js";

const STATUS_ORDER = ["open", "in_progress", "blocked", "done"];
const PRIORITY_ORDER = ["urgent", "high", "normal", "low"];

export class TasksPanel extends Panel {
  constructor(rpc) {
    super();
    this.rpc = rpc;
    this.build();
    this.bind();
  }

  build() {
    this.filterStatus = el("select", { id: "tasks-filter-status" },
      el("option", { value: "" }, "All Status"),
      ...STATUS_ORDER.map(s => el("option", { value: s }, s))
    );
    this.filterPriority = el("select", { id: "tasks-filter-priority" },
      el("option", { value: "" }, "All Priority"),
      ...PRIORITY_ORDER.map(p => el("option", { value: p }, p))
    );
    this.searchEl = el("input", { type: "text", placeholder: "Search…" });
    this.listEl = el("div", { class: "task-list", id: "task-list" });

    this.node = el("section", { class: "panel panel--tab" },
      el("div", { class: "panel__head" },
        el("h2", { class: "panel__title" }, "Tasks"),
        el("div", { class: "panel__actions" },
          el("button", { class: "btn btn--ghost", id: "tasks-refresh" }, "Refresh"),
          el("button", { class: "btn btn--ghost", id: "tasks-new" }, "New")
        )
      ),
      el("div", { class: "panel__body tasks-wrap" },
        el("div", { class: "task-filters" }, this.filterStatus, this.filterPriority, this.searchEl),
        this.listEl
      )
    );
  }

  bind() {
    this.node.querySelector("#tasks-refresh")?.addEventListener("click", () => this.refresh());
    this.node.querySelector("#tasks-new")?.addEventListener("click", () => this.newTask());
    this.filterStatus.addEventListener("change", () => this.refresh());
    this.filterPriority.addEventListener("change", () => this.refresh());
    this.searchEl.addEventListener("input", () => this.refresh());
  }

  async mount() {
    await this.refresh();
  }

  async refresh() {
    const status = this.filterStatus.value;
    const priority = this.filterPriority.value;
    const query = this.searchEl.value.toLowerCase();
    try {
      const items = await this.rpc.tasksList(status || undefined);
      const filtered = items.filter(t =>
        (!priority || t.priority === priority) &&
        (!query || (t.title?.toLowerCase().includes(query) || t.id?.includes(query)))
      );
      this.render(filtered);
    } catch (e) {
      console.error("tasks refresh failed", e);
    }
  }

  render(items) {
    this.listEl.innerHTML = "";
    if (!items.length) {
      this.listEl.append(el("div", { class: "task-empty" }, "No tasks"));
      return;
    }
    for (const t of items) {
      this.listEl.append(this.taskCard(t));
    }
  }

  taskCard(t) {
    const card = el("div", { class: `task-card task-${t.status}`, "data-id": t.id });
    card.innerHTML = `
      <div class="task-header">
        <span class="task-title">${escapeHtml(t.title)}</span>
        <span class="task-status status-${t.status}">${t.status}</span>
      </div>
      <div class="task-meta">
        <span class="task-priority pri-${t.priority}">${t.priority}</span>
        ${t.due ? `<span class="task-due">📅 ${t.due}</span>` : ""}
        <span class="task-id">${t.id.slice(0,8)}</span>
      </div>
    `;
    card.addEventListener("click", () => this.editTask(t));
    return card;
  }

  async editTask(t) {
    const newTitle = prompt("Edit title:", t.title);
    if (newTitle === null || newTitle === t.title) return;
    try {
      await this.rpc.tasksUpdate(t.id, { title: newTitle });
      this.refresh();
    } catch (e) { alert("Failed: " + e); }
  }

  async newTask() {
    const title = prompt("New task title:");
    if (!title) return;
    try {
      await this.rpc.tasksCreate(title, 2);
      this.refresh();
    } catch (e) { alert("Failed: " + e); }
  }
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}