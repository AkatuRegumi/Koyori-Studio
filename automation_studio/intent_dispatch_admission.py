from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping

from automation_studio.intent_arbiter import (
    ActiveIntent,
    normalize_active_intent,
    scene_identity_from_scene_state,
    scene_identity_matches,
)
from automation_studio.scene_condition_evaluator import _scene_is_fresh
from automation_studio.decision_profile_stack import DECISION_PROFILE_STACK_REVALIDATION_SCHEMA
from automation_studio.target_bound_semantics import (
    SEMANTIC_ACTION_TARGET_BINDING_SCHEMA,
    TARGET_BOUND_VERIFICATION_SCOPE,
    build_semantic_action_target_binding,
    find_scene_target_entity,
)

INTENT_DISPATCH_ADMISSION_OP = "intent_dispatch_admission"
INTENT_DISPATCH_ADMISSION_SCHEMA = "intent_dispatch_admission_result_v0_1"
INTENT_DISPATCH_ADMISSION_CONTRACT = "arbitration_revision_target_generation_deadline_dispatch_admission_v0_1"


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _target_identity(value: Mapping[str, Any]) -> str:
    return str(value.get("track_id") or value.get("stable_identity") or value.get("entity_id") or "")


def _find_entity(scene_state: Mapping[str, Any], target_ref: Mapping[str, Any]) -> dict[str, Any] | None:
    return find_scene_target_entity(scene_state, target_ref)


def _spatial_target_ref(target_ref: Mapping[str, Any]) -> dict[str, Any] | None:
    if _target_identity(target_ref):
        return None
    position = target_ref.get("position")
    if not isinstance(position, Mapping):
        return None
    try:
        x = float(position.get("x"))
        y = float(position.get("y"))
    except (TypeError, ValueError):
        return None
    coordinate_space = str(target_ref.get("coordinate_space", "") or "").strip()
    if not coordinate_space:
        return None
    return {
        "x": x,
        "y": y,
        "coordinate_space": coordinate_space,
        "semantic_kind": str(target_ref.get("semantic_kind", "") or ""),
        "route_profile_id": str(target_ref.get("route_profile_id", "") or ""),
        "route_id": str(target_ref.get("route_id", "") or ""),
        "waypoint_id": str(target_ref.get("waypoint_id", "") or ""),
        "arrival_radius_px": float(target_ref.get("arrival_radius_px", 0.0) or 0.0),
    }


def _validated_revalidation_context(
    candidate_context: Any,
    decision_profile_context: Any,
) -> tuple[dict[str, Any], str]:
    declarative = dict(candidate_context) if isinstance(candidate_context, Mapping) else {}
    decision = dict(decision_profile_context) if isinstance(decision_profile_context, Mapping) else {}
    if declarative and decision:
        return {}, "ambiguous"
    if decision:
        payload = decision.get("decision_profile_stack_payload")
        if (
            str(decision.get("schema_version", "") or "") == DECISION_PROFILE_STACK_REVALIDATION_SCHEMA
            and isinstance(payload, Mapping)
            and bool(payload.get("compiled_profile_bindings"))
        ):
            return decision, "decision_profile_stack"
        return {}, "invalid_decision_profile_stack"
    if declarative:
        rules = declarative.get("rules")
        if (
            str(declarative.get("schema_version", "") or "")
            == "declarative_candidate_revalidation_context_v0_1"
            and isinstance(rules, list)
            and bool(rules)
        ):
            return declarative, "declarative"
        return {}, "invalid_declarative"
    return {}, "none"


