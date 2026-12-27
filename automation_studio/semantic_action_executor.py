from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Protocol

from automation_studio.active_goal_dispatch import (
    GOAL_DISPATCH_RECEIPT_SCHEMA,
    RECEIPT_STATUS_FAILED,
    RECEIPT_STATUS_SUCCEEDED,
    RECEIPT_STATUS_TIMEOUT,
    GoalDispatchReceipt,
)
from automation_studio.game_control_profile import GameControlProfile, SemanticControlAction
from automation_studio.action_effect_verification import (
    causal_scene_boundary,
    causal_effect_verdict,
    effect_value_observed,
    scene_age_evidence,
)
from automation_studio.observation_barrier import frame_identity_from_scene_state, identity_mismatch
from automation_studio.target_bound_semantics import (
    TARGET_BOUND_VERIFICATION_SCOPE,
    normalize_semantic_action_target_binding,
    verification_observation,
)

SEMANTIC_ACTION_EXECUTOR_SCHEMA = "semantic_action_executor_result_v0_1"
SEMANTIC_ACTION_EXECUTOR_CONTRACT = "runner_injected_atomic_semantic_action_with_post_observation_verification_v0_1"


class SemanticActionInputSink(Protocol):
    real_input: bool

    def pulse(self, action: SemanticControlAction, duration_ms: int) -> bool:
        ...

    def release_all(self, reason: str) -> bool:
        ...

    @property
    def input_clean(self) -> bool:
        ...

    @property
    def receipts(self) -> list[dict[str, Any]]:
        ...


class SceneStateProvider(Protocol):
    def __call__(self, **kwargs: Any) -> Any:
        ...


@dataclass(frozen=True)
class VerificationSpec:
    path: str
    operator: str = "eq"
    expected: Any = True
    required_fresh: bool = True
    scope: str = "scene"

    @classmethod
    def from_value(cls, value: Any) -> "VerificationSpec":
        if not isinstance(value, dict):
            raise ValueError("verification must be a dict")
        path = str(value.get("path", "") or "").strip()
        operator = str(value.get("operator", "eq") or "eq").strip().lower()
        if not path:
            raise ValueError("verification.path is required")
        if operator not in {"eq", "ne", "gt", "gte", "lt", "lte", "changed", "truthy", "falsy", "gt_before", "lt_before"}:
            raise ValueError(f"unsupported verification operator: {operator}")
        scope = str(value.get("scope", "scene") or "scene").strip().lower()
        if scope not in {"scene", TARGET_BOUND_VERIFICATION_SCOPE}:
            raise ValueError(f"unsupported verification scope: {scope}")
        return cls(
            path=path,
            operator=operator,
            expected=value.get("expected", True),
            required_fresh=bool(value.get("required_fresh", True)),
            scope=scope,
        )


@dataclass
class SemanticActionExecutionResult:
    ok: bool
    outcome: str
    semantic_action: str
    input_ok: bool
    verification_ok: bool
    input_clean: bool
    before_value: Any = None
    after_value: Any = None
    before_scene: dict[str, Any] = field(default_factory=dict)
    after_scene: dict[str, Any] = field(default_factory=dict)
    detail: str = ""
    diagnostics: dict[str, Any] = field(default_factory=dict)
    causal_verification: dict[str, Any] = field(default_factory=dict)
    schema_version: str = SEMANTIC_ACTION_EXECUTOR_SCHEMA
    contract: str = SEMANTIC_ACTION_EXECUTOR_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "outcome": str(self.outcome),
            "semantic_action": str(self.semantic_action),
            "input_ok": bool(self.input_ok),
            "verification_ok": bool(self.verification_ok),
            "input_clean": bool(self.input_clean),
            "before_value": self.before_value,
            "after_value": self.after_value,
            "before_scene": dict(self.before_scene),
            "after_scene": dict(self.after_scene),
            "detail": str(self.detail),
            "diagnostics": dict(self.diagnostics),
            "causal_verification": dict(self.causal_verification),
            "schema_version": self.schema_version,
            "contract": self.contract,
        }


