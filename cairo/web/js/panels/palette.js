// palette.js - Ctrl+K command palette
import { on, emit } from "../core/bus.js";
import { el, escapeHtml } from "../core/util.js";

export class Palette {
  constructor() {
    this.commands = [];
    this.selectedIndex = 0;
    this.build();
    this.registerDefaults();
    this.bind();
  }

  build() {
    this.input = el("input", { class: "palette__input", id: "palette-input", placeholder: "Type a command…", autocomplete: "off" });
    this.results = el("div", { class: "palette__results", id: "palette-results", role: "listbox" });
    const palette = el("div", { class: "palette" },
      el("div", { class: "palette__header" },
        el("span", { class: "palette__title" }, "Command Palette"),
        el("kbd", {}, "Ctrl+K")
      ),
      this.input,
      this.results
    );
    this.overlay = el("div", { class: "palette-overlay", id: "palette-overlay", role: "dialog", ariaModal: "true", hidden: "" }, palette);
    document.body.appendChild(this.overlay);
  }

  registerDefaults() {
    this.register({
      id: "palette.help",
      label: "Show Help",
      description: "List all commands",
      keywords: ["help", "commands", "shortcuts"],
      action: () => this.showHelp(),
    });
    this.register({
      id: "palette.diagnostics",
      label: "Run Diagnostics",
      description: "Run system health checks",
      keywords: ["diag", "health", "check"],
      action: () => emit("palette.runDiagnostics"),
    });
    this.register({
      id: "palette.clear",
      label: "Clear Chat",
      description: "Clear chat history",
      keywords: ["clear", "chat", "history"],
      action: () => emit("chat.clear"),
    });
    this.register({
      id: "palette.new_task",
      label: "New Task",
      description: "Create a new task",
      keywords: ["new", "task", "create"],
      action: () => emit("tasks.new"),
    });
    this.register({
      id: "palette.new_routine",
      label: "New Routine",
      description: "Create a new routine",
      keywords: ["new", "routine", "habit"],
      action: () => emit("routines.new"),
    });
    this.register({
      id: "palette.new_note",
      label: "New Note",
      description: "Create a new note",
      keywords: ["new", "note", "snippet"],
      action: () => emit("notes.new"),
    });
    this.register({
      id: "palette.settings",
      label: "Open Settings",
      description: "Open settings panel",
      keywords: ["settings", "config", "preferences"],
      action: () => emit("tabs.switch", { tab: "settings" }),
    });
  }

  register(cmd) {
    this.commands.push(cmd);
  }

  bind() {
    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "k") {
        e.preventDefault();
        this.open();
      }
      if (e.key === "Escape") this.close();
    });

    this.input.addEventListener("input", () => this.filter());
    this.input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        const item = this.results.querySelector(".palette__item.selected");
        if (item) item.click();
        this.close();
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        this.selectNext();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        this.selectPrev();
      }
    });
  }

  open() {
    this.overlay.hidden = false;
    this.input.value = "";
    this.filter();
    this.input.focus();
  }

  close() {
    this.overlay.hidden = true;
    this.input.value = "";
  }

  filter() {
    const q = this.input.value.toLowerCase().trim();
    this.results.innerHTML = "";
    this.selectedIndex = 0;
    const matches = q
      ? this.commands.filter(c => c.id.includes(q) || c.label.toLowerCase().includes(q) || c.keywords.some(k => k.includes(q)))
      : this.commands;
    for (const cmd of matches) {
      const item = el("div", { class: "palette__item", role: "option", "data-id": cmd.id },
        el("span", { class: "palette__label" }, cmd.label),
        el("span", { class: "palette__desc" }, cmd.description)
      );
      item.addEventListener("click", () => { cmd.action(); this.close(); });
      this.results.appendChild(item);
    }
    if (matches.length) this.highlight(0);
  }

  highlight(index) {
    const items = this.results.querySelectorAll(".palette__item");
    items.forEach((el, i) => el.classList.toggle("selected", i === index));
    this.selectedIndex = index;
    items[index]?.scrollIntoView({ block: "nearest" });
  }

  selectNext() { this.highlight(Math.min(this.selectedIndex + 1, this.results.children.length - 1)); }
  selectPrev() { this.highlight(Math.max(this.selectedIndex - 1, 0)); }

  showHelp() {
    const lines = this.commands.map(c => `${c.id.padEnd(30)} ${c.description}`).join("\n");
    alert("Available Commands:\n\n" + lines);
  }
}