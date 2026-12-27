from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import time
from typing import Any, Callable

from automation_studio.environment_goal_contract import (
    ENVIRONMENT_GOAL_REQUEST_SCHEMA,
    FORBIDDEN_REQUEST_KEYS,
    SUPPORTED_TARGET_KINDS,
    TARGET_DESCRIPTOR_SCHEMA,
    EnvironmentGoalContractError,
    normalize_environment_goal_request as _canonical_normalize_environment_goal_request,
    normalize_target_descriptor as _canonical_normalize_target_descriptor,
)

DESKTOP_OPERATOR_PROFILE_SCHEMA = "desktop_operator_profile_v0_1"
RESOLVED_TARGET_BINDING_SCHEMA = "resolved_target_binding_v0_1"
TARGET_READY_RECEIPT_SCHEMA = "target_ready_receipt_v0_1"
TARGET_UNAVAILABLE_SIGNAL_SCHEMA = "target_unavailable_signal_v0_1"
RECOVERY_REQUEST_SCHEMA = "recovery_request_v0_1"
RECOVERY_COMPLETED_RECEIPT_SCHEMA = "recovery_completed_receipt_v0_1"
TARGET_HEALTH_SNAPSHOT_SCHEMA = "target_health_snapshot_v0_1"
TARGET_BINDING_ADMISSION_SCHEMA = "target_binding_admission_result_v0_1"
TARGET_CONSUMPTION_RECEIPT_SCHEMA = "target_consumption_receipt_v0_1"
TARGET_RECOVERY_CONFIRMATION_SCHEMA = "target_recovery_confirmation_v0_1"
DESKTOP_TARGET_LIFECYCLE_SCHEMA = "deterministic_desktop_target_lifecycle_snapshot_v0_1"
DESKTOP_TARGET_LIFECYCLE_CONTRACT = (
    "typed_target_binding_downstream_consumption_target_loss_recovery_request_"
    "generation_aware_rebind_reconsumption_confirmation_unique_runner_v0_1"
)
TARGET_BINDING_ADMISSION_CONTRACT = (
    "exact_resolved_binding_ready_receipt_health_snapshot_identity_generation_"
    "contract_consistency_fail_closed_v0_1"
)
DETERMINISTIC_DESKTOP_OPERATOR_SCHEMA = "deterministic_desktop_operator_snapshot_v0_1"
DETERMINISTIC_DESKTOP_OPERATOR_CONTRACT = (
    "host_owned_deterministic_target_resolution_approved_strategy_exact_binding_"
    "typed_goal_receipt_health_no_shell_no_input_v0_1"
)

SUPPORTED_STRATEGIES = (
    "known_binding",
    "window_rebind",
    "search_index",
    "approved_application_launch",
)
MATERIALIZED_P5A_STRATEGIES = frozenset({"known_binding", "window_rebind", "search_index"})
SUPPORTED_SIDE_EFFECTS = frozenset(
    {"OBSERVE", "OPEN_RESOURCE", "LAUNCH_APPLICATION", "FOCUS_WINDOW"}
)


