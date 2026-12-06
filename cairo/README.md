# Cairo — Personal Operating System

A local-first, privacy-respecting personal OS that runs as a background service with a multi-panel HUD overlay. Cairo implements a dual-pipeline AI architecture (local Phi-3 Mini via Ollama, Groq cloud fallback) with strict privacy boundaries: personal data never leaves the device.

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                      Cairo HUD (Web)                        │
│  Chat │ Tasks │ Routines │ Notes │ Rules │ Metrics │ ADB │ Canvas │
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

- **Dual AI Pipeline**: Local Phi-3 Mini (Ollama) for private data, Groq (Llama 3 70B) for public queries
- **Fail-Closed Privacy**: Private/sensitive turns never reach cloud, even when local model is down
- **Multi-Panel HUD**: Chat, Tasks, Routines, Notes, Workspace, Rules, Metrics, ADB, Settings — all in one overlay
- **Automation Rules**: Cron + event triggers with cooldown, actions (notify, create reminder, publish event)
- **Offline Queue**: Failed turns persisted locally, replayed when pipeline recovers
- **Audit Ledger**: Tamper-evident hash-chained event log
- **Voice I/O**: Piper TTS + whisper.cpp STT with offline fallbacks for CI
- **Local-First Tools**: File inspector (preview, diff, grep, tree, hash), text processing, workspace management
- **Workspace Search**: Incremental SQLite file index with local FTS5 content search, bounded file reads, and stale-file cleanup
- **Comprehensive Diagnostics**: Disk, DB integrity, event bus, thread count, config validation, secrets scan
- **Telemetry**: Local-only per-tool latency tracking with percentile stats, CSV/JSON export
- **Command Palette**: Ctrl+K universal command interface
- **Activity Canvas**: local animated visualization driven by HUD activity; no telemetry egress

## Quick Start

```bash
# 1. Clone
git clone https://github.com/uzair-jerry/cairo
cd cairo

# 2. Configure (copy example, edit as needed)
cp .env.example .env
# Edit .env to set GROQ_API_KEY (optional, for cloud fallback)

# 3. Run
python -m cairo

# 4. Open HUD in browser
# http://127.0.0.1:8080
```

Use `python -m cairo --open-browser` to open the HUD automatically. The service binds only to loopback; ports can be changed with `--http-port` and `--ws-port`.

## Configuration

All settings via environment variables or `.env` file:

| Variable | Default | Description |
|----------|---------|-------------|
| `CAIRO_HOST` | `127.0.0.1` | Bind address (loopback only) |
| `CAIRO_HTTP_PORT` | `8080` | HTTP/HUD port |
| `CAIRO_WS_PORT` | `8765` | WebSocket port |
| `CAIRO_DB_PATH` | `./data/cairo.db` | Main SQLite database |
| `CAIRO_RAG_DB_PATH` | `./data/cairo_rag.db` | RAG index database |
| `CAIRO_WORKSPACE` | `./workspace` | File inspector sandbox root |
| `GROQ_API_KEY` | *(empty)* | Groq API key for cloud fallback |
| `OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama server URL |
| `CAIRO_LOCAL_MODEL` | `phi3:mini` | Local model name |

See `.env.example` for full list.

## HUD Usage

- **Ctrl+K** — Open command palette
- **Ctrl+1..8** — Switch tabs (Chat, Tasks, Routines, Notes, Rules, Metrics, ADB, Settings)
- **Ctrl+R** — Refresh all panels
- **Workspace** — Search indexed file paths or text; refresh the local index and export results
- **Enter** in chat — Send message
- **Shift+Enter** — Newline in chat

## Testing

```bash
# Run all tests from the Cairo directory
python -m unittest discover -s tests -v

# Run the local HTTP/WebSocket integration tests
python -m unittest discover -s tests -p test_server.py -v
```

## Project Structure

```
cairo/
├── core/           # Configuration, events, privacy, orchestrator, rules, sessions
├── memory/         # SQLite stores: conversations, routines, snippets, knowledge, RAG
├── llm/            # Provider abstraction, router, cache, cost, guardrails, transcripts
├── tools/          # File inspector, text processing, workspace, ADB, dev tools
├── voice/          # TTS/STT (Piper/whisper.cpp) + offline fallbacks
├── server/         # WebSocket + HTTP (HUD) servers, RPC dispatcher
├── web/            # HUD frontend (HTML, CSS, ES modules)
├── tests/          # Comprehensive unittest suite
├── pyproject.toml  # Build config
├── .env.example    # Config template
├── config.example.py # Legacy config template
└── LICENSE         # MIT
```

## Privacy Model

- **PRIVATE** turns (credentials, health, finances, personal IDs) → always local
- **SENSITIVE** turns (location, contacts, habits) → local, redacted if cloud ever used
- **PUBLIC** turns (general knowledge, coding help) → prefer local, cloud fallback with PII scrubbing
- **OFFLINE** queue → persisted when both pipelines down, replayed on recovery

## License

MIT License — see [LICENSE](LICENSE) for details.