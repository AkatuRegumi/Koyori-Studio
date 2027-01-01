from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
import math
import time
from typing import Any, Mapping

from automation_studio.scene_state_source import compare_scene_state_recency, project_scene_state_age_validity

ACTION_EFFECT_VERIFICATION_OP = "verify_action_effect"
ACTION_EFFECT_VERIFICATION_SCHEMA = "action_effect_verification_result_v0_1"
ACTION_EFFECT_VERIFICATION_CONTRACT = (
    "receipt_anchored_post_action_scene_effect_verification_v0_1"
)
SUPPORTED_EFFECT_KINDS = frozenset(
    {
        "target_absent",
        "target_present",
        "scene_path_equals",
        "scene_path_not_equals",
    }
)

CAUSAL_VERIFICATION_CONTRACT = "exact_run_action_observable_before_after_boundary_v0_1"


def _evidence_hash(value: Any) -> str:
    return "sha256:" + sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def _finite_number(value: Any) -> float:
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return 0.0
    return number if math.isfinite(number) and not isinstance(value, bool) else 0.0


def effect_value_observed(value: Any, expected: Any) -> bool:
    """A present but unknown/malformed value cannot establish a predicate fact."""
    if isinstance(expected, bool):
        return isinstance(value, bool)
    if isinstance(expected, (int, float)):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    return type(value) is type(expected)


def scene_age_evidence(scene: Mapping[str, Any], *, now_monotonic: float) -> dict[str, Any]:
    """Bounded same-evidence timing facts; no pixels, paths or user content.

    Missing producer fields stay missing. An observation timestamp is neither
    a capture timestamp nor an input issue timestamp.
    """
    manifest = _mapping(_mapping(scene.get("perception")).get("frame_manifest"))
    validity = project_scene_state_age_validity(scene, now_ms=now_monotonic * 1000)
    invalid_times = [key for facts, key in (
        (scene, "observed_at_ms"), (scene, "expires_at_ms"), (manifest, "captured_at_monotonic")
    ) if key in facts and _finite_number(facts[key]) <= 0]
    result = {
        **validity.to_dict(),
        "frame_id": str(scene.get("frame_id", manifest.get("frame_id", ""))),
        "captured_at_monotonic": _finite_number(manifest["captured_at_monotonic"]) if "captured_at_monotonic" in manifest else None,
        "expires_at_ms": _finite_number(scene["expires_at_ms"]) if "expires_at_ms" in scene else None,
        **{key: manifest.get(key) for key in (
            "backend_id", "source_generation", "backend_generation", "device_generation", "window_generation"
        )},
    }
    if invalid_times:
        result.update(status="UNKNOWN", is_current=False, reason="observation_time_invalid", invalid_time_fields=invalid_times)
        for key in ("observed_at_ms", "now_ms", "age_ms"):
            result[key] = _finite_number(result[key])
    return result


def causal_scene_boundary(
    before: Mapping[str, Any], after: Mapping[str, Any], *, run_id: str,
    action_id: str, action_started_monotonic: float, interrupted: bool = False,
    before_context: Mapping[str, Any] | None = None,
    after_context: Mapping[str, Any] | None = None,
    now_monotonic: float | None = None,
) -> dict[str, Any]:
    """Read existing evidence only; this is no observation or execution owner.

    Admissibility means ordered observations around an exact exclusive application
    action with no *observed* conflict. It cannot identify an unobservable actor or
    establish absolute physical causation. Materialization-local generations may
    restart only with unchanged explicit product source/target provenance.
    """
    result = {
        "contract": CAUSAL_VERIFICATION_CONTRACT, "run_id": str(run_id),
        "action_id": str(action_id), "admissible": False, "reason": "",
        "action_started_monotonic": _finite_number(action_started_monotonic),
        "before_scene_hash": _evidence_hash(before), "after_scene_hash": _evidence_hash(after),
        "before_context_hash": _evidence_hash(before_context),
        "after_context_hash": _evidence_hash(after_context),
        "physical_causality_proven": False,
    }
    def finish(reason: str) -> dict[str, Any]:
        result["reason"] = reason
        return result
    if not run_id or not action_id:
        return finish("CAUSAL_EXACT_RUN_ACTION_REQUIRED")
    if interrupted:
        return finish("CAUSAL_RUN_INTERRUPTED")
    if before.get("fresh") is not True or after.get("fresh") is not True:
        return finish("CAUSAL_FRESH_BEFORE_AFTER_REQUIRED")
    action_started_monotonic = _finite_number(action_started_monotonic)
    now = _finite_number(time.monotonic() if now_monotonic is None else now_monotonic)
    if action_started_monotonic <= 0 or now <= 0:
        return finish("CAUSAL_ACTION_BOUNDARY_REQUIRED")
    for scene in (before, after):
        manifest = _mapping(_mapping(scene.get("perception")).get("frame_manifest"))
        if not scene.get("frame_id", manifest.get("frame_id")):
            return finish("CAUSAL_OBSERVATION_IDENTITY_REQUIRED")
        for key, facts in (("observed_at_ms", scene), ("captured_at_monotonic", manifest), ("expires_at_ms", scene)):
            if key in facts and _finite_number(facts[key]) <= 0:
                return finish("CAUSAL_OBSERVATION_TIME_INVALID")
    result["before_timing"] = scene_age_evidence(before, now_monotonic=action_started_monotonic)
    result["after_timing"] = scene_age_evidence(after, now_monotonic=now)
    if not result["before_timing"]["is_current"]:
        return finish("CAUSAL_BASELINE_NOT_CURRENT_AT_ACTION")
    if not result["after_timing"]["is_current"]:
        return finish("CAUSAL_POST_OBSERVATION_NOT_CURRENT")
    for scene in (before, after):
        provenance = _mapping(_mapping(scene.get("perception")).get("frame_manifest"))
        for facts in (scene, _mapping(provenance.get("metadata"))):
            if facts.get("application_run_id") and facts["application_run_id"] != run_id:
                return finish("CAUSAL_FOREIGN_RUN_EVIDENCE")
            if facts.get("action_id") and facts["action_id"] != action_id:
                return finish("CAUSAL_FOREIGN_ACTION_EVIDENCE")
    pre = _mapping(_mapping(before.get("perception")).get("frame_manifest"))
    post = _mapping(_mapping(after.get("perception")).get("frame_manifest"))
    same_materialization = pre.get("materialization_id") == post.get("materialization_id")
    keys = ("source_generation", "backend_generation", "device_generation", "window_generation", "coordinate_space")
    if same_materialization and any((k in pre or k in post) and post.get(k) != pre.get(k) for k in keys):
        return finish("CAUSAL_GENERATION_CHANGED")
    product_keys = ("product_window_target_profile_id", "product_binding_generation", "product_window_generation")
    pre_metadata, post_metadata = _mapping(pre.get("metadata")), _mapping(post.get("metadata"))
    if any((k in pre_metadata or k in post_metadata) and post_metadata.get(k) != pre_metadata.get(k) for k in product_keys):
        return finish("CAUSAL_PRODUCT_GENERATION_CHANGED")
    if before_context and before_context != after_context:
        return finish("CAUSAL_PRODUCT_CONTEXT_CHANGED")
    if not same_materialization and (not before_context or not after_context
        or not before_context.get("source_blueprint_path") or not before_context.get("source_identity")):
        return finish("CAUSAL_PRODUCT_CONTEXT_REQUIRED")
    pre_time = _finite_number(pre.get("captured_at_monotonic", 0))
    post_time = _finite_number(post.get("captured_at_monotonic", 0))
    if pre_time > 0 and post_time > 0:
        # Monotonic clocks can also be quantized (notably on Windows). The
        # existing recency contract requires a distinct formal observation at a
        # tied timestamp; producer program order supplies the action boundary.
        ordered = pre_time <= action_started_monotonic <= post_time
    else:
        pre_time = _finite_number(before.get("observed_at_ms", 0))
        post_time = _finite_number(after.get("observed_at_ms", 0))
        # Millisecond timestamps are quantized; existing recency additionally
        # requires distinct formal observations when timestamps tie.
        anchor_ms = int(action_started_monotonic * 1000)
        ordered = 0 < pre_time <= anchor_ms <= post_time
    if not ordered or not compare_scene_state_recency(before, after).is_newer:
        return finish("CAUSAL_POST_OBSERVATION_NOT_AFTER_ACTION")
    if before.get("expires_at_ms") and int(action_started_monotonic * 1000) > _finite_number(before["expires_at_ms"]):
        return finish("CAUSAL_BASELINE_EXPIRED_BEFORE_ACTION")
    result["admissible"] = True
    return finish("CAUSAL_OBSERVABLE_BOUNDARY_ADMISSIBLE")


