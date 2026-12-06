"""Cairo — Local-First AI Desktop & HUD Assistant Platform.

Cairo is a personal operating system layer for a single user. It is
local-first by design: personal data stays in SQLite on this machine,
LLM calls default to a local Ollama runtime, and cloud providers are
only reached for explicitly classified PUBLIC requests, with PII
stripped and no private history attached.

Package layout
--------------
core/      configuration, event bus, orchestrator, privacy, plugins
llm/       provider clients, routing, context management, RAG
memory/    SQLite repositories, scheduler, telemetry, exporters
voice/     audio pipeline, wake word / VAD state machine, STT & TTS
tools/     built-in assistant skills (system, files, weather, web,
           android ADB, developer utilities)
server/    token-authenticated HTTP REST + WebSocket hub
web/       the modular HUD frontend served by ``server``
plugins/   built-in plugins loaded by ``core.plugin_manager``
"""

__version__ = "2.0.0"
__author__ = "Uzair"

LOCAL_ONLY = True
