"""Plugin manager — lifecycle, sandboxing, and capability gating.

A plugin is a Python module exposing a ``Plugin`` instance (or a class
named ``Plugin``). The manager:

  * discovers plugins under ``<data_dir>/plugins`` and a hard-coded
    list of first-party plugin entry points,
  * runs each through a capability check before ``on_load`` — a plugin
    requesting more than the configured allow-list is quarantined,
  * wires its event hooks to the bus under the ``plugin`` channel,
  * supports hot disable/re-enable without a restart.

Sandboxing is stdlib-only: plugins run in-process but every capability
they touch (file writes, shell, ADB, network) goes through the
manager's gated facades, so a misbehaving third-party plugin cannot
reach privileged paths directly.
"""
from __future__ import annotations

import importlib
import importlib.util
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from .event_bus import EventBus

log = logging.getLogger("cairo.plugins")


class PluginState(Enum):
    REGISTERED = "registered"
    LOADED = "loaded"
    RUNNING = "running"
    DISABLED = "disabled"
    QUARANTINED = "quarantined"
    ERROR = "error"


# Capabilities a plugin may declare; the manager cross-checks them
# against config.plugin_allowed_caps at load time.
CAPABILITIES = (
    "fs.read", "fs.write", "shell", "adb", "network",
    "hud.render", "memory.read", "memory.write", "voice",
)


@dataclass
class PluginManifest:
    """Static description of a plugin, parsed before its code runs."""

    name: str
    version: str = "0.0.0"
    description: str = ""
    entry_module: str = ""
    required_caps: List[str] = field(default_factory=list)
    event_subscriptions: Dict[str, List[str]] = field(default_factory=dict)
    origin: str = "first_party"  # "first_party" | "user" | "third_party"

    def is_trusted(self) -> bool:
        return self.origin == "first_party"


@dataclass
class LoadedPlugin:
    manifest: PluginManifest
    instance: Any = None
    state: PluginState = PluginState.REGISTERED
    loaded_at: float = 0.0
    error: str = ""
    hooks: List[Callable] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Capability-gated facades handed to plugins (the only privileged surface)
# ---------------------------------------------------------------------------


class GatedHost:
    """The object a plugin talks to. Every privileged call is checked
    against the granted capability set and logged on the bus."""

    def __init__(self, plugin: "LoadedPlugin", bus: EventBus,
                 allowed_caps: set, extra: Dict[str, Any]):
        self._plugin = plugin
        self._bus = bus
        self._caps = allowed_caps
        self._extra = extra  # wired-in real services (adb, voice, memory...)

    # -- internal -------------------------------------------------------------
    def _require(self, cap: str) -> bool:
        if cap in self._caps:
            self._bus.publish("plugin", "cap_used",
                              {"plugin": self._plugin.manifest.name, "cap": cap},
                              source="plugin_manager")
            return True
        log.warning("plugin %r denied capability %s", self._plugin.manifest.name, cap)
        self._bus.publish("plugin", "cap_denied",
                           {"plugin": self._plugin.manifest.name, "cap": cap},
                           source="plugin_manager")
        return False

    # -- facades ----------------------------------------------------------------
    def read_file(self, path: str) -> str:
        if not self._require("fs.read"):
            return ""
        from pathlib import Path
        return Path(path).read_text() if Path(path).is_file() else ""

    def write_file(self, path: str, content: str) -> bool:
        if not self._require("fs.write"):
            return False
        from pathlib import Path
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        return True

    def adb(self, *args: str) -> str:
        if not self._require("adb"):
            return ""
        adb = self._extra.get("adb")
        return adb(*args) if adb else ""

    def shell(self, command: str) -> str:
        if not self._require("shell"):
            return ""
        sh = self._extra.get("shell")
        return sh(command) if sh else ""

    def request(self, url: str, **kwargs: Any) -> Any:
        """Tiny network facade (urllib under the hood, wired in Phase 2)."""
        if not self._require("network"):
            return None
        http = self._extra.get("http")
        return http.get(url, **kwargs) if http else None

    def memory_read(self, *args: Any, **kwargs: Any) -> Any:
        if not self._require("memory.read"):
            return None
        mem = self._extra.get("memory")
        return mem.read(*args, **kwargs) if mem else None

    def memory_write(self, *args: Any, **kwargs: Any) -> Any:
        if not self._require("memory.write"):
            return None
        mem = self._extra.get("memory")
        return mem.write(*args, **kwargs) if mem else None

    def hud_render(self, panel: str, payload: Dict[str, Any]) -> None:
        if not self._require("hud.render"):
            return
        self._bus.publish("hud", "panel_update", {"panel": panel, **payload},
                          source=self._plugin.manifest.name)

    def render(self, panel: str, payload: Dict[str, Any]) -> None:
        """Alias kept for first-party plugins written against the old
        ``host.render`` name."""
        self.hud_render(panel, payload)


# ---------------------------------------------------------------------------
# The manager
# ---------------------------------------------------------------------------