def _scene_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        if isinstance(value.get("scene_state"), dict):
            return dict(value["scene_state"])
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        return dict(payload) if isinstance(payload, dict) else {}
    return {}


def _read_path(payload: Any, path: str) -> Any:
    current = payload
    for part in str(path or "").split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


def _fresh(scene: dict[str, Any], *, now_ms: int) -> bool:
    # Reuse the verifier's producer-time contract before any input is issued.
    return scene_age_evidence(scene, now_monotonic=now_ms / 1000.0)["is_current"]


def _input_receipt_checkpoint(input_sink: SemanticActionInputSink) -> int:
    """Return an absolute receipt checkpoint without copying lifetime history when supported."""

    raw_count = getattr(input_sink, "receipt_count", None)
    try:
        if raw_count is not None:
            return max(0, int(raw_count))
    except (TypeError, ValueError):
        pass
    try:
        return len(list(getattr(input_sink, "receipts", []) or []))
    except Exception:
        return 0


def _input_receipts_since(input_sink: SemanticActionInputSink, checkpoint: int) -> tuple[list[dict[str, Any]], int]:
    """Return only receipts created by this semantic-action invocation.

    Product input adapters may expose an efficient ``receipts_since`` method.
    Legacy/test sinks retain compatibility through the old ``receipts``
    property.  Crucially, the GoalDispatchReceipt no longer embeds the entire
    run-lifetime receipt history on every action.
    """

    start = max(0, int(checkpoint or 0))
    raw_slice = getattr(input_sink, "receipts_since", None)
    if callable(raw_slice):
        try:
            items = [dict(item) for item in list(raw_slice(start) or []) if isinstance(item, dict)]
            total = _input_receipt_checkpoint(input_sink)
            return items, max(total, start + len(items))
        except Exception:
            pass
    try:
        all_items = [dict(item) for item in list(getattr(input_sink, "receipts", []) or []) if isinstance(item, dict)]
    except Exception:
        all_items = []
    return all_items[start:], len(all_items)


def _compare(spec: VerificationSpec, *, before: Any, after: Any) -> bool:
    op = spec.operator
    if op == "eq":
        return after == spec.expected
    if op == "ne":
        return after != spec.expected
    if op == "changed":
        return after != before
    if op == "truthy":
        return bool(after)
    if op == "falsy":
        return not bool(after)
    if op == "gt_before":
        try:
            return float(after) > float(before)
        except (TypeError, ValueError):
            return False
    if op == "lt_before":
        try:
            return float(after) < float(before)
        except (TypeError, ValueError):
            return False
    try:
        left = float(after)
        right = float(spec.expected)
    except (TypeError, ValueError):
        return False
    if op == "gt":
        return left > right
    if op == "gte":
        return left >= right
    if op == "lt":
        return left < right
    if op == "lte":
        return left <= right
    return False


def _evaluate_spec_against_after(
    spec: VerificationSpec,
    before_obs: Any,
    after_scene: dict[str, Any],
    boundary: dict[str, Any],
    *,
    bound_target: dict[str, Any] | None,
) -> tuple[Any, dict[str, Any]]:
    """Evaluate one VerificationSpec across an ordered before/after boundary."""
    after_obs = verification_observation(
        after_scene,
        {"path": spec.path, "scope": spec.scope},
        bound_target=bound_target,
    )
    lineage_ok = bool(
        spec.scope != TARGET_BOUND_VERIFICATION_SCOPE
        or (before_obs.lineage_compatible and after_obs.lineage_compatible)
    )
    expected_obs = (
        0.0
        if spec.operator in {"gt_before", "lt_before", "gt", "gte", "lt", "lte"}
        else before_obs.value
        if spec.operator in {"changed", "truthy", "falsy"}
        else spec.expected
    )
    verdict = causal_effect_verdict(
        boundary,
        before_satisfied=_compare(spec, before=before_obs.value, after=before_obs.value),
        after_satisfied=_compare(spec, before=before_obs.value, after=after_obs.value),
        values_observed=bool(
            before_obs.path_present
            and after_obs.path_present
            and lineage_ok
            and effect_value_observed(before_obs.value, expected_obs)
            and effect_value_observed(after_obs.value, expected_obs)
        ),
        effect_contract=asdict(spec),
    )
    return after_obs, verdict


