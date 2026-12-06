"""Typed configuration manager for Cairo.

Sources, in increasing priority order:
1. Built-in safe defaults (local-first, no secrets).
2. An optional local ``config.py`` module (classic user-config pattern).
3. Environment variables (``os.environ`` plus any found ``.env`` file).
4. Explicit overrides passed to :meth:`Config.load` (tests, CLI flags).

Hot-reload
----------
:meth:`Config.source_fingerprint` and :class:`ConfigWatcher` provide
mtime-polling reloads. A bad profile never takes the server down: the
watcher only swaps the live snapshot when the new one validates.

No secrets are ever stored in the repository. Keys are read from the
environment at process start and are blanked in any safe copy.
"""
from __future__ import annotations

import copy
import logging
import os
import threading
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlsplit

log = logging.getLogger("cairo.core.config")
PKG_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = PKG_ROOT.parent
ENV_FILE_CANDIDATES = (
    REPO_ROOT / ".env",
    PKG_ROOT / ".env",
    Path.cwd() / ".env",
)

# ---------------------------------------------------------------------------
# .env parsing (stdlib-only)
# ---------------------------------------------------------------------------


def parse_env_file(path: Path) -> Dict[str, str]:
    """Parse a ``KEY=VALUE`` file. Supports comments, quotes, and
    ``export`` prefixes. Missing or unreadable files yield an empty dict
    so a broken .env can never block startup."""
    values: Dict[str, str] = {}
    if not path or not Path(path).is_file():
        return values
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        log.warning("could not read environment file %s", path, exc_info=True)
        return values
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def load_env_file() -> Dict[str, str]:
    """Load the first existing .env candidate. The process environment is
    *not* mutated: Cairo treats .env purely as a config source so tests
    can pass their own dict and stay isolated."""
    for candidate in ENV_FILE_CANDIDATES:
        if candidate.is_file():
            return parse_env_file(candidate)
    return {}


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


class ConfigError(Exception):
    """Raised when a configuration value fails validation."""


def _coerce(value: Any, target: type) -> Any:
    """Best-effort scalar coercion used when merging environment values."""
    if target is bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in ("1", "true", "yes", "on"):
                return True
            if normalized in ("0", "false", "no", "off"):
                return False
            raise ConfigError(f"invalid boolean value: {value!r}")
        return bool(value)
    if target in (int, float):
        return target(value)
    if target is str:
        return str(value)
    return value


def _check_range(value: float, lo: float, hi: float, name: str) -> None:
    if not lo <= value <= hi:
        raise ConfigError(f"{name}={value} out of allowed range [{lo}, {hi}]")


def _check_url_host(host: str, name: str) -> None:
    if host not in ("localhost", "127.0.0.1"):
        raise ConfigError(
            f"{name}={host!r} is not a loopback address; the Cairo "
            "server must stay on this machine. Use localhost or 127.0.0.1."
        )


# ---------------------------------------------------------------------------
# Configuration model
# ---------------------------------------------------------------------------


