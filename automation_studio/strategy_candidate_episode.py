from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import math
from typing import Any, Mapping

from automation_studio.active_goal_dispatch import (
    ACTIVE_GOAL_DISPATCH_RESULT_SCHEMA,
    GOAL_DISPATCH_RECEIPT_SCHEMA,
    RECEIPT_STATUS_FAILED,
    RECEIPT_STATUS_SUCCEEDED,
    RECEIPT_STATUS_TIMEOUT,
    normalize_goal_dispatch_receipt,
)
from automation_studio.intent_arbiter import normalize_active_intent, normalize_scene_identity

STRATEGY_DISPATCH_EVIDENCE_SCHEMA = "strategy_dispatch_evidence_v0_1"
STRATEGY_DISPATCH_EVIDENCE_CONTRACT = (
    "unique_runner_exact_dispatch_envelope_receipt_terminal_feedback_evidence_projection_v0_1"
)
GENERIC_STRATEGY_EPISODE_ATTRIBUTION_SCHEMA = "generic_strategy_episode_attribution_v0_1"
GENERIC_STRATEGY_EPISODE_ATTRIBUTION_CONTRACT = (
    "active_intent_strategy_provenance_to_exact_arbitration_revision_to_actual_terminal_"
    "dispatch_receipt_verified_outcome_no_cancel_no_stale_no_preissue_learning_v0_1"
)


@dataclass(frozen=True)
class GenericStrategyEpisodeAttributionResult:
    ok: bool
    attribution: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "attribution": deepcopy(self.attribution),
            "error_code": str(self.error_code),
            "detail": str(self.detail),
            "schema": GENERIC_STRATEGY_EPISODE_ATTRIBUTION_SCHEMA,
            "contract": GENERIC_STRATEGY_EPISODE_ATTRIBUTION_CONTRACT,
            "runner_memory_write": False,
            "blueprint_mutation": False,
        }


def _stable(value: Any) -> str:
    return str(value or "").strip()


def _reject(code: str, detail: str) -> GenericStrategyEpisodeAttributionResult:
    return GenericStrategyEpisodeAttributionResult(False, error_code=code, detail=detail)


def build_strategy_dispatch_evidence(dispatch_result_value: Any) -> dict[str, Any]:
    """Project one connectable evidence fact from the Runner-owned dispatch result.

    The ordinary dispatch result/receipt ports remain terminal observables and are not
    repurposed as structural Blueprint edges.  This dedicated evidence projection is
    immutable data for explicit downstream attribution consumers only.
    """
    raw = deepcopy(dict(dispatch_result_value)) if isinstance(dispatch_result_value, Mapping) else {}
    diagnostics = raw.get("diagnostics") if isinstance(raw.get("diagnostics"), Mapping) else {}
    raw_arb_outcome = _stable(raw.get("arbitration_outcome")).lower()
    inferred_arb_outcome = raw_arb_outcome or ("selected" if (raw.get("ok") is True and bool(diagnostics.get("executor_invoked") is True)) else "")
    return {
        "schema": STRATEGY_DISPATCH_EVIDENCE_SCHEMA,
        "contract": STRATEGY_DISPATCH_EVIDENCE_CONTRACT,
        "dispatch_result_schema": _stable(raw.get("schema_version")),
        "dispatch_ok": raw.get("ok") is True,
        "dispatch_outcome": _stable(raw.get("outcome")),
        "arbitration_outcome": inferred_arb_outcome,
        "dispatch_envelope": deepcopy(raw.get("dispatch_envelope")) if isinstance(raw.get("dispatch_envelope"), Mapping) else {},
        "dispatch_receipt": deepcopy(raw.get("dispatch_receipt")) if isinstance(raw.get("dispatch_receipt"), Mapping) else {},
        "goal_result_feedback": deepcopy(raw.get("goal_result_feedback")) if isinstance(raw.get("goal_result_feedback"), Mapping) else {},
        "executor_invoked": bool(diagnostics.get("executor_invoked") is True),
        "runner_owned": True,
        "provider_business_orchestration": False,
        "strategy_memory_write": False,
        "blueprint_mutation": False,
    }


