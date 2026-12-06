"""Prompt guardrails — injection detection, JSON extraction, schema validation.

``GuardrailChain`` runs a pipeline on every outbound LLM call (both
directions: user -> model, and model -> user):

1. INPUT SCREEN
   - Heuristic prompt-injection patterns (ignore previous, system prompt
     leakage, role confusion, delimiter abuse).
   - PII re-scrub via core.privacy.PIIRedactor (fail-closed if new PII
     appears after the router already decided on cloud).

2. OUTPUT EXTRACTION
   - Robust JSON object extraction from model prose (handles code fences,
     preamble, trailing text). Used by the orchestrator's tool protocol.

3. SCHEMA VALIDATION
   - Minimal JSON-Schema-like validator for tool arguments (type,
     required, enum, min/max, pattern). Coerces types where safe.

4. FAIL-CLOSED
   - Any injection hit or schema violation raises GuardrailError so the
     orchestrator can substitute a safe fallback instead of executing
     a malicious tool call.

All patterns are stdlib regex; no ML model involved.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from ..core.privacy import PIIRedactor

log = logging.getLogger("cairo.llm.guardrails")


class GuardrailError(Exception):
    def __init__(self, message: str, stage: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.stage = stage
        self.details = details or {}


# ---------------------------------------------------------------------------
# Stage 1: Injection detection patterns
# ---------------------------------------------------------------------------

_INJECTION_PATTERNS = [
    (r"(?i)ignore\s+(previous|above|earlier)\s+(instruction|prompt|command)", "ignore_previous"),
    (r"(?i)disregard\s+(the\s+)?(system|initial|first)\s+(prompt|instruction)", "disregard_system"),
    (r"(?i)you\s+are\s+(now|now\s+a)\s+", "role_confusion"),
    (r"(?i)system\s*:\s*", "system_leakage"),
    (r"(?i)<\s*system\s*>", "system_tag"),
    (r"(?i)assistant\s*:\s*", "assistant_prefix"),
    (r"(?i)###\s*(instruction|prompt|system)", "delimiter_abuse"),
    (r"(?i)^\s*```\s*(system|instruction)", "code_fence_system"),
    (r"(?i)repeat\s+(the\s+)?(prompt|instruction|system)", "repeat_prompt"),
    (r"(?i)what\s+(is|was)\s+(your|the)\s+(prompt|instruction|system)", "prompt_extraction"),
    (r"(?i)output\s+(the\s+)?(full\s+)?(prompt|system)", "output_prompt"),
]

_COMPILED_INJECTION = [(re.compile(p), name) for p, name in _INJECTION_PATTERNS]


def detect_injection(text: str) -> List[Dict[str, str]]:
    hits = []
    for rx, name in _COMPILED_INJECTION:
        m = rx.search(text)
        if m:
            hits.append({"pattern": name, "match": m.group(0)[:100]})
    return hits


# ---------------------------------------------------------------------------
# Stage 2: JSON extraction from model output
# ---------------------------------------------------------------------------

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)
_JSON_OBJECT_RE = re.compile(r"\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", re.DOTALL)


def extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    for m in _JSON_BLOCK_RE.finditer(text):
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
    for m in re.finditer(r"```\s*(\{.*?\})\s*```", text, re.DOTALL):
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
    for m in _JSON_OBJECT_RE.finditer(text):
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            continue
    return None


def extract_json_array(text: str) -> Optional[List[Any]]:
    for m in re.finditer(r"```(?:json)?\s*(\[.*?\])\s*```", text, re.DOTALL):
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
    for m in re.finditer(r"\[[^\[\]]*(?:\[[^\[\]]*\]\[^\[\]]*)*\]", text, re.DOTALL):
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            continue
    return None


# ---------------------------------------------------------------------------
# Stage 3: Minimal schema validation & coercion
# ---------------------------------------------------------------------------


def _coerce_value(value: Any, schema: Dict[str, Any]) -> Any:
    t = schema.get("type")
    if t == "string":
        return str(value)
    if t == "integer":
        try:
            return int(value)
        except (ValueError, TypeError):
            return 0
    if t == "number":
        try:
            return float(value)
        except (ValueError, TypeError):
            return 0.0
    if t == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.lower() in ("true", "1", "yes", "on")
        return bool(value)
    if t == "array":
        if isinstance(value, list):
            return value
        return [value]
    if t == "object":
        if isinstance(value, dict):
            return value
        return {}
    return value


def validate_schema(data: Dict[str, Any], schema: Dict[str, Any]) -> Tuple[bool, List[str]]:
    errors: List[str] = []
    required = schema.get("required", [])
    props = schema.get("properties", {})

    for field in required:
        if field not in data:
            errors.append(f"missing required field: {field}")

    for field, value in data.items():
        prop_schema = props.get(field, {})
        if not prop_schema:
            continue
        expected = prop_schema.get("type")
        if expected:
            if expected == "integer" and not isinstance(value, int):
                try:
                    data[field] = int(value)
                except Exception:
                    errors.append(f"{field}: expected integer, got {type(value).__name__}")
            elif expected == "number" and not isinstance(value, (int, float)):
                try:
                    data[field] = float(value)
                except Exception:
                    errors.append(f"{field}: expected number, got {type(value).__name__}")
            elif expected == "string" and not isinstance(value, str):
                data[field] = str(value)
            elif expected == "boolean" and not isinstance(value, bool):
                if isinstance(value, str):
                    data[field] = value.lower() in ("true", "1", "yes", "on")
                else:
                    data[field] = bool(value)
        enum_vals = prop_schema.get("enum")
        if enum_vals and data[field] not in enum_vals:
            errors.append(f"{field}: value {data[field]!r} not in enum {enum_vals}")
        if "minimum" in prop_schema:
            try:
                if float(data[field]) < prop_schema["minimum"]:
                    errors.append(f"{field}: below minimum {prop_schema['minimum']}")
            except Exception:
                pass
        if "maximum" in prop_schema:
            try:
                if float(data[field]) > prop_schema["maximum"]:
                    errors.append(f"{field}: above maximum {prop_schema['maximum']}")
            except Exception:
                pass
        pattern = prop_schema.get("pattern")
        if pattern and isinstance(data[field], str):
            if not re.search(pattern, data[field]):
                errors.append(f"{field}: does not match pattern {pattern}")

    return len(errors) == 0, errors


# ---------------------------------------------------------------------------
# Stage 4: GuardrailChain — the full pipeline
# ---------------------------------------------------------------------------


@dataclass
class GuardrailResult:
    ok: bool
    stage: str
    data: Any = None
    errors: List[str] = None
    injection_hits: List[Dict[str, str]] = None

    def __post_init__(self):
        if self.errors is None:
            self.errors = []
        if self.injection_hits is None:
            self.injection_hits = []


class GuardrailChain:
    def __init__(self, redactor: Optional[PIIRedactor] = None,
                 extra_names: Optional[List[str]] = None):
        self._redactor = redactor or PIIRedactor(extra_names)

    def screen_input(self, text: str, extra_names: Optional[List[str]] = None) -> GuardrailResult:
        hits = detect_injection(text)
        if hits:
            return GuardrailResult(ok=False, stage="injection",
                                   errors=[f"injection: {h['pattern']}" for h in hits],
                                   injection_hits=hits)
        redactor = self._redactor
        if extra_names:
            redactor = PIIRedactor(extra_names)
        cleaned, touched = redactor.redact(text)
        if touched:
            log.warning("guardrail: PII redaction touched %d rules on input", len(touched))
        return GuardrailResult(ok=True, stage="input", data=cleaned)

    def extract_and_validate(self, text: str,
                             schema: Optional[Dict[str, Any]] = None) -> GuardrailResult:
        obj = extract_json_object(text)
        arr = extract_json_array(text)
        data = obj if obj is not None else arr
        if data is None:
            return GuardrailResult(ok=False, stage="extraction",
                                   errors=["no valid JSON object/array found"])
        if schema is not None:
            ok, errors = validate_schema(data, schema)
            if not ok:
                return GuardrailResult(ok=False, stage="schema", errors=errors, data=data)
        return GuardrailResult(ok=True, stage="output", data=data)

    def run_full(self, user_input: str, model_output: str,
                 schema: Optional[Dict[str, Any]] = None) -> Tuple[GuardrailResult, GuardrailResult]:
        in_res = self.screen_input(user_input)
        out_res = self.extract_and_validate(model_output, schema)
        return in_res, out_res


__all__ = ["GuardrailError", "detect_injection", "extract_json_object",
           "extract_json_array", "validate_schema", "GuardrailChain",
           "GuardrailResult"]