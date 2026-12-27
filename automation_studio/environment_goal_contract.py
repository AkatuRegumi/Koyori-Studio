from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from typing import Any

ENVIRONMENT_GOAL_REQUEST_SCHEMA = "environment_goal_request_v0_1"
TARGET_DESCRIPTOR_SCHEMA = "target_descriptor_v0_1"

SUPPORTED_TARGET_KINDS = frozenset({"window", "resource", "application"})
REQUEST_SIDE_EFFECT_CLASSES = frozenset(
    {
        "OBSERVE",
        "OPEN_RESOURCE",
        "LAUNCH_APPLICATION",
        "FOCUS_WINDOW",
        "SEND_INPUT",
        "EDIT_RESOURCE",
        "MOVE_RESOURCE",
        "DELETE_RESOURCE",
        "EXECUTE_SCRIPT",
        "INSTALL_SOFTWARE",
        "NETWORK_UPLOAD",
    }
)

ENVIRONMENT_GOAL_REQUEST_ALLOWED_KEYS = frozenset(
    {
        "schema",
        "goal_id",
        "intent",
        "requested_state",
        "target",
        "side_effect_policy",
        "preferred_strategies",
        "constraints",
        "metadata",
    }
)
TARGET_DESCRIPTOR_ALLOWED_KEYS = frozenset(
    {
        "schema",
        "kind",
        "binding_key",
        "resource_key",
        "application_id",
        "process_name",
        "title_contains",
        "expected_identity",
        "metadata",
    }
)
TARGET_DESCRIPTOR_IDENTITY_KEYS = (
    "binding_key",
    "resource_key",
    "application_id",
    "process_name",
    "title_contains",
    "expected_identity",
)

# These keys are the only runtime semantic constraints currently admitted by the
# existing EnvironmentGoalRequest v0_1 contract. Adapter linkage/provenance keys
# are also typed below, but they are intentionally excluded from semantic goal
# identity so wording/provider noise cannot fragment Strategy Memory.
SEMANTIC_CONSTRAINT_KEYS = frozenset(
    {
        "operator_presence_required",
        "environment_identity",
        "exact_application_allowlist_required",
        "no_arbitrary_shell",
        "risk_preference",
        "deadline_ms",
        "time_budget_ms",
    }
)
ADAPTER_LINKAGE_CONSTRAINT_KEYS = frozenset(
    {
        "adapter_profile_id",
        "adapter_receipt_id",
        "source_locale",
        "adapter_mode",
        "candidate_sha256",
        "provider_id",
        "model_id",
        "provider_request_id",
        "provider_request_sha256",
        "provider_response_sha256",
        "provider_finish_reason",
        "schema_constrained",
    }
)
ENVIRONMENT_GOAL_CONSTRAINT_ALLOWED_KEYS = (
    SEMANTIC_CONSTRAINT_KEYS | ADAPTER_LINKAGE_CONSTRAINT_KEYS
)
SUPPORTED_RISK_PREFERENCES = frozenset(
    {"", "unspecified", "conservative", "balanced", "aggressive"}
)
SUPPORTED_ADAPTER_MODES = frozenset(
    {"", "deterministic_phrase_map", "schema_constrained_llm"}
)

FORBIDDEN_REQUEST_KEYS = frozenset(
    {
        "shell",
        "command",
        "cmd",
        "powershell",
        "python",
        "script",
        "code",
        "argv",
        "executable_args",
        "tool_call",
        "tool_calls",
        "provider_call",
        "input_backend",
        "mouse",
        "keyboard",
    }
)


class EnvironmentGoalContractError(ValueError):
    pass


class FrozenJsonList(list):
    """JSON-compatible immutable list used only for admitted runtime facts."""

    def __init__(self, values: list[Any]) -> None:
        list.__init__(self, (_freeze_json(item) for item in values))

    def _immutable(self, *args: Any, **kwargs: Any) -> None:
        raise TypeError("immutable EnvironmentGoalRequest snapshot")

    __setitem__ = _immutable
    __delitem__ = _immutable
    append = _immutable
    clear = _immutable
    extend = _immutable
    insert = _immutable
    pop = _immutable
    remove = _immutable
    reverse = _immutable
    sort = _immutable
    __iadd__ = _immutable
    __imul__ = _immutable

    def __deepcopy__(self, memo: dict[int, Any]) -> "FrozenJsonList":
        return self