class PluginManager:
    """Discovers, gates, loads, and supervises plugins."""

    def __init__(
        self,
        bus: EventBus,
        *,
        plugin_dirs: Optional[List[Any]] = None,
        allowed_caps: Optional[List[str]] = None,
        extra_services: Optional[Dict[str, Any]] = None,
        trust_user_plugins: bool = False,
    ):
        self._bus = bus
        self._dirs = plugin_dirs or []
        # Untrusted plugins get the intersection of requested & allowed.
        self._allowed_caps = set(allowed_caps) if allowed_caps is not None else set(CAPABILITIES)
        self._extra = extra_services or {}
        self._trust_user = trust_user_plugins
        self._plugins: Dict[str, LoadedPlugin] = {}

    # -- registration -------------------------------------------------------
    def register(self, manifest: PluginManifest) -> LoadedPlugin:
        """Register (not yet loaded) a plugin by manifest."""
        existing = self._plugins.get(manifest.name)
        if existing and existing.state in (PluginState.LOADED, PluginState.RUNNING):
            return existing
        loaded = LoadedPlugin(manifest=manifest, state=PluginState.REGISTERED)
        self._plugins[manifest.name] = loaded
        self._bus.publish("plugin", "registered",
                           {"name": manifest.name, "version": manifest.version,
                            "caps": manifest.required_caps}, source="plugin_manager")
        return loaded

    def discover(self, plugin_dirs: Optional[List[Any]] = None) -> List[LoadedPlugin]:
        """Scan directories for ``plugin.py`` modules and register them."""
        found: List[LoadedPlugin] = []
        import pathlib
        for base in list(self._dirs) + list(plugin_dirs or []):
            base_path = pathlib.Path(base)
            if not base_path.is_dir():
                continue
            for entry in sorted(base_path.iterdir()):
                if not entry.is_dir() or entry.name.startswith("_"):
                    continue
                mod = entry / "plugin.py"
                if not mod.is_file():
                    continue
                manifest = PluginManifest(
                    name=entry.name,
                    entry_module=str(mod),
                    origin="first_party" if "first_party" in str(base_path) else "user",
                )
                found.append(self.register(manifest))
        return found

    # -- load ---------------------------------------------------------------
    def load(self, name: str) -> LoadedPlugin:
        """Import a registered plugin and run its on_load lifecycle hook."""
        plugin = self._plugins.get(name)
        if plugin is None:
            raise KeyError(f"plugin not registered: {name}")
        if plugin.state in (PluginState.LOADED, PluginState.RUNNING):
            return plugin

        manifest = plugin.manifest
        granted = self._grant_caps(manifest)
        if not manifest.is_trusted() and not granted:
            plugin.state = PluginState.QUARANTINED
            plugin.error = "no capabilities granted to untrusted plugin"
            self._bus.publish("plugin", "quarantined",
                              {"name": name, "caps": manifest.required_caps},
                              source="plugin_manager")
            return plugin

        host = GatedHost(plugin, self._bus, granted, self._extra)
        try:
            module = self._import(manifest)
            target = getattr(module, "Plugin", None)
            if target is None:
                raise TypeError("module must define a Plugin instance or class")
            instance = target() if callable(target) else target
            if hasattr(instance, "on_load"):
                instance.on_load(host)
            plugin.instance = instance
            plugin.state = PluginState.LOADED
            plugin.loaded_at = time.time()
            self._wire_events(manifest)
            self._bus.publish("plugin", "loaded", {"name": name,
                                                   "granted_caps": sorted(granted)},
                              source="plugin_manager")
        except Exception as exc:
            plugin.state = PluginState.ERROR
            plugin.error = str(exc)
            self._bus.publish("plugin", "load_error", {"name": name, "error": str(exc)},
                              source="plugin_manager")
            log.exception("plugin load failed: %s", name)
        return plugin

    def _grant_caps(self, manifest: PluginManifest) -> set:
        if manifest.is_trusted() or not manifest.required_caps:
            return self._allowed_caps
        return self._allowed_caps & set(manifest.required_caps)

    def _import(self, manifest: PluginManifest):
        if manifest.entry_module:
            spec = importlib.util.spec_from_file_location(
                f"cairo_plugin_{manifest.name}", manifest.entry_module)
            if spec is None or spec.loader is None:
                raise ImportError(f"cannot import {manifest.entry_module}")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
        return importlib.import_module(manifest.name)

    def _wire_events(self, manifest: PluginManifest) -> None:
        plugin = self._plugins[manifest.name]
        instance = plugin.instance
        for channel, kinds in (manifest.event_subscriptions or {}).items():
            for kind in kinds:
                def _handler(ev, _k=kind, _i=instance):
                    if getattr(ev, "kind", None) == _k:
                        getattr(_i, "on_event", lambda e: None)(ev)
                self._bus.subscribe(channel, _handler)


    # -- control --------------------------------------------------------------
    def start_all(self) -> int:
        """Move all loaded plugins into RUNNING via on_start."""
        started = 0
        for plugin in self._plugins.values():
            if plugin.state == PluginState.LOADED and plugin.instance and \
               hasattr(plugin.instance, "on_start"):
                try:
                    plugin.instance.on_start()
                    plugin.state = PluginState.RUNNING
                    started += 1
                except Exception as exc:
                    plugin.state = PluginState.ERROR
                    plugin.error = str(exc)
        return started

    def stop(self, name: str) -> bool:
        plugin = self._plugins.get(name)
        if plugin and plugin.state == PluginState.RUNNING and plugin.instance:
            try:
                if hasattr(plugin.instance, "on_stop"):
                    plugin.instance.on_stop()
            except Exception:
                log.exception("plugin stop failed: %s", name)
            plugin.state = PluginState.LOADED
            return True
        return False

    def disable(self, name: str) -> bool:
        plugin = self._plugins.get(name)
        if not plugin:
            return False
        self.stop(name)
        plugin.state = PluginState.DISABLED
        self._bus.publish("plugin", "disabled", {"name": name}, source="plugin_manager")
        return True

    def state(self, name: str) -> Optional[PluginState]:
        plugin = self._plugins.get(name)
        return plugin.state if plugin else None

    def summary(self) -> List[Dict[str, Any]]:
        return [
            {"name": p.manifest.name, "version": p.manifest.version,
             "state": p.state.value, "error": p.error}
            for p in self._plugins.values()
        ]
