"""Cairo core — configuration, event backbone, and privacy policy.

Modules:
    config      typed settings + .env parsing + hot reload
    event_bus   bounded pub/sub with per-channel replay
    classifier  privacy-level routing (PUBLIC / SENSITIVE / PRIVATE)
    privacy     PII redaction, fail-closed routing policy, override FSM
    personality tone control for every outbound message

The public API of the package is re-exported here so downstream
packages write ``from cairo.core import Config, EventBus, ...``.
"""
from .config import (
    Config,
    ConfigError,
    ConfigWatcher,
    get_config,
    reset_config,
    set_active_config,
)
from .event_bus import EventBus, Event, get_bus, reset_bus
from .classifier import Level, Classification, classify_request, detect_pii, is_private_or_sensitive
from .privacy import CairoPrivacy, PIIRedactor, RoutingPolicy, RoutingDecision
from .personality import CairoPersonality
from .orchestrator import (
    Orchestrator, ToolRegistry, ToolSpec, ToolCall, TurnResult, TOOL_PROTOCOL,
)
from .plugin_manager import (
    PluginManager, PluginManifest, LoadedPlugin, PluginState, GatedHost, CAPABILITIES,
)
from .workflows import (
    StepStatus, WorkflowStatus, TaskStep, StepResult, WorkflowPlan,
    WorkflowExecution, WorkflowExecutor,
)
from .rules import (
    TriggerType, ActionType, ComparisonOp, RuleCondition, RuleAction,
    AutomationRule, RuleResult, AutomationEngine, cron_next_fire,
)
from .context import (
    TokenBudget, TokenEstimator, EntityExtractor, TopicSummarizer, ContextManager,
)
from .audit import AuditSeverity, AuditEvent, AuditLogger

__all__ = [
    "Config", "ConfigError", "ConfigWatcher",
    "get_config", "reset_config", "set_active_config",
    "EventBus", "Event", "get_bus", "reset_bus",
    "Level", "Classification", "classify_request", "detect_pii",
    "is_private_or_sensitive",
    "CairoPrivacy", "PIIRedactor", "RoutingPolicy", "RoutingDecision",
    "CairoPersonality",
    "Orchestrator", "ToolRegistry", "ToolSpec", "ToolCall", "TurnResult",
    "TOOL_PROTOCOL",
    "PluginManager", "PluginManifest", "LoadedPlugin", "PluginState",
    "GatedHost", "CAPABILITIES",
    "StepStatus", "WorkflowStatus", "TaskStep", "StepResult",
    "WorkflowPlan", "WorkflowExecution", "WorkflowExecutor",
    "TriggerType", "ActionType", "ComparisonOp", "RuleCondition", "RuleAction",
    "AutomationRule", "RuleResult", "AutomationEngine", "cron_next_fire",
    "TokenBudget", "TokenEstimator", "EntityExtractor", "TopicSummarizer",
    "ContextManager",
    "AuditSeverity", "AuditEvent", "AuditLogger",
]