@dataclass(frozen=True)
class IntentDispatchAdmissionResult:
    ok: bool
    admitted: bool
    outcome: str
    reason: str
    action_target: dict[str, Any] | None = None
    semantic_action_request: dict[str, Any] | None = None
    active_intent: dict[str, Any] | None = None
    target_identity: str = ""
    arbitration_revision: str = ""
    scene_identity: dict[str, Any] = field(default_factory=dict)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    schema_version: str = INTENT_DISPATCH_ADMISSION_SCHEMA
    contract: str = INTENT_DISPATCH_ADMISSION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "admitted": bool(self.admitted),
            "outcome": str(self.outcome),
            "reason": str(self.reason),
            "action_target": dict(self.action_target) if isinstance(self.action_target, dict) else None,
            "semantic_action_request": (
                dict(self.semantic_action_request)
                if isinstance(self.semantic_action_request, dict)
                else None
            ),
            "active_intent": dict(self.active_intent) if isinstance(self.active_intent, dict) else None,
            "target_identity": str(self.target_identity),
            "arbitration_revision": str(self.arbitration_revision),
            "scene_identity": dict(self.scene_identity),
            "diagnostics": dict(self.diagnostics),
            "schema_version": self.schema_version,
            "contract": self.contract,
            "real_input": False,
        }