class FrozenJsonDict(dict):
    """JSON-compatible immutable dict used for admitted typed goal facts."""

    def __init__(self, values: dict[str, Any]) -> None:
        dict.__init__(self, ((key, _freeze_json(value)) for key, value in values.items()))

    def _immutable(self, *args: Any, **kwargs: Any) -> None:
        raise TypeError("immutable EnvironmentGoalRequest snapshot")

    __setitem__ = _immutable
    __delitem__ = _immutable
    clear = _immutable
    pop = _immutable
    popitem = _immutable
    setdefault = _immutable
    update = _immutable
    __ior__ = _immutable

    def __deepcopy__(self, memo: dict[int, Any]) -> "FrozenJsonDict":
        return self


def _freeze_json(value: Any) -> Any:
    if isinstance(value, FrozenJsonDict) or isinstance(value, FrozenJsonList):
        return value
    if isinstance(value, dict):
        return FrozenJsonDict(value)
    if isinstance(value, list):
        return FrozenJsonList(value)
    return value


def thaw_json(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): thaw_json(child) for key, child in value.items()}
    if isinstance(value, list):
        return [thaw_json(child) for child in value]
    return deepcopy(value)


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_payload(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _stable_id(prefix: str, value: Any, *, length: int = 24) -> str:
    return f"{prefix}.{_sha256_text(_canonical_payload(value))[:length]}"


def _find_forbidden_key(value: Any, *, path: str = "") -> str:
    if isinstance(value, dict):
        for key, child in value.items():
            token = _stable_text(key).casefold()
            child_path = f"{path}.{key}" if path else str(key)
            if token in FORBIDDEN_REQUEST_KEYS:
                return child_path
            nested = _find_forbidden_key(child, path=child_path)
            if nested:
                return nested
    elif isinstance(value, list):
        for index, child in enumerate(value):
            nested = _find_forbidden_key(child, path=f"{path}[{index}]")
            if nested:
                return nested
    return ""


def _strict_additional_fields(value: dict[str, Any], allowed: frozenset[str], code: str) -> None:
    additional = sorted(str(key) for key in set(value) - allowed)
    if additional:
        raise EnvironmentGoalContractError(f"{code}: {','.join(additional)}")


def _strict_string_list(value: Any, *, code: str) -> list[str]:
    if not isinstance(value, list):
        raise EnvironmentGoalContractError(code)
    result: list[str] = []
    seen: set[str] = set()
    for raw in value:
        if not isinstance(raw, str):
            raise EnvironmentGoalContractError(code)
        token = _stable_text(raw)
        if not token:
            raise EnvironmentGoalContractError(code)
        if token not in seen:
            seen.add(token)
            result.append(token)
    return result


def normalize_target_descriptor(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise EnvironmentGoalContractError("TARGET_DESCRIPTOR_REQUIRED")
    _strict_additional_fields(value, TARGET_DESCRIPTOR_ALLOWED_KEYS, "TARGET_DESCRIPTOR_ADDITIONAL_FIELD")
    forbidden = _find_forbidden_key(value)
    if forbidden:
        raise EnvironmentGoalContractError(f"ARBITRARY_SHELL_FIELD_FORBIDDEN: {forbidden}")
    schema = _stable_text(value.get("schema", TARGET_DESCRIPTOR_SCHEMA))
    if schema != TARGET_DESCRIPTOR_SCHEMA:
        raise EnvironmentGoalContractError(
            f"TARGET_DESCRIPTOR_SCHEMA_UNSUPPORTED: {schema or '<empty>'}"
        )
    kind = _stable_text(value.get("kind"))
    if kind not in SUPPORTED_TARGET_KINDS:
        raise EnvironmentGoalContractError(
            f"TARGET_DESCRIPTOR_KIND_UNSUPPORTED: {kind or '<empty>'}"
        )
    metadata = value.get("metadata", {})
    if not isinstance(metadata, dict):
        raise EnvironmentGoalContractError("TARGET_DESCRIPTOR_METADATA_INVALID")
    descriptor = {
        "schema": TARGET_DESCRIPTOR_SCHEMA,
        "kind": kind,
        "binding_key": _stable_text(value.get("binding_key")),
        "resource_key": _stable_text(value.get("resource_key")),
        "application_id": _stable_text(value.get("application_id")),
        "process_name": _stable_text(value.get("process_name")),
        "title_contains": _stable_text(value.get("title_contains")),
        "expected_identity": _stable_text(value.get("expected_identity")),
        "metadata": deepcopy(metadata),
    }
    if not any(descriptor[key] for key in TARGET_DESCRIPTOR_IDENTITY_KEYS):
        raise EnvironmentGoalContractError("TARGET_DESCRIPTOR_IDENTITY_EMPTY")
    return descriptor


def normalize_environment_goal_constraints(value: Any) -> dict[str, Any]:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise EnvironmentGoalContractError("ENVIRONMENT_GOAL_CONSTRAINTS_INVALID")
    _strict_additional_fields(
        value,
        ENVIRONMENT_GOAL_CONSTRAINT_ALLOWED_KEYS,
        "ENVIRONMENT_GOAL_CONSTRAINT_ADDITIONAL_FIELD",
    )
    forbidden = _find_forbidden_key(value)
    if forbidden:
        raise EnvironmentGoalContractError(f"ARBITRARY_SHELL_FIELD_FORBIDDEN: {forbidden}")

    normalized: dict[str, Any] = {}
    bool_keys = (
        "operator_presence_required",
        "exact_application_allowlist_required",
        "no_arbitrary_shell",
        "schema_constrained",
    )
    for key in bool_keys:
        if key in value:
            if not isinstance(value[key], bool):
                raise EnvironmentGoalContractError(
                    f"ENVIRONMENT_GOAL_CONSTRAINT_TYPE_INVALID: {key}"
                )
            normalized[key] = bool(value[key])

    string_keys = (
        "environment_identity",
        "adapter_profile_id",
        "adapter_receipt_id",
        "source_locale",
        "adapter_mode",
        "candidate_sha256",
        "provider_id",
        "model_id",
        "provider_request_id",
        "provider_request_sha256",
        "provider_response_sha256",
        "provider_finish_reason",
    )
    for key in string_keys:
        if key in value:
            if not isinstance(value[key], str):
                raise EnvironmentGoalContractError(
                    f"ENVIRONMENT_GOAL_CONSTRAINT_TYPE_INVALID: {key}"
                )
            normalized[key] = _stable_text(value[key])

    if "adapter_mode" in normalized and normalized["adapter_mode"] not in SUPPORTED_ADAPTER_MODES:
        raise EnvironmentGoalContractError(
            f"ENVIRONMENT_GOAL_ADAPTER_MODE_UNSUPPORTED: {normalized['adapter_mode']}"
        )

    if "risk_preference" in value:
        if not isinstance(value["risk_preference"], str):
            raise EnvironmentGoalContractError(
                "ENVIRONMENT_GOAL_CONSTRAINT_TYPE_INVALID: risk_preference"
            )
        risk = _stable_text(value["risk_preference"]).casefold()
        if risk not in SUPPORTED_RISK_PREFERENCES:
            raise EnvironmentGoalContractError(
                f"ENVIRONMENT_GOAL_RISK_PREFERENCE_UNSUPPORTED: {risk or '<empty>'}"
            )
        normalized["risk_preference"] = risk

    for key in ("deadline_ms", "time_budget_ms"):
        if key in value:
            raw = value[key]
            if isinstance(raw, bool) or not isinstance(raw, int):
                raise EnvironmentGoalContractError(
                    f"ENVIRONMENT_GOAL_CONSTRAINT_TYPE_INVALID: {key}"
                )
            if raw < 1 or raw > 86_400_000:
                raise EnvironmentGoalContractError(
                    f"ENVIRONMENT_GOAL_CONSTRAINT_RANGE_INVALID: {key}"
                )
            normalized[key] = int(raw)

    return normalized


def semantic_environment_goal_payload(value: Any) -> dict[str, Any]:
    request = normalize_environment_goal_request(value, require_goal_id=False)
    target = dict(request["target"])
    constraints = dict(request.get("constraints", {}) or {})
    semantic_constraints = {
        key: deepcopy(constraints[key])
        for key in sorted(SEMANTIC_CONSTRAINT_KEYS)
        if key in constraints
    }
    return {
        "schema": ENVIRONMENT_GOAL_REQUEST_SCHEMA,
        "intent": request.get("intent", ""),
        "requested_state": request.get("requested_state", ""),
        "target": {
            "schema": target.get("schema", TARGET_DESCRIPTOR_SCHEMA),
            "kind": target.get("kind", ""),
            **{key: target.get(key, "") for key in TARGET_DESCRIPTOR_IDENTITY_KEYS},
        },
        "side_effect_policy": request.get("side_effect_policy", ""),
        "constraints": semantic_constraints,
    }


def semantic_goal_id(value: Any) -> str:
    return _stable_id("goal.nl", semantic_environment_goal_payload(value), length=20)


def semantic_goal_sha256(value: Any) -> str:
    return _sha256_text(_canonical_payload(semantic_environment_goal_payload(value)))


def normalize_environment_goal_request(
    value: Any,
    *,
    require_goal_id: bool = True,
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise EnvironmentGoalContractError("ENVIRONMENT_GOAL_REQUEST_REQUIRED")
    _strict_additional_fields(
        value,
        ENVIRONMENT_GOAL_REQUEST_ALLOWED_KEYS,
        "ENVIRONMENT_GOAL_REQUEST_ADDITIONAL_FIELD",
    )
    forbidden = _find_forbidden_key(value)
    if forbidden:
        raise EnvironmentGoalContractError(f"ARBITRARY_SHELL_FIELD_FORBIDDEN: {forbidden}")
    schema = _stable_text(value.get("schema", ENVIRONMENT_GOAL_REQUEST_SCHEMA))
    if schema != ENVIRONMENT_GOAL_REQUEST_SCHEMA:
        raise EnvironmentGoalContractError(
            f"ENVIRONMENT_GOAL_REQUEST_SCHEMA_UNSUPPORTED: {schema or '<empty>'}"
        )
    goal_id = _stable_text(value.get("goal_id"))
    if require_goal_id and not goal_id:
        raise EnvironmentGoalContractError("ENVIRONMENT_GOAL_ID_EMPTY")
    intent = _stable_text(value.get("intent"))
    requested_state = _stable_text(value.get("requested_state"))
    side_effect_policy = _stable_text(value.get("side_effect_policy", "OBSERVE"))
    if side_effect_policy not in REQUEST_SIDE_EFFECT_CLASSES:
        raise EnvironmentGoalContractError(
            f"SIDE_EFFECT_POLICY_UNSUPPORTED: {side_effect_policy or '<empty>'}"
        )
    preferred = _strict_string_list(
        value.get("preferred_strategies", []),
        code="ENVIRONMENT_GOAL_PREFERRED_STRATEGIES_INVALID",
    )
    metadata = value.get("metadata", {})
    if not isinstance(metadata, dict):
        raise EnvironmentGoalContractError("ENVIRONMENT_GOAL_METADATA_INVALID")
    return {
        "schema": ENVIRONMENT_GOAL_REQUEST_SCHEMA,
        "goal_id": goal_id,
        "intent": intent,
        "requested_state": requested_state,
        "target": normalize_target_descriptor(value.get("target")),
        "side_effect_policy": side_effect_policy,
        "preferred_strategies": preferred,
        "constraints": normalize_environment_goal_constraints(value.get("constraints", {})),
        "metadata": deepcopy(metadata),
    }


def canonicalize_environment_goal_request(value: Any) -> dict[str, Any]:
    """Return a detached canonical v0_1 snapshot.

    The returned value contains only JSON-compatible primitives detached from the
    source object. Runtime owners may safely deepcopy it without preserving alias
    relationships to the adapter/provider payload.
    """

    return FrozenJsonDict(normalize_environment_goal_request(value, require_goal_id=True))


__all__ = [
    "ADAPTER_LINKAGE_CONSTRAINT_KEYS",
    "ENVIRONMENT_GOAL_CONSTRAINT_ALLOWED_KEYS",
    "ENVIRONMENT_GOAL_REQUEST_ALLOWED_KEYS",
    "ENVIRONMENT_GOAL_REQUEST_SCHEMA",
    "EnvironmentGoalContractError",
    "FORBIDDEN_REQUEST_KEYS",
    "FrozenJsonDict",
    "FrozenJsonList",
    "REQUEST_SIDE_EFFECT_CLASSES",
    "SEMANTIC_CONSTRAINT_KEYS",
    "SUPPORTED_RISK_PREFERENCES",
    "SUPPORTED_TARGET_KINDS",
    "TARGET_DESCRIPTOR_ALLOWED_KEYS",
    "TARGET_DESCRIPTOR_IDENTITY_KEYS",
    "TARGET_DESCRIPTOR_SCHEMA",
    "canonicalize_environment_goal_request",
    "normalize_environment_goal_constraints",
    "normalize_environment_goal_request",
    "normalize_target_descriptor",
    "semantic_environment_goal_payload",
    "semantic_goal_id",
    "semantic_goal_sha256",
    "thaw_json",
]