def _canonical_payload(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _sha256_id(prefix: str, value: Any, *, length: int = 24) -> str:
    digest = hashlib.sha256(_canonical_payload(value).encode("utf-8")).hexdigest()
    return f"{prefix}.{digest[:length]}"


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [_stable_text(item) for item in value if _stable_text(item)]


def _find_forbidden_key(value: Any, *, path: str = "") -> str:
    if isinstance(value, dict):
        for key, child in value.items():
            token = _stable_text(key).lower()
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


class DesktopOperatorContractError(EnvironmentGoalContractError):
    pass


def normalize_target_descriptor(value: Any) -> dict[str, Any]:
    try:
        return _canonical_normalize_target_descriptor(value)
    except EnvironmentGoalContractError as exc:
        raise DesktopOperatorContractError(str(exc)) from exc


def normalize_environment_goal_request(value: Any) -> dict[str, Any]:
    try:
        return _canonical_normalize_environment_goal_request(value)
    except EnvironmentGoalContractError as exc:
        raise DesktopOperatorContractError(str(exc)) from exc


def normalize_desktop_operator_profile(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DesktopOperatorContractError("DESKTOP_OPERATOR_PROFILE_REQUIRED")
    forbidden = _find_forbidden_key(value)
    if forbidden:
        raise DesktopOperatorContractError(
            f"ARBITRARY_SHELL_FIELD_FORBIDDEN: {forbidden}"
        )
    schema = _stable_text(value.get("schema", DESKTOP_OPERATOR_PROFILE_SCHEMA))
    if schema != DESKTOP_OPERATOR_PROFILE_SCHEMA:
        raise DesktopOperatorContractError(
            f"DESKTOP_OPERATOR_PROFILE_SCHEMA_UNSUPPORTED: {schema or '<empty>'}"
        )
    strategies = _string_list(value.get("strategy_allowlist", []))
    if not strategies:
        raise DesktopOperatorContractError("DESKTOP_OPERATOR_STRATEGY_ALLOWLIST_EMPTY")
    unsupported = [item for item in strategies if item not in SUPPORTED_STRATEGIES]
    if unsupported:
        raise DesktopOperatorContractError(
            "DESKTOP_OPERATOR_STRATEGY_UNSUPPORTED: " + ",".join(unsupported)
        )
    side_effects = _string_list(value.get("side_effect_allowlist", ["OBSERVE"]))
    unsupported_effects = [item for item in side_effects if item not in SUPPORTED_SIDE_EFFECTS]
    if unsupported_effects:
        raise DesktopOperatorContractError(
            "DESKTOP_OPERATOR_SIDE_EFFECT_UNSUPPORTED: "
            + ",".join(unsupported_effects)
        )
    max_attempts = int(value.get("max_attempts", len(strategies)) or 0)
    binding_ttl_ms = int(value.get("binding_ttl_ms", 5000) or 0)
    if max_attempts < 1 or max_attempts > 32:
        raise DesktopOperatorContractError("DESKTOP_OPERATOR_MAX_ATTEMPTS_INVALID")
    if binding_ttl_ms < 1 or binding_ttl_ms > 3_600_000:
        raise DesktopOperatorContractError("DESKTOP_OPERATOR_BINDING_TTL_INVALID")
    return {
        "schema": DESKTOP_OPERATOR_PROFILE_SCHEMA,
        "profile_id": _stable_text(value.get("profile_id", "desktop.operator.default")),
        "strategy_allowlist": strategies,
        "side_effect_allowlist": side_effects,
        "max_attempts": max_attempts,
        "binding_ttl_ms": binding_ttl_ms,
        "require_exact_identity": bool(value.get("require_exact_identity", True)),
        "manual_approval_required_for_launch": bool(
            value.get("manual_approval_required_for_launch", True)
        ),
        "metadata": deepcopy(value.get("metadata", {}))
        if isinstance(value.get("metadata", {}), dict)
        else {},
    }


@dataclass(frozen=True)
class DesktopOperatorResolutionResult:
    ok: bool
    binding: dict[str, Any] = field(default_factory=dict)
    ready_receipt: dict[str, Any] = field(default_factory=dict)
    health_snapshot: dict[str, Any] = field(default_factory=dict)
    attempts: tuple[dict[str, Any], ...] = ()
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "binding": deepcopy(self.binding),
            "ready_receipt": deepcopy(self.ready_receipt),
            "health_snapshot": deepcopy(self.health_snapshot),
            "attempts": [deepcopy(item) for item in self.attempts],
            "error_code": self.error_code,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class DesktopTargetAdmissionResult:
    ok: bool
    binding_id: str = ""
    target_identity: str = ""
    generation: int = 0
    error_code: str = ""
    detail: str = ""
    issuer_verified: bool = False
    active_verified: bool = False
    freshness_verified: bool = False
    contract_recomputed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": TARGET_BINDING_ADMISSION_SCHEMA,
            "contract": TARGET_BINDING_ADMISSION_CONTRACT,
            "ok": self.ok,
            "binding_id": self.binding_id,
            "target_identity": self.target_identity,
            "generation": self.generation,
            "issuer_verified": self.issuer_verified,
            "active_verified": self.active_verified,
            "freshness_verified": self.freshness_verified,
            "contract_recomputed": self.contract_recomputed,
            "error_code": self.error_code,
            "detail": self.detail,
            "real_input": False,
            "shell_enabled": False,
        }


def _binding_contract_payload(binding: dict[str, Any]) -> dict[str, Any]:
    """Return the complete signed identity payload for a target binding.

    The payload intentionally includes issuer and run/invocation provenance as
    well as the lifetime.  A copied triad therefore cannot be made valid by
    merely keeping its three dictionaries internally consistent.
    """

    return {
        "issuer_id": _stable_text(binding.get("issuer_id")),
        "goal_id": _stable_text(binding.get("goal_id")),
        "strategy_id": _stable_text(binding.get("strategy_id")),
        "target_kind": _stable_text(binding.get("target_kind")),
        "target_identity": _stable_text(binding.get("target_identity")),
        "generation": int(binding.get("generation", 0) or 0),
        "environment_identity": _stable_text(binding.get("environment_identity")),
        "resolved_at_ns": int(binding.get("resolved_at_ns", 0) or 0),
        "expires_at_ns": int(binding.get("expires_at_ns", 0) or 0),
        "side_effect_policy": _stable_text(binding.get("side_effect_policy")),
        "run_id": _stable_text(binding.get("run_id")),
        "invocation_id": _stable_text(binding.get("invocation_id")),
        "node_id": _stable_text(binding.get("node_id")),
    }


def binding_contract_hash(binding: dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(
        _canonical_payload(_binding_contract_payload(binding)).encode("utf-8")
    ).hexdigest()


def binding_identity(binding: dict[str, Any]) -> str:
    return _sha256_id("target.binding", _binding_contract_payload(binding))


def admit_resolved_target(
    binding_value: Any,
    ready_receipt_value: Any,
    health_snapshot_value: Any,
    *,
    clock_ns: Callable[[], int] | None = None,
    require_issuer_proof: bool = False,
) -> DesktopTargetAdmissionResult:
    """Validate the three exact Desktop Operator product facts as one admission gate.

    This is deliberately a pure contract check.  It does not focus a window, send
    input, launch a process, mutate the binding, or choose a recovery strategy.
    """

    if not isinstance(binding_value, dict):
        return DesktopTargetAdmissionResult(
            False, error_code="TARGET_BINDING_ADMISSION_BINDING_MISSING",
            detail="resolved_target_binding input must be a mapping",
        )
    if not isinstance(ready_receipt_value, dict):
        return DesktopTargetAdmissionResult(
            False, error_code="TARGET_BINDING_ADMISSION_READY_RECEIPT_MISSING",
            detail="target_ready_receipt input must be a mapping",
        )
    if not isinstance(health_snapshot_value, dict):
        return DesktopTargetAdmissionResult(
            False, error_code="TARGET_BINDING_ADMISSION_HEALTH_SNAPSHOT_MISSING",
            detail="target_health_snapshot input must be a mapping",
        )

    binding = deepcopy(binding_value)
    ready = deepcopy(ready_receipt_value)
    health = deepcopy(health_snapshot_value)

    schema_checks = (
        (binding.get("schema"), RESOLVED_TARGET_BINDING_SCHEMA, "BINDING"),
        (ready.get("schema"), TARGET_READY_RECEIPT_SCHEMA, "READY_RECEIPT"),
        (health.get("schema"), TARGET_HEALTH_SNAPSHOT_SCHEMA, "HEALTH_SNAPSHOT"),
    )
    for actual, expected, label in schema_checks:
        if _stable_text(actual) != expected:
            return DesktopTargetAdmissionResult(
                False,
                error_code=f"TARGET_BINDING_ADMISSION_{label}_SCHEMA_MISMATCH",
                detail=f"expected={expected} actual={_stable_text(actual) or '<empty>'}",
            )

    binding_id = _stable_text(binding.get("binding_id"))
    target_identity = _stable_text(binding.get("target_identity"))
    contract_hash = _stable_text(binding.get("binding_contract_hash"))
    goal_id = _stable_text(binding.get("goal_id"))
    try:
        generation = int(binding.get("generation", 0) or 0)
        ready_generation = int(ready.get("generation", 0) or 0)
        health_generation = int(health.get("generation", 0) or 0)
    except (TypeError, ValueError):
        return DesktopTargetAdmissionResult(
            False,
            error_code="TARGET_BINDING_ADMISSION_GENERATION_INVALID",
            detail="binding, ready receipt and health generation must be integers",
        )

    issuer_id = _stable_text(binding.get("issuer_id"))
    if not binding_id or not target_identity or not contract_hash or not goal_id:
        return DesktopTargetAdmissionResult(
            False,
            error_code="TARGET_BINDING_ADMISSION_BINDING_IDENTITY_INCOMPLETE",
            detail="binding_id, target_identity, binding_contract_hash and goal_id are required",
        )
    if require_issuer_proof and not issuer_id:
        return DesktopTargetAdmissionResult(
            False,
            binding_id=binding_id,
            target_identity=target_identity,
            generation=generation,
            error_code="TARGET_BINDING_ADMISSION_ISSUER_MISSING",
            detail="host-issued binding must include issuer_id",
        )
    if generation < 1 or ready_generation != generation or health_generation != generation:
        return DesktopTargetAdmissionResult(
            False,
            binding_id=binding_id,
            target_identity=target_identity,
            generation=generation,
            error_code="TARGET_BINDING_ADMISSION_GENERATION_MISMATCH",
            detail=(
                f"binding={generation} ready={ready_generation} health={health_generation}"
            ),
        )
    if _stable_text(ready.get("binding_id")) != binding_id or _stable_text(health.get("binding_id")) != binding_id:
        return DesktopTargetAdmissionResult(
            False, binding_id, target_identity, generation,
            "TARGET_BINDING_ADMISSION_BINDING_ID_MISMATCH",
            "binding_id must match across binding, ready receipt and health snapshot",
        )
    if _stable_text(ready.get("binding_contract_hash")) != contract_hash:
        return DesktopTargetAdmissionResult(
            False, binding_id, target_identity, generation,
            "TARGET_BINDING_ADMISSION_CONTRACT_HASH_MISMATCH",
            "ready receipt must attest the exact binding_contract_hash",
        )
    if issuer_id:
        if (
            _stable_text(ready.get("issuer_id")) != issuer_id
            or _stable_text(health.get("issuer_id")) != issuer_id
        ):
            return DesktopTargetAdmissionResult(
                False,
                binding_id=binding_id,
                target_identity=target_identity,
                generation=generation,
                error_code="TARGET_BINDING_ADMISSION_ISSUER_MISMATCH",
                detail="issuer_id must match across binding, ready receipt and health snapshot",
            )
    if _stable_text(ready.get("goal_id")) != goal_id:
        return DesktopTargetAdmissionResult(
            False, binding_id, target_identity, generation,
            "TARGET_BINDING_ADMISSION_GOAL_ID_MISMATCH",
            "ready receipt goal_id must match the resolved binding",
        )
    if (
        _stable_text(ready.get("verified_identity")) != target_identity
        or _stable_text(health.get("target_identity")) != target_identity
    ):
        return DesktopTargetAdmissionResult(
            False, binding_id, target_identity, generation,
            "TARGET_BINDING_ADMISSION_TARGET_IDENTITY_MISMATCH",
            "verified and observed target identities must match the resolved binding",
        )
    if ready.get("target_ready") is not True:
        return DesktopTargetAdmissionResult(
            False, binding_id, target_identity, generation,
            "TARGET_BINDING_ADMISSION_NOT_READY",
            "TargetReadyReceipt did not admit the target",
        )
    if health.get("healthy") is not True or health.get("available") is not True:
        return DesktopTargetAdmissionResult(
            False, binding_id, target_identity, generation,
            "TARGET_BINDING_ADMISSION_UNHEALTHY",
            "TargetHealthSnapshot must be healthy and available",
        )
    try:
        resolved_at_ns = int(binding.get("resolved_at_ns", 0) or 0)
        expires_at_ns = int(binding.get("expires_at_ns", 0) or 0)
    except (TypeError, ValueError):
        return DesktopTargetAdmissionResult(
            False, binding_id, target_identity, generation,
            "TARGET_BINDING_ADMISSION_LIFETIME_INVALID",
            "resolved_at_ns and expires_at_ns must be integers",
        )
    if resolved_at_ns < 0 or expires_at_ns <= resolved_at_ns:
        return DesktopTargetAdmissionResult(
            False, binding_id, target_identity, generation,
            "TARGET_BINDING_ADMISSION_LIFETIME_INVALID",
            f"resolved_at_ns={resolved_at_ns} expires_at_ns={expires_at_ns}",
        )

    # New host-issued bindings declare their clock domain.  Legacy fixtures
    # that predate the issuer contract remain readable, while every new
    # product binding is rejected once its TTL has elapsed.
    freshness_verified = False
    if _stable_text(binding.get("clock_domain")) == "monotonic_ns" and (require_issuer_proof or clock_ns is not None):
        now_ns = int((clock_ns or time.monotonic_ns)())
        if now_ns < resolved_at_ns:
            return DesktopTargetAdmissionResult(
                False,
                binding_id=binding_id,
                target_identity=target_identity,
                generation=generation,
                error_code="TARGET_BINDING_ADMISSION_CLOCK_ROLLBACK",
                detail=f"now_ns={now_ns} resolved_at_ns={resolved_at_ns}",
                issuer_verified=bool(issuer_id),
            )
        if now_ns >= expires_at_ns:
            return DesktopTargetAdmissionResult(
                False,
                binding_id=binding_id,
                target_identity=target_identity,
                generation=generation,
                error_code="TARGET_BINDING_ADMISSION_EXPIRED",
                detail=f"now_ns={now_ns} expires_at_ns={expires_at_ns}",
                issuer_verified=bool(issuer_id),
            )
        freshness_verified = True

    contract_recomputed = False
    if issuer_id:
        expected_hash = binding_contract_hash(binding)
        expected_binding_id = binding_identity(binding)
        if expected_hash != contract_hash:
            return DesktopTargetAdmissionResult(
                False,
                binding_id=binding_id,
                target_identity=target_identity,
                generation=generation,
                error_code="TARGET_BINDING_ADMISSION_RECOMPUTED_HASH_MISMATCH",
                detail="binding_contract_hash does not cover the exact signed binding payload",
                issuer_verified=True,
                freshness_verified=freshness_verified,
                contract_recomputed=True,
            )
        if expected_binding_id != binding_id:
            return DesktopTargetAdmissionResult(
                False,
                binding_id=binding_id,
                target_identity=target_identity,
                generation=generation,
                error_code="TARGET_BINDING_ADMISSION_RECOMPUTED_ID_MISMATCH",
                detail="binding_id does not match the exact signed binding payload",
                issuer_verified=True,
                freshness_verified=freshness_verified,
                contract_recomputed=True,
            )
        contract_recomputed = True

    return DesktopTargetAdmissionResult(
        True,
        binding_id=binding_id,
        target_identity=target_identity,
        generation=generation,
        issuer_verified=bool(issuer_id),
        active_verified=False,
        freshness_verified=freshness_verified,
        contract_recomputed=contract_recomputed,
        detail=f"target admitted: {target_identity} generation={generation}",
    )


class DeterministicTargetResolutionService:
    """Host-owned deterministic target resolver.

    It resolves typed goals against an injected environment snapshot.  It does
    not send input, launch processes, focus windows, evaluate Blueprint flow, or
    expose arbitrary shell/code execution.  The unique RuntimePlan Runner owns
    invocation order and passes one typed request into this service.
    """

    def __init__(
        self,
        environment_snapshot: dict[str, Any] | None = None,
        *,
        clock_ns: Callable[[], int] | None = None,
        issuer_id: str = "",
    ) -> None:
        self._environment = deepcopy(environment_snapshot or {})
        self._clock_ns = clock_ns or time.monotonic_ns
        self._issuer_id = _stable_text(issuer_id) or _sha256_id(
            "desktop.operator.issuer",
            {
                "environment_identity": _stable_text(
                    self._environment.get("environment_identity")
                ),
                "environment_snapshot": self._environment,
            },
        )
        self._resolutions: list[dict[str, Any]] = []
        self._bindings: dict[str, dict[str, Any]] = {}
        self._invalidated_bindings: list[dict[str, Any]] = []

    @property
    def dispatch_enabled(self) -> bool:
        return False

    @property
    def shell_enabled(self) -> bool:
        return False

    @property
    def input_enabled(self) -> bool:
        return False

    @property
    def approved_target_preparation_enabled(self) -> bool:
        """Whether this concrete host resolver can materialize approved launch.

        The base P5A/P5B resolver remains read-only and returns ``False``.  A
        later host-owned resolver may override this property and the protected
        strategy hook without changing Runner ownership or exposing arbitrary
        shell execution.
        """

        return False

    def is_strategy_materialized(self, strategy: str) -> bool:
        return strategy in MATERIALIZED_P5A_STRATEGIES

    @staticmethod
    def _items(snapshot: dict[str, Any], key: str) -> list[dict[str, Any]]:
        value = snapshot.get(key, [])
        if not isinstance(value, list):
            return []
        return [deepcopy(item) for item in value if isinstance(item, dict)]

    def _known_binding(self, target: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        key = _stable_text(target.get("binding_key"))
        if not key:
            return None, "binding_key_missing"
        matches = [
            item
            for item in self._items(self._environment, "bindings")
            if _stable_text(item.get("binding_key")) == key and item.get("available", True)
        ]
        if len(matches) != 1:
            return None, "known_binding_not_unique" if matches else "known_binding_not_found"
        return matches[0], "exact binding_key"

    def _window_rebind(self, target: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        process_name = _stable_text(target.get("process_name")).lower()
        title_contains = _stable_text(target.get("title_contains")).lower()
        expected_identity = _stable_text(target.get("expected_identity"))
        matches: list[dict[str, Any]] = []
        for item in self._items(self._environment, "windows"):
            if item.get("available", True) is not True:
                continue
            if process_name and _stable_text(item.get("process_name")).lower() != process_name:
                continue
            if title_contains and title_contains not in _stable_text(item.get("title")).lower():
                continue
            if expected_identity and _stable_text(item.get("target_identity")) != expected_identity:
                continue
            matches.append(item)
        if len(matches) != 1:
            return None, "window_rebind_ambiguous" if len(matches) > 1 else "window_rebind_not_found"
        return matches[0], "unique window identity match"

    def _search_index(self, target: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        resource_key = _stable_text(target.get("resource_key"))
        if not resource_key:
            return None, "resource_key_missing"
        matches = [
            item
            for item in self._items(self._environment, "resources")
            if _stable_text(item.get("resource_key")) == resource_key
            and item.get("available", True)
        ]
        if len(matches) != 1:
            return None, "search_index_ambiguous" if len(matches) > 1 else "search_index_not_found"
        return matches[0], "exact indexed resource_key"

    def _attempt_strategy(
        self, strategy: str, target: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        if strategy == "known_binding":
            return self._known_binding(target)
        if strategy == "window_rebind":
            return self._window_rebind(target)
        if strategy == "search_index":
            return self._search_index(target)
        if strategy == "approved_application_launch":
            return None, "approved_application_launch_not_materialized_in_p5a"
        return None, "strategy_unsupported"

    def resolve(
        self,
        request_value: Any,
        profile_value: Any,
        *,
        run_id: str = "",
        invocation_id: str = "",
        node_id: str = "",
    ) -> DesktopOperatorResolutionResult:
        try:
            request = normalize_environment_goal_request(request_value)
            profile = normalize_desktop_operator_profile(profile_value)
        except DesktopOperatorContractError as exc:
            return DesktopOperatorResolutionResult(
                ok=False,
                error_code=str(exc).split(":", 1)[0],
                detail=str(exc),
            )

        requested_effect = request["side_effect_policy"]
        if requested_effect not in profile["side_effect_allowlist"]:
            return DesktopOperatorResolutionResult(
                ok=False,
                error_code="DESKTOP_OPERATOR_SIDE_EFFECT_NOT_ADMITTED",
                detail=(
                    f"side_effect_policy={requested_effect} is not admitted by "
                    f"profile={profile['profile_id']}"
                ),
            )

        preferred = request.get("preferred_strategies", [])
        ordered = [
            item for item in preferred if item in profile["strategy_allowlist"]
        ]
        ordered.extend(
            item for item in profile["strategy_allowlist"] if item not in ordered
        )
        ordered = ordered[: profile["max_attempts"]]
        attempts: list[dict[str, Any]] = []
        selected: dict[str, Any] | None = None
        selected_strategy = ""
        for index, strategy in enumerate(ordered, 1):
            item, detail = self._attempt_strategy(strategy, request["target"])
            attempt = {
                "index": index,
                "strategy": strategy,
                "materialized": self.is_strategy_materialized(strategy),
                "matched": item is not None,
                "detail": detail,
            }
            attempts.append(attempt)
            if item is not None:
                selected = item
                selected_strategy = strategy
                break

        if selected is None:
            error = "DESKTOP_OPERATOR_TARGET_NOT_RESOLVED"
            if any(item["detail"].endswith("ambiguous") for item in attempts):
                error = "DESKTOP_OPERATOR_TARGET_AMBIGUOUS"
            result = DesktopOperatorResolutionResult(
                ok=False,
                attempts=tuple(attempts),
                error_code=error,
                detail="; ".join(
                    f"{item['strategy']}={item['detail']}" for item in attempts
                ),
            )
            self._resolutions.append(result.to_dict())
            return result

        now_ns = int(self._clock_ns())
        generation = int(selected.get("generation", 1) or 1)
        target_identity = _stable_text(
            selected.get("target_identity")
            or selected.get("window_id")
            or selected.get("path")
            or selected.get("application_id")
            or selected.get("binding_key")
            or selected.get("resource_key")
        )
        if not target_identity:
            result = DesktopOperatorResolutionResult(
                ok=False,
                attempts=tuple(attempts),
                error_code="DESKTOP_OPERATOR_RESOLVED_IDENTITY_EMPTY",
                detail="resolved environment item has no stable target identity",
            )
            self._resolutions.append(result.to_dict())
            return result
        expires_at_ns = now_ns + int(profile["binding_ttl_ms"]) * 1_000_000
        binding = {
            "schema": RESOLVED_TARGET_BINDING_SCHEMA,
            "binding_id": "",
            "binding_contract_hash": "",
            "issuer_id": self._issuer_id,
            "goal_id": request["goal_id"],
            "strategy_id": selected_strategy,
            "target_kind": request["target"]["kind"],
            "target_identity": target_identity,
            "generation": generation,
            "environment_identity": _stable_text(
                selected.get("environment_identity", self._environment.get("environment_identity"))
            ),
            "resolved_at_ns": now_ns,
            "expires_at_ns": expires_at_ns,
            "clock_domain": "monotonic_ns",
            "side_effect_policy": requested_effect,
            "run_id": _stable_text(run_id),
            "invocation_id": _stable_text(invocation_id),
            "node_id": _stable_text(node_id),
            "metadata": {
                "binding_key": _stable_text(selected.get("binding_key")),
                "resource_key": _stable_text(selected.get("resource_key")),
                "process_name": _stable_text(selected.get("process_name")),
                "process_id": int(selected.get("process_id", 0) or 0),
                "title": _stable_text(selected.get("title")),
                "path": _stable_text(selected.get("path")),
                "application_id": _stable_text(selected.get("application_id")),
                "window_id": _stable_text(selected.get("window_id")),
                "hwnd": int(selected.get("hwnd", 0) or 0),
                "class_name": _stable_text(selected.get("class_name")),
                "approved_launch": bool(selected.get("approved_launch", False)),
                "host_owned": True,
                "dispatch_enabled": False,
                "shell_enabled": False,
                "input_enabled": False,
            },
        }
        binding["binding_contract_hash"] = binding_contract_hash(binding)
        binding["binding_id"] = binding_identity(binding)
        binding_id = str(binding["binding_id"])
        binding_hash = str(binding["binding_contract_hash"])
        health = {
            "schema": TARGET_HEALTH_SNAPSHOT_SCHEMA,
            "binding_id": binding_id,
            "binding_contract_hash": binding_hash,
            "issuer_id": self._issuer_id,
            "target_identity": target_identity,
            "generation": generation,
            "healthy": bool(selected.get("healthy", True)),
            "available": bool(selected.get("available", True)),
            "observed_at_ns": now_ns,
            "reason": _stable_text(selected.get("health_reason", "resolved")) or "resolved",
        }
        ready = {
            "schema": TARGET_READY_RECEIPT_SCHEMA,
            "receipt_id": _sha256_id(
                "target.ready.receipt",
                {
                    "binding_id": binding_id,
                    "binding_contract_hash": binding_hash,
                    "issuer_id": self._issuer_id,
                    "resolved_at_ns": now_ns,
                },
            ),
            "goal_id": request["goal_id"],
            "binding_id": binding_id,
            "binding_contract_hash": binding_hash,
            "issuer_id": self._issuer_id,
            "strategy_id": selected_strategy,
            "target_ready": health["healthy"] and health["available"],
            "verified_identity": target_identity,
            "generation": generation,
            "issued_at_ns": now_ns,
            "host_owned": True,
        }
        if not ready["target_ready"]:
            result = DesktopOperatorResolutionResult(
                ok=False,
                binding=binding,
                ready_receipt=ready,
                health_snapshot=health,
                attempts=tuple(attempts),
                error_code="DESKTOP_OPERATOR_TARGET_UNHEALTHY",
                detail="target resolved but health gate refused readiness",
            )
            self._resolutions.append(result.to_dict())
            return result

        self._bindings[binding_id] = {
            "binding": deepcopy(binding),
            "ready_receipt": deepcopy(ready),
            "health_snapshot": deepcopy(health),
        }
        result = DesktopOperatorResolutionResult(
            ok=True,
            binding=binding,
            ready_receipt=ready,
            health_snapshot=health,
            attempts=tuple(attempts),
            detail=f"strategy={selected_strategy} target={target_identity}",
        )
        self._resolutions.append(result.to_dict())
        return result

    def admit(
        self,
        binding: dict[str, Any],
        ready_receipt: dict[str, Any],
        health_snapshot: dict[str, Any],
    ) -> DesktopTargetAdmissionResult:
        return self.verify_active_binding(binding, ready_receipt, health_snapshot)

    def verify_active_binding(
        self,
        binding_value: Any,
        ready_receipt_value: Any,
        health_snapshot_value: Any,
    ) -> DesktopTargetAdmissionResult:
        """Verify signature, TTL and issuer-owned active registration."""

        admission = admit_resolved_target(
            binding_value,
            ready_receipt_value,
            health_snapshot_value,
            clock_ns=self._clock_ns,
            require_issuer_proof=True,
        )
        if not admission.ok:
            return admission
        active = self._bindings.get(admission.binding_id)
        if active is None:
            return DesktopTargetAdmissionResult(
                False,
                binding_id=admission.binding_id,
                target_identity=admission.target_identity,
                generation=admission.generation,
                error_code="TARGET_BINDING_ADMISSION_NOT_ACTIVE",
                detail="issuer has no active binding with this identity",
                issuer_verified=True,
                freshness_verified=admission.freshness_verified,
                contract_recomputed=admission.contract_recomputed,
            )
        submitted_binding = (
            deepcopy(binding_value) if isinstance(binding_value, dict) else {}
        )
        submitted_ready = (
            deepcopy(ready_receipt_value)
            if isinstance(ready_receipt_value, dict)
            else {}
        )
        submitted_health = (
            deepcopy(health_snapshot_value)
            if isinstance(health_snapshot_value, dict)
            else {}
        )
        if (
            active.get("binding") != submitted_binding
            or active.get("ready_receipt") != submitted_ready
            or active.get("health_snapshot") != submitted_health
        ):
            return DesktopTargetAdmissionResult(
                False,
                binding_id=admission.binding_id,
                target_identity=admission.target_identity,
                generation=admission.generation,
                error_code="TARGET_BINDING_ADMISSION_ISSUER_RECORD_MISMATCH",
                detail="submitted target facts do not equal the issuer's active record",
                issuer_verified=True,
                freshness_verified=admission.freshness_verified,
                contract_recomputed=admission.contract_recomputed,
            )
        return DesktopTargetAdmissionResult(
            True,
            binding_id=admission.binding_id,
            target_identity=admission.target_identity,
            generation=admission.generation,
            detail=(
                f"active issuer binding admitted: {admission.target_identity} "
                f"generation={admission.generation}"
            ),
            issuer_verified=True,
            active_verified=True,
            freshness_verified=admission.freshness_verified,
            contract_recomputed=admission.contract_recomputed,
        )

    def invalidate_binding(
        self,
        binding_id: str,
        *,
        reason: str,
        observed_generation: int | None = None,
    ) -> dict[str, Any]:
        active = self._bindings.pop(_stable_text(binding_id), None)
        binding = dict((active or {}).get("binding", {}) or {})
        now_ns = int(self._clock_ns())
        signal = {
            "schema": TARGET_UNAVAILABLE_SIGNAL_SCHEMA,
            "signal_id": _sha256_id(
                "target.unavailable",
                {
                    "binding_id": binding_id,
                    "reason": reason,
                    "observed_generation": observed_generation,
                    "observed_at_ns": now_ns,
                },
            ),
            "binding_id": _stable_text(binding_id),
            "goal_id": _stable_text((binding or {}).get("goal_id")),
            "target_identity": _stable_text((binding or {}).get("target_identity")),
            "expected_generation": int((binding or {}).get("generation", 0) or 0),
            "observed_generation": (
                int(observed_generation) if observed_generation is not None else None
            ),
            "reason": _stable_text(reason) or "target_unavailable",
            "observed_at_ns": now_ns,
        }
        self._invalidated_bindings.append(deepcopy(signal))
        return signal

    @staticmethod
    def recovery_request(
        unavailable_signal: dict[str, Any],
        *,
        request_id: str,
        strategy_allowlist: list[str],
    ) -> dict[str, Any]:
        return {
            "schema": RECOVERY_REQUEST_SCHEMA,
            "request_id": _stable_text(request_id),
            "goal_id": _stable_text(unavailable_signal.get("goal_id")),
            "previous_binding_id": _stable_text(unavailable_signal.get("binding_id")),
            "target_identity": _stable_text(unavailable_signal.get("target_identity")),
            "reason": _stable_text(unavailable_signal.get("reason")),
            "strategy_allowlist": list(strategy_allowlist),
        }

    @staticmethod
    def recovery_completed_receipt(
        recovery_request: dict[str, Any],
        new_binding: dict[str, Any],
        *,
        completed_at_ns: int,
    ) -> dict[str, Any]:
        return {
            "schema": RECOVERY_COMPLETED_RECEIPT_SCHEMA,
            "receipt_id": _sha256_id(
                "target.recovery.completed",
                {
                    "request_id": recovery_request.get("request_id"),
                    "new_binding_id": new_binding.get("binding_id"),
                    "completed_at_ns": completed_at_ns,
                },
            ),
            "request_id": _stable_text(recovery_request.get("request_id")),
            "goal_id": _stable_text(recovery_request.get("goal_id")),
            "previous_binding_id": _stable_text(
                recovery_request.get("previous_binding_id")
            ),
            "new_binding_id": _stable_text(new_binding.get("binding_id")),
            "new_generation": int(new_binding.get("generation", 0) or 0),
            "completed_at_ns": int(completed_at_ns),
            "verified": bool(new_binding),
        }

    def replace_environment_snapshot(self, environment_snapshot: dict[str, Any]) -> None:
        if not isinstance(environment_snapshot, dict):
            raise DesktopOperatorContractError("DESKTOP_OPERATOR_ENVIRONMENT_SNAPSHOT_REQUIRED")
        self._environment = deepcopy(environment_snapshot)

    def binding_snapshot(self, binding_id: str) -> dict[str, Any]:
        active = self._bindings.get(_stable_text(binding_id), {})
        return deepcopy(dict(active.get("binding", {}) or {}))

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": DETERMINISTIC_DESKTOP_OPERATOR_SCHEMA,
            "contract": DETERMINISTIC_DESKTOP_OPERATOR_CONTRACT,
            "host_owned": True,
            "issuer_id": self._issuer_id,
            "dispatch_enabled": False,
            "shell_enabled": False,
            "input_enabled": False,
            "approved_target_preparation_enabled": self.approved_target_preparation_enabled,
            "supported_strategies": list(SUPPORTED_STRATEGIES),
            "materialized_strategies": sorted(
                item for item in SUPPORTED_STRATEGIES if self.is_strategy_materialized(item)
            ),
            "resolution_count": len(self._resolutions),
            "active_binding_count": len(self._bindings),
            "bindings": [
                deepcopy(dict(self._bindings[key].get("binding", {}) or {}))
                for key in sorted(self._bindings)
            ],
            "resolutions": [deepcopy(item) for item in self._resolutions],
            "invalidated_bindings": [
                deepcopy(item) for item in self._invalidated_bindings
            ],
        }




@dataclass(frozen=True)
class DesktopTargetConsumptionResult:
    ok: bool
    consumption_receipt: dict[str, Any] = field(default_factory=dict)
    unavailable_signal: dict[str, Any] = field(default_factory=dict)
    recovery_request: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "consumption_receipt": deepcopy(self.consumption_receipt),
            "unavailable_signal": deepcopy(self.unavailable_signal),
            "recovery_request": deepcopy(self.recovery_request),
            "error_code": self.error_code,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class DesktopTargetRecoveryResult:
    ok: bool
    binding: dict[str, Any] = field(default_factory=dict)
    ready_receipt: dict[str, Any] = field(default_factory=dict)
    health_snapshot: dict[str, Any] = field(default_factory=dict)
    recovery_receipt: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "binding": deepcopy(self.binding),
            "ready_receipt": deepcopy(self.ready_receipt),
            "health_snapshot": deepcopy(self.health_snapshot),
            "recovery_receipt": deepcopy(self.recovery_receipt),
            "error_code": self.error_code,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class DesktopRecoveryConfirmationResult:
    ok: bool
    previous_binding_id: str = ""
    new_binding_id: str = ""
    new_generation: int = 0
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": TARGET_RECOVERY_CONFIRMATION_SCHEMA,
            "ok": self.ok,
            "previous_binding_id": self.previous_binding_id,
            "new_binding_id": self.new_binding_id,
            "new_generation": self.new_generation,
            "error_code": self.error_code,
            "detail": self.detail,
            "shell_enabled": False,
            "input_enabled": False,
        }


class DeterministicDesktopTargetLifecycleService:
    """Host-owned target consumption/loss/rebind service.

    The unique Runner owns all ordering.  This service validates typed target facts,
    records downstream consumption, invalidates one configured generation, rebuilds
    an injected environment snapshot, and resolves a newer binding.  It does not
    execute Blueprint nodes, send input, focus windows, or expose arbitrary shell.
    """

    def __init__(
        self,
        resolver: DeterministicTargetResolutionService,
        *,
        rebuild_environment: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None,
        invalidate_generation: int = 1,
        clock_ns: Callable[[], int] | None = None,
        unavailable_probe: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        unavailable_probe_timeout_ms: int = 0,
        unavailable_probe_interval_ms: int = 100,
        monotonic: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self._resolver = resolver
        self._rebuild_environment = rebuild_environment
        self._invalidate_generation = int(invalidate_generation)
        self._clock_ns = clock_ns or time.monotonic_ns
        self._unavailable_probe = unavailable_probe
        self._unavailable_probe_timeout_ms = max(0, int(unavailable_probe_timeout_ms))
        self._unavailable_probe_interval_ms = max(1, int(unavailable_probe_interval_ms))
        self._monotonic = monotonic or time.monotonic
        self._sleep = sleep or time.sleep
        self._goal_by_binding: dict[str, dict[str, Any]] = {}
        self._profile_by_binding: dict[str, dict[str, Any]] = {}
        self._consumption_counts: dict[str, int] = {}
        self._consumption_receipts: list[dict[str, Any]] = []
        self._unavailable_signals: list[dict[str, Any]] = []
        self._recovery_requests: list[dict[str, Any]] = []
        self._recovery_receipts: list[dict[str, Any]] = []
        self._confirmations: list[dict[str, Any]] = []
        self.handoff: Callable[[dict[str, Any]], dict[str, Any]] | None = None
        self._invalidated_once = False

    def _wait_for_live_unavailable(
        self, binding: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        if self._unavailable_probe is None:
            return {
                "available": False,
                "reason": "target_generation_replaced_after_downstream_consumption",
                "observed_generation": int(binding.get("generation", 0) or 0) + 1,
            }, ""
        if self._unavailable_probe_timeout_ms < 1:
            return None, "TARGET_LIFECYCLE_UNAVAILABLE_PROBE_TIMEOUT_INVALID"
        deadline = self._monotonic() + self._unavailable_probe_timeout_ms / 1000.0
        last: dict[str, Any] = {}
        while True:
            try:
                observed = self._unavailable_probe(deepcopy(binding))
            except Exception as exc:
                return None, f"TARGET_LIFECYCLE_UNAVAILABLE_PROBE_FAILED: {type(exc).__name__}: {exc}"
            if not isinstance(observed, dict):
                return None, "TARGET_LIFECYCLE_UNAVAILABLE_PROBE_INVALID"
            last = deepcopy(observed)
            if observed.get("available") is False:
                return observed, ""
            if self._monotonic() >= deadline:
                title = _stable_text(last.get("observed_title"))
                return None, (
                    "TARGET_LIFECYCLE_TARGET_LOSS_NOT_OBSERVED"
                    + (f": last_title={title}" if title else "")
                )
            self._sleep(self._unavailable_probe_interval_ms / 1000.0)

    @property
    def shell_enabled(self) -> bool:
        return False

    @property
    def input_enabled(self) -> bool:
        return False

    @property
    def dispatch_enabled(self) -> bool:
        return False

    def resolve(
        self,
        request: dict[str, Any],
        profile: dict[str, Any],
        run_id: str,
        invocation_id: str,
        node_id: str,
    ) -> DesktopOperatorResolutionResult:
        result = self._resolver.resolve(
            request,
            profile,
            run_id=run_id,
            invocation_id=invocation_id,
            node_id=node_id,
        )
        if result.ok:
            binding_id = _stable_text(result.binding.get("binding_id"))
            self._goal_by_binding[binding_id] = deepcopy(request)
            self._profile_by_binding[binding_id] = deepcopy(profile)
        return result

    def admit(
        self,
        binding: dict[str, Any],
        ready_receipt: dict[str, Any],
        health_snapshot: dict[str, Any],
    ) -> DesktopTargetAdmissionResult:
        return self._resolver.verify_active_binding(
            binding, ready_receipt, health_snapshot
        )

    def _invalidate_for_recovery(self, binding_id: str, reason: str, generation: int):
        signal = self._resolver.invalidate_binding(
            binding_id, reason=reason, observed_generation=generation,
        )
        request = self._resolver.recovery_request(
            signal,
            request_id=_sha256_id(
                "target.recovery.request",
                {"binding_id": binding_id, "signal_id": signal.get("signal_id")},
            ),
            strategy_allowlist=["window_rebind"],
        )
        request["goal_request"] = deepcopy(self._goal_by_binding.get(binding_id, {}))
        request["operator_profile"] = deepcopy(self._profile_by_binding.get(binding_id, {}))
        request["expected_newer_generation"] = int(signal["expected_generation"]) + 1
        self._unavailable_signals.append(deepcopy(signal))
        self._recovery_requests.append(deepcopy(request))
        return signal, request

    def consume(
        self,
        binding: dict[str, Any],
        ready_receipt: dict[str, Any],
        health_snapshot: dict[str, Any],
        run_id: str,
        invocation_id: str,
        node_id: str,
    ) -> DesktopTargetConsumptionResult:
        admission = self.admit(binding, ready_receipt, health_snapshot)
        if not admission.ok:
            return DesktopTargetConsumptionResult(
                False,
                error_code=admission.error_code,
                detail=admission.detail,
            )
        binding_id = admission.binding_id
        handoff = self.handoff(binding) if self.handoff is not None else {}
        if handoff.get("error_code"):
            signal, request = {}, {}
            if handoff.get("unavailable"):
                signal, request = self._invalidate_for_recovery(
                    binding_id, handoff["error_code"], admission.generation + 1,
                )
            return DesktopTargetConsumptionResult(
                False, unavailable_signal=signal, recovery_request=request,
                error_code=handoff["error_code"], detail=handoff["error_code"],
            )
        count = self._consumption_counts.get(binding_id, 0) + 1
        self._consumption_counts[binding_id] = count
        now_ns = int(self._clock_ns())
        receipt = {
            "schema": TARGET_CONSUMPTION_RECEIPT_SCHEMA,
            "receipt_id": _sha256_id(
                "target.consumption.receipt",
                {
                    "binding_id": binding_id,
                    "count": count,
                    "run_id": run_id,
                    "invocation_id": invocation_id,
                    "node_id": node_id,
                    "consumed_at_ns": now_ns,
                },
            ),
            "binding_id": binding_id,
            "target_identity": admission.target_identity,
            "generation": admission.generation,
            "consumer_id": _stable_text(node_id),
            "run_id": _stable_text(run_id),
            "invocation_id": _stable_text(invocation_id),
            "consumed_at_ns": now_ns,
            "downstream_admitted": True,
            "consumption_count": count,
            **handoff,
        }
        signal: dict[str, Any] = {}
        request: dict[str, Any] = {}
        if (
            not self._invalidated_once
            and admission.generation == self._invalidate_generation
        ):
            observed, probe_error = self._wait_for_live_unavailable(binding)
            if observed is None:
                self._consumption_receipts.append(deepcopy(receipt))
                return DesktopTargetConsumptionResult(
                    False,
                    consumption_receipt=receipt,
                    error_code=probe_error.split(":", 1)[0],
                    detail=probe_error,
                )
            self._invalidated_once = True
            signal, request = self._invalidate_for_recovery(
                binding_id,
                (
                    _stable_text(observed.get("reason"))
                    or "target_generation_replaced_after_downstream_consumption"
                ),
                (
                    int(observed.get("observed_generation"))
                    if observed.get("observed_generation") is not None
                    else admission.generation + 1
                ),
            )
        self._consumption_receipts.append(deepcopy(receipt))
        return DesktopTargetConsumptionResult(
            True,
            consumption_receipt=receipt,
            unavailable_signal=signal,
            recovery_request=request,
            detail=(
                f"target consumed and invalidated: {binding_id}"
                if signal
                else f"target consumed: {binding_id}"
            ),
        )

    def recover(
        self,
        unavailable_signal: dict[str, Any],
        recovery_request: dict[str, Any],
        profile: dict[str, Any],
        run_id: str,
        invocation_id: str,
        node_id: str,
    ) -> DesktopTargetRecoveryResult:
        if not isinstance(unavailable_signal, dict) or unavailable_signal.get("schema") != TARGET_UNAVAILABLE_SIGNAL_SCHEMA:
            return DesktopTargetRecoveryResult(False, error_code="TARGET_RECOVERY_UNAVAILABLE_SIGNAL_INVALID", detail="typed TargetUnavailableSignal required")
        if not isinstance(recovery_request, dict) or recovery_request.get("schema") != RECOVERY_REQUEST_SCHEMA:
            return DesktopTargetRecoveryResult(False, error_code="TARGET_RECOVERY_REQUEST_INVALID", detail="typed RecoveryRequest required")
        previous_binding_id = _stable_text(recovery_request.get("previous_binding_id"))
        if previous_binding_id != _stable_text(unavailable_signal.get("binding_id")):
            return DesktopTargetRecoveryResult(False, error_code="TARGET_RECOVERY_PREVIOUS_BINDING_MISMATCH", detail="signal and request previous binding must match")
        goal_request = recovery_request.get("goal_request")
        if not isinstance(goal_request, dict):
            return DesktopTargetRecoveryResult(False, error_code="TARGET_RECOVERY_GOAL_REQUEST_MISSING", detail="recovery request must preserve original EnvironmentGoalRequest")
        effective_profile = profile if isinstance(profile, dict) else recovery_request.get("operator_profile")
        if not isinstance(effective_profile, dict):
            return DesktopTargetRecoveryResult(False, error_code="TARGET_RECOVERY_PROFILE_MISSING", detail="DesktopOperatorProfile required")
        if self._rebuild_environment is None:
            return DesktopTargetRecoveryResult(False, error_code="TARGET_RECOVERY_ENVIRONMENT_REBUILDER_UNAVAILABLE", detail="host-owned environment rebuild callback required")
        try:
            rebuilt = self._rebuild_environment(deepcopy(unavailable_signal), deepcopy(recovery_request))
        except Exception as exc:
            return DesktopTargetRecoveryResult(False, error_code="TARGET_RECOVERY_ENVIRONMENT_REBUILD_FAILED", detail=f"{type(exc).__name__}: {exc}")
        if not isinstance(rebuilt, dict):
            return DesktopTargetRecoveryResult(False, error_code="TARGET_RECOVERY_ENVIRONMENT_REBUILD_INVALID", detail="environment rebuild must return a mapping")
        self._resolver.replace_environment_snapshot(rebuilt)
        request_copy = deepcopy(goal_request)
        recovery_strategies = list(
            recovery_request.get("strategy_allowlist", ["window_rebind"])
        )
        request_copy["preferred_strategies"] = recovery_strategies
        effective_profile = deepcopy(effective_profile)
        effective_profile["strategy_allowlist"] = recovery_strategies
        effective_profile["max_attempts"] = max(1, len(recovery_strategies))
        result = self._resolver.resolve(
            request_copy,
            effective_profile,
            run_id=run_id,
            invocation_id=invocation_id,
            node_id=node_id,
        )
        if not result.ok:
            return DesktopTargetRecoveryResult(
                False,
                binding=result.binding,
                ready_receipt=result.ready_receipt,
                health_snapshot=result.health_snapshot,
                error_code=result.error_code or "TARGET_RECOVERY_RESOLUTION_FAILED",
                detail=result.detail,
            )
        expected_generation = int(recovery_request.get("expected_newer_generation", 0) or 0)
        new_generation = int(result.binding.get("generation", 0) or 0)
        if result.binding.get("binding_id") == previous_binding_id or new_generation < expected_generation:
            return DesktopTargetRecoveryResult(
                False,
                binding=result.binding,
                ready_receipt=result.ready_receipt,
                health_snapshot=result.health_snapshot,
                error_code="TARGET_RECOVERY_BINDING_NOT_NEWER",
                detail=f"previous={previous_binding_id} new={result.binding.get('binding_id')} generation={new_generation} expected>={expected_generation}",
            )
        completed_at_ns = int(self._clock_ns())
        receipt = self._resolver.recovery_completed_receipt(
            recovery_request,
            result.binding,
            completed_at_ns=completed_at_ns,
        )
        receipt["previous_generation"] = int(unavailable_signal.get("expected_generation", 0) or 0)
        receipt["new_binding_contract_hash"] = _stable_text(result.binding.get("binding_contract_hash"))
        self._goal_by_binding[_stable_text(result.binding.get("binding_id"))] = deepcopy(goal_request)
        self._profile_by_binding[_stable_text(result.binding.get("binding_id"))] = deepcopy(effective_profile)
        self._recovery_receipts.append(deepcopy(receipt))
        return DesktopTargetRecoveryResult(
            True,
            binding=result.binding,
            ready_receipt=result.ready_receipt,
            health_snapshot=result.health_snapshot,
            recovery_receipt=receipt,
            detail=f"target rebound: {previous_binding_id} -> {result.binding.get('binding_id')}",
        )

    def confirm(
        self,
        recovery_receipt: dict[str, Any],
        consumption_receipt: dict[str, Any],
    ) -> DesktopRecoveryConfirmationResult:
        if not isinstance(recovery_receipt, dict) or recovery_receipt.get("schema") != RECOVERY_COMPLETED_RECEIPT_SCHEMA:
            result = DesktopRecoveryConfirmationResult(False, error_code="TARGET_RECOVERY_CONFIRMATION_RECEIPT_INVALID", detail="typed RecoveryCompletedReceipt required")
        elif not isinstance(consumption_receipt, dict) or consumption_receipt.get("schema") != TARGET_CONSUMPTION_RECEIPT_SCHEMA:
            result = DesktopRecoveryConfirmationResult(False, error_code="TARGET_RECOVERY_CONFIRMATION_CONSUMPTION_INVALID", detail="typed TargetConsumptionReceipt required")
        else:
            previous_binding_id = _stable_text(recovery_receipt.get("previous_binding_id"))
            new_binding_id = _stable_text(recovery_receipt.get("new_binding_id"))
            consumed_binding_id = _stable_text(consumption_receipt.get("binding_id"))
            new_generation = int(recovery_receipt.get("new_generation", 0) or 0)
            consumed_generation = int(consumption_receipt.get("generation", 0) or 0)
            ok = (
                recovery_receipt.get("verified") is True
                and consumption_receipt.get("downstream_admitted") is True
                and previous_binding_id
                and new_binding_id
                and previous_binding_id != new_binding_id
                and consumed_binding_id == new_binding_id
                and new_generation == consumed_generation
                and new_generation > int(recovery_receipt.get("previous_generation", 0) or 0)
            )
            result = DesktopRecoveryConfirmationResult(
                ok,
                previous_binding_id=previous_binding_id,
                new_binding_id=new_binding_id,
                new_generation=new_generation,
                error_code="" if ok else "TARGET_RECOVERY_CONFIRMATION_MISMATCH",
                detail=("recovered binding consumed by downstream capability" if ok else "recovery receipt and downstream consumption do not agree"),
            )
        self._confirmations.append(result.to_dict())
        return result

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": DESKTOP_TARGET_LIFECYCLE_SCHEMA,
            "contract": DESKTOP_TARGET_LIFECYCLE_CONTRACT,
            "host_owned": True,
            "dispatch_enabled": False,
            "shell_enabled": False,
            "input_enabled": False,
            "live_unavailable_probe_enabled": self._unavailable_probe is not None,
            "unavailable_probe_timeout_ms": self._unavailable_probe_timeout_ms,
            "unavailable_probe_interval_ms": self._unavailable_probe_interval_ms,
            "consumption_receipts": deepcopy(self._consumption_receipts),
            "unavailable_signals": deepcopy(self._unavailable_signals),
            "recovery_requests": deepcopy(self._recovery_requests),
            "recovery_receipts": deepcopy(self._recovery_receipts),
            "confirmations": deepcopy(self._confirmations),
        }


DesktopOperatorResolver = Callable[
    [dict[str, Any], dict[str, Any], str, str, str], DesktopOperatorResolutionResult
]
DesktopTargetConsumer = Callable[
    [dict[str, Any], dict[str, Any], dict[str, Any], str, str, str],
    DesktopTargetConsumptionResult,
]
DesktopOperatorRecoveryResolver = Callable[
    [dict[str, Any], dict[str, Any], dict[str, Any], str, str, str],
    DesktopTargetRecoveryResult,
]
DesktopRecoveryConfirmer = Callable[
    [dict[str, Any], dict[str, Any]], DesktopRecoveryConfirmationResult
]


__all__ = [
    "ENVIRONMENT_GOAL_REQUEST_SCHEMA",
    "TARGET_DESCRIPTOR_SCHEMA",
    "DESKTOP_OPERATOR_PROFILE_SCHEMA",
    "RESOLVED_TARGET_BINDING_SCHEMA",
    "TARGET_READY_RECEIPT_SCHEMA",
    "TARGET_UNAVAILABLE_SIGNAL_SCHEMA",
    "RECOVERY_REQUEST_SCHEMA",
    "RECOVERY_COMPLETED_RECEIPT_SCHEMA",
    "TARGET_HEALTH_SNAPSHOT_SCHEMA",
    "TARGET_BINDING_ADMISSION_SCHEMA",
    "TARGET_BINDING_ADMISSION_CONTRACT",
    "TARGET_CONSUMPTION_RECEIPT_SCHEMA",
    "TARGET_RECOVERY_CONFIRMATION_SCHEMA",
    "DESKTOP_TARGET_LIFECYCLE_SCHEMA",
    "DESKTOP_TARGET_LIFECYCLE_CONTRACT",
    "DETERMINISTIC_DESKTOP_OPERATOR_SCHEMA",
    "DETERMINISTIC_DESKTOP_OPERATOR_CONTRACT",
    "SUPPORTED_STRATEGIES",
    "MATERIALIZED_P5A_STRATEGIES",
    "DesktopOperatorContractError",
    "DesktopOperatorResolutionResult",
    "DesktopTargetAdmissionResult",
    "DesktopTargetConsumptionResult",
    "DesktopTargetRecoveryResult",
    "DesktopRecoveryConfirmationResult",
    "DeterministicTargetResolutionService",
    "DeterministicDesktopTargetLifecycleService",
    "DesktopOperatorResolver",
    "DesktopTargetConsumer",
    "DesktopOperatorRecoveryResolver",
    "DesktopRecoveryConfirmer",
    "normalize_target_descriptor",
    "normalize_environment_goal_request",
    "normalize_desktop_operator_profile",
    "admit_resolved_target",
]
