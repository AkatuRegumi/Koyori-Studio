from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
import math
import time
from typing import Any, Callable, Mapping

from automation_studio.bounded_stage_telemetry import (
    BOUNDED_STAGE_TELEMETRY_CONTRACT,
    BOUNDED_STAGE_TELEMETRY_SCHEMA,
)
from automation_studio.authoritative_visual_coordinates import (
    AuthoritativeVisualCoordinateError,
    physical_screen_point,
    screen_point_in_region,
)
from automation_studio.controller_product import (
    AUTHORABLE_BOUNDED_VERIFIED_ACTION_SPEC,
    AUTHORABLE_CONTINUOUS_MOVE_TO_SPEC,
)
from automation_studio.nodes.task_flow import (
    TASK_CAPABILITY_INVOCATION_SPEC_ID,
    TIMED_DIRECTIONAL_BINDING_PARAM,
    WEIGHTED_ACTION_POOL_BINDING_PARAM,
)
from automation_studio.capture_source_registry import (
    CaptureSourceContractError,
    WINDOW_BINDING_RESOURCE_TYPE,
    WindowBindingResource,
    resolve_window_target,
)
from automation_studio.input_ownership import InputOwnership
from automation_studio.io_transport_resources import (
    OutputTransportResource,
    preflight_output_transport,
)
from automation_studio.output_dispatch_lifecycle import (
    DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE,
    DISPATCH_PHASE_FAILED,
    ensure_output_dispatch_lifecycle,
    transition_output_dispatch_lifecycle,
)
from automation_studio.output_dispatch_final_admission import (
    OUTPUT_DISPATCH_FINAL_ADMISSION_CONTRACT,
    OutputDispatchFinalAdmissionResult,
    evaluate_output_dispatch_final_admission,
)
from automation_studio.product_window_target_binding import (
    ProductWindowTargetError,
    ResolvedRuntimeWindowLease,
)
from automation_studio.services.input_service import (
    InputRequest,
    InputResult,
    InputService,
)
from automation_studio.external_native_input_backend import (
    EXTERNAL_NATIVE_CAPABILITY_BACKEND,
    EXTERNAL_NATIVE_INVOKE_ACTION,
)

SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE = "supervised_desktop_io_policy"
SUPERVISED_DESKTOP_IO_POLICY_SCHEMA = "supervised_desktop_io_policy_resource_v0_1"
SUPERVISED_DESKTOP_IO_RUNTIME_SCHEMA = "supervised_desktop_io_runtime_v0_1"
SUPERVISED_DESKTOP_RECEIPT_RETENTION_CAPACITY = 2048
SUPERVISED_DESKTOP_IO_CONTRACT = (
    "normal_saved_blueprint_broad_desktop_capture_and_atomic_input_same_canonical_runner_"
    "operator_supervised_bounded_fresh_target_owned_cleanup_v0_1"
)
SUPERVISED_DESKTOP_IO_RATE_LIMIT_BACKPRESSURE_CONTRACT = (
    "supervised_desktop_io_rate_limit_cancelled_before_issue_backpressure_v0_1"
)
SUPERVISED_DESKTOP_REAL_MODE = "supervised_broad_desktop_real"
SUPERVISED_DESKTOP_TARGET_ROLE = "primary"

BROAD_DESKTOP_INPUT_ACTIONS = frozenset(
    {
        "mouse_move",
        "mouse_click",
        "mouse_double_click",
        "mouse_down",
        "mouse_up",
        "mouse_press",
        "mouse_drag",
        "mouse_scroll",
        "key_press",
        "key_down",
        "key_up",
        "hotkey",
        "key_sequence",
        "type_text",
    }
)
EXTERNAL_NATIVE_INPUT_ACTIONS = frozenset({EXTERNAL_NATIVE_INVOKE_ACTION})
SUPERVISED_DESKTOP_ACTUATION_ACTIONS = frozenset(
    set(BROAD_DESKTOP_INPUT_ACTIONS) | set(EXTERNAL_NATIVE_INPUT_ACTIONS) | {"focus_window", "mouse_move_relative"}
)
BROAD_DESKTOP_RUNTIME_OP_TO_ACTION = {
    "mouse_move": "mouse_move",
    "mouse_move_relative": "mouse_move_relative",
    "mouse_click": "mouse_click",
    "mouse_down": "mouse_down",
    "mouse_up": "mouse_up",
    "click_target": "mouse_click",
    "move_to_target": "mouse_move",
    "click_target_adv": "mouse_click",
    "double_click_target": "mouse_double_click",
    "press_target": "mouse_press",
    "drag_target": "mouse_drag",
    "scroll_target": "mouse_scroll",
    "key_press": "key_press",
    "weighted_action_pool": "key_press",
    "key_down": "key_down",
    "key_up": "key_up",
    "hotkey": "hotkey",
    "key_sequence": "key_sequence",
    "type_text": "type_text",
    EXTERNAL_NATIVE_INVOKE_ACTION: EXTERNAL_NATIVE_INVOKE_ACTION,
}
BROAD_DESKTOP_RUNTIME_OPS = frozenset(BROAD_DESKTOP_RUNTIME_OP_TO_ACTION)
MOUSE_TARGET_ACTIONS = frozenset(
    {
        "mouse_move",
        "mouse_click",
        "mouse_double_click",
        "mouse_down",
        "mouse_up",
        "mouse_press",
        "mouse_drag",
        "mouse_scroll",
    }
)
STATEFUL_DOWN_ACTIONS = frozenset({"key_down", "mouse_down"})
STATEFUL_UP_ACTIONS = frozenset({"key_up", "mouse_up"})
SUPPORTED_CAPTURE_SCOPES = frozenset({"virtual_desktop", "monitor", "window", "roi"})
SUPPORTED_COORDINATE_SPACES = frozenset({"screen", "window_client", "window", "capture", "region"})

# Product-wide supervised-session runaway guards.  DA0 deliberately separates
# these finite machine guards from human-approval ceremony: the process-session
# live permission is the only human admission required by the canonical app
# path.  Saved Blueprints may choose tighter envelopes.
DEFAULT_SUPERVISED_ACTIONS = 65_536
DEFAULT_SUPERVISED_DURATION_MS = 3_600_000
MAX_SUPERVISED_ACTIONS = 1_000_000
MAX_SUPERVISED_DURATION_MS = 86_400_000
MAX_SUPERVISED_ACTIONS_PER_SECOND = 240
MAX_SUPERVISED_ACTION_BURST = 128
LEGACY_DEFAULT_ACTIONS_PER_SECOND = 64
LEGACY_DEFAULT_ACTION_BURST = 64


class SupervisedDesktopIOError(RuntimeError):
    """Typed fail-closed supervised desktop I/O product error.

    Older call sites historically passed one combined
    SUPERVISED_DESKTOP_IO_*[:detail] string. Keep that wire/string
    compatibility while projecting a real code/detail pair for canonical
    product failure provenance. diagnostics is read-only bounded product
    context; it never changes admission or execution.
    """

    def __init__(
        self,
        code: str,
        detail: str = "",
        *,
        diagnostics: Mapping[str, Any] | None = None,
    ) -> None:
        raw_code = str(code or "SUPERVISED_DESKTOP_IO_ERROR").strip()
        raw_detail = str(detail or "").strip()
        if not raw_detail and ":" in raw_code:
            candidate_code, candidate_detail = raw_code.split(":", 1)
            if candidate_code.startswith("SUPERVISED_DESKTOP_IO_"):
                raw_code = candidate_code
                raw_detail = candidate_detail
        self.code = raw_code or "SUPERVISED_DESKTOP_IO_ERROR"
        self.detail = raw_detail
        self.diagnostics = dict(diagnostics or {})
        super().__init__(
            self.code if not self.detail else f"{self.code}:{self.detail}"
        )


def _strings(value: Any) -> tuple[str, ...]:
    if value in (None, ""):
        return ()
    if not isinstance(value, (list, tuple, set)):
        raise ValueError("expected a list of strings")
    return tuple(str(item or "").strip() for item in value if str(item or "").strip())


def _bool_callback(callback: Callable[[], bool] | None) -> bool:
    if callback is None:
        return False
    try:
        return bool(callback())
    except Exception:
        # A broken supervision signal must fail closed.
        return True


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _parse_utc_ms(value: Any) -> int | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp() * 1000)
    except Exception:
        return None


@dataclass(frozen=True)
class SupervisedDesktopIOPolicy:
    policy_id: str
    mode: str
    capture_scope: str
    allowed_actions: tuple[str, ...]
    allowed_coordinate_spaces: tuple[str, ...]
    window_binding_id: str = ""
    monitor_index: int = 0
    max_actions: int = DEFAULT_SUPERVISED_ACTIONS
    max_total_duration_ms: int = DEFAULT_SUPERVISED_DURATION_MS
    max_actions_per_second: int = LEGACY_DEFAULT_ACTIONS_PER_SECOND
    max_action_burst: int = LEGACY_DEFAULT_ACTION_BURST
    max_target_age_ms: int = 1500
    require_fresh_action_target: bool = True
    # Retained as compatibility annotations for older Saved Blueprints.
    # They are no longer human-approval gates in DA0.
    require_operator_presence: bool = False
    require_emergency_stop: bool = False
    allow_human_takeover: bool = True
    resource_revision: str = "rev-0001"
    schema: str = SUPERVISED_DESKTOP_IO_POLICY_SCHEMA

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "SupervisedDesktopIOPolicy":
        data = dict(payload or {})
        schema = str(data.get("schema", data.get("schema_version", "")) or "")
        if schema != SUPERVISED_DESKTOP_IO_POLICY_SCHEMA:
            raise ValueError(f"supervised desktop I/O policy schema invalid: {schema!r}")
        if "backend" in data:
            raise ValueError(
                "SupervisedDesktopIOPolicy.backend is forbidden; "
                "bind one explicit OutputTransport resource instead"
            )
        def _int_field(key: str, default: int) -> int:
            raw = data.get(key, default)
            if raw is None or raw == "":
                return default
            if isinstance(raw, bool):
                raise ValueError(f"{key} must be an integer")
            return int(raw)

        policy = cls(
            policy_id=str(data.get("policy_id", "") or "").strip(),
            mode=str(data.get("mode", "") or "").strip().lower(),
            capture_scope=str(data.get("capture_scope", "") or "").strip().lower(),
            allowed_actions=_strings(data.get("allowed_actions")),
            allowed_coordinate_spaces=_strings(data.get("allowed_coordinate_spaces")),
            window_binding_id=str(data.get("window_binding_id", "") or "").strip(),
            monitor_index=_int_field("monitor_index", 0),
            max_actions=_int_field("max_actions", DEFAULT_SUPERVISED_ACTIONS),
            max_total_duration_ms=_int_field("max_total_duration_ms", DEFAULT_SUPERVISED_DURATION_MS),
            max_actions_per_second=_int_field(
                "max_actions_per_second", LEGACY_DEFAULT_ACTIONS_PER_SECOND
            ),
            max_action_burst=_int_field(
                "max_action_burst", LEGACY_DEFAULT_ACTION_BURST
            ),
            max_target_age_ms=_int_field("max_target_age_ms", 1500),
            require_fresh_action_target=bool(data.get("require_fresh_action_target", True)),
            require_operator_presence=bool(data.get("require_operator_presence", False)),
            require_emergency_stop=bool(data.get("require_emergency_stop", False)),
            allow_human_takeover=bool(data.get("allow_human_takeover", True)),
            resource_revision=str(data.get("resource_revision", "rev-0001") or "rev-0001"),
            schema=schema,
        )
        policy.validate()
        return policy

    def validate(self) -> None:
        if not self.policy_id:
            raise ValueError("policy_id is required")
        if self.mode != SUPERVISED_DESKTOP_REAL_MODE:
            raise ValueError(f"unsupported supervised desktop I/O mode: {self.mode!r}")
        if self.capture_scope not in SUPPORTED_CAPTURE_SCOPES:
            raise ValueError(f"unsupported capture_scope: {self.capture_scope!r}")
        if self.capture_scope in {"window", "roi"} and not self.window_binding_id:
            raise ValueError("window/roi capture_scope requires window_binding_id")
        if self.capture_scope == "monitor" and self.monitor_index < 1:
            raise ValueError("monitor capture_scope requires monitor_index >= 1")
        if not self.allowed_actions:
            raise ValueError("allowed_actions must not be empty")
        unsupported_actions = sorted(set(self.allowed_actions) - set(SUPERVISED_DESKTOP_ACTUATION_ACTIONS))
        if unsupported_actions:
            raise ValueError("unsupported broad desktop actions: " + ", ".join(unsupported_actions))
        if not self.allowed_coordinate_spaces:
            raise ValueError("allowed_coordinate_spaces must not be empty")
        unsupported_spaces = sorted(set(self.allowed_coordinate_spaces) - set(SUPPORTED_COORDINATE_SPACES))
        if unsupported_spaces:
            raise ValueError("unsupported coordinate spaces: " + ", ".join(unsupported_spaces))
        if not (1 <= self.max_actions <= MAX_SUPERVISED_ACTIONS):
            raise ValueError(
                f"max_actions must be within 1..{MAX_SUPERVISED_ACTIONS}"
            )
        if not (100 <= self.max_total_duration_ms <= MAX_SUPERVISED_DURATION_MS):
            raise ValueError(
                "max_total_duration_ms must be within "
                f"100..{MAX_SUPERVISED_DURATION_MS}"
            )
        if not (
            1 <= self.max_actions_per_second <= MAX_SUPERVISED_ACTIONS_PER_SECOND
        ):
            raise ValueError(
                "max_actions_per_second must be within "
                f"1..{MAX_SUPERVISED_ACTIONS_PER_SECOND}"
            )
        if not (1 <= self.max_action_burst <= MAX_SUPERVISED_ACTION_BURST):
            raise ValueError(
                f"max_action_burst must be within 1..{MAX_SUPERVISED_ACTION_BURST}"
            )
        rate_envelope = (
            (self.max_total_duration_ms * self.max_actions_per_second + 999) // 1000
            + self.max_action_burst
        )
        if self.max_actions > rate_envelope:
            raise ValueError(
                "max_actions exceeds the declared duration/rate safety envelope"
            )
        if not (1 <= self.max_target_age_ms <= 10000):
            raise ValueError("max_target_age_ms must be within 1..10000")
        # Legacy supervision booleans are compatibility annotations only.
        # Canonical local real-input authority is granted once per process-session
        # by the application live-input permission. Stop/Cancel, InputOwnership,
        # target freshness and Final Admission remain machine-enforced guards.

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {
            "allowed_actions": list(self.allowed_actions),
            "allowed_coordinate_spaces": list(self.allowed_coordinate_spaces),
        }


