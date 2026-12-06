"""First-party tool packages, wired into the core ToolRegistry.

``build_registry`` returns a populated ``ToolRegistry`` with the
system-monitor, file, adb, web, memory, developer, network,
report-export, inspector, text-processing, and workspace tools.
Each module exposes its own ``register`` so a host can cherry-pick
subsets (e.g. a headless install without an android fleet skips adb).
"""
from ..core.orchestrator import ToolRegistry
from . import (adb, developer, exporters, files, inspector, memory, net,
               system, text_tools, web, workspace_tools)

__all__ = ["build_registry", "system", "files", "adb", "web", "memory",
           "developer", "net", "exporters", "inspector", "text_tools",
           "workspace_tools"]


def build_registry() -> ToolRegistry:
    """Create a ToolRegistry with every first-party tool registered."""
    reg = ToolRegistry()
    system.register(reg)
    files.register(reg)
    web.register(reg)
    memory.register(reg)
    adb.register(reg)
    developer.register(reg)
    net.register(reg)
    exporters.register(reg)
    inspector.register(reg)
    text_tools.register(reg)
    workspace_tools.register(reg)
    return reg
