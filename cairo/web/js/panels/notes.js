// notes.js - notes & knowledge search/filter
import { Panel } from "../panels/panel.js";
import { el, escapeHtml } from "../core/util.js";
import { getRpcClient } from "../core/api.js";

export class NotesPanel extends Panel {
  constructor(rpc) {
    super();
    this.rpc = rpc;
    this.build();
    this.bind();
  }

  build() {
    this.filterKind = el("select", { id: "notes-filter-kind" },
      el("option", { value: "" }, "All Kinds"),
      el("option", { value: "snippet" }, "Snippet"),
      el("option", { value: "knowledge" }, "Knowledge")
    );
    this.searchEl = el("input", { type: "text", placeholder: "Search content…" });
    this.listEl = el("div", { class: "notes-list", id: "notes-list" });

    this.node = el("section", { class: "panel panel--tab" },
      el("div", { class: "panel__head" },
        el("h2", { class: "panel__title" }, "Notes & Knowledge"),
        el("div", { class: "panel__actions" },
          el("button", { class: "btn btn--ghost", id: "notes-refresh" }, "Refresh"),
          el("button", { class: "btn btn--ghost", id: "notes-new" }, "New")
        )
      ),
      el("div", { class: "panel__body notes-wrap" },
        el("div", { class: "notes-toolbar" }, this.filterKind, this.searchEl),
        this.listEl
      )
    );
  }

  bind() {
    this.node.querySelector("#notes-refresh")?.addEventListener("click", () => this.refresh());
    this.node.querySelector("#notes-new")?.addEventListener("click", () => this.newNote());
    this.filterKind.addEventListener("change", () => this.refresh());
    this.searchEl.addEventListener("input", () => this.refresh());
  }

  async mount() { await this.refresh(); }

  async refresh() {
    const kind = this.filterKind.value || undefined;
    const query = this.searchEl.value.toLowerCase();
    try {
      const items = await this.rpc.notesList(kind);
      const filtered = items.filter(n =>
        !query || (n.content?.toLowerCase().includes(query) || n.title?.toLowerCase().includes(query))
      );
      this.render(filtered);
    } catch (e) { console.error("notes refresh failed", e); }
  }

  render(items) {
    this.listEl.innerHTML = "";
    if (!items.length) {
      this.listEl.append(el("div", { class: "notes-empty" }, "No notes"));
      return;
    }
    for (const n of items) {
      this.listEl.append(this.noteCard(n));
    }
  }

  noteCard(n) {
    const card = el("div", { class: `note-card note-${n.kind || "snippet"}`, "data-id": n.id });
    const title = n.title || n.content?.slice(0, 50) || "Untitled";
    const preview = n.content?.slice(0, 160) || "";
    card.innerHTML = `
      <div class="note-header">
        <span class="note-kind">${escapeHtml(n.kind || "snippet")}</span>
        <span class="note-title">${escapeHtml(title)}</span>
      </div>
      <div class="note-preview">${escapeHtml(preview)}</div>
    `;
    card.addEventListener("click", () => this.viewNote(n));
    return card;
  }

  async viewNote(n) {
    const full = await this.rpc.notesGet(n.id);
    if (full) {
      alert(`${full.kind}: ${full.title}\n\n${full.content}`);
    }
  }

  async newNote() {
    const kind = prompt("Kind (snippet/knowledge):", "snippet");
    if (!kind) return;
    const title = prompt("Title:");
    if (!title) return;
    const content = prompt("Content:");
    if (content === null) return;
    try {
      await this.rpc.notesCreate(kind, title, content);
      this.refresh();
    } catch (e) { alert("Failed: " + e); }
  }
}