class SemanticActionExecutor:
    """Host-provided atomic semantic action executor.

    The executor receives one explicit DispatchEnvelope from the unique Runner.
    It does not choose goals, build RuntimePlans, arbitrate candidates, or own a
    loop. Physical keys are resolved through GameControlProfile and completion
    is established by a payload-defined post-observation condition.
    """

    def __init__(
        self,
        *,
        profile: GameControlProfile,
        input_sink: SemanticActionInputSink,
        scene_state_provider: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        now_ms: Callable[[], int] | None = None,
        monotonic_fn: Callable[[], float] | None = None,
    ) -> None:
        self.profile = profile
        self.input_sink = input_sink
        self.scene_state_provider = scene_state_provider
        self.sleep_fn = sleep_fn
        self.now_ms = now_ms or (lambda: int(time.monotonic() * 1000))
        self.monotonic = monotonic_fn or time.monotonic
        self.invocation_count = 0

    @property
    def real_input(self) -> bool:
        return bool(getattr(self.input_sink, "real_input", False))

    def _observe(self, *, phase: str, envelope: dict[str, Any]) -> dict[str, Any]:
        if self.scene_state_provider is None:
            return {}
        raw = self.scene_state_provider(phase=phase, envelope=dict(envelope))
        return _scene_dict(raw)

    def __call__(self, *, envelope: dict[str, Any], node: Any, plan: Any, run_control: Any) -> GoalDispatchReceipt:
        self.invocation_count += 1
        dispatch_id = str(envelope.get("dispatch_id", "") or "")
        goal_id = str(envelope.get("goal_id", "") or "")
        intent_id = str(envelope.get("intent_id", "") or "")
        binding_id = str(envelope.get("binding_id", "") or "")
        executor_ref = str(envelope.get("executor_ref", "") or "")
        payload = dict(envelope.get("payload", {}) or {})
        started_at = self.now_ms()
        stage_started_ns = time.perf_counter_ns()
        stage_timing_ms: dict[str, float] = {}
        input_receipt_checkpoint = _input_receipt_checkpoint(self.input_sink)

        if str(envelope.get("task_type", "") or "") != "action" or str(envelope.get("executor_kind", "") or "") != "atomic_executor":
            return GoalDispatchReceipt(
                receipt_id=f"receipt:{dispatch_id}:semantic_action",
                dispatch_id=dispatch_id,
                goal_id=goal_id,
                intent_id=intent_id,
                binding_id=binding_id,
                executor_ref=executor_ref,
                status=RECEIPT_STATUS_FAILED,
                detail="SEMANTIC_ACTION_REQUIRES_ATOMIC_ACTION_BINDING",
                started_at_ms=started_at,
                finished_at_ms=self.now_ms(),
                real_input=False,
                controller_started=False,
                payload={"input_clean": bool(self.input_sink.input_clean)},
                schema_version=GOAL_DISPATCH_RECEIPT_SCHEMA,
            )

        semantic_name = str(payload.get("semantic_action", envelope.get("intent_kind", "")) or "").strip().lower()
        try:
            semantic = SemanticControlAction.parse(semantic_name)
            control_binding = self.profile.resolve(semantic)
            movement_group = payload.get("semantic_actions")
            if movement_group is not None:
                if not isinstance(movement_group, (list, tuple)):
                    raise ValueError("SEMANTIC_MOVEMENT_GROUP_LIST_REQUIRED")
                bindings = self.profile.resolve_movement_group(movement_group)
                movement_group = tuple(b.semantic_action for b in bindings)
                if movement_group[0] != semantic or not callable(getattr(self.input_sink, "pulse_actions", None)):
                    raise ValueError("SEMANTIC_MOVEMENT_GROUP_UNSUPPORTED")
            verification = VerificationSpec.from_value(payload.get("verification"))
            raw_alternates = payload.get("alternate_verifications", ()) or ()
            if raw_alternates and not isinstance(raw_alternates, (list, tuple)):
                raise ValueError("alternate_verifications must be a sequence")
            alternate_verifications = tuple(VerificationSpec.from_value(item) for item in raw_alternates)
            if any(
                alt.scope != verification.scope or alt.required_fresh != verification.required_fresh
                for alt in alternate_verifications
            ):
                raise ValueError("alternate_verifications must match primary scope and freshness")
            concurrent = payload.get('concurrent_action', {})
            concurrent_verification = None
            if concurrent:
                if not isinstance(concurrent, dict):
                    raise ValueError('SEMANTIC_CONCURRENT_ACTION_OBJECT_REQUIRED')
                if not callable(getattr(self.input_sink, 'pulse_actions', None)):
                    raise ValueError('SEMANTIC_CONCURRENT_ACTION_SINK_UNSUPPORTED')
                self.profile.resolve_move_action_composition(movement_group or (semantic,), concurrent['semantic_action'])
                concurrent_verification = VerificationSpec.from_value(concurrent.get('verification'))
                if (not 1 <= int(concurrent.get('press_ms', 0)) <= 10000
                        or not concurrent_verification.required_fresh or concurrent_verification.scope != 'scene'):
                    raise ValueError('SEMANTIC_CONCURRENT_ACTION_CONTRACT_INVALID')
        except (ValueError, KeyError) as exc:
            return GoalDispatchReceipt(
                receipt_id=f"receipt:{dispatch_id}:semantic_action",
                dispatch_id=dispatch_id,
                goal_id=goal_id,
                intent_id=intent_id,
                binding_id=binding_id,
                executor_ref=executor_ref,
                status=RECEIPT_STATUS_FAILED,
                detail=f"SEMANTIC_ACTION_CONFIGURATION_ERROR: {exc}",
                started_at_ms=started_at,
                finished_at_ms=self.now_ms(),
                real_input=False,
                controller_started=False,
                payload={"input_clean": bool(self.input_sink.input_clean)},
                schema_version=GOAL_DISPATCH_RECEIPT_SCHEMA,
            )

        bound_target = normalize_semantic_action_target_binding(payload.get("bound_target"))
        if verification.scope == TARGET_BOUND_VERIFICATION_SCOPE and not bound_target:
            return GoalDispatchReceipt(
                receipt_id=f"receipt:{dispatch_id}:semantic_action",
                dispatch_id=dispatch_id,
                goal_id=goal_id,
                intent_id=intent_id,
                binding_id=binding_id,
                executor_ref=executor_ref,
                status=RECEIPT_STATUS_FAILED,
                detail="SEMANTIC_ACTION_BOUND_TARGET_REQUIRED",
                started_at_ms=started_at,
                finished_at_ms=self.now_ms(),
                real_input=False,
                controller_started=False,
                payload={"input_clean": bool(self.input_sink.input_clean)},
                schema_version=GOAL_DISPATCH_RECEIPT_SCHEMA,
            )

        controller_before_scene = _scene_dict(payload.get("_controller_pre_observed_scene", {}))
        before_scene_reused = bool(controller_before_scene)
        before_observation_started_ns = time.perf_counter_ns()
        before_scene = (
            controller_before_scene
            if before_scene_reused
            else self._observe(phase="before_action", envelope=envelope)
        )
        stage_timing_ms["before_observation_ms"] = max(0.0, (time.perf_counter_ns() - before_observation_started_ns) / 1_000_000.0)
        before_observation = verification_observation(
            before_scene,
            {
                "path": verification.path,
                "scope": verification.scope,
            },
            bound_target=bound_target,
        )
        alternate_before_observations = tuple(
            (
                alt_spec,
                verification_observation(
                    before_scene,
                    {"path": alt_spec.path, "scope": alt_spec.scope},
                    bound_target=bound_target,
                ),
            )
            for alt_spec in alternate_verifications
        )
        before_value = before_observation.value
        before_source_changes = identity_mismatch(
            envelope.get("scene_identity"), frame_identity_from_scene_state(before_scene)
        )
        concurrent_before = verification_observation(before_scene, {'path': concurrent_verification.path}) if concurrent else None
        concurrent_after = None
        concurrent_causal: dict[str, Any] = {}
        concurrent_verified = False
        input_ok = False
        verification_ok = False
        after_scene: dict[str, Any] = {}
        after_value: Any = None
        detail = ""
        status = RECEIPT_STATUS_FAILED
        attempts = max(1, int(payload.get("max_verify_attempts", 6) or 6))
        interval_ms = max(0, int(payload.get("verify_interval_ms", 50) or 50))
        press_ms = max(1, int(payload.get("press_ms", 60) or 60))
        action_started_monotonic = 0.0
        causal_verification: dict[str, Any] = {}
        observation_error: dict[str, Any] = {}
        verification_observations: list[dict[str, Any]] = []
        def interrupted() -> bool:
            snapshot = run_control.snapshot() if run_control is not None else {}
            return bool(snapshot.get("cancel_requested") or snapshot.get("stop_requested")
                        or snapshot.get("state") in {"cancelled", "stopped", "timed_out"})

        try:
            if verification.required_fresh and not _fresh(before_scene, now_ms=self.now_ms()):
                detail = (
                    "SEMANTIC_ACTION_PREOBSERVED_SCENE_STALE"
                    if before_scene_reused
                    else "SEMANTIC_ACTION_BEFORE_SCENE_NOT_FRESH"
                )
            elif before_source_changes:
                detail = "SEMANTIC_ACTION_BEFORE_SCENE_SOURCE_CHANGED"
            elif not before_observation.path_present or any(
                not alt_obs.path_present for _, alt_obs in alternate_before_observations
            ):
                detail = "SEMANTIC_ACTION_VERIFICATION_PATH_UNOBSERVED_BEFORE_INPUT"
            elif concurrent and (not concurrent_before.path_present or concurrent_before.value is None):
                detail = 'SEMANTIC_CONCURRENT_ACTION_VERIFICATION_PATH_UNOBSERVED_BEFORE_INPUT'
            elif verification.scope == TARGET_BOUND_VERIFICATION_SCOPE and not before_observation.lineage_compatible:
                detail = "SEMANTIC_ACTION_BOUND_TARGET_LINEAGE_CHANGED_BEFORE_INPUT"
            elif verification.scope == TARGET_BOUND_VERIFICATION_SCOPE and not before_observation.target_present:
                detail = "SEMANTIC_ACTION_BOUND_TARGET_NOT_PRESENT_BEFORE_INPUT"
            elif before_scene_reused and before_value is None:
                detail = "SEMANTIC_ACTION_PREOBSERVED_VALUE_MISSING"
            elif run_control is not None and getattr(run_control, "is_terminal", False):
                detail = "RUN_CONTROL_TERMINAL_BEFORE_SEMANTIC_ACTION"
            else:
                input_started_ns = time.perf_counter_ns()
                action_started_monotonic = self.monotonic()
                input_ok = bool(self.input_sink.pulse_actions(movement_group or (semantic,), press_ms, concurrent_action=concurrent)
                    if concurrent else self.input_sink.pulse(
                        semantic, press_ms, **(
                            {"action_target": payload["action_target"]}
                            if payload.get("action_target") and getattr(control_binding, "device_type", "") == "mouse" else {}
                        )
                    ) if movement_group is None
                    else self.input_sink.pulse_actions(movement_group, press_ms))
                stage_timing_ms["semantic_input_pulse_ms"] = max(0.0, (time.perf_counter_ns() - input_started_ns) / 1_000_000.0)
                if not input_ok:
                    detail = "SEMANTIC_ACTION_INPUT_FAILED"
                else:
                    post_observation_started_ns = time.perf_counter_ns()
                    post_observation_capture_ms = 0.0
                    post_observation_wait_ms = 0.0
                    for attempt in range(attempts):
                        attempt_observation_started_ns = time.perf_counter_ns()
                        try:
                            after_scene = self._observe(phase="after_action", envelope=envelope)
                        except RuntimeError as exc:
                            observation_error = {
                                "phase": "after_action",
                                "exception_type": type(exc).__name__,
                                "detail": str(exc),
                            }
                            causal_verification = causal_effect_verdict(
                                causal_scene_boundary(before_scene, after_scene,
                                    run_id=str(getattr(run_control, "run_id", "") or ""),
                                    action_id=dispatch_id, action_started_monotonic=action_started_monotonic,
                                    interrupted=interrupted()),
                                before_satisfied=_compare(verification, before=before_value, after=before_value),
                                after_satisfied=False, values_observed=False,
                                effect_contract=asdict(verification))
                            verification_observations.append({"attempt": attempt + 1,
                                "observation_error": dict(observation_error),
                                "outcome": causal_verification["outcome"], "reason": causal_verification["reason"]})
                            break
                        post_observation_capture_ms += max(0.0, (time.perf_counter_ns() - attempt_observation_started_ns) / 1_000_000.0)
                        boundary = causal_scene_boundary(before_scene, after_scene,
                            run_id=str(getattr(run_control, "run_id", "") or ""), action_id=dispatch_id,
                            action_started_monotonic=action_started_monotonic, interrupted=interrupted())
                        after_observation, causal_verification = _evaluate_spec_against_after(
                            verification, before_observation, after_scene, boundary, bound_target=bound_target
                        )
                        after_value = after_observation.value
                        if causal_verification["outcome"] != "CONFIRMED" and alternate_before_observations:
                            for _alt_spec, alt_before_obs in alternate_before_observations:
                                alt_after_obs, alt_causal = _evaluate_spec_against_after(
                                    _alt_spec, alt_before_obs, after_scene, boundary, bound_target=bound_target
                                )
                                if alt_causal["outcome"] == "CONFIRMED":
                                    after_observation = alt_after_obs
                                    after_value = alt_after_obs.value
                                    causal_verification = alt_causal
                                    break
                        if concurrent:
                            concurrent_after = verification_observation(after_scene, {'path': concurrent_verification.path})
                            v = concurrent_verification
                            concurrent_expected = (0.0 if v.operator in {'gt_before','lt_before','gt','gte','lt','lte'}
                                                   else concurrent_before.value if v.operator in {'changed','truthy','falsy'} else v.expected)
                            concurrent_causal = causal_effect_verdict(boundary,
                                before_satisfied=_compare(v, before=concurrent_before.value, after=concurrent_before.value),
                                after_satisfied=_compare(v, before=concurrent_before.value, after=concurrent_after.value),
                                values_observed=bool(concurrent_before.path_present and concurrent_after.path_present
                                    and effect_value_observed(concurrent_before.value, concurrent_expected)
                                    and effect_value_observed(concurrent_after.value, concurrent_expected)),
                                effect_contract=asdict(v))
                            concurrent_verified = concurrent_causal['outcome'] == 'CONFIRMED'
                            if causal_verification['outcome'] == 'CONFIRMED' and not concurrent_verified:
                                causal_verification = concurrent_causal
                        value_source = _read_path(after_scene, verification.path.rsplit(".", 1)[0])
                        manifest = after_scene.get("perception", {}).get("frame_manifest", {})
                        verification_observations.append({
                            "attempt": attempt + 1,
                            "frame_id": after_scene.get("frame_id", manifest.get("frame_id")),
                            "source_identity": frame_identity_from_scene_state(after_scene),
                            "observed_at_ms": after_scene.get("observed_at_ms"),
                            "expires_at_ms": after_scene.get("expires_at_ms"),
                            "captured_at_monotonic": manifest.get("captured_at_monotonic"),
                            "system_relative_time_100ns": manifest.get("metadata", {}).get("system_relative_time_100ns"),
                            "value": after_value,
                            "confidence": value_source.get("confidence") if isinstance(value_source, dict) else None,
                            "evidence_ids": list(value_source.get("evidence_ids", [])) if isinstance(value_source, dict) else [],
                            "observation_ms": (time.perf_counter_ns() - attempt_observation_started_ns) / 1_000_000.0,
                            "timing": dict(boundary.get("after_timing", {})),
                            "outcome": causal_verification["outcome"], "reason": causal_verification["reason"],
                        })
                        if (
                            causal_verification["outcome"] == "CONFIRMED"
                        ):
                            verification_ok = True
                            break
                        if attempt + 1 < attempts and interval_ms > 0:
                            wait_started_ns = time.perf_counter_ns()
                            self.sleep_fn(interval_ms / 1000.0)
                            post_observation_wait_ms += max(0.0, (time.perf_counter_ns() - wait_started_ns) / 1_000_000.0)
                    stage_timing_ms["post_observation_capture_ms"] = post_observation_capture_ms
                    stage_timing_ms["post_observation_wait_ms"] = post_observation_wait_ms
                    stage_timing_ms["post_observation_ms"] = max(0.0, (time.perf_counter_ns() - post_observation_started_ns) / 1_000_000.0)
                    if verification_ok:
                        status = RECEIPT_STATUS_SUCCEEDED
                        detail = "semantic_action_post_observation_verified"
                    elif observation_error:
                        status = RECEIPT_STATUS_FAILED
                        detail = ("SEMANTIC_ACTION_POST_OBSERVATION_ERROR: "
                                  f"{observation_error['exception_type']}: {observation_error['detail']}")
                    else:
                        status = RECEIPT_STATUS_TIMEOUT
                        detail = ('SEMANTIC_CONCURRENT_ACTION_POST_OBSERVATION_NOT_VERIFIED' if concurrent and not concurrent_verified
                                  else "SEMANTIC_ACTION_POST_OBSERVATION_NOT_VERIFIED")
        finally:
            if interrupted():
                verification_ok = False
                concurrent_verified = False
                causal_verification = causal_effect_verdict(causal_scene_boundary(before_scene, after_scene,
                    run_id=str(getattr(run_control, "run_id", "") or ""), action_id=dispatch_id,
                    action_started_monotonic=action_started_monotonic, interrupted=True),
                    before_satisfied=False, after_satisfied=False, values_observed=False)
                status = RECEIPT_STATUS_FAILED
                detail = "SEMANTIC_ACTION_VERIFICATION_INTERRUPTED"
                if concurrent:
                    concurrent_causal = dict(causal_verification)
            release_ok = bool(self.input_sink.release_all("semantic_action_terminal"))
            input_clean = bool(self.input_sink.input_clean and release_ok)
            if not input_clean:
                status = RECEIPT_STATUS_FAILED
                detail = "SEMANTIC_ACTION_INPUT_NOT_CLEAN"

        stage_timing_ms["semantic_action_total_ms"] = max(0.0, (time.perf_counter_ns() - stage_started_ns) / 1_000_000.0)
        invocation_input_receipts, input_receipt_total_count = _input_receipts_since(
            self.input_sink, input_receipt_checkpoint
        )
        concurrent_result = {}
        if concurrent:
            action_receipts = [r for r in invocation_input_receipts if r.get('semantic_action') == concurrent['semantic_action']]
            concurrent_result = dict(semantic_action=concurrent['semantic_action'],
                input_ok=any(r.get('phase')=='key_down' and r.get('ok') for r in action_receipts)
                         and any(r.get('phase')=='key_up' and r.get('ok') for r in action_receipts),
                verification_ok=concurrent_verified, input_clean=input_clean,
                before_value=concurrent_before.value,
                after_value=concurrent_after.value if concurrent_after is not None else None,
                causal_verification=concurrent_causal, input_receipts=action_receipts,
                after_frame_id=after_scene.get('frame_id'))
        result = SemanticActionExecutionResult(
            ok=bool(status == RECEIPT_STATUS_SUCCEEDED),
            outcome="success" if status == RECEIPT_STATUS_SUCCEEDED else "timeout" if status == RECEIPT_STATUS_TIMEOUT else "failure",
            semantic_action=semantic.value,
            input_ok=input_ok,
            verification_ok=verification_ok,
            input_clean=input_clean,
            before_value=before_value,
            after_value=after_value,
            before_scene=before_scene,
            after_scene=after_scene,
            detail=detail,
            causal_verification=causal_verification,
            diagnostics={
                "observation_error": observation_error,
                "before_source_changes": before_source_changes,
                "verification_path": verification.path,
                "verification_operator": verification.operator,
                "verification_expected": verification.expected,
                "verification_scope": verification.scope,
                "bound_target_identity": str(bound_target.get("target_identity", "") or ""),
                "before_path_present": bool(before_observation.path_present),
                "before_target_present": bool(before_observation.target_present),
                "before_target_lineage_compatible": bool(before_observation.lineage_compatible),
                "after_path_present": bool(
                    verification_observation(
                        after_scene,
                        {"path": verification.path, "scope": verification.scope},
                        bound_target=bound_target,
                    ).path_present
                    if after_scene
                    else False
                ),
                "after_target_lineage_compatible": bool(
                    verification_observation(
                        after_scene,
                        {"path": verification.path, "scope": verification.scope},
                        bound_target=bound_target,
                    ).lineage_compatible
                    if after_scene
                    else False
                ),
                "after_target_present": bool(
                    verification_observation(
                        after_scene,
                        {"path": verification.path, "scope": verification.scope},
                        bound_target=bound_target,
                    ).target_present
                    if after_scene
                    else False
                ),
                "verify_attempts": len(verification_observations),
                "max_verify_attempts": attempts,
                "verify_interval_ms": interval_ms,
                # One bounded record per already-authorized observation attempt;
                # no extra sampling, frame retention or verification policy.
                "verification_observations": verification_observations,
                "before_scene_reused": before_scene_reused,
                "before_scene_frame_id": before_scene.get("frame_id"),
                "game_control_profile_id": self.profile.profile_id,
                "runner_injected_service": True,
                "stage_timing_ms": dict(stage_timing_ms),
                "diagnostics_only": True,
            },
        )
        return GoalDispatchReceipt(
            receipt_id=f"receipt:{dispatch_id}:semantic_action",
            dispatch_id=dispatch_id,
            goal_id=goal_id,
            intent_id=intent_id,
            binding_id=binding_id,
            executor_ref=executor_ref,
            status=status,
            detail=detail,
            started_at_ms=started_at,
            finished_at_ms=self.now_ms(),
            real_input=bool(self.real_input and input_ok),
            controller_started=False,
            payload={
                "semantic_action_result": result.to_dict(),
                "input_clean": input_clean,
                "input_receipts": invocation_input_receipts,
                "input_receipt_count": len(invocation_input_receipts),
                "input_receipt_total_count": int(input_receipt_total_count),
                "input_receipt_scope": "semantic_action_invocation",
                **({'concurrent_action_result': concurrent_result} if concurrent else {}),
            },
            schema_version=GOAL_DISPATCH_RECEIPT_SCHEMA,
        )


__all__ = [
    "SEMANTIC_ACTION_EXECUTOR_CONTRACT",
    "SEMANTIC_ACTION_EXECUTOR_SCHEMA",
    "SemanticActionExecutionResult",
    "SemanticActionExecutor",
    "SemanticActionInputSink",
    "VerificationSpec",
]