def build_strategy_dispatch_evidence_for_controller(
    controller_result: Any,
    *,
    node_id: str = "",
) -> dict[str, Any]:
    """Project StrategyDispatchEvidence from one Runner-owned ControllerTask result.

    Only carries attribution/causal references already certified by the ControllerTask;
    carries zero memory-write or dispatch authority.
    """
    raw = deepcopy(dict(controller_result)) if isinstance(controller_result, Mapping) else {}
    meta = raw.get("admitted_target_metadata") if isinstance(raw.get("admitted_target_metadata"), Mapping) else {}
    intent_id = _stable(raw.get("terminal_intent_id") or meta.get("intent_id"))
    goal_id = _stable(raw.get("terminal_goal_id"))
    dispatch_id = _stable(raw.get("terminal_dispatch_id"))
    receipt_id = _stable(raw.get("terminal_receipt_id"))
    if not (intent_id and goal_id and dispatch_id and receipt_id):
        return {
            "schema": STRATEGY_DISPATCH_EVIDENCE_SCHEMA,
            "contract": STRATEGY_DISPATCH_EVIDENCE_CONTRACT,
            "dispatch_result_schema": "runtime_controller_task_result_v0_1",
            "dispatch_ok": False,
            "dispatch_outcome": _stable(raw.get("outcome")),
            "dispatch_envelope": {},
            "dispatch_receipt": {},
            "goal_result_feedback": {},
            "executor_invoked": False,
            "runner_owned": True,
            "provider_business_orchestration": False,
            "strategy_memory_write": False,
            "blueprint_mutation": False,
        }
    binding_id = f"controller_binding:{node_id or 'controller'}"
    executor_ref = "controller.continuous_move_to_task"
    envelope = {
        "dispatch_id": dispatch_id,
        "goal_id": goal_id,
        "intent_id": intent_id,
        "candidate_id": _stable(meta.get("candidate_id")),
        "intent_kind": _stable(meta.get("intent_kind")),
        "arbitration_revision": _stable(meta.get("arbitration_revision")),
        "binding_id": binding_id,
        "executor_ref": executor_ref,
        "scene_identity": deepcopy(dict(meta.get("scene_identity"))) if isinstance(meta.get("scene_identity"), Mapping) else {},
        "source_evidence_ids": [str(item or "") for item in list(meta.get("source_evidence_ids", []) or [])],
    }
    outcome = _stable(raw.get("outcome")).lower()
    succeeded = bool(raw.get("ok") is True and outcome == "success")
    if succeeded:
        receipt_status = RECEIPT_STATUS_SUCCEEDED
        feedback_status = "success"
        dispatch_outcome = "dispatched"
    elif outcome == "cancelled":
        receipt_status = "CANCELLED"
        feedback_status = "cancelled"
        dispatch_outcome = "cancelled"
    elif outcome in {"timeout", "timed_out"}:
        receipt_status = RECEIPT_STATUS_TIMEOUT
        feedback_status = "timeout"
        dispatch_outcome = "timeout"
    else:
        receipt_status = RECEIPT_STATUS_FAILED
        feedback_status = "failed"
        dispatch_outcome = "rejected"
    proof = raw.get("terminal_causal_verification")
    has_proof = isinstance(proof, Mapping) and bool(proof)
    input_clean = raw.get("input_clean") is True
    actions_issued = int(raw.get("atomic_action_count", 0) or 0) > 0
    clean_dispatch_materialized = bool(
        actions_issued
        and input_clean
        and has_proof
        and receipt_status in {RECEIPT_STATUS_SUCCEEDED, RECEIPT_STATUS_FAILED}
    )
    started_at_ms = max(0, int(raw.get("terminal_started_at_ms", 0) or 0))
    finished_at_ms = max(started_at_ms, int(raw.get("terminal_finished_at_ms", 0) or started_at_ms))
    receipt = {
        "schema_version": GOAL_DISPATCH_RECEIPT_SCHEMA,
        "receipt_id": receipt_id,
        "dispatch_id": dispatch_id,
        "goal_id": goal_id,
        "intent_id": intent_id,
        "binding_id": binding_id,
        "executor_ref": executor_ref,
        "status": receipt_status,
        "detail": _stable(raw.get("reason")),
        "started_at_ms": started_at_ms,
        "finished_at_ms": finished_at_ms,
        "real_input": bool(raw.get("real_input", False)),
        "controller_started": True,
        "payload": {
            "semantic_action_result": {
                "schema_version": "semantic_action_executor_result_v0_1",
                "input_ok": bool(actions_issued and input_clean and has_proof),
                "input_clean": input_clean,
                "causal_verification": deepcopy(dict(proof)) if has_proof else {},
            }
        },
    }
    feedback = {
        "feedback_id": f"feedback:{receipt_id}",
        "receipt_id": receipt_id,
        "goal_id": goal_id,
        "intent_id": intent_id,
        "status": feedback_status,
    }
    return {
        "schema": STRATEGY_DISPATCH_EVIDENCE_SCHEMA,
        "contract": STRATEGY_DISPATCH_EVIDENCE_CONTRACT,
        "dispatch_result_schema": "runtime_controller_task_result_v0_1",
        "dispatch_ok": clean_dispatch_materialized,
        "dispatch_outcome": dispatch_outcome,
        "arbitration_outcome": _stable(raw.get("arbitration_outcome")).lower() or ("selected" if actions_issued else ""),
        "dispatch_envelope": envelope,
        "dispatch_receipt": receipt,
        "goal_result_feedback": feedback,
        "executor_invoked": actions_issued,
        "runner_owned": True,
        "provider_business_orchestration": False,
        "strategy_memory_write": False,
        "blueprint_mutation": False,
    }


