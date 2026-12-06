// state.js - client store + localStorage persistence
import { emit } from "./bus.js";

const STORAGE_KEY = "cairo.hud.state.v1";

const DEFAULT_STATE = {
  chat: { messages: [], sessionId: null },
  tasks: { items: [], filter: { status: "", priority: "", query: "" } },
  routines: { items: [], filter: { category: "", query: "" } },
  notes: { items: [], filter: { kind: "", query: "" } },
  rules: { items: [] },
  metrics: { data: null },
  adb: { devices: [] },
  settings: { config: null },
  ui: { activeTab: "chat" },
};

function load() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      return { ...DEFAULT_STATE, ...parsed };
    }
  } catch {}
  return DEFAULT_STATE;
}

function save(state) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  } catch {}
}

let _state = load();

export const store = {
  get() { return _state; },
  set(partial) {
    _state = { ..._state, ...partial };
    save(_state);
    emit("state.changed", _state);
  },
  patch(path, value) {
    const keys = path.split(".");
    let obj = _state;
    for (let i = 0; i < keys.length - 1; i++) obj = obj[keys[i]];
    obj[keys[keys.length - 1]] = value;
    save(_state);
    emit("state.changed", _state);
  },
  reset() {
    _state = { ...DEFAULT_STATE };
    save(_state);
    emit("state.changed", _state);
  },
};