@dataclass(frozen=True)
class SupervisedDesktopIOAuthorization:
    authorization_id: str
    policy_id: str
    run_id: str
    operator_confirmed: bool
    emergency_stop_armed: bool
    human_takeover_priority: bool
    allowed_actions: tuple[str, ...]
    max_actions: int
    issued_at_ms: int
    expires_at_ms: int
    max_total_duration_ms: int = 0
    max_actions_per_second: int = 0
    max_action_burst: int = 0

    @classmethod
    def from_value(cls, value: Any) -> "SupervisedDesktopIOAuthorization":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise ValueError("supervised desktop authorization must be an object")
        data = dict(value)
        auth = cls(
            authorization_id=str(data.get("authorization_id", "") or "").strip(),
            policy_id=str(data.get("policy_id", "") or "").strip(),
            run_id=str(data.get("run_id", "") or "").strip(),
            operator_confirmed=bool(data.get("operator_confirmed", False)),
            emergency_stop_armed=bool(data.get("emergency_stop_armed", False)),
            human_takeover_priority=bool(data.get("human_takeover_priority", False)),
            allowed_actions=_strings(data.get("allowed_actions")),
            max_actions=int(data.get("max_actions", 0) or 0),
            issued_at_ms=int(data.get("issued_at_ms", 0) or 0),
            expires_at_ms=int(data.get("expires_at_ms", 0) or 0),
            max_total_duration_ms=int(data.get("max_total_duration_ms", 0) or 0),
            max_actions_per_second=int(data.get("max_actions_per_second", 0) or 0),
            max_action_burst=int(data.get("max_action_burst", 0) or 0),
        )
        if not auth.authorization_id:
            raise ValueError("authorization_id is required")
        return auth

    def validate_for(self, policy: SupervisedDesktopIOPolicy, *, run_id: str, now_ms: int) -> None:
        if not self.operator_confirmed:
            raise ValueError("operator_confirmed must be true")
        # ``emergency_stop_armed`` and ``human_takeover_priority`` are retained
        # for wire compatibility with older callers but are not authorization
        # requirements after DA0. Optional callbacks may still terminate a run.
        if self.policy_id != policy.policy_id:
            raise ValueError("authorization policy_id mismatch")
        if self.run_id != str(run_id or ""):
            raise ValueError("authorization run_id mismatch")
        if set(self.allowed_actions) != set(policy.allowed_actions):
            raise ValueError("authorization allowed_actions mismatch")
        if self.max_actions != policy.max_actions:
            raise ValueError("authorization max_actions mismatch")
        if self.max_total_duration_ms != policy.max_total_duration_ms:
            raise ValueError("authorization max_total_duration_ms mismatch")
        if self.max_actions_per_second != policy.max_actions_per_second:
            raise ValueError("authorization max_actions_per_second mismatch")
        if self.max_action_burst != policy.max_action_burst:
            raise ValueError("authorization max_action_burst mismatch")
        if self.issued_at_ms <= 0 or self.expires_at_ms <= self.issued_at_ms:
            raise ValueError("authorization time window invalid")
        if now_ms < self.issued_at_ms or now_ms > self.expires_at_ms:
            raise ValueError("authorization expired or not yet active")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"allowed_actions": list(self.allowed_actions)}


def _runtime_resource(plan: Any, resource_id: str, expected_type: str, *, label: str) -> Any:
    resource = next(
        (item for item in list(getattr(plan, "resources", []) or []) if str(getattr(item, "id", "") or "") == resource_id),
        None,
    )
    if resource is None:
        raise SupervisedDesktopIOError(f"SUPERVISED_DESKTOP_IO_{label}_MISSING:{resource_id}")
    actual = str(getattr(resource, "resource_type", "") or "")
    if actual != expected_type:
        raise SupervisedDesktopIOError(f"SUPERVISED_DESKTOP_IO_{label}_TYPE_MISMATCH:{actual}")
    return resource


def _is_supervised_input_consumer(node: Any) -> bool:
    op = str(getattr(node, "op", "") or "")
    spec = str(getattr(node, "spec", "") or "")
    if spec == TASK_CAPABILITY_INVOCATION_SPEC_ID and (
        node.params.get(TIMED_DIRECTIONAL_BINDING_PARAM)
        or node.params.get(WEIGHTED_ACTION_POOL_BINDING_PARAM)
    ):
        return True
    if op in BROAD_DESKTOP_RUNTIME_OPS or spec == AUTHORABLE_CONTINUOUS_MOVE_TO_SPEC:
        return True
    if spec in {AUTHORABLE_BOUNDED_VERIFIED_ACTION_SPEC, "desktop.consume_target_binding"}:
        return bool(
            dict(getattr(node, "input_bindings", {}) or {}).get(
                "supervised_desktop_io_policy"
            )
        )
    return False


def _bound_resource_ids(plan: Any, port_name: str) -> list[str]:
    ids: list[str] = []
    for node in list(getattr(plan, "nodes", []) or []):
        if not _is_supervised_input_consumer(node):
            continue
        binding = dict(getattr(node, "input_bindings", {}) or {}).get(port_name)
        if binding is None:
            continue
        values = binding if isinstance(binding, list) else [binding]
        for item in values:
            resource_id = str(getattr(item, "resource_id", "") or "")
            if resource_id and resource_id not in ids:
                ids.append(resource_id)
    return ids


def _input_nodes(plan: Any) -> list[Any]:
    return [
        node
        for node in list(getattr(plan, "nodes", []) or [])
        if bool(getattr(node, "enabled", True)) and _is_supervised_input_consumer(node)
    ]


def _normalized_supervised_policy_facts(
    policy: SupervisedDesktopIOPolicy,
) -> dict[str, Any]:
    """Return runtime-significant policy facts with set-like fields normalized."""

    facts = policy.to_dict()
    facts["allowed_actions"] = sorted(set(policy.allowed_actions))
    facts["allowed_coordinate_spaces"] = sorted(
        set(policy.allowed_coordinate_spaces)
    )
    return facts


def _resolve_effective_supervised_policy(
    plan: Any,
    policy_resource_ids: list[str],
) -> tuple[str, SupervisedDesktopIOPolicy, dict[str, Any]]:
    """Resolve one product-wide policy authority from bound wrapper resources.

    Canonical hierarchical compilation intentionally preserves child-local
    resource nodes as independently-addressable RuntimeResources even when their
    referenced persisted resource records have already been canonicalized to one
    typed domain identity. Product materialization must therefore compare the
    effective policy facts, not require the wrapper RuntimeResource IDs
    themselves to collapse to one string.

    Equivalent wrappers are accepted as one authority. Independent capability
    imports each contribute their declared run budget to its authorization.
    Different policy IDs or runtime facts remain fail-closed.
    """

    records: list[dict[str, Any]] = []
    for resource_id in policy_resource_ids:
        resource = _runtime_resource(
            plan,
            resource_id,
            SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE,
            label="POLICY",
        )
        raw_value = dict(getattr(resource, "value", {}) or {})
        try:
            policy = SupervisedDesktopIOPolicy.from_dict(raw_value)
        except Exception as exc:
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_POLICY_INVALID",
                f"resource={resource_id} error={exc}",
                diagnostics={
                    "kind": "invalid_supervised_policy_wrapper",
                    "resource_id": resource_id,
                    "backing_resource_id": str(
                        raw_value.get("__resource_id", "") or ""
                    ),
                    "provenance": dict(
                        getattr(resource, "provenance", {}) or {}
                    ),
                },
            ) from exc

        records.append(
            {
                "resource_id": str(resource_id),
                "backing_resource_id": str(
                    raw_value.get("__resource_id", "") or ""
                ),
                "policy_id": policy.policy_id,
                "facts": _normalized_supervised_policy_facts(policy),
                "policy": policy,
                "source": str(getattr(resource, "source", "") or ""),
                "source_node": str(
                    getattr(resource, "source_node", "") or ""
                ),
                "source_port": str(
                    getattr(resource, "source_port", "") or ""
                ),
                "provenance": dict(
                    getattr(resource, "provenance", {}) or {}
                ),
            }
        )

    if not records:
        raise SupervisedDesktopIOError(
            "SUPERVISED_DESKTOP_IO_POLICY_REQUIRED"
        )

    bounded = records[:32]
    diagnostic_rows = [
        {
            key: value
            for key, value in item.items()
            if key != "policy"
        }
        for item in bounded
    ]
    policy_ids = sorted({str(item["policy_id"]) for item in records})
    if len(policy_ids) != 1:
        raise SupervisedDesktopIOError(
            "SUPERVISED_DESKTOP_IO_POLICY_AMBIGUOUS",
            (
                "expected one effective supervised policy authority, found "
                f"{len(policy_ids)} policy_id value(s) across "
                f"{len(records)} wrapper resource(s): {policy_ids}"
            ),
            diagnostics={
                "kind": "supervised_policy_authority_ambiguity",
                "policy_ids": policy_ids,
                "wrapper_resource_count": len(records),
                "wrappers": diagnostic_rows,
                "omitted_wrapper_count": max(0, len(records) - len(bounded)),
            },
        )

    baseline = records[0]
    conflicting = [
        item
        for item in records[1:]
        if item["facts"] != baseline["facts"]
    ]
    if conflicting:
        raise SupervisedDesktopIOError(
            "SUPERVISED_DESKTOP_IO_POLICY_ID_CONFLICT",
            (
                f"policy_id {baseline['policy_id']!r} resolves to different "
                "runtime facts across hierarchical wrapper resources"
            ),
            diagnostics={
                "kind": "supervised_policy_identity_conflict",
                "policy_id": baseline["policy_id"],
                "wrapper_resource_count": len(records),
                "wrappers": diagnostic_rows,
                "omitted_wrapper_count": max(0, len(records) - len(bounded)),
            },
        )

    backing_ids = sorted(
        {
            str(item["backing_resource_id"])
            for item in records
            if str(item["backing_resource_id"])
        }
    )
    effective = baseline["policy"]
    imports = {item.instance_path for item in getattr(plan, "capability_definitions", ())}
    scopes = {item["provenance"].get("instance_path") for item in records}
    if scopes <= imports:
        from automation_studio.blueprint_execution_budget import imported_capability_repeat_budget

        invocations, wait_ms = imported_capability_repeat_budget(plan, scopes, imports)
        # The authorization covers the bounded calls and waits of this Run.
        # The action allowlist, steady rate and burst are those of the approved steps.
        effective = replace(effective, max_actions=effective.max_actions * invocations,
                            max_total_duration_ms=effective.max_total_duration_ms * invocations + wait_ms)
        effective.validate()
    return (
        str(baseline["resource_id"]),
        effective,
        {
            "schema": "effective_supervised_policy_authority_v0_1",
            "policy_id": baseline["policy_id"],
            "wrapper_resource_count": len(records),
            "wrapper_resource_ids": [
                str(item["resource_id"]) for item in records
            ],
            "backing_resource_ids": backing_ids,
            "equivalent_wrapper_resources": len(records) > 1,
            "provenance": [
                dict(item["provenance"])
                for item in records[:32]
            ],
            "omitted_wrapper_count": max(0, len(records) - 32),
        },
    )


def inspect_bound_supervised_policy(plan: Any) -> tuple[SupervisedDesktopIOPolicy, dict[str, Any]] | None:
    """Read the configured policy and its backing resources without input materialization."""
    resource_ids = _bound_resource_ids(plan, "supervised_desktop_io_policy")
    if not resource_ids:
        return None
    _, policy, authority = _resolve_effective_supervised_policy(plan, resource_ids)
    return policy, authority


def _compiled_output_transport(plan: Any, nodes: list[Any]) -> OutputTransportResource | None:
    transports: dict[tuple[str, str], OutputTransportResource] = {}
    bindings: list[dict[str, Any]] = []
    for node in nodes:
        payload = dict(getattr(node, "params", {}).get("compiled_output_transport", {}) or {})
        if not payload:
            continue
        item = OutputTransportResource.from_compiled_dict(payload)
        transports[(item.transport_id, item.backend_id)] = item
        bindings.append(
            {
                "node_id": str(getattr(node, "id", "") or ""),
                "node_spec": str(getattr(node, "spec", "") or ""),
                "runtime_op": str(getattr(node, "op", "") or ""),
                "transport_id": item.transport_id,
                "backend_id": item.backend_id,
                "source_resource_id": item.source_resource_id,
            }
        )
    if not transports:
        return None
    if len(transports) != 1:
        diagnostic_limit = 32
        bounded_bindings = bindings[:diagnostic_limit]
        omitted = max(0, len(bindings) - len(bounded_bindings))
        binding_summary = "; ".join(
            (
                f"{item['node_id'] or '<unknown-node>'}"
                f"[{item['node_spec'] or item['runtime_op'] or '?'}]"
                f" -> {item['transport_id']}/{item['backend_id']}"
                f" source={item['source_resource_id'] or '-'}"
            )
            for item in bounded_bindings
        )
        if omitted:
            binding_summary += f"; ... +{omitted} more binding(s)"
        raise SupervisedDesktopIOError(
            "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_AMBIGUOUS",
            (
                f"expected one unique OutputTransport for supervised input, found "
                f"{len(transports)} across {len(bindings)} consumer binding(s): "
                f"{binding_summary}"
            ),
            diagnostics={
                "kind": "output_transport_ambiguity",
                "unique_transport_count": len(transports),
                "consumer_binding_count": len(bindings),
                "bindings": bounded_bindings,
                "omitted_binding_count": omitted,
            },
        )
    return next(iter(transports.values()))



def _normalize_runtime_output_transport_payload(
    payload: Mapping[str, Any],
    *,
    fallback_transport_id: str = "",
    fallback_backend_id: str = "",
) -> dict[str, Any]:
    """Normalize legacy direct-runtime fixture payloads into compiled transport form.

    Saved Blueprint -> compiler -> product materialization never needs this
    compatibility path: compiler-produced compiled_output_transport already
    carries the formal schema. Historical unit-level runtime construction passed
    the same transport facts without schema/contract fields; preserve that
    constructor compatibility without relaxing canonical node bindings.
    """

    data = dict(payload or {})
    if str(data.get("schema", "") or ""):
        return OutputTransportResource.from_compiled_dict(data).to_compiled_dict()
    transport = OutputTransportResource(
        transport_id=str(
            data.get("transport_id", fallback_transport_id) or fallback_transport_id
        ).strip(),
        backend_id=str(
            data.get("backend_id", fallback_backend_id) or fallback_backend_id
        ).strip(),
        enabled=bool(data.get("enabled", True)),
        fallback_policy=str(data.get("fallback_policy", "none") or "none"),
        settings=dict(data.get("settings", {}) or {}),
        resource_revision=str(data.get("resource_revision", "rev-0001") or "rev-0001"),
        source_resource_id=str(data.get("source_resource_id", "") or ""),
        binding_source=str(
            data.get("binding_source", "legacy_direct_runtime_constructor")
            or "legacy_direct_runtime_constructor"
        ),
    )
    transport.validate()
    return transport.to_compiled_dict()


def _supervised_consumer_actions(node: Any, plan: Any) -> set[str]:
    op = str(getattr(node, "op", "") or "")
    spec = str(getattr(node, "spec", "") or "")
    if spec == TASK_CAPABILITY_INVOCATION_SPEC_ID and (
        node.params.get(TIMED_DIRECTIONAL_BINDING_PARAM)
        or node.params.get(WEIGHTED_ACTION_POOL_BINDING_PARAM)
    ):
        return {"key_down", "key_up"}
    if op in BROAD_DESKTOP_RUNTIME_OP_TO_ACTION:
        return {BROAD_DESKTOP_RUNTIME_OP_TO_ACTION[op]}
    if spec == AUTHORABLE_BOUNDED_VERIFIED_ACTION_SPEC:
        from automation_studio.game_control_profile import GameControlProfile, MOUSE_WHEEL_BINDINGS

        binding = node.input_bindings.get("game_control_profile")
        resource = plan.resource_map().get(getattr(binding, "resource_id", ""))
        if resource is not None:
            profile = GameControlProfile.from_dict(resource.value)
            fixed = str(node.params.get("semantic_action_mode", "fixed") or "fixed") == "fixed"
            bindings = (profile.resolve(node.params["semantic_action"]),) if fixed else profile.bindings
            mouse = [item for item in bindings if item.device_type == "mouse"]
            if mouse:
                actions = {"key_press", "key_down", "key_up"} if len(mouse) != len(bindings) else set()
                for item in mouse:
                    if item.binding in MOUSE_WHEEL_BINDINGS:
                        actions.add("mouse_scroll")
                    elif item.action_mode == "press":
                        actions.add("mouse_click")
                    else:
                        actions.update(("mouse_down", "mouse_up"))
                return actions
    if spec in {AUTHORABLE_CONTINUOUS_MOVE_TO_SPEC, AUTHORABLE_BOUNDED_VERIFIED_ACTION_SPEC}:
        # These controller nodes emit only canonical keyboard primitives through
        # SupervisedSemanticPulseDriver. The GameControlProfile chooses keys, not
        # an output backend.
        actions = {"key_press", "key_down", "key_up"}
        arrival = str(node.params.get("on_arrival_semantic_action") or "").strip()
        if spec == AUTHORABLE_CONTINUOUS_MOVE_TO_SPEC and arrival:
            from automation_studio.game_control_profile import GameControlProfile, semantic_pulse_binding_actions

            binding = node.input_bindings["game_control_profile"]
            profile = GameControlProfile.from_dict(plan.resource_map()[binding.resource_id].value)
            actions.update(semantic_pulse_binding_actions(profile.resolve(arrival)))
        return actions
    return set()


