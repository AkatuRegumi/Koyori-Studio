from __future__ import annotations

"""EC2 general tool / workspace capability bus for Brain Embodiment.

EC2 gives a replaceable Brain a typed way to *request* one product-advertised
local tool/workspace capability without handing the Brain a filesystem handle,
shell command, subprocess primitive, plugin object, external endpoint, RuntimePlan,
Runner, InputService, or mutable product truth.

The Brain uses the already-sealed BE0/BE3 ``REQUEST_REASONING`` route to select one
product-issued opaque ``capability_handle`` and provide only the bounded typed
arguments described by that handle's visible schema.  Koyori resolves the handle
to the authoritative internal capability/binding pair, owner, fixed
target/operation/profile refs, grounding, deadline, and output budget.  EC2
revalidates the typed arguments against that authoritative binding schema before
invoking the owner exactly once, then projects a bounded public result envelope
that does not expose the internal wiring back into BE1 for a later Brain turn.

This module deliberately does *not* interpret shell commands, filesystem paths,
SQL, Git command lines, build commands, MCP protocol messages, or plugin-specific
payloads.  Such semantics stay behind product-owned typed capability owners.  The
bus is therefore a typed admission/dispatch boundary, not a second Runner and not
a generic command executor.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import json
import math
import re
import time
from typing import Any, Callable, Mapping, Sequence

from automation_studio.brain_context_projection import (
    BrainContextProjection,
    BrainContextSourceFact,
    create_brain_context_source_fact,
)
from automation_studio.brain_task_session import BrainTaskKernel, BrainTaskWorkItem
from automation_studio.brain_operation_lifecycle import (
    BrainOperationSupervisor,
    OP_COMPLETED,
    OP_FAILED,
    OP_TIMED_OUT_KNOWN_NO_EFFECT,
    OP_EFFECT_UNKNOWN,
    OP_CANCELLED,
    OP_CANCEL_REQUESTED_EFFECT_UNKNOWN,
)
from automation_studio.workspace_project import AutomationStudioWorkspace
from automation_studio.brain_capability_invocation_mediation import (
    BrainCapabilityHandleRecord,
    GROUNDING_CURRENT_FRESH_REQUIRED,
    GROUNDING_READ_ONLY_BOOTSTRAP,
    brain_capability_card,
    derive_capability_handle,
    stable_digest as _rtu1r_stable_digest,
)


BRAIN_TOOL_WORKSPACE_CAPABILITY_CONTRACT = (
    "ec2_schema_driven_product_advertised_tool_workspace_capability_exact_be4_reasoning_"
    "work_and_effect_class_specific_grounding_product_owned_owner_target_operation_profile_binding_"
    "bounded_deadline_and_structured_output_budget_exactly_one_local_owner_invocation_"
    "normal_be1_evidence_no_brain_filesystem_path_shell_subprocess_sql_git_command_plugin_"
    "object_external_endpoint_runtimeplan_runner_input_memory_scene_capability_trust_"
    "network_second_runtime_scheduler_retry_or_hidden_fallback_authority_hard_owner_"
    "timeout_cancel_late_result_discard_effect_unknown_authoritative_catalog_readonly_bootstrap_claimed_evidence_current_fresh_v0_4"
)
BRAIN_TOOL_CAPABILITY_SCHEMA = "brain_tool_workspace_capability_binding_v0_1"
BRAIN_TOOL_PLAN_SCHEMA = "brain_tool_workspace_capability_plan_v0_1"
BRAIN_TOOL_LOCAL_RESULT_SCHEMA = "brain_tool_workspace_local_result_v0_1"
BRAIN_TOOL_RESULT_SCHEMA = "brain_tool_workspace_capability_result_v0_1"
BRAIN_TOOL_PUBLIC_RESULT_SCHEMA = "brain_tool_workspace_capability_public_result_v0_1"
BRAIN_TOOL_DIAGNOSTICS_SCHEMA = "brain_tool_workspace_capability_diagnostics_v0_1"

TOOL_ROUTE_OWNER = "resident.cognition.reasoning_request"
TOOL_WORK_KIND = "REASONING_REQUEST"

TOOL_CAPABILITY_FAMILIES = frozenset(
    {
        "WORKSPACE_READ",
        "FILE_READ",
        "CODE_INSPECTION",
        "GIT_READ",
        "BUILD_TEST",
        "DATABASE_QUERY",
        "CONTROLLED_TASK",
        "EXTERNAL_NATIVE",
        "PLUGIN_GATEWAY",
        "MCP_GATEWAY",
    }
)
TOOL_EFFECT_CLASSES = frozenset(
    {
        "READ_ONLY",
        "BOUNDED_WORKSPACE_TASK",
        "EXTERNAL_GATEWAY",
    }
)

RESULT_SUCCEEDED = "SUCCEEDED"
RESULT_FAILED = "FAILED"
RESULT_TIMED_OUT = "TIMED_OUT"
RESULT_EFFECT_UNKNOWN = "EFFECT_UNKNOWN"
RESULT_CANCELLED = "CANCELLED"
RESULT_CANCEL_REQUESTED_EFFECT_UNKNOWN = "CANCEL_REQUESTED_EFFECT_UNKNOWN"

# V4.455 RTU1R typed fact dependency ABI.  These are product-declared semantic
# facts, not model-authored identities and not a second execution authority.
FACT_SCOPE_SAME_BE4_SESSION = "SAME_BE4_SESSION"
FACT_RELATION_SCALAR = "SCALAR"
FACT_RELATION_CORRELATED = "CORRELATED"
FACT_RELATION_CORRELATED_SET = "CORRELATED_SET"
FACT_RELATIONS = frozenset({FACT_RELATION_SCALAR, FACT_RELATION_CORRELATED, FACT_RELATION_CORRELATED_SET})

FACT_SESSION_ISSUED_SOURCE_RESOURCE_REF = "SESSION_ISSUED_SOURCE_RESOURCE_REF"
FACT_SOURCE_CONTENT_VERSION = "SOURCE_CONTENT_VERSION"
FACT_SESSION_ISSUED_REGISTERED_TASK_REF = "SESSION_ISSUED_REGISTERED_TASK_REF"
FACT_RUN_BOUND_LOG_REF = "RUN_BOUND_LOG_REF"
FACT_TESTED_RESOURCE_VERSION_SET = "TESTED_RESOURCE_VERSION_SET"
FACT_REGISTERED_TASK_RUN_RESULT = "REGISTERED_TASK_RUN_RESULT"

MAX_BINDINGS = 256
MAX_IDENTIFIER_CHARS = 512
MAX_OUTPUT_BYTES = 64 * 1024
MAX_BE1_INLINE_OUTPUT_BYTES = 8 * 1024
DEFAULT_RESULT_TTL_MS = 2 * 60 * 1000

_DRIVE_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")
_FORBIDDEN_PUBLIC_KEY_FRAGMENTS = (
    "path",
    "command",
    "argv",
    "shell",
    "subprocess",
    "executable",
    "cwd",
    "working_directory",
    "sql",
    "endpoint",
    "token",
    "secret",
    "password",
)


class BrainToolWorkspaceCapabilityError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise BrainToolWorkspaceCapabilityError("EC2_JSON_INVALID") from exc


def _digest(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _text(value: Any, *, code: str, limit: int = MAX_IDENTIFIER_CHARS, allow_empty: bool = False) -> str:
    text = str(value or "").strip()
    if not text and allow_empty:
        return ""
    if not text or len(text) > limit or any(ord(ch) < 9 for ch in text):
        raise BrainToolWorkspaceCapabilityError(code)
    return text


def _opaque_ref(value: Any, *, code: str) -> str:
    text = _text(value, code=code)
    lowered = text.lower()
    if (
        text.startswith(("/", "\\"))
        or _DRIVE_PATH_RE.match(text)
        or "\\" in text
        or "../" in text
        or lowered.startswith(("file://", "http://", "https://"))
    ):
        raise BrainToolWorkspaceCapabilityError(code)
    return text


def _positive_int(value: Any, *, code: str, minimum: int = 1, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise BrainToolWorkspaceCapabilityError(code)
    return int(value)


def _tuple_text(values: Sequence[str], *, code: str, max_items: int, limit: int = MAX_IDENTIFIER_CHARS) -> tuple[str, ...]:
    if not isinstance(values, (tuple, list)) or len(values) > max_items:
        raise BrainToolWorkspaceCapabilityError(code)
    result: list[str] = []
    for raw in values:
        item = _text(raw, code=code, limit=limit)
        if item not in result:
            result.append(item)
    return tuple(result)


def _contains_binary(value: Any) -> bool:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return True
    if isinstance(value, Mapping):
        return any(_contains_binary(k) or _contains_binary(v) for k, v in value.items())
    if isinstance(value, (list, tuple, set)):
        return any(_contains_binary(item) for item in value)
    return False


def _safe_structured_output(value: Mapping[str, Any], *, max_bytes: int) -> dict[str, Any]:
    if not isinstance(value, Mapping) or _contains_binary(value):
        raise BrainToolWorkspaceCapabilityError("EC2_LOCAL_OUTPUT_INVALID")
    encoded = _canonical_json(dict(value))
    if len(encoded.encode("utf-8")) > max_bytes:
        raise BrainToolWorkspaceCapabilityError("EC2_LOCAL_OUTPUT_BUDGET_EXCEEDED")
    return json.loads(encoded)


def _public_output_has_forbidden_authority_shape(value: Any) -> bool:
    """Reject result shapes that look like authority-bearing handles/instructions.

    This is intentionally a key-name guard, not a content classifier.  Local tool
    owners should return facts/results, not command recipes, raw paths, credentials,
    process handles, or provider endpoints for the Brain to reuse directly.
    """

    if isinstance(value, Mapping):
        semantic_path_metadata_keys = {
            "argument_path", "argument_paths", "output_path", "output_paths",
            "satisfies_argument_paths",
        }
        for raw_key, raw_value in value.items():
            key = str(raw_key).strip().lower()
            if key not in semantic_path_metadata_keys and any(fragment in key for fragment in _FORBIDDEN_PUBLIC_KEY_FRAGMENTS):
                return True
            if _public_output_has_forbidden_authority_shape(raw_value):
                return True
        return False
    if isinstance(value, (list, tuple)):
        return any(_public_output_has_forbidden_authority_shape(item) for item in value)
    return False


def _argument_path(path: str, key: Any) -> str:
    text = str(key)
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", text):
        return f"{path}.{text}"
    return f"{path}[{json.dumps(text, ensure_ascii=False)}]"


def _validate_typed_argument_value(value: Any, schema: Mapping[str, Any], *, path: str = "$") -> None:
    """Validate the product-owned typed argument contract before owner invocation.

    RTU1R makes ``capability_handle + typed arguments`` the replaceable-Brain call
    surface.  Provider-side structured output is a usability aid, not authority, so
    EC2 independently validates the exact authoritative binding schema before a
    local owner can observe the request.  This is deliberately a bounded JSON-Schema
    subset matching product capability cards; it is not a generic schema engine.
    """
    if not isinstance(schema, Mapping):
        raise BrainToolWorkspaceCapabilityError("EC2_ARGUMENT_SCHEMA_INVALID")

    if "enum" in schema:
        enum = schema.get("enum")
        if not isinstance(enum, list) or value not in enum:
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_ENUM_MISMATCH:{path}")
    if "const" in schema and value != schema.get("const"):
        raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_CONST_MISMATCH:{path}")

    declared = schema.get("type")
    if declared == "object":
        if not isinstance(value, Mapping):
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_OBJECT_REQUIRED:{path}")
        min_props = schema.get("minProperties")
        max_props = schema.get("maxProperties")
        if isinstance(min_props, int) and not isinstance(min_props, bool) and len(value) < min_props:
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_MIN_PROPERTIES:{path}")
        if isinstance(max_props, int) and not isinstance(max_props, bool) and len(value) > max_props:
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_MAX_PROPERTIES:{path}")
        properties = schema.get("properties", {})
        if not isinstance(properties, Mapping):
            raise BrainToolWorkspaceCapabilityError("EC2_ARGUMENT_SCHEMA_PROPERTIES_INVALID")
        required = schema.get("required", [])
        if not isinstance(required, list) or any(not isinstance(item, str) for item in required):
            raise BrainToolWorkspaceCapabilityError("EC2_ARGUMENT_SCHEMA_REQUIRED_INVALID")
        missing = [item for item in required if item not in value]
        if missing:
            raise BrainToolWorkspaceCapabilityError(
                "EC2_ARGUMENT_SCHEMA_REQUIRED_MISSING:" + ",".join(sorted(missing))
            )
        additional = schema.get("additionalProperties", True)
        for key, item in value.items():
            key_text = str(key)
            child_path = _argument_path(path, key_text)
            if key_text in properties:
                child_schema = properties[key_text]
                if not isinstance(child_schema, Mapping):
                    raise BrainToolWorkspaceCapabilityError("EC2_ARGUMENT_SCHEMA_PROPERTY_INVALID")
                _validate_typed_argument_value(item, child_schema, path=child_path)
            elif additional is False:
                raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_ADDITIONAL_PROPERTY:{child_path}")
            elif isinstance(additional, Mapping):
                _validate_typed_argument_value(item, additional, path=child_path)
        return

    if declared == "array":
        if not isinstance(value, list):
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_ARRAY_REQUIRED:{path}")
        min_items = schema.get("minItems")
        max_items = schema.get("maxItems")
        if isinstance(min_items, int) and not isinstance(min_items, bool) and len(value) < min_items:
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_MIN_ITEMS:{path}")
        if isinstance(max_items, int) and not isinstance(max_items, bool) and len(value) > max_items:
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_MAX_ITEMS:{path}")
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            for index, item in enumerate(value):
                _validate_typed_argument_value(item, item_schema, path=f"{path}[{index}]")
        return

    if declared == "string":
        if not isinstance(value, str):
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_STRING_REQUIRED:{path}")
        min_len = schema.get("minLength")
        max_len = schema.get("maxLength")
        if isinstance(min_len, int) and not isinstance(min_len, bool) and len(value) < min_len:
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_MIN_LENGTH:{path}")
        if isinstance(max_len, int) and not isinstance(max_len, bool) and len(value) > max_len:
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_MAX_LENGTH:{path}")
        pattern = schema.get("pattern")
        if pattern is not None:
            try:
                if re.search(str(pattern), value) is None:
                    raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_PATTERN_MISMATCH:{path}")
            except re.error as exc:
                raise BrainToolWorkspaceCapabilityError("EC2_ARGUMENT_SCHEMA_PATTERN_INVALID") from exc
        return

    if declared == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_INTEGER_REQUIRED:{path}")
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if isinstance(minimum, (int, float)) and value < minimum:
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_MINIMUM:{path}")
        if isinstance(maximum, (int, float)) and value > maximum:
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_MAXIMUM:{path}")
        return

    if declared == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_NUMBER_REQUIRED:{path}")
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if isinstance(minimum, (int, float)) and value < minimum:
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_MINIMUM:{path}")
        if isinstance(maximum, (int, float)) and value > maximum:
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_MAXIMUM:{path}")
        return

    if declared == "boolean":
        if not isinstance(value, bool):
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_BOOLEAN_REQUIRED:{path}")
        return

    if declared == "null":
        if value is not None:
            raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_NULL_REQUIRED:{path}")
        return

    if declared is None:
        return
    raise BrainToolWorkspaceCapabilityError(f"EC2_ARGUMENT_SCHEMA_TYPE_UNSUPPORTED:{declared}")


def validate_typed_capability_arguments(arguments: Mapping[str, Any], schema: Mapping[str, Any]) -> None:
    if not isinstance(arguments, Mapping):
        raise BrainToolWorkspaceCapabilityError("EC2_ARGUMENTS_OBJECT_REQUIRED")
    _validate_typed_argument_value(dict(arguments), schema)


@dataclass(frozen=True, slots=True)
class BrainCapabilityFactRequirement:
    """Declarative product-side fact dependency for one body capability.

    ``argument_bindings`` maps public argument paths to fields on the typed fact
    value.  It never contains a session handle, owner id, filesystem location, or
    execution recipe.  Provider handles are resolved dynamically from the current
    authorized catalog.
    """

    fact_kind: str
    argument_bindings: tuple[tuple[str, str], ...]
    relation: str = FACT_RELATION_SCALAR
    scope: str = FACT_SCOPE_SAME_BE4_SESSION
    discovery_semantics: tuple[str, ...] = ()
    detail: str = ""

    def __post_init__(self) -> None:
        _text(self.fact_kind, code="EC2_FACT_REQUIREMENT_KIND_INVALID", limit=128)
        relation = _text(self.relation, code="EC2_FACT_REQUIREMENT_RELATION_INVALID", limit=64).upper()
        if relation not in FACT_RELATIONS:
            raise BrainToolWorkspaceCapabilityError("EC2_FACT_REQUIREMENT_RELATION_UNSUPPORTED")
        if self.scope != FACT_SCOPE_SAME_BE4_SESSION:
            raise BrainToolWorkspaceCapabilityError("EC2_FACT_REQUIREMENT_SCOPE_UNSUPPORTED")
        if not isinstance(self.argument_bindings, tuple) or not self.argument_bindings or len(self.argument_bindings) > 8:
            raise BrainToolWorkspaceCapabilityError("EC2_FACT_REQUIREMENT_ARGUMENT_BINDINGS_INVALID")
        for item in self.argument_bindings:
            if not isinstance(item, tuple) or len(item) != 2:
                raise BrainToolWorkspaceCapabilityError("EC2_FACT_REQUIREMENT_ARGUMENT_BINDING_INVALID")
            _text(item[0], code="EC2_FACT_REQUIREMENT_ARGUMENT_PATH_INVALID", limit=256)
            _text(item[1], code="EC2_FACT_REQUIREMENT_FACT_FIELD_INVALID", limit=128)
        _tuple_text(self.discovery_semantics, code="EC2_FACT_REQUIREMENT_DISCOVERY_INVALID", max_items=12, limit=128)
        _text(self.detail, code="EC2_FACT_REQUIREMENT_DETAIL_INVALID", limit=1000, allow_empty=True)

    def public_dict(self) -> dict[str, Any]:
        return {
            "fact_kind": self.fact_kind,
            "scope": self.scope,
            "relation": self.relation,
            "argument_bindings": [
                {"argument_path": argument_path, "fact_field": fact_field}
                for argument_path, fact_field in self.argument_bindings
            ],
            "discover_via_semantics": list(self.discovery_semantics),
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class BrainCapabilityFactProduction:
    """Declarative fact production contract for one successful owner result.

    ``output_bindings`` documents where the fact originates in the capability's
    public result.  The authoritative fact shelf is still reconstructed from the
    owning product ledgers/results; this metadata is used only to resolve legal
    prerequisite providers.
    """

    fact_kind: str
    output_bindings: tuple[tuple[str, str], ...]
    relation: str = FACT_RELATION_SCALAR
    scope: str = FACT_SCOPE_SAME_BE4_SESSION

    def __post_init__(self) -> None:
        _text(self.fact_kind, code="EC2_FACT_PRODUCTION_KIND_INVALID", limit=128)
        relation = _text(self.relation, code="EC2_FACT_PRODUCTION_RELATION_INVALID", limit=64).upper()
        if relation not in FACT_RELATIONS:
            raise BrainToolWorkspaceCapabilityError("EC2_FACT_PRODUCTION_RELATION_UNSUPPORTED")
        if self.scope != FACT_SCOPE_SAME_BE4_SESSION:
            raise BrainToolWorkspaceCapabilityError("EC2_FACT_PRODUCTION_SCOPE_UNSUPPORTED")
        if not isinstance(self.output_bindings, tuple) or not self.output_bindings or len(self.output_bindings) > 8:
            raise BrainToolWorkspaceCapabilityError("EC2_FACT_PRODUCTION_OUTPUT_BINDINGS_INVALID")
        for item in self.output_bindings:
            if not isinstance(item, tuple) or len(item) != 2:
                raise BrainToolWorkspaceCapabilityError("EC2_FACT_PRODUCTION_OUTPUT_BINDING_INVALID")
            _text(item[0], code="EC2_FACT_PRODUCTION_OUTPUT_PATH_INVALID", limit=256)
            _text(item[1], code="EC2_FACT_PRODUCTION_FACT_FIELD_INVALID", limit=128)

    def public_dict(self) -> dict[str, Any]:
        return {
            "fact_kind": self.fact_kind,
            "scope": self.scope,
            "relation": self.relation,
            "output_bindings": [
                {"output_path": output_path, "fact_field": fact_field}
                for output_path, fact_field in self.output_bindings
            ],
        }


@dataclass(frozen=True, slots=True)
class BrainToolCapabilityBinding:
    """Product-owned public capability descriptor plus private local owner binding.

    The Brain may select only an exact product-owned ``capability_ref`` + ``binding_id``.
    Current BE1 visibility is a retrieval surface, not the authority catalog itself.
    The Brain cannot provide a filesystem path, command line,
    SQL statement, plugin object, endpoint, or arbitrary argument payload.
    """

    binding_id: str
    capability_ref: str
    capability_family: str
    effect_class: str
    owner_id: str
    target_ref: str
    operation_ref: str
    profile_ref: str
    result_schema: str
    description: str = ""
    semantic_tags: tuple[str, ...] = ()
    allowed_goal_refs: tuple[str, ...] = ()
    argument_schema: Mapping[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}, "additionalProperties": False})
    bootstrap_visible: bool = False
    availability_state: str = "AVAILABLE"
    block_reasons: tuple[str, ...] = ()
    health_requirements: tuple[str, ...] = ()
    requires: tuple[BrainCapabilityFactRequirement, ...] = ()
    produces: tuple[BrainCapabilityFactProduction, ...] = ()
    deadline_ms: int = 10_000
    max_output_bytes: int = 16 * 1024
    schema: str = BRAIN_TOOL_CAPABILITY_SCHEMA

    def __post_init__(self) -> None:
        _opaque_ref(self.binding_id, code="EC2_BINDING_ID_INVALID")
        _opaque_ref(self.capability_ref, code="EC2_CAPABILITY_REF_INVALID")
        family = _text(self.capability_family, code="EC2_CAPABILITY_FAMILY_INVALID", limit=64).upper()
        if family not in TOOL_CAPABILITY_FAMILIES:
            raise BrainToolWorkspaceCapabilityError("EC2_CAPABILITY_FAMILY_UNSUPPORTED")
        effect_class = _text(self.effect_class, code="EC2_EFFECT_CLASS_INVALID", limit=64).upper()
        if effect_class not in TOOL_EFFECT_CLASSES:
            raise BrainToolWorkspaceCapabilityError("EC2_EFFECT_CLASS_UNSUPPORTED")
        _opaque_ref(self.owner_id, code="EC2_OWNER_ID_INVALID")
        _opaque_ref(self.target_ref, code="EC2_TARGET_REF_INVALID")
        _opaque_ref(self.operation_ref, code="EC2_OPERATION_REF_INVALID")
        _opaque_ref(self.profile_ref, code="EC2_PROFILE_REF_INVALID")
        _text(self.result_schema, code="EC2_RESULT_SCHEMA_INVALID", limit=256)
        _text(self.description, code="EC2_DESCRIPTION_INVALID", limit=2_000, allow_empty=True)
        _tuple_text(self.semantic_tags, code="EC2_SEMANTIC_TAGS_INVALID", max_items=32, limit=128)
        _tuple_text(self.allowed_goal_refs, code="EC2_ALLOWED_GOAL_REFS_INVALID", max_items=32)
        if not isinstance(self.argument_schema, Mapping):
            raise BrainToolWorkspaceCapabilityError("EC2_ARGUMENT_SCHEMA_INVALID")
        argument_schema = json.loads(_canonical_json(dict(self.argument_schema)))
        if argument_schema.get("type") != "object":
            raise BrainToolWorkspaceCapabilityError("EC2_ARGUMENT_SCHEMA_OBJECT_REQUIRED")
        if len(_canonical_json(argument_schema).encode("utf-8")) > 8 * 1024:
            raise BrainToolWorkspaceCapabilityError("EC2_ARGUMENT_SCHEMA_BUDGET_EXCEEDED")
        availability = _text(self.availability_state, code="EC2_AVAILABILITY_STATE_INVALID", limit=32).upper()
        if availability not in {"AVAILABLE", "BLOCKED", "DEGRADED", "UNKNOWN"}:
            raise BrainToolWorkspaceCapabilityError("EC2_AVAILABILITY_STATE_UNSUPPORTED")
        _tuple_text(self.block_reasons, code="EC2_BLOCK_REASONS_INVALID", max_items=16, limit=256)
        _tuple_text(self.health_requirements, code="EC2_HEALTH_REQUIREMENTS_INVALID", max_items=16, limit=128)
        if not isinstance(self.requires, tuple) or len(self.requires) > 16 or not all(isinstance(item, BrainCapabilityFactRequirement) for item in self.requires):
            raise BrainToolWorkspaceCapabilityError("EC2_FACT_REQUIREMENTS_INVALID")
        if not isinstance(self.produces, tuple) or len(self.produces) > 16 or not all(isinstance(item, BrainCapabilityFactProduction) for item in self.produces):
            raise BrainToolWorkspaceCapabilityError("EC2_FACT_PRODUCTIONS_INVALID")
        _positive_int(self.deadline_ms, code="EC2_DEADLINE_INVALID", minimum=100, maximum=5 * 60 * 1000)
        _positive_int(self.max_output_bytes, code="EC2_OUTPUT_BUDGET_INVALID", minimum=256, maximum=MAX_OUTPUT_BYTES)

    def public_dict(self) -> dict[str, Any]:
        fresh_evidence_required = self.effect_class != "READ_ONLY"
        grounding_requirements = {
            "mode": (
                "CURRENT_FRESH_EVIDENCE_REQUIRED"
                if fresh_evidence_required
                else "PRODUCT_AUTHORIZED_READ_ONLY_BOOTSTRAP"
            ),
            "fresh_evidence_required": fresh_evidence_required,
            "read_only_bootstrap_allowed": not fresh_evidence_required,
            "read_only_bootstrap_empty_evidence_refs_allowed": not fresh_evidence_required,
            "authoritative_capability_binding_required": True,
            "claimed_evidence_refs_must_be_current_fresh": True,
            "available_capability_refs_are_not_evidence_refs": True,
        }
        return {
            "schema": self.schema,
            "contract": BRAIN_TOOL_WORKSPACE_CAPABILITY_CONTRACT,
            "binding_id": self.binding_id,
            "capability_ref": self.capability_ref,
            "capability_family": self.capability_family,
            "effect_class": self.effect_class,
            "target_ref": self.target_ref,
            "operation_ref": self.operation_ref,
            "profile_ref": self.profile_ref,
            "result_schema": self.result_schema,
            "description": self.description,
            "semantic_tags": list(self.semantic_tags),
            "deadline_ms": int(self.deadline_ms),
            "max_output_bytes": int(self.max_output_bytes),
            "be1_inline_output_budget_bytes": MAX_BE1_INLINE_OUTPUT_BYTES,
            "request_contract": {
                "intent_kind": "REQUEST_REASONING",
                "subject_ref": self.capability_ref,
                "candidate_ref": self.binding_id,
                "arguments_source": "intent.arguments",
                "grounding_requirements": grounding_requirements,
            },
            "grounding_requirements": grounding_requirements,
            "argument_schema": json.loads(_canonical_json(dict(self.argument_schema))),
            "availability": {
                "state": self.availability_state,
                "block_reasons": list(self.block_reasons),
            },
            "health_requirements": list(self.health_requirements),
            "requires": [item.public_dict() for item in self.requires],
            "produces": [item.public_dict() for item in self.produces],
            "bootstrap_visible": bool(self.bootstrap_visible),
            "product_owned": True,
            "provider_mutable": False,
            "owner_id_exposed_to_brain": False,
            "brain_supplies_arguments": False,
            "brain_supplies_bounded_typed_arguments": True,
            "authoritative_argument_schema_validation_before_owner": True,
            "brain_facing_result_internal_wiring_exposed": False,
            "brain_supplies_bounded_request_summary": True,
            "brain_supplies_filesystem_path": False,
            "brain_supplies_shell_command": False,
            "brain_supplies_subprocess": False,
            "brain_supplies_sql": False,
            "brain_supplies_external_endpoint": False,
            "brain_supplies_plugin_object": False,
        }


@dataclass(frozen=True, slots=True)
class BrainToolCapabilityPlan:
    plan_id: str
    session_id: str
    work_ref: str
    route_ticket_id: str
    goal_ref: str
    binding_id: str
    capability_ref: str
    capability_family: str
    effect_class: str
    owner_id: str
    target_ref: str
    operation_ref: str
    profile_ref: str
    result_schema: str
    source_evidence_refs: tuple[str, ...]
    request_summary: str
    request_arguments: Mapping[str, Any]
    capability_catalog_digest: str
    current_projection_digest: str
    created_at_ms: int
    deadline_at_ms: int
    max_output_bytes: int
    schema: str = BRAIN_TOOL_PLAN_SCHEMA
    contract: str = BRAIN_TOOL_WORKSPACE_CAPABILITY_CONTRACT

    def public_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "plan_id": self.plan_id,
            "session_id": self.session_id,
            "work_ref": self.work_ref,
            "route_ticket_id": self.route_ticket_id,
            "goal_ref": self.goal_ref,
            "binding_id": self.binding_id,
            "capability_ref": self.capability_ref,
            "capability_family": self.capability_family,
            "effect_class": self.effect_class,
            "target_ref": self.target_ref,
            "operation_ref": self.operation_ref,
            "profile_ref": self.profile_ref,
            "result_schema": self.result_schema,
            "source_evidence_refs": list(self.source_evidence_refs),
            "request_summary": self.request_summary,
            "request_arguments": dict(self.request_arguments),
            "capability_catalog_digest": self.capability_catalog_digest,
            "current_projection_digest": self.current_projection_digest,
            "created_at_ms": int(self.created_at_ms),
            "deadline_at_ms": int(self.deadline_at_ms),
            "max_output_bytes": int(self.max_output_bytes),
            "owner_id_exposed_to_brain": False,
            "brain_supplies_arguments": False,
            "brain_supplies_bounded_typed_arguments": True,
            "filesystem_authority": False,
            "shell_authority": False,
            "subprocess_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
        }


@dataclass(frozen=True, slots=True)
class LocalToolCapabilityResult:
    ok: bool
    reason: str
    owner_id: str
    target_ref: str
    output_schema: str
    output: Mapping[str, Any]
    observed_at_ms: int
    expires_at_ms: int = 0
    provenance_refs: tuple[str, ...] = ()
    schema: str = BRAIN_TOOL_LOCAL_RESULT_SCHEMA

    def __post_init__(self) -> None:
        _text(self.reason, code="EC2_LOCAL_REASON_INVALID", limit=1_500)
        _opaque_ref(self.owner_id, code="EC2_LOCAL_OWNER_ID_INVALID")
        _opaque_ref(self.target_ref, code="EC2_LOCAL_TARGET_REF_INVALID")
        _text(self.output_schema, code="EC2_LOCAL_OUTPUT_SCHEMA_INVALID", limit=256)
        if isinstance(self.observed_at_ms, bool) or not isinstance(self.observed_at_ms, int) or self.observed_at_ms <= 0:
            raise BrainToolWorkspaceCapabilityError("EC2_LOCAL_OBSERVED_AT_INVALID")
        if isinstance(self.expires_at_ms, bool) or not isinstance(self.expires_at_ms, int) or self.expires_at_ms < 0:
            raise BrainToolWorkspaceCapabilityError("EC2_LOCAL_EXPIRES_AT_INVALID")
        if self.expires_at_ms and self.expires_at_ms <= self.observed_at_ms:
            raise BrainToolWorkspaceCapabilityError("EC2_LOCAL_EXPIRY_INVALID")
        _tuple_text(self.provenance_refs, code="EC2_LOCAL_PROVENANCE_INVALID", max_items=16)


@dataclass(frozen=True, slots=True)
class BrainToolCapabilityResult:
    result_id: str
    session_id: str
    work_ref: str
    plan_id: str
    binding_id: str
    capability_ref: str
    capability_family: str
    effect_class: str
    target_ref: str
    operation_ref: str
    status: str
    ok: bool
    reason: str
    output_schema: str
    output: Mapping[str, Any]
    source_evidence_refs: tuple[str, ...]
    completed_at_ms: int
    operation_state: str = OP_COMPLETED
    effect_known: bool = True
    retry_safe: bool = False
    late_result_possible: bool = False
    schema: str = BRAIN_TOOL_RESULT_SCHEMA
    contract: str = BRAIN_TOOL_WORKSPACE_CAPABILITY_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "result_id": self.result_id,
            "session_id": self.session_id,
            "work_ref": self.work_ref,
            "plan_id": self.plan_id,
            "binding_id": self.binding_id,
            "capability_ref": self.capability_ref,
            "capability_family": self.capability_family,
            "effect_class": self.effect_class,
            "target_ref": self.target_ref,
            "operation_ref": self.operation_ref,
            "status": self.status,
            "ok": bool(self.ok),
            "reason": self.reason,
            "output_schema": self.output_schema,
            "output": dict(self.output),
            "source_evidence_refs": list(self.source_evidence_refs),
            "completed_at_ms": int(self.completed_at_ms),
            "operation_state": self.operation_state,
            "effect_known": bool(self.effect_known),
            "retry_safe": bool(self.retry_safe),
            "late_result_possible": bool(self.late_result_possible),
            "blind_retry_allowed": bool(self.retry_safe),
            "structured_result_only": True,
            "raw_binary_embedded": False,
            "filesystem_path_exposed": False,
            "shell_command_exposed": False,
            "subprocess_handle_exposed": False,
            "external_endpoint_exposed": False,
            "owner_id_exposed_to_brain": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "memory_write_authority": False,
            "scene_truth_authority": False,
            "capability_admission_authority": False,
            "trust_authority": False,
            "network_authority": False,
        }


ToolCapabilityOwner = Callable[[BrainToolCapabilityPlan], LocalToolCapabilityResult]


class BrainToolWorkspaceCapabilityBus:
    """Explicit-call, product-owned typed capability bus.

    This class owns only exact binding/admission, one-shot owner invocation, bounded
    result validation, and BE1 result projection.  Capability implementation and
    side-effect semantics remain with registered local product owners.
    """

    def __init__(
        self,
        kernel: BrainTaskKernel,
        bindings: Sequence[BrainToolCapabilityBinding],
        owners: Mapping[str, ToolCapabilityOwner],
        *,
        max_recent_results_per_session: int = 16,
        result_ttl_ms: int = DEFAULT_RESULT_TTL_MS,
    ) -> None:
        if not isinstance(kernel, BrainTaskKernel):
            raise BrainToolWorkspaceCapabilityError("EC2_KERNEL_TYPE_INVALID")
        if not 1 <= len(bindings) <= MAX_BINDINGS:
            raise BrainToolWorkspaceCapabilityError("EC2_BINDING_COUNT_INVALID")
        if not isinstance(owners, Mapping):
            raise BrainToolWorkspaceCapabilityError("EC2_OWNER_MAP_INVALID")
        _positive_int(max_recent_results_per_session, code="EC2_RESULT_BUDGET_INVALID", minimum=1, maximum=128)
        _positive_int(result_ttl_ms, code="EC2_RESULT_TTL_INVALID", minimum=1_000, maximum=10 * 60 * 1000)
        self._kernel = kernel
        self._bindings: dict[str, BrainToolCapabilityBinding] = {}
        self._capability_refs: set[str] = set()
        for binding in bindings:
            if not isinstance(binding, BrainToolCapabilityBinding):
                raise BrainToolWorkspaceCapabilityError("EC2_BINDING_TYPE_INVALID")
            if binding.binding_id in self._bindings or binding.capability_ref in self._capability_refs:
                raise BrainToolWorkspaceCapabilityError("EC2_BINDING_DUPLICATE")
            if binding.owner_id not in owners or not callable(owners[binding.owner_id]):
                raise BrainToolWorkspaceCapabilityError("EC2_BINDING_OWNER_UNAVAILABLE")
            self._bindings[binding.binding_id] = binding
            self._capability_refs.add(binding.capability_ref)
        self._owners = dict(owners)
        self._result_budget = int(max_recent_results_per_session)
        self._result_ttl_ms = int(result_ttl_ms)
        self._plans: dict[str, BrainToolCapabilityPlan] = {}
        self._work_plan: dict[tuple[str, str], str] = {}
        self._consumed_plans: set[str] = set()
        self._results: dict[str, list[tuple[BrainToolCapabilityResult, tuple[BrainContextSourceFact, ...]]]] = {}
        self._owner_invocation_count = 0
        self._released_session_count = 0
        self._released_plan_count = 0
        self._released_result_count = 0
        self._operation_supervisor = BrainOperationSupervisor(name="ec2-tool-owner")
        self._capability_catalog_digest = _digest([
            self._bindings[key].public_dict() for key in sorted(self._bindings)
        ])

    def authoritative_capability_refs(self) -> tuple[str, ...]:
        return tuple(sorted(self._capability_refs))

    def _capability_handle_record(
        self,
        *,
        session_id: str,
        binding: BrainToolCapabilityBinding,
    ) -> BrainCapabilityHandleRecord:
        session = _text(session_id, code="EC2_HANDLE_SESSION_ID_INVALID")
        argument_schema_digest = _rtu1r_stable_digest(dict(binding.argument_schema))
        grounding_mode = (
            GROUNDING_READ_ONLY_BOOTSTRAP
            if binding.effect_class == "READ_ONLY"
            else GROUNDING_CURRENT_FRESH_REQUIRED
        )
        handle = derive_capability_handle(
            session_id=session,
            catalog_digest=self._capability_catalog_digest,
            capability_ref=binding.capability_ref,
            binding_id=binding.binding_id,
            argument_schema_digest=argument_schema_digest,
            effect_class=binding.effect_class,
        )
        return BrainCapabilityHandleRecord(
            capability_handle=handle,
            session_id=session,
            capability_ref=binding.capability_ref,
            binding_id=binding.binding_id,
            catalog_digest=self._capability_catalog_digest,
            argument_schema_digest=argument_schema_digest,
            effect_class=binding.effect_class,
            availability_state=binding.availability_state,
            grounding_mode=grounding_mode,
        )

    def authoritative_capability_handle_records(
        self,
        session_id: str,
    ) -> tuple[BrainCapabilityHandleRecord, ...]:
        """Return the product-owned session/catalog-bound handle registry for BE3.

        These records are identity mediation metadata only.  They do not expose an
        owner callable, grant execution authority, or introduce a second runtime.
        """
        return tuple(
            self._capability_handle_record(session_id=session_id, binding=self._bindings[key])
            for key in sorted(self._bindings)
        )

    def capability_handle_for(self, session_id: str, selector: str) -> str:
        """Resolve an internal binding/capability selector to its Brain-facing handle.

        This helper is product-side only.  It exists so capability catalog owners can
        return opaque handles without publishing binding identity.
        """
        wanted = _text(selector, code="EC2_HANDLE_SELECTOR_INVALID")
        for binding in self._bindings.values():
            if wanted in {binding.binding_id, binding.capability_ref}:
                return self._capability_handle_record(session_id=session_id, binding=binding).capability_handle
        raise BrainToolWorkspaceCapabilityError("EC2_HANDLE_SELECTOR_NOT_FOUND")

    def _prerequisite_provider_cards(
        self,
        *,
        session_id: str,
        binding: BrainToolCapabilityBinding,
    ) -> list[dict[str, Any]]:
        """Resolve current authorized producers for declared missing-fact families.

        This is bounded disclosure only.  It never selects or invokes a provider and
        never stores opaque handles in static metadata.
        """
        rows: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for requirement in binding.requires:
            for provider in sorted(self._bindings.values(), key=lambda item: item.binding_id):
                if provider.binding_id == binding.binding_id:
                    continue
                if str(provider.availability_state or "").upper() != "AVAILABLE":
                    continue
                productions = [
                    production
                    for production in provider.produces
                    if production.fact_kind == requirement.fact_kind and production.scope == requirement.scope
                ]
                if not productions:
                    continue
                # A producer that itself requires the exact fact it would provide
                # cannot bootstrap this missing prerequisite.  Do not advertise such
                # a cyclic/self-dependent producer as a current provider candidate.
                if any(
                    item.fact_kind == requirement.fact_kind and item.scope == requirement.scope
                    for item in provider.requires
                ):
                    continue
                key = (requirement.fact_kind, provider.binding_id)
                if key in seen:
                    continue
                seen.add(key)
                record = self._capability_handle_record(session_id=session_id, binding=provider)
                card = brain_capability_card(
                    record=record,
                    purpose=provider.description,
                    capability_family=provider.capability_family,
                    semantic_tags=provider.semantic_tags,
                    argument_schema=provider.argument_schema,
                )
                card["requires"] = [item.public_dict() for item in provider.requires]
                card["produces"] = [item.public_dict() for item in provider.produces]
                rows.append({
                    **card,
                    "provides_fact_kind": requirement.fact_kind,
                    "satisfies_argument_paths": [item[0] for item in requirement.argument_bindings],
                    "provider_disclosure_reason": "DECLARED_FACT_PRODUCER",
                    "auto_selected": False,
                    "auto_invoked": False,
                })
                if len(rows) >= 16:
                    return rows
        return rows

    def brain_capability_card_for_handle(self, session_id: str, capability_handle: str) -> dict[str, Any]:
        wanted = _text(capability_handle, code="EC2_CAPABILITY_HANDLE_INVALID")
        for binding in self._bindings.values():
            record = self._capability_handle_record(session_id=session_id, binding=binding)
            if record.capability_handle == wanted:
                card = brain_capability_card(
                    record=record,
                    purpose=binding.description,
                    capability_family=binding.capability_family,
                    semantic_tags=binding.semantic_tags,
                    argument_schema=binding.argument_schema,
                )
                card["requires"] = [item.public_dict() for item in binding.requires]
                card["produces"] = [item.public_dict() for item in binding.produces]
                card["prerequisite_providers"] = self._prerequisite_provider_cards(
                    session_id=session_id,
                    binding=binding,
                )
                card["prerequisite_provider_count"] = len(card["prerequisite_providers"])
                card["prerequisite_providers_are_disclosure_only"] = True
                card["backend_auto_planning"] = False
                return card
        raise BrainToolWorkspaceCapabilityError("EC2_CAPABILITY_HANDLE_NOT_FOUND")

    def authoritative_catalog_brain_cards(self, session_id: str) -> tuple[dict[str, Any], ...]:
        return tuple(
            self.brain_capability_card_for_handle(
                session_id,
                self._capability_handle_record(session_id=session_id, binding=self._bindings[key]).capability_handle,
            )
            for key in sorted(self._bindings)
        )

    def authoritative_capability_pairs(self) -> tuple[tuple[str, str], ...]:
        """Exact product-owned (capability_ref, binding_id) pairs for BE3 identity admission.

        This is identity metadata only: it grants no execution authority and exposes no
        owner implementation.  BE3 uses it to reject provider candidates that mix one
        capability's public ref with another binding id before EC2 planning.
        """
        return tuple(
            sorted(
                (binding.capability_ref, binding.binding_id)
                for binding in self._bindings.values()
            )
        )

    def authoritative_readonly_capability_pairs(self) -> tuple[tuple[str, str], ...]:
        """Exact product-owned (capability_ref, binding_id) pairs safe for read-only bootstrap.

        These pairs do not grant execution authority. They let BE3/EC2 distinguish
        bounded read-only discovery/inspection from capabilities whose effect class
        requires current fresh evidence before local execution can even be planned.
        """
        return tuple(
            sorted(
                (binding.capability_ref, binding.binding_id)
                for binding in self._bindings.values()
                if binding.effect_class == "READ_ONLY"
            )
        )

    @property
    def authoritative_catalog_digest(self) -> str:
        return self._capability_catalog_digest

    def authoritative_catalog_public_rows(self) -> tuple[dict[str, Any], ...]:
        """Return the immutable public EC2 binding catalog without owner identities.

        This is the authoritative product capability catalog used for read-only
        discovery/expansion.  It is intentionally independent of BE1 top-k
        projection and grants no execution authority.
        """

        return tuple(
            dict(self._bindings[key].public_dict())
            for key in sorted(self._bindings)
        )

    @property
    def capability_catalog_digest(self) -> str:
        return self._capability_catalog_digest

    def cancel_plan(self, plan_id: str, *, reason: str = "ec2_local_cancel") -> bool:
        return self._operation_supervisor.cancel(str(plan_id or ""), reason=reason)

    def cancel_session(self, session_id: str, *, reason: str = "session_cancelled") -> int:
        """Accepted exact-plan signals, not terminal/cleanup confirmations."""
        return sum(
            self._operation_supervisor.cancel(plan.plan_id, reason=reason)
            for plan in tuple(self._plans.values()) if plan.session_id == session_id
        )

    def cancel_all(self, *, reason: str = "ec2_local_cancel") -> int:
        return self._operation_supervisor.cancel_all(reason=reason)

    def release_session(self, session_id: str) -> dict[str, int]:
        session = str(session_id or "").strip()
        if not session:
            raise BrainToolWorkspaceCapabilityError("EC2_RELEASE_SESSION_ID_REQUIRED")
        if self._operation_supervisor.active_count() > 0:
            raise BrainToolWorkspaceCapabilityError("EC2_RELEASE_ACTIVE_OPERATION_FORBIDDEN")
        plan_ids = {plan_id for plan_id, plan in self._plans.items() if plan.session_id == session}
        for plan_id in plan_ids:
            self._plans.pop(plan_id, None)
        for key in [key for key in self._work_plan if key[0] == session]:
            self._work_plan.pop(key, None)
        self._consumed_plans.difference_update(plan_ids)
        result_count = len(self._results.pop(session, []))
        self._released_session_count += 1
        self._released_plan_count += len(plan_ids)
        self._released_result_count += result_count
        return {"released_session_count": 1, "released_plan_count": len(plan_ids), "released_result_count": result_count}

    def _pending_tool_work(self, session_id: str, work_ref: str) -> BrainTaskWorkItem:
        session = self._kernel.session(session_id)
        if session.status != "RUNNING":
            raise BrainToolWorkspaceCapabilityError("EC2_SESSION_NOT_RUNNING")
        try:
            work = session.outstanding_work[work_ref]
        except KeyError as exc:
            raise BrainToolWorkspaceCapabilityError("EC2_WORK_NOT_FOUND") from exc
        if work.status != "PENDING":
            raise BrainToolWorkspaceCapabilityError("EC2_WORK_NOT_PENDING")
        if work.work_kind != TOOL_WORK_KIND or work.route_owner != TOOL_ROUTE_OWNER:
            raise BrainToolWorkspaceCapabilityError("EC2_WORK_NOT_REASONING_CAPABILITY_REQUEST")
        return work

    def available_capability_handle_source_facts(
        self,
        *,
        session_id: str,
        now_ms: int | None = None,
    ) -> tuple[BrainContextSourceFact, ...]:
        """Project only opaque handle cards to a replaceable Brain.

        Unlike the legacy internal/public binding descriptor surface, this projection
        contains no ``capability_ref``/``binding_id``/target/operation/profile wiring.
        The AVAILABLE_CAPABILITY ref itself is the opaque handle and is deliberately
        not usable as freshness evidence.
        """
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        result: list[BrainContextSourceFact] = []
        for binding in sorted(self._bindings.values(), key=lambda item: item.binding_id):
            record = self._capability_handle_record(session_id=session_id, binding=binding)
            card = self.brain_capability_card_for_handle(session_id, record.capability_handle)
            result.append(
                create_brain_context_source_fact(
                    kind="AVAILABLE_CAPABILITY",
                    ref=record.capability_handle,
                    source_schema=card["schema"],
                    payload=card,
                    summary=(
                        f"Product capability {binding.description or binding.capability_family} is callable by "
                        "opaque capability_handle plus typed arguments; identity, grounding, and execution routing remain product-owned."
                    ),
                    observed_at_ms=max(1, now),
                    freshness="NOT_APPLICABLE",
                    priority=99 if binding.bootstrap_visible else 85,
                    required=bool(binding.bootstrap_visible),
                    relevance_terms=(
                        "tool",
                        "workspace",
                        binding.capability_family.lower(),
                        *tuple(tag.lower() for tag in binding.semantic_tags),
                    ),
                )
            )
        return tuple(result)

    def available_capability_source_facts(self, *, now_ms: int | None = None) -> tuple[BrainContextSourceFact, ...]:
        """Legacy binding-descriptor projection retained for deterministic history tests.

        RTU1R product lifecycle code must use ``available_capability_handle_source_facts``.
        This method is not the replaceable-Brain product port.
        """
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        result: list[BrainContextSourceFact] = []
        for binding in sorted(self._bindings.values(), key=lambda item: item.binding_id):
            public = binding.public_dict()
            result.append(
                create_brain_context_source_fact(
                    kind="AVAILABLE_CAPABILITY",
                    ref=binding.capability_ref,
                    source_schema=BRAIN_TOOL_CAPABILITY_SCHEMA,
                    payload=public,
                    summary=(
                        f"Tool/workspace capability {binding.capability_ref} provides product-owned "
                        f"{binding.capability_family} / {binding.operation_ref} for {binding.target_ref}; "
                        "arguments and implementation authority remain local to the product."
                    ),
                    observed_at_ms=max(1, now),
                    freshness="NOT_APPLICABLE",
                    priority=99 if binding.bootstrap_visible else 85,
                    required=bool(binding.bootstrap_visible),
                    relevance_terms=(
                        "tool",
                        "workspace",
                        binding.capability_family.lower(),
                        *tuple(tag.lower() for tag in binding.semantic_tags),
                    ),
                )
            )
        return tuple(result)

    def create_plan(
        self,
        *,
        session_id: str,
        work_ref: str,
        current_projection: BrainContextProjection,
        now_ms: int | None = None,
    ) -> BrainToolCapabilityPlan:
        work = self._pending_tool_work(session_id, work_ref)
        session = self._kernel.session(session_id)
        if not isinstance(current_projection, BrainContextProjection):
            raise BrainToolWorkspaceCapabilityError("EC2_PROJECTION_TYPE_INVALID")
        if current_projection.goal_ref != session.goal_ref:
            raise BrainToolWorkspaceCapabilityError("EC2_PROJECTION_GOAL_MISMATCH")
        binding = self._bindings.get(work.candidate_ref)
        if binding is None:
            raise BrainToolWorkspaceCapabilityError("EC2_BINDING_NOT_FOUND")
        if work.subject_ref != binding.capability_ref:
            raise BrainToolWorkspaceCapabilityError("EC2_CAPABILITY_SUBJECT_BINDING_MISMATCH")
        if binding.allowed_goal_refs and session.goal_ref not in binding.allowed_goal_refs:
            raise BrainToolWorkspaceCapabilityError("EC2_BINDING_GOAL_NOT_ALLOWED")
        # Provider structured-output grammars improve model usability, but the
        # authoritative product binding still owns the typed argument contract.
        # Reject a handle/schema mismatch before any owner invocation.
        validate_typed_capability_arguments(work.arguments, binding.argument_schema)
        key = (session_id, work_ref)
        if key in self._work_plan:
            raise BrainToolWorkspaceCapabilityError("EC2_WORK_ALREADY_PLANNED")

        current_fresh_refs = {
            item.source.ref
            for item in current_projection.selected
            if item.source.kind
            in {"FRESH_EVIDENCE", "WORLD_STATE", "RECENT_ACTION_RESULT", "COGNITIVE_STATE", "HONEYCOMB_ADVICE"}
            and item.effective_freshness == "FRESH"
        }
        grounded = tuple(ref for ref in work.evidence_refs if ref in current_fresh_refs)
        if binding.effect_class != "READ_ONLY":
            if not current_fresh_refs:
                raise BrainToolWorkspaceCapabilityError("EC2_FRESH_CURRENT_EVIDENCE_REQUIRED")
            if not grounded:
                raise BrainToolWorkspaceCapabilityError("EC2_ORIGINAL_GROUNDING_NOT_FRESH")
        elif work.evidence_refs and not grounded:
            # A read-only request may explicitly bootstrap with *no* world evidence,
            # but once the Brain claims evidence provenance it must still be current.
            # This preserves provenance integrity and prevents stale refs being used
            # merely because the selected capability itself is read-only.
            raise BrainToolWorkspaceCapabilityError("EC2_ORIGINAL_GROUNDING_NOT_FRESH")

        # READ_ONLY capabilities may bootstrap from their exact product-owned binding
        # with an empty evidence_refs list, without inventing unrelated world evidence.
        # Any claimed evidence must remain fresh; effectful capabilities always keep
        # the stricter current-fresh-evidence rule above.  The exact binding catalog
        # remains authoritative; BE1 visibility is discovery, not authority.

        # The exact binding catalog is authoritative.  BE1's bounded top-k capability
        # projection is only a discovery/visibility surface and must not revoke an
        # already product-admitted capability merely because it was omitted this turn.
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        body = {
            "session_id": session_id,
            "work_ref": work_ref,
            "route_ticket_id": work.route_ticket_id,
            "goal_ref": session.goal_ref,
            "binding_id": binding.binding_id,
            "capability_ref": binding.capability_ref,
            "capability_family": binding.capability_family,
            "effect_class": binding.effect_class,
            "target_ref": binding.target_ref,
            "operation_ref": binding.operation_ref,
            "profile_ref": binding.profile_ref,
            "source_evidence_refs": list(grounded),
            "request_arguments": dict(work.arguments),
            "capability_catalog_digest": self._capability_catalog_digest,
            "projection_digest": current_projection.projection_digest,
            "created_at_ms": now,
            "deadline_at_ms": now + binding.deadline_ms,
        }
        plan = BrainToolCapabilityPlan(
            plan_id="brain.tool.plan." + _digest(body).split(":", 1)[1][:32],
            session_id=session_id,
            work_ref=work_ref,
            route_ticket_id=work.route_ticket_id,
            goal_ref=session.goal_ref,
            binding_id=binding.binding_id,
            capability_ref=binding.capability_ref,
            capability_family=binding.capability_family,
            effect_class=binding.effect_class,
            owner_id=binding.owner_id,
            target_ref=binding.target_ref,
            operation_ref=binding.operation_ref,
            profile_ref=binding.profile_ref,
            result_schema=binding.result_schema,
            source_evidence_refs=grounded,
            request_summary=_text(work.summary, code="EC2_REQUEST_SUMMARY_INVALID", limit=2_000),
            request_arguments=dict(work.arguments),
            capability_catalog_digest=self._capability_catalog_digest,
            current_projection_digest=current_projection.projection_digest,
            created_at_ms=now,
            deadline_at_ms=now + binding.deadline_ms,
            max_output_bytes=binding.max_output_bytes,
        )
        self._plans[plan.plan_id] = plan
        self._work_plan[key] = plan.plan_id
        return plan

    @staticmethod
    def _brain_public_prerequisite_feedback(reason: str) -> dict[str, Any]:
        """Translate issuance/fact failures into bounded product-owned next-fact hints.

        This never repairs arguments or dispatches another capability.  It only tells
        a replaceable Brain which product-issued fact is missing after an owner has
        already failed closed.
        """
        text = str(reason or "")
        if "WORKSPACE_READ_RESOURCE_NOT_ISSUED_TO_SESSION" in text or "WORKSPACE_RESOURCE_NOT_ISSUED_TO_SESSION" in text:
            return {
                "missing_fact_kind": "SESSION_ISSUED_SOURCE_RESOURCE_REF",
                "argument_path": "resource_ref",
                "discover_via_semantics": ["workspace", "search", "source", "opaque_resource"],
                "message": "The supplied resource_ref was not issued to this session. Discover the source resource first; do not invent or derive an opaque ref.",
            }
        if "TASK_REF_NOT_ISSUED_TO_SESSION" in text or "TASK_CATALOG_TASK_REF_NOT_ISSUED" in text:
            return {
                "missing_fact_kind": "SESSION_ISSUED_REGISTERED_TASK_REF",
                "argument_path": "task_ref",
                "discover_via_semantics": ["registered_task", "task", "catalog", "search"],
                "message": "The supplied task_ref was not issued to this session. Discover the registered task first; do not guess a task identity.",
            }
        if "LOG_REF_NOT_ISSUED_TO_SESSION" in text:
            return {
                "missing_fact_kind": "SESSION_ISSUED_TASK_LOG_REF",
                "argument_path": "log_ref",
                "discover_via_semantics": ["registered_task", "run", "test", "log"],
                "message": "The supplied log_ref was not issued to this session. Obtain it from an actual registered-task result first.",
            }
        return {}

    def _brain_public_result_payload(self, result: BrainToolCapabilityResult) -> dict[str, Any]:
        binding = self._bindings.get(result.binding_id)
        if binding is None:
            raise BrainToolWorkspaceCapabilityError("EC2_RESULT_BINDING_NOT_FOUND")
        handle = self.capability_handle_for(result.session_id, result.binding_id)
        return {
            "schema": BRAIN_TOOL_PUBLIC_RESULT_SCHEMA,
            "contract": BRAIN_TOOL_WORKSPACE_CAPABILITY_CONTRACT,
            "result_id": result.result_id,
            "capability_handle": handle,
            "status": result.status,
            "ok": bool(result.ok),
            "reason": result.reason,
            "output_schema": result.output_schema,
            "output": dict(result.output),
            "prerequisite_feedback": self._brain_public_prerequisite_feedback(result.reason),
            "completed_at_ms": int(result.completed_at_ms),
            "operation_state": result.operation_state,
            "effect_known": bool(result.effect_known),
            "retry_safe": bool(result.retry_safe),
            "late_result_possible": bool(result.late_result_possible),
            "invocation_identity_surface": "capability_handle",
            "internal_binding_identity_exposed": False,
            "host_owned_grounding_provenance": True,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
        }

    def perform_plan(self, plan_id: str, *, now_ms: int | None = None) -> BrainToolCapabilityResult:
        plan = self._plans.get(str(plan_id or ""))
        if plan is None:
            raise BrainToolWorkspaceCapabilityError("EC2_PLAN_NOT_FOUND")
        if plan.plan_id in self._consumed_plans:
            raise BrainToolWorkspaceCapabilityError("EC2_PLAN_REPLAY_REJECTED")
        work = self._pending_tool_work(plan.session_id, plan.work_ref)
        if work.route_ticket_id != plan.route_ticket_id:
            raise BrainToolWorkspaceCapabilityError("EC2_PLAN_WORK_BINDING_MISMATCH")
        start_now = int(now_ms if now_ms is not None else time.time() * 1000)
        if start_now > plan.deadline_at_ms:
            return self._finalize_failure(
                plan,
                status=RESULT_TIMED_OUT,
                reason="EC2_PLAN_DEADLINE_EXPIRED",
                now_ms=start_now,
                operation_state=OP_TIMED_OUT_KNOWN_NO_EFFECT,
                effect_known=True,
                retry_safe=True,
            )

        owner = self._owners.get(plan.owner_id)
        if not callable(owner):
            return self._finalize_failure(
                plan,
                status=RESULT_FAILED,
                reason="EC2_OWNER_UNAVAILABLE",
                now_ms=start_now,
                operation_state=OP_FAILED,
                effect_known=True,
                retry_safe=True,
            )

        self._owner_invocation_count += 1
        remaining_ms = max(1, plan.deadline_at_ms - start_now)
        operation = self._operation_supervisor.invoke(
            operation_id=plan.plan_id,
            cancel_event=self._kernel.session(plan.session_id).cancellation_event,
            owner=owner,
            plan=plan,
            timeout_ms=remaining_ms,
            effect_class=plan.effect_class,
        )
        completed = (
            int(time.time() * 1000)
            if now_ms is None
            else min(plan.deadline_at_ms, start_now + int(operation.elapsed_ms))
        )
        if operation.state == OP_TIMED_OUT_KNOWN_NO_EFFECT:
            return self._finalize_failure(
                plan, status=RESULT_TIMED_OUT, reason="EC2_OWNER_DEADLINE_EXCEEDED", now_ms=completed,
                operation_state=operation.state, effect_known=True, retry_safe=True,
                late_result_possible=operation.late_result_possible,
            )
        if operation.state == OP_EFFECT_UNKNOWN:
            return self._finalize_failure(
                plan, status=RESULT_EFFECT_UNKNOWN, reason="EC2_OWNER_DEADLINE_EFFECT_UNKNOWN", now_ms=completed,
                operation_state=operation.state, effect_known=False, retry_safe=False,
                late_result_possible=operation.late_result_possible,
            )
        if operation.state == OP_CANCELLED:
            return self._finalize_failure(
                plan, status=RESULT_CANCELLED, reason=f"EC2_OWNER_CANCELLED:{operation.cancel_reason or 'local_cancel'}", now_ms=completed,
                operation_state=operation.state, effect_known=True, retry_safe=True,
                late_result_possible=operation.late_result_possible,
            )
        if operation.state == OP_CANCEL_REQUESTED_EFFECT_UNKNOWN:
            return self._finalize_failure(
                plan, status=RESULT_CANCEL_REQUESTED_EFFECT_UNKNOWN,
                reason=f"EC2_OWNER_CANCEL_REQUESTED_EFFECT_UNKNOWN:{operation.cancel_reason or 'local_cancel'}", now_ms=completed,
                operation_state=operation.state, effect_known=False, retry_safe=False,
                late_result_possible=operation.late_result_possible,
            )
        if operation.state == OP_FAILED:
            status = RESULT_FAILED if operation.effect_known else RESULT_EFFECT_UNKNOWN
            return self._finalize_failure(
                plan, status=status,
                reason=(
                    f"EC2_OWNER_INVOCATION_FAILED:{operation.error_type}:{operation.error_detail[:256]}"
                    if operation.effect_known
                    else f"EC2_OWNER_INVOCATION_FAILED_EFFECT_UNKNOWN:{operation.error_type}:{operation.error_detail[:256]}"
                ),
                now_ms=completed, operation_state=operation.state, effect_known=operation.effect_known,
                retry_safe=operation.retry_safe, late_result_possible=operation.late_result_possible,
            )
        if operation.state != OP_COMPLETED:
            return self._finalize_failure(
                plan, status=RESULT_FAILED, reason=f"EC2_OWNER_OPERATION_STATE_INVALID:{operation.state}", now_ms=completed,
                operation_state=operation.state, effect_known=operation.effect_known, retry_safe=False,
                late_result_possible=operation.late_result_possible,
            )
        local = operation.value
        read_only = plan.effect_class == "READ_ONLY"
        if not isinstance(local, LocalToolCapabilityResult):
            return self._finalize_failure(
                plan, status=(RESULT_FAILED if read_only else RESULT_EFFECT_UNKNOWN),
                reason="EC2_OWNER_RESULT_TYPE_INVALID", now_ms=completed, operation_state=OP_COMPLETED,
                effect_known=read_only, retry_safe=read_only,
            )
        if local.owner_id != plan.owner_id or local.target_ref != plan.target_ref:
            return self._finalize_failure(
                plan, status=(RESULT_FAILED if read_only else RESULT_EFFECT_UNKNOWN),
                reason="EC2_OWNER_RESULT_BINDING_MISMATCH", now_ms=completed, operation_state=OP_COMPLETED,
                effect_known=read_only, retry_safe=read_only,
            )
        if not local.ok:
            return self._finalize_failure(
                plan, status=(RESULT_FAILED if read_only else RESULT_EFFECT_UNKNOWN),
                reason=local.reason or "EC2_OWNER_RESULT_FAILED", now_ms=completed, operation_state=OP_COMPLETED,
                effect_known=read_only, retry_safe=read_only,
            )
        if local.output_schema != plan.result_schema:
            return self._finalize_failure(
                plan, status=(RESULT_FAILED if read_only else RESULT_EFFECT_UNKNOWN),
                reason="EC2_OWNER_RESULT_SCHEMA_MISMATCH", now_ms=completed, operation_state=OP_COMPLETED,
                effect_known=read_only, retry_safe=read_only,
            )
        if local.expires_at_ms and completed > local.expires_at_ms:
            return self._finalize_failure(
                plan, status=(RESULT_FAILED if read_only else RESULT_EFFECT_UNKNOWN),
                reason="EC2_OWNER_RESULT_EXPIRED", now_ms=completed, operation_state=OP_COMPLETED,
                effect_known=read_only, retry_safe=read_only,
            )

        try:
            output = _safe_structured_output(local.output, max_bytes=plan.max_output_bytes)
            if _public_output_has_forbidden_authority_shape(output):
                raise BrainToolWorkspaceCapabilityError("EC2_LOCAL_OUTPUT_AUTHORITY_SHAPE_FORBIDDEN")
        except Exception as exc:
            return self._finalize_failure(
                plan, status=(RESULT_FAILED if read_only else RESULT_EFFECT_UNKNOWN),
                reason=f"EC2_OUTPUT_REJECTED:{exc}", now_ms=completed, operation_state=OP_COMPLETED,
                effect_known=read_only, retry_safe=read_only,
            )

        body = {
            "session_id": plan.session_id,
            "work_ref": plan.work_ref,
            "plan_id": plan.plan_id,
            "binding_id": plan.binding_id,
            "capability_ref": plan.capability_ref,
            "capability_family": plan.capability_family,
            "effect_class": plan.effect_class,
            "target_ref": plan.target_ref,
            "operation_ref": plan.operation_ref,
            "status": RESULT_SUCCEEDED,
            "output_schema": local.output_schema,
            "output_digest": _digest(output),
            "source_evidence_refs": list(plan.source_evidence_refs),
            "completed_at_ms": completed,
            "operation_state": OP_COMPLETED,
            "effect_known": True,
        }
        result = BrainToolCapabilityResult(
            result_id="brain.tool.result." + _digest(body).split(":", 1)[1][:32],
            session_id=plan.session_id,
            work_ref=plan.work_ref,
            plan_id=plan.plan_id,
            binding_id=plan.binding_id,
            capability_ref=plan.capability_ref,
            capability_family=plan.capability_family,
            effect_class=plan.effect_class,
            target_ref=plan.target_ref,
            operation_ref=plan.operation_ref,
            status=RESULT_SUCCEEDED,
            ok=True,
            reason="EC2_CAPABILITY_COMPLETED",
            output_schema=local.output_schema,
            output=output,
            source_evidence_refs=plan.source_evidence_refs,
            completed_at_ms=completed,
        )
        fact = create_brain_context_source_fact(
            kind="FRESH_EVIDENCE",
            ref=result.result_id,
            source_schema=BRAIN_TOOL_PUBLIC_RESULT_SCHEMA,
            payload=self._brain_public_result_payload(result),
            summary=f"Body capability completed with structured {local.output_schema} output.",
            observed_at_ms=max(1, local.observed_at_ms),
            expires_at_ms=(local.expires_at_ms or completed + self._result_ttl_ms),
            freshness="FRESH",
            priority=95,
            provenance_refs=(),
            relevance_terms=("tool", "workspace", "result", plan.capability_family.lower()),
        )
        self._finalize(plan, result, (fact,), completed)
        return result

    def _finalize_failure(
        self,
        plan: BrainToolCapabilityPlan,
        *,
        status: str,
        reason: str,
        now_ms: int,
        operation_state: str = OP_FAILED,
        effect_known: bool = True,
        retry_safe: bool = False,
        late_result_possible: bool = False,
    ) -> BrainToolCapabilityResult:
        body = {
            "session_id": plan.session_id,
            "work_ref": plan.work_ref,
            "plan_id": plan.plan_id,
            "binding_id": plan.binding_id,
            "status": status,
            "reason": reason,
            "completed_at_ms": int(now_ms),
        }
        result = BrainToolCapabilityResult(
            result_id="brain.tool.result." + _digest(body).split(":", 1)[1][:32],
            session_id=plan.session_id,
            work_ref=plan.work_ref,
            plan_id=plan.plan_id,
            binding_id=plan.binding_id,
            capability_ref=plan.capability_ref,
            capability_family=plan.capability_family,
            effect_class=plan.effect_class,
            target_ref=plan.target_ref,
            operation_ref=plan.operation_ref,
            status=status,
            ok=False,
            reason=_text(reason, code="EC2_RESULT_REASON_INVALID", limit=1_500),
            output_schema=plan.result_schema,
            output={},
            source_evidence_refs=plan.source_evidence_refs,
            completed_at_ms=int(now_ms),
            operation_state=operation_state,
            effect_known=effect_known,
            retry_safe=retry_safe,
            late_result_possible=late_result_possible,
        )
        fact = create_brain_context_source_fact(
            kind="FRESH_EVIDENCE",
            ref=result.result_id,
            source_schema=BRAIN_TOOL_PUBLIC_RESULT_SCHEMA,
            payload=self._brain_public_result_payload(result),
            summary=f"Body capability {status.lower()}: {result.reason}.",
            observed_at_ms=max(1, int(now_ms)),
            expires_at_ms=int(now_ms) + self._result_ttl_ms,
            freshness="FRESH",
            priority=95,
            provenance_refs=(),
            relevance_terms=("tool", "workspace", status.lower(), plan.capability_family.lower()),
        )
        self._finalize(plan, result, (fact,), int(now_ms))
        return result

    def _finalize(
        self,
        plan: BrainToolCapabilityPlan,
        result: BrainToolCapabilityResult,
        facts: tuple[BrainContextSourceFact, ...],
        now_ms: int,
    ) -> None:
        with self._kernel.transition_lock:
            self._consumed_plans.add(plan.plan_id)
            if self._kernel.session(plan.session_id).cancellation_event.is_set():
                return
            self._kernel.resolve_work(plan.session_id, plan.work_ref, resolution_ref=result.result_id, now_ms=now_ms)
            bucket = self._results.setdefault(plan.session_id, [])
            bucket.append((result, facts))
            if len(bucket) > self._result_budget:
                del bucket[: len(bucket) - self._result_budget]

    def recent_result_source_facts(self, session_id: str) -> tuple[BrainContextSourceFact, ...]:
        # Keep the durable/process-local result history intact, but do not make a
        # replaceable Brain reread multiple byte-equivalent tool outcomes merely
        # because it repeated the same bounded read-only request.  Project only the
        # newest semantic duplicate.  This is a context-budget/continuation rule,
        # not a cache: every owner invocation/result remains recorded and no request
        # is skipped or auto-retried.
        latest_by_semantic_result: dict[str, tuple[BrainToolCapabilityResult, tuple[BrainContextSourceFact, ...]]] = {}
        for item, facts in self._results.get(session_id, ()):
            semantic_key = _digest(
                {
                    "capability_ref": item.capability_ref,
                    "binding_id": item.binding_id,
                    "status": item.status,
                    "ok": bool(item.ok),
                    "reason": item.reason,
                    "output_schema": item.output_schema,
                    "output": dict(item.output),
                    "effect_known": bool(item.effect_known),
                    "retry_safe": bool(item.retry_safe),
                }
            )
            previous = latest_by_semantic_result.get(semantic_key)
            if previous is None or (item.completed_at_ms, item.result_id) >= (previous[0].completed_at_ms, previous[0].result_id):
                latest_by_semantic_result[semantic_key] = (item, facts)
        result: list[BrainContextSourceFact] = []
        for _, facts in sorted(
            latest_by_semantic_result.values(),
            key=lambda pair: (pair[0].completed_at_ms, pair[0].result_id),
        ):
            result.extend(facts)
        return tuple(result)

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": BRAIN_TOOL_DIAGNOSTICS_SCHEMA,
            "contract": BRAIN_TOOL_WORKSPACE_CAPABILITY_CONTRACT,
            "binding_count": len(self._bindings),
            "owner_count": len(self._owners),
            "plan_count": len(self._plans),
            "consumed_plan_count": len(self._consumed_plans),
            "result_count": sum(len(items) for items in self._results.values()),
            "released_session_count": int(self._released_session_count),
            "released_plan_count": int(self._released_plan_count),
            "released_result_count": int(self._released_result_count),
            "owner_invocation_count": self._owner_invocation_count,
            "authoritative_capability_catalog_digest": self._capability_catalog_digest,
            "operation_lifecycle": self._operation_supervisor.diagnostics(),
            "schema_driven_capability_bus_present": True,
            "product_owned_binding_required": True,
            "fresh_be1_grounding_required": True,
            "fresh_be1_grounding_required_for_effectful": True,
            "readonly_bootstrap_without_world_evidence_supported": True,
            "current_capability_projection_required": False,
            "authoritative_capability_catalog_required": True,
            "effect_unknown_state_present": True,
            "blind_retry_after_unknown_effect": False,
            "hard_owner_timeout_returns_control": True,
            "late_result_reopens_terminal_work": False,
            "exactly_one_local_owner_invocation_per_plan": True,
            "brain_supplies_arguments": False,
            "brain_supplies_bounded_typed_arguments": True,
            "authoritative_argument_schema_revalidation_before_owner": True,
            "brain_public_result_hides_internal_wiring": True,
            "brain_public_result_schema": BRAIN_TOOL_PUBLIC_RESULT_SCHEMA,
            "brain_supplies_bounded_request_summary": True,
            "brain_supplies_filesystem_path": False,
            "brain_supplies_shell_command": False,
            "brain_supplies_subprocess": False,
            "brain_supplies_sql": False,
            "brain_supplies_external_endpoint": False,
            "brain_supplies_plugin_object": False,
            "generic_command_interpreter_present": False,
            "second_runner_present": False,
            "second_runtime_present": False,
            "background_scheduler_present": False,
            "automatic_retry": False,
            "hidden_fallback": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "memory_write_authority": False,
            "scene_truth_authority": False,
            "capability_admission_authority": False,
            "trust_authority": False,
            "network_authority": False,
            "nc1_authority": False,
        }


def make_workspace_summary_owner(
    workspace_supplier: Callable[[str], AutomationStudioWorkspace],
    *,
    owner_id: str,
    output_schema: str = "workspace_summary_result_v0_1",
) -> ToolCapabilityOwner:
    """Adapt an existing in-memory workspace owner to an EC2 read-only capability.

    The adapter intentionally exposes no member source paths.  It consumes an
    already-materialized ``AutomationStudioWorkspace`` from a local product owner;
    it does not open arbitrary files or resolve paths from Brain/provider input.
    """

    normalized_owner = _opaque_ref(owner_id, code="EC2_WORKSPACE_OWNER_ID_INVALID")
    _text(output_schema, code="EC2_WORKSPACE_OUTPUT_SCHEMA_INVALID", limit=256)
    if not callable(workspace_supplier):
        raise BrainToolWorkspaceCapabilityError("EC2_WORKSPACE_SUPPLIER_INVALID")

    def owner(plan: BrainToolCapabilityPlan) -> LocalToolCapabilityResult:
        workspace = workspace_supplier(plan.target_ref)
        if not isinstance(workspace, AutomationStudioWorkspace):
            raise BrainToolWorkspaceCapabilityError("EC2_WORKSPACE_SUPPLIER_RESULT_INVALID")
        memberships = tuple(workspace.project_memberships)
        output = {
            "workspace_id": workspace.workspace_id,
            "display_name": workspace.display_name,
            "revision": int(workspace.revision),
            "project_count": len(memberships),
            "available_project_count": sum(1 for item in memberships if item.member_state == "AVAILABLE"),
            "missing_project_count": sum(1 for item in memberships if item.member_state == "MISSING"),
            "visible_project_count": sum(1 for item in memberships if item.visibility == "VISIBLE"),
            "declared_relation_count": len(workspace.declared_editing_relations),
            "member_locations_exposed": False,
        }
        now = max(1, int(time.time() * 1000))
        return LocalToolCapabilityResult(
            ok=True,
            reason="EC2_WORKSPACE_SUMMARY_READY",
            owner_id=normalized_owner,
            target_ref=plan.target_ref,
            output_schema=output_schema,
            output=output,
            observed_at_ms=now,
            expires_at_ms=now + 60_000,
            provenance_refs=(plan.profile_ref, plan.operation_ref),
        )

    return owner


def brain_tool_workspace_capability_authority_facts() -> dict[str, Any]:
    return {
        "contract": BRAIN_TOOL_WORKSPACE_CAPABILITY_CONTRACT,
        "schema_driven_capability_bus_present": True,
        "product_owned_capability_binding_required": True,
        "fresh_be1_grounding_required": True,
        "fresh_be1_grounding_required_for_effectful": True,
        "readonly_bootstrap_without_world_evidence_supported": True,
        "current_capability_projection_required": False,
        "authoritative_capability_catalog_required": True,
        "effect_unknown_state_present": True,
        "blind_retry_after_unknown_effect": False,
        "hard_owner_timeout_returns_control": True,
        "late_result_reopens_terminal_work": False,
        "exactly_one_local_owner_invocation_per_plan": True,
        "normal_be1_structured_result_present": True,
        "brain_public_result_schema": BRAIN_TOOL_PUBLIC_RESULT_SCHEMA,
        "brain_public_result_hides_internal_wiring": True,
        "authoritative_argument_schema_revalidation_before_owner": True,
        "typed_fact_dependency_contract_present": True,
        "runtime_prerequisite_provider_resolution_present": True,
        "prerequisite_provider_disclosure_only": True,
        "backend_auto_planning_for_prerequisites": False,
        "workspace_summary_adapter_present": True,
        "brain_supplies_arguments": False,
        "brain_supplies_bounded_typed_arguments": True,
        "brain_supplies_filesystem_path": False,
        "brain_supplies_shell_command": False,
        "brain_supplies_subprocess": False,
        "brain_supplies_sql": False,
        "brain_supplies_external_endpoint": False,
        "brain_supplies_plugin_object": False,
        "generic_command_interpreter_present": False,
        "second_runner_present": False,
        "second_runtime_present": False,
        "background_scheduler_present": False,
        "automatic_retry": False,
        "hidden_fallback": False,
        "execution_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "memory_write_authority": False,
        "scene_truth_authority": False,
        "capability_admission_authority": False,
        "trust_authority": False,
        "network_authority": False,
        "nc1_authority": False,
    }


__all__ = [
    "BRAIN_TOOL_WORKSPACE_CAPABILITY_CONTRACT",
    "BRAIN_TOOL_CAPABILITY_SCHEMA",
    "BRAIN_TOOL_PLAN_SCHEMA",
    "BRAIN_TOOL_LOCAL_RESULT_SCHEMA",
    "BRAIN_TOOL_RESULT_SCHEMA",
    "BRAIN_TOOL_PUBLIC_RESULT_SCHEMA",
    "BRAIN_TOOL_DIAGNOSTICS_SCHEMA",
    "TOOL_CAPABILITY_FAMILIES",
    "TOOL_EFFECT_CLASSES",
    "RESULT_SUCCEEDED",
    "RESULT_FAILED",
    "RESULT_TIMED_OUT",
    "RESULT_EFFECT_UNKNOWN",
    "RESULT_CANCELLED",
    "RESULT_CANCEL_REQUESTED_EFFECT_UNKNOWN",
    "FACT_SCOPE_SAME_BE4_SESSION",
    "FACT_RELATION_SCALAR",
    "FACT_RELATION_CORRELATED",
    "FACT_RELATION_CORRELATED_SET",
    "FACT_SESSION_ISSUED_SOURCE_RESOURCE_REF",
    "FACT_SOURCE_CONTENT_VERSION",
    "FACT_SESSION_ISSUED_REGISTERED_TASK_REF",
    "FACT_RUN_BOUND_LOG_REF",
    "FACT_TESTED_RESOURCE_VERSION_SET",
    "FACT_REGISTERED_TASK_RUN_RESULT",
    "BrainToolWorkspaceCapabilityError",
    "BrainCapabilityFactRequirement",
    "BrainCapabilityFactProduction",
    "BrainToolCapabilityBinding",
    "BrainToolCapabilityPlan",
    "LocalToolCapabilityResult",
    "BrainToolCapabilityResult",
    "BrainToolWorkspaceCapabilityBus",
    "make_workspace_summary_owner",
    "brain_tool_workspace_capability_authority_facts",
]
