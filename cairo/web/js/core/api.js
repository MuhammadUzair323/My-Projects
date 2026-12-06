// RPC wrapper over the authenticated WebSocket client.
export class RpcClient {
  constructor(ws) {
    this.ws = ws;
  }

  async call(method, payload = {}, timeoutMs = 8000) {
    const frame = await this.ws.request(method, payload, timeoutMs);
    const response = frame.payload || {};
    if (!response.ok) {
      throw new Error(response.error || `RPC ${method} failed`);
    }
    return { ok: true, payload: response.result, meta: response };
  }

  async tasksList(status, limit = 100, priority, query = "") {
    return (await this.call("tasks.list", { status, limit, priority, query })).payload;
  }
  async tasksCreate(title, priority = 2, notes = "", dueAt, tags = []) {
    return (await this.call("tasks.create", {
      title, priority, notes, due_at: dueAt, tags,
    })).payload;
  }
  async tasksGet(id) {
    return (await this.call("tasks.get", { id })).payload;
  }
  async tasksUpdate(id, patch) {
    return (await this.call("tasks.update", { id, ...patch })).payload;
  }
  async tasksDelete(id) {
    return (await this.call("tasks.delete", { id })).payload;
  }

  async routinesList(activeOnly = false, category, query = "") {
    return (await this.call("routines.list", {
      active_only: activeOnly,
      category,
      query,
    })).payload;
  }
  async routinesCreate(data) {
    return (await this.call("routines.create", data)).payload;
  }
  async routinesGet(id) {
    return (await this.call("routines.get", { id })).payload;
  }
  async routinesUpdate(id, patch) {
    return (await this.call("routines.update", { id, ...patch })).payload;
  }
  async routinesDelete(id) {
    return (await this.call("routines.delete", { id })).payload;
  }
  async routinesComplete(id, rating = 0, note = "") {
    return (await this.call("routines.complete", { id, rating, note })).payload;
  }
  async routinesDueToday() {
    return (await this.call("routines.due_today", {})).payload;
  }

  async notesList(kind, query = "", limit = 50) {
    const result = await this.call("notes.list", { query, limit });
    return kind
      ? result.payload.filter(note => note.language === kind || note.tags.includes(kind))
      : result.payload;
  }
  async notesCreate(kind, title, content) {
    return (await this.call("notes.create", { language: kind, title, content })).payload;
  }
  async notesGet(id) {
    return (await this.call("notes.get", { id })).payload;
  }
  async notesSearch(query, limit = 10) {
    return (await this.call("notes.search", { query, limit })).payload;
  }

  async workspaceSearch(query, mode = "both", limit = 50) {
    return (await this.call("workspace.search", { query, mode, limit })).payload;
  }
  async workspaceRefresh(extensions) {
    return (await this.call("workspace.refresh", { extensions }, 30000)).payload;
  }
  async workspaceStats() {
    return (await this.call("workspace.stats")).payload;
  }

  async rulesList() {
    return (await this.call("rules.list", {})).payload;
  }
  async rulesCreate(rule) {
    return (await this.call("rules.create", {
      ...rule,
      trigger_type: rule.trigger_type || rule.trigger?.type,
      trigger_spec: rule.trigger_spec || rule.trigger?.spec,
    })).payload;
  }
  async rulesGet(id) {
    return (await this.call("rules.get", { id })).payload;
  }
  async rulesUpdate(id, patch) {
    return (await this.call("rules.update", { id, ...patch })).payload;
  }
  async rulesDelete(id) {
    return (await this.call("rules.delete", { id })).payload;
  }
  async rulesTest(id, payload = {}) {
    return (await this.call("rules.test", { id, payload })).payload;
  }

  async metricsGet() {
    return (await this.call("metrics.get", {})).payload;
  }
  async metricsExport(format = "json") {
    return (await this.call("metrics.export", { format })).payload;
  }
  async adbList() {
    return (await this.call("adb.list", {})).payload;
  }
  async adbGet(serial) {
    return (await this.call("adb.get", { serial })).payload;
  }
  async adbSmsStatus() {
    return (await this.call("adb.sms.status", {})).payload;
  }
  async adbSmsSend(serial, number, body, confirmed) {
    return (await this.call("adb.sms.send", {
      serial, number, body, confirmed,
    })).payload;
  }
  async settingsGet() {
    return (await this.call("settings.get", {})).payload;
  }
  async settingsPatch(settings) {
    return (await this.call("settings.patch", { settings })).payload;
  }
  async chatSend(text, sessionId) {
    return (await this.call("chat.send", { text, session_id: sessionId })).payload;
  }
  async chatNew(title = "") {
    return (await this.call("chat.new", { title })).payload;
  }
  async chatSessions(query = "", limit = 50, offset = 0) {
    return (await this.call("chat.sessions", { query, limit, offset })).payload;
  }
  async chatHistory(sessionId, limit = 100, before) {
    return (await this.call("chat.history", {
      session_id: sessionId, limit, before,
    })).payload;
  }
  async chatDelete(sessionId) {
    return (await this.call("chat.delete", { session_id: sessionId })).payload;
  }
  async chatExport(sessionId) {
    return (await this.call("chat.export", { session_id: sessionId })).payload;
  }
  async offlinePending() {
    return (await this.call("offline.pending", {})).payload;
  }
  async offlineResolve(id) {
    return (await this.call("offline.resolve", { id })).payload;
  }
  async hello() {
    return (await this.call("hud.hello", {})).payload;
  }
}

let client = null;
export function getRpcClient(ws) {
  if (!client || client.ws !== ws) client = new RpcClient(ws);
  return client;
}