def admit_intent_dispatch(
    active_intent: Any,
    scene_state: Any,
    *,
    now_ms: int,
    expected_arbitration_revision: str = "",
    candidate_revalidation_context: Any = None,
    decision_profile_revalidation_context: Any = None,
    require_latest_priority_revalidation: bool = False,
    max_source_frame_age_ms: float = 0.0,
    max_issue_source_frame_age_ms: float = 0.0,
    max_revalidated_source_frame_age_ms: float = 0.0,
    max_scene_observation_age_ms: float = 0.0,
    max_target_revalidation_delta_px: float = 0.0,
) -> IntentDispatchAdmissionResult:
    """Materialize one selected intent into a transport-neutral dispatch subject.

    This is the pure selection-admission gate before OutputTransport. It never
    owns InputOwnership and never dispatches input. Entity targets are re-resolved
    from the current SceneState; authored spatial targets are admitted only when
    their coordinate space matches the fresh selected SceneState.  Explicit
    targetless semantic behavior may instead emit a pure ``semantic_action_request``.
    Spatial and semantic subjects both require DecisionProfileStack exact pre-issue
    candidate revalidation.  No branch here owns or dispatches input.
    """

    try:
        active: ActiveIntent | None = normalize_active_intent(active_intent)
    except (TypeError, ValueError) as exc:
        return IntentDispatchAdmissionResult(False, False, "failure", f"invalid_active_intent:{type(exc).__name__}:{exc}")
    if active is None:
        return IntentDispatchAdmissionResult(True, False, "rejected", "active_intent_missing")
    if not isinstance(scene_state, Mapping):
        return IntentDispatchAdmissionResult(True, False, "rejected", "scene_state_missing")
    scene = dict(scene_state)
    fresh, fresh_reason = _scene_is_fresh(scene, now_ms=int(now_ms))
    if not fresh:
        return IntentDispatchAdmissionResult(
            True, False, "rejected", f"scene_state_not_fresh:{fresh_reason}",
            active_intent=active.to_dict(), arbitration_revision=active.arbitration_revision,
        )
    if expected_arbitration_revision and active.arbitration_revision != str(expected_arbitration_revision):
        return IntentDispatchAdmissionResult(
            True, False, "rejected", "arbitration_revision_superseded",
            active_intent=active.to_dict(), arbitration_revision=active.arbitration_revision,
            diagnostics={"expected_arbitration_revision": str(expected_arbitration_revision)},
        )
    if not active.arbitration_revision:
        return IntentDispatchAdmissionResult(
            True, False, "rejected", "arbitration_revision_missing",
            active_intent=active.to_dict(),
        )
    if active.deadline_at_monotonic_ms > 0 and int(now_ms) >= int(active.deadline_at_monotonic_ms):
        return IntentDispatchAdmissionResult(
            True, False, "rejected", "intent_deadline_expired",
            active_intent=active.to_dict(), arbitration_revision=active.arbitration_revision,
        )
    if active.expires_at_ms > 0 and int(now_ms) > int(active.expires_at_ms):
        return IntentDispatchAdmissionResult(
            True, False, "rejected", "intent_expired",
            active_intent=active.to_dict(), arbitration_revision=active.arbitration_revision,
        )
    spatial_target = _spatial_target_ref(active.target_ref)
    semantic_payload = dict(active.payload or {})
    semantic_action = str(semantic_payload.get("semantic_action", "") or "").strip()
    semantic_verification_raw = semantic_payload.get("verification")
    semantic_verification = (
        dict(semantic_verification_raw)
        if isinstance(semantic_verification_raw, Mapping)
        else {}
    )
    if active.target_bound:
        target_reference_kind = "entity"
    elif spatial_target is not None:
        target_reference_kind = "spatial"
    elif semantic_action:
        target_reference_kind = "semantic"
    else:
        return IntentDispatchAdmissionResult(
            True, False, "rejected", "target_ref_missing",
            active_intent=active.to_dict(), arbitration_revision=active.arbitration_revision,
        )

    if semantic_action:
        verification_path = str(semantic_verification.get("path", "") or "").strip()
        verification_operator = str(
            semantic_verification.get("operator", "eq") or "eq"
        ).strip().lower()
        verification_scope = str(
            semantic_verification.get("scope", "scene") or "scene"
        ).strip().lower()
        if not verification_path:
            return IntentDispatchAdmissionResult(
                True,
                False,
                "rejected",
                "semantic_action_verification_missing",
                active_intent=active.to_dict(),
                arbitration_revision=active.arbitration_revision,
                diagnostics={"semantic_action": semantic_action},
            )
        if verification_operator not in {
            "eq", "ne", "changed", "truthy", "falsy", "gt", "gte", "lt", "lte",
            "gt_before", "lt_before"
        }:
            return IntentDispatchAdmissionResult(
                True,
                False,
                "rejected",
                "semantic_action_verification_operator_unsupported",
                active_intent=active.to_dict(),
                arbitration_revision=active.arbitration_revision,
                diagnostics={
                    "semantic_action": semantic_action,
                    "verification_operator": verification_operator,
                },
            )
        if target_reference_kind == "entity" and verification_scope != TARGET_BOUND_VERIFICATION_SCOPE:
            return IntentDispatchAdmissionResult(
                True,
                False,
                "rejected",
                "target_bound_semantic_action_requires_bound_target_verification",
                active_intent=active.to_dict(),
                target_identity=active.target_identity,
                arbitration_revision=active.arbitration_revision,
                diagnostics={
                    "semantic_action": semantic_action,
                    "verification_scope": verification_scope,
                    "required_scope": TARGET_BOUND_VERIFICATION_SCOPE,
                },
            )
    perception = scene.get("perception") if isinstance(scene.get("perception"), Mapping) else {}
    frame_manifest = perception.get("frame_manifest") if isinstance(perception, Mapping) else {}
    captured_at_monotonic = 0.0
    if isinstance(frame_manifest, Mapping):
        try:
            captured_at_monotonic = float(frame_manifest.get("captured_at_monotonic", 0.0) or 0.0)
        except (TypeError, ValueError):
            captured_at_monotonic = 0.0
    source_frame_age_ms = (
        max(0.0, float(now_ms) - captured_at_monotonic * 1000.0)
        if captured_at_monotonic > 0.0
        else 0.0
    )
    issue_source_frame_age_budget_ms = float(max_issue_source_frame_age_ms or 0.0)
    if issue_source_frame_age_budget_ms <= 0.0:
        # Backward compatibility: an existing authored admission budget also
        # becomes the exact pre-issue budget until a distinct value is saved.
        issue_source_frame_age_budget_ms = float(max_source_frame_age_ms or 0.0)
    revalidated_source_frame_age_budget_ms = max(
        0.0,
        float(max_revalidated_source_frame_age_ms or 0.0),
    )
    scene_observation_age_budget_ms = max(
        0.0,
        float(max_scene_observation_age_ms or 0.0),
    )
    target_revalidation_delta_px = max(
        0.0,
        float(max_target_revalidation_delta_px or 0.0),
    )
    revalidation_context, revalidation_context_kind = _validated_revalidation_context(
        candidate_revalidation_context,
        decision_profile_revalidation_context,
    )
    priority_revalidation_configured = bool(require_latest_priority_revalidation)
    if priority_revalidation_configured and revalidation_context_kind not in {
        "declarative",
        "decision_profile_stack",
    }:
        return IntentDispatchAdmissionResult(
            True,
            False,
            "rejected",
            (
                "priority_revalidation_context_ambiguous"
                if revalidation_context_kind == "ambiguous"
                else "priority_revalidation_context_missing"
            ),
            active_intent=active.to_dict(),
            arbitration_revision=active.arbitration_revision,
            diagnostics={
                "require_latest_priority_revalidation": True,
                "candidate_revalidation_context_present": bool(candidate_revalidation_context),
                "decision_profile_revalidation_context_present": bool(decision_profile_revalidation_context),
                "revalidation_context_kind": revalidation_context_kind,
                "revalidation_context_schema": str(revalidation_context.get("schema_version", "") or ""),
            },
        )
    semantic_subject_requires_profile_revalidation = bool(
        target_reference_kind == "semantic"
        or (target_reference_kind == "entity" and semantic_action)
    )
    if (target_reference_kind == "spatial" or semantic_subject_requires_profile_revalidation) and (
        not priority_revalidation_configured
        or revalidation_context_kind != "decision_profile_stack"
    ):
        reason = (
            "spatial_target_requires_decision_profile_revalidation"
            if target_reference_kind == "spatial"
            else "semantic_action_requires_decision_profile_revalidation"
        )
        return IntentDispatchAdmissionResult(
            True,
            False,
            "rejected",
            reason,
            active_intent=active.to_dict(),
            arbitration_revision=active.arbitration_revision,
            diagnostics={
                "require_latest_priority_revalidation": priority_revalidation_configured,
                "revalidation_context_kind": revalidation_context_kind,
                "target_reference_kind": target_reference_kind,
            },
        )
    if float(max_source_frame_age_ms or 0.0) > 0.0:
        if captured_at_monotonic <= 0.0:
            return IntentDispatchAdmissionResult(
                True, False, "rejected", "source_frame_timestamp_missing",
                active_intent=active.to_dict(), arbitration_revision=active.arbitration_revision,
                diagnostics={"max_source_frame_age_ms": float(max_source_frame_age_ms)},
            )
        if source_frame_age_ms > float(max_source_frame_age_ms):
            return IntentDispatchAdmissionResult(
                True, False, "rejected", "source_frame_too_old_for_dispatch",
                active_intent=active.to_dict(), arbitration_revision=active.arbitration_revision,
                diagnostics={
                    "source_frame_age_ms": source_frame_age_ms,
                    "max_source_frame_age_ms": float(max_source_frame_age_ms),
                    "captured_at_monotonic": captured_at_monotonic,
                    "decision_now_ms": int(now_ms),
                },
            )
    current_identity = scene_identity_from_scene_state(scene)
    if not scene_identity_matches(active.scene_identity, current_identity):
        return IntentDispatchAdmissionResult(
            True, False, "rejected", "scene_identity_changed",
            active_intent=active.to_dict(), target_identity=active.target_identity,
            arbitration_revision=active.arbitration_revision, scene_identity=current_identity,
        )

    entity: dict[str, Any] | None = None
    target_identity = ""
    evidence_ids: list[str] = []
    if target_reference_kind == "entity":
        entity = _find_entity(scene, active.target_ref)
        if entity is None:
            return IntentDispatchAdmissionResult(
                True, False, "rejected", "target_not_present",
                active_intent=active.to_dict(), target_identity=active.target_identity,
                arbitration_revision=active.arbitration_revision, scene_identity=current_identity,
            )
        if entity.get("visible") is not True:
            return IntentDispatchAdmissionResult(
                True, False, "rejected", "target_not_visible",
                active_intent=active.to_dict(), target_identity=active.target_identity,
                arbitration_revision=active.arbitration_revision, scene_identity=current_identity,
            )
        position = entity.get("position")
        if not isinstance(position, Mapping) or "x" not in position or "y" not in position:
            return IntentDispatchAdmissionResult(
                True, False, "rejected", "target_position_missing",
                active_intent=active.to_dict(), target_identity=active.target_identity,
                arbitration_revision=active.arbitration_revision, scene_identity=current_identity,
            )
        target_identity = _target_identity(entity) or active.target_identity
        evidence_ids = list(entity.get("evidence_ids", entity.get("source_evidence_ids", [])) or [])
        coordinate_space = str(scene.get("coordinate_space", "screen") or "screen")
        target_x = int(float(position.get("x", 0) or 0))
        target_y = int(float(position.get("y", 0) or 0))
        source_kind = "active_intent_target_ref_reresolved"
        dynamic_target = True
    elif target_reference_kind == "spatial":
        assert spatial_target is not None
        coordinate_space = str(spatial_target.get("coordinate_space", "") or "")
        current_coordinate_space = str(scene.get("coordinate_space", current_identity.get("coordinate_space", "")) or "")
        if not current_coordinate_space or coordinate_space != current_coordinate_space:
            return IntentDispatchAdmissionResult(
                True, False, "rejected", "spatial_target_coordinate_space_mismatch",
                active_intent=active.to_dict(), arbitration_revision=active.arbitration_revision,
                scene_identity=current_identity,
                diagnostics={
                    "target_coordinate_space": coordinate_space,
                    "scene_coordinate_space": current_coordinate_space,
                },
            )
        target_x = int(round(float(spatial_target["x"])))
        target_y = int(round(float(spatial_target["y"])))
        evidence_ids = list(active.source_evidence_ids)
        source_kind = "active_intent_spatial_target_ref_materialized"
        dynamic_target = False

    else:
        # Targetless semantic behavior remains targetless.  It deliberately does
        # not manufacture a fake entity or point merely to reuse ActionTarget.
        target_identity = ""
        evidence_ids = list(active.source_evidence_ids)
        coordinate_space = str(
            scene.get("coordinate_space", current_identity.get("coordinate_space", "")) or ""
        )
        target_x = 0
        target_y = 0
        source_kind = "active_intent_targetless_semantic_request_materialized"
        dynamic_target = False

    final_admission_policy = {
        "schema_version": "output_dispatch_final_admission_policy_v0_1",
        "contract": "transport_neutral_exact_pre_issue_source_age_deadline_generation_target_guard_v0_1",
        "required": bool(
            issue_source_frame_age_budget_ms > 0.0
            or active.deadline_at_monotonic_ms > 0
            or priority_revalidation_configured
        ),
        "max_source_frame_age_ms": issue_source_frame_age_budget_ms,
        "max_revalidated_source_frame_age_ms": revalidated_source_frame_age_budget_ms,
        "max_scene_observation_age_ms": scene_observation_age_budget_ms,
        "max_target_revalidation_delta_px": target_revalidation_delta_px,
        "scene_observed_at_ms": scene.get("observed_at_ms"),
        "scene_expires_at_ms": scene.get("expires_at_ms"),
        "source_frame_captured_at_monotonic": captured_at_monotonic,
        "deadline_at_monotonic_ms": active.deadline_at_monotonic_ms,
        "arbitration_revision": active.arbitration_revision,
        "target_identity": target_identity,
        "scene_identity": dict(current_identity),
        "priority_revalidation": {
            "schema_version": "output_dispatch_priority_revalidation_policy_v0_1",
            "contract": "saved_declarative_rules_latest_scene_higher_priority_guard_v0_1",
            "configured": priority_revalidation_configured,
            "required": False,
            "trigger": "newer_cached_scene_at_issue",
            "blocking_wait_allowed": False,
            "selected_priority": int(active.priority),
            "selected_intent_kind": str(active.intent_kind),
            "selected_semantic_kind": str(active.semantic_kind),
            "selected_stable_key": str(active.stable_key),
            "selected_candidate_id": str(active.candidate_id),
            **({"min_utility": float(active.min_utility)} if active.min_utility is not None else {}),
            "revalidation_context_kind": revalidation_context_kind,
            "revalidation_context": deepcopy(revalidation_context),
        },
    }

    if target_reference_kind == "entity" and semantic_action:
        assert entity is not None
        target_binding = build_semantic_action_target_binding(
            target_ref=active.target_ref,
            entity=entity,
            scene_identity=current_identity,
            frame_id=str(scene.get("frame_id", "") or ""),
            coordinate_space=coordinate_space,
            evidence_ids=evidence_ids,
        )
        semantic_action_request = {
            "schema_version": "semantic_action_request_v0_2",
            "ok": True,
            "semantic_action": semantic_action,
            "verification": deepcopy(semantic_verification),
            "target": target_binding,
            "source_node": "intent_dispatch_admission",
            "source_port": "scene_state",
            "source_kind": "active_intent_target_bound_semantic_request_materialized",
            "created_by": "intent_dispatch_admission",
            "created_at": _timestamp(),
            "metadata": {
                "intent_id": active.intent_id,
                "candidate_id": active.candidate_id,
                "intent_kind": active.intent_kind,
                "semantic_kind": active.semantic_kind,
                "arbitration_revision": active.arbitration_revision,
                "target_identity": target_identity,
                "target_reference_kind": "entity",
                "target_stable_key": str(active.stable_key),
                "target_entity_id": str(entity.get("entity_id", "") or ""),
                "target_track_id": str(entity.get("track_id", entity.get("stable_identity", "")) or ""),
                "target_source_observer_ids": [
                    str(item) for item in list(entity.get("source_observer_ids", []) or []) if str(item)
                ],
                "target_binding_schema": SEMANTIC_ACTION_TARGET_BINDING_SCHEMA,
                "frame_id": str(scene.get("frame_id", "") or ""),
                "materialization_id": current_identity.get("materialization_id", ""),
                "source_generation": current_identity.get("source_generation", 0),
                "backend_generation": current_identity.get("backend_generation", 0),
                "device_generation": current_identity.get("device_generation", 0),
                "window_generation": current_identity.get("window_generation", 0),
                "coordinate_space": coordinate_space,
                "scene_observed_at_ms": scene.get("observed_at_ms"),
                "scene_expires_at_ms": scene.get("expires_at_ms"),
                "source_frame_captured_at_monotonic": captured_at_monotonic,
                "source_frame_age_at_admission_ms": source_frame_age_ms,
                "max_dispatch_source_frame_age_ms": issue_source_frame_age_budget_ms,
                "max_revalidated_source_frame_age_ms": revalidated_source_frame_age_budget_ms,
                "max_scene_observation_age_ms": scene_observation_age_budget_ms,
                "max_target_revalidation_delta_px": target_revalidation_delta_px,
                "deadline_at_monotonic_ms": active.deadline_at_monotonic_ms,
                "selected_intent_priority": int(active.priority),
                "evidence_ids": evidence_ids,
                "fresh": True,
                "dynamic": True,
                "dispatch_admission_contract": INTENT_DISPATCH_ADMISSION_CONTRACT,
                "dispatch_final_admission": deepcopy(final_admission_policy),
            },
        }
        return IntentDispatchAdmissionResult(
            True,
            True,
            "admitted",
            "target_bound_semantic_action_admitted",
            semantic_action_request=semantic_action_request,
            active_intent=active.to_dict(),
            target_identity=target_identity,
            arbitration_revision=active.arbitration_revision,
            scene_identity=current_identity,
            diagnostics={
                "action_dispatched": False,
                "input_ownership_acquired": False,
                "semantic_action": semantic_action,
                "target_reference_kind": "entity",
                "target_identity": target_identity,
                "target_binding_materialized": True,
                "source_frame_age_ms": source_frame_age_ms,
                "max_issue_source_frame_age_ms": issue_source_frame_age_budget_ms,
                "max_revalidated_source_frame_age_ms": revalidated_source_frame_age_budget_ms,
                "max_scene_observation_age_ms": scene_observation_age_budget_ms,
                "require_latest_priority_revalidation": priority_revalidation_configured,
                "revalidation_context_kind": revalidation_context_kind,
            },
        )

    if target_reference_kind == "semantic":
        semantic_action_request = {
            "schema_version": "semantic_action_request_v0_1",
            "ok": True,
            "semantic_action": semantic_action,
            "verification": deepcopy(semantic_verification),
            "source_node": "intent_dispatch_admission",
            "source_port": "scene_state",
            "source_kind": source_kind,
            "created_by": "intent_dispatch_admission",
            "created_at": _timestamp(),
            "metadata": {
                "intent_id": active.intent_id,
                "candidate_id": active.candidate_id,
                "intent_kind": active.intent_kind,
                "semantic_kind": active.semantic_kind,
                "arbitration_revision": active.arbitration_revision,
                "target_identity": "",
                "target_reference_kind": "semantic",
                "target_stable_key": str(active.stable_key),
                "frame_id": str(scene.get("frame_id", "") or ""),
                "materialization_id": current_identity.get("materialization_id", ""),
                "source_generation": current_identity.get("source_generation", 0),
                "backend_generation": current_identity.get("backend_generation", 0),
                "device_generation": current_identity.get("device_generation", 0),
                "window_generation": current_identity.get("window_generation", 0),
                "coordinate_space": coordinate_space,
                "scene_observed_at_ms": scene.get("observed_at_ms"),
                "scene_expires_at_ms": scene.get("expires_at_ms"),
                "source_frame_captured_at_monotonic": captured_at_monotonic,
                "source_frame_age_at_admission_ms": source_frame_age_ms,
                "max_dispatch_source_frame_age_ms": issue_source_frame_age_budget_ms,
                "max_revalidated_source_frame_age_ms": revalidated_source_frame_age_budget_ms,
                "max_scene_observation_age_ms": scene_observation_age_budget_ms,
                "deadline_at_monotonic_ms": active.deadline_at_monotonic_ms,
                "selected_intent_priority": int(active.priority),
                "evidence_ids": evidence_ids,
                "fresh": True,
                "dispatch_admission_contract": INTENT_DISPATCH_ADMISSION_CONTRACT,
                "dispatch_final_admission": deepcopy(final_admission_policy),
            },
        }
        return IntentDispatchAdmissionResult(
            True,
            True,
            "admitted",
            "targetless_semantic_action_admitted",
            semantic_action_request=semantic_action_request,
            active_intent=active.to_dict(),
            arbitration_revision=active.arbitration_revision,
            scene_identity=current_identity,
            diagnostics={
                "action_dispatched": False,
                "input_ownership_acquired": False,
                "semantic_action": semantic_action,
                "source_frame_age_ms": source_frame_age_ms,
                "max_source_frame_age_ms": float(max_source_frame_age_ms or 0.0),
                "max_issue_source_frame_age_ms": issue_source_frame_age_budget_ms,
                "max_revalidated_source_frame_age_ms": revalidated_source_frame_age_budget_ms,
                "max_scene_observation_age_ms": scene_observation_age_budget_ms,
                "require_latest_priority_revalidation": priority_revalidation_configured,
                "priority_revalidation_trigger": "newer_cached_scene_at_issue",
                "blocking_priority_revalidation_wait": False,
                "priority_revalidation_context_present": bool(revalidation_context),
                "revalidation_context_kind": revalidation_context_kind,
                "target_reference_kind": "semantic",
                "semantic_action_request_materialized": True,
            },
        )

    action_target = {
        "schema_version": "action_target_v1",
        "ok": True,
        "target_type": "point",
        "coordinate_space": coordinate_space,
        "x": target_x,
        "y": target_y,
        "source_node": "intent_dispatch_admission",
        "source_port": "scene_state",
        "source_kind": source_kind,
        "created_by": "intent_dispatch_admission",
        "created_at": _timestamp(),
        "metadata": {
            "intent_id": active.intent_id,
            "candidate_id": active.candidate_id,
            "intent_kind": active.intent_kind,
            "semantic_kind": active.semantic_kind,
            "arbitration_revision": active.arbitration_revision,
            "target_identity": target_identity,
            "target_reference_kind": target_reference_kind,
            "target_stable_key": str(active.stable_key),
            "target_entity_id": str(entity.get("entity_id", "") or "") if entity is not None else "",
            "target_track_id": str(entity.get("track_id", entity.get("stable_identity", "")) or "") if entity is not None else "",
            "target_source_observer_ids": (
                [str(item) for item in list(entity.get("source_observer_ids", []) or []) if str(item)]
                if entity is not None else []
            ),
            "target_route_profile_id": str(active.target_ref.get("route_profile_id", "") or ""),
            "target_route_id": str(active.target_ref.get("route_id", "") or ""),
            "target_waypoint_id": str(active.target_ref.get("waypoint_id", "") or ""),
            "frame_id": str(scene.get("frame_id", "") or ""),
            "materialization_id": current_identity.get("materialization_id", ""),
            "source_generation": current_identity.get("source_generation", 0),
            "backend_generation": current_identity.get("backend_generation", 0),
            "device_generation": current_identity.get("device_generation", 0),
            "window_generation": current_identity.get("window_generation", 0),
            "scene_observed_at_ms": scene.get("observed_at_ms"),
            "scene_expires_at_ms": scene.get("expires_at_ms"),
            "source_frame_captured_at_monotonic": captured_at_monotonic,
            "source_frame_age_at_admission_ms": source_frame_age_ms,
            "max_dispatch_source_frame_age_ms": issue_source_frame_age_budget_ms,
            "max_revalidated_source_frame_age_ms": revalidated_source_frame_age_budget_ms,
            "max_scene_observation_age_ms": scene_observation_age_budget_ms,
            "max_target_revalidation_delta_px": target_revalidation_delta_px,
            "deadline_at_monotonic_ms": active.deadline_at_monotonic_ms,
            "selected_intent_priority": int(active.priority),
            "evidence_ids": evidence_ids,
            "source_evidence_ids": list(active.source_evidence_ids),
            "scene_identity": deepcopy(current_identity),
            "fresh": True,
            "dynamic": dynamic_target,
            "dispatch_admission_contract": INTENT_DISPATCH_ADMISSION_CONTRACT,
            "dispatch_final_admission": deepcopy(final_admission_policy),
            **(
                {"controller_params": deepcopy(dict(semantic_payload["controller_params"]))}
                if isinstance(semantic_payload.get("controller_params"), Mapping)
                else {}
            ),
        },
    }
    return IntentDispatchAdmissionResult(
        True,
        True,
        "admitted",
        "intent_target_reresolved_and_admitted",
        action_target=action_target,
        active_intent=active.to_dict(),
        target_identity=target_identity,
        arbitration_revision=active.arbitration_revision,
        scene_identity=current_identity,
        diagnostics={
            "action_dispatched": False,
            "input_ownership_acquired": False,
            "target_coordinate_frozen_in_candidate": target_reference_kind == "spatial",
            "current_scene_position_used": target_reference_kind == "entity",
            "source_frame_age_ms": source_frame_age_ms,
            "max_source_frame_age_ms": float(max_source_frame_age_ms or 0.0),
            "max_issue_source_frame_age_ms": issue_source_frame_age_budget_ms,
            "max_revalidated_source_frame_age_ms": revalidated_source_frame_age_budget_ms,
            "max_scene_observation_age_ms": scene_observation_age_budget_ms,
            "max_target_revalidation_delta_px": target_revalidation_delta_px,
            "require_latest_priority_revalidation": priority_revalidation_configured,
            "priority_revalidation_trigger": "newer_cached_scene_at_issue",
            "blocking_priority_revalidation_wait": False,
            "priority_revalidation_context_present": bool(revalidation_context),
            "revalidation_context_kind": revalidation_context_kind,
            "target_reference_kind": target_reference_kind,
            "spatial_target_materialized": target_reference_kind == "spatial",
        },
    )


__all__ = [
    "INTENT_DISPATCH_ADMISSION_CONTRACT",
    "INTENT_DISPATCH_ADMISSION_OP",
    "INTENT_DISPATCH_ADMISSION_SCHEMA",
    "IntentDispatchAdmissionResult",
    "admit_intent_dispatch",
]