def causal_effect_verdict(boundary: Mapping[str, Any], *, before_satisfied: bool,
                          after_satisfied: bool, values_observed: bool,
                          effect_contract: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """A value match alone is neither an action effect nor a negative proof."""
    outcome = "UNKNOWN"
    reason = str(boundary.get("reason", "CAUSAL_BOUNDARY_REQUIRED"))
    if boundary.get("admissible") is True:
        if not values_observed:
            reason = "CAUSAL_EFFECT_VALUES_UNOBSERVED"
        elif before_satisfied:
            reason = "CAUSAL_EFFECT_ALREADY_TRUE_BEFORE_ACTION"
        else:
            outcome = "CONFIRMED" if after_satisfied else "REJECTED"
            reason = "CAUSAL_EFFECT_TRANSITION_OBSERVED" if after_satisfied else "CAUSAL_FRESH_NEGATIVE_OBSERVED"
    proof = {**dict(boundary), "outcome": outcome, "reason": reason,
             "before_satisfied": bool(before_satisfied), "after_satisfied": bool(after_satisfied),
             "values_observed": bool(values_observed)}
    proof.pop("evidence_ref", None)
    if effect_contract is not None:
        proof["effect_contract_hash"] = _evidence_hash(effect_contract)
    proof["evidence_ref"] = "causal-verification:" + _evidence_hash(proof)
    return proof


def causal_verdict_matches(value: Any, *, run_id: str, action_id: str,
                          effect_contract: Mapping[str, Any] | None = None) -> bool:
    proof = dict(value) if isinstance(value, Mapping) else {}
    ref = proof.pop("evidence_ref", "")
    return bool(proof.get("contract") == CAUSAL_VERIFICATION_CONTRACT
        and proof.get("run_id") == run_id and proof.get("action_id") == action_id
        and run_id and action_id and proof.get("admissible") is True
        and proof.get("physical_causality_proven") is False
        and proof.get("values_observed") is True and proof.get("before_satisfied") is False
        and proof.get("outcome") in {"CONFIRMED", "REJECTED"}
        and (effect_contract is None or proof.get("effect_contract_hash") == _evidence_hash(effect_contract))
        and ref == "causal-verification:" + _evidence_hash(proof))


def terminal_receipt_truth(receipt: Mapping[str, Any], *,
    postcondition_verification: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Separate canonical terminal, effect and physical release facts.

    A value projection is not a trust signature. Learning writers must obtain or
    compare this Receipt through the existing application owner before admission.
    """
    run_id = str(receipt.get("run_id", ""))
    state = str(receipt.get("run_state", ""))
    control = _mapping(receipt.get("terminal_control"))
    interrupted = bool(state in {"cancelled", "stopped", "timed_out", "timeout"}
        or control.get("cancel_requested") or control.get("stop_requested"))
    canonical_terminal = bool(run_id and receipt.get("phase") in {"finished", "product_execution"}
        and control.get("terminal") is True
        and state in {"completed", "failed", "cancelled", "stopped", "timed_out", "timeout"}
        and receipt.get("runner_run_id") == run_id and receipt.get("runner_started") is True
        and receipt.get("identity_match") is True and receipt.get("standard_compiler") is True
        and receipt.get("unique_runner") is True and receipt.get("second_runner") is False)
    cleanup = _mapping(receipt.get("terminal_cleanup_receipt"))
    body_clean = bool(canonical_terminal and cleanup.get("run_id") == run_id
        and cleanup.get("schema") == "canonical_terminal_cleanup_receipt_v0_1"
        and cleanup.get("cleanup_complete") is True
        and cleanup.get("terminal_input_release_confirmed") is True)
    verification = _mapping(receipt.get("semantic_verification"))
    proof = _mapping(verification.get("causal_verification"))
    action_id = str(proof.get("action_id", ""))
    external = _mapping(postcondition_verification)
    if external:
        proof = _mapping(external.get("causal_verification"))
        action_id = run_id
    valid_proof = bool(canonical_terminal and not interrupted and causal_verdict_matches(
        proof, run_id=run_id, action_id=action_id,
        effect_contract=_mapping(external.get("verification_contract")) if external else None)
        and (not external or (external.get("source_run_id") == run_id
            and proof.get("action_started_monotonic") == receipt.get("run_started_monotonic"))))
    effect_state = "VERIFIED" if valid_proof and proof.get("outcome") == "CONFIRMED" else (
        "REJECTED" if valid_proof and proof.get("outcome") == "REJECTED" else "EFFECT_UNKNOWN")
    execution_succeeded = bool(canonical_terminal and not interrupted
        and state == "completed" and receipt.get("ok") is True and not receipt.get("error"))
    return {"run_id": run_id, "canonical_terminal": canonical_terminal,
        "run_state": state, "interrupted": interrupted,
        "execution_succeeded": execution_succeeded, "effect_state": effect_state,
        "body_clean": body_clean,
        "verified_learning_eligible": execution_succeeded and body_clean and effect_state == "VERIFIED",
        "retry_safe": False if receipt.get("runner_started") is True else None}


def canonical_effect_classification(
    receipt: Mapping[str, Any],
    *,
    postcondition_verification: Mapping[str, Any] | None = None,
) -> str:
    """Classify canonical effect strictly as VERIFIED, REJECTED, UNVERIFIED, or UNKNOWN.

    Delegates causal/identity proof entirely to ``terminal_receipt_truth``.
    Stripped summaries or incomplete external verification objects are never
    treated as VERIFIED or UNVERIFIED and fail closed to UNKNOWN.
    """
    truth = terminal_receipt_truth(receipt, postcondition_verification=postcondition_verification)
    if truth["effect_state"] == "VERIFIED":
        return "VERIFIED"
    if truth["effect_state"] == "REJECTED":
        return "REJECTED"
    if (
        truth["canonical_terminal"]
        and not truth["interrupted"]
        and truth["execution_succeeded"]
        and truth["body_clean"]
        and not postcondition_verification
    ):
        verification = _mapping(receipt.get("semantic_verification"))
        raw_state = str(verification.get("state", "") or "").strip().upper()
        if raw_state in {"", "UNVERIFIED"} and not _mapping(verification.get("causal_verification")):
            return "UNVERIFIED"
    return "UNKNOWN"


def canonical_result_verification(result: Any, *, run_id: str, project: Any = None) -> tuple[str, str, str, tuple[str, ...], str, dict[str, Any]]:
    """Read only actual canonical executor/verifier outputs; allocate no owner.

    Shared by the product Receipt and Player 2. Caller must revalidate the exact
    application terminal and physical cleanup before successful learning.
    """
    def _text_value(value: Any) -> str:
        return str(value or "").strip()

    def _evidence(value: Any) -> tuple[str, ...]:
        if not isinstance(value, (list, tuple)):
            return ()
        return tuple(dict.fromkeys(str(item) for item in value if str(item)))[:32]

    def _verifier_goal(node_id: str) -> str:
        # Only the exact authored predicate can verify a self-authored Goal.
        if project is None:
            return ""
        meta = _mapping(project.meta)
        draft = _mapping(meta.get("self_authoring_draft"))
        contract = _mapping(_mapping(meta.get("self_authoring_environment_contract")).get("verification"))
        node = next((node for node in project.nodes if node.id == node_id), None)
        params = _mapping(getattr(node, "params", {}))
        equal = contract.get("operator") in {"==", "eq", "truthy", "falsy"}
        kind = "scene_path_equals" if equal else (
            "scene_path_not_equals" if contract.get("operator") in {"!=", "ne"} else ""
        )
        if (kind and params.get("effect_kind") == kind and params.get("scene_path") == contract.get("scene_path")
                and params.get("expected_value") == contract.get("expected")):
            return str(draft.get("goal_id", ""))
        return ""

    if task_verification := getattr(result, "task_verification", None):
        # The Runner reduced every visit while its exact input receipt and
        # post-observation were still available, including prior rounds.
        if result.run_id != run_id:
            return "UNKNOWN", "", "CAUSAL_FOREIGN_RUN_EVIDENCE", (), "", {}
        node_id = task_verification["node_id"]
        proof = task_verification["causal_verification"]
        state = task_verification["state"]
        if (getattr(result, "run_state", "") in {"cancelled", "stopped", "timeout"}
                or _mapping(getattr(result, "run_control", {})).get("cancel_requested")
                or _mapping(getattr(result, "run_control", {})).get("stop_requested")):
            return "UNKNOWN", "", "运行中断，效果证据不足", (), "", {}
        source = ""
        if proof:
            latest = result.data_outputs.get(node_id, {}).get("verification_result", {})
            source = (f"data_outputs.{node_id}.verification_result.causal_verification"
                      if proof == latest.get("causal_verification") else "task_verification.causal_verification")
        return (state, _verifier_goal(node_id), task_verification["reason"],
                (proof["evidence_ref"],) if proof else (), source, proof)

    def _walk(
        value: Any,
        *,
        path: str,
        depth: int = 0,
        inherited_goal: str = "",
        inherited_reason: str = "",
        inherited_evidence: tuple[str, ...] = (),
        inherited_action: str = "",
    ) -> tuple[str, str, str, tuple[str, ...], str, dict[str, Any]] | None:
        if depth > 8:
            return None
        if isinstance(value, Mapping):
            envelope = value.get("dispatch_envelope")
            envelope = envelope if isinstance(envelope, Mapping) else {}
            goal = (
                _text_value(value.get("goal_id"))
                or _text_value(envelope.get("goal_id"))
                or inherited_goal
            )
            reason = (
                _text_value(value.get("terminal_reason"))
                or _text_value(value.get("detail"))
                or _text_value(value.get("reason"))
                or inherited_reason
            )
            evidence = (
                _evidence(value.get("source_evidence_ids"))
                or _evidence(value.get("evidence_ids"))
                or _evidence(envelope.get("source_evidence_ids"))
                or inherited_evidence
            )
            action = _text_value(value.get("dispatch_id")) or _text_value(envelope.get("dispatch_id")) or inherited_action
            proof = value.get("causal_verification")
            if value.get("schema_version") == "runtime_controller_task_result_v0_1":
                task_outcome = str(value.get("outcome", "") or "")
                if task_outcome in {"cancelled", "timeout", "timed_out"}:
                    return "UNVERIFIED", goal, reason, evidence, path, {}
                ctrl = value.get("controller_result") if isinstance(value.get("controller_result"), Mapping) else {}
                ctrl_proof = ctrl.get("terminal_causal_verification")
                ctrl_goal = _text_value(ctrl.get("terminal_goal_id")) or _text_value(ctrl.get("goal_id")) or goal
                ctrl_action = _text_value(ctrl.get("terminal_dispatch_id")) or _text_value(ctrl.get("dispatch_id")) or action
                if isinstance(ctrl_proof, Mapping) and causal_verdict_matches(ctrl_proof, run_id=run_id, action_id=ctrl_action):
                    verdict_outcome = str(ctrl_proof.get("outcome", "") or "")
                    if verdict_outcome == "CONFIRMED" and value.get("ok") is True and task_outcome == "success":
                        return (
                            "VERIFIED",
                            ctrl_goal,
                            reason,
                            tuple(dict.fromkeys((*evidence, ctrl_proof["evidence_ref"]))),
                            path + ".controller_result.terminal_causal_verification",
                            dict(ctrl_proof),
                        )
                    if verdict_outcome == "REJECTED" and value.get("ok") is False and task_outcome in {"failure", "failed"}:
                        return (
                            "REJECTED",
                            ctrl_goal,
                            reason,
                            tuple(dict.fromkeys((*evidence, ctrl_proof["evidence_ref"]))),
                            path + ".controller_result.terminal_causal_verification",
                            dict(ctrl_proof),
                        )
                if task_outcome in {"failure", "failed"}:
                    # A verified pulse is only a sub-action. It cannot replace the
                    # exact enclosing ControllerTask's interrupted terminal boundary.
                    return "UNVERIFIED", goal, reason, evidence, path, {}
            if value.get("schema_version") in {"semantic_action_executor_result_v0_1", ACTION_EFFECT_VERIFICATION_SCHEMA}:
                if causal_verdict_matches(proof, run_id=run_id, action_id=action):
                    state = "VERIFIED" if proof["outcome"] == "CONFIRMED" else "REJECTED"
                    return state, goal, reason, tuple(dict.fromkeys((*evidence, proof["evidence_ref"]))), path + ".causal_verification", dict(proof)
                return "UNVERIFIED", goal, reason, evidence, path, {}

            selected_child = None
            for key, child in value.items():
                if key in {"before_scene", "after_scene"}:
                    continue
                found = _walk(
                    child,
                    path=f"{path}.{key}",
                    depth=depth + 1,
                    inherited_goal=goal,
                    inherited_reason=reason,
                    inherited_evidence=evidence,
                    inherited_action=action,
                )
                if found is not None:
                    if found[0] == "UNVERIFIED":
                        return found
                    selected_child = found
            return selected_child
        elif isinstance(value, (list, tuple)):
            selected_child = None
            for index, child in enumerate(value[:64]):
                found = _walk(
                    child,
                    path=f"{path}[{index}]",
                    depth=depth + 1,
                    inherited_goal=inherited_goal,
                    inherited_reason=inherited_reason,
                    inherited_evidence=inherited_evidence,
                    inherited_action=inherited_action,
                )
                if found is not None:
                    if found[0] == "UNVERIFIED":
                        return found
                    selected_child = found
            return selected_child
        return None

    unknown = ("UNVERIFIED", "", "", (), "", {})
    selected = None
    sections = (
        ("goal_dispatch_results", getattr(result, "goal_dispatch_results", {}) or {}),
        ("controller_task_results", getattr(result, "controller_task_results", {}) or {}),
    )
    for name, section in sections:
        found = _walk(section, path=name)
        if found is not None:
            selected = found
    # A literal/UI/controller completion boolean cannot become effect truth.
    # The actual canonical trace identifies the existing verification op.
    for event in getattr(result, "trace", ()):
        action_receipt = _mapping(getattr(result, "input_results", {}).get(event.node_id))
        action = _mapping(action_receipt.get("canonical_action"))
        issued = _finite_number(_mapping(action_receipt.get("metadata")).get("input_dispatch_issued_at_monotonic"))
        if selected and action.get("run_id") == run_id and action.get("action_id") != selected[5].get("action_id") and (
            not issued or issued >= _finite_number(selected[5].get("action_started_monotonic"))):
            selected = None
        if getattr(event, "op", "") != "verify_action_effect":
            continue
        output = getattr(result, "data_outputs", {}).get(event.node_id, {})
        proof_result = output.get("verification_result", {})
        proof = proof_result.get("causal_verification", {})
        action_id = str(proof.get("action_id", ""))
        owned = any(r.get("canonical_action", {}).get("action_id") == action_id
            and r.get("canonical_action", {}).get("run_id") == run_id
            for r in getattr(result, "input_results", {}).values())
        selected = None
        if owned:
            found = _walk(proof_result, path=f"data_outputs.{event.node_id}.verification_result", inherited_action=action_id)
            if found is not None:
                selected = (found[0], found[1] or _verifier_goal(event.node_id), *found[2:])
    return selected or unknown


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _target_metadata(action_target: Mapping[str, Any] | None) -> dict[str, Any]:
    target = _mapping(action_target)
    return dict(_mapping(target.get("metadata")))


def target_identity_from_action_target(action_target: Mapping[str, Any] | None) -> str:
    metadata = _target_metadata(action_target)
    return str(
        metadata.get("target_identity")
        or metadata.get("target_track_id")
        or metadata.get("target_entity_id")
        or metadata.get("target_id")
        or ""
    )


def _entity_identities(entity: Mapping[str, Any]) -> set[str]:
    return {
        str(entity.get("track_id", "") or ""),
        str(entity.get("stable_identity", "") or ""),
        str(entity.get("entity_id", "") or ""),
    } - {""}


def target_present(scene_state: Mapping[str, Any] | None, target_identity: str) -> bool:
    if not target_identity:
        return False
    scene = _mapping(scene_state)
    for raw in list(scene.get("entities", []) or []):
        if not isinstance(raw, Mapping):
            continue
        if raw.get("visible") is not True:
            continue
        if target_identity in _entity_identities(raw):
            return True
    return False


ENTITY_OBSERVATION_COVERAGE_CONTRACT = "observer_evaluated_entity_absence_coverage_v0_1"


def _target_absence_coverage(
    scene_state: Mapping[str, Any],
    action_target: Mapping[str, Any] | None,
) -> tuple[bool, dict[str, Any]]:
    metadata = _target_metadata(action_target)
    raw_observer_ids = metadata.get("target_source_observer_ids", [])
    required_observer_ids = {
        str(item) for item in list(raw_observer_ids or []) if str(item)
    } if isinstance(raw_observer_ids, (list, tuple, set)) else set()
    target_entity_id = str(
        metadata.get("target_entity_id")
        or metadata.get("target_id")
        or ""
    )

    perception = _mapping(scene_state.get("perception"))
    coverage = _mapping(perception.get("entity_observation_coverage"))
    contract = str(coverage.get("contract", "") or "")
    raw_records = coverage.get("records", [])
    records = [dict(item) for item in list(raw_records or []) if isinstance(item, Mapping)]

    diagnostics: dict[str, Any] = {
        "coverage_contract": contract,
        "required_observer_ids": sorted(required_observer_ids),
        "target_entity_id": target_entity_id,
        "coverage_record_count": len(records),
        "matched_coverage_records": [],
        "missing_required_observer_ids": [],
    }
    if contract != ENTITY_OBSERVATION_COVERAGE_CONTRACT:
        diagnostics["coverage_reason"] = "entity_observation_coverage_unavailable"
        return False, diagnostics

    def _entity_id_matches(row_entity_id: str) -> bool:
        if not target_entity_id or not row_entity_id:
            return False
        return (
            target_entity_id == row_entity_id
            or target_entity_id.startswith(row_entity_id + ":")
        )

    selected: list[dict[str, Any]] = []
    if required_observer_ids:
        by_observer: dict[str, list[dict[str, Any]]] = {}
        for row in records:
            observer_id = str(row.get("observer_id", "") or "")
            if observer_id:
                by_observer.setdefault(observer_id, []).append(row)
        missing = sorted(required_observer_ids - set(by_observer))
        diagnostics["missing_required_observer_ids"] = missing
        if missing:
            diagnostics["coverage_reason"] = "required_observer_not_evaluated"
            return False, diagnostics
        for observer_id in sorted(required_observer_ids):
            selected.extend(by_observer[observer_id])
    elif target_entity_id:
        selected = [
            row for row in records
            if _entity_id_matches(str(row.get("entity_id", "") or ""))
        ]
        if not selected:
            diagnostics["coverage_reason"] = "target_entity_observer_not_identified"
            return False, diagnostics
    else:
        diagnostics["coverage_reason"] = "target_observer_provenance_missing"
        return False, diagnostics

    diagnostics["matched_coverage_records"] = [dict(row) for row in selected]
    authoritative = bool(selected) and all(
        row.get("authoritative_absence") is True
        and row.get("component_extraction_complete") is True
        and row.get("matched") is False
        for row in selected
    )
    diagnostics["coverage_reason"] = (
        "authoritative_target_absence_observed"
        if authoritative
        else "target_absence_not_authoritatively_observed"
    )
    return authoritative, diagnostics


def _path_value(root: Mapping[str, Any], path: str) -> tuple[bool, Any]:
    current: Any = root
    for part in [item for item in str(path or "").split(".") if item]:
        if not isinstance(current, Mapping) or part not in current:
            return False, None
        current = current[part]
    return True, current


ORCHESTRATOR_EPISODE_CAUSAL_SCHEMA = "orchestrator_episode_causal_verdict_v0_1"
ORCHESTRATOR_EPISODE_SUMMARY_SCHEMA = "orchestrator_episode_verification_summary_v0_1"
SUPPORTED_ORCHESTRATOR_POSTCONDITION_KINDS = frozenset(
    {
        "observation_matched",
        "scene_path_equals",
        "scene_path_not_equals",
        "scene_path_increased",
        "scene_path_decreased",
        "scene_path_changed",
    }
)


def _observation_lineage(observation: Mapping[str, Any]) -> dict[str, Any]:
    perception = _mapping(observation.get("perception"))
    metadata = _mapping(observation.get("metadata"))
    manifest = _mapping(perception.get("frame_manifest")) or _mapping(metadata.get("frame_manifest"))
    manifest_meta = _mapping(manifest.get("metadata"))
    obs_manifest = _mapping(perception.get("observation_manifest"))
    obs_sources = _mapping(obs_manifest.get("sources")) if obs_manifest else {}
    obs_source_lineage: dict[str, Any] = {}
    if obs_sources:
        for name, raw_src in sorted(obs_sources.items()):
            src = _mapping(raw_src)
            proc = _mapping(src.get("process"))
            proc_lineage = (
                {
                    "pid": proc.get("pid"),
                    "creation_time_filetime": proc.get("creation_time_filetime"),
                    "executable_sha256": str(proc.get("executable_sha256", "") or ""),
                    "architecture": str(proc.get("architecture", "") or ""),
                }
                if proc
                else {}
            )
            obs_source_lineage[str(name)] = {
                "provider_id": str(src.get("provider_id", "") or ""),
                "provider_version": str(src.get("provider_version", "") or ""),
                "provider_kind": str(src.get("provider_kind", "") or ""),
                "source_locator_sha256": str(src.get("source_locator_sha256", "") or ""),
                "generation": src.get("generation"),
                "window_hwnd": src.get("window_hwnd"),
                "capture_identity": src.get("capture_identity"),
                "process": proc_lineage,
            }
    return {
        "provider_id": str(
            manifest.get("provider_id")
            or metadata.get("provider_id")
            or observation.get("provider_id")
            or ""
        ),
        "backend_id": str(manifest.get("backend_id") or ""),
        "coordinate_space": str(
            manifest.get("coordinate_space")
            or observation.get("coordinate_space")
            or ""
        ),
        "source_generation": manifest.get("source_generation", manifest_meta.get("source_generation")),
        "backend_generation": manifest.get("backend_generation", manifest_meta.get("backend_generation")),
        "device_generation": manifest.get("device_generation", manifest_meta.get("device_generation")),
        "window_generation": manifest.get("window_generation", manifest_meta.get("window_generation")),
        "product_window_target_profile_id": manifest_meta.get("product_window_target_profile_id"),
        "product_binding_generation": manifest_meta.get("product_binding_generation"),
        "product_window_generation": manifest_meta.get("product_window_generation"),
        "product_window_target_lease_id": manifest_meta.get("product_window_target_lease_id"),
        "observation_materialization_id": str(obs_manifest.get("materialization_id", "") or ""),
        "observation_sources": obs_source_lineage,
    }


def normalize_observation_anchor(observation: Mapping[str, Any] | None) -> dict[str, Any]:
    """Extract bounded timing, lineage and observable value facts from SceneState or recognition."""
    if not isinstance(observation, Mapping) or not observation:
        return {}
    perception = _mapping(observation.get("perception"))
    metadata = _mapping(observation.get("metadata"))
    manifest = _mapping(perception.get("frame_manifest")) or _mapping(metadata.get("frame_manifest"))
    obs_manifest = _mapping(perception.get("observation_manifest"))
    obs_sources = _mapping(obs_manifest.get("sources")) if obs_manifest else {}
    frame_id = str(
        observation.get("frame_id")
        or manifest.get("frame_id")
        or obs_manifest.get("observation_id")
        or metadata.get("frame_id")
        or ""
    ).strip()
    captured_raw = (
        observation.get("captured_at_monotonic")
        if "captured_at_monotonic" in observation
        else manifest.get("captured_at_monotonic")
    )
    frame_cap = _finite_number(captured_raw) if captured_raw is not None else 0.0
    captured_at_monotonic = frame_cap
    structured_time_invalid = False
    min_source_expires_at_monotonic = 0.0
    if obs_sources:
        valid_src_times: list[float] = []
        valid_src_expires: list[float] = []
        for raw_src in obs_sources.values():
            src = _mapping(raw_src)
            if src.get("fresh") is False:
                structured_time_invalid = True
                break
            raw_obs_t = src.get("observed_at_monotonic")
            if isinstance(raw_obs_t, bool) or not isinstance(raw_obs_t, (int, float)):
                structured_time_invalid = True
                break
            obs_t = float(raw_obs_t)
            if not math.isfinite(obs_t) or obs_t <= 0.0:
                structured_time_invalid = True
                break
            valid_src_times.append(obs_t)
            raw_exp_t = src.get("expires_at_monotonic")
            if raw_exp_t is not None:
                if isinstance(raw_exp_t, bool) or not isinstance(raw_exp_t, (int, float)) or not math.isfinite(float(raw_exp_t)):
                    structured_time_invalid = True
                    break
                if float(raw_exp_t) > 0.0:
                    valid_src_expires.append(float(raw_exp_t))
        if structured_time_invalid or not valid_src_times:
            structured_time_invalid = True
            captured_at_monotonic = 0.0
        else:
            min_src_t = min(valid_src_times)
            captured_at_monotonic = min(frame_cap, min_src_t) if frame_cap > 0.0 else min_src_t
            if valid_src_expires:
                min_source_expires_at_monotonic = min(valid_src_expires)
    observed_at_ms = _finite_number(observation.get("observed_at_ms", 0)) if "observed_at_ms" in observation else 0.0
    expires_at_ms = _finite_number(observation.get("expires_at_ms", 0)) if "expires_at_ms" in observation else 0.0
    max_age_ms = _finite_number(
        observation.get("max_age_ms", observation.get("ttl_ms", 0))
    )
    if max_age_ms <= 0 and expires_at_ms > 0 and observed_at_ms > 0 and expires_at_ms > observed_at_ms:
        max_age_ms = expires_at_ms - observed_at_ms
    is_scene = bool(perception or "facts" in observation or "entities" in observation or "observed_at_ms" in observation)
    matched_present = ("matched" in observation) or ("hit" in observation)
    matched_val = bool(observation.get("matched", observation.get("hit", False))) if matched_present else None
    application_run_id = str(
        observation.get("application_run_id")
        or _mapping(manifest.get("metadata")).get("application_run_id")
        or metadata.get("application_run_id")
        or ""
    )
    action_id = str(
        observation.get("action_id")
        or _mapping(manifest.get("metadata")).get("action_id")
        or metadata.get("action_id")
        or ""
    )
    return {
        "kind": "scene_state" if is_scene else "recognition",
        "frame_id": frame_id,
        "captured_at_monotonic": captured_at_monotonic,
        "structured_time_invalid": structured_time_invalid,
        "min_source_expires_at_monotonic": min_source_expires_at_monotonic,
        "observed_at_ms": observed_at_ms,
        "expires_at_ms": expires_at_ms,
        "max_age_ms": max_age_ms,
        "fresh_flag": observation.get("fresh") if "fresh" in observation else None,
        "lineage": _observation_lineage(observation),
        "matched_present": matched_present,
        "matched": matched_val,
        "probe_ok": bool(observation.get("ok", True)) if "ok" in observation else True,
        "timed_out": bool(
            observation.get("timed_out", False)
            or metadata.get("timed_out", False)
            or str(observation.get("outcome", "")).lower() == "timeout"
            or str(observation.get("status", "")).lower() == "timeout"
        ),
        "observation_window_completed": bool(
            observation.get("observation_window_completed", False)
            or metadata.get("observation_window_completed", False)
        ),
        "application_run_id": application_run_id,
        "action_id": action_id,
        "raw_scene": dict(observation) if is_scene else {},
        "evidence_hash": _evidence_hash(
            {
                "frame_id": frame_id,
                "captured_at_monotonic": captured_at_monotonic,
                "observed_at_ms": observed_at_ms,
                "matched": matched_val,
                "lineage": _observation_lineage(observation),
                **(
                    {
                        "facts_hash": _evidence_hash(_mapping(observation.get("facts"))),
                        "measurements_hash": _evidence_hash(_mapping(observation.get("measurements"))),
                    }
                    if is_scene
                    else {}
                ),
            }
        ),
    }


def _evaluate_postcondition_predicate(
    anchor: Mapping[str, Any],
    postcondition: Mapping[str, Any],
) -> tuple[bool, bool]:
    """Return (values_observed, satisfied) for one explicit postcondition."""
    kind = str(postcondition.get("kind", "") or "").strip()
    if kind == "observation_matched":
        expected = postcondition.get("expected")
        if not isinstance(expected, bool):
            return False, False
        if not anchor.get("matched_present") or anchor.get("probe_ok") is False:
            return False, False
        actual = anchor.get("matched")
        if not isinstance(actual, bool):
            return False, False
        return True, actual is expected
    if kind in {"scene_path_equals", "scene_path_not_equals"}:
        scene_path = str(postcondition.get("scene_path", "") or "").strip()
        if not scene_path or "expected" not in postcondition:
            return False, False
        raw_scene = _mapping(anchor.get("raw_scene"))
        if not raw_scene:
            return False, False
        found, actual = _path_value(raw_scene, scene_path)
        expected = postcondition.get("expected")
        if not found or not effect_value_observed(actual, expected):
            return False, False
        satisfied = (actual == expected) if kind == "scene_path_equals" else (actual != expected)
        return True, bool(satisfied)
    return False, False


def _anchor_fresh_at(anchor: Mapping[str, Any], *, ref_monotonic: float, default_max_age_ms: float) -> tuple[bool, str, float]:
    if not anchor or not anchor.get("frame_id"):
        return False, "CAUSAL_OBSERVATION_IDENTITY_REQUIRED", 0.0
    if anchor.get("fresh_flag") is False:
        return False, "CAUSAL_OBSERVATION_NOT_FRESH", 0.0
    if anchor.get("probe_ok") is False:
        return False, "CAUSAL_OBSERVATION_PROBE_FAILED", 0.0
    if anchor.get("structured_time_invalid") is True:
        return False, "CAUSAL_OBSERVATION_TIME_INVALID", 0.0
    cap = _finite_number(anchor.get("captured_at_monotonic", 0.0))
    obs_ms = _finite_number(anchor.get("observed_at_ms", 0.0))
    exp_ms = _finite_number(anchor.get("expires_at_ms", 0.0))
    src_exp_mono = _finite_number(anchor.get("min_source_expires_at_monotonic", 0.0))
    max_age_ms = _finite_number(anchor.get("max_age_ms", 0.0))
    if max_age_ms <= 0:
        max_age_ms = _finite_number(default_max_age_ms)
    if cap > 0:
        if cap > ref_monotonic:
            return False, "CAUSAL_OBSERVATION_IN_FUTURE", (ref_monotonic - cap) * 1000.0
        age_ms = (ref_monotonic - cap) * 1000.0
        if src_exp_mono > 0 and ref_monotonic > src_exp_mono:
            return False, "CAUSAL_OBSERVATION_EXPIRED", age_ms
        if max_age_ms > 0 and age_ms > max_age_ms:
            return False, "CAUSAL_OBSERVATION_EXPIRED", age_ms
        if exp_ms > 0 and int(ref_monotonic * 1000) > exp_ms:
            return False, "CAUSAL_OBSERVATION_EXPIRED", age_ms
        return True, "CURRENT", age_ms
    if obs_ms > 0:
        ref_ms = ref_monotonic * 1000.0
        if obs_ms > ref_ms:
            return False, "CAUSAL_OBSERVATION_IN_FUTURE", ref_ms - obs_ms
        age_ms = ref_ms - obs_ms
        if exp_ms > 0 and ref_ms > exp_ms:
            return False, "CAUSAL_OBSERVATION_EXPIRED", age_ms
        if max_age_ms > 0 and age_ms > max_age_ms:
            return False, "CAUSAL_OBSERVATION_EXPIRED", age_ms
        return True, "CURRENT", age_ms
    return False, "CAUSAL_OBSERVATION_TIME_INVALID", 0.0


def evaluate_orchestrator_episode_verdict(
    *,
    run_id: str,
    action_id: str,
    postcondition: Mapping[str, Any] | None,
    before_observation: Mapping[str, Any] | None,
    after_observation: Mapping[str, Any] | None,
    action_started_monotonic: float,
    action_completed_monotonic: float,
    now_monotonic: float,
    issued_action_count: int,
    input_clean: bool,
    interrupted: bool = False,
    window_blocked_reason: str = "",
    outcome_classification: str = "evaluate",
    child_execution_error: str = "",
    preempted_unattributed: bool = False,
    allow_after_during_continuous_action: bool = False,
    negative_evidence_observation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate one Orchestrator Handoff or Stage Cycle episode with strict causal truth.

    Observation Fact != Business Outcome != Strategy Attribution.
    Produces a standard causal_verification proof verifiable by causal_verdict_matches().
    """
    effect_contract = dict(postcondition) if isinstance(postcondition, Mapping) else {}
    before_anchor = normalize_observation_anchor(before_observation)
    after_anchor = normalize_observation_anchor(after_observation)
    neg_anchor = normalize_observation_anchor(negative_evidence_observation)

    def _finish(
        verdict: str,
        reason: str,
        *,
        admissible: bool = False,
        before_satisfied: bool = False,
        after_satisfied: bool = False,
        values_observed: bool = False,
        business_category: str = "unknown",
        before_age_ms: float = 0.0,
        after_age_ms: float = 0.0,
    ) -> dict[str, Any]:
        proof_outcome = (
            "CONFIRMED"
            if verdict == "VERIFIED"
            else "REJECTED"
            if verdict == "REJECTED"
            else "UNKNOWN"
        )
        proof: dict[str, Any] = {
            "contract": CAUSAL_VERIFICATION_CONTRACT,
            "run_id": str(run_id or ""),
            "action_id": str(action_id or ""),
            "admissible": bool(admissible),
            "reason": str(reason),
            "action_started_monotonic": _finite_number(action_started_monotonic),
            "before_scene_hash": str(before_anchor.get("evidence_hash", _evidence_hash({}))),
            "after_scene_hash": str(after_anchor.get("evidence_hash", _evidence_hash({}))),
            "before_context_hash": _evidence_hash(before_anchor.get("lineage", {})),
            "after_context_hash": _evidence_hash(after_anchor.get("lineage", {})),
            "physical_causality_proven": False,
            "outcome": proof_outcome,
            "before_satisfied": bool(before_satisfied),
            "after_satisfied": bool(after_satisfied),
            "values_observed": bool(values_observed),
            "before_timing": {"age_ms": round(before_age_ms, 3), "frame_id": before_anchor.get("frame_id", "")},
            "after_timing": {"age_ms": round(after_age_ms, 3), "frame_id": after_anchor.get("frame_id", "")},
        }
        if effect_contract:
            proof["effect_contract_hash"] = _evidence_hash(effect_contract)
        proof["evidence_ref"] = "causal-verification:" + _evidence_hash(proof)
        return {
            "schema": ORCHESTRATOR_EPISODE_CAUSAL_SCHEMA,
            "verdict": verdict,
            "reason": str(reason),
            "business_category": business_category,
            "before_frame_id": str(before_anchor.get("frame_id", "")),
            "after_frame_id": str(after_anchor.get("frame_id", "")),
            "before_captured_at_monotonic": _finite_number(before_anchor.get("captured_at_monotonic", 0.0)),
            "after_captured_at_monotonic": _finite_number(after_anchor.get("captured_at_monotonic", 0.0)),
            "issued_action_count": int(issued_action_count),
            "input_clean": bool(input_clean),
            "causal_verification": proof,
        }

    # 1. Hard safety / interruption / environment guards (fail-closed -> UNKNOWN)
    if not run_id or not action_id:
        return _finish("UNKNOWN", "CAUSAL_EXACT_RUN_ACTION_REQUIRED")
    if input_clean is not True:
        return _finish("UNKNOWN", "HANDOFF_OR_RETURN_INPUT_NOT_CLEAN", business_category="safety_blocked")
    if interrupted:
        return _finish("UNKNOWN", "CAUSAL_RUN_INTERRUPTED", business_category="interrupted")
    if window_blocked_reason:
        return _finish("UNKNOWN", f"CAUSAL_WINDOW_OR_FOCUS_LOST:{window_blocked_reason}", business_category="environment_unmet")
    if str(outcome_classification or "evaluate") == "environment_precondition_unmet":
        return _finish("UNKNOWN", "ENVIRONMENT_RESOURCE_OR_PRECONDITION_UNMET", business_category="environment_unmet")
    if preempted_unattributed:
        return _finish("UNKNOWN", "CAUSAL_ATTRIBUTION_AMBIGUOUS", business_category="interrupted")

    # 2. Explicit business postcondition contract required (no guessing!)
    kind = str(effect_contract.get("kind", "") or "").strip()
    if not effect_contract or kind not in SUPPORTED_ORCHESTRATOR_POSTCONDITION_KINDS:
        if child_execution_error:
            return _finish("UNKNOWN", f"SUBBLUEPRINT_EXECUTION_ERROR_UNVERIFIED:{child_execution_error}")
        return _finish("UNKNOWN", "POSTCONDITION_UNDECLARED")

    # 3. Actual controlled action evidence required
    require_input = bool(effect_contract.get("require_input_issued", True))
    if require_input and (int(issued_action_count) <= 0 or _finite_number(action_started_monotonic) <= 0):
        return _finish("UNKNOWN", "CAUSAL_ACTION_NOT_ISSUED")

    if _finite_number(action_started_monotonic) <= 0 or _finite_number(now_monotonic) <= 0:
        return _finish("UNKNOWN", "CAUSAL_ACTION_BOUNDARY_REQUIRED")

    # 4. Before & After observation freshness, provenance, lineage and time ordering
    default_max_age_ms = _finite_number(effect_contract.get("max_age_ms", 1500.0))
    if default_max_age_ms <= 0:
        default_max_age_ms = 1500.0
    if not before_anchor:
        return _finish("UNKNOWN", "CAUSAL_BEFORE_OBSERVATION_MISSING")
    if not after_anchor:
        if child_execution_error:
            return _finish("UNKNOWN", f"SUBBLUEPRINT_EXECUTION_ERROR_UNVERIFIED:{child_execution_error}")
        return _finish("UNKNOWN", "CAUSAL_POST_OBSERVATION_MISSING")
    if (
        _is_synthetic_orchestrator_scene(before_observation)
        or _is_synthetic_orchestrator_scene(after_observation)
        or (negative_evidence_observation is not None and _is_synthetic_orchestrator_scene(negative_evidence_observation))
    ):
        return _finish("UNKNOWN", "CAUSAL_SYNTHETIC_OBSERVATION_REJECTED")

    for anchor in (before_anchor, after_anchor):
        if anchor.get("application_run_id") and anchor["application_run_id"] != run_id:
            return _finish("UNKNOWN", "CAUSAL_FOREIGN_RUN_EVIDENCE")
        if anchor.get("action_id") and anchor["action_id"] != action_id:
            return _finish("UNKNOWN", "CAUSAL_FOREIGN_ACTION_EVIDENCE")

    act_start = _finite_number(action_started_monotonic)
    act_end = _finite_number(action_completed_monotonic) if _finite_number(action_completed_monotonic) > 0 else act_start
    pre_t = _finite_number(before_anchor.get("captured_at_monotonic", 0.0))
    post_t = _finite_number(after_anchor.get("captured_at_monotonic", 0.0))
    before_ref_t = act_start
    if allow_after_during_continuous_action and pre_t > act_start and pre_t <= max(act_end, now_monotonic):
        before_ref_t = pre_t

    before_fresh_ok, before_fresh_reason, before_age_ms = _anchor_fresh_at(
        before_anchor, ref_monotonic=before_ref_t, default_max_age_ms=default_max_age_ms
    )
    if not before_fresh_ok:
        return _finish(
            "UNKNOWN",
            "CAUSAL_BASELINE_NOT_CURRENT_AT_ACTION" if before_fresh_reason == "CAUSAL_OBSERVATION_EXPIRED" else before_fresh_reason,
            before_age_ms=before_age_ms,
        )

    after_fresh_ok, after_fresh_reason, after_age_ms = _anchor_fresh_at(
        after_anchor, ref_monotonic=now_monotonic, default_max_age_ms=default_max_age_ms
    )
    if not after_fresh_ok:
        return _finish(
            "UNKNOWN",
            "CAUSAL_POST_OBSERVATION_NOT_CURRENT" if after_fresh_reason == "CAUSAL_OBSERVATION_EXPIRED" else after_fresh_reason,
            before_age_ms=before_age_ms,
            after_age_ms=after_age_ms,
        )

    if before_anchor["frame_id"] == after_anchor["frame_id"]:
        return _finish(
            "UNKNOWN",
            "CAUSAL_POST_OBSERVATION_SAME_FRAME",
            before_age_ms=before_age_ms,
            after_age_ms=after_age_ms,
        )

    pre_lineage = _mapping(before_anchor.get("lineage"))
    post_lineage = _mapping(after_anchor.get("lineage"))
    for key in (
        "provider_id",
        "backend_id",
        "coordinate_space",
        "source_generation",
        "backend_generation",
        "device_generation",
        "window_generation",
        "product_window_target_profile_id",
        "product_binding_generation",
        "product_window_generation",
        "product_window_target_lease_id",
        "observation_materialization_id",
        "observation_sources",
    ):
        if pre_lineage.get(key) != post_lineage.get(key):
            return _finish(
                "UNKNOWN",
                "CAUSAL_GENERATION_OR_LINEAGE_CHANGED",
                before_age_ms=before_age_ms,
                after_age_ms=after_age_ms,
            )

    after_lower_bound = act_start if allow_after_during_continuous_action else act_end
    before_upper_bound = max(act_end, post_t) if allow_after_during_continuous_action else act_start
    if pre_t > 0 and post_t > 0:
        if not (pre_t <= before_upper_bound and post_t >= after_lower_bound and post_t > pre_t):
            return _finish(
                "UNKNOWN",
                "CAUSAL_POST_OBSERVATION_NOT_AFTER_ACTION",
                before_age_ms=before_age_ms,
                after_age_ms=after_age_ms,
            )
    else:
        pre_ms = _finite_number(before_anchor.get("observed_at_ms", 0.0))
        post_ms = _finite_number(after_anchor.get("observed_at_ms", 0.0))
        if not (0 < pre_ms <= before_upper_bound * 1000.0 and post_ms >= after_lower_bound * 1000.0 and post_ms > pre_ms):
            return _finish(
                "UNKNOWN",
                "CAUSAL_POST_OBSERVATION_NOT_AFTER_ACTION",
                before_age_ms=before_age_ms,
                after_age_ms=after_age_ms,
            )

    # 5. Evaluate Before vs After business predicate
    if kind in {"scene_path_increased", "scene_path_decreased", "scene_path_changed"}:
        scene_path = str(effect_contract.get("scene_path", "") or "").strip()
        raw_before = _mapping(before_anchor.get("raw_scene"))
        raw_after = _mapping(after_anchor.get("raw_scene"))
        if not scene_path or not raw_before:
            return _finish("UNKNOWN", "CAUSAL_BEFORE_VALUES_UNOBSERVED", before_age_ms=before_age_ms, after_age_ms=after_age_ms)
        if not raw_after:
            return _finish("UNKNOWN", "CAUSAL_EFFECT_VALUES_UNOBSERVED", admissible=True, before_age_ms=before_age_ms, after_age_ms=after_age_ms)
        b_found, b_val = _path_value(raw_before, scene_path)
        a_found, a_val = _path_value(raw_after, scene_path)
        if kind in {"scene_path_increased", "scene_path_decreased"}:
            b_ok = b_found and not isinstance(b_val, bool) and isinstance(b_val, (int, float)) and math.isfinite(float(b_val))
            a_ok = a_found and not isinstance(a_val, bool) and isinstance(a_val, (int, float)) and math.isfinite(float(a_val))
            if not b_ok:
                return _finish("UNKNOWN", "CAUSAL_BEFORE_VALUES_UNOBSERVED", before_age_ms=before_age_ms, after_age_ms=after_age_ms)
            if not a_ok:
                return _finish("UNKNOWN", "CAUSAL_EFFECT_VALUES_UNOBSERVED", admissible=True, before_age_ms=before_age_ms, after_age_ms=after_age_ms)
            after_satisfied = (float(a_val) > float(b_val)) if kind == "scene_path_increased" else (float(a_val) < float(b_val))
        else:
            if not b_found or b_val is None or (isinstance(b_val, float) and not math.isfinite(b_val)):
                return _finish("UNKNOWN", "CAUSAL_BEFORE_VALUES_UNOBSERVED", before_age_ms=before_age_ms, after_age_ms=after_age_ms)
            if not a_found or a_val is None or (isinstance(a_val, float) and not math.isfinite(a_val)):
                return _finish("UNKNOWN", "CAUSAL_EFFECT_VALUES_UNOBSERVED", admissible=True, before_age_ms=before_age_ms, after_age_ms=after_age_ms)
            after_satisfied = bool(
                (isinstance(a_val, bool) != isinstance(b_val, bool)) or (a_val != b_val)
            )
    else:
        before_eval_mode = str(effect_contract.get("before_check_mode", "same_predicate") or "same_predicate")
        if before_eval_mode == "distinct_trigger":
            # Before observation was a distinct start/baseline anchor (not the same template as after),
            # so before_satisfied is explicitly False unless before_predicate says otherwise.
            before_predicate = _mapping(effect_contract.get("before_predicate"))
            if before_predicate:
                before_obs_ok, before_satisfied = _evaluate_postcondition_predicate(before_anchor, before_predicate)
                if not before_obs_ok:
                    return _finish("UNKNOWN", "CAUSAL_BEFORE_VALUES_UNOBSERVED", before_age_ms=before_age_ms, after_age_ms=after_age_ms)
            else:
                before_obs_ok, before_satisfied = True, False
        else:
            before_obs_ok, before_satisfied = _evaluate_postcondition_predicate(before_anchor, effect_contract)
            if not before_obs_ok:
                return _finish("UNKNOWN", "CAUSAL_BEFORE_VALUES_UNOBSERVED", before_age_ms=before_age_ms, after_age_ms=after_age_ms)

        if before_satisfied:
            return _finish(
                "UNKNOWN",
                "CAUSAL_EFFECT_ALREADY_TRUE_BEFORE_ACTION",
                admissible=True,
                before_satisfied=True,
                after_satisfied=False,
                values_observed=True,
                before_age_ms=before_age_ms,
                after_age_ms=after_age_ms,
            )

        after_obs_ok, after_satisfied = _evaluate_postcondition_predicate(after_anchor, effect_contract)
        if not after_obs_ok:
            return _finish(
                "UNKNOWN",
                "CAUSAL_EFFECT_VALUES_UNOBSERVED",
                admissible=True,
                before_satisfied=False,
                after_satisfied=False,
                values_observed=False,
                before_age_ms=before_age_ms,
                after_age_ms=after_age_ms,
            )

    if after_satisfied:
        if child_execution_error:
            return _finish(
                "UNKNOWN",
                f"SUBBLUEPRINT_EXECUTION_ERROR_UNVERIFIED:{child_execution_error}",
                admissible=False,
                before_satisfied=False,
                after_satisfied=True,
                values_observed=True,
                before_age_ms=before_age_ms,
                after_age_ms=after_age_ms,
            )
        if str(outcome_classification or "evaluate") == "stalled_failure":
            return _finish(
                "REJECTED",
                "CAUSAL_NEGATIVE_EVIDENCE_OBSERVED",
                admissible=True,
                before_satisfied=False,
                after_satisfied=False,
                values_observed=True,
                business_category="strategy_failed",
                before_age_ms=before_age_ms,
                after_age_ms=after_age_ms,
            )
        return _finish(
            "VERIFIED",
            "CAUSAL_EFFECT_TRANSITION_OBSERVED",
            admissible=True,
            before_satisfied=False,
            after_satisfied=True,
            values_observed=True,
            business_category="task_succeeded",
            before_age_ms=before_age_ms,
            after_age_ms=after_age_ms,
        )

    # 6. after_satisfied is False -> NEVER auto-promote to REJECTED unless negative contract holds!
    if child_execution_error:
        return _finish(
            "UNKNOWN",
            f"SUBBLUEPRINT_EXECUTION_ERROR_UNVERIFIED:{child_execution_error}",
            admissible=False,
            before_satisfied=False,
            after_satisfied=False,
            values_observed=True,
            before_age_ms=before_age_ms,
            after_age_ms=after_age_ms,
        )

    negative_predicate = _mapping(effect_contract.get("negative_predicate"))
    if negative_predicate:
        target_neg_anchor = neg_anchor or after_anchor
        neg_obs_ok, neg_satisfied = _evaluate_postcondition_predicate(target_neg_anchor, negative_predicate)
        if neg_obs_ok and neg_satisfied:
            return _finish(
                "REJECTED",
                "CAUSAL_FRESH_NEGATIVE_OBSERVED",
                admissible=True,
                before_satisfied=False,
                after_satisfied=False,
                values_observed=True,
                business_category="strategy_failed",
                before_age_ms=before_age_ms,
                after_age_ms=after_age_ms,
            )
        return _finish(
            "UNKNOWN",
            "CAUSAL_NEGATIVE_PREDICATE_NOT_OBSERVED",
            admissible=True,
            before_satisfied=False,
            after_satisfied=False,
            values_observed=True,
            before_age_ms=before_age_ms,
            after_age_ms=after_age_ms,
        )

    if after_anchor.get("timed_out"):
        timeout_is_negative = bool(effect_contract.get("timeout_is_negative", False))
        window_completed = bool(after_anchor.get("observation_window_completed", False))
        if timeout_is_negative and window_completed:
            return _finish(
                "REJECTED",
                "CAUSAL_FRESH_NEGATIVE_OBSERVED",
                admissible=True,
                before_satisfied=False,
                after_satisfied=False,
                values_observed=True,
                business_category="strategy_failed",
                before_age_ms=before_age_ms,
                after_age_ms=after_age_ms,
            )
        return _finish(
            "UNKNOWN",
            "CAUSAL_TIMEOUT_WITHOUT_NEGATIVE_CONTRACT",
            admissible=True,
            before_satisfied=False,
            after_satisfied=False,
            values_observed=True,
            before_age_ms=before_age_ms,
            after_age_ms=after_age_ms,
        )

    if bool(effect_contract.get("negative_on_fresh_mismatch", False)):
        return _finish(
            "REJECTED",
            "CAUSAL_FRESH_NEGATIVE_OBSERVED",
            admissible=True,
            before_satisfied=False,
            after_satisfied=False,
            values_observed=True,
            business_category="strategy_failed",
            before_age_ms=before_age_ms,
            after_age_ms=after_age_ms,
        )

    return _finish(
        "UNKNOWN",
        "CAUSAL_AFTER_NOT_SATISFIED_INSUFFICIENT_NEGATIVE_PROOF",
        admissible=True,
        before_satisfied=False,
        after_satisfied=False,
        values_observed=True,
        before_age_ms=before_age_ms,
        after_age_ms=after_age_ms,
    )


def advance_orchestrator_proof_chain_hash(
    prev_hash: str,
    *,
    run_id: str,
    episode: Mapping[str, Any],
) -> tuple[str, bool]:
    """Fold one settled orchestrator episode's verified causal proof into an O(1) SHA-256 chain."""
    run_id_text = str(run_id or "")
    current = str(prev_hash or "") or _evidence_hash(
        {"contract": ORCHESTRATOR_EPISODE_SUMMARY_SCHEMA, "run_id": run_id_text}
    )
    verdict = str(episode.get("verdict", "UNKNOWN") or "UNKNOWN")
    if verdict not in {"VERIFIED", "REJECTED", "UNKNOWN"}:
        verdict = "UNKNOWN"
    expected_proof_outcome = (
        "CONFIRMED" if verdict == "VERIFIED" else ("REJECTED" if verdict == "REJECTED" else "")
    )
    proof = _mapping(episode.get("causal_verification"))
    action_id = str(proof.get("action_id", "") or "")
    proof_valid = bool(
        expected_proof_outcome
        and run_id_text
        and action_id
        and proof.get("outcome") == expected_proof_outcome
        and proof.get("evidence_ref")
        and causal_verdict_matches(proof, run_id=run_id_text, action_id=action_id)
    )
    next_hash = _evidence_hash(
        {
            "prev": current,
            "episode_id": str(episode.get("episode_id", "") or ""),
            "episode_kind": str(episode.get("episode_kind", "") or ""),
            "verdict": verdict,
            "input_clean": bool(episode.get("input_clean", False)),
            "aborted_inflight": bool(episode.get("aborted_inflight", False)),
            "proof_valid": proof_valid,
            "evidence_ref": str(proof.get("evidence_ref", "") or ""),
        }
    )
    return next_hash, proof_valid


def compute_orchestrator_summary_integrity_hash(summary: Mapping[str, Any]) -> str:
    """Compute a tamper-evident digest binding summary counters to the causal proof chain."""
    return _evidence_hash(
        {
            "schema": str(summary.get("schema", "") or ""),
            "run_id": str(summary.get("run_id", "") or ""),
            "total_episodes": summary.get("total_episodes"),
            "retained_count": summary.get("retained_count"),
            "omitted_count": summary.get("omitted_count"),
            "verified_count": summary.get("verified_count"),
            "rejected_count": summary.get("rejected_count"),
            "unknown_count": summary.get("unknown_count"),
            "handoff_count": summary.get("handoff_count"),
            "stage_cycle_count": summary.get("stage_cycle_count"),
            "intent_cycle_count": summary.get("intent_cycle_count"),
            "aborted_inflight_count": summary.get("aborted_inflight_count"),
            "unclean_input_count": summary.get("unclean_input_count"),
            "proof_backed_count": summary.get("proof_backed_count"),
            "by_verdict": _mapping(summary.get("by_verdict")),
            "by_kind": _mapping(summary.get("by_kind")),
            "causal_proof_chain_hash": str(summary.get("causal_proof_chain_hash", "") or ""),
        }
    )


def summarize_orchestrator_episodes(
    result: Any,
    *,
    run_id: str = "",
) -> dict[str, Any]:
    """Read-only summary of local Orchestrator Episodes without altering top-level semantic_verification."""
    summary_raw = getattr(result, "orchestrator_episode_summary", None)
    if isinstance(summary_raw, Mapping) and summary_raw.get("schema") == ORCHESTRATOR_EPISODE_SUMMARY_SCHEMA:
        return dict(summary_raw)
    resolved_run_id = str(run_id or getattr(result, "run_id", "") or "")
    episodes = list(getattr(result, "orchestrator_episode_results", []) or [])
    by_verdict = {"VERIFIED": 0, "REJECTED": 0, "UNKNOWN": 0}
    by_kind = {"handoff": 0, "stage_cycle": 0, "intent_cycle": 0}
    by_stage: dict[str, dict[str, int]] = {}
    by_watcher: dict[str, dict[str, int]] = {}
    by_strategy: dict[str, dict[str, int]] = {}
    learnable_eligible = 0
    committed = 0
    idempotent = 0
    commit_failed = 0
    commit_failure_reasons: dict[str, int] = {}
    aborted_inflight = 0
    unclean_input = 0
    proof_backed = 0
    proof_chain = _evidence_hash(
        {"contract": ORCHESTRATOR_EPISODE_SUMMARY_SCHEMA, "run_id": resolved_run_id}
    )
    cas_durations_ms: list[float] = []
    for item in episodes:
        if not isinstance(item, Mapping):
            continue
        verdict = str(item.get("verdict", "UNKNOWN") or "UNKNOWN")
        if verdict not in by_verdict:
            verdict = "UNKNOWN"
        by_verdict[verdict] += 1
        kind = str(item.get("episode_kind", "") or "")
        if kind in by_kind:
            by_kind[kind] += 1
        stage = str(item.get("stage_id", "") or "")
        if stage:
            row = by_stage.setdefault(stage, {"VERIFIED": 0, "REJECTED": 0, "UNKNOWN": 0})
            row[verdict] += 1
        watcher = str(item.get("watcher_id", "") or "")
        if watcher:
            row = by_watcher.setdefault(watcher, {"VERIFIED": 0, "REJECTED": 0, "UNKNOWN": 0})
            row[verdict] += 1
        strategy_id = str(item.get("strategy_id", "") or "")
        strategy_row = None
        if strategy_id:
            strategy_row = by_strategy.setdefault(
                strategy_id, {"VERIFIED": 0, "REJECTED": 0, "UNKNOWN": 0, "committed": 0}
            )
            strategy_row[verdict] += 1
        if item.get("learnable_eligible") is True:
            learnable_eligible += 1
        if item.get("aborted_inflight") is True:
            aborted_inflight += 1
        if item.get("input_clean") is False:
            unclean_input += 1
        proof_chain, proof_ok = advance_orchestrator_proof_chain_hash(
            proof_chain, run_id=resolved_run_id, episode=item
        )
        if proof_ok:
            proof_backed += 1
        commit = _mapping(item.get("checkpoint_commit_receipt"))
        if commit:
            if commit.get("idempotent") is True:
                idempotent += 1
            elif commit.get("committed") is True:
                committed += 1
                if strategy_row is not None:
                    strategy_row["committed"] += 1
            elif commit.get("ok") is False:
                commit_failed += 1
                err = str(commit.get("error_code") or "UNKNOWN_COMMIT_ERROR")
                commit_failure_reasons[err] = commit_failure_reasons.get(err, 0) + 1
            if "cas_duration_ms" in commit:
                cas_durations_ms.append(_finite_number(commit.get("cas_duration_ms")))
    ordered = sorted(cas_durations_ms)
    p95 = float(ordered[min(len(ordered) - 1, max(0, int(round(0.95 * len(ordered) - 1))))]) if ordered else 0.0
    summary = {
        "schema": ORCHESTRATOR_EPISODE_SUMMARY_SCHEMA,
        "run_id": resolved_run_id,
        "total_episodes": len(episodes),
        "retained_count": len(episodes),
        "omitted_count": 0,
        "verified_count": by_verdict["VERIFIED"],
        "rejected_count": by_verdict["REJECTED"],
        "unknown_count": by_verdict["UNKNOWN"],
        "handoff_count": by_kind["handoff"],
        "stage_cycle_count": by_kind["stage_cycle"],
        "intent_cycle_count": by_kind["intent_cycle"],
        "learnable_eligible_count": learnable_eligible,
        "committed_count": committed,
        "idempotent_count": idempotent,
        "commit_failed_count": commit_failed,
        "commit_failure_reasons": commit_failure_reasons,
        "aborted_inflight_count": aborted_inflight,
        "unclean_input_count": unclean_input,
        "proof_backed_count": proof_backed,
        "causal_proof_chain_hash": proof_chain,
        "cas_commit_count": len(cas_durations_ms),
        "cas_duration_avg_ms": round(sum(cas_durations_ms) / len(cas_durations_ms), 3) if cas_durations_ms else 0.0,
        "cas_duration_p95_ms": round(p95, 3),
        "by_verdict": by_verdict,
        "by_kind": by_kind,
        "by_stage": by_stage,
        "by_watcher": by_watcher,
        "by_strategy": by_strategy,
    }
    summary["summary_integrity_hash"] = compute_orchestrator_summary_integrity_hash(summary)
    return summary


@dataclass(frozen=True)
class ActionEffectVerificationResult:
    ok: bool
    verified: bool
    status: str
    reason: str
    effect_kind: str
    target_identity: str = ""
    scene_frame_id: str = ""
    scene_observed_at_ms: int = 0
    diagnostics: dict[str, Any] = field(default_factory=dict)
    schema_version: str = ACTION_EFFECT_VERIFICATION_SCHEMA
    contract: str = ACTION_EFFECT_VERIFICATION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "verified": bool(self.verified),
            "status": str(self.status),
            "reason": str(self.reason),
            "effect_kind": str(self.effect_kind),
            "target_identity": str(self.target_identity),
            "scene_frame_id": str(self.scene_frame_id),
            "scene_observed_at_ms": int(self.scene_observed_at_ms),
            "diagnostics": dict(self.diagnostics),
            "schema_version": self.schema_version,
            "contract": self.contract,
            "real_input": False,
        }


def evaluate_action_effect(
    scene_state: Any,
    action_target: Any,
    *,
    effect_kind: str,
    scene_path: str = "",
    expected_value: Any = None,
) -> ActionEffectVerificationResult:
    kind = str(effect_kind or "").strip()
    if kind not in SUPPORTED_EFFECT_KINDS:
        return ActionEffectVerificationResult(
            False,
            False,
            "failure",
            f"unsupported_effect_kind:{kind or '<empty>'}",
            kind,
        )
    if not isinstance(scene_state, Mapping):
        return ActionEffectVerificationResult(
            False, False, "failure", "scene_state_missing", kind
        )
    scene = dict(scene_state)
    target_identity = target_identity_from_action_target(
        action_target if isinstance(action_target, Mapping) else None
    )
    frame_id = str(scene.get("frame_id", "") or "")
    observed_at_ms = int(scene.get("observed_at_ms", 0) or 0)

    if kind in {"target_absent", "target_present"}:
        if not target_identity:
            return ActionEffectVerificationResult(
                False,
                False,
                "failure",
                "action_target_identity_missing",
                kind,
                scene_frame_id=frame_id,
                scene_observed_at_ms=observed_at_ms,
            )
        present = target_present(scene, target_identity)
        coverage_diagnostics: dict[str, Any] = {}
        if kind == "target_absent":
            absence_covered = False
            if not present:
                absence_covered, coverage_diagnostics = _target_absence_coverage(
                    scene, action_target if isinstance(action_target, Mapping) else None
                )
            verified = bool(not present and absence_covered)
            reason = (
                "target_absent_verified"
                if verified
                else "target_still_present"
                if present
                else "target_absence_not_authoritatively_observed"
            )
        else:
            if not present:
                absence_covered, coverage_diagnostics = _target_absence_coverage(
                    scene, action_target if isinstance(action_target, Mapping) else None
                )
            verified = present
            reason = "target_present_verified" if verified else "target_not_present"
        return ActionEffectVerificationResult(
            True,
            verified,
            "verified" if verified else "pending",
            reason,
            kind,
            target_identity=target_identity,
            scene_frame_id=frame_id,
            scene_observed_at_ms=observed_at_ms,
            diagnostics={
                "target_present": present,
                "target_absence_authoritatively_observed": bool(
                    not present and absence_covered
                ),
                **coverage_diagnostics,
            },
        )

    found, value = _path_value(scene, scene_path)
    if not scene_path:
        return ActionEffectVerificationResult(
            False,
            False,
            "failure",
            "scene_path_required",
            kind,
            scene_frame_id=frame_id,
            scene_observed_at_ms=observed_at_ms,
        )
    verified = found and (
        value == expected_value
        if kind == "scene_path_equals"
        else value != expected_value
    )
    return ActionEffectVerificationResult(
        True,
        verified,
        "verified" if verified else "pending",
        "scene_path_effect_verified" if verified else "scene_path_effect_pending",
        kind,
        target_identity=target_identity,
        scene_frame_id=frame_id,
        scene_observed_at_ms=observed_at_ms,
        diagnostics={
            "scene_path": str(scene_path),
            "path_found": bool(found),
            "value_observed": bool(found and effect_value_observed(value, expected_value)),
            "actual_value": value,
            "expected_value": expected_value,
        },
    )


def _dotted_scene_value(scene: Mapping[str, Any], path: str) -> tuple[bool, Any]:
    current: Any = scene
    for part in str(path or "").split("."):
        if not part or not isinstance(current, Mapping) or part not in current:
            return False, None
        current = current[part]
    if current is None:
        return False, None
    return True, current


def _compare_done_predicate(operator: str, actual: Any, expected: Any) -> bool:
    if operator == "eq":
        return actual == expected
    if operator == "ne":
        return actual != expected
    if type(actual) not in (int, float) or type(expected) not in (int, float):
        return False
    if operator == "gt":
        return actual > expected
    if operator == "gte":
        return actual >= expected
    if operator == "lt":
        return actual < expected
    if operator == "lte":
        return actual <= expected
    return False


REWARD_CONTRACT_VERSION = "verifiable_env_reward_v2"


def _is_synthetic_orchestrator_scene(scene: Any) -> bool:
    if not isinstance(scene, Mapping):
        return False
    if scene.get("synthetic_orchestrator_context") is True:
        return True
    perception = scene.get("perception")
    frame_manifest = _mapping(perception.get("frame_manifest")) if isinstance(perception, Mapping) else {}
    if (
        str(frame_manifest.get("provider_id", "") or "") == "orchestrator_stage_context"
        or str(frame_manifest.get("backend_id", "") or "") == "runner_state_machine"
    ):
        return True
    facts = scene.get("facts")
    has_obs = isinstance(perception, Mapping) and bool(perception.get("observation_manifest"))
    return bool(
        not has_obs
        and isinstance(facts, Mapping)
        and facts.get("orchestrator_stage_ready") is True
        and str(scene.get("scene_id", "") or "") == "orchestrator_stage"
        and not list(scene.get("entities", []) or [])
    )


def _score_scene_terms(
    before_scene: Mapping[str, Any],
    after_scene: Mapping[str, Any],
    terms: Sequence[Mapping[str, Any]],
    *,
    default_require_transition: bool = False,
) -> tuple[float, list[dict[str, Any]], int]:
    import math

    total_reward = 0.0
    breakdown: list[dict[str, Any]] = []
    matched_count = 0
    for raw_term in terms or ():
        if not isinstance(raw_term, Mapping):
            continue
        path = str(raw_term.get("scene_path", "") or "").strip()
        weight = raw_term.get("weight", 1.0)
        if not path or isinstance(weight, bool) or not isinstance(weight, (int, float)) or not math.isfinite(weight):
            continue
        before_found, before_val = _dotted_scene_value(before_scene, path)
        after_found, after_val = _dotted_scene_value(after_scene, path)
        contribution = 0.0
        matched = False
        if "direction" in raw_term:
            direction = str(raw_term.get("direction", "") or "").strip().lower()
            scale = float(raw_term.get("scale", 1.0) or 1.0)
            if scale <= 0.0 or not math.isfinite(scale):
                scale = 1.0
            if (
                before_found and after_found
                and type(before_val) in (int, float) and type(after_val) in (int, float)
                and math.isfinite(before_val) and math.isfinite(after_val)
            ):
                delta = float(after_val) - float(before_val)
                signed = delta if direction == "increase" else (-delta if direction == "decrease" else 0.0)
                contribution = float(weight) * math.tanh(signed / scale)
                matched = signed != 0.0
        elif "equals" in raw_term:
            expected = raw_term["equals"]
            allow_unchanged = bool(raw_term.get("allow_unchanged_state", False))
            if "require_transition" in raw_term:
                require_transition = bool(raw_term.get("require_transition"))
            else:
                require_transition = bool(default_require_transition and not allow_unchanged)
            if after_found and after_val == expected and (
                not require_transition or (before_found and before_val != expected)
            ):
                contribution = float(weight)
                matched = True
        elif "not_equals" in raw_term:
            unexpected = raw_term["not_equals"]
            allow_unchanged = bool(raw_term.get("allow_unchanged_state", False))
            if "require_transition" in raw_term:
                require_transition = bool(raw_term.get("require_transition"))
            else:
                require_transition = bool(default_require_transition and not allow_unchanged)
            if after_found and after_val != unexpected and (
                not require_transition or (before_found and before_val == unexpected)
            ):
                contribution = float(weight)
                matched = True
        if matched:
            matched_count += 1
        total_reward += contribution
        breakdown.append({
            "scene_path": path,
            "weight": float(weight),
            "contribution": round(contribution, 6),
            "matched": matched,
            "before_observed": before_found,
            "after_observed": after_found,
        })
    return total_reward, breakdown, matched_count


def evaluate_verifiable_environment_reward(
    before_scene: Mapping[str, Any] | None,
    after_scene: Mapping[str, Any] | None,
    receipt: Mapping[str, Any] | None,
    *,
    reward_terms: Sequence[Mapping[str, Any]] = (),
    done_predicates: Sequence[Mapping[str, Any]] = (),
    postcondition_verification: Mapping[str, Any] | None = None,
    strict_causal_learning: bool = False,
    require_matched_term: bool | None = None,
) -> dict[str, Any]:
    """Compute a bounded verifiable reward [-1.0, 1.0] and [0.0, 1.0] memory reward from canonical facts.

    Fail-closed against reward hacking:
    - Refuses stale/unfresh or synthetic orchestrator before/after SceneState.
    - Refuses unconfirmed cleanup/terminal input release or interrupted runs.
    - When ``strict_causal_learning=True``, additionally requires canonical causal
      ``effect_state`` in ``{'VERIFIED', 'REJECTED'}``, enforces state transitions
      on equality terms by default, and rejects zero-change idle farming.
    """
    if not isinstance(before_scene, Mapping) or before_scene.get("fresh") is not True:
        return {"verifiable": False, "reward": None, "raw_env_reward": None, "memory_reward": None, "done": False, "done_reasons": [], "breakdown": [], "reason": "BEFORE_SCENE_NOT_FRESH"}
    if not isinstance(after_scene, Mapping) or after_scene.get("fresh") is not True:
        return {"verifiable": False, "reward": None, "raw_env_reward": None, "memory_reward": None, "done": False, "done_reasons": [], "breakdown": [], "reason": "AFTER_SCENE_NOT_FRESH"}
    if _is_synthetic_orchestrator_scene(before_scene) or _is_synthetic_orchestrator_scene(after_scene):
        return {"verifiable": False, "reward": None, "raw_env_reward": None, "memory_reward": None, "done": False, "done_reasons": [], "breakdown": [], "reason": "SYNTHETIC_SCENE_NOT_OBSERVATION"}
    if not isinstance(receipt, Mapping):
        return {"verifiable": False, "reward": None, "raw_env_reward": None, "memory_reward": None, "done": False, "done_reasons": [], "breakdown": [], "reason": "CANONICAL_RECEIPT_REQUIRED"}
    truth = terminal_receipt_truth(receipt, postcondition_verification=postcondition_verification)
    if truth["body_clean"] is not True or truth["interrupted"] is not False or truth["run_state"] not in {"completed", "failed", "timeout"}:
        return {
            "verifiable": False,
            "reward": None,
            "raw_env_reward": None,
            "memory_reward": None,
            "done": False,
            "done_reasons": [],
            "breakdown": [],
            "body_clean": bool(truth["body_clean"]),
            "interrupted": bool(truth["interrupted"]),
            "effect_state": str(truth["effect_state"]),
            "reason": "TERMINAL_RECEIPT_NOT_VERIFIABLY_CLEAN",
        }
    effect_state = str(truth["effect_state"])
    if strict_causal_learning and effect_state not in {"VERIFIED", "REJECTED"}:
        return {
            "verifiable": False,
            "reward": None,
            "raw_env_reward": None,
            "memory_reward": None,
            "done": False,
            "done_reasons": [],
            "breakdown": [],
            "body_clean": True,
            "interrupted": False,
            "effect_state": effect_state,
            "causal_verified": False,
            "run_id": truth["run_id"],
            "reason": "CAUSAL_EFFECT_NOT_VERIFIED_OR_REJECTED",
        }

    total_reward, breakdown, matched_count = _score_scene_terms(
        before_scene,
        after_scene,
        reward_terms,
        default_require_transition=bool(strict_causal_learning),
    )

    done_reasons: list[str] = []
    for raw_pred in done_predicates or ():
        if not isinstance(raw_pred, Mapping):
            continue
        path = str(raw_pred.get("scene_path", "") or "").strip()
        op = str(raw_pred.get("operator", "eq") or "eq").strip().lower()
        if not path or op not in {"eq", "ne", "gt", "gte", "lt", "lte"}:
            continue
        found, actual = _dotted_scene_value(after_scene, path)
        if found and _compare_done_predicate(op, actual, raw_pred.get("expected")):
            done_reasons.append(f"{path}:{op}:{raw_pred.get('expected')}")

    enforce_matched = bool(strict_causal_learning) if require_matched_term is None else bool(require_matched_term)
    if enforce_matched and matched_count == 0 and effect_state != "REJECTED":
        return {
            "verifiable": False,
            "reward": None,
            "raw_env_reward": None,
            "memory_reward": None,
            "done": bool(done_reasons),
            "done_reasons": done_reasons,
            "breakdown": breakdown,
            "matched_term_count": 0,
            "body_clean": True,
            "interrupted": False,
            "effect_state": effect_state,
            "causal_verified": effect_state == "VERIFIED",
            "run_id": truth["run_id"],
            "reason": "NO_VERIFIABLE_STATE_TRANSITION",
        }

    if effect_state == "REJECTED" and matched_count == 0 and total_reward == 0.0:
        total_reward = -1.0

    clamped_reward = round(max(-1.0, min(1.0, total_reward)), 6)
    memory_reward = round(max(0.0, min(1.0, (clamped_reward + 1.0) / 2.0)), 6)
    return {
        "verifiable": True,
        "reward": clamped_reward,
        "raw_env_reward": clamped_reward,
        "memory_reward": memory_reward,
        "reward_contract_version": REWARD_CONTRACT_VERSION,
        "done": bool(done_reasons),
        "done_reasons": done_reasons,
        "breakdown": breakdown,
        "matched_term_count": matched_count,
        "body_clean": True,
        "interrupted": False,
        "effect_state": effect_state,
        "causal_verified": effect_state == "VERIFIED",
        "run_id": truth["run_id"],
        "reason": "VERIFIABLE_ENVIRONMENT_REWARD_COMPUTED",
    }


def evaluate_episode_portfolio_fitness(
    start_scene: Mapping[str, Any] | None,
    end_scene: Mapping[str, Any] | None,
    step_receipts: Sequence[Mapping[str, Any]] = (),
    *,
    fitness_terms: Sequence[Mapping[str, Any]] = (),
    postcondition_verifications: Sequence[Mapping[str, Any] | None] | None = None,
    min_evidence_coverage: float = 0.75,
    safety_fault_detected: bool = False,
    reward_contract_version: str = REWARD_CONTRACT_VERSION,
) -> dict[str, Any]:
    """Evaluate Tier-2 whole-episode fitness for a frozen strategy portfolio.

    Decouples long-horizon portfolio quality from single-step success:
    - Any safety fault, unconfirmed release, or interrupted run invalidates the episode.
    - Tracks ``UNKNOWN`` evidence coverage ratio so hiding behind unobservable frames
      cannot inflate portfolio rankings.
    - Computes bounded ``episode_fitness`` in ``[0.0, 1.0]`` strictly from real
      ``start_scene`` -> ``end_scene`` verifiable observations.
    """

    if (
        isinstance(min_evidence_coverage, bool)
        or not isinstance(min_evidence_coverage, (int, float))
        or not math.isfinite(float(min_evidence_coverage))
        or not (0.0 <= float(min_evidence_coverage) <= 1.0)
    ):
        return {
            "eligible": False,
            "invalidated_by_safety": False,
            "episode_fitness": None,
            "raw_fitness": None,
            "evidence_coverage_ratio": 0.0,
            "total_steps": len(list(step_receipts or ())),
            "verified_steps": 0,
            "unknown_steps": 0,
            "last_step_succeeded": False,
            "reward_contract_version": str(reward_contract_version),
            "reason": "MIN_EVIDENCE_COVERAGE_INVALID",
        }
    if safety_fault_detected:
        return {
            "eligible": False,
            "invalidated_by_safety": True,
            "episode_fitness": None,
            "raw_fitness": None,
            "evidence_coverage_ratio": 0.0,
            "total_steps": len(list(step_receipts or ())),
            "verified_steps": 0,
            "unknown_steps": 0,
            "last_step_succeeded": False,
            "reward_contract_version": str(reward_contract_version),
            "reason": "SAFETY_FAULT_INVALIDATES_EPISODE",
        }
    if (
        not isinstance(start_scene, Mapping)
        or start_scene.get("fresh") is not True
        or _is_synthetic_orchestrator_scene(start_scene)
        or not isinstance(end_scene, Mapping)
        or end_scene.get("fresh") is not True
        or _is_synthetic_orchestrator_scene(end_scene)
    ):
        return {
            "eligible": False,
            "invalidated_by_safety": False,
            "episode_fitness": None,
            "raw_fitness": None,
            "evidence_coverage_ratio": 0.0,
            "total_steps": len(list(step_receipts or ())),
            "verified_steps": 0,
            "unknown_steps": 0,
            "last_step_succeeded": False,
            "reward_contract_version": str(reward_contract_version),
            "reason": "START_OR_END_SCENE_NOT_REAL_FRESH_OBSERVATION",
        }

    receipts = list(step_receipts or ())
    if not receipts:
        return {
            "eligible": False,
            "invalidated_by_safety": False,
            "episode_fitness": None,
            "raw_fitness": None,
            "evidence_coverage_ratio": 0.0,
            "total_steps": 0,
            "verified_steps": 0,
            "rejected_steps": 0,
            "unknown_steps": 0,
            "last_step_succeeded": False,
            "reward_contract_version": str(reward_contract_version),
            "reason": "STEP_RECEIPTS_REQUIRED",
        }
    verifs = list(postcondition_verifications) if postcondition_verifications is not None else [None] * len(receipts)
    if len(verifs) < len(receipts):
        verifs.extend([None] * (len(receipts) - len(verifs)))

    total_steps = 0
    verified_steps = 0
    rejected_steps = 0
    unknown_steps = 0
    known_receipt_ratios: list[float] = []
    last_step_succeeded = False
    step_evidence_source = "receipt_semantic_verification"
    for idx, rec in enumerate(receipts):
        if not isinstance(rec, Mapping):
            return {
                "eligible": False,
                "invalidated_by_safety": True,
                "episode_fitness": None,
                "raw_fitness": None,
                "evidence_coverage_ratio": 0.0,
                "total_steps": len(receipts),
                "verified_steps": verified_steps,
                "unknown_steps": unknown_steps,
                "last_step_succeeded": False,
                "reward_contract_version": str(reward_contract_version),
                "reason": "STEP_RECEIPT_INVALID",
            }
        explicit_verif = verifs[idx]
        truth = terminal_receipt_truth(rec, postcondition_verification=explicit_verif)
        if truth["body_clean"] is not True or truth["interrupted"] is not False:
            return {
                "eligible": False,
                "invalidated_by_safety": True,
                "episode_fitness": None,
                "raw_fitness": None,
                "evidence_coverage_ratio": 0.0,
                "total_steps": len(receipts),
                "verified_steps": verified_steps,
                "unknown_steps": unknown_steps,
                "last_step_succeeded": False,
                "reward_contract_version": str(reward_contract_version),
                "reason": "STEP_RECEIPT_UNCLEAN_OR_INTERRUPTED",
            }
        ep_summary = _mapping(rec.get("episode_verification_summary"))
        if ep_summary.get("schema") == ORCHESTRATOR_EPISODE_SUMMARY_SCHEMA:
            raw_unclean = ep_summary.get("unclean_input_count", 0)
            raw_aborted = ep_summary.get("aborted_inflight_count", 0)
            if (
                (isinstance(raw_unclean, int) and not isinstance(raw_unclean, bool) and raw_unclean > 0)
                or (isinstance(raw_aborted, int) and not isinstance(raw_aborted, bool) and raw_aborted > 0)
            ):
                return {
                    "eligible": False,
                    "invalidated_by_safety": True,
                    "episode_fitness": None,
                    "raw_fitness": None,
                    "evidence_coverage_ratio": 0.0,
                    "total_steps": len(receipts),
                    "verified_steps": verified_steps,
                    "unknown_steps": unknown_steps,
                    "last_step_succeeded": False,
                    "reward_contract_version": str(reward_contract_version),
                    "reason": "EPISODE_SUMMARY_SAFETY_OR_ABORT_FAULT",
                }
        if truth["effect_state"] == "VERIFIED":
            total_steps += 1
            verified_steps += 1
            known_receipt_ratios.append(1.0)
            last_step_succeeded = bool(truth["execution_succeeded"])
        elif truth["effect_state"] == "REJECTED":
            total_steps += 1
            rejected_steps += 1
            known_receipt_ratios.append(1.0)
            last_step_succeeded = False
        elif explicit_verif is not None:
            # Explicit postcondition verification was supplied and failed/UNKNOWN; never fall back to summary.
            total_steps += 1
            unknown_steps += 1
            known_receipt_ratios.append(0.0)
            last_step_succeeded = False
        else:
            ep_total = ep_summary.get("total_episodes")
            ep_v = ep_summary.get("verified_count")
            ep_r = ep_summary.get("rejected_count")
            ep_u = ep_summary.get("unknown_count")
            ep_unclean = ep_summary.get("unclean_input_count")
            ep_aborted = ep_summary.get("aborted_inflight_count")
            ep_proofs = ep_summary.get("proof_backed_count")
            ep_chain = str(ep_summary.get("causal_proof_chain_hash", "") or "")
            ep_digest = str(ep_summary.get("summary_integrity_hash", "") or "")
            ep_by_v = _mapping(ep_summary.get("by_verdict"))
            ints_ok = (
                not any(isinstance(v, bool) for v in (ep_total, ep_v, ep_r, ep_u, ep_unclean, ep_aborted, ep_proofs))
                and all(isinstance(v, int) and v >= 0 for v in (ep_total, ep_v, ep_r, ep_u, ep_unclean, ep_aborted, ep_proofs))
            )
            valid_ep_summary = (
                ep_summary.get("schema") == ORCHESTRATOR_EPISODE_SUMMARY_SCHEMA
                and str(ep_summary.get("run_id", "") or "") == truth["run_id"]
                and bool(truth["run_id"])
                and ints_ok
                and int(ep_total) > 0
                and (int(ep_v) + int(ep_r) + int(ep_u)) == int(ep_total)
                and int(ep_proofs) == (int(ep_v) + int(ep_r))
                and int(ep_unclean) == 0
                and int(ep_aborted) == 0
                and ep_by_v == {"VERIFIED": int(ep_v), "REJECTED": int(ep_r), "UNKNOWN": int(ep_u)}
                and bool(ep_chain)
                and bool(ep_digest)
                and ep_digest == compute_orchestrator_summary_integrity_hash(ep_summary)
            )
            if valid_ep_summary:
                total_steps += int(ep_total)
                verified_steps += int(ep_v)
                rejected_steps += int(ep_r)
                unknown_steps += int(ep_u)
                known_receipt_ratios.append((int(ep_v) + int(ep_r)) / float(ep_total))
                step_evidence_source = "orchestrator_episode_summary"
                last_step_succeeded = bool(truth["execution_succeeded"] and int(ep_v) > 0)
            else:
                total_steps += 1
                unknown_steps += 1
                known_receipt_ratios.append(0.0)
                last_step_succeeded = False

    known_steps = verified_steps + rejected_steps
    step_coverage = (known_steps / float(total_steps)) if total_steps > 0 else 0.0
    receipt_coverage = (sum(known_receipt_ratios) / float(len(receipts))) if receipts else 0.0
    coverage = min(step_coverage, receipt_coverage)
    if coverage < float(min_evidence_coverage):
        return {
            "eligible": False,
            "invalidated_by_safety": False,
            "episode_fitness": None,
            "raw_fitness": None,
            "evidence_coverage_ratio": round(coverage, 6),
            "total_steps": total_steps,
            "verified_steps": verified_steps,
            "rejected_steps": rejected_steps,
            "unknown_steps": unknown_steps,
            "last_step_succeeded": last_step_succeeded,
            "step_evidence_source": step_evidence_source,
            "reward_contract_version": str(reward_contract_version),
            "reason": "INSUFFICIENT_EVIDENCE_COVERAGE",
        }

    total_raw, breakdown, matched_count = _score_scene_terms(
        start_scene,
        end_scene,
        fitness_terms,
        default_require_transition=True,
    )
    if matched_count == 0:
        return {
            "eligible": False,
            "invalidated_by_safety": False,
            "episode_fitness": None,
            "raw_fitness": None,
            "evidence_coverage_ratio": round(coverage, 6),
            "total_steps": total_steps,
            "verified_steps": verified_steps,
            "rejected_steps": rejected_steps,
            "unknown_steps": unknown_steps,
            "last_step_succeeded": last_step_succeeded,
            "step_evidence_source": step_evidence_source,
            "breakdown": breakdown,
            "reward_contract_version": str(reward_contract_version),
            "reason": "NO_VERIFIABLE_EPISODE_OUTCOME",
        }
    raw_fitness = round(max(-1.0, min(1.0, total_raw)), 6)
    episode_fitness = round(max(0.0, min(1.0, (raw_fitness + 1.0) / 2.0)), 6)
    return {
        "eligible": True,
        "invalidated_by_safety": False,
        "episode_fitness": episode_fitness,
        "raw_fitness": raw_fitness,
        "evidence_coverage_ratio": round(coverage, 6),
        "total_steps": total_steps,
        "verified_steps": verified_steps,
        "rejected_steps": rejected_steps,
        "unknown_steps": unknown_steps,
        "last_step_succeeded": last_step_succeeded,
        "step_evidence_source": step_evidence_source,
        "matched_term_count": matched_count,
        "breakdown": breakdown,
        "reward_contract_version": str(reward_contract_version),
        "reason": "VERIFIABLE_EPISODE_FITNESS_COMPUTED",
    }


__all__ = [
    "terminal_receipt_truth",
    "canonical_effect_classification",
    "canonical_result_verification",
    "CAUSAL_VERIFICATION_CONTRACT",
    "ORCHESTRATOR_EPISODE_CAUSAL_SCHEMA",
    "ORCHESTRATOR_EPISODE_SUMMARY_SCHEMA",
    "SUPPORTED_ORCHESTRATOR_POSTCONDITION_KINDS",
    "normalize_observation_anchor",
    "advance_orchestrator_proof_chain_hash",
    "compute_orchestrator_summary_integrity_hash",
    "evaluate_orchestrator_episode_verdict",
    "summarize_orchestrator_episodes",
    "causal_scene_boundary",
    "causal_effect_verdict",
    "causal_verdict_matches",
    "effect_value_observed",
    "ACTION_EFFECT_VERIFICATION_CONTRACT",
    "ACTION_EFFECT_VERIFICATION_OP",
    "ACTION_EFFECT_VERIFICATION_SCHEMA",
    "ENTITY_OBSERVATION_COVERAGE_CONTRACT",
    "SUPPORTED_EFFECT_KINDS",
    "ActionEffectVerificationResult",
    "evaluate_action_effect",
    "evaluate_verifiable_environment_reward",
    "evaluate_episode_portfolio_fitness",
    "REWARD_CONTRACT_VERSION",
    "target_identity_from_action_target",
    "target_present",
]


def attribute_pixel_change(change, *, signature, reference):
    """A raw change is only an observation. A calibration must recur at its exact anchor."""
    if reference:
        if reference.get("status") != "observed" or reference.get("effect_region") != change["region"]:
            return "COUNTERFACTUAL_NOT_ESTABLISHED"
        signature = reference["effect_signature"]
    elif isinstance(signature, dict):
        if not any(v is not None for v in signature.get("anchor", ())):
            return "COUNTERFACTUAL_NOT_ESTABLISHED"
        for axis, value in zip(change["region"][:2], signature["anchor"]):
            if value is not None and value != axis:
                return "UNATTRIBUTED_SCREEN_CHANGE"
        signature = signature.get("features")
    else:
        return "UNATTRIBUTED_SCREEN_CHANGE"
    if not signature or change["signature"] != signature:
        return "UNATTRIBUTED_SCREEN_CHANGE"
    return ""
