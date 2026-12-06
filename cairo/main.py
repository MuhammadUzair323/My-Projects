"""Cairo local HUD application entry point."""
from __future__ import annotations

import argparse
import asyncio
import logging
import time
import webbrowser
from typing import Optional, Sequence

from .core.audit import AuditLedger
from .core.config import Config, get_config
from .core.event_bus import EventBus
from .core.orchestrator import Orchestrator
from .core.privacy import CairoPrivacy, RoutingPolicy
from .core.rules import AutomationEngine
from .core.telemetry import TelemetryCollector
from .llm import LLMRouter, make_llm_callable
from .server import HUDServer, build_dispatcher, make_ws_server
from .tools import build_registry
from .memory.store import MemoryStore

log = logging.getLogger("cairo.main")


class RoutedOrchestrator:
    """Create one privacy-aware provider route for each chat turn."""

    def __init__(self, config: Config, registry, policy: RoutingPolicy,
                 privacy: CairoPrivacy, bus: EventBus,
                 memory_store: Optional[MemoryStore] = None):
        self.config = config
        self.registry = registry
        self.policy = policy
        self.privacy = privacy
        self.bus = bus
        self.memory_store = memory_store
        self.router = LLMRouter(config, policy=policy)

    async def run_turn(self, text: str, history=None):
        from .core.classifier import classify_request

        local_up = self.router.local_up()
        cloud_ready = self.router.cloud_ready()
        decision = self.policy.decide(
            classify_request(text),
            ollama_available=local_up,
            cloud_key_present=cloud_ready,
            prefer_local=self.config.prefer_local_for_public,
        )
        engine = Orchestrator(
            make_llm_callable(self.router, decision),
            self.registry,
            policy=self.policy,
            privacy=self.privacy,
            bus=self.bus,
            config=self.config,
            memory_store=self.memory_store,
        )
        return await engine.run_turn(
            text,
            ollama_available=local_up,
            cloud_key=cloud_ready,
            history=history,
        )


class CairoApplication:
    """Own and shut down the loopback HUD, RPC, and automation services."""

    def __init__(self, config: Optional[Config] = None):
        self.config = config or get_config()
        self.config.ensure_dirs()
        self.bus = EventBus()
        self.memory = MemoryStore(config=self.config)
        self.registry = build_registry()
        self.policy = RoutingPolicy()
        self.privacy = CairoPrivacy()
        self.audit = AuditLedger(self.config.db_path)
        self.telemetry = TelemetryCollector(config=self.config)
        self.rules = AutomationEngine(bus=self.bus, registry=self.registry)
        self.orchestrator = RoutedOrchestrator(
            self.config, self.registry, self.policy, self.privacy, self.bus,
            self.memory)
        self.dispatcher = build_dispatcher(
            self.config,
            orchestrator=self.orchestrator,
            bus=self.bus,
            audit=self.audit,
            telemetry=self.telemetry,
            memory_store=self.memory,
            rules_engine=self.rules,
            tool_registry=self.registry,
        )
        self.websocket = make_ws_server(self.dispatcher, self.config)
        self.hud = HUDServer(self.config)
        self.hud.attach_ws_server(self.websocket)
        self._started = False

    @property
    def url(self) -> str:
        host = "127.0.0.1" if self.config.host == "0.0.0.0" else self.config.host
        return f"http://{host}:{self.config.http_port}/"

    def start(self) -> None:
        if self._started:
            return
        try:
            self.websocket.start()
            self.hud.start()
        except Exception:
            self.hud.stop()
            self.websocket.stop()
            raise
        self._started = True
        self.telemetry.start()
        log.info("Cairo HUD ready at %s", self.url)

    def stop(self) -> None:
        if self._started:
            self.hud.stop()
            self.websocket.stop()
            self._started = False
        if not self.dispatcher.wait_idle(timeout=30.0):
            log.warning("chat workers remain active during shutdown")
        self.dispatcher.close()
        self.rules.shutdown()
        self.audit.close()
        self.telemetry.stop()
        self.memory.close()


def create_application(config: Optional[Config] = None) -> CairoApplication:
    """Build the complete runtime; dependency injection keeps startup testable."""
    return CairoApplication(config)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Cairo local-first HUD")
    parser.add_argument("--http-port", type=int, help="Override the local HTTP port")
    parser.add_argument("--ws-port", type=int, help="Override the local WebSocket port")
    parser.add_argument("--open-browser", action="store_true", help="Open the HUD after startup")
    parser.add_argument("--log-level", default="INFO",
                        choices=("DEBUG", "INFO", "WARNING", "ERROR"))
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    overrides = {}
    if args.http_port is not None:
        overrides["http_port"] = args.http_port
    if args.ws_port is not None:
        overrides["ws_port"] = args.ws_port
    config = Config.load(overrides=overrides) if overrides else get_config()
    app = create_application(config)
    try:
        app.start()
        print(f"Cairo HUD: {app.url}")
        if args.open_browser:
            webbrowser.open(app.url)
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopping Cairo.")
    except OSError as exc:
        log.error("Cairo could not bind its local servers: %s", exc)
        return 1
    finally:
        app.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
