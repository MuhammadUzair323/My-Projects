# Cairo — Personal Operating System

A local-first personal assistant with a loopback HTTP/WebSocket service and a multi-panel HUD. The Python core uses the standard library, stores local state in SQLite, and routes requests through privacy classification before choosing a local Ollama provider or an optional Groq provider.

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                      Cairo HUD (Web)                        │
│  Chat │ Tasks │ Routines │ Notes │ Workspace │ Rules │ Metrics │ ADB │ Settings │ Canvas │
└─────────────────────┬───────────────────────────────────────┘
                      │ WebSocket (loopback)
┌─────────────────────▼───────────────────────────────────────┐
│                     Cairo Core (Python)                     │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌────────────────┐ │
│  │Dispatch  │ │Orchestr. │ │ Privacy  │ │   Memory       │ │
│  │   RPC    │ │  Engine  │ │ Guardrails│ │  (SQLite+FTS5) │ │
│  └──────────┘ └──────────┘ └──────────┘ └────────────────┘ │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌────────────────┐ │
│  │  Rules   │ │  Tools   │ │  Voice   │ │  Diagnostics   │ │
│  │ Engine   │ │(inspector│ │ (offline │ │  (health,      │ │
│  │          │ │  text,   │ │  TTS/STT)│ │   telemetry)   │ │
│  │          │ │ workspace)│ │          │ │                │ │
│  └──────────┘ └──────────┘ └──────────┘ └────────────────┘ │
└─────────────────────────────────────────────────────────────┘
```

## Features

- **Provider routing**: Local Ollama is preferred; a configured Groq endpoint can handle eligible public requests
- **Fail-closed privacy routing**: Private and sensitive turns do not fall back to a cloud provider
- **Multi-Panel HUD**: Chat, Tasks, Routines, Notes, Workspace, Rules, Metrics, ADB, Settings — all in one overlay
- **Conversation history**: Local SQLite persistence, search, paginated browsing, JSON export, and deletion
- **Persistent tasks**: Local SQLite tasks with status, priority, due dates, tags, search, and completion analytics
- **Automation Rules**: Cron + event triggers with cooldown, actions (notify, create reminder, publish event)
- **Offline Queue**: Requests are stored locally while providers are unavailable and can be reviewed/resolved in the HUD; automatic replay is not implemented
- **Audit Ledger**: SQLite-backed, hash-chained RPC audit events with bounded in-memory query windows
- **Voice adapters**: Optional Piper TTS and whisper.cpp CLI STT modules; a host must supply an audio capture/sink, and voice is not wired into the default HUD
- **Local-First Tools**: File inspector (preview, diff, grep, tree, hash), text processing, workspace management
- **Workspace Search**: Incremental SQLite file index with local FTS5 content search, bounded file reads, and stale-file cleanup
- **Diagnostics**: Disk, database integrity, event bus, thread count, config validation, redaction check, and loopback checks
- **Telemetry**: Local RPC latency aggregates with percentile statistics and CSV/JSON export
- **Safer device actions**: ADB SMS is disabled by default, excluded from model tools, and requires a typed HUD confirmation when enabled
- **Safer web fetch**: Only public HTTP(S) hosts and public redirect destinations are accepted
- **Command Palette**: Ctrl+K universal command interface
- **Activity Canvas**: local animated visualization driven by HUD activity; no telemetry egress

## Quick Start

```bash
# Clone the repository and enter the Cairo project directory
git clone https://github.com/MuhammadUzair323/My-Projects.git
cd My-Projects/cairo

# Optional: install the local package (no core runtime dependencies)
python -m pip install -e .

# Optional: copy .env.example to .env and configure providers
# GROQ_API_KEY is optional; do not put credentials in source files.

# Run
python -m cairo

# HUD
# http://127.0.0.1:8080
```

Use `python -m cairo --open-browser` to open the HUD automatically. Defaults are HTTP `127.0.0.1:8080` and WebSocket `127.0.0.1:8765`; config validation rejects non-loopback server binds. Base installation has no third-party runtime dependencies. The optional voice adapters require external Piper/whisper.cpp executables and compatible model files.

## Configuration

All settings via environment variables or `.env` file:

| Variable | Default | Description |
|----------|---------|-------------|
| `CAIRO_HOST` | `127.0.0.1` | Bind address (loopback only) |
| `CAIRO_HTTP_PORT` | `8080` | HTTP/HUD port |
| `CAIRO_WS_PORT` | `8765` | WebSocket port |
| `CAIRO_DB_PATH` | `<cairo>/data/cairo.db` | Main SQLite database |
| `CAIRO_RAG_DB_PATH` | `<cairo>/data/cairo_rag.db` | RAG index database |
| `CAIRO_WORKSPACE` | Current working directory | File inspector sandbox root |
| `GROQ_API_KEY` | *(empty)* | Groq API key for cloud fallback |
| `OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama server URL |
| `CAIRO_LOCAL_MODEL` | `phi3:mini` | Local model name |
| `CAIRO_ADB_ALLOW_SMS` | `false` | Allow the separately confirmed HUD SMS action |

See `.env.example` for full list.

## HUD Usage

- **Ctrl+K** — Open command palette
- **Ctrl+1..8** — Switch tabs (Chat, Tasks, Routines, Notes, Rules, Metrics, ADB, Settings)
- **Ctrl+R** — Refresh all panels
- **History** — Search, reopen, export, or delete locally stored conversations
- **Workspace** — Search indexed file paths or text; refresh the local index and export results
- **Enter** in chat — Send message
- **Offline Queue** — Review provider-unavailable requests and mark handled; this does not retry them

## Testing

```bash
# From the My-Projects repository root:
python -m unittest discover -s cairo/tests -v
python -m compileall -q cairo

# Run loopback HTTP/WebSocket integration tests
python -m unittest cairo.tests.test_server -v
```

## Project Structure

```
cairo/
├── core/           # Configuration, events, privacy, orchestrator, rules, telemetry, audit
├── memory/         # SQLite stores: conversations, tasks, routines, snippets, knowledge, RAG
├── llm/            # Provider abstraction, router, cache, cost, guardrails, transcripts
├── tools/          # File inspector, text processing, workspace, ADB, dev tools
├── voice/          # TTS/STT (Piper/whisper.cpp) + offline fallbacks
├── server/         # WebSocket + HTTP (HUD) servers, RPC dispatcher
├── web/            # HUD frontend (HTML, CSS, ES modules)
├── tests/          # Comprehensive unittest suite
├── pyproject.toml  # Build metadata, console entry point, bundled HUD assets
├── .env.example    # Config template
├── config.example.py # Legacy config template
└── LICENSE         # MIT
```

## Privacy Model

- **PRIVATE** turns → routed locally or left offline; never sent to the configured cloud provider
- **SENSITIVE** turns → routed locally or left offline
- **PUBLIC** turns → local is preferred; cloud routing requires a configured provider and privacy filtering
- **Conversation history** → persisted locally for HUD browsing; it is not automatically attached to subsequent model requests
- **OFFLINE** queue → persisted locally and manually reviewable; automatic replay is not implemented

## License

MIT License — see [LICENSE](LICENSE) for details.