def _compiled_output_transport_bindings(
    plan: Any,
    nodes: list[Any],
) -> tuple[
    dict[str, OutputTransportResource],
    dict[str, OutputTransportResource],
    dict[str, set[str]],
]:
    """Collect explicit per-consumer transports without collapsing Blueprint routing.

    Returns node_id -> transport, transport_id -> transport and the actual action
    family assigned to each transport. A missing compiled binding is rejected
    here so no supervised consumer can inherit another node's OutputTransport.
    """

    by_node: dict[str, OutputTransportResource] = {}
    transports: dict[str, OutputTransportResource] = {}
    actions_by_transport: dict[str, set[str]] = {}
    missing: list[dict[str, str]] = []

    for node in nodes:
        node_id = str(getattr(node, "id", "") or "")
        payload = dict(
            getattr(node, "params", {}).get("compiled_output_transport", {}) or {}
        )
        if not payload:
            missing.append(
                {
                    "node_id": node_id,
                    "node_spec": str(getattr(node, "spec", "") or ""),
                    "runtime_op": str(getattr(node, "op", "") or ""),
                }
            )
            continue
        item = OutputTransportResource.from_compiled_dict(payload)
        existing = transports.get(item.transport_id)
        if existing is not None and existing.to_compiled_dict() != item.to_compiled_dict():
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_ID_CONFLICT",
                (
                    f"transport_id {item.transport_id!r} resolves to more than one "
                    "compiled transport payload"
                ),
                diagnostics={
                    "kind": "output_transport_identity_conflict",
                    "transport_id": item.transport_id,
                    "node_id": node_id,
                },
            )
        transports[item.transport_id] = item
        by_node[node_id] = item
        actions_by_transport.setdefault(item.transport_id, set()).update(
            _supervised_consumer_actions(node, plan)
        )

    if missing:
        bounded = missing[:32]
        omitted = max(0, len(missing) - len(bounded))
        raise SupervisedDesktopIOError(
            "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_REQUIRED",
            (
                "per-consumer OutputTransport binding required; every supervised input consumer must bind one explicit "
                "OutputTransport; missing="
                + ",".join(item["node_id"] or "<unknown-node>" for item in bounded)
                + (f",...+{omitted}" if omitted else "")
            ),
            diagnostics={
                "kind": "missing_per_consumer_output_transport",
                "missing_count": len(missing),
                "missing_consumers": bounded,
                "omitted_consumer_count": omitted,
            },
        )
    return by_node, transports, actions_by_transport


def _window_snapshot(info: Any | None) -> dict[str, Any]:
    if info is None:
        return {}
    rect = getattr(info, "rect", None)
    client = getattr(info, "client_rect", None)

    def rect_dict(value: Any) -> dict[str, int] | None:
        if value is None:
            return None
        return {
            "left": int(getattr(value, "left", 0) or 0),
            "top": int(getattr(value, "top", 0) or 0),
            "right": int(getattr(value, "right", 0) or 0),
            "bottom": int(getattr(value, "bottom", 0) or 0),
        }

    return {
        "hwnd": int(getattr(info, "hwnd", 0) or 0),
        "title": str(getattr(info, "title", "") or ""),
        "class_name": str(getattr(info, "class_name", "") or ""),
        "process_id": int(getattr(info, "process_id", 0) or 0),
        "rect": rect_dict(rect),
        "client_rect": rect_dict(client),
        "dpi": int(getattr(info, "dpi", 96) or 96),
        "dpi_scale": max(1, int(getattr(info, "dpi", 96) or 96)) / 96.0,
    }


