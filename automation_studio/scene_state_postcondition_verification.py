from __future__ import annotations

"""Source-neutral typed SceneState postcondition verification.

This service is deliberately observation-only.  It waits for one exact canonical
source run to complete the Resident host terminal handoff, optionally settles for a
bounded interval, asks the already-existing Resident observation authority for
fresh SceneStates, and rechecks run lineage before evaluating canonical predicates.
Legacy contracts take one sample; an explicit bounded policy accumulates evidence.

It owns no Capture producer, RuntimePlan, Runner, Controller, InputOwnership, direct
input, learning mutation, action retry, or product-specific semantic namespace.
"""

from copy import deepcopy
from hashlib import sha256
import json
import math
import time
from typing import Any, Callable, Mapping
from automation_studio.action_effect_verification import causal_scene_boundary, causal_effect_verdict, effect_value_observed

from automation_studio.learned_capability_semantic_contract import (
    CANONICAL_SCENE_TRANSITION_OPERATORS,
    LearnedCapabilitySemanticContractError,
    euclidean_within_radius_2d,
    normalize_scene_state_verification,
)


SCENE_STATE_POSTCONDITION_SCHEMA = "scene_state_postcondition_verification_v0_1"
SCENE_STATE_POSTCONDITION_CONTRACT = (
    "source_neutral_typed_scene_state_verification_exact_source_run_terminal_handoff_fresh_resident_"
    "observation_post_observation_run_lineage_recheck_no_second_capture_no_runtimeplan_no_runner_no_"
    "input_no_learning_mutation_no_retry_v0_1"
)
DEFAULT_HOST_HANDOFF_TIMEOUT_MS = 5_000
MAX_HOST_HANDOFF_TIMEOUT_MS = 30_000

NowMs = Callable[[], int]
SleepFn = Callable[[float], None]
MonotonicFn = Callable[[], float]


class SceneStatePostconditionVerificationError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "SCENE_POSTCONDITION_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    )


def _sha256_ref(prefix: str, value: Any) -> str:
    digest = sha256(_canonical_json(value).encode("utf-8")).hexdigest()
    return f"{prefix}:sha256:{digest}"