@dataclass
class Config:
    """Single source of truth for every tunable in the system.

    Every field has a safe local-first default; nothing here requires a
    network account to run.
    """

    # -- server -------------------------------------------------------------
    host: str = "127.0.0.1"
    http_port: int = 8080
    ws_port: int = 8765
    ws_heartbeat_interval: float = 30.0
    ws_max_message_bytes: int = 65_536
    rate_limit_per_minute: int = 240
    cors_allowed_origin: str = "http://127.0.0.1:8080"

    # -- storage ------------------------------------------------------------
    data_dir: str = field(default_factory=lambda: str(PKG_ROOT / "data"))
    db_path: str = field(default_factory=lambda: str(PKG_ROOT / "data" / "cairo.db"))
    rag_db_path: str = field(default_factory=lambda: str(PKG_ROOT / "data" / "cairo_rag.db"))
    rag_index_root: str = field(default_factory=lambda: str(Path.home() / "Documents"))
    cache_dir: str = field(default_factory=lambda: str(PKG_ROOT / "data" / "cache"))

    # -- workspace sandbox for file tools -----------------------------------
    workspace_sandbox: str = field(default_factory=lambda: str(Path.cwd()))
    workspace_extra_dirs: List[str] = field(default_factory=list)

    # -- models / providers --------------------------------------------------
    local_model: str = "phi3:mini"
    local_model_advanced: str = "llama3.1:8b"
    ollama_url: str = "http://127.0.0.1:11434"
    groq_model: str = "llama-3.3-70b-versatile"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_api_key: str = ""  # never ship a key; read from env at runtime
    prefer_local_for_public: bool = True
    max_history_for_cloud: int = 0  # 0 = never send private history to cloud

    # -- privacy --------------------------------------------------------------
    user_display_names: List[str] = field(default_factory=lambda: ["uzair", "boss"])
    pet_names: List[str] = field(default_factory=lambda: ["taun"])
    prayer_alert_days: bool = True

    # -- voice ----------------------------------------------------------------
    voice_enabled: bool = False
    voice_tts_only: bool = False
    whisper_model: str = "base"
    piper_model_path: str = field(
        default_factory=lambda: str(PKG_ROOT / "voices" / "en_US-joe-medium.onnx")
    )
    vad_silence_seconds: float = 1.6
    vad_max_seconds: float = 20.0
    vad_noise_floor_gain: float = 2.2
    mock_audio: bool = False

    # -- android fleet ---------------------------------------------------------
    android_devices: List[str] = field(default_factory=list)
    adb_path: str = "adb"
    adb_allow_sms: bool = False

    # -- telemetry / scheduler ---------------------------------------------------
    metrics_interval_seconds: float = 15.0
    metrics_retention_hours: float = 72.0
    scheduler_tick_seconds: float = 20.0

    # ------------------------------------------------------------------------
    @classmethod
    def defaults(cls) -> "Config":
        return cls()

    # -- source loading ------------------------------------------------------
    @classmethod
    def load(
        cls,
        env: Optional[Dict[str, str]] = None,
        overrides: Optional[Dict[str, Any]] = None,
        use_config_module: bool = True,
    ) -> "Config":
        """Build a Config from .env values, a local ``config.py`` module,
        and explicit overrides. Unknown keys are ignored rather than
        raising, so user files cannot brick startup."""
        cfg = cls()
        env_map: Dict[str, str]
        if env is not None:
            env_map = dict(env)
        else:
            env_map = dict(os.environ)
            env_map.update(load_env_file())

        if use_config_module:
            cfg._merge_module()
        cfg._merge_env(env_map)

        if overrides:
            for key, value in overrides.items():
                if hasattr(cfg, key):
                    setattr(cfg, key, value)

        configured_origin = env_map.get("CAIRO_CORS_ALLOWED_ORIGIN", "")
        origin_is_default = configured_origin in ("", "http://127.0.0.1:8080")
        if origin_is_default and not (overrides and "cors_allowed_origin" in overrides):
            cfg.cors_allowed_origin = f"http://{cfg.host}:{cfg.http_port}"
        cfg.validate()
        return cfg

    def _merge_env(self, env_map: Dict[str, str]) -> None:
        mapping = {
            "host": "CAIRO_HOST",
            "http_port": "CAIRO_HTTP_PORT",
            "ws_port": "CAIRO_WS_PORT",
            "ws_heartbeat_interval": "CAIRO_WS_HEARTBEAT_INTERVAL",
            "ws_max_message_bytes": "CAIRO_WS_MAX_MESSAGE_BYTES",
            "rate_limit_per_minute": "CAIRO_RATE_LIMIT_PER_MINUTE",
            "cors_allowed_origin": "CAIRO_CORS_ALLOWED_ORIGIN",
            "data_dir": "CAIRO_DATA_DIR",
            "db_path": "CAIRO_DB_PATH",
            "rag_db_path": "CAIRO_RAG_DB_PATH",
            "rag_index_root": "CAIRO_RAG_ROOT",
            "cache_dir": "CAIRO_CACHE_DIR",
            "local_model": "CAIRO_LOCAL_MODEL",
            "local_model_advanced": "CAIRO_LOCAL_MODEL_ADVANCED",
            "ollama_url": "OLLAMA_URL",
            "groq_model": "GROQ_MODEL",
            "groq_base_url": "GROQ_BASE_URL",
            "groq_api_key": "GROQ_API_KEY",
            "prefer_local_for_public": "CAIRO_PREFER_LOCAL_FOR_PUBLIC",
            "max_history_for_cloud": "CAIRO_MAX_HISTORY_FOR_CLOUD",
            "adb_path": "ADB_PATH",
            "adb_allow_sms": "CAIRO_ADB_ALLOW_SMS",
            "whisper_model": "WHISPER_MODEL",
            "piper_model_path": "PIPER_MODEL_PATH",
            "workspace_sandbox": "CAIRO_WORKSPACE",
            "voice_enabled": "CAIRO_VOICE_ENABLED",
            "voice_tts_only": "CAIRO_VOICE_TTS_ONLY",
            "vad_silence_seconds": "VAD_SILENCE_SECONDS",
            "vad_max_seconds": "VAD_MAX_SECONDS",
            "vad_noise_floor_gain": "VAD_NOISE_FLOOR_GAIN",
            "mock_audio": "MOCK_AUDIO",
            "metrics_interval_seconds": "CAIRO_METRICS_INTERVAL_SECONDS",
            "metrics_retention_hours": "CAIRO_METRICS_RETENTION_HOURS",
            "scheduler_tick_seconds": "CAIRO_SCHEDULER_TICK_SECONDS",
        }
        for attr, var in mapping.items():
            raw = env_map.get(var)
            if raw is None or raw == "":
                continue
            setattr(self, attr, _coerce(raw, type(getattr(self, attr))))
        if env_map.get("ANDROID_DEVICES"):
            self.android_devices = [
                d.strip() for d in env_map["ANDROID_DEVICES"].split(",") if d.strip()
            ]
        if env_map.get("WORKSPACE_DIRS"):
            self.workspace_extra_dirs = [
                d.strip() for d in env_map["WORKSPACE_DIRS"].split(",") if d.strip()
            ]
        if env_map.get("CAIRO_USER_NAMES"):
            self.user_display_names = [
                d.strip() for d in env_map["CAIRO_USER_NAMES"].split(",") if d.strip()
            ]
        if env_map.get("CAIRO_PET_NAMES"):
            self.pet_names = [
                d.strip() for d in env_map["CAIRO_PET_NAMES"].split(",") if d.strip()
            ]
        if env_map.get("CAIRO_PRAYER_ALERT_DAYS") is not None:
            self.prayer_alert_days = _coerce(env_map["CAIRO_PRAYER_ALERT_DAYS"], bool)

    def _merge_module(self) -> None:
        """Legacy support: a user ``config.py`` module with constants such
        as ``LOCAL_MODEL`` or ``ANDROID_DEVICES`` is still honored."""
        try:
            import config as user_config  # type: ignore
        except ImportError:
            return
        mapping = {
            "LOCAL_MODEL": "local_model",
            "GROQ_MODEL": "groq_model",
            "GROQ_API_KEY": "groq_api_key",
            "OLLAMA_URL": "ollama_url",
            "ANDROID_DEVICES": "android_devices",
            "ADB_PATH": "adb_path",
            "WHISPER_MODEL": "whisper_model",
        }
        for const, attr in mapping.items():
            value = getattr(user_config, const, None)
            if value is None:
                continue
            if const == "GROQ_API_KEY" and value == "your_groq_api_key_here":
                continue  # placeholder from config.example.py, not a real key
            setattr(self, attr, value)

    # -- validation ------------------------------------------------------------
    def validate(self) -> "Config":
        """Fail loudly at load time; the hot-reload watcher keeps the last
        good snapshot when validation fails."""
        _check_url_host(self.host, "host")
        _check_range(float(self.http_port), 1, 65535, "http_port")
        _check_range(float(self.ws_port), 1, 65535, "ws_port")
        _check_range(self.ws_heartbeat_interval, 1, 300, "ws_heartbeat_interval")
        _check_range(self.ws_max_message_bytes, 1024, 10_485_760, "ws_max_message_bytes")
        _check_range(self.rate_limit_per_minute, 1, 10000, "rate_limit_per_minute")
        _check_range(self.vad_silence_seconds, 0.1, 10, "vad_silence_seconds")
        _check_range(self.vad_max_seconds, 1, 120, "vad_max_seconds")
        _check_range(self.vad_noise_floor_gain, 1, 10, "vad_noise_floor_gain")
        _check_range(self.metrics_interval_seconds, 1, 3600, "metrics_interval_seconds")
        _check_range(self.metrics_retention_hours, 1, 87600, "metrics_retention_hours")
        _check_range(self.scheduler_tick_seconds, 0.1, 300, "scheduler_tick_seconds")
        if int(self.http_port) == int(self.ws_port):
            raise ConfigError("http_port and ws_port must differ")
        if not self.rag_index_root:
            raise ConfigError("rag_index_root must not be empty")
        if self.max_history_for_cloud < 0 or self.max_history_for_cloud > 1000:
            raise ConfigError("max_history_for_cloud must be between 0 and 1000")
        origin = urlsplit(self.cors_allowed_origin)
        if (origin.scheme not in ("http", "https")
                or not origin.hostname
                or origin.username is not None
                or origin.password is not None
                or origin.path not in ("", "/")
                or origin.query or origin.fragment):
            raise ConfigError("cors_allowed_origin must be a loopback HTTP(S) origin")
        _check_url_host(origin.hostname, "cors_allowed_origin")
        try:
            if origin.port is not None:
                _check_range(float(origin.port), 1, 65535, "cors_allowed_origin port")
        except ValueError as exc:
            raise ConfigError("cors_allowed_origin has an invalid port") from exc
        return self

    # -- misc ------------------------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    def copy_safe(self) -> "Config":
        """Deep copy with secrets blanked — safe to log or serialize."""
        clone = copy.deepcopy(self)
        clone.groq_api_key = "***" if clone.groq_api_key else ""
        return clone

    def ensure_dirs(self) -> None:
        for p in (self.data_dir, self.cache_dir):
            Path(p).mkdir(parents=True, exist_ok=True)

    def source_fingerprint(self) -> Dict[str, float]:
        fp: Dict[str, float] = {}
        for path in [PKG_ROOT / "config.py", *ENV_FILE_CANDIDATES]:
            if path.is_file():
                fp[str(path)] = path.stat().st_mtime
        return fp