@dataclass
class SupervisedDesktopInputRuntime:
    resource_id: str
    policy: SupervisedDesktopIOPolicy
    authorization: SupervisedDesktopIOAuthorization | None
    run_id: str
    real_input: bool
    input_service: Any
    backend_id: str
    owner: str
    now_ms: Callable[[], int]
    output_transport_id: str = ""
    output_transport: dict[str, Any] = field(default_factory=dict)
    output_transport_bindings: dict[str, dict[str, Any]] = field(default_factory=dict)
    output_transport_ownerships: dict[str, InputOwnership] = field(default_factory=dict)
    primary_output_transport_id: str = ""
    held_key_output_transports: dict[str, str] = field(default_factory=dict)
    held_mouse_output_transports: dict[str, str] = field(default_factory=dict)
    latest_scene_state_peek: Callable[[], Mapping[str, Any] | None] | None = None
    fresh_scene_state_awaiter: Callable[..., Any] | None = None
    strategy_utility_projector: Callable[..., Any] | None = None
    resolved_window: Any | None = None
    window_binding: WindowBindingResource | None = None
    input_window_service: Any | None = field(default=None, kw_only=True)
    product_window_target_role: str = ""
    product_window_target_lease: ResolvedRuntimeWindowLease | None = None
    product_window_target_lease_validator: Callable[[ResolvedRuntimeWindowLease], Any] | None = None
    cancel_requested: Callable[[], bool] | None = None
    hold_observation: Callable[[], str] | None = field(default=None, kw_only=True)
    hold_timing: dict[str, float] = field(default_factory=dict, init=False)
    emergency_stop_requested: Callable[[], bool] | None = None
    human_takeover_requested: Callable[[], bool] | None = None
    desktop_scope_geometry: Callable[[], Mapping[str, Any]] | None = None
    desktop_handoff: Any | None = None
    live_control_diagnostics_observer: Callable[[Mapping[str, Any]], Any] | None = None
    ownership: InputOwnership = field(default_factory=InputOwnership)
    action_count: int = 0
    receipts: list[dict[str, Any]] = field(default_factory=list)
    receipt_lifetime_count: int = 0
    receipt_dropped_count: int = 0
    receipt_capacity: int = SUPERVISED_DESKTOP_RECEIPT_RETENTION_CAPACITY
    terminal_reason: str = ""
    closed: bool = False
    terminal_input_release_confirmed: bool = True
    input_release_unconfirmed: bool = False
    terminal_release_attempts: list[dict[str, Any]] = field(default_factory=list)
    rate_tokens: float = 0.0
    rate_last_refill_ms: int = 0
    rate_limit_rejections: int = 0
    rate_limit_cancelled_before_issue_count: int = 0
    last_rate_limit_retry_after_ms: int = 0
    last_rate_limit_backpressure: dict[str, Any] = field(default_factory=dict)
    dispatch_final_admission_count: int = 0
    dispatch_final_admission_success_count: int = 0
    dispatch_final_admission_cancelled_count: int = 0
    dispatch_final_admission_failure_count: int = 0
    last_dispatch_final_admission: dict[str, Any] = field(default_factory=dict)
    priority_revalidation_wait_count: int = 0
    priority_revalidation_wait_success_count: int = 0
    priority_revalidation_wait_timeout_count: int = 0
    priority_revalidation_wait_failure_count: int = 0
    last_priority_revalidation_wait: dict[str, Any] = field(default_factory=dict)
    live_control_diagnostics_emit_count: int = 0
    live_control_diagnostics_dropped_count: int = 0
    live_control_diagnostics_failure_count: int = 0
    _active_timing_started_ns: int = field(default=0, init=False, repr=False)
    _active_stage_spans_ms: dict[str, float] = field(default_factory=dict, init=False, repr=False)
    _active_age_metrics_ms: dict[str, float] = field(default_factory=dict, init=False, repr=False)
    _active_correlation: dict[str, Any] = field(default_factory=dict, init=False, repr=False)
    _active_source_frame_captured_at: float | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        bindings: dict[str, dict[str, Any]] = {
            str(key): dict(value)
            for key, value in dict(self.output_transport_bindings or {}).items()
            if isinstance(value, Mapping)
        }
        if not bindings and self.output_transport:
            legacy_payload = _normalize_runtime_output_transport_payload(
                self.output_transport,
                fallback_transport_id=self.output_transport_id,
                fallback_backend_id=self.backend_id,
            )
            legacy = OutputTransportResource.from_compiled_dict(legacy_payload)
            bindings[legacy.transport_id] = legacy.to_compiled_dict()
        if not bindings:
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_REQUIRED"
            )

        normalized: dict[str, dict[str, Any]] = {}
        for key, payload in bindings.items():
            compiled_payload = _normalize_runtime_output_transport_payload(
                payload,
                fallback_transport_id=str(key or ""),
                fallback_backend_id="",
            )
            item = OutputTransportResource.from_compiled_dict(compiled_payload)
            if str(key or item.transport_id) != item.transport_id:
                raise SupervisedDesktopIOError(
                    "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_ID_MISMATCH",
                    f"route key={key!r} compiled transport_id={item.transport_id!r}",
                )
            normalized[item.transport_id] = item.to_compiled_dict()
        self.output_transport_bindings = normalized

        primary = str(
            self.primary_output_transport_id
            or self.output_transport_id
            or next(iter(normalized))
        ).strip()
        if primary not in normalized:
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_PRIMARY_OUTPUT_TRANSPORT_UNKNOWN",
                primary,
            )
        self.primary_output_transport_id = primary

        if not self.output_transport_ownerships:
            self.output_transport_ownerships = {
                transport_id: self.ownership for transport_id in normalized
            }
        else:
            missing_ownership = [
                transport_id
                for transport_id in normalized
                if transport_id not in self.output_transport_ownerships
            ]
            if missing_ownership:
                raise SupervisedDesktopIOError(
                    "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_OWNERSHIP_MISSING",
                    ",".join(missing_ownership),
                )

        self._activate_output_transport(primary)
        self.started_at_ms = int(self.now_ms())
        self.deadline_ms = self.started_at_ms + int(self.policy.max_total_duration_ms)
        if self.authorization is not None:
            self.deadline_ms = min(self.deadline_ms, int(self.authorization.expires_at_ms))
        self.rate_tokens = float(self.policy.max_action_burst)
        self.rate_last_refill_ms = self.started_at_ms

    def _activate_output_transport(self, transport_id: str) -> OutputTransportResource:
        transport_id = str(transport_id or "").strip()
        payload = self.output_transport_bindings.get(transport_id)
        if not isinstance(payload, Mapping):
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_NOT_MATERIALIZED",
                transport_id,
            )
        item = OutputTransportResource.from_compiled_dict(payload)
        getter = getattr(self.input_service, "backend_spec", None)
        spec = getter(item.backend_id) if callable(getter) else None
        if not isinstance(spec, Mapping) or not spec:
            raise SupervisedDesktopIOError(
                f"SUPERVISED_DESKTOP_IO_BACKEND_NOT_REGISTERED:{item.backend_id}"
            )
        backend_spec = dict(spec)
        projected_id = str(backend_spec.get("backend_id", "") or "").strip()
        if projected_id != item.backend_id:
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_BACKEND_DESCRIPTOR_ID_MISMATCH",
                f"expected={item.backend_id} projected={projected_id}",
            )

        requires_foreground = bool(backend_spec.get("requires_foreground", False))
        requires_foreground_activation = bool(
            backend_spec.get("requires_foreground_activation", False)
        )
        if requires_foreground_activation and not requires_foreground:
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_FOREGROUND_DESCRIPTOR_CONTRACT_MISMATCH",
                item.backend_id,
            )
        authority_class = str(
            backend_spec.get("actuation_authority_class", "") or ""
        )
        ownership_domain = str(
            backend_spec.get("actuation_ownership_domain", "") or ""
        )
        target_scope = str(
            backend_spec.get("actuation_target_scope", "") or ""
        )
        cursor_seized = bool(backend_spec.get("cursor_seized", False))
        if authority_class == "targeted_os":
            if (
                requires_foreground
                or not bool(backend_spec.get("background", False))
                or ownership_domain != "exact_window"
                or target_scope != "exact_window"
                or cursor_seized
            ):
                raise SupervisedDesktopIOError(
                    "SUPERVISED_DESKTOP_IO_TARGETED_OS_BACKEND_CONTRACT_MISMATCH",
                    item.backend_id,
                )

        self.output_transport_id = item.transport_id
        self.output_transport = item.to_compiled_dict()
        self.backend_id = item.backend_id
        self.backend_spec = backend_spec
        self.requires_foreground = requires_foreground
        self.foreground_policy = str(
            backend_spec.get("foreground_policy", "none") or "none"
        )
        self.requires_foreground_activation = requires_foreground_activation
        self.background = bool(backend_spec.get("background", False))
        self.authority_class = authority_class
        self.ownership = self.output_transport_ownerships[item.transport_id]
        return item

    def _activate_node_output_transport(self, runtime_node: Any) -> OutputTransportResource:
        params = dict(getattr(runtime_node, "params", {}) or {})
        payload = dict(params.get("compiled_output_transport", {}) or {})
        if not payload:
            if len(self.output_transport_bindings) == 1:
                # Compatibility for direct unit-level runtime construction only.
                # Canonical product materialization rejects missing bindings.
                return self._activate_output_transport(
                    next(iter(self.output_transport_bindings))
                )
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_NOT_BOUND",
                str(getattr(runtime_node, "id", "") or "<unknown-node>"),
            )
        item = OutputTransportResource.from_compiled_dict(payload)
        materialized = self.output_transport_bindings.get(item.transport_id)
        if not isinstance(materialized, Mapping):
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_NOT_MATERIALIZED",
                item.transport_id,
            )
        canonical = OutputTransportResource.from_compiled_dict(materialized)
        if canonical.to_compiled_dict() != item.to_compiled_dict():
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_BINDING_DRIFT",
                str(getattr(runtime_node, "id", "") or ""),
            )
        return self._activate_output_transport(item.transport_id)

    def ownership_for_transport(self, transport_id: str) -> InputOwnership:
        transport_id = str(transport_id or "").strip()
        ownership = self.output_transport_ownerships.get(transport_id)
        if ownership is None:
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_OWNERSHIP_MISSING",
                transport_id,
            )
        return ownership

    def _all_ownerships(self) -> list[InputOwnership]:
        result: list[InputOwnership] = []
        seen: set[int] = set()
        for ownership in self.output_transport_ownerships.values():
            identity = id(ownership)
            if identity in seen:
                continue
            seen.add(identity)
            result.append(ownership)
        return result

    def _input_clean(self) -> bool:
        return bool(
            all(ownership.clean for ownership in self._all_ownerships())
            and not self.held_key_output_transports
            and not self.held_mouse_output_transports
        )

    def _held_keys(self) -> list[str]:
        return sorted(
            {
                key
                for ownership in self._all_ownerships()
                for key in ownership.held_keys
            }
        )

    def _held_mouse_buttons(self) -> list[str]:
        return sorted(
            {
                button
                for ownership in self._all_ownerships()
                for button in ownership.held_mouse_buttons
            }
        )

    def _current_bound_window(self) -> Any | None:
        lease = self.product_window_target_lease
        if lease is None:
            return self.resolved_window
        validator = self.product_window_target_lease_validator
        if not callable(validator):
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_PRODUCT_TARGET_VALIDATOR_REQUIRED"
            )
        try:
            current = validator(lease)
        except ProductWindowTargetError as exc:
            raise SupervisedDesktopIOError(
                f"SUPERVISED_DESKTOP_IO_PRODUCT_TARGET_LEASE_INVALID:{exc.code}:{exc.detail}"
            ) from exc
        except Exception as exc:
            raise SupervisedDesktopIOError(
                f"SUPERVISED_DESKTOP_IO_PRODUCT_TARGET_LEASE_INVALID:{type(exc).__name__}:{exc}"
            ) from exc
        if int(getattr(current, "hwnd", 0) or 0) != int(lease.resolved_hwnd):
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_PRODUCT_TARGET_IDENTITY_MISMATCH"
            )
        if int(getattr(current, "process_id", 0) or 0) != int(lease.process_id):
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_PRODUCT_TARGET_PROCESS_MISMATCH"
            )
        self.resolved_window = current
        return current

    def _begin_action_timing(self, *, action: str, metadata: Mapping[str, Any]) -> None:
        self._active_timing_started_ns = 0
        self._active_stage_spans_ms = {}
        self._active_age_metrics_ms = {}
        self._active_correlation = {}
        self._active_source_frame_captured_at = None
        if self.live_control_diagnostics_observer is None:
            return
        self._active_timing_started_ns = time.perf_counter_ns()
        target = metadata.get("action_target")
        target_meta: Mapping[str, Any] = {}
        if isinstance(target, Mapping):
            target_meta = target.get("metadata") if isinstance(target.get("metadata"), Mapping) else {}
        self._active_correlation = {
            "run_id": self.run_id,
            "action": str(action or ""),
            "source_frame_id": str(target_meta.get("source_frame_id", target_meta.get("frame_id", "")) or ""),
            "source_generation": int(target_meta.get("source_generation", 0) or 0),
            "backend_generation": int(target_meta.get("backend_generation", 0) or 0),
            "device_generation": int(target_meta.get("device_generation", 0) or 0),
            "window_generation": int(target_meta.get("window_generation", 0) or 0),
            "materialization_id": str(target_meta.get("materialization_id", "") or ""),
        }
        raw_captured_at = target_meta.get("source_frame_captured_at_monotonic")
        try:
            self._active_source_frame_captured_at = float(raw_captured_at) if raw_captured_at is not None else None
        except (TypeError, ValueError):
            self._active_source_frame_captured_at = None
        created_ms = _parse_utc_ms(target.get("created_at")) if isinstance(target, Mapping) else None
        if created_ms is not None:
            self._active_age_metrics_ms["action_target_age_at_admission_start_ms"] = max(0.0, float(self.now_ms() - created_ms))
        prior_age = target_meta.get("source_frame_age_at_target_build_ms")
        if isinstance(prior_age, (int, float)):
            self._active_age_metrics_ms["source_frame_age_at_target_build_ms"] = max(0.0, float(prior_age))
        target_build_ms = target_meta.get("action_target_build_ms")
        if isinstance(target_build_ms, (int, float)):
            self._active_stage_spans_ms["action_target_build_ms"] = max(0.0, float(target_build_ms))

    def _mark_input_admitted(self) -> None:
        if self._active_timing_started_ns:
            self._active_stage_spans_ms["input_admission_ms"] = max(0.0, (time.perf_counter_ns() - self._active_timing_started_ns) / 1_000_000.0)
        if self._active_source_frame_captured_at is not None:
            self._active_age_metrics_ms["source_frame_to_input_admission_age_ms"] = max(
                0.0, (time.monotonic() - self._active_source_frame_captured_at) * 1000.0
            )

    def _finish_action_timing(self, *, ok: bool, reason: str) -> dict[str, Any]:
        if not self._active_timing_started_ns:
            return {}
        total_ms = max(0.0, (time.perf_counter_ns() - self._active_timing_started_ns) / 1_000_000.0)
        self._active_stage_spans_ms["output_transport_total_ms"] = total_ms
        if self._active_source_frame_captured_at is not None:
            source_age = max(0.0, (time.monotonic() - self._active_source_frame_captured_at) * 1000.0)
            self._active_age_metrics_ms["action_target_source_age_ms"] = source_age
            self._active_age_metrics_ms["source_frame_to_input_dispatch_age_ms"] = source_age
        dispatch_ms = float(self._active_stage_spans_ms.get("input_dispatch_ms", 0.0) or 0.0)
        admission_ms = float(self._active_stage_spans_ms.get("input_admission_ms", 0.0) or 0.0)
        unattributed_ms = max(0.0, total_ms - admission_ms - dispatch_ms)
        self._active_stage_spans_ms["output_unattributed_ms"] = unattributed_ms
        record = {
            "schema_version": BOUNDED_STAGE_TELEMETRY_SCHEMA,
            "contract": BOUNDED_STAGE_TELEMETRY_CONTRACT,
            "status": str(reason or ""),
            "correlation": dict(self._active_correlation),
            "stage_spans_ms": dict(self._active_stage_spans_ms),
            "age_metrics_ms": dict(self._active_age_metrics_ms),
            "counts": {"ok": 1 if ok else 0, "failed": 0 if ok else 1},
            "diagnostics_only": True,
            "product_semantics_unchanged": True,
        }
        observer = self.live_control_diagnostics_observer
        try:
            accepted = observer(record) if observer is not None else False
            if accepted is False:
                self.live_control_diagnostics_dropped_count += 1
            else:
                self.live_control_diagnostics_emit_count += 1
        except Exception:
            # External diagnostics are never allowed to alter input outcome.
            self.live_control_diagnostics_failure_count += 1
        self._active_timing_started_ns = 0
        self._active_stage_spans_ms = {}
        self._active_age_metrics_ms = {}
        self._active_correlation = {}
        self._active_source_frame_captured_at = None
        return record

    def _result(self, *, action: str, ok: bool, reason: str, input_result: InputResult | None = None, metadata: Mapping[str, Any] | None = None):
        from automation_studio.runtime_plan.runner import RuntimeInputResult

        payload = input_result.to_dict() if isinstance(input_result, InputResult) else {
            "schema_version": "input_result_v0",
            "ok": bool(ok),
            "action": action,
            "backend": self.backend_id if self.real_input else "dry_run",
            "dry_run": not self.real_input,
            "real_input_enabled": bool(self.real_input),
            "error": "" if ok else reason,
            "timestamp": _now_utc(),
            "metadata": dict(metadata or {}),
        }
        if self.live_control_diagnostics_observer is not None:
            self._finish_action_timing(ok=bool(ok), reason=str(reason))
        payload.setdefault("metadata", {})
        payload["metadata"].update(
            {
                "supervised_desktop_io": True,
                "policy_id": self.policy.policy_id,
                "authorization_id": self.authorization.authorization_id if self.authorization else "",
                "run_id": self.run_id,
                "action_count": self.action_count,
                "action_budget": self.policy.max_actions,
                "max_actions_per_second": self.policy.max_actions_per_second,
                "max_action_burst": self.policy.max_action_burst,
                "rate_tokens_remaining": round(self.rate_tokens, 6),
                "rate_limit_rejections": self.rate_limit_rejections,
                "input_ownership_clean": self.ownership.clean,
                **dict(metadata or {}),
            }
        )
        receipt = {
            "schema": SUPERVISED_DESKTOP_IO_RUNTIME_SCHEMA,
            "contract": SUPERVISED_DESKTOP_IO_CONTRACT,
            "action": action,
            "ok": bool(ok),
            "reason": str(reason),
            "action_count": self.action_count,
            "action_budget": self.policy.max_actions,
            "max_actions_per_second": self.policy.max_actions_per_second,
            "max_action_burst": self.policy.max_action_burst,
            "rate_limit_rejections": self.rate_limit_rejections,
            "real_input": bool(self.real_input and isinstance(input_result, InputResult) and input_result.ok and not input_result.dry_run),
            "input_result": dict(payload),
        }
        self.receipt_lifetime_count += 1
        self.receipts.append(receipt)
        capacity = max(32, int(self.receipt_capacity or SUPERVISED_DESKTOP_RECEIPT_RETENTION_CAPACITY))
        overflow = len(self.receipts) - capacity
        if overflow > 0:
            del self.receipts[:overflow]
            self.receipt_dropped_count += overflow
        return RuntimeInputResult(ok=bool(ok), detail=str(reason), input_result=payload)

    def _supervision_reason(self, *, check_action_budget: bool = True) -> str:
        if self.closed:
            return "SUPERVISED_DESKTOP_IO_RUNTIME_CLOSED"
        if _bool_callback(self.emergency_stop_requested):
            self.terminal_reason = "EMERGENCY_STOPPED"
            self.release_all("emergency_stop")
            return "SUPERVISED_DESKTOP_IO_EMERGENCY_STOPPED"
        if _bool_callback(self.human_takeover_requested):
            self.terminal_reason = "USER_TAKEOVER"
            self.release_all("human_takeover")
            return "SUPERVISED_DESKTOP_IO_USER_TAKEOVER"
        if _bool_callback(self.cancel_requested):
            self.terminal_reason = "CANCELLED"
            self.release_all("cancelled")
            return "SUPERVISED_DESKTOP_IO_CANCELLED"
        if self.time_budget_expired():
            self.terminal_reason = "TIMED_OUT"
            self.release_all("time_budget_exhausted")
            return "SUPERVISED_DESKTOP_IO_TIME_BUDGET_EXHAUSTED"
        if check_action_budget and self.action_count >= self.policy.max_actions:
            return "SUPERVISED_DESKTOP_IO_ACTION_BUDGET_EXHAUSTED"
        return ""

    def time_budget_expired(self) -> bool:
        return int(self.now_ms()) > self.deadline_ms

    def _inflight_input_interrupted(self) -> bool:
        return (any(_bool_callback(signal) for signal in (
            self.human_takeover_requested, self.emergency_stop_requested, self.cancel_requested,
        )) or self.time_budget_expired() or (
            self.desktop_handoff is not None and not self.desktop_handoff.foreground_matches()
        ))

    def _key_hold_interrupted(self) -> bool:
        if self._inflight_input_interrupted():
            self.hold_timing["interrupt_seen_perf_s"] = time.perf_counter()
            return True
        if self.hold_observation:
            self.hold_timing["last_observe_start_perf_s"] = time.perf_counter()
            reason = self.hold_observation()
            self.hold_timing["last_observe_end_perf_s"] = time.perf_counter()
            if reason:
                raise RuntimeError(reason)
            if self._inflight_input_interrupted():
                self.hold_timing["interrupt_seen_perf_s"] = time.perf_counter()
                return True
        return False

    def default_reentry_block_reason(self, transport_id: str | None = None) -> str:
        """Recheck the established run authorization and target before starting a new hold."""
        reason = self._supervision_reason(check_action_budget=transport_id is not None)
        if reason:
            return reason
        if self.real_input:
            try:
                self.authorization.validate_for(self.policy, run_id=self.run_id, now_ms=int(self.now_ms()))
            except ValueError as error:
                return f"SUPERVISED_DESKTOP_IO_AUTHORIZATION_INVALID:{error}"
        try:
            if transport_id is not None:
                self._activate_output_transport(transport_id)
            if self.window_binding is not None:
                current = resolve_window_target(self.input_window_service, self.window_binding.to_compiled_dict())
                identity_fields = ("hwnd", "process_id", "class_name", "process_executable")
                if any(getattr(current, field) != getattr(self.resolved_window, field) for field in identity_fields):
                    return "SUPERVISED_DESKTOP_IO_WINDOW_BINDING_CHANGED"
            else:
                self._current_bound_window()
        except (SupervisedDesktopIOError, CaptureSourceContractError) as error:
            return str(error)
        return ""

    def _consume_rate_budget(self, now_ms: int) -> bool:
        now = int(now_ms)
        elapsed_ms = max(0, now - int(self.rate_last_refill_ms))
        if elapsed_ms:
            refill = elapsed_ms * float(self.policy.max_actions_per_second) / 1000.0
            self.rate_tokens = min(
                float(self.policy.max_action_burst), self.rate_tokens + refill
            )
            self.rate_last_refill_ms = now
        if self.rate_tokens + 1e-9 < 1.0:
            self.rate_limit_rejections += 1
            deficit = max(0.0, 1.0 - float(self.rate_tokens))
            self.last_rate_limit_retry_after_ms = max(
                1,
                int(
                    math.ceil(
                        deficit
                        * 1000.0
                        / float(self.policy.max_actions_per_second)
                        - 1e-9
                    )
                ),
            )
            return False
        self.rate_tokens -= 1.0
        self.last_rate_limit_retry_after_ms = 0
        return True

    def _rate_limit_backpressure_result(
        self,
        *,
        action: str,
        metadata: Mapping[str, Any],
        now_ms: int,
    ):
        """Return factual pre-issue backpressure without terminating the run.

        Token shortage is not an input fault.  No ownership has been acquired,
        no Final Admission has run and no backend primitive has been issued.
        The canonical Runner already owns a cancelled-before-issue exec edge,
        so expose the temporary shortage through that existing product path.
        """

        retry_after_ms = max(1, int(self.last_rate_limit_retry_after_ms or 1))
        dispatch_id = (
            f"input:{self.run_id}:rate-limit:{int(self.rate_limit_rejections)}"
        )
        request_metadata = {
            **dict(metadata or {}),
            "supervised_desktop_io": True,
            "policy_id": self.policy.policy_id,
            "authorization_id": (
                self.authorization.authorization_id if self.authorization else ""
            ),
            "run_id": self.run_id,
            "input_owner": self.owner,
            "dispatch_id": dispatch_id,
            "input_dispatch_id": dispatch_id,
            "real_input_confirmed": bool(self.real_input),
            "output_transport_id": self.output_transport_id,
            "input_not_issued": True,
            "input_issued": False,
            "dispatch_cancelled_before_issue": True,
            "transient": True,
            "retryable": True,
            "retry_after_ms": retry_after_ms,
        }
        ensure_output_dispatch_lifecycle(
            request_metadata,
            dispatch_id=dispatch_id,
            transport_id=(
                self.output_transport_id
                or (self.backend_id if self.real_input else "dry_run")
            ),
            action=action,
            atomic_after_issue=True,
        )
        transition_output_dispatch_lifecycle(
            request_metadata,
            DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE,
            dispatch_id=dispatch_id,
            transport_id=(
                self.output_transport_id
                or (self.backend_id if self.real_input else "dry_run")
            ),
            action=action,
            detail="SUPERVISED_DESKTOP_IO_ACTION_RATE_BUDGET_EXHAUSTED",
        )
        backpressure = {
            "schema_version": "supervised_desktop_io_rate_limit_backpressure_v0_1",
            "contract": SUPERVISED_DESKTOP_IO_RATE_LIMIT_BACKPRESSURE_CONTRACT,
            "reason": "SUPERVISED_DESKTOP_IO_ACTION_RATE_BUDGET_EXHAUSTED",
            "transient": True,
            "retryable": True,
            "retry_after_ms": retry_after_ms,
            "observed_at_ms": int(now_ms),
            "tokens_available": round(float(self.rate_tokens), 6),
            "tokens_required": 1.0,
            "max_actions_per_second": int(self.policy.max_actions_per_second),
            "max_action_burst": int(self.policy.max_action_burst),
            "input_issued": False,
            "input_ownership_acquired": False,
            "final_admission_entered": False,
            "action_count_unchanged": True,
        }
        request_metadata["rate_limit_backpressure"] = dict(backpressure)
        self.rate_limit_cancelled_before_issue_count += 1
        self.last_rate_limit_backpressure = dict(backpressure)
        return self._result(
            action=action,
            ok=False,
            reason="SUPERVISED_DESKTOP_IO_ACTION_RATE_BUDGET_EXHAUSTED",
            metadata=request_metadata,
        )

    def _target_freshness_reason(
        self,
        action: str,
        metadata: Mapping[str, Any],
        *,
        now_ms: int,
        target_mode: str = "explicit",
    ) -> str:
        if target_mode == "current_pointer":
            # current_pointer is not an inferred visual target. Its authority is
            # the issue-time physical pointer plus the exact bound-window guard
            # in the foreground backend, so there is no stale ActionTarget to age.
            return (
                ""
                if action == "mouse_click"
                else "SUPERVISED_DESKTOP_IO_CURRENT_POINTER_ACTION_UNSUPPORTED"
            )
        if not self.policy.require_fresh_action_target and self.desktop_scope_geometry is None:
            return ""
        target = metadata.get("action_target")
        if not isinstance(target, Mapping):
            if action == "mouse_drag" and isinstance(metadata.get("from_target"), Mapping) and isinstance(metadata.get("to_target"), Mapping):
                targets = [metadata.get("from_target"), metadata.get("to_target")]
            elif action in MOUSE_TARGET_ACTIONS and not (
                self.desktop_scope_geometry is not None and action == "mouse_up"
            ):
                return "SUPERVISED_DESKTOP_IO_FRESH_ACTION_TARGET_REQUIRED"
            else:
                # Keyboard actions remain valid without a target. When a normal
                # Saved Blueprint connects IntentDispatchAdmission.action_target,
                # the same freshness and exact-issue admission contract applies.
                return ""
        else:
            targets = [target]
        for item in targets:
            assert isinstance(item, Mapping)
            target_meta = item.get("metadata") if isinstance(item.get("metadata"), Mapping) else {}
            if item.get("ok") is False or target_meta.get("fresh") is False or target_meta.get("expired") is True or target_meta.get("stale") is True:
                return "SUPERVISED_DESKTOP_IO_STALE_ACTION_TARGET"
            target_run_id = str(item.get("run_id", target_meta.get("run_id", "")) or "")
            if target_run_id and target_run_id != self.run_id:
                return "SUPERVISED_DESKTOP_IO_ACTION_TARGET_RUN_MISMATCH"
            created_ms = _parse_utc_ms(item.get("created_at"))
            if created_ms is None:
                return "SUPERVISED_DESKTOP_IO_ACTION_TARGET_TIMESTAMP_REQUIRED"
            age = max(0, now_ms - created_ms)
            if age > self.policy.max_target_age_ms:
                return "SUPERVISED_DESKTOP_IO_STALE_ACTION_TARGET"
        return ""

    def _target_evidence_reason(self, action: str, metadata: Mapping[str, Any]) -> str:
        """Reject mock/synthetic RecognitionResult provenance before real input."""

        if not self.real_input:
            return ""
        target = metadata.get("action_target")
        if isinstance(target, Mapping):
            targets = [target]
        elif (
            action == "mouse_drag"
            and isinstance(metadata.get("from_target"), Mapping)
            and isinstance(metadata.get("to_target"), Mapping)
        ):
            targets = [metadata.get("from_target"), metadata.get("to_target")]
        else:
            return ""

        for item in targets:
            if not isinstance(item, Mapping):
                continue
            target_meta = (
                item.get("metadata") if isinstance(item.get("metadata"), Mapping) else {}
            )
            recognition = (
                target_meta.get("recognition")
                if isinstance(target_meta.get("recognition"), Mapping)
                else None
            )
            if recognition is None:
                continue
            recognition_meta = (
                recognition.get("metadata")
                if isinstance(recognition.get("metadata"), Mapping)
                else {}
            )
            origin = str(
                recognition.get(
                    "evidence_origin",
                    target_meta.get(
                        "evidence_origin",
                        recognition_meta.get(
                            "evidence_origin",
                            "mock" if recognition_meta.get("mock") is True else "",
                        ),
                    ),
                )
                or ""
            ).strip().lower()
            if origin in {"mock", "synthetic"}:
                return "REAL_INPUT_REQUIRES_REAL_PERCEPTION_EVIDENCE"
        return ""

    def _normalize_result(self, raw: Any) -> InputResult:
        if isinstance(raw, InputResult):
            return raw
        if isinstance(raw, Mapping):
            allowed = set(InputResult.__dataclass_fields__)
            return InputResult(**{key: value for key, value in dict(raw).items() if key in allowed})
        raise TypeError(f"InputService.execute returned unsupported value: {type(raw).__name__}")

    def _real_input_result_matches_backend_contract(
        self,
        result: InputResult,
        *,
        window: Mapping[str, Any] | None = None,
    ) -> bool:
        """Validate factual backend completion without conflating foreground use with activation.

        A foreground backend may operate on the already-current foreground desktop
        without calling an activation API. Exact-window activation backends publish
        requires_foreground_activation=True and must attest foreground_activated.
        Unknown legacy foreground backends remain conservative through __post_init__.
        """

        ok = bool(result.ok)
        if not self.real_input:
            return ok

        ok = bool(
            ok
            and not result.dry_run
            and result.real_input_enabled
            and result.safety_confirmed
            and str(result.backend or "") == self.backend_id
        )
        resolved = dict(window or {})
        expected_hwnd = int(resolved.get("hwnd", 0) or 0)
        if expected_hwnd:
            ok = bool(ok and int(result.hwnd or 0) == expected_hwnd)
        if self.requires_foreground_activation:
            ok = bool(ok and result.foreground_activated)
        if self.authority_class == "targeted_os":
            ok = bool(ok and result.background and not result.requires_foreground)
        if self.authority_class == "external_native":
            ok = bool(
                ok
                and result.background
                and not result.requires_foreground
                and not result.cursor_seized
                and str(result.target_mode or "") == "external_capability"
            )
        return bool(ok)

    def _prepare_ownership(self, action: str, *, key: str, button: str) -> tuple[bool, str]:
        transport_id = str(self.output_transport_id or "")
        if action == "key_down":
            existing = self.held_key_output_transports.get(key)
            if existing and existing != transport_id:
                return False, (
                    "SUPERVISED_DESKTOP_IO_STATEFUL_TRANSPORT_MISMATCH:"
                    f"key:{key}:{existing}->{transport_id}"
                )
            if not self.ownership.key_down(self.owner, key):
                return False, "SUPERVISED_DESKTOP_IO_INPUT_OWNERSHIP_REJECTED"
            self.held_key_output_transports[key] = transport_id
        elif action == "key_up":
            existing = self.held_key_output_transports.get(key)
            if existing and existing != transport_id:
                return False, (
                    "SUPERVISED_DESKTOP_IO_STATEFUL_TRANSPORT_MISMATCH:"
                    f"key:{key}:{existing}->{transport_id}"
                )
            if self.ownership.current_owner not in {None, self.owner}:
                return False, "SUPERVISED_DESKTOP_IO_INPUT_OWNERSHIP_REJECTED"
        elif action == "mouse_down":
            existing = self.held_mouse_output_transports.get(button)
            if existing and existing != transport_id:
                return False, (
                    "SUPERVISED_DESKTOP_IO_STATEFUL_TRANSPORT_MISMATCH:"
                    f"mouse:{button}:{existing}->{transport_id}"
                )
            if not self.ownership.mouse_down(self.owner, button):
                return False, "SUPERVISED_DESKTOP_IO_INPUT_OWNERSHIP_REJECTED"
            self.held_mouse_output_transports[button] = transport_id
        elif action == "mouse_up":
            existing = self.held_mouse_output_transports.get(button)
            if existing and existing != transport_id:
                return False, (
                    "SUPERVISED_DESKTOP_IO_STATEFUL_TRANSPORT_MISMATCH:"
                    f"mouse:{button}:{existing}->{transport_id}"
                )
            if self.ownership.current_owner not in {None, self.owner}:
                return False, "SUPERVISED_DESKTOP_IO_INPUT_OWNERSHIP_REJECTED"
        else:
            if not self.ownership.acquire(self.owner):
                return False, "SUPERVISED_DESKTOP_IO_INPUT_OWNERSHIP_REJECTED"
        return True, ""

    def _rollback_ownership(self, action: str, *, key: str, button: str) -> None:
        if action == "key_down":
            self.ownership.key_up(self.owner, key, reason="dispatch_failed_rollback")
            self.held_key_output_transports.pop(key, None)
        elif action == "mouse_down":
            self.ownership.mouse_up(self.owner, button, reason="dispatch_failed_rollback")
            self.held_mouse_output_transports.pop(button, None)
        elif action not in STATEFUL_UP_ACTIONS:
            # Do not erase an already-held state owned by this same physical
            # domain merely because a later atomic dispatch failed.
            if not self.ownership.held_keys and not self.ownership.held_mouse_buttons:
                self.ownership.release_owner(self.owner, "atomic_dispatch_failed")

    def _priority_revalidation_wait_request(
        self,
        request_metadata: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        target = request_metadata.get("action_target")
        if not isinstance(target, Mapping):
            return None
        target_meta = target.get("metadata") if isinstance(target.get("metadata"), Mapping) else {}
        policy = target_meta.get("dispatch_final_admission")
        if not isinstance(policy, Mapping):
            return None
        priority_policy = policy.get("priority_revalidation")
        position_policy = policy.get('position_revalidation', {})
        position_refresh = isinstance(position_policy, Mapping) and bool(position_policy.get('configured')) and bool(position_policy.get('blocking_wait_allowed'))
        if not ((isinstance(priority_policy, Mapping) and bool(priority_policy.get("required", False))) or position_refresh):
            return None
        try:
            anchor = float(
                policy.get(
                    "source_frame_captured_at_monotonic",
                    target_meta.get("source_frame_captured_at_monotonic", 0.0),
                )
                or 0.0
            )
        except (TypeError, ValueError):
            anchor = 0.0
        if anchor <= 0.0:
            return {
                "invalid": True,
                "reason": "priority_revalidation_source_frame_timestamp_missing",
                "anchor_monotonic": anchor,
            }
        timeout_ms = 0
        for key in (
            "max_scene_observation_age_ms",
            "max_revalidated_source_frame_age_ms",
            "max_source_frame_age_ms",
        ):
            try:
                value = float(policy.get(key, 0.0) or 0.0)
            except (TypeError, ValueError):
                value = 0.0
            if value > 0.0:
                timeout_ms = int(round(value))
                break
        if timeout_ms <= 0:
            timeout_ms = 250
        timeout_ms = max(1, min(2000, timeout_ms))
        return {
            "anchor_monotonic": anchor,
            "timeout_ms": timeout_ms,
            "minimum_delta_ms": 0.0,
            "require_same_generation": True,
            "prefetch_for_next_scene_source": True,
            "expected_identity": dict(policy.get("scene_identity", {}) or {}),
            "run_id": self.run_id,
            "node_id": "output_dispatch_final_admission",
            "anchor_kind": "output_dispatch_position_revalidation_required" if position_refresh else "output_dispatch_priority_revalidation_required",
        }

    def _await_required_priority_revalidation_scene(
        self,
        request_metadata: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        request = self._priority_revalidation_wait_request(request_metadata)
        if request is None:
            return None
        self.priority_revalidation_wait_count += 1
        if bool(request.get("invalid", False)):
            payload = {
                "ok": False,
                "status": "failure",
                "reason": str(request.get("reason", "priority_revalidation_wait_request_invalid") or "priority_revalidation_wait_request_invalid"),
                "waited_ms": 0.0,
                "attempts": 0,
                "scene_state": {},
                "request": dict(request),
            }
            self.priority_revalidation_wait_failure_count += 1
            self.last_priority_revalidation_wait = dict(payload)
            return payload
        if self.fresh_scene_state_awaiter is None:
            payload = {
                "ok": False,
                "status": "unavailable",
                "reason": "fresh_scene_state_awaiter_unavailable_for_priority_revalidation",
                "waited_ms": 0.0,
                "attempts": 0,
                "scene_state": {},
                "request": dict(request),
            }
            self.priority_revalidation_wait_failure_count += 1
            self.last_priority_revalidation_wait = dict(payload)
            return payload
        try:
            raw = self.fresh_scene_state_awaiter(
                request=request,
                cancel_requested=self.cancel_requested,
            )
            if hasattr(raw, "to_dict") and callable(raw.to_dict):
                payload = dict(raw.to_dict())
            elif isinstance(raw, Mapping):
                payload = dict(raw)
            else:
                payload = {
                    "ok": False,
                    "status": "failure",
                    "reason": f"unsupported_priority_revalidation_wait_result:{type(raw).__name__}",
                    "waited_ms": 0.0,
                    "attempts": 0,
                    "scene_state": {},
                }
        except Exception as exc:
            payload = {
                "ok": False,
                "status": "failure",
                "reason": f"priority_revalidation_wait_failed:{type(exc).__name__}:{exc}",
                "waited_ms": 0.0,
                "attempts": 0,
                "scene_state": {},
            }
        payload["request"] = dict(request)
        payload["behavior_authority"] = False
        payload["input_issued"] = False
        payload["real_input"] = False
        status = str(payload.get("status", "") or "")
        scene = payload.get("scene_state")
        success = bool(
            payload.get("ok", False)
            and status == "fresh"
            and isinstance(scene, Mapping)
        )
        if success:
            self.priority_revalidation_wait_success_count += 1
        elif status == "timeout":
            self.priority_revalidation_wait_timeout_count += 1
        else:
            self.priority_revalidation_wait_failure_count += 1
        self.last_priority_revalidation_wait = dict(payload)
        return None if success else payload

    def _evaluate_dispatch_final_admission(
        self,
        request_metadata: Mapping[str, Any],
        issue_boundary_monotonic: float,
    ) -> OutputDispatchFinalAdmissionResult | dict[str, Any]:
        self.dispatch_final_admission_count += 1
        latest_scene: Mapping[str, Any] | None = None
        if self.latest_scene_state_peek is not None:
            try:
                raw_latest = self.latest_scene_state_peek()
                latest_scene = raw_latest if isinstance(raw_latest, Mapping) else None
            except Exception as exc:
                self.dispatch_final_admission_failure_count += 1
                payload = {
                    "ok": False,
                    "admitted": False,
                    "outcome": "cancelled_before_issue",
                    "reason": f"latest_scene_state_peek_failed:{type(exc).__name__}:{exc}",
                    "issue_boundary_monotonic": float(issue_boundary_monotonic),
                    "schema_version": "output_dispatch_final_admission_result_v0_1",
                    "contract": OUTPUT_DISPATCH_FINAL_ADMISSION_CONTRACT,
                    "real_input": False,
                    "diagnostics": {"fail_closed": True},
                }
                self.last_dispatch_final_admission = dict(payload)
                return payload
        result = evaluate_output_dispatch_final_admission(
            request_metadata,
            issue_boundary_monotonic=float(issue_boundary_monotonic),
            latest_scene_state=latest_scene,
            strategy_utility_projector=self.strategy_utility_projector,
        )
        payload = result.to_dict()
        self.last_dispatch_final_admission = dict(payload)
        if result.admitted:
            self.dispatch_final_admission_success_count += 1
        else:
            self.dispatch_final_admission_cancelled_count += 1
        return result

    def execute(self, runtime_node: Any, plan: Any, recognition_results: Any = None):
        action = str(getattr(runtime_node, "op", "") or "")
        params = dict(getattr(runtime_node, "params", {}) or {})
        metadata = dict(params.get("__output_metadata", {}) or {})
        try:
            self._activate_node_output_transport(runtime_node)
        except SupervisedDesktopIOError as exc:
            return self._result(
                action=action,
                ok=False,
                reason=str(exc),
                metadata=metadata,
            )
        if self.live_control_diagnostics_observer is not None:
            self._begin_action_timing(action=action, metadata=metadata)
        now = int(self.now_ms())
        reason = self._supervision_reason()
        if reason:
            return self._result(action=action, ok=False, reason=reason, metadata=metadata)
        if action not in SUPERVISED_DESKTOP_ACTUATION_ACTIONS:
            return self._result(action=action, ok=False, reason="SUPERVISED_DESKTOP_IO_ACTION_UNSUPPORTED", metadata=metadata)
        if action not in self.policy.allowed_actions:
            return self._result(action=action, ok=False, reason="SUPERVISED_DESKTOP_IO_ACTION_NOT_AUTHORIZED", metadata=metadata)
        target_mode = str(params.get("target_mode", "explicit") or "explicit")
        if target_mode == "current_pointer":
            if action != "mouse_click":
                return self._result(
                    action=action,
                    ok=False,
                    reason="SUPERVISED_DESKTOP_IO_CURRENT_POINTER_ACTION_UNSUPPORTED",
                    metadata=metadata,
                )
            target_scope = str(
                dict(getattr(self, "backend_spec", {}) or {}).get(
                    "actuation_target_scope", ""
                )
                or ""
            )
            if not self.requires_foreground or target_scope != "exact_window":
                return self._result(
                    action=action,
                    ok=False,
                    reason="SUPERVISED_DESKTOP_IO_CURRENT_POINTER_EXACT_WINDOW_REQUIRED",
                    metadata=metadata,
                )
        coordinate_space = (
            "screen"
            if target_mode == "current_pointer"
            else str(params.get("coordinate_space", "screen") or "screen")
        )
        scope_points = ()
        if self.desktop_scope_geometry is not None and action in MOUSE_TARGET_ACTIONS:
            if action == "mouse_drag":
                targets = (metadata.get("from_target"), metadata.get("to_target"))
            else:
                targets = (metadata.get("action_target"),)
            if all(isinstance(target, Mapping) for target in targets):
                try:
                    points = []
                    for target in targets:
                        manifest = target.get("metadata", {}).get("source_frame_manifest", {})
                        point = physical_screen_point(
                            int(target["x"]), int(target["y"]), str(target["coordinate_space"]),
                            frame_region=manifest.get("capture_region", manifest.get("region")),
                        )
                        points.append(point)
                    scope_points = tuple(points)
                except AuthoritativeVisualCoordinateError as exc:
                    return self._result(action=action, ok=False, reason=str(exc), metadata=metadata)
                params["x"], params["y"] = scope_points[0]
                coordinate_space = "screen"
                if action == "mouse_drag":
                    end_x, end_y = scope_points[1]
                    metadata.update(to_xy={"x": end_x, "y": end_y}, to_coordinate_space="screen")
            elif action == "mouse_up":
                params["x"] = params["y"] = None
        if action in MOUSE_TARGET_ACTIONS and coordinate_space not in self.policy.allowed_coordinate_spaces:
            return self._result(action=action, ok=False, reason="SUPERVISED_DESKTOP_IO_COORDINATE_SPACE_NOT_AUTHORIZED", metadata=metadata)
        freshness_reason = self._target_freshness_reason(
            action,
            metadata,
            now_ms=now,
            target_mode=target_mode,
        )
        if freshness_reason:
            return self._result(action=action, ok=False, reason=freshness_reason, metadata=metadata)
        evidence_reason = self._target_evidence_reason(action, metadata)
        if evidence_reason:
            return self._result(action=action, ok=False, reason=evidence_reason, metadata=metadata)

        # Strict entity targets opt into the existing observation barrier before
        # acquiring input. Normal targets retain the non-blocking issue path.
        target_policy = dict(dict(metadata.get("action_target", {})).get("metadata", {})).get("dispatch_final_admission", {})
        position_policy = target_policy.get("position_revalidation", {})
        if position_policy.get("configured") and position_policy.get("blocking_wait_allowed"):
            rejected = self._await_required_priority_revalidation_scene(metadata)
            if rejected is not None:
                return self._result(action=action, ok=False,
                    reason="OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:" + str(rejected["reason"]),
                    metadata={**metadata, "input_not_issued": True,
                              "dispatch_cancelled_before_issue": True, "position_observation_barrier": rejected})
        try:
            current_window = self._current_bound_window()
        except SupervisedDesktopIOError as exc:
            return self._result(
                action=action,
                ok=False,
                reason=str(exc),
                metadata=metadata,
            )

        if not self._consume_rate_budget(now):
            return self._rate_limit_backpressure_result(
                action=action,
                metadata=metadata,
                now_ms=now,
            )

        key = str(params.get("key", "") or "")
        button = str(params.get("button", "left") or "left")
        scoped_mouse_hold = self.desktop_scope_geometry is not None and action in {
            "mouse_click", "mouse_double_click", "mouse_drag", "mouse_press",
        }
        ownership_action = "mouse_down" if scoped_mouse_hold else action
        if scoped_mouse_hold and button in self.held_mouse_output_transports:
            return self._result(action=action, ok=False,
                                reason="SUPERVISED_DESKTOP_IO_MOUSE_ALREADY_HELD", metadata=metadata)
        ownership_ok, ownership_reason = self._prepare_ownership(ownership_action, key=key, button=button)
        if not ownership_ok:
            return self._result(action=action, ok=False, reason=ownership_reason, metadata=metadata)

        self.action_count += 1
        dispatch_id = f"input:{self.run_id}:{self.action_count}"
        backend = self.backend_id if self.real_input else "dry_run"
        window = _window_snapshot(current_window)
        handoff_target = self.desktop_handoff.active if self.desktop_handoff is not None else None
        output_transport_settings = dict(self.output_transport.get("settings", {}) or {})
        request_metadata = {
            **metadata,
            "supervised_desktop_io": True,
            "target_mode": target_mode,
            "current_pointer_mode": target_mode == "current_pointer",
            "current_pointer_requires_exact_bound_window": target_mode == "current_pointer",
            "policy_id": self.policy.policy_id,
            "authorization_id": self.authorization.authorization_id if self.authorization else "",
            "run_id": self.run_id,
            "input_owner": self.owner,
            "dispatch_id": dispatch_id,
            "input_dispatch_id": dispatch_id,
            "real_input_confirmed": bool(self.real_input),
            "requires_foreground": bool(self.requires_foreground),
            "foreground_policy": self.foreground_policy,
            "require_foreground_activation": bool(self.requires_foreground_activation),
            "output_transport_id": self.output_transport_id,
            "output_transport_settings": output_transport_settings,
            "bound_window": window,
            **({"target_process_id": handoff_target["process_id"]} if handoff_target else {}),
            **(
                {
                    "require_exact_foreground_hwnd": int(window.get("hwnd", 0) or 0),
                }
                if self.requires_foreground and int(window.get("hwnd", 0) or 0)
                else {}
            ),
            **(
                {
                    "product_window_target_role": self.product_window_target_role,
                    "product_window_target_profile_id": self.product_window_target_lease.profile_id,
                    "product_window_target_lease_id": self.product_window_target_lease.lease_id,
                    "product_binding_generation": int(self.product_window_target_lease.binding_generation),
                    "product_window_generation": int(self.product_window_target_lease.window_generation),
                }
                if self.product_window_target_lease is not None
                else {}
            ),
        }
        if action == EXTERNAL_NATIVE_INVOKE_ACTION:
            arguments = params.get("arguments", {})
            if isinstance(arguments, Mapping):
                request_metadata["external_native_arguments"] = dict(arguments)
            else:
                request_metadata["external_native_arguments"] = arguments
        ensure_output_dispatch_lifecycle(
            request_metadata,
            dispatch_id=dispatch_id,
            transport_id=self.output_transport_id or backend,
            action=action,
            atomic_after_issue=True,
        )
        controller_guard = getattr(runtime_node, "dispatch_final_admission", None)
        scoped_desktop_action = self.desktop_scope_geometry is not None and action != EXTERNAL_NATIVE_INVOKE_ACTION
        exact_pointer = (action in MOUSE_TARGET_ACTIONS and self.requires_foreground
                         and self.backend_spec.get("actuation_target_scope") == "exact_window")

        def final_issue_admission(issue_boundary_monotonic, *, pointer_landing=None):
            # Host-injected predicates can only narrow the existing product
            # admission. They are not saved params, input grants or providers.
            # Preparation can take time. Recheck supervision and the formal
            # lease now, not only at execute() entry. This action was already
            # counted, so do not reject the last authorized action twice.
            reason = self._supervision_reason(check_action_budget=False)
            if reason:
                return {"admitted": False, "outcome": "cancelled_before_issue", "reason": reason}
            try:
                current = self._current_bound_window()
            except SupervisedDesktopIOError as exc:
                return {"admitted": False, "outcome": "cancelled_before_issue", "reason": str(exc)}
            if int(getattr(current, "hwnd", 0) or 0) != int(window.get("hwnd", 0) or 0):
                return {"admitted": False, "outcome": "cancelled_before_issue",
                        "reason": "SUPERVISED_DESKTOP_IO_PRODUCT_TARGET_IDENTITY_MISMATCH"}
            if exact_pointer and _window_snapshot(current)["client_rect"] != window["client_rect"]:
                return {"admitted": False, "outcome": "cancelled_before_issue",
                        "reason": "SUPERVISED_DESKTOP_IO_BOUND_CLIENT_CHANGED"}
            original = {"admitted": True, "ok": True}
            if action == EXTERNAL_NATIVE_INVOKE_ACTION:
                original = evaluate_output_dispatch_final_admission(
                    request_metadata,
                    issue_boundary_monotonic=issue_boundary_monotonic,
                    strategy_utility_projector=self.strategy_utility_projector,
                )
                if not original.admitted:
                    return original
            elif scoped_desktop_action:
                points = scope_points if pointer_landing is None else (pointer_landing,)
                try:
                    geometry = self.desktop_scope_geometry()
                    target_context = (
                        self.desktop_handoff.observation_context() if self.desktop_handoff is not None else {}
                    )
                except (OSError, RuntimeError) as exc:
                    return {"admitted": False, "outcome": "cancelled_before_issue", "reason": str(exc)}
                if geometry["scope"] == "DISPLAY" and action not in MOUSE_TARGET_ACTIONS | STATEFUL_UP_ACTIONS:
                    foreground = self.input_window_service.foreground_window()
                    rect = foreground.rect if foreground is not None else None
                    if rect is None or not screen_point_in_region(
                        ((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2), geometry["region"],
                    ):
                        return {"admitted": False, "outcome": "cancelled_before_issue",
                                "reason": "EXECUTION_SCOPE_FOREGROUND_OUTSIDE_DISPLAY"}
                original = evaluate_output_dispatch_final_admission(
                    request_metadata, issue_boundary_monotonic=time.monotonic(),
                    latest_scene_state=(self.latest_scene_state_peek() if self.latest_scene_state_peek else None),
                    desktop_scope_geometry=geometry, desktop_scope_points=points,
                    desktop_scope_target_age_ms=self.policy.max_target_age_ms,
                    desktop_target_context=target_context,
                    desktop_target_observation=(
                        self.desktop_handoff.last_observation if target_context else None
                    ),
                    strategy_utility_projector=self.strategy_utility_projector,
                )
                if not original.admitted:
                    return original
                if target_context and any(
                    self.input_window_service.window_at_physical_point(*point) != target_context["target_handoff_hwnd"]
                    for point in points
                ):
                    return {"admitted": False, "outcome": "cancelled_before_issue",
                            "reason": "DESKTOP_HANDOFF_POINT_OCCLUDED"}
            if isinstance(metadata.get("action_target"), Mapping):
                policy = dict(dict(metadata['action_target'].get('metadata', {}) or {}).get('dispatch_final_admission', {}) or {})
                for source in policy.get('source_contexts', {}).values():
                    if (source.get('coordinate_space')=='window_client'
                            and int(source.get('window_hwnd', 0))!=int(getattr(current, 'hwnd', 0) or 0)):
                        return {'admitted': False, 'outcome': 'cancelled_before_issue',
                                'reason': 'STRUCTURED_SOURCE_WINDOW_IDENTITY_MISMATCH'}
                    if source.get('provider_kind')=='process_memory':
                        from automation_studio.authorized_process_memory import validate_observed_process
                        try:
                            validate_observed_process(source)
                        except (OSError, ValueError) as exc:
                            return {'admitted': False, 'outcome': 'cancelled_before_issue',
                                    'reason': 'STRUCTURED_SOURCE_PROCESS_INVALID:'+str(exc)}
            # The same admission owner checks both drag endpoints as well as single targets.
            if not scoped_desktop_action and (exact_pointer or isinstance(metadata.get("action_target"), Mapping)):
                original = self._evaluate_dispatch_final_admission(request_metadata, issue_boundary_monotonic)
                admitted = original.get("admitted") if isinstance(original, Mapping) else original.admitted
                if admitted is not True:
                    return original
            if callable(controller_guard):
                try:
                    extra = controller_guard(issue_boundary_monotonic)
                    if isinstance(extra, Mapping) and extra.get("admitted") is True:
                        return original if action == EXTERNAL_NATIVE_INVOKE_ACTION else dict(extra)
                    return {"admitted": False, "ok": False, "outcome": "cancelled_before_issue",
                            "reason": str(extra.get("reason", "CONTROLLER_ISSUE_REJECTED"))
                            if isinstance(extra, Mapping) else "CONTROLLER_ISSUE_REJECTED"}
                except Exception as exc:
                    return {"admitted": False, "ok": False, "outcome": "cancelled_before_issue",
                            "reason": "CONTROLLER_ISSUE_GUARD_FAILED:" + type(exc).__name__}
            return original

        def admit_pointer_landing(point):
            # The tolerated physical landing must still be in this run's admitted target.
            result = final_issue_admission(time.monotonic(), pointer_landing=point)
            return result.get("admitted") is True if isinstance(result, Mapping) else result.admitted

        request = InputRequest(
            action=action,
            backend=backend,
            x=(
                None
                if target_mode == "current_pointer"
                else (
                    int(params.get("x", 0) or 0)
                    if params.get("x") is not None
                    else None
                )
            ),
            y=(
                None
                if target_mode == "current_pointer"
                else (
                    int(params.get("y", 0) or 0)
                    if params.get("y") is not None
                    else None
                )
            ),
            button=button,
            key=key,
            duration=float(params.get("duration", 0.0) or 0.0),
            coordinate_space=coordinate_space,
            target_mode=target_mode,
            hwnd=window.get("hwnd") or (handoff_target["hwnd"] if handoff_target else None),
            window_title=str(window.get("title", "") or ""),
            metadata=request_metadata,
            dispatch_final_admission=final_issue_admission if (
                (scoped_desktop_action
                 and (action not in STATEFUL_UP_ACTIONS or bool(scope_points)
                      or (self.desktop_handoff is not None and self.desktop_handoff.active is not None)))
                or exact_pointer or action in {EXTERNAL_NATIVE_INVOKE_ACTION, "mouse_move_relative"}
                or isinstance(metadata.get("action_target"), Mapping) or callable(controller_guard)) else None,
            interrupt_requested=(
                self._key_hold_interrupted if action == "key_press" and params.get("duration") else
                self._inflight_input_interrupted
                if (self.desktop_scope_geometry is not None or exact_pointer or action == "mouse_move_relative"
                    or (action == "hotkey" and metadata.get("hold_ms"))) else None
            ),
            pointer_landing_admitted=admit_pointer_landing if scope_points else None,
            dispatch_preparation_completed=getattr(runtime_node, "dispatch_preparation_completed", None),
        )
        if self.live_control_diagnostics_observer is not None:
            self._mark_input_admitted()
        dispatch_started_ns = time.perf_counter_ns() if self._active_timing_started_ns else 0
        dispatch_started_at_monotonic = time.monotonic()
        if action == "key_press":
            self.hold_timing.clear()
        try:
            result = self._normalize_result(self.input_service.execute(request))
            dispatch_completed_at_monotonic = time.monotonic()
            result.metadata = dict(result.metadata or {})
            result.metadata["input_dispatch_started_at_monotonic"] = dispatch_started_at_monotonic
            result.metadata["input_dispatch_start_anchor_contract"] = (
                "supervised_desktop_io_dispatch_started_monotonic_v0_1"
            )
            result.metadata["input_dispatch_completed_at_monotonic"] = dispatch_completed_at_monotonic
            result.metadata["input_dispatch_anchor_contract"] = "supervised_desktop_io_dispatch_completed_monotonic_v0_1"
            if dispatch_started_ns:
                self._active_stage_spans_ms["input_dispatch_ms"] = max(0.0, (time.perf_counter_ns() - dispatch_started_ns) / 1_000_000.0)
        except Exception as exc:
            if dispatch_started_ns:
                self._active_stage_spans_ms["input_dispatch_ms"] = max(0.0, (time.perf_counter_ns() - dispatch_started_ns) / 1_000_000.0)
            transition_output_dispatch_lifecycle(
                request_metadata,
                DISPATCH_PHASE_FAILED,
                dispatch_id=dispatch_id,
                transport_id=self.output_transport_id or backend,
                action=action,
                detail=f"input service raised before terminal result: {type(exc).__name__}",
            )
            if ownership_action != "mouse_down":
                self._rollback_ownership(action, key=key, button=button)
            if action == "mouse_click":
                self.input_release_unconfirmed = True
            return self._result(
                action=action,
                ok=False,
                reason=f"SUPERVISED_DESKTOP_IO_INPUT_SERVICE_ERROR:{type(exc).__name__}:{exc}",
                metadata=metadata,
            )

        evidence_field = f"{action}_release"
        if action == "key_press":
            delivery = result.metadata.get("targeted_win32_message", {})
            for key in ("keyup_issue_perf_s", "keyup_return_perf_s"):
                if key in delivery:
                    self.hold_timing[key] = delivery[key]
        release_evidence = dict(result.metadata.get(evidence_field, {}) or {})
        issued = dict(result.metadata.get("output_dispatch_lifecycle", {}) or {}).get("issued_at_monotonic") is not None
        if scoped_mouse_hold:
            if release_evidence.get("up_confirmed"):
                self.ownership.mouse_up(self.owner, button, reason="scoped_hold_release_confirmed")
                self.held_mouse_output_transports.pop(button, None)
            elif not issued or release_evidence.get("down_accepted") is False:
                self._rollback_ownership(ownership_action, key=key, button=button)
        if release_evidence.get("down_accepted") and not release_evidence.get("up_confirmed"):
            if action in {"key_press", "key_sequence", "hotkey"}:
                self.input_release_unconfirmed = True
            elif not scoped_mouse_hold and action in {"mouse_click", "mouse_double_click", "mouse_press", "mouse_drag"}:
                # Keep an accepted down on the original transport for cleanup.
                tracked, _ = self._prepare_ownership("mouse_down", key=key, button=button)
                if not tracked:
                    self.input_release_unconfirmed = True
        if (action in {"key_down", "key_press", "mouse_click"} and not result.ok
              and not release_evidence
              and issued):
            # Same issued-without-release-evidence contract as AtomicInputProduct.
            self.input_release_unconfirmed = True

        def _emit_hud_feedback(dispatch_ok: bool) -> None:
            from automation_studio.hud_live_activity import record_hud_input_action

            def _to_screen(raw_x: Any, raw_y: Any, space: str) -> tuple[int | None, int | None]:
                if raw_x is None or raw_y is None:
                    return None, None
                try:
                    px, py = int(round(float(raw_x))), int(round(float(raw_y)))
                except (TypeError, ValueError):
                    return None, None
                if space == "window_client":
                    origin = window.get("client_rect") or window.get("rect")
                    if isinstance(origin, Mapping):
                        return px + int(origin.get("left", 0)), py + int(origin.get("top", 0))
                    return None, None
                return px, py

            sx, sy = _to_screen(request.x, request.y, coordinate_space)
            end_x, end_y = None, None
            if action == "mouse_drag" and isinstance(metadata.get("to_xy"), Mapping):
                to_xy = metadata["to_xy"]
                end_x, end_y = _to_screen(
                    to_xy.get("x"), to_xy.get("y"), str(metadata.get("to_coordinate_space") or coordinate_space)
                )
            target_label = ""
            at = metadata.get("action_target")
            if isinstance(at, Mapping):
                at_meta = at.get("metadata") if isinstance(at.get("metadata"), Mapping) else {}
                target_label = str(
                    at.get("label") or at_meta.get("label") or at_meta.get("template_name") or ""
                ).strip()
            raw_keys = params.get("keys") or metadata.get("keys") or ()
            keys_tuple = tuple(raw_keys) if isinstance(raw_keys, (list, tuple)) else ()
            hold_ms_val = int(
                params.get("hold_ms") or metadata.get("hold_ms") or round(float(params.get("duration", 0.0) or 0.0) * 1000)
            )
            record_hud_input_action(
                action=action,
                ok=dispatch_ok,
                dry_run=not self.real_input,
                screen_x=sx,
                screen_y=sy,
                end_x=end_x,
                end_y=end_y,
                button=button,
                key=key,
                keys=keys_tuple,
                hold_ms=hold_ms_val,
                text=str(params.get("text") or metadata.get("text") or ""),
                dx=params.get("dx") if params.get("dx") is not None else metadata.get("dx"),
                dy=params.get("dy") if params.get("dy") is not None else metadata.get("dy"),
                delta=params.get("delta") if params.get("delta") is not None else metadata.get("delta"),
                node_id=str(getattr(runtime_node, "id", "") or ""),
                target_label=target_label,
            )

        ok = self._real_input_result_matches_backend_contract(
            result,
            window=window,
        )
        if not ok:
            if not scoped_mouse_hold and (action != "mouse_down" or not issued
                                          or release_evidence.get("down_accepted") is False):
                self._rollback_ownership(action, key=key, button=button)
            _emit_hud_feedback(False)
            return self._result(
                action=action,
                ok=False,
                reason=result.error or "SUPERVISED_DESKTOP_IO_DISPATCH_FAILED",
                input_result=result,
                metadata=metadata,
            )

        if action == "key_up":
            self.ownership.key_up(self.owner, key, reason="key_up_dispatched")
            self.held_key_output_transports.pop(key, None)
        elif action == "mouse_up":
            self.ownership.mouse_up(self.owner, button, reason="mouse_up_dispatched")
            self.held_mouse_output_transports.pop(button, None)
        elif action not in STATEFUL_DOWN_ACTIONS:
            if not self.ownership.held_keys and not self.ownership.held_mouse_buttons:
                self.ownership.release_owner(self.owner, "atomic_dispatch_terminal")
        _emit_hud_feedback(True)
        return self._result(action=action, ok=True, reason="supervised_desktop_io_dispatch_succeeded", input_result=result, metadata=metadata)

    def _release_request(
        self,
        *,
        action: str,
        key: str = "",
        button: str = "left",
        reason: str,
        transport_id: str = "",
    ) -> bool:
        """Issue one terminal release through the original explicit transport."""

        if transport_id:
            self._activate_output_transport(transport_id)
        backend = self.backend_id if self.real_input else "dry_run"
        window = _window_snapshot(self.resolved_window)
        request = InputRequest(
            action=action,
            backend=backend,
            key=key,
            button=button,
            x=None,
            y=None,
            coordinate_space="screen",
            hwnd=int(window.get("hwnd", 0) or 0) or None,
            window_title=str(window.get("title", "") or ""),
            metadata={
                "supervised_desktop_io_terminal_release": True,
                **({"execution_scope_release": True} if self.desktop_scope_geometry is not None else {}),
                "release_reason": reason,
                "real_input_confirmed": bool(self.real_input),
                "requires_foreground": bool(self.requires_foreground),
                "foreground_policy": self.foreground_policy,
                "require_foreground_activation": bool(self.requires_foreground_activation),
                "output_transport_id": self.output_transport_id,
                "output_transport_settings": dict(self.output_transport.get("settings", {}) or {}),
                "bound_window": window,
            },
        )
        receipt: dict[str, Any] = {
            "action": action,
            "key": key,
            "button": button,
            "reason": reason,
            "backend": backend,
            "output_transport_id": self.output_transport_id,
            "real_input": bool(self.real_input),
            "confirmed": False,
            "error": "",
            "input_result": {},
        }
        try:
            result = self._normalize_result(self.input_service.execute(request))
            confirmed = self._real_input_result_matches_backend_contract(
                result,
                window=window,
            )
            receipt["confirmed"] = confirmed
            receipt["error"] = str(result.error or "")
            receipt["input_result"] = result.to_dict()
        except Exception as exc:
            receipt["error"] = f"{type(exc).__name__}: {exc}"
            confirmed = False
        self.terminal_release_attempts.append(receipt)
        return bool(confirmed)

    def release_held_mouse_button(self, button: str, reason: str) -> dict[str, Any]:
        """Release an owned button at the current pointer through its original transport."""
        if button not in self._held_mouse_buttons():
            return {"confirmed": True, "error": "", "input_result": {}}
        transport_id = self.held_mouse_output_transports.get(button, "")
        if not transport_id and len(self.output_transport_bindings) == 1:
            transport_id = next(iter(self.output_transport_bindings))
        if not transport_id:
            self.terminal_release_attempts.append({
                "action": "mouse_up", "key": "", "button": button, "reason": reason,
                "backend": "", "output_transport_id": "", "real_input": bool(self.real_input),
                "confirmed": False, "error": "STATEFUL_OUTPUT_TRANSPORT_AFFINITY_MISSING",
                "input_result": {},
            })
        elif self._release_request(action="mouse_up", button=button, reason=reason, transport_id=transport_id):
            ownership = self.ownership_for_transport(transport_id)
            ownership.mouse_up(self.owner, button, reason=reason)
            self.held_mouse_output_transports.pop(button, None)
            if not ownership.held_keys and not ownership.held_mouse_buttons:
                ownership.release_owner(self.owner, reason)
        return self.terminal_release_attempts[-1]

    def release_all(self, reason: str = "terminal_release") -> bool:
        held_keys = self._held_keys()
        held_buttons = self._held_mouse_buttons()
        ok = True
        sole_transport_id = (
            next(iter(self.output_transport_bindings))
            if len(self.output_transport_bindings) == 1
            else ""
        )

        for key in held_keys:
            transport_id = self.held_key_output_transports.get(key, sole_transport_id)
            if not transport_id:
                self.terminal_release_attempts.append(
                    {
                        "action": "key_up",
                        "key": key,
                        "button": "",
                        "reason": reason,
                        "backend": "",
                        "output_transport_id": "",
                        "real_input": bool(self.real_input),
                        "confirmed": False,
                        "error": "STATEFUL_OUTPUT_TRANSPORT_AFFINITY_MISSING",
                        "input_result": {},
                    }
                )
                ok = False
                continue
            confirmed = self._release_request(
                action="key_up",
                key=key,
                reason=reason,
                transport_id=transport_id,
            )
            ok = confirmed and ok
            if confirmed:
                ownership = self.ownership_for_transport(transport_id)
                ownership.key_up(self.owner, key, reason=reason)
                self.held_key_output_transports.pop(key, None)

        for button in held_buttons:
            ok = self.release_held_mouse_button(button, reason)["confirmed"] and ok

        for ownership in self._all_ownerships():
            if not ownership.held_keys and not ownership.held_mouse_buttons:
                ownership.release_owner(self.owner, reason)

        self.terminal_input_release_confirmed = bool(
            ok and self._input_clean() and not self.input_release_unconfirmed
        )
        return self.terminal_input_release_confirmed

    def retry_terminal_release(self) -> dict[str, Any]:
        """Release residual holds via their original transport and any fixed window."""
        if any(ledger.current_owner not in (None, self.owner) for ledger in self._all_ownerships()):
            return {"input_clean": False, "reason": "RECOVERY_INPUT_OWNER_MISMATCH"}
        # Scoped foreground transports release physical HID holds without a fixed HWND.
        if self.desktop_scope_geometry is None:
            window = _window_snapshot(self.resolved_window)
            try:
                current = self._current_bound_window()
                if self.window_binding is not None:
                    current = resolve_window_target(
                        self.input_window_service, self.window_binding.to_compiled_dict()
                    )
            except (SupervisedDesktopIOError, ValueError) as exc:
                return {"input_clean": False, "reason": str(exc)}
            current_window = _window_snapshot(current)
            if not window.get("hwnd") or not window.get("process_id") or any(
                current_window.get(key) != window[key] for key in ("hwnd", "process_id")
            ):
                return {"input_clean": False, "reason": "RECOVERY_ORIGINAL_WINDOW_IDENTITY_MISMATCH"}

        first_attempt = len(self.terminal_release_attempts)
        confirmed = self.release_all("operator_safety_recovery")
        attempts = self.terminal_release_attempts[first_attempt:]
        return {
            "input_clean": confirmed and bool(attempts),
            "reason": next((row["error"] for row in attempts if not row["confirmed"]), ""),
            "release_attempts": attempts,
        }

    def close(self, reason: str = "supervised_desktop_io_product_run_complete") -> None:
        if self.closed:
            return
        self.terminal_input_release_confirmed = bool(self.release_all(reason))
        self.closed = True
        if not self.terminal_reason:
            self.terminal_reason = (
                "TERMINAL_RELEASED"
                if self.terminal_input_release_confirmed
                else "TERMINAL_RELEASE_UNCONFIRMED"
            )

    def _live_control_diagnostics_state(self) -> dict[str, Any]:
        return {
            "schema_version": BOUNDED_STAGE_TELEMETRY_SCHEMA,
            "contract": "live_control_stage_external_diagnostics_product_essential_state_v0_1",
            "detail_level": "essential",
            "diagnostics_only": True,
            "behavior_authority": False,
            "product_semantics_unchanged": True,
            "enabled": self.live_control_diagnostics_observer is not None,
            "external_observer_registered": self.live_control_diagnostics_observer is not None,
            "external_observer_emit_count": int(self.live_control_diagnostics_emit_count),
            "external_observer_dropped_count": int(self.live_control_diagnostics_dropped_count),
            "external_observer_failure_count": int(self.live_control_diagnostics_failure_count),
            "internal_stage_telemetry_enabled": False,
            "internal_raw_record_count": 0,
            "internal_percentile_updates": 0,
            "record_count": 0,
            "raw_record_count": 0,
            "raw_records": [],
            "metrics": {},
            "hot_path_diagnostic_clock_reads": 0 if self.live_control_diagnostics_observer is None else None,
            "instrumentation_detached": True,
            "full_summary_location": "external_diagnostics_collector",
            "bounded": True,
        }

    def summary(self) -> dict[str, Any]:
        return {
            "schema": SUPERVISED_DESKTOP_IO_RUNTIME_SCHEMA,
            "last_hold_timing": dict(self.hold_timing),
            "contract": SUPERVISED_DESKTOP_IO_CONTRACT,
            "resource_id": self.resource_id,
            "policy": self.policy.to_dict(),
            "output_transport_id": self.primary_output_transport_id,
            "output_transport": dict(
                self.output_transport_bindings.get(self.primary_output_transport_id, {})
            ),
            "output_transport_count": len(self.output_transport_bindings),
            "output_transport_bindings": [
                dict(self.output_transport_bindings[key])
                for key in sorted(self.output_transport_bindings)
            ],
            "per_consumer_output_transport_routing": True,
            "automatic_backend_selection": False,
            "silent_fallback": False,
            "stateful_transport_affinity": {
                "held_keys": dict(self.held_key_output_transports),
                "held_mouse_buttons": dict(self.held_mouse_output_transports),
            },
            "authorization": self.authorization.to_dict() if self.authorization else {},
            "run_id": self.run_id,
            "real_input": self.real_input,
            "session_live_permission_granted": bool(
                (self.authorization is not None and self.authorization.operator_confirmed)
                or not self.real_input
            ),
            "repeated_operator_confirmation_required": False,
            "legacy_supervision_annotations_authoritative": False,
            "emergency_stop_signal_available": self.emergency_stop_requested is not None,
            "human_takeover_signal_available": self.human_takeover_requested is not None,
            "action_count": self.action_count,
            "action_budget": self.policy.max_actions,
            "max_total_duration_ms": self.policy.max_total_duration_ms,
            "max_actions_per_second": self.policy.max_actions_per_second,
            "max_action_burst": self.policy.max_action_burst,
            "rate_tokens_remaining": round(self.rate_tokens, 6),
            "rate_limit_rejections": self.rate_limit_rejections,
            "rate_limit_cancelled_before_issue_count": self.rate_limit_cancelled_before_issue_count,
            "last_rate_limit_retry_after_ms": self.last_rate_limit_retry_after_ms,
            "last_rate_limit_backpressure": dict(self.last_rate_limit_backpressure),
            "rate_limit_backpressure_contract": SUPERVISED_DESKTOP_IO_RATE_LIMIT_BACKPRESSURE_CONTRACT,
            "dispatch_final_admission": {
                "contract": OUTPUT_DISPATCH_FINAL_ADMISSION_CONTRACT,
                "count": self.dispatch_final_admission_count,
                "success_count": self.dispatch_final_admission_success_count,
                "cancelled_before_issue_count": self.dispatch_final_admission_cancelled_count,
                "failure_count": self.dispatch_final_admission_failure_count,
                "last_result": dict(self.last_dispatch_final_admission),
                "latest_scene_peek_available": self.latest_scene_state_peek is not None,
                "fresh_scene_awaiter_available": self.fresh_scene_state_awaiter is not None,
                "blocking_priority_revalidation_wait_enabled": False,
                "normal_path_second_frame_wait": False,
                "priority_revalidation_wait_count": self.priority_revalidation_wait_count,
                "priority_revalidation_wait_success_count": self.priority_revalidation_wait_success_count,
                "priority_revalidation_wait_timeout_count": self.priority_revalidation_wait_timeout_count,
                "priority_revalidation_wait_failure_count": self.priority_revalidation_wait_failure_count,
                "last_priority_revalidation_wait": dict(self.last_priority_revalidation_wait),
                "required_implies_checked_or_cancelled": True,
                "second_runner": False,
                "captures_frame": False,
            },
            "deadline_ms": self.deadline_ms,
            "input_clean": self._input_clean(),
            "terminal_input_release_confirmed": bool(self.terminal_input_release_confirmed),
            "terminal_release_attempts": list(self.terminal_release_attempts),
            "held_keys": self._held_keys(),
            "held_mouse_buttons": self._held_mouse_buttons(),
            "input_ownership_trace": [
                event
                for ownership in self._all_ownerships()
                for event in ownership.trace_dicts()
            ],
            "input_ownership_trace_retention": {
                "ownership_count": len(self._all_ownerships()),
                "items": [
                    ownership.trace_retention()
                    for ownership in self._all_ownerships()
                ],
            },
            "receipt_count": len(self.receipts),
            "receipt_lifetime_count": int(self.receipt_lifetime_count),
            "receipt_dropped_count": int(self.receipt_dropped_count),
            "receipt_retention_capacity": max(32, int(self.receipt_capacity or SUPERVISED_DESKTOP_RECEIPT_RETENTION_CAPACITY)),
            "receipt_retention_bounded": True,
            "receipts": list(self.receipts),
            "live_control_stage_timing": self._live_control_diagnostics_state(),
            "resolved_window": _window_snapshot(self.resolved_window),
            "product_window_target_role": self.product_window_target_role,
            "product_window_target_lease": (
                self.product_window_target_lease.to_dict()
                if self.product_window_target_lease is not None
                else {}
            ),
            "product_window_target_authority_consumed": bool(
                self.product_window_target_lease is not None
            ),
            "terminal_reason": self.terminal_reason,
            "closed": self.closed,
            "cancel_admitted": True,
            "emergency_stop_admitted": True,
            "human_takeover_admitted": True,
            "second_runner": False,
            "qt_orchestration": False,
            "probe_executor_used": False,
        }


def _explicit_policy_window_binding(plan: Any, policy: SupervisedDesktopIOPolicy) -> WindowBindingResource:
    window_ids = [
        resource.id for resource in plan.resources
        if resource.resource_type == WINDOW_BINDING_RESOURCE_TYPE
        and str(resource.value.get("binding_id", "") or "") == policy.window_binding_id
    ]
    if len(window_ids) != 1:
        raise SupervisedDesktopIOError("SUPERVISED_DESKTOP_IO_WINDOW_BINDING_REQUIRED_OR_AMBIGUOUS")
    resource = _runtime_resource(plan, window_ids[0], WINDOW_BINDING_RESOURCE_TYPE, label="WINDOW_BINDING")
    try:
        binding = WindowBindingResource.from_blueprint_resource(resource)
    except Exception as exc:
        raise SupervisedDesktopIOError(f"SUPERVISED_DESKTOP_IO_WINDOW_BINDING_INVALID:{exc}") from exc
    if binding.binding_id != policy.window_binding_id:
        raise SupervisedDesktopIOError("SUPERVISED_DESKTOP_IO_WINDOW_BINDING_MISMATCH")
    return binding


def _transport_requires_exact_window(spec: Mapping[str, Any]) -> bool:
    return spec.get("actuation_target_scope") == "exact_window" or spec.get("actuation_authority_class") == "targeted_os"


def supervised_input_target_reference(plan: Any, input_service: InputService) -> tuple[WindowBindingResource | None, str]:
    """Read the policy/transport target reference without materializing input."""
    policy_ids = _bound_resource_ids(plan, "supervised_desktop_io_policy")
    if not policy_ids:
        raise SupervisedDesktopIOError("SUPERVISED_DESKTOP_IO_POLICY_REQUIRED")
    _, policy, _ = _resolve_effective_supervised_policy(plan, policy_ids)
    if policy.window_binding_id:
        return _explicit_policy_window_binding(plan, policy), ""
    _, transports, _ = _compiled_output_transport_bindings(plan, _input_nodes(plan))
    specs = [input_service.backend_spec(transport.backend_id) for transport in transports.values()]
    if any(not spec for spec in specs):
        raise SupervisedDesktopIOError("SUPERVISED_DESKTOP_IO_BACKEND_NOT_REGISTERED")
    return None, SUPERVISED_DESKTOP_TARGET_ROLE if any(map(_transport_requires_exact_window, specs)) else ""


def materialize_supervised_desktop_io_product(
    plan: Any,
    *,
    run_id: str,
    real_requested: bool,
    input_service: Any | None = None,
    input_window_service: Any | None = None,
    window_target_lease_provider: Callable[[str], ResolvedRuntimeWindowLease] | None = None,
    window_target_lease_validator: Callable[[ResolvedRuntimeWindowLease], Any] | None = None,
    authorization: Any | None = None,
    now_ms: Callable[[], int] | None = None,
    latest_scene_state_peek: Callable[[], Mapping[str, Any] | None] | None = None,
    fresh_scene_state_awaiter: Callable[..., Any] | None = None,
    cancel_requested: Callable[[], bool] | None = None,
    emergency_stop_requested: Callable[[], bool] | None = None,
    human_takeover_requested: Callable[[], bool] | None = None,
    live_control_diagnostics_observer: Callable[[Mapping[str, Any]], Any] | None = None,
    input_ownership: InputOwnership | None = None,
    input_ownership_resolver: Callable[[str, str, bool], InputOwnership] | None = None,
    desktop_scope_geometry: Callable[[], Mapping[str, Any]] | None = None,
    strategy_utility_projector: Callable[..., Any] | None = None,
) -> SupervisedDesktopInputRuntime | None:
    nodes = _input_nodes(plan)
    policy_ids = _bound_resource_ids(plan, "supervised_desktop_io_policy")
    if not policy_ids:
        if (
            real_requested
            and bool(dict(getattr(plan, "settings", {}) or {}).get("supervised_broad_desktop", False))
            and nodes
        ):
            raise SupervisedDesktopIOError("SUPERVISED_DESKTOP_IO_POLICY_REQUIRED")
        return None
    missing_policy = [
        str(getattr(node, "id", "") or "")
        for node in nodes
        if not dict(getattr(node, "input_bindings", {}) or {}).get(
            "supervised_desktop_io_policy"
        )
    ]
    if missing_policy:
        raise SupervisedDesktopIOError(
            "SUPERVISED_DESKTOP_IO_POLICY_NOT_BOUND:" + ",".join(missing_policy)
        )

    resource_id, policy, _policy_authority = _resolve_effective_supervised_policy(
        plan,
        policy_ids,
    )

    _by_node, transports, actions_by_transport = _compiled_output_transport_bindings(
        plan, nodes
    )
    if not transports:
        raise SupervisedDesktopIOError(
            "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_REQUIRED"
        )

    effective_input_service = input_service or InputService()
    backend_specs: dict[str, dict[str, Any]] = {}
    exact_window_required = False
    for transport_id, transport in transports.items():
        getter = getattr(effective_input_service, "backend_spec", None)
        spec = getter(transport.backend_id) if callable(getter) else None
        if not isinstance(spec, Mapping) or not spec:
            raise SupervisedDesktopIOError(
                f"SUPERVISED_DESKTOP_IO_BACKEND_NOT_REGISTERED:{transport.backend_id}"
            )
        backend_specs[transport_id] = dict(spec)
        exact_window_required = exact_window_required or _transport_requires_exact_window(spec)

    scope = dict(getattr(plan, "settings", {}) or {}).get("execution_scope", "WINDOW")
    scoped_live = scope != "WINDOW" and real_requested
    if scoped_live:
        if desktop_scope_geometry is None:
            raise SupervisedDesktopIOError("EXECUTION_SCOPE_CAPTURE_REQUIRED")
        geometry = desktop_scope_geometry()
        if scope == "DISPLAY" and input_window_service is None:
            from automation_studio.services.window_service import WindowService
            input_window_service = WindowService()
        expected_capture = "monitor" if scope == "DISPLAY" else "virtual_desktop"
        if (policy.capture_scope != expected_capture or policy.window_binding_id
                or (scope == "DISPLAY" and policy.monitor_index != geometry["monitor_index"])):
            raise SupervisedDesktopIOError("EXECUTION_SCOPE_INPUT_POLICY_MISMATCH")
        if any(backend_specs[transport_id].get("actuation_target_scope") != "foreground_desktop"
               and not (transport.backend_id == EXTERNAL_NATIVE_CAPABILITY_BACKEND
                        and actions_by_transport[transport_id] == {EXTERNAL_NATIVE_INVOKE_ACTION})
               for transport_id, transport in transports.items()):
            raise SupervisedDesktopIOError("EXECUTION_SCOPE_OUTPUT_TRANSPORT_MISMATCH")

    window_binding: WindowBindingResource | None = None
    resolved_window = None
    product_window_target_role = ""
    product_window_target_lease: ResolvedRuntimeWindowLease | None = None
    if policy.window_binding_id:
        window_binding = _explicit_policy_window_binding(plan, policy)
        if input_window_service is None:
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_WINDOW_SERVICE_REQUIRED"
            )
        resolved_window = resolve_window_target(
            input_window_service, window_binding.to_compiled_dict()
        )
    elif exact_window_required:
        if (
            window_target_lease_provider is None
            or window_target_lease_validator is None
        ):
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_PRODUCT_TARGET_AUTHORITY_REQUIRED"
            )
        product_window_target_role = SUPERVISED_DESKTOP_TARGET_ROLE
        try:
            product_window_target_lease = window_target_lease_provider(
                product_window_target_role
            )
        except ProductWindowTargetError as exc:
            raise SupervisedDesktopIOError(
                f"SUPERVISED_DESKTOP_IO_PRODUCT_TARGET_RESOLUTION_FAILED:{exc.code}:{exc.detail}"
            ) from exc
        except Exception as exc:
            raise SupervisedDesktopIOError(
                f"SUPERVISED_DESKTOP_IO_PRODUCT_TARGET_RESOLUTION_FAILED:{type(exc).__name__}:{exc}"
            ) from exc
        if not isinstance(product_window_target_lease, ResolvedRuntimeWindowLease):
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_PRODUCT_TARGET_LEASE_REQUIRED"
            )
        try:
            resolved_window = window_target_lease_validator(
                product_window_target_lease
            )
        except ProductWindowTargetError as exc:
            raise SupervisedDesktopIOError(
                f"SUPERVISED_DESKTOP_IO_PRODUCT_TARGET_LEASE_INVALID:{exc.code}:{exc.detail}"
            ) from exc
        except Exception as exc:
            raise SupervisedDesktopIOError(
                f"SUPERVISED_DESKTOP_IO_PRODUCT_TARGET_LEASE_INVALID:{type(exc).__name__}:{exc}"
            ) from exc

    exact_target_present = bool(
        window_binding is not None or product_window_target_lease is not None
    )
    for transport_id, transport in transports.items():
        assigned_actions = tuple(sorted(actions_by_transport.get(transport_id, set())))
        try:
            preflight_output_transport(
                transport,
                input_service=effective_input_service,
                actions=assigned_actions,
                real_requested=bool(real_requested),
                window_binding_present=exact_target_present,
            )
        except Exception as exc:
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_PREFLIGHT_FAILED",
                (
                    f"transport={transport.transport_id} backend={transport.backend_id} "
                    f"actions={list(assigned_actions)} error={exc}"
                ),
                diagnostics={
                    "kind": "per_consumer_output_transport_preflight",
                    "transport_id": transport.transport_id,
                    "backend_id": transport.backend_id,
                    "assigned_actions": list(assigned_actions),
                },
            ) from exc

    auth: SupervisedDesktopIOAuthorization | None = None
    clock = now_ms or (lambda: int(time.time() * 1000))
    if real_requested:
        if authorization is None:
            raise SupervisedDesktopIOError(
                "SUPERVISED_DESKTOP_IO_AUTHORIZATION_REQUIRED"
            )
        try:
            auth = SupervisedDesktopIOAuthorization.from_value(authorization)
            auth.validate_for(policy, run_id=run_id, now_ms=int(clock()))
        except Exception as exc:
            raise SupervisedDesktopIOError(
                f"SUPERVISED_DESKTOP_IO_AUTHORIZATION_INVALID:{exc}"
            ) from exc

    fallback_ownership = input_ownership or InputOwnership()
    ownerships: dict[str, InputOwnership] = {}
    for transport_id, transport in transports.items():
        target_identity = str(
            policy.window_binding_id
            or (
                product_window_target_lease.profile_id
                if product_window_target_lease is not None
                else ""
            )
            or transport.transport_id
            or resource_id
        )
        if transport.backend_id == EXTERNAL_NATIVE_CAPABILITY_BACKEND:
            provider_id = str(
                transport.settings.get("provider_id", "") or ""
            ).strip()
            capability_id = str(
                transport.settings.get("capability_id", "") or ""
            ).strip()
            if not provider_id or not capability_id:
                raise SupervisedDesktopIOError(
                    "SUPERVISED_DESKTOP_IO_EXTERNAL_CAPABILITY_IDENTITY_REQUIRED"
                )
            target_identity = f"{provider_id}::{capability_id}"
        ownerships[transport_id] = (
            input_ownership_resolver(
                transport.backend_id, target_identity, bool(real_requested)
            )
            if input_ownership_resolver is not None
            else fallback_ownership
        )

    primary_transport = next(iter(transports.values()))
    return SupervisedDesktopInputRuntime(
        resource_id=resource_id,
        policy=policy,
        authorization=auth,
        run_id=str(run_id or ""),
        real_input=bool(real_requested),
        input_service=effective_input_service,
        backend_id=primary_transport.backend_id,
        owner=f"supervised_desktop_io:{run_id}:{resource_id}",
        now_ms=clock,
        output_transport_id=primary_transport.transport_id,
        output_transport=primary_transport.to_compiled_dict(),
        output_transport_bindings={
            transport_id: transport.to_compiled_dict()
            for transport_id, transport in transports.items()
        },
        output_transport_ownerships=ownerships,
        primary_output_transport_id=primary_transport.transport_id,
        latest_scene_state_peek=latest_scene_state_peek,
        fresh_scene_state_awaiter=fresh_scene_state_awaiter,
        strategy_utility_projector=strategy_utility_projector,
        resolved_window=resolved_window,
        window_binding=window_binding,
        input_window_service=input_window_service,
        product_window_target_role=product_window_target_role,
        product_window_target_lease=product_window_target_lease,
        product_window_target_lease_validator=window_target_lease_validator,
        cancel_requested=cancel_requested,
        emergency_stop_requested=emergency_stop_requested,
        human_takeover_requested=human_takeover_requested,
        desktop_scope_geometry=desktop_scope_geometry if scoped_live else None,
        live_control_diagnostics_observer=live_control_diagnostics_observer,
        ownership=ownerships[primary_transport.transport_id],
    )