def _finite_json(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return "nonfinite"
    if isinstance(value, Mapping):
        return {k: _finite_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite_json(v) for v in value]
    return value


def normalize_scene_state_postcondition_contract(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize one fresh canonical SceneState verification contract.

    Product callers may provide the compact AP1/SC3 predicate shape (including the
    optional ``kind=scene_state_predicate`` marker) or the verification-fact shape
    used by reviewed learned capabilities.  Both become the exact same source-
    neutral predicate language before any observation is requested.
    """

    if not isinstance(payload, Mapping):
        raise SceneStatePostconditionVerificationError(
            "SCENE_POSTCONDITION_TYPED_OBJECT_REQUIRED"
        )
    data = dict(payload)
    allowed = {
        "kind",
        "schema",
        "subject",
        "fact_key",
        "scene_path",
        "operator",
        "expected",
        "require_fresh",
        "settle_seconds",
        "verification_policy",
        "scope",
    }
    unknown = sorted(str(key) for key in set(data) - allowed)
    if unknown:
        raise SceneStatePostconditionVerificationError(
            "SCENE_POSTCONDITION_ADDITIONAL_FIELD",
            ",".join(unknown),
        )
    kind = str(data.get("kind", "") or "").strip()
    if kind and kind != "scene_state_predicate":
        raise SceneStatePostconditionVerificationError(
            "SCENE_POSTCONDITION_KIND_UNSUPPORTED", kind
        )

    schema = str(data.get("schema", "") or "").strip()
    if schema and schema != "learned_capability_semantic_predicate_v0_1":
        raise SceneStatePostconditionVerificationError(
            "SCENE_POSTCONDITION_SCHEMA_UNSUPPORTED", schema
        )
    subject = str(data.get("subject", "") or "").strip()
    if subject and subject != "scene_state":
        raise SceneStatePostconditionVerificationError(
            "SCENE_POSTCONDITION_SUBJECT_UNSUPPORTED", subject
        )

    compact = {
        "scene_path": data.get("scene_path"),
        "operator": data.get("operator"),
        "expected": deepcopy(data.get("expected")),
        "require_fresh": data.get("require_fresh", True),
        "settle_seconds": data.get("settle_seconds", 0.0),
        "scope": data.get("scope", "scene"),
    }
    if "verification_policy" in data:
        compact["verification_policy"] = data["verification_policy"]
    try:
        fact = normalize_scene_state_verification(compact)
    except LearnedCapabilitySemanticContractError as exc:
        raise SceneStatePostconditionVerificationError(
            "SCENE_POSTCONDITION_CONTRACT_INVALID", str(exc)
        ) from exc
    predicate = fact.predicate
    if predicate.scope == "bound_target" and fact.verification_policy.get("alternatives"):
        raise SceneStatePostconditionVerificationError("SCENE_POSTCONDITION_TARGET_ALTERNATIVE_NOT_INSTANCE_PROOF")
    if any(p.get("scope", "scene") != "scene" for key in ("preconditions", "availability")
           for p in fact.verification_policy.get(key, [])):
        raise SceneStatePostconditionVerificationError("SCENE_POSTCONDITION_POLICY_SCENE_GATE_REQUIRED")
    if predicate.require_fresh is not True:
        raise SceneStatePostconditionVerificationError(
            "SCENE_POSTCONDITION_FRESHNESS_REQUIRED"
        )
    return {
        "scene_path": predicate.scene_path,
        "operator": predicate.operator,
        "expected": deepcopy(predicate.expected),
        "require_fresh": True,
        "settle_seconds": float(fact.settle_seconds),
        **({"scope": predicate.scope} if predicate.scope != "scene" else {}),
        **({"verification_policy": deepcopy(dict(fact.verification_policy))} if fact.verification_policy else {}),
    }


def scene_state_postcondition_contract_ref(payload: Mapping[str, Any]) -> str:
    return _sha256_ref(
        "scene-state-postcondition",
        normalize_scene_state_postcondition_contract(payload),
    )


def read_scene_path(scene_state: Mapping[str, Any], scene_path: str) -> tuple[bool, Any]:
    current: Any = scene_state
    for segment in [item for item in str(scene_path or "").split(".") if item]:
        if not isinstance(current, Mapping) or segment not in current:
            return False, None
        current = current[segment]
    return True, current


def read_postcondition_value(scene: Mapping[str, Any], contract: Mapping[str, Any],
                             bound_target: Mapping[str, Any] | None = None) -> tuple[bool, Any, dict[str, Any]]:
    """Use Layer6N identity semantics; only formal current Track evidence can rebind.

    An absent detection is UNKNOWN, never proof of death/disappearance. A global
    value with the same path cannot substitute for a missing entity attribute.
    """
    if contract.get("scope", "scene") == "scene":
        found, value = read_scene_path(scene, str(contract["scene_path"]))
        return found, value, {}
    from automation_studio.target_bound_semantics import rebind_temporal_target, verification_observation
    rebound = rebind_temporal_target(scene, bound_target or {})
    observation = verification_observation(scene, {"scope": "bound_target", "path": contract["scene_path"]},
                                         bound_target=rebound)
    if not (observation.lineage_compatible and observation.target_present and observation.target_visible):
        raise ValueError("TARGET_CURRENT_INSTANCE_EVIDENCE_REQUIRED")
    return observation.path_present, observation.value, rebound


def is_scene_transition_operator(operator: str) -> bool:
    return str(operator or "") in CANONICAL_SCENE_TRANSITION_OPERATORS


def scene_state_predicate_satisfied(operator: str, actual: Any, expected: Any) -> bool:
    operator = str(operator or "")
    if operator.startswith("delta_"):
        operator = operator[6:]
    if isinstance(actual, float) and not math.isfinite(actual):
        return False
    if operator in {"eq", "ne"} and isinstance(expected, bool) and not isinstance(actual, bool):
        return False
    numeric_expected = isinstance(expected, (int, float)) and not isinstance(expected, bool)
    if operator in {"gt", "gte", "lt", "lte"} or (operator in {"eq", "ne"} and numeric_expected):
        if not numeric_expected or isinstance(actual, bool) or not isinstance(actual, (int, float)) or not math.isfinite(actual) or not math.isfinite(expected):
            return False
    if operator == "eq":
        return actual == expected
    if operator == "ne":
        return actual != expected
    if operator == "truthy":
        return bool(actual)
    if operator == "falsy":
        return not bool(actual)
    if operator == "within_radius_2d":
        return euclidean_within_radius_2d(actual, expected)
    try:
        left = float(actual)
        right = float(expected)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(left) or not math.isfinite(right):
        return False
    if operator == "gt":
        return left > right
    if operator == "gte":
        return left >= right
    if operator == "lt":
        return left < right
    if operator == "lte":
        return left <= right
    return False


class SceneStatePostconditionVerifier:
    """Verify one typed postcondition through the existing Resident host only."""

    direct_capture_authority = False
    direct_input_authority = False
    direct_runner_authority = False
    runtime_plan_authority = False
    learning_mutation_authority = False
    second_capture_producer = False
    second_runner = False
    automatic_retry = False

    def __init__(
        self,
        resident_host: Any,
        *,
        now_ms: NowMs | None = None,
        sleep_fn: SleepFn | None = None,
        monotonic_fn: MonotonicFn | None = None,
        host_handoff_timeout_ms: int = DEFAULT_HOST_HANDOFF_TIMEOUT_MS,
        cancel_requested: Callable[[], bool] | None = None,
        on_confirmed_scene: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> None:
        if isinstance(host_handoff_timeout_ms, bool):
            raise SceneStatePostconditionVerificationError(
                "SCENE_POSTCONDITION_HANDOFF_TIMEOUT_INVALID"
            )
        timeout_ms = int(host_handoff_timeout_ms)
        if timeout_ms < 1 or timeout_ms > MAX_HOST_HANDOFF_TIMEOUT_MS:
            raise SceneStatePostconditionVerificationError(
                "SCENE_POSTCONDITION_HANDOFF_TIMEOUT_INVALID"
            )
        self._host = resident_host
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._sleep = sleep_fn or time.sleep
        self._monotonic = monotonic_fn or time.monotonic
        self._handoff_timeout_ms = timeout_ms
        self._cancel_requested = cancel_requested or (lambda: False)
        self._on_confirmed_scene = on_confirmed_scene

    def status(self) -> dict[str, Any]:
        return {
            "schema": SCENE_STATE_POSTCONDITION_SCHEMA,
            "contract": SCENE_STATE_POSTCONDITION_CONTRACT,
            "available": True,
            "source_neutral": True,
            "typed_scene_state_contract": True,
            "fresh_observation_required": True,
            "scalar_transition_supported": True,
            "transition_operators": sorted(CANONICAL_SCENE_TRANSITION_OPERATORS),
            "transition_baseline_fresh_required": True,
            "exact_source_run_terminal_handoff_required": True,
            "post_observation_run_lineage_recheck": True,
            "direct_capture_authority": False,
            "direct_input_authority": False,
            "direct_runner_authority": False,
            "runtime_plan_authority": False,
            "learning_mutation_authority": False,
            "second_capture_producer": False,
            "second_runner": False,
            "automatic_retry": False,
            "bounded_observation_accumulation": True,
        }

    @staticmethod
    def _health_dict(value: Any) -> dict[str, Any]:
        if hasattr(value, "to_dict") and callable(value.to_dict):
            value = value.to_dict()
        if isinstance(value, Mapping):
            return dict(value)
        return {
            "active_run_id": str(getattr(value, "active_run_id", "") or ""),
            "last_terminal_run_id": str(
                getattr(value, "last_terminal_run_id", "") or ""
            ),
        }

    @staticmethod
    def _observation_dict(value: Any) -> dict[str, Any]:
        if hasattr(value, "to_dict") and callable(value.to_dict):
            value = value.to_dict()
        if isinstance(value, Mapping):
            return dict(value)
        return {
            "ok": bool(getattr(value, "ok", False)),
            "reason": str(getattr(value, "reason", "") or ""),
            "observation_session_id": str(
                getattr(value, "observation_session_id", "") or ""
            ),
            "source_blueprint_path": str(
                getattr(value, "source_blueprint_path", "") or ""
            ),
            "observed_at_ms": int(getattr(value, "observed_at_ms", 0) or 0),
            "scene_state": deepcopy(dict(getattr(value, "scene_state", {}) or {})),
            "session_summary": dict(getattr(value, "session_summary", {}) or {}),
        }

    @staticmethod
    def application_boundary(resident_host: Any) -> dict[str, Any]:
        """Read the existing Resident lineage before observing; allocate no owner."""
        health = SceneStatePostconditionVerifier._health_dict(resident_host.health())
        if health.get("active_run_id"):
            raise SceneStatePostconditionVerificationError("CAUSAL_BASELINE_APPLICATION_BUSY")
        return {key: health.get(key) for key in ("process_id", "host_epoch", "last_terminal_run_id")}

    @staticmethod
    def revalidate_application_boundary(resident_host: Any, boundary: Mapping[str, Any]) -> None:
        """Read-only admission hook. It must never observe, execute or actuate."""
        health = SceneStatePostconditionVerifier._health_dict(resident_host.health())
        if any(health.get(key) != value for key, value in boundary.items()):
            raise SceneStatePostconditionVerificationError("CAUSAL_INTERVENING_APPLICATION_RUN")

    @staticmethod
    def observation_context(resident_host: Any) -> dict[str, Any]:
        """Pin existing product facts, not session-local counters or new authority."""
        snapshot_fn = getattr(resident_host, "environment_snapshot", None)
        if not callable(snapshot_fn):
            return {}
        snapshot = snapshot_fn()
        if hasattr(snapshot, "to_dict"):
            snapshot = snapshot.to_dict()
        lineage = snapshot.get("window_target_lineage", {})
        return {
            "source_blueprint_path": snapshot.get("source_blueprint_path", ""),
            "source_identity": deepcopy(snapshot.get("configured_source_identity", {})),
            "target": {k: lineage[k] for k in ("status", "active_profile_id", "binding_generation",
                "window_generation", "runtime_lease_id", "runtime_hwnd", "runtime_pid") if k in lineage},
        }

    def _wait_interval(self, seconds: float, deadline: float) -> None:
        until = min(deadline, self._monotonic() + seconds)
        while not self._cancel_requested() and self._monotonic() < until:
            self._sleep(max(0.0, min(0.05, until - self._monotonic())))

    def _failure(
        self,
        reason: str,
        *,
        run_id: str,
        contract: Mapping[str, Any] | None = None,
        diagnostics: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        normalized = dict(contract or {})
        return {
            "schema": SCENE_STATE_POSTCONDITION_SCHEMA,
            "contract": SCENE_STATE_POSTCONDITION_CONTRACT,
            "observed": False,
            "outcome": "OBSERVATION_UNCERTAIN",
            "reason": str(reason),
            "source_run_id": str(run_id),
            "verification_contract": deepcopy(normalized),
            "verification_contract_ref": (
                scene_state_postcondition_contract_ref(normalized) if normalized else ""
            ),
            "fresh_observation": False,
            "scene_state": {},
            "evidence_refs": [],
            "diagnostics": dict(diagnostics or {}),
            "source_neutral": True,
            "direct_capture_authority": False,
            "direct_input_authority": False,
            "direct_runner_authority": False,
            "runtime_plan_authority": False,
            "learning_mutation_authority": False,
            "second_capture_producer": False,
            "second_runner": False,
            "automatic_retry": False,
        }

    def verify(self, payload: Mapping[str, Any], *, _deadline: float | None = None) -> dict[str, Any]:
        result = self._verify(payload, _deadline=_deadline)
        retain = getattr(self._host, "_retain_postcondition_evidence", None)
        if callable(retain) and result.get("causal_verification"):
            try:
                retain(self, payload, result)
            except ValueError as exc:
                return self._failure(str(exc), run_id=str(result.get("source_run_id", "")),
                    contract=result.get("verification_contract"))
        return result

    def _verify(self, payload: Mapping[str, Any], *, _deadline: float | None = None) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            return self._failure(
                "SCENE_POSTCONDITION_REQUEST_INVALID",
                run_id="",
            )
        run = payload.get("run") if isinstance(payload.get("run"), Mapping) else {}
        run_id = str(run.get("run_id", "") or "").strip()
        if not run_id:
            return self._failure(
                "SCENE_POSTCONDITION_SOURCE_RUN_ID_REQUIRED",
                run_id="",
            )
        raw_contract = payload.get("expected_postcondition")
        if not isinstance(raw_contract, Mapping) or not raw_contract:
            return self._failure(
                "SCENE_POSTCONDITION_TYPED_CONTRACT_REQUIRED",
                run_id=run_id,
            )
        try:
            contract = normalize_scene_state_postcondition_contract(raw_contract)
        except SceneStatePostconditionVerificationError as exc:
            return self._failure(
                exc.code,
                run_id=run_id,
                diagnostics={"detail": exc.detail},
            )

        if contract.get("verification_policy"):
            return self._verify_temporal(payload, contract, run_id)

        transition = is_scene_transition_operator(str(contract.get("operator", "") or ""))
        baseline_scene: dict[str, Any] = {}
        baseline_found = False
        baseline_actual: Any = None
        baseline_hash = ""
        raw_baseline = payload.get("before_scene_state")
        if isinstance(raw_baseline, Mapping):
            baseline_scene = deepcopy(dict(raw_baseline))
        if baseline_scene.get("fresh") is not True:
            return self._failure("SCENE_POSTCONDITION_CAUSAL_FRESH_BASELINE_REQUIRED", run_id=run_id, contract=contract)
        try:
            baseline_found, baseline_actual, before_target = read_postcondition_value(
                baseline_scene, contract, payload.get("bound_target"))
        except ValueError as exc:
            return self._failure("SCENE_POSTCONDITION_BOUND_TARGET_BASELINE_INVALID", run_id=run_id,
                                 contract=contract, diagnostics={"target_reason": str(exc)})
        baseline_hash = "sha256:" + sha256(_canonical_json(_finite_json(baseline_scene)).encode("utf-8")).hexdigest()
        if transition:
            raw_baseline = payload.get("before_scene_state")
            if not isinstance(raw_baseline, Mapping) or not raw_baseline:
                return self._failure(
                    "SCENE_POSTCONDITION_TRANSITION_BASELINE_REQUIRED",
                    run_id=run_id,
                    contract=contract,
                )
            baseline_scene = deepcopy(dict(raw_baseline))
            if baseline_scene.get("fresh") is not True:
                return self._failure(
                    "SCENE_POSTCONDITION_TRANSITION_BASELINE_NOT_FRESH",
                    run_id=run_id,
                    contract=contract,
                )
            # The scoped value above is the sole baseline; do not fall back to
            # a scene-wide meter while checking numeric transition types.
            if not baseline_found:
                return self._failure(
                    "SCENE_POSTCONDITION_TRANSITION_BASELINE_PATH_REQUIRED",
                    run_id=run_id,
                    contract=contract,
                    diagnostics={"scene_path": str(contract["scene_path"])},
                )
            if (
                isinstance(baseline_actual, bool)
                or not isinstance(baseline_actual, (int, float))
                or not math.isfinite(baseline_actual)
            ):
                return self._failure(
                    "SCENE_POSTCONDITION_TRANSITION_BASELINE_NUMERIC_REQUIRED",
                    run_id=run_id,
                    contract=contract,
                    diagnostics={"actual_type": type(baseline_actual).__name__},
                )
            baseline_hash = "sha256:" + sha256(
                _canonical_json(_finite_json(baseline_scene)).encode("utf-8")
            ).hexdigest()

        deadline = self._monotonic() + self._handoff_timeout_ms / 1000.0
        if _deadline is not None:
            deadline = min(deadline, _deadline)
        while True:
            if self._cancel_requested() or (_deadline is not None and self._monotonic() >= deadline):
                return self._failure("SCENE_POSTCONDITION_VERIFICATION_INTERRUPTED", run_id=run_id, contract=contract)
            before_health = self._health_dict(self._host.health())
            active_run_id = str(before_health.get("active_run_id", "") or "")
            last_terminal_run_id = str(
                before_health.get("last_terminal_run_id", "") or ""
            )
            if active_run_id and active_run_id != run_id:
                return self._failure(
                    "SCENE_POSTCONDITION_DIFFERENT_RUN_ACTIVE",
                    run_id=run_id,
                    contract=contract,
                    diagnostics={
                        "active_run_id": active_run_id,
                        "last_terminal_run_id": last_terminal_run_id,
                    },
                )
            if not active_run_id:
                if last_terminal_run_id != run_id:
                    return self._failure(
                        "SCENE_POSTCONDITION_SOURCE_RUN_LINEAGE_LOST",
                        run_id=run_id,
                        contract=contract,
                        diagnostics={"last_terminal_run_id": last_terminal_run_id},
                    )
                break
            if self._monotonic() >= deadline:
                return self._failure(
                    "SCENE_POSTCONDITION_HOST_HANDOFF_TIMEOUT",
                    run_id=run_id,
                    contract=contract,
                    diagnostics={
                        "active_run_id": active_run_id,
                        "last_terminal_run_id": last_terminal_run_id,
                    },
                )
            self._sleep(0.01)

        # Read the existing application owner's terminal record, never a caller's
        # completion boolean. This adds no completed-run store or run authority.
        snapshot_fn = getattr(self._host, "snapshot", None)
        terminal = snapshot_fn(run_id) if callable(snapshot_fn) else None
        receipt = dict(getattr(terminal, "receipt_summary", ()) or ())
        if (getattr(terminal, "run_id", "") != run_id or not getattr(terminal, "terminal", False)
            or receipt.get("run_id") != run_id or receipt.get("runner_run_id") != run_id
            or receipt.get("runner_started") is not True or receipt.get("identity_match") is not True
            or receipt.get("run_state") in {"cancelled", "stopped", "timed_out", "timeout"}
            or self._cancel_requested()):
            return self._failure("SCENE_POSTCONDITION_CAUSAL_TERMINAL_RUN_REQUIRED", run_id=run_id, contract=contract)

        settle_seconds = float(contract.get("settle_seconds", 0.0) or 0.0)
        if settle_seconds > 0.0:
            self._wait_interval(settle_seconds, self._monotonic() + settle_seconds)
        if self._cancel_requested():
            return self._failure("SCENE_POSTCONDITION_VERIFICATION_INTERRUPTED", run_id=run_id, contract=contract)

        try:
            observed_raw = self._host.observe_environment_fresh_once()
        except Exception as exc:
            return self._failure(
                "SCENE_POSTCONDITION_FRESH_OBSERVATION_FAILED",
                run_id=run_id,
                contract=contract,
                diagnostics={"error_type": type(exc).__name__, "error": str(exc)},
            )
        observation = self._observation_dict(observed_raw)
        if observation.get("ok") is not True:
            return self._failure(
                "SCENE_POSTCONDITION_FRESH_OBSERVATION_UNAVAILABLE",
                run_id=run_id,
                contract=contract,
                diagnostics={
                    "observation_reason": str(observation.get("reason", "") or "")
                },
            )

        after_health = self._health_dict(self._host.health())
        active_after = str(after_health.get("active_run_id", "") or "")
        last_terminal_after = str(
            after_health.get("last_terminal_run_id", "") or ""
        )
        if active_after or last_terminal_after != run_id:
            return self._failure(
                "SCENE_POSTCONDITION_SOURCE_RUN_LINEAGE_CHANGED_DURING_OBSERVATION",
                run_id=run_id,
                contract=contract,
                diagnostics={
                    "active_run_id": active_after,
                    "last_terminal_run_id": last_terminal_after,
                },
            )

        scene_state = observation.get("scene_state")
        if not isinstance(scene_state, Mapping):
            return self._failure(
                "SCENE_POSTCONDITION_SCENE_STATE_REQUIRED",
                run_id=run_id,
                contract=contract,
            )
        scene = deepcopy(dict(scene_state))
        if scene.get("fresh") is not True:
            return self._failure("SCENE_POSTCONDITION_SCENE_STATE_NOT_FRESH", run_id=run_id, contract=contract)
        # Non-finite observation values are diagnostic failures, never numbers or zero.
        try:
            found, after_actual, after_target = read_postcondition_value(scene, contract, before_target)
        except ValueError as exc:
            return self._failure("SCENE_POSTCONDITION_BOUND_TARGET_POST_INVALID", run_id=run_id,
                                 contract=contract, diagnostics={"target_reason": str(exc)})
        comparison_actual: Any = after_actual
        transition_delta: float | None = None
        value_valid = bool(found)
        if transition and found:
            if isinstance(after_actual, bool) or not isinstance(after_actual, (int, float)) or not math.isfinite(after_actual):
                value_valid = False
            else:
                transition_delta = float(after_actual) - float(baseline_actual)
                comparison_actual = transition_delta
                if not math.isfinite(transition_delta):
                    value_valid = False
                    transition_delta = None
                    comparison_actual = None
        if isinstance(after_actual, float) and not math.isfinite(after_actual):
            value_valid = False
        if contract["operator"] in {"gt", "gte", "lt", "lte"}:
            value_valid = value_valid and not isinstance(after_actual, bool) and isinstance(after_actual, (int, float))
        if contract["operator"] in {"eq", "ne"} and isinstance(contract.get("expected"), bool):
            value_valid = value_valid and isinstance(after_actual, bool)
        if contract["operator"] in {"eq", "ne"} and isinstance(contract.get("expected"), (int, float)) and not isinstance(contract.get("expected"), bool):
            value_valid = value_valid and not isinstance(after_actual, bool) and isinstance(after_actual, (int, float))
        truthiness = contract["operator"] in {"truthy", "falsy"}
        if truthiness:
            # These predicates have no expected literal. Require present values
            # of the same observed type, rather than comparing that type to None.
            value_valid = value_valid and after_actual is not None
        satisfied = bool(
            value_valid
            and scene_state_predicate_satisfied(
                str(contract["operator"]),
                comparison_actual,
                contract.get("expected"),
            )
        )
        current_terminal = snapshot_fn(run_id)
        current_receipt = dict(getattr(current_terminal, "receipt_summary", ()) or ())
        try:
            current_context = self.observation_context(self._host)
        except Exception:
            return self._failure("SCENE_POSTCONDITION_PRODUCT_CONTEXT_UNAVAILABLE", run_id=run_id, contract=contract)
        boundary = causal_scene_boundary(baseline_scene, scene, run_id=run_id,
            action_id=run_id, action_started_monotonic=receipt.get("run_started_monotonic", 0.0),
            interrupted=bool(self._cancel_requested() or current_receipt != receipt),
            before_context=payload.get("before_observation_context"),
            after_context=current_context, now_monotonic=self._monotonic())
        pinned_context = payload.get("before_observation_context") or {}
        observed_source = {"source_blueprint_path": observation.get("source_blueprint_path", ""),
            "source_identity": observation.get("session_summary", {}).get("source_identity", {})}
        if any(pinned_context.get(key) and observed_source[key] != pinned_context[key] for key in observed_source):
            boundary.update(admissible=False, reason="CAUSAL_OBSERVATION_SOURCE_CHANGED")
        proof = causal_effect_verdict(boundary,
            before_satisfied=scene_state_predicate_satisfied(str(contract["operator"]),
                0.0 if transition else baseline_actual, contract.get("expected")) if baseline_found else False,
            after_satisfied=satisfied, values_observed=bool(baseline_found and value_valid
                and effect_value_observed(baseline_actual,
                    0.0 if transition else after_actual if truthiness else contract.get("expected"))), effect_contract=contract)
        satisfied = proof["outcome"] == "CONFIRMED"
        if satisfied and self._on_confirmed_scene is not None:
            self._on_confirmed_scene(deepcopy(scene))
        scene_hash = "sha256:" + sha256(
            _canonical_json(_finite_json(scene)).encode("utf-8")
        ).hexdigest()
        observation_identity = {
            "source_run_id": run_id,
            "observation_session_id": str(
                observation.get("observation_session_id", "") or ""
            ),
            "source_blueprint_path": str(
                observation.get("source_blueprint_path", "") or ""
            ),
            "observed_at_ms": int(observation.get("observed_at_ms", 0) or 0),
            "scene_frame_id": str(scene.get("frame_id", "") or ""),
            "scene_observed_at_ms": int(scene.get("observed_at_ms", 0) or 0),
            "scene_state_sha256": scene_hash,
            "transition": bool(transition),
            "baseline_scene_frame_id": (
                str(baseline_scene.get("frame_id", "") or "")
            ),
            "baseline_scene_observed_at_ms": (
                int(baseline_scene.get("observed_at_ms", 0) or 0)
            ),
            "baseline_scene_state_sha256": baseline_hash,
            "source_identity": deepcopy(observation.get("session_summary", {}).get("source_identity", {})),
            **({"bound_target_before": before_target, "bound_target_after": after_target}
               if contract.get("scope") == "bound_target" else {}),
        }
        evidence_ref = _sha256_ref(
            "scene-state-postcondition-observation",
            observation_identity,
        )
        return {
            "schema": SCENE_STATE_POSTCONDITION_SCHEMA,
            "contract": SCENE_STATE_POSTCONDITION_CONTRACT,
            "observed": satisfied,
            "outcome": "CONFIRMED" if satisfied else ("NOT_OBSERVED" if proof["outcome"] == "REJECTED" else "OBSERVATION_UNCERTAIN"),
            "reason": (
                "SCENE_POSTCONDITION_OBSERVED"
                if satisfied
                else ("SCENE_POSTCONDITION_NOT_OBSERVED" if proof["outcome"] == "REJECTED" else proof["reason"])
            ),
            "source_run_id": run_id,
            "verification_contract": deepcopy(contract),
            "verification_contract_ref": scene_state_postcondition_contract_ref(contract),
            "scene_path": str(contract["scene_path"]),
            "operator": str(contract["operator"]),
            "expected": deepcopy(contract.get("expected")),
            "actual": _finite_json(comparison_actual),
            "before_actual": deepcopy(baseline_actual) if transition else None,
            "after_actual": _finite_json(after_actual),
            "transition_delta": transition_delta,
            "transition": bool(transition),
            "path_found": bool(found and (baseline_found if transition else True)),
            "fresh_observation": True,
            "scene_state": _finite_json(scene),
            "observation_identity": observation_identity,
            "evidence_refs": [evidence_ref],
            "causal_verification": proof,
            "diagnostics": {
                "host_terminal_handoff_completed": True,
                "post_observation_run_lineage_rechecked": True,
                "require_fresh": True,
                "settle_seconds": settle_seconds,
                "transition": bool(transition),
                "transition_baseline_required": bool(transition),
                "transition_baseline_fresh": (
                    baseline_scene.get("fresh") is True if transition else False
                ),
            },
            "source_neutral": True,
            "direct_capture_authority": False,
            "direct_input_authority": False,
            "direct_runner_authority": False,
            "runtime_plan_authority": False,
            "learning_mutation_authority": False,
            "second_capture_producer": False,
            "second_runner": False,
            "automatic_retry": False,
        }

    @staticmethod
    def precondition_error(contract: Mapping[str, Any], scene: Mapping[str, Any]) -> str:
        """Same typed predicate authority, used again at the last pre-submit boundary."""
        policy = contract.get("verification_policy", {})
        for predicate in [*policy.get("preconditions", []), *policy.get("availability", [])]:
            found, actual = read_scene_path(scene, predicate["scene_path"])
            if scene.get("fresh") is not True or not found or not scene_state_predicate_satisfied(predicate["operator"], actual, predicate.get("expected")):
                return "SCENE_POSTCONDITION_PRECONDITION_NOT_SATISFIED:" + predicate["scene_path"]
        return ""

    def _verify_temporal(self, payload: Mapping[str, Any], contract: dict[str, Any], run_id: str) -> dict[str, Any]:
        policy = contract["verification_policy"]
        raw_baseline = payload.get("before_scene_state")
        baseline = dict(raw_baseline) if isinstance(raw_baseline, Mapping) else {}
        precondition_error = self.precondition_error(contract, baseline)
        if precondition_error:
            return self._failure(precondition_error, run_id=run_id, contract=contract)
        if policy["alternatives"] and baseline.get("fresh") is not True:
            return self._failure("SCENE_POSTCONDITION_TRANSITION_BASELINE_NOT_FRESH", run_id=run_id, contract=contract)
        # Each sample uses the same exact-run handoff/fresh-observe implementation.
        # Alternative predicates inspect that very SceneState, never another capture.
        single = {k: deepcopy(v) for k, v in contract.items() if k != "verification_policy"}
        single["settle_seconds"] = 0.0
        started = self._monotonic()
        window_ms = policy["verification_window_ms"]
        remaining_budget_ms = payload.get("remaining_verification_budget_ms")
        if isinstance(remaining_budget_ms, int) and not isinstance(remaining_budget_ms, bool):
            window_ms = min(window_ms, max(0, remaining_budget_ms))
        end = started + window_ms / 1000.0
        settle = contract["settle_seconds"]
        if settle:
            self._wait_interval(settle, end)
        streaks = [0] * (1 + len(policy["alternatives"]))
        peaks = [0] * len(streaks)
        branch_usable = [0] * len(streaks)
        samples: list[dict[str, Any]] = []
        refs: list[str] = []
        seen: set[tuple[Any, ...]] = set()
        baseline_manifest = baseline.get("perception", {}).get("frame_manifest", {})
        generation_keys = ("source_generation", "backend_generation", "device_generation", "window_generation", "coordinate_space")
        baseline_metadata = baseline_manifest.get("metadata", {})
        expected_context = dict(payload.get("before_observation_context") or {})
        source_identity: dict[str, Any] | None = None
        result: dict[str, Any] = {}
        usable = 0
        outcome = "OBSERVATION_UNCERTAIN"
        stop_reason = ""
        selected_branch: int | None = None
        for _ in range(64):
            if self._cancel_requested():
                stop_reason = "SCENE_POSTCONDITION_VERIFICATION_CANCELLED"
                break
            if self._monotonic() >= end:
                break
            sample = self.verify({**payload, "expected_postcondition": single}, _deadline=end)
            if self._cancel_requested():
                stop_reason = "SCENE_POSTCONDITION_VERIFICATION_CANCELLED"
                break
            reason = str(sample.get("reason", ""))
            if any(tag in reason for tag in ("LINEAGE", "DIFFERENT_RUN", "BASELINE", "INTERRUPTED", "BOUND_TARGET")):
                stop_reason = reason
                break
            if self._monotonic() > end:
                # Keep the last in-window evidence and branch counts intact.
                break
            result = sample
            scene = result.get("scene_state", {})
            manifest = scene.get("perception", {}).get("frame_manifest", {})
            metadata = manifest.get("metadata", {})
            observation_identity = result.get("observation_identity", {})
            current_source = {k: observation_identity.get(k) for k in ("source_blueprint_path", "source_identity")}
            if source_identity is None and result.get("fresh_observation"):
                source_identity = current_source
            if source_identity is not None and result.get("fresh_observation") and current_source != source_identity:
                stop_reason = "SCENE_POSTCONDITION_SOURCE_LINEAGE_CHANGED"
                break
            if expected_context:
                try:
                    current_context = self.observation_context(self._host)
                except Exception:
                    stop_reason = "SCENE_POSTCONDITION_PRODUCT_CONTEXT_UNAVAILABLE"
                    break
                source_mismatch = bool(result.get("fresh_observation") and any(
                    expected_context.get(k) and current_source.get(k) != expected_context[k]
                    for k in ("source_blueprint_path", "source_identity")))
                if current_context != expected_context or source_mismatch:
                    stop_reason = "SCENE_POSTCONDITION_PRODUCT_CONTEXT_LINEAGE_CHANGED"
                    break
            product_keys = ("product_window_target_profile_id", "product_binding_generation", "product_window_generation")
            has_observation = result.get("fresh_observation") is True
            # A failed observation carries no manifest to compare. The pinned
            # product context still detects a real source/target change above.
            if has_observation and any(k in baseline_metadata and metadata.get(k) != baseline_metadata[k] for k in product_keys):
                stop_reason = "SCENE_POSTCONDITION_GENERATION_CHANGED"
                break
            # FramePool counters are scoped to materialization. ON_DEMAND may
            # rematerialize the same formal source for every fresh observation.
            same_materialization = manifest.get("materialization_id") == baseline_manifest.get("materialization_id")
            if has_observation and same_materialization and any(k in baseline_manifest and manifest.get(k) != baseline_manifest[k] for k in generation_keys):
                stop_reason = "SCENE_POSTCONDITION_GENERATION_CHANGED"
                break
            if has_observation and not same_materialization and baseline_manifest and not expected_context:
                stop_reason = "SCENE_POSTCONDITION_PRODUCT_CONTEXT_REQUIRED"
                break
            frame_id = scene.get("frame_id", manifest.get("frame_id"))
            identity = (manifest.get("materialization_id") or observation_identity.get("observation_session_id"), frame_id)
            # Re-reading a frame is not another confirmation, even if its SceneState timestamp changes.
            fresh = bool(scene.get("fresh") is True and frame_id is not None and identity not in seen
                         and not (same_materialization and frame_id == baseline.get("frame_id")))
            if fresh:
                seen.add(identity)
            gates = []
            for predicate in policy["availability"]:
                found, value = read_scene_path(scene, predicate["scene_path"])
                gates.append({"scene_path": predicate["scene_path"], "found": found, "value": value,
                              "satisfied": found and scene_state_predicate_satisfied(predicate["operator"], value, predicate.get("expected"))})
            boundary = result.get("causal_verification", {})
            causal_admissible = boundary.get("admissible") is True
            primary_usable = fresh and causal_admissible and result.get("outcome") != "OBSERVATION_UNCERTAIN" and all(g["satisfied"] for g in gates)
            primary_confirmed = primary_usable and result.get("observed") is True
            delta = result.get("transition_delta")
            noise_only = delta is not None and abs(delta) <= policy["numeric_deadband"]
            if noise_only:
                primary_confirmed = False
            checks = [(primary_usable, primary_confirmed)]
            branch_proofs = [boundary]
            for predicate in policy["alternatives"]:
                before_found, before = read_scene_path(baseline, predicate["scene_path"])
                found, actual = read_scene_path(scene, predicate["scene_path"])
                valid = fresh and causal_admissible and before_found and before is predicate["before_expected"] and found and isinstance(actual, bool) and all(g["satisfied"] for g in gates)
                alternative_proof = causal_effect_verdict(boundary,
                    before_satisfied=scene_state_predicate_satisfied(predicate["operator"], before, predicate["expected"]),
                    after_satisfied=scene_state_predicate_satisfied(predicate["operator"], actual, predicate["expected"]),
                    values_observed=bool(valid), effect_contract=contract)
                branch_proofs.append(alternative_proof)
                checks.append((valid and alternative_proof["outcome"] != "UNKNOWN", valid and alternative_proof["outcome"] == "CONFIRMED"))
            sample_usable = any(valid for valid, _ in checks)
            usable += int(sample_usable)
            for i, (valid, confirmed) in enumerate(checks):
                branch_usable[i] += int(valid)
                streaks[i] = streaks[i] + 1 if confirmed else 0
                peaks[i] = max(peaks[i], streaks[i])
            samples.append({"frame_id": frame_id, "fresh": fresh, "usable": sample_usable,
                            "before": result.get("before_actual"), "after": result.get("after_actual"), "delta": delta,
                            "noise_only": noise_only, "availability": gates, "reason": reason,
                            "target_presence": [{"scene_path": p["scene_path"], "value": read_scene_path(scene, p["scene_path"])[1]} for p in policy["preconditions"]],
                            "branches": [{"usable": v, "confirmed": c} for v, c in checks]})
            refs.extend(ref for ref in result.get("evidence_refs", []) if ref not in refs)
            for i in range(len(streaks)):
                if branch_usable[i] >= policy["min_usable_samples"] and streaks[i] >= policy["min_confirmations"]:
                    outcome = "CONFIRMED"
                    selected_branch = i
                    result["causal_verification"] = branch_proofs[i]
                    break
            if outcome == "CONFIRMED":
                break
            if self._monotonic() >= end:
                break
            self._wait_interval(policy["sample_interval_ms"] / 1000.0, end)
        if self._cancel_requested():
            outcome = "OBSERVATION_UNCERTAIN"
            stop_reason = "SCENE_POSTCONDITION_VERIFICATION_CANCELLED"
        if (outcome != "CONFIRMED" and not stop_reason and self._monotonic() >= end
                and min(branch_usable) < policy["min_usable_samples"]):
            stop_reason = "SCENE_POSTCONDITION_VERIFICATION_WINDOW_EXHAUSTED"
        if outcome != "CONFIRMED" and not stop_reason and branch_usable[0] >= policy["min_usable_samples"]:
            # Invalid/unfinished explicitly authored alternatives keep the OR result uncertain.
            enough = all(n >= policy["min_usable_samples"] for n in branch_usable)
            # A pending/unavailable last observation cannot establish a negative
            # from earlier usable samples and authorize a second submission.
            if enough and (not policy["availability"] or all(valid for valid, _ in checks)):
                outcome = "NOT_OBSERVED"
        final_reason = stop_reason or {"CONFIRMED": "SCENE_POSTCONDITION_OBSERVED", "NOT_OBSERVED": "SCENE_POSTCONDITION_NOT_OBSERVED", "OBSERVATION_UNCERTAIN": "SCENE_POSTCONDITION_OBSERVATION_UNCERTAIN"}[outcome]
        result = result or self._failure(final_reason, run_id=run_id, contract=contract)
        proof = result.get("causal_verification", {})
        if proof:
            proof = {**proof, "verification_samples_hash": "sha256:" + sha256(
                _canonical_json(_finite_json(samples)).encode("utf-8")).hexdigest(),
                "confirmed_branch": selected_branch}
        if proof and outcome == "OBSERVATION_UNCERTAIN":
            result["causal_verification"] = causal_effect_verdict(
                {**proof, "admissible": False, "reason": final_reason},
                before_satisfied=False, after_satisfied=True, values_observed=False, effect_contract=contract)
        elif proof:
            result["causal_verification"] = causal_effect_verdict(proof,
                before_satisfied=False, after_satisfied=outcome == "CONFIRMED", values_observed=True, effect_contract=contract)
        result.update(observed=outcome == "CONFIRMED", outcome=outcome, reason=final_reason,
                      verification_contract=deepcopy(contract), verification_contract_ref=scene_state_postcondition_contract_ref(contract),
                      evidence_refs=refs, usable_sample_count=usable, confirmation_count=max(peaks),
                      sample_count=len(samples), verification_window_ms=policy["verification_window_ms"],
                      numeric_deadband=policy["numeric_deadband"], confirmed_branch=selected_branch,
                      samples=samples)
        result.setdefault("diagnostics", {}).update(bounded_observation_accumulation=True, action_retry=False,
                     elapsed_ms=max(0.0, (self._monotonic() - started) * 1000),
                     effective_verification_window_ms=window_ms, max_samples=64)
        return result

    __call__ = verify


__all__ = [
    "DEFAULT_HOST_HANDOFF_TIMEOUT_MS",
    "MAX_HOST_HANDOFF_TIMEOUT_MS",
    "SCENE_STATE_POSTCONDITION_CONTRACT",
    "SCENE_STATE_POSTCONDITION_SCHEMA",
    "SceneStatePostconditionVerificationError",
    "SceneStatePostconditionVerifier",
    "normalize_scene_state_postcondition_contract",
    "is_scene_transition_operator",
    "read_scene_path",
    "scene_state_postcondition_contract_ref",
    "scene_state_predicate_satisfied",
]
