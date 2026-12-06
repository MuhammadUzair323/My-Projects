# Cairo — Implementation Notes

This file replaces earlier progress notes that described planned modules and features as if they were already implemented. Use the source tree and tests as the authority for current behavior.

## Current architecture

- `main.py` assembles the loopback HTTP/WebSocket servers, RPC dispatcher, privacy-aware orchestrator, SQLite memory store, persistent audit ledger, and local telemetry collector.
- `core/` owns routing, configuration validation, event publishing, diagnostics, audit integrity, and timing aggregates.
- `memory/` owns SQLite-backed chat history, task records, routines, snippets, knowledge, and offline requests.
- `llm/` owns provider clients and redacted transcript serialization.
- `server/` defines the RPC contract consumed by `web/`.
- `tools/` contains explicit local capabilities; model-callable ADB tools do not include SMS.

## Behavior that is implemented

1. The default servers bind to loopback and the configuration validator rejects wildcard/public bind hosts.
2. Private and sensitive requests remain off cloud routes. Chat history is persisted for local browsing but is not implicitly passed into future model requests.
3. Conversations can be searched, paginated, exported, and deleted from the HUD.
4. Tasks, audit events, and RPC latency aggregates persist locally; task records support due dates, tags, and completion tracking.
5. Public web requests revalidate redirect targets. ADB SMS requires an explicit HUD confirmation and remains disabled unless enabled in local configuration.
6. Offline requests are persisted and can be manually reviewed/resolved. The system does not automatically replay them.

## Deliberately deferred

- Automatic offline replay and retry scheduling.
- A microphone capture backend and end-to-end voice workflow.
- Native desktop overlay packaging.
- Cross-turn model context. Any future history-to-model feature must preserve privacy labels and must not send private history to a cloud provider.
- Unimplemented items described in `CAIRO_Blueprint_V4_FINAL.txt`; blueprint status is not runtime behavior.

## Local checks

From the repository root, run `python -m compileall -q cairo` and `python -m unittest discover -s cairo/tests -v`. The suite is designed to run without API keys, Android hardware, model downloads, or public network requests.
