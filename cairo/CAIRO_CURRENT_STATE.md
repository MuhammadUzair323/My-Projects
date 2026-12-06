# Cairo — Current Implementation State

This document describes the runnable Python package in `cairo/`. Older blueprint files and the historical `trae.md` notes are design records, not evidence that every planned capability is implemented.

## Runtime and layout

- Python 3.11 or newer; the core runtime uses the standard library.
- `python -m cairo` starts the local application. The default HTTP HUD is at `http://127.0.0.1:8080/`; the WebSocket RPC server uses `127.0.0.1:8765`.
- `core/` contains configuration, privacy routing, event handling, orchestration, diagnostics, audit, and telemetry.
- `memory/` contains SQLite-backed conversations, tasks, routines, snippets, knowledge, document retrieval, workspace indexing, and the offline request queue.
- `llm/` contains provider abstractions, routing, caching, guardrails, cost tracking, and redacted turn transcript export.
- `tools/` contains local file/text utilities, public-web fetch, ADB, and development helpers.
- `server/` serves static HUD assets and maps authenticated WebSocket messages to local RPC handlers.
- `web/` contains the shipped HTML, CSS, and JavaScript HUD assets.
- `voice/` contains optional Piper and whisper.cpp command-line adapters; the default HUD does not include an audio-capture implementation.

## Implemented workflows

### Chat and local persistence

- Chat messages are written to the configured SQLite database, with a generated conversation title based on the first user message.
- The HUD can search conversations, page through older messages, export a conversation as JSON, and delete it.
- Stored history is for local browsing/export; it is not automatically attached to later model requests.
- When both configured providers are unavailable, the application persists the request in the offline queue. Users can inspect and mark queued items resolved from Settings. The current implementation does not automatically retry or replay them.

### Tasks and memory

- Task records persist across restarts and support status, priority, notes, due dates, tags, search, and completion statistics.
- Routines, notes/snippets, knowledge nodes, and workspace index metadata are stored locally.
- Workspace search is restricted to configured roots and indexed content; the web UI exposes refresh and result export.
- The offline request queue is stored in the same local database.

### Privacy, audit, and metrics

- Server bind configuration is restricted to loopback addresses. The HUD uses a local HTTP server and authenticated WebSocket connections.
- Request classification and provider routing keep PRIVATE and SENSITIVE turns away from cloud providers. Conversation history is not sent as implicit model context.
- Public web fetch accepts HTTP(S) URLs only and checks every redirect destination against public IP address resolution.
- ADB shell tools use a read-only command allowlist. SMS is absent from the model tool registry, disabled by default, and exposed only as an explicit HUD action requiring a typed `SEND` confirmation and `CAIRO_ADB_ALLOW_SMS=true`.
- RPC events are persisted in a SQLite hash chain. Metrics record RPC method latency locally and can be exported as JSON or CSV.
- Diagnostics checks configuration, database integrity, loopback binding, writable storage, event-bus state, and audit-chain integrity. The writable-storage probe creates and removes a uniquely named temporary marker file.
- Transcript serialization redacts PII and secret-shaped values; PRIVATE transcript content is replaced with a fixed redaction marker.

## Configuration and installation

The package metadata is in `pyproject.toml`. Install from this directory with:

```bash
python -m pip install -e .
```

No third-party packages are required for the core application. Optional voice support requires compatible Piper/whisper.cpp executables and model files; an audio capture/sink adapter must be supplied by a host application. Copy `.env.example` to `.env` only when local configuration is needed. Never commit `.env` or credentials.

## Verification commands

From the repository root:

```bash
python -m compileall -q cairo
python -m unittest discover -s cairo/tests -v
```

The tests use temporary directories and loopback ports; no model provider, Android device, or public network endpoint is required.

## Known limitations

- Chat messages persist, but past turns are not automatically fed back into a new model request.
- Offline entries are reviewable and resolvable, but automatic replay is not implemented.
- Voice modules are optional adapters, not an end-to-end voice assistant; no microphone capture backend is shipped.
- The interface is a local web HUD rather than a native desktop overlay.
- Cloud use requires explicit provider configuration and remains dependent on the external provider.