class ConfigWatcher:
    """Poll-based hot reload. Re-validates on change and only swaps the
    live config when the new snapshot passes validation."""

    def __init__(
        self,
        live: Config,
        poll_seconds: float = 5.0,
        on_change: Optional[Callable[[Config, Config], None]] = None,
    ):
        self._live = live
        self._poll = poll_seconds
        self._on_change = on_change
        self._fingerprint = live.source_fingerprint()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def start(self) -> "ConfigWatcher":
        if self._thread and self._thread.is_alive():
            return self
        self._thread = threading.Thread(target=self._run, name="cairo-config-watcher", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None

    def check_once(self) -> bool:
        """One poll iteration; True when the live config was refreshed.
        Exposed separately so tests can drive reloads deterministically."""
        fingerprint = self._live.source_fingerprint()
        if fingerprint == self._fingerprint:
            return False
        self._fingerprint = fingerprint
        try:
            fresh = Config.load(use_config_module=True)
        except Exception as exc:
            log.warning("configuration reload rejected: %s", exc)
            return False
        if self._on_change:
            try:
                self._on_change(self._live, fresh)
            except Exception:
                log.exception("configuration change callback failed")
        for f in fields(type(self._live)):
            setattr(self._live, f.name, getattr(fresh, f.name))
        return True

    def _run(self) -> None:
        while not self._stop.wait(self._poll):
            self.check_once()


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------

_CONFIG_LOCK = threading.Lock()
_ACTIVE_CONFIG: Optional[Config] = None


def get_config() -> Config:
    """Process-wide singleton: first call builds the config, later calls
    return the live instance (which a watcher may hot-reload in place)."""
    global _ACTIVE_CONFIG
    with _CONFIG_LOCK:
        if _ACTIVE_CONFIG is None:
            _ACTIVE_CONFIG = Config.load()
            _ACTIVE_CONFIG.ensure_dirs()
        return _ACTIVE_CONFIG


def reset_config() -> None:
    """Test hook: drop the cached singleton so the next get_config()
    rebuilds from a clean slate."""
    global _ACTIVE_CONFIG
    with _CONFIG_LOCK:
        _ACTIVE_CONFIG = None


def set_active_config(cfg: Config) -> None:
    """Test hook: pin a specific Config instance for the process."""
    global _ACTIVE_CONFIG
    with _CONFIG_LOCK:
        _ACTIVE_CONFIG = cfg
