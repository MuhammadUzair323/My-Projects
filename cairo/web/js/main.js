// Cairo HUD boot and panel workflows.
import { on, emit } from "./core/bus.js";
import { RpcClient } from "./core/api.js";
import { WsClient } from "./core/ws.js";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
const text = (value) => String(value == null ? "" : value);
const escape = (value) => text(value).replace(/[&<>"']/g, char => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[char]);
const download = (name, value, type = "application/json") => {
  const blob = new Blob([typeof value === "string" ? value : JSON.stringify(value, null, 2)], { type });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  URL.revokeObjectURL(link.href);
};

function toast(message, kind = "info") {
  const container = $("#toast-container");
  const item = document.createElement("div");
  item.className = `toast toast--${kind}`;
  item.textContent = message;
  container.append(item);
  window.setTimeout(() => item.remove(), 4200);
}

function boot() {
  const ws = new WsClient();
  const rpc = new RpcClient(ws);
  const tabBar = $("#tab-bar");
  const tabs = $$(".tab-btn", tabBar);
  const panels = $$(".panel--tab");
  const refreshers = new Map();
  let activeTab = "chat";
  let taskData = [];
  let routineData = [];
  let noteData = [];
  let ruleData = [];
  let metricData = {};
  let workspaceData = null;
  let workspaceIndexed = false;
  let workspaceIndexing = null;
  let workspaceRequest = 0;
  let workspaceSearchTimer = 0;
  let currentChatId = null;
  let chatHistoryCursor = null;
  let chatHistorySearchTimer = 0;

  function switchTab(name) {
    activeTab = name;
    tabs.forEach(button => {
      const active = button.dataset.tab === name;
      button.classList.toggle("active", active);
      button.setAttribute("aria-selected", String(active));
    });
    panels.forEach(panel => {
      panel.hidden = panel.id !== `panel-${name}`;
    });
    try { localStorage.setItem("cairo.activeTab", name); } catch { /* storage may be disabled */ }
    const refresh = refreshers.get(name);
    if (refresh && ws.state === "open") refresh();
    if (name === "canvas") drawCanvas();
  }
  tabBar.addEventListener("click", event => {
    const button = event.target.closest(".tab-btn");
    if (button) switchTab(button.dataset.tab);
  });

  function setRefresh(name, fn) { refreshers.set(name, fn); }
  function renderEmpty(node, label) {
    node.replaceChildren(Object.assign(document.createElement("div"), {
      className: "empty-state", textContent: label,
    }));
  }

  async function loadTasks() {
    const list = $("#task-list");
    try {
      const status = $("#tasks-filter-status").value;
      const priority = $("#tasks-filter-priority").value;
      const query = $("#tasks-search").value.trim().toLowerCase();
      taskData = await rpc.tasksList(
        status || undefined, 500, priority ? Number(priority) : undefined, query);
      const filtered = taskData.filter(task =>
        (!status || task.status === status) &&
        (!priority || task.priority === Number(priority)) &&
        (!query || `${task.title} ${task.notes} ${task.id}`.toLowerCase().includes(query)));
      if (!filtered.length) return renderEmpty(list, "No matching tasks.");
      list.replaceChildren(...filtered.map(task => {
        const card = document.createElement("article");
        card.className = `task-card task-${task.status}`;
        const heading = document.createElement("div");
        heading.className = "task-header";
        const title = document.createElement("strong");
        title.textContent = task.title;
        const select = document.createElement("select");
        select.setAttribute("aria-label", `Status for ${task.title}`);
        for (const [value, label] of [["todo", "To do"], ["doing", "In progress"], ["done", "Done"], ["blocked", "Blocked"]]) {
          const option = new Option(label, value, false, task.status === value);
          select.add(option);
        }
        select.addEventListener("change", async () => {
          try { await rpc.tasksUpdate(task.id, { status: select.value }); await loadTasks(); }
          catch (error) { toast(error.message, "err"); }
        });
        heading.append(title, select);
        const meta = document.createElement("p");
        meta.className = "task-meta";
        const details = [
          `Priority ${task.priority}`,
          `Created ${new Date(task.created_at * 1000).toLocaleString()}`,
        ];
        if (task.due_at) {
          details.push(`Due ${new Date(task.due_at * 1000).toLocaleDateString()}`);
          if (task.due_at < Date.now() / 1000 &&
              !["done", "blocked"].includes(task.status)) details.push("Overdue");
        }
        if (task.tags?.length) details.push(`Tags: ${task.tags.join(", ")}`);
        meta.textContent = details.join(" · ");
        const remove = document.createElement("button");
        remove.className = "btn btn--ghost";
        remove.textContent = "Delete";
        remove.addEventListener("click", async () => {
          try { await rpc.tasksDelete(task.id); await loadTasks(); }
          catch (error) { toast(error.message, "err"); }
        });
        card.append(heading, meta, remove);
        if (task.notes) {
          const notes = document.createElement("p");
          notes.textContent = task.notes;
          card.append(notes);
        }
        return card;
      }));
    } catch (error) {
      renderEmpty(list, `Unable to load tasks: ${error.message}`);
    }
  }
  setRefresh("tasks", loadTasks);
  $("#tasks-refresh").addEventListener("click", loadTasks);
  $("#tasks-filter-status").innerHTML = '<option value="">All statuses</option><option value="todo">To do</option><option value="doing">In progress</option><option value="done">Done</option><option value="blocked">Blocked</option>';
  $("#tasks-filter-priority").innerHTML = '<option value="">All priorities</option><option value="1">Low</option><option value="2">Normal</option><option value="3">High</option>';
  $("#tasks-search").addEventListener("input", loadTasks);
  $("#tasks-filter-status").addEventListener("change", loadTasks);
  $("#tasks-filter-priority").addEventListener("change", loadTasks);
  $("#tasks-new").addEventListener("click", async () => {
    const title = prompt("Task title");
    if (!title || !title.trim()) return;
    const priority = Number(prompt("Priority: 1 low, 2 normal, 3 high", "2"));
    const dueAt = prompt("Due date (YYYY-MM-DD, optional)", "");
    if (dueAt == null) return;
    const tagsInput = prompt("Tags separated by commas (optional)", "");
    if (tagsInput == null) return;
    try {
      await rpc.tasksCreate(
        title.trim(), Number.isFinite(priority) ? priority : 2, "",
        dueAt.trim() || undefined,
        tagsInput.split(",").map(tag => tag.trim()).filter(Boolean));
      await loadTasks();
      toast("Task created", "ok");
    } catch (error) { toast(error.message, "err"); }
  });

  async function loadRoutines() {
    const list = $("#routine-list");
    try {
      routineData = await rpc.routinesList(false, undefined, $("#routines-search").value.trim());
      const category = $("#routines-filter-category").value;
      const filtered = routineData.filter(item => !category || item.category === category);
      const categories = [...new Set(routineData.map(item => item.category).filter(Boolean))].sort();
      const select = $("#routines-filter-category");
      const prior = select.value;
      select.replaceChildren(new Option("All categories", ""));
      categories.forEach(value => select.add(new Option(value, value)));
      select.value = categories.includes(prior) ? prior : "";
      if (!filtered.length) return renderEmpty(list, "No matching routines.");
      list.replaceChildren(...filtered.map(routine => {
        const card = document.createElement("article");
        card.className = "routine-card";
        const title = document.createElement("strong");
        title.textContent = routine.title;
        const details = document.createElement("p");
        details.textContent = `${routine.frequency} · ${routine.category} · streak ${routine.current_streak || 0}`;
        const done = document.createElement("button");
        done.className = "btn";
        done.textContent = "Complete today";
        done.disabled = !routine.active;
        done.addEventListener("click", async () => {
          try { await rpc.routinesComplete(routine.id); await loadRoutines(); }
          catch (error) { toast(error.message, "err"); }
        });
        const remove = document.createElement("button");
        remove.className = "btn btn--ghost";
        remove.textContent = "Delete";
        remove.addEventListener("click", async () => {
          if (!confirm(`Delete routine "${routine.title}"?`)) return;
          try { await rpc.routinesDelete(routine.id); await loadRoutines(); }
          catch (error) { toast(error.message, "err"); }
        });
        card.append(title, details, done, remove);
        return card;
      }));
    } catch (error) {
      renderEmpty(list, `Unable to load routines: ${error.message}`);
    }
  }
  setRefresh("routines", loadRoutines);
  $("#routines-refresh").addEventListener("click", loadRoutines);
  $("#routines-filter-category").addEventListener("change", loadRoutines);
  $("#routines-search").addEventListener("input", loadRoutines);
  $("#routines-new").addEventListener("click", async () => {
    const title = prompt("Routine title");
    if (!title || !title.trim()) return;
    const frequency = prompt("Frequency: daily, weekdays, weekend, or weekly", "daily");
    if (!frequency) return;
    try {
      await rpc.routinesCreate({ title: title.trim(), frequency: frequency.trim().toLowerCase() });
      await loadRoutines();
      toast("Routine created", "ok");
    } catch (error) { toast(error.message, "err"); }
  });
  $("#routines-export")?.addEventListener("click", async () => {
    try { download("cairo-routines.json", await rpc.call("routines.report")); }
    catch (error) { toast(error.message, "err"); }
  });

  async function loadNotes() {
    const list = $("#notes-list");
    try {
      const query = $("#notes-search").value.trim();
      const kind = $("#notes-filter-kind").value;
      noteData = query ? await rpc.notesSearch(query, 100) : await rpc.notesList();
      const filtered = noteData.filter(note =>
        !kind || (kind === "snippet" ? true : note.tags.includes(kind)));
      if (!filtered.length) return renderEmpty(list, "No matching notes.");
      list.replaceChildren(...filtered.map(note => {
        const card = document.createElement("article");
        card.className = "note-card";
        const title = document.createElement("strong");
        title.textContent = note.title;
        const preview = document.createElement("p");
        preview.textContent = note.content.slice(0, 260);
        const exportButton = document.createElement("button");
        exportButton.className = "btn btn--ghost";
        exportButton.textContent = "Export";
        exportButton.addEventListener("click", () =>
          download(`${note.title.replace(/[^a-z0-9_-]/gi, "_")}.md`,
            `# ${note.title}\n\n${note.content}`, "text/markdown"));
        card.append(title, preview, exportButton);
        return card;
      }));
    } catch (error) {
      renderEmpty(list, `Unable to load notes: ${error.message}`);
    }
  }
  setRefresh("notes", loadNotes);
  $("#notes-refresh").addEventListener("click", loadNotes);
  $("#notes-search").addEventListener("input", loadNotes);
  $("#notes-filter-kind").addEventListener("change", loadNotes);
  $("#notes-new").addEventListener("click", async () => {
    const title = prompt("Note title");
    if (!title || !title.trim()) return;
    const content = prompt("Note content");
    if (content == null || !content.trim()) return;
    try {
      await rpc.call("notes.create", { title: title.trim(), content });
      await loadNotes();
      toast("Note saved", "ok");
    } catch (error) { toast(error.message, "err"); }
  });
  $("#notes-export")?.addEventListener("click", async () => {
    try { download("cairo-notes.json", await rpc.notesList()); }
    catch (error) { toast(error.message, "err"); }
  });

  async function ensureWorkspaceIndex(force = false) {
    if (workspaceIndexed && !force) return null;
    if (workspaceIndexing) return workspaceIndexing;
    workspaceIndexing = rpc.workspaceRefresh().then(report => {
      workspaceIndexed = true;
      return report;
    }).finally(() => { workspaceIndexing = null; });
    return workspaceIndexing;
  }
  function formatBytes(value) {
    let size = Math.max(0, Number(value) || 0);
    for (const unit of ["B", "KiB", "MiB", "GiB"]) {
      if (size < 1024 || unit === "GiB") return `${size.toFixed(unit === "B" ? 0 : 1)} ${unit}`;
      size /= 1024;
    }
    return `${size.toFixed(1)} GiB`;
  }
  async function copyWorkspacePath(path) {
    try {
      await navigator.clipboard.writeText(path);
      toast("Path copied", "ok");
    } catch (error) {
      toast(`Could not copy path: ${error.message}`, "err");
    }
  }
  async function loadWorkspace(forceRefresh = false) {
    const list = $("#workspace-results");
    const requestId = ++workspaceRequest;
    try {
      const refreshed = await ensureWorkspaceIndex(forceRefresh);
      const query = $("#workspace-search").value.trim();
      const mode = $("#workspace-mode").value;
      if (!query) {
        const stats = refreshed?.stats || await rpc.workspaceStats();
        if (requestId !== workspaceRequest) return;
        $("#workspace-summary").textContent =
          `Indexed ${stats.total_files} local files · ${formatBytes(stats.total_bytes)}` +
          (refreshed ? ` · ${refreshed.updated} changed during refresh` : "");
        return renderEmpty(list, "Search file paths or indexed text content.");
      }
      const result = await rpc.workspaceSearch(query, mode, 100);
      const stats = refreshed?.stats || await rpc.workspaceStats();
      if (requestId !== workspaceRequest) return;
      workspaceData = result;
      const files = result.files || [];
      const content = result.content || [];
      $("#workspace-summary").textContent =
        `${files.length + content.length} results · ${stats.total_files} indexed files · ` +
        `${formatBytes(stats.total_bytes)}${refreshed ? ` · ${refreshed.updated} changed` : ""}`;
      const cards = [];
      for (const item of files) {
        const card = document.createElement("article");
        card.className = "workspace-result";
        const title = document.createElement("strong");
        title.className = "workspace-result__title";
        title.textContent = item.rel_path;
        const meta = document.createElement("span");
        meta.className = "workspace-result__meta";
        meta.textContent = `${item.ext} · ${formatBytes(item.size)} · ${item.kind}`;
        const copy = document.createElement("button");
        copy.className = "btn btn--ghost workspace-result__copy";
        copy.textContent = "Copy path";
        copy.addEventListener("click", () => copyWorkspacePath(item.path));
        card.append(title, meta, copy);
        cards.push(card);
      }
      for (const item of content) {
        const card = document.createElement("article");
        card.className = "workspace-result";
        const title = document.createElement("strong");
        title.className = "workspace-result__title";
        title.textContent = item.rel_path;
        const copy = document.createElement("button");
        copy.className = "btn btn--ghost workspace-result__copy";
        copy.textContent = "Copy path";
        copy.addEventListener("click", () => copyWorkspacePath(item.path));
        const snippet = document.createElement("p");
        snippet.className = "workspace-result__snippet";
        snippet.textContent = item.snippet;
        card.append(title, copy, snippet);
        cards.push(card);
      }
      if (!cards.length) return renderEmpty(list, "No matching files or content.");
      list.replaceChildren(...cards);
    } catch (error) {
      $("#workspace-summary").textContent = `Workspace search failed: ${error.message}`;
      renderEmpty(list, "Check the workspace settings and try again.");
    }
  }
  setRefresh("workspace", () => loadWorkspace());
  $("#workspace-refresh").addEventListener("click", () => loadWorkspace(true));
  $("#workspace-submit").addEventListener("click", () => loadWorkspace());
  $("#workspace-search").addEventListener("input", () => {
    window.clearTimeout(workspaceSearchTimer);
    workspaceSearchTimer = window.setTimeout(() => loadWorkspace(), 220);
  });
  $("#workspace-search").addEventListener("keydown", event => {
    if (event.key === "Enter") {
      event.preventDefault();
      window.clearTimeout(workspaceSearchTimer);
      loadWorkspace();
    }
  });
  $("#workspace-mode").addEventListener("change", () => loadWorkspace());
  $("#workspace-export").addEventListener("click", () => {
    if (workspaceData) download("cairo-workspace-search.json", workspaceData);
    else toast("Run a workspace search before exporting.", "warn");
  });

  async function loadRules() {
    const list = $("#rules-list");
    try {
      ruleData = await rpc.rulesList();
      const query = $("#rules-search").value.trim().toLowerCase();
      const filtered = ruleData.filter(rule =>
        !query || `${rule.name} ${rule.trigger_type} ${rule.rule_id}`.toLowerCase().includes(query));
      if (!filtered.length) return renderEmpty(list, "No matching automation rules.");
      list.replaceChildren(...filtered.map(rule => {
        const card = document.createElement("article");
        card.className = "rule-card";
        const name = document.createElement("strong");
        name.textContent = rule.name;
        const info = document.createElement("p");
        info.textContent = `${rule.trigger_type} · ${rule.fire_count} runs · ${rule.enabled ? "enabled" : "paused"}`;
        const toggle = document.createElement("button");
        toggle.className = "btn";
        toggle.textContent = rule.enabled ? "Pause" : "Enable";
        toggle.addEventListener("click", async () => {
          try { await rpc.rulesUpdate(rule.rule_id, { enabled: !rule.enabled }); await loadRules(); }
          catch (error) { toast(error.message, "err"); }
        });
        const test = document.createElement("button");
        test.className = "btn btn--ghost";
        test.textContent = "Test";
        test.addEventListener("click", async () => {
          try { await rpc.rulesTest(rule.rule_id, {}); toast("Rule tested", "ok"); }
          catch (error) { toast(error.message, "err"); }
        });
        const remove = document.createElement("button");
        remove.className = "btn btn--ghost";
        remove.textContent = "Delete";
        remove.addEventListener("click", async () => {
          if (!confirm(`Delete rule "${rule.name}"?`)) return;
          try { await rpc.rulesDelete(rule.rule_id); await loadRules(); }
          catch (error) { toast(error.message, "err"); }
        });
        card.append(name, info, toggle, test, remove);
        return card;
      }));
    } catch (error) {
      renderEmpty(list, `Unable to load rules: ${error.message}`);
    }
  }
  setRefresh("rules", loadRules);
  $("#rules-refresh").addEventListener("click", loadRules);
  $("#rules-search").addEventListener("input", loadRules);
  $("#rules-new").addEventListener("click", async () => {
    const name = prompt("Rule name");
    if (!name || !name.trim()) return;
    const expression = prompt("Cron expression (minute hour day month weekday)", "0 9 * * *");
    if (!expression) return;
    try {
      await rpc.rulesCreate({
        name: name.trim(), trigger_type: "cron", trigger_spec: { expr: expression.trim() },
        actions: [{ type: "log_summary", params: { message: `Rule fired: ${name.trim()}` } }],
      });
      await loadRules();
      toast("Rule created", "ok");
    } catch (error) { toast(error.message, "err"); }
  });

  async function loadMetrics() {
    try {
      metricData = await rpc.metricsGet();
      const summary = $("#metrics-summary");
      const values = [
        ["Audit events", metricData.audit?.total_events || 0],
        ["RAG documents", metricData.rag?.documents || 0],
        ["Knowledge nodes", metricData.knowledge?.nodes || 0],
        ["Active routines", metricData.routines?.active || 0],
        ["Notes", metricData.snippets?.snippets || 0],
        ["Rules", metricData.rules?.total_rules || 0],
        ["Tasks", metricData.tasks?.total || 0],
        ["Telemetry events", metricData.telemetry?.total_events || 0],
      ];
      for (const [name, aggregate] of Object.entries(
        metricData.telemetry?.by_name || {}).sort((left, right) =>
        right[1].count - left[1].count).slice(0, 5)) {
        values.push([`${name} · p95`, `${aggregate.p95_ms} ms`]);
      }
      summary.replaceChildren(...values.map(([label, value]) => {
        const item = document.createElement("div");
        item.className = "metric-item";
        item.textContent = `${label}: ${value}`;
        return item;
      }));
      const feed = $("#audit-feed");
      const events = metricData.audit?.recent_events || [];
      feed.replaceChildren(...events.map(event => {
        const row = document.createElement("div");
        row.className = "audit-line";
        row.textContent = `${new Date(event.ts * 1000).toLocaleTimeString()} · ${event.action} · ${event.severity}`;
        return row;
      }));
      drawCanvas();
    } catch (error) {
      $("#metrics-summary").textContent = `Metrics unavailable: ${error.message}`;
    }
  }
  setRefresh("metrics", loadMetrics);
  $("#metrics-refresh").addEventListener("click", loadMetrics);
  $("#metrics-export")?.addEventListener("click", async () => {
    const format = $("#metrics-format").value;
    try {
      const result = await rpc.metricsExport(format);
      download(`cairo-metrics.${format}`, result.content,
        format === "csv" ? "text/csv" : "application/json");
    } catch (error) { toast(error.message, "err"); }
  });
  let metricsTimer = 0;
  $("#metrics-auto").addEventListener("change", event => {
    if (event.target.checked) {
      metricsTimer = window.setInterval(loadMetrics, 15000);
      loadMetrics();
    } else {
      window.clearInterval(metricsTimer);
      metricsTimer = 0;
    }
  });
  $("#metrics-search").addEventListener("input", () => {
    const query = $("#metrics-search").value.trim().toLowerCase();
    const feed = $("#audit-feed");
    const lines = $$(".audit-line", feed);
    lines.forEach(line => { line.hidden = !line.textContent.toLowerCase().includes(query); });
  });

  async function loadAdb() {
    try {
      const [devices, smsStatus] = await Promise.all([
        rpc.adbList(),
        rpc.adbSmsStatus(),
      ]);
      const list = $("#adb-devices");
      const query = $("#adb-search").value.trim().toLowerCase();
      const filtered = devices.filter(device =>
        !query || `${device.serial} ${device.model} ${device.android}`.toLowerCase().includes(query));
      if (!filtered.length) return renderEmpty(list, "No matching Android devices.");
      list.replaceChildren(...filtered.map(device => {
        const card = document.createElement("article");
        card.className = "adb-card";
        const summary = document.createElement("p");
        summary.textContent = `${device.serial} · ${device.model || "Unknown model"} · ${device.state || "unknown"}${device.mock ? " · simulated" : ""}`;
        card.append(summary);
        if (smsStatus.enabled && !device.mock) {
          const send = document.createElement("button");
          send.className = "btn btn--ghost";
          send.type = "button";
          send.textContent = "Send SMS";
          send.addEventListener("click", async () => {
            const number = window.prompt("Recipient phone number");
            if (number == null || !number.trim()) return;
            const body = window.prompt("SMS message");
            if (body == null || !body.trim()) return;
            if (!window.confirm(`Send this SMS from ${device.serial} to ${number.trim()}?\n\n${body}`)) return;
            if (window.prompt('Type SEND to confirm this SMS action') !== "SEND") {
              toast("SMS was not sent: confirmation did not match.", "warn");
              return;
            }
            try {
              await rpc.adbSmsSend(device.serial, number.trim(), body, true);
              toast("SMS command sent to the device", "ok");
            } catch (error) { toast(error.message, "err"); }
          });
          card.append(send);
        }
        return card;
      }));
    } catch (error) {
      renderEmpty($("#adb-devices"), `ADB status unavailable: ${error.message}`);
    }
  }
  setRefresh("adb", loadAdb);
  $("#adb-refresh").addEventListener("click", loadAdb);
  $("#adb-search").addEventListener("input", loadAdb);

  async function loadSettings() {
    try {
      const config = await rpc.settingsGet();
      $("#cfg-ws-host").textContent = config.host;
      $("#cfg-ws-port").textContent = String(config.ws_port);
      $("#cfg-heartbeat").textContent = `${config.ws_heartbeat_interval}s`;
      $("#config-output").textContent = JSON.stringify(config, null, 2);
    } catch (error) {
      $("#config-output").textContent = `Settings unavailable: ${error.message}`;
    }
  }
  async function loadOfflineQueue() {
    const list = $("#offline-list");
    try {
      const queue = await rpc.offlinePending();
      if (!queue.items.length) return renderEmpty(list, "No pending offline requests.");
      list.replaceChildren(...queue.items.map(item => {
        const card = document.createElement("article");
        card.className = "offline-card";
        const input = document.createElement("p");
        input.textContent = item.input;
        const meta = document.createElement("small");
        meta.textContent = `${item.reason || "Provider unavailable"} · ${new Date(item.ts * 1000).toLocaleString()}`;
        const resolve = document.createElement("button");
        resolve.className = "btn btn--ghost";
        resolve.type = "button";
        resolve.textContent = "Resolve";
        resolve.addEventListener("click", async () => {
          if (!window.confirm("Mark this offline request as handled? This does not retry it.")) return;
          try {
            await rpc.offlineResolve(item.id);
            await loadOfflineQueue();
          } catch (error) { toast(error.message, "err"); }
        });
        card.append(input, meta, resolve);
        return card;
      }));
    } catch (error) {
      renderEmpty(list, `Unable to load offline queue: ${error.message}`);
    }
  }
  setRefresh("settings", () => { loadSettings(); loadOfflineQueue(); });
  $("#settings-config-audit").addEventListener("click", loadSettings);
  $("#offline-refresh").addEventListener("click", loadOfflineQueue);
  $("#settings-diag").addEventListener("click", async () => {
    const output = $("#diag-output");
    output.textContent = "Running local diagnostics…";
    try { output.textContent = JSON.stringify((await rpc.call("diagnostics.run")).payload, null, 2); }
    catch (error) { output.textContent = `Diagnostics failed: ${error.message}`; }
  });

  function appendChatMessage(role, content, timestamp) {
    const entry = document.createElement("article");
    const displayRole = role === "user" ? "user" : "assistant";
    entry.className = `chat-msg chat-msg--${displayRole}`;
    const answer = document.createElement(displayRole === "assistant" ? "pre" : "p");
    answer.textContent = text(content);
    entry.append(answer);
    if (timestamp) {
      const meta = document.createElement("time");
      meta.dateTime = new Date(timestamp * 1000).toISOString();
      meta.textContent = new Date(timestamp * 1000).toLocaleString();
      entry.append(meta);
    }
    return entry;
  }

  async function loadChatSessions() {
    const list = $("#chat-history-list");
    try {
      const sessions = await rpc.chatSessions(
        $("#chat-history-search").value.trim(), 100);
      if (!sessions.length) return renderEmpty(list, "No matching conversations.");
      list.replaceChildren(...sessions.map(session => {
        const row = document.createElement("article");
        row.className = "chat-history__item";
        const open = document.createElement("button");
        open.className = "chat-history__open";
        open.type = "button";
        open.setAttribute("aria-current", String(session.id === currentChatId));
        const title = document.createElement("strong");
        title.textContent = session.title || "Untitled conversation";
        const details = document.createElement("span");
        details.textContent =
          `${session.message_count} messages · ${new Date(session.updated_at * 1000).toLocaleString()}`;
        open.append(title, details);
        open.addEventListener("click", () => loadChatHistory(session.id));

        const actions = document.createElement("div");
        actions.className = "chat-history__item-actions";
        const exportButton = document.createElement("button");
        exportButton.className = "btn btn--ghost";
        exportButton.type = "button";
        exportButton.textContent = "Export";
        exportButton.addEventListener("click", async () => {
          try {
            const data = await rpc.chatExport(session.id);
            download(`cairo-conversation-${session.id.slice(0, 8)}.json`, data);
          } catch (error) { toast(error.message, "err"); }
        });
        const remove = document.createElement("button");
        remove.className = "btn btn--ghost";
        remove.type = "button";
        remove.textContent = "Delete";
        remove.addEventListener("click", async () => {
          if (!window.confirm(`Delete "${session.title || "Untitled conversation"}" and its local history?`)) return;
          try {
            await rpc.chatDelete(session.id);
            if (session.id === currentChatId) {
              currentChatId = null;
              chatHistoryCursor = null;
              $("#chat-messages").replaceChildren();
            }
            await loadChatSessions();
          } catch (error) { toast(error.message, "err"); }
        });
        actions.append(exportButton, remove);
        row.append(open, actions);
        return row;
      }));
    } catch (error) {
      renderEmpty(list, `Unable to load conversation history: ${error.message}`);
    }
  }

  async function loadChatHistory(sessionId) {
    try {
      const history = await rpc.chatHistory(sessionId, 100);
      currentChatId = sessionId;
      chatHistoryCursor = history.next_before;
      $("#chat-messages").replaceChildren(
        ...history.messages.map(message =>
          appendChatMessage(message.role, message.content, message.ts)));
      $("#chat-history-more").hidden = !chatHistoryCursor;
      $("#chat-messages").scrollTop = $("#chat-messages").scrollHeight;
      await loadChatSessions();
    } catch (error) { toast(error.message, "err"); }
  }

  async function loadEarlierChatMessages() {
    if (!currentChatId || chatHistoryCursor == null) return;
    try {
      const history = await rpc.chatHistory(
        currentChatId, 100, chatHistoryCursor);
      const messages = history.messages.map(message =>
        appendChatMessage(message.role, message.content, message.ts));
      $("#chat-messages").prepend(...messages);
      chatHistoryCursor = history.next_before;
      $("#chat-history-more").hidden = !chatHistoryCursor;
    } catch (error) { toast(error.message, "err"); }
  }

  $("#chat-history-toggle").addEventListener("click", async event => {
    const history = $("#chat-history");
    history.hidden = !history.hidden;
    event.currentTarget.setAttribute("aria-expanded", String(!history.hidden));
    if (!history.hidden) await loadChatSessions();
  });
  $("#chat-history-refresh").addEventListener("click", loadChatSessions);
  $("#chat-history-search").addEventListener("input", () => {
    window.clearTimeout(chatHistorySearchTimer);
    chatHistorySearchTimer = window.setTimeout(loadChatSessions, 180);
  });
  $("#chat-history-more").addEventListener("click", loadEarlierChatMessages);
  $("#chat-new").addEventListener("click", async () => {
    try {
      const conversation = await rpc.chatNew();
      currentChatId = conversation.session_id;
      chatHistoryCursor = null;
      $("#chat-messages").replaceChildren();
      $("#chat-history-more").hidden = true;
      if (!$("#chat-history").hidden) await loadChatSessions();
      $("#chat-input").focus();
    } catch (error) { toast(error.message, "err"); }
  });

  const canvas = $("#hud-canvas");
  const canvasContext = canvas?.getContext("2d");
  let animation = 0;
  let canvasFrame = 0;
  let canvasPaused = false;
  function drawCanvas() {
    if (canvasFrame) {
      cancelAnimationFrame(canvasFrame);
      canvasFrame = 0;
    }
    if (!canvasContext || canvasPaused || $("#panel-canvas").hidden) return;
    const ratio = window.devicePixelRatio || 1;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width || !height) return;
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    canvasContext.setTransform(ratio, 0, 0, ratio, 0, 0);
    canvasContext.clearRect(0, 0, width, height);
    canvasContext.strokeStyle = "#46e0b0";
    canvasContext.lineWidth = 2;
    canvasContext.beginPath();
    const activity = Math.max(0, (metricData.audit?.events_last_minute || 0) / 20);
    for (let x = 0; x < width; x += 2) {
      const y = height / 2 + Math.sin(x / 28 + animation / 20) * (12 + activity * 35);
      if (x === 0) canvasContext.moveTo(x, y);
      else canvasContext.lineTo(x, y);
    }
    canvasContext.stroke();
    animation += 1;
    if (document.visibilityState === "visible" && !$("#panel-canvas").hidden) {
      canvasFrame = requestAnimationFrame(() => {
        canvasFrame = 0;
        drawCanvas();
      });
    }
  }
  window.addEventListener("resize", drawCanvas);

  function openPalette() {
    const overlay = $("#palette-overlay");
    const input = $("#palette-input");
    overlay.hidden = false;
    input.value = "";
    input.focus();
    filterPalette();
  }
  const commands = [
    ["Chat", "Switch to chat", () => switchTab("chat")],
    ["Tasks", "Open task list", () => switchTab("tasks")],
    ["Routines", "Open routines", () => switchTab("routines")],
    ["Notes", "Open notes", () => switchTab("notes")],
    ["Workspace", "Search local file paths and content", () => switchTab("workspace")],
    ["Rules", "Open automation rules", () => switchTab("rules")],
    ["Metrics", "Open system metrics", () => switchTab("metrics")],
    ["ADB", "Open Android fleet", () => switchTab("adb")],
    ["Settings", "Open diagnostics and settings", () => switchTab("settings")],
    ["Canvas", "Open activity canvas", () => switchTab("canvas")],
    ["New task", "Create a task", () => { switchTab("tasks"); $("#tasks-new").click(); }],
    ["New routine", "Create a routine", () => { switchTab("routines"); $("#routines-new").click(); }],
    ["New note", "Create a note", () => { switchTab("notes"); $("#notes-new").click(); }],
    ["Diagnostics", "Run local diagnostics", () => $("#settings-diag").click()],
  ];
  function filterPalette() {
    const query = $("#palette-input").value.trim().toLowerCase();
    const matches = commands.filter(([name, description]) =>
      `${name} ${description}`.toLowerCase().includes(query));
    const results = $("#palette-results");
    results.replaceChildren(...matches.map(([name, description, action]) => {
      const button = document.createElement("button");
      button.className = "palette__item";
      button.type = "button";
      button.innerHTML = `<span class="palette__label">${escape(name)}</span><span class="palette__desc">${escape(description)}</span>`;
      button.addEventListener("click", () => {
        $("#palette-overlay").hidden = true;
        action();
      });
      return button;
    }));
  }
  $("#palette-input").addEventListener("input", filterPalette);
  $("#palette-overlay").addEventListener("click", event => {
    if (event.target === $("#palette-overlay")) $("#palette-overlay").hidden = true;
  });
  document.addEventListener("keydown", event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      openPalette();
    } else if (event.key === "Escape") {
      $("#palette-overlay").hidden = true;
    } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "r") {
      event.preventDefault();
      refreshers.forEach(refresh => refresh());
    } else if ((event.ctrlKey || event.metaKey) && /^[1-9]$/.test(event.key)) {
      const button = tabs[Number(event.key) - 1];
      if (button) switchTab(button.dataset.tab);
    }
  });

  on("ws.status", ({ state }) => {
    const dot = $(".hud__dot");
    dot.dataset.state = state;
    $("#status-label").textContent = state;
    $("#chat-meta").textContent = state;
    if (state === "open") {
      const refresh = refreshers.get(activeTab);
      if (refresh) refresh();
    }
  });
  on("ws.error", ({ message }) => toast(message, "err"));
  on("ws.frame", frame => {
    if (frame.type === "chat.reply") {
      if (!currentChatId || frame.payload?.session_id === currentChatId) {
        currentChatId = frame.payload?.session_id || currentChatId;
        $("#chat-messages").append(
          appendChatMessage("assistant",
            frame.payload?.answer || "No response returned."));
        $("#chat-messages").lastElementChild.scrollIntoView({ block: "nearest" });
        if (!$("#chat-history").hidden) loadChatSessions();
      }
    }
  });
  $("#chat-form").addEventListener("submit", async event => {
    event.preventDefault();
    const input = $("#chat-input");
    const message = input.value.trim();
    if (!message) return;
    $("#chat-messages").append(appendChatMessage("user", message));
    input.value = "";
    try {
      const ack = await rpc.chatSend(message, currentChatId);
      currentChatId = ack.session_id || currentChatId;
      if (!ack.accepted) toast(ack.note || "Chat request was not accepted.", "warn");
      if (!$("#chat-history").hidden) loadChatSessions();
    } catch (error) { toast(error.message, "err"); }
  });

  on("ws.frame", frame => {
    if (frame.type === "rpc.response" && frame.payload?.rpc === "hud.hello") {
      toast(`Cairo connected · ${frame.payload.result?.endpoints?.length || 0} actions`, "ok");
    }
  });
  $("#canvas-refresh")?.addEventListener("click", drawCanvas);
  $("#canvas-pause")?.addEventListener("click", event => {
    const button = event.currentTarget;
    canvasPaused = !canvasPaused;
    button.dataset.paused = String(canvasPaused);
    button.textContent = canvasPaused ? "Resume animation" : "Pause animation";
    if (canvasPaused && canvasFrame) {
      cancelAnimationFrame(canvasFrame);
      canvasFrame = 0;
    }
    if (!canvasPaused) drawCanvas();
  });

  try { activeTab = localStorage.getItem("cairo.activeTab") || activeTab; } catch { /* storage may be disabled */ }
  switchTab(tabs.some(button => button.dataset.tab === activeTab) ? activeTab : "chat");
  ws.connect();
  window.addEventListener("beforeunload", () => ws.close(), { once: true });
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", boot, { once: true });
} else {
  boot();
}