__all__ = [
    "MAX_SUPERVISED_ACTIONS",
    "MAX_SUPERVISED_DURATION_MS",
    "MAX_SUPERVISED_ACTIONS_PER_SECOND",
    "MAX_SUPERVISED_ACTION_BURST",
    "BROAD_DESKTOP_INPUT_ACTIONS",
    "EXTERNAL_NATIVE_INPUT_ACTIONS",
    "SUPERVISED_DESKTOP_ACTUATION_ACTIONS",
    "BROAD_DESKTOP_RUNTIME_OPS",
    "BROAD_DESKTOP_RUNTIME_OP_TO_ACTION",
    "MOUSE_TARGET_ACTIONS",
    "SUPPORTED_CAPTURE_SCOPES",
    "SUPERVISED_DESKTOP_IO_CONTRACT",
    "SUPERVISED_DESKTOP_IO_RATE_LIMIT_BACKPRESSURE_CONTRACT",
    "SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE",
    "SUPERVISED_DESKTOP_IO_POLICY_SCHEMA",
    "SUPERVISED_DESKTOP_IO_RUNTIME_SCHEMA",
    "SUPERVISED_DESKTOP_REAL_MODE",
    "SupervisedDesktopIOAuthorization",
    "SupervisedDesktopIOError",
    "SupervisedDesktopIOPolicy",
    "SupervisedDesktopInputRuntime",
    "materialize_supervised_desktop_io_product",
]