def build_strategy_dispatch_evidence_for_orchestrator_episode(
    episode_receipt: Mapping[str, Any],
    *,
    active_intent: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project StrategyDispatchEvidence from one settled Orchestrator Episode.

    Carries only Runner-certified attribution and causal verification facts;
    never grants memory-write or dispatch authority.
    """
    raw = deepcopy(dict(episode_receipt)) if isinstance(episode_receipt, Mapping) else {}
    intent = dict(active_intent) if isinstance(active_intent, Mapping) else {}
    verdict = _stable(raw.get("verdict")).upper()
    dispatch_id = _stable(raw.get("dispatch_id"))
    goal_id = _stable(raw.get("goal_id") or intent.get("goal_id"))
    intent_id = _stable(raw.get("intent_id") or intent.get("intent_id"))
    receipt_id = _stable(raw.get("dispatch_receipt_id") or f"receipt:{dispatch_id}:orchestrator_episode")
    binding_id = _stable(raw.get("binding_id") or f"orchestrator_binding:{raw.get('node_id', 'orchestrator')}")
    executor_ref = _stable(raw.get("executor_ref") or f"orchestrator.{raw.get('episode_kind', 'episode')}")
    proof = raw.get("causal_verification")
    has_proof = isinstance(proof, Mapping) and bool(proof)
    input_clean = raw.get("input_clean") is True
    issued = int(raw.get("issued_action_count", 0) or 0) > 0
    if not (dispatch_id and goal_id and intent_id and has_proof and verdict in {"VERIFIED", "REJECTED"}):
        return {
            "schema": STRATEGY_DISPATCH_EVIDENCE_SCHEMA,
            "contract": STRATEGY_DISPATCH_EVIDENCE_CONTRACT,
            "dispatch_result_schema": "orchestrator_episode_receipt_v0_1",
            "dispatch_ok": False,
            "dispatch_outcome": "unverified",
            "dispatch_envelope": {},
            "dispatch_receipt": {},
            "goal_result_feedback": {},
            "executor_invoked": issued,
            "runner_owned": True,
            "provider_business_orchestration": False,
            "strategy_memory_write": False,
            "blueprint_mutation": False,
        }
    envelope = {
        "dispatch_id": dispatch_id,
        "goal_id": goal_id,
        "intent_id": intent_id,
        "candidate_id": _stable(raw.get("candidate_id") or intent.get("candidate_id")),
        "intent_kind": _stable(raw.get("intent_kind") or intent.get("intent_kind")),
        "arbitration_revision": _stable(raw.get("arbitration_revision") or intent.get("arbitration_revision")),
        "binding_id": binding_id,
        "executor_ref": executor_ref,
        "scene_identity": deepcopy(dict(intent.get("scene_identity")))
        if isinstance(intent.get("scene_identity"), Mapping)
        else {},
        "source_evidence_ids": [
            str(item or "") for item in list(intent.get("source_evidence_ids", []) or [])
        ],
    }
    succeeded = verdict == "VERIFIED"
    receipt_status = RECEIPT_STATUS_SUCCEEDED if succeeded else RECEIPT_STATUS_FAILED
    feedback_status = "success" if succeeded else "failed"
    started_at_ms = max(0, int(raw.get("started_at_ms", 0) or 0))
    finished_at_ms = max(started_at_ms, int(raw.get("finished_at_ms", started_at_ms) or started_at_ms))
    receipt = {
        "schema_version": GOAL_DISPATCH_RECEIPT_SCHEMA,
        "receipt_id": receipt_id,
        "dispatch_id": dispatch_id,
        "goal_id": goal_id,
        "intent_id": intent_id,
        "binding_id": binding_id,
        "executor_ref": executor_ref,
        "status": receipt_status,
        "detail": _stable(raw.get("reason")),
        "started_at_ms": started_at_ms,
        "finished_at_ms": finished_at_ms,
        "real_input": bool(raw.get("real_input", False)),
        "controller_started": True,
        "payload": {
            "orchestrator_episode_id": _stable(raw.get("episode_id")),
            "orchestrator_episode_kind": _stable(raw.get("episode_kind")),
            **({"corridor_displacement": raw["corridor_displacement"]}
               if succeeded and "corridor_displacement" in raw else {}),
            **({"corridor_stall": raw["corridor_stall"]} if succeeded and "corridor_stall" in raw else {}),
            "semantic_action_result": {
                "schema_version": "semantic_action_executor_result_v0_1",
                "input_ok": bool(issued and input_clean and has_proof),
                "input_clean": input_clean,
                "causal_verification": deepcopy(dict(proof)),
            },
        },
    }
    feedback = {
        "feedback_id": f"feedback:{receipt_id}",
        "receipt_id": receipt_id,
        "goal_id": goal_id,
        "intent_id": intent_id,
        "status": feedback_status,
    }
    return {
        "schema": STRATEGY_DISPATCH_EVIDENCE_SCHEMA,
        "contract": STRATEGY_DISPATCH_EVIDENCE_CONTRACT,
        "dispatch_result_schema": "orchestrator_episode_receipt_v0_1",
        "dispatch_ok": bool(issued and input_clean and has_proof),
        "dispatch_outcome": "dispatched" if succeeded else "rejected",
        "arbitration_outcome": _stable(raw.get("arbitration_outcome")).lower() or ("selected" if issued else ""),
        "dispatch_envelope": envelope,
        "dispatch_receipt": receipt,
        "goal_result_feedback": feedback,
        "executor_invoked": issued,
        "runner_owned": True,
        "provider_business_orchestration": False,
        "strategy_memory_write": False,
        "blueprint_mutation": False,
    }


def attribute_candidate_dispatch_episode(
    active_intent_value: Any,
    dispatch_evidence_value: Any,
    *,
    run_id: str = "",
    step_reward_result: Mapping[str, Any] | None = None,
) -> GenericStrategyEpisodeAttributionResult:
    """Verify one generic Behavior strategy's exact dispatch/result attribution.

    This function is intentionally memory-free.  It proves only the causal chain
    that is allowed to *request* one verified StrategyEpisode later:

      projected Candidate -> ActiveIntent/arbitration revision -> dispatch envelope
      -> executor invocation -> terminal GoalDispatchReceipt -> terminal feedback.

    A bounded observation timeout may stage a negative experience only with exact
    fresh REJECTED effect evidence. Unknown/cancelled/pre-issue work still fails
    closed. The memory owner separately revalidates canonical terminal/cleanup
    and the actual Result before any durable write.
    """

    try:
        active = normalize_active_intent(active_intent_value)
    except Exception as exc:
        return _reject(
            "GENERIC_STRATEGY_EPISODE_ACTIVE_INTENT_INVALID",
            f"{type(exc).__name__}: {exc}",
        )
    if active is None:
        return _reject(
            "GENERIC_STRATEGY_EPISODE_ACTIVE_INTENT_REQUIRED",
            "typed ActiveIntent is required",
        )
    if not active.strategy_id or not active.memory_scope_id or not active.strategy_set_revision:
        return _reject(
            "GENERIC_STRATEGY_EPISODE_STRATEGY_PROVENANCE_REQUIRED",
            "active intent requires strategy_id, memory_scope_id and strategy_set_revision",
        )
    if active.strategy_snapshot_revision < 0 or not active.strategy_snapshot_hash:
        return _reject(
            "GENERIC_STRATEGY_EPISODE_SNAPSHOT_PROVENANCE_REQUIRED",
            "active intent must retain immutable Strategy Memory snapshot provenance",
        )
    provenance = dict(active.utility_provenance or {})
    if _stable(provenance.get("source")) != "verified_strategy_memory_immutable_snapshot":
        return _reject(
            "GENERIC_STRATEGY_EPISODE_UTILITY_PROVENANCE_INVALID",
            "active intent must originate from the canonical read-only strategy utility projection",
        )

    if not isinstance(dispatch_evidence_value, Mapping):
        return _reject(
            "GENERIC_STRATEGY_EPISODE_DISPATCH_EVIDENCE_REQUIRED",
            "typed StrategyDispatchEvidence is required",
        )
    dispatch_evidence = deepcopy(dict(dispatch_evidence_value))
    if _stable(dispatch_evidence.get("schema")) != STRATEGY_DISPATCH_EVIDENCE_SCHEMA:
        return _reject(
            "GENERIC_STRATEGY_EPISODE_DISPATCH_EVIDENCE_SCHEMA_INVALID",
            "strategy_dispatch_evidence_v0_1 is required",
        )
    if _stable(dispatch_evidence.get("contract")) != STRATEGY_DISPATCH_EVIDENCE_CONTRACT:
        return _reject(
            "GENERIC_STRATEGY_EPISODE_DISPATCH_EVIDENCE_CONTRACT_INVALID",
            "canonical Runner dispatch evidence contract is required",
        )
    if (
        dispatch_evidence.get("runner_owned") is not True
        or dispatch_evidence.get("strategy_memory_write") is not False
        or dispatch_evidence.get("provider_business_orchestration") is not False
        or dispatch_evidence.get("blueprint_mutation") is not False
    ):
        return _reject(
            "GENERIC_STRATEGY_EPISODE_DISPATCH_EVIDENCE_AUTHORITY_INVALID",
            "dispatch evidence must be Runner-owned, provider-orchestration-free, memory-write-free and Blueprint-read-only",
        )
    if _stable(dispatch_evidence.get("dispatch_result_schema")) not in {
        ACTIVE_GOAL_DISPATCH_RESULT_SCHEMA,
        "runtime_controller_task_result_v0_1",
        "orchestrator_episode_receipt_v0_1",
    }:
        return _reject(
            "GENERIC_STRATEGY_EPISODE_DISPATCH_RESULT_SCHEMA_INVALID",
            "evidence must project active_goal_dispatch_result_v0_1, runtime_controller_task_result_v0_1 or orchestrator_episode_receipt_v0_1",
        )
    if dispatch_evidence.get("dispatch_ok") is not True:
        return _reject(
            "GENERIC_STRATEGY_EPISODE_DISPATCH_RESULT_NOT_OK",
            "failed dispatch materialization is not strategy learning evidence",
        )

    envelope = dispatch_evidence.get("dispatch_envelope")
    if not isinstance(envelope, Mapping):
        return _reject(
            "GENERIC_STRATEGY_EPISODE_DISPATCH_ENVELOPE_REQUIRED",
            "exact dispatch envelope is required",
        )
    envelope = deepcopy(dict(envelope))
    receipt_value = dispatch_evidence.get("dispatch_receipt")
    try:
        receipt = normalize_goal_dispatch_receipt(receipt_value)
    except Exception as exc:
        return _reject(
            "GENERIC_STRATEGY_EPISODE_DISPATCH_RECEIPT_INVALID",
            f"{type(exc).__name__}: {exc}",
        )
    if _stable(receipt.schema_version) != GOAL_DISPATCH_RECEIPT_SCHEMA:
        return _reject(
            "GENERIC_STRATEGY_EPISODE_DISPATCH_RECEIPT_SCHEMA_INVALID",
            "goal_dispatch_receipt_v0_1 is required",
        )

    identity_pairs = (
        ("candidate_id", _stable(envelope.get("candidate_id")), active.candidate_id),
        ("intent_id", _stable(envelope.get("intent_id")), active.intent_id),
        ("intent_kind", _stable(envelope.get("intent_kind")), active.intent_kind),
        (
            "arbitration_revision",
            _stable(envelope.get("arbitration_revision")),
            active.arbitration_revision,
        ),
    )
    for field_name, observed, expected in identity_pairs:
        if not observed or observed != _stable(expected):
            return _reject(
                "GENERIC_STRATEGY_EPISODE_ATTRIBUTION_MISMATCH",
                f"dispatch envelope {field_name} does not match selected ActiveIntent",
            )

    if normalize_scene_identity(envelope.get("scene_identity")) != normalize_scene_identity(active.scene_identity):
        return _reject(
            "GENERIC_STRATEGY_EPISODE_SCENE_IDENTITY_MISMATCH",
            "dispatch envelope scene identity does not match the selected ActiveIntent generation/frame identity",
        )
    envelope_evidence_ids = tuple(str(item or "") for item in list(envelope.get("source_evidence_ids", []) or []))
    if envelope_evidence_ids != tuple(active.source_evidence_ids):
        return _reject(
            "GENERIC_STRATEGY_EPISODE_SOURCE_EVIDENCE_MISMATCH",
            "dispatch envelope source evidence does not match the selected ActiveIntent",
        )

    receipt_pairs = (
        ("dispatch_id", receipt.dispatch_id, _stable(envelope.get("dispatch_id"))),
        ("goal_id", receipt.goal_id, _stable(envelope.get("goal_id"))),
        ("intent_id", receipt.intent_id, _stable(envelope.get("intent_id"))),
        ("binding_id", receipt.binding_id, _stable(envelope.get("binding_id"))),
        ("executor_ref", receipt.executor_ref, _stable(envelope.get("executor_ref"))),
    )
    for field_name, observed, expected in receipt_pairs:
        if not observed or observed != expected:
            return _reject(
                "GENERIC_STRATEGY_EPISODE_RECEIPT_IDENTITY_MISMATCH",
                f"dispatch receipt {field_name} does not match exact dispatch envelope",
            )

    if dispatch_evidence.get("executor_invoked") is not True:
        return _reject(
            "GENERIC_STRATEGY_EPISODE_DISPATCH_NOT_ISSUED",
            "strategy learning requires an actually invoked executor, not self-check/pre-issue cancellation",
        )
    if "arbitration_outcome" in dispatch_evidence:
        arb_outcome = _stable(dispatch_evidence.get("arbitration_outcome", "")).lower()
        if arb_outcome != "selected":
            return _reject(
                "GENERIC_STRATEGY_EPISODE_WAIT_OR_REJECTED_NOT_LEARNABLE",
                f"only actually selected and issued candidates may attribute rewards, got {arb_outcome!r}",
            )
    from automation_studio.action_effect_verification import causal_verdict_matches
    semantic = receipt.payload.get("semantic_action_result", {})
    proof = semantic.get("causal_verification", {}) if isinstance(semantic, Mapping) else {}
    known_negative = bool(run_id
        and isinstance(semantic, Mapping) and isinstance(proof, Mapping)
        and semantic.get("schema_version") == "semantic_action_executor_result_v0_1"
        and semantic.get("input_ok") is True and semantic.get("input_clean") is True
        and proof.get("outcome") == "REJECTED"
        and causal_verdict_matches(proof, run_id=run_id, action_id=receipt.dispatch_id))
    known_negative_timeout = receipt.status == RECEIPT_STATUS_TIMEOUT and known_negative
    if semantic and receipt.status == RECEIPT_STATUS_FAILED and not known_negative:
        return _reject(
            "GENERIC_STRATEGY_EPISODE_EFFECT_NOT_VERIFIED",
            "semantic action failure requires issued input and fresh causal REJECTED evidence",
        )
    if receipt.status not in {RECEIPT_STATUS_SUCCEEDED, RECEIPT_STATUS_FAILED} and not known_negative_timeout:
        return _reject(
            "GENERIC_STRATEGY_EPISODE_DISPATCH_NOT_MEANINGFUL_TERMINAL",
            f"dispatch status {receipt.status} is not verified success/failure learning evidence",
        )

    feedback = dispatch_evidence.get("goal_result_feedback")
    if not isinstance(feedback, Mapping):
        return _reject(
            "GENERIC_STRATEGY_EPISODE_TERMINAL_FEEDBACK_REQUIRED",
            "terminal GoalResultFeedback is required",
        )
    feedback = deepcopy(dict(feedback))
    expected_feedback_status = "timeout" if known_negative_timeout else "success" if receipt.status == RECEIPT_STATUS_SUCCEEDED else "failed"
    if (
        _stable(feedback.get("receipt_id")) != receipt.receipt_id
        or _stable(feedback.get("goal_id")) != receipt.goal_id
        or _stable(feedback.get("intent_id")) != receipt.intent_id
        or _stable(feedback.get("status")).lower() != expected_feedback_status
    ):
        return _reject(
            "GENERIC_STRATEGY_EPISODE_TERMINAL_FEEDBACK_MISMATCH",
            "terminal feedback must identify the same receipt/goal/intent and terminal status",
        )

    started_at_ms = max(0, int(receipt.started_at_ms or 0))
    finished_at_ms = max(0, int(receipt.finished_at_ms or 0))
    duration_ms = (
        max(0, finished_at_ms - started_at_ms)
        if started_at_ms and finished_at_ms >= started_at_ms
        else 0
    )
    success = receipt.status == RECEIPT_STATUS_SUCCEEDED
    reward_fields: dict[str, Any] = {}
    if step_reward_result is not None:
        if not isinstance(step_reward_result, Mapping) or step_reward_result.get("verifiable") is not True:
            return _reject(
                "GENERIC_STRATEGY_EPISODE_STEP_REWARD_NOT_VERIFIABLE",
                "verifiable step environment reward is required when step_reward_result is supplied",
            )
        rew_run_id = _stable(step_reward_result.get("run_id", ""))
        if run_id and (not rew_run_id or rew_run_id != run_id):
            return _reject(
                "GENERIC_STRATEGY_EPISODE_STEP_REWARD_RUN_ID_MISMATCH",
                f"step reward run_id {rew_run_id!r} does not match canonical run_id {run_id!r}",
            )
        rew_effect_state = _stable(step_reward_result.get("effect_state", ""))
        if rew_effect_state not in {"VERIFIED", "REJECTED"}:
            return _reject(
                "GENERIC_STRATEGY_EPISODE_STEP_REWARD_EFFECT_UNVERIFIED",
                f"step reward requires VERIFIED or REJECTED causal effect_state, got {rew_effect_state!r}",
            )
        if (receipt.status == RECEIPT_STATUS_SUCCEEDED and rew_effect_state != "VERIFIED") or (
            receipt.status in {RECEIPT_STATUS_FAILED, RECEIPT_STATUS_TIMEOUT} and rew_effect_state != "REJECTED"
        ):
            return _reject(
                "GENERIC_STRATEGY_EPISODE_STEP_REWARD_POLARITY_MISMATCH",
                f"dispatch status {receipt.status} conflicts with step reward effect_state {rew_effect_state!r}",
            )
        mem_reward = step_reward_result.get("memory_reward")
        if (
            isinstance(mem_reward, bool)
            or not isinstance(mem_reward, (int, float))
            or not math.isfinite(float(mem_reward))
            or not (0.0 <= float(mem_reward) <= 1.0)
        ):
            return _reject(
                "GENERIC_STRATEGY_EPISODE_MEMORY_REWARD_INVALID",
                "normalized memory_reward must be finite within [0.0, 1.0]",
            )
        raw_env_val = step_reward_result.get("raw_env_reward", step_reward_result.get("reward", 0.0))
        if (
            isinstance(raw_env_val, bool)
            or not isinstance(raw_env_val, (int, float))
            or not math.isfinite(float(raw_env_val))
        ):
            return _reject(
                "GENERIC_STRATEGY_EPISODE_MEMORY_REWARD_INVALID",
                "raw_env_reward must be finite",
            )
        reward_fields = {
            "reward": round(float(mem_reward), 6),
            "raw_env_reward": round(float(raw_env_val), 6),
            "reward_contract_version": _stable(step_reward_result.get("reward_contract_version")) or "verifiable_env_reward_v2",
            "causal_effect_state": rew_effect_state,
        }
    attribution = {
        "schema": GENERIC_STRATEGY_EPISODE_ATTRIBUTION_SCHEMA,
        "contract": GENERIC_STRATEGY_EPISODE_ATTRIBUTION_CONTRACT,
        "memory_scope_id": active.memory_scope_id,
        "strategy_id": active.strategy_id,
        "strategy_set_revision": active.strategy_set_revision,
        "candidate_id": active.candidate_id,
        "active_intent_id": active.intent_id,
        "intent_kind": active.intent_kind,
        "arbitration_revision": active.arbitration_revision,
        "scene_identity": deepcopy(active.scene_identity),
        "source_evidence_ids": list(active.source_evidence_ids),
        "base_utility": int(active.base_utility),
        "memory_utility_delta": int(active.memory_utility_delta),
        "effective_utility": int(active.utility),
        "utility_provenance": deepcopy(active.utility_provenance),
        "strategy_snapshot_revision": int(active.strategy_snapshot_revision),
        "strategy_snapshot_hash": active.strategy_snapshot_hash,
        "dispatch_id": receipt.dispatch_id,
        "dispatch_receipt_id": receipt.receipt_id,
        "dispatch_status": receipt.status,
        "goal_id": receipt.goal_id,
        "binding_id": receipt.binding_id,
        "executor_ref": receipt.executor_ref,
        "executor_invoked": True,
        "dispatch_issued": True,
        "real_input": bool(receipt.real_input),
        "controller_started": bool(receipt.controller_started),
        "terminal_feedback_id": _stable(feedback.get("feedback_id")),
        "terminal_feedback_status": expected_feedback_status,
        "duration_ms": duration_ms,
        "verified": True,
        "success": bool(success),
        "outcome": "success" if success else "verified_failure",
        "cancelled": False,
        "timed_out": False,
        "stale": False,
        "generation_mismatch": False,
        "preempted_before_meaningful_completion": False,
        "runner_memory_write": False,
        "blueprint_mutation": False,
        **reward_fields,
    }
    return GenericStrategyEpisodeAttributionResult(
        True,
        attribution=attribution,
        detail=(
            "verified generic strategy dispatch success attribution"
            if success
            else "verified generic strategy dispatch failure attribution"
        ),
    )


__all__ = [
    "STRATEGY_DISPATCH_EVIDENCE_SCHEMA",
    "STRATEGY_DISPATCH_EVIDENCE_CONTRACT",
    "build_strategy_dispatch_evidence",
    "build_strategy_dispatch_evidence_for_controller",
    "build_strategy_dispatch_evidence_for_orchestrator_episode",
    "GENERIC_STRATEGY_EPISODE_ATTRIBUTION_SCHEMA",
    "GENERIC_STRATEGY_EPISODE_ATTRIBUTION_CONTRACT",
    "GenericStrategyEpisodeAttributionResult",
    "attribute_candidate_dispatch_episode",
]
