from __future__ import annotations

from automation_studio.authoritative_visual_coordinates import screen_point_in_region

from collections.abc import Mapping
from dataclasses import dataclass, field
import math
from typing import Any, Callable
import time

from automation_studio.declarative_candidate_evaluator import (
    evaluate_declarative_candidate_rules,
)
from automation_studio.decision_profile_stack import (
    DECISION_PROFILE_STACK_REVALIDATION_SCHEMA,
    evaluate_contextual_decision_profile_stack,
)
from automation_studio.intent_arbiter import (
    intent_candidate_outranks,
    intent_candidate_rank_key,
    scene_identity_from_scene_state,
)
from automation_studio.target_bound_semantics import find_scene_target_entity, target_entity_matches

OUTPUT_DISPATCH_FINAL_ADMISSION_SCHEMA = "output_dispatch_final_admission_result_v0_1"
OUTPUT_DISPATCH_FINAL_ADMISSION_CONTRACT = (
    "transport_neutral_exact_pre_issue_source_age_deadline_generation_target_guard_v0_1"
)


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def inspect_scene_target_evidence(
    scene: Mapping[str, Any],
    *,
    now_ms: float,
    expected_target_id: str = "",
    reference_scene: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Read-only target-only evidence gate; no invented player or input authority."""
    from automation_studio.scene_state_source import compare_scene_state_recency, project_scene_state_age_validity
    perception=_mapping(scene.get('perception'));frame=_mapping(perception.get('frame_manifest'))
    observation=_mapping(perception.get('observation_manifest'))
    oid=str(observation.get('observation_id',''))
    independent=bool(observation.get('sources') and oid)
    nav=_mapping(scene.get('navigation'));fid=str(scene.get('frame_id',''))
    requested_id=str(expected_target_id or '').strip()
    def reject(reason):return dict(ok=False,reason=reason,input_authority=False)
    if not project_scene_state_age_validity(scene,now_ms=now_ms).is_current:
        return reject('SCENE_TARGET_NOT_CURRENT')
    if reference_scene is not None:
        recency = compare_scene_state_recency(reference_scene, scene)
        if not _generation_identity_matches(recency.reference_identity, recency.candidate_identity):
            return reject("SCENE_TARGET_GENERATION_CHANGED")
        if not recency.is_newer:
            return reject("SCENE_TARGET_NOT_NEWER")
        if not requested_id:
            return reject("SCENE_TARGET_CURRENT_IDENTITY_REQUIRED")
    if (perception.get('scene_state_consumes_only_accepted_resolved_evidence') is not True
            or (not independent and (not fid or str(frame.get('frame_id',''))!=fid))
            or scene.get('coordinate_space') not in {'screen','window_client'}
            or (observation if independent else frame).get('coordinate_space')!=scene.get('coordinate_space')):
        return reject('SCENE_TARGET_PIXEL_EVIDENCE_REQUIRED')
    if requested_id:
        entities=[e for e in scene.get('entities',[]) if e.get('role')=='target'
            and e.get('entity_id')==requested_id]
    else:
        entities=[e for e in scene.get('entities',[]) if e.get('role')=='target'
            and e.get('entity_id')==nav.get('target_id') and str(e.get('track_id') or '')==str(nav.get('target_track_id') or '')]
    if len(entities)!=1:return reject('SCENE_TARGET_CURRENT_IDENTITY_REQUIRED')
    entity=entities[0]
    if reference_scene is not None:
        selected = [e for e in reference_scene.get("entities", ())
                    if e.get("role") == "target" and e.get("entity_id") == requested_id]
        if len(selected) != 1 or not target_entity_matches(selected[0], entity):
            return reject("SCENE_TARGET_CURRENT_IDENTITY_REQUIRED")
    position_matches = (
        isinstance(entity.get('position'), Mapping)
        and 'x' in entity['position']
        and 'y' in entity['position']
        if requested_id
        else entity.get('position')==nav.get('target_position')
    )
    if ((not independent and not entity.get('track_id')) or entity.get('visible') is not True
            or str(entity.get('last_seen_observation_id' if independent else 'last_seen_frame_id',''))!=(oid if independent else fid)
            or entity.get('missing_frames',0)!=0
            or not position_matches):
        return reject('SCENE_TARGET_NOT_CURRENT_TRACK')
    records={r['evidence_id']:r for r in perception.get('resolved_evidence',[]) if r.get('status')=='accepted'}
    ids=entity.get('evidence_ids',[])
    if not ids or any(eid not in records for eid in ids):return reject('SCENE_TARGET_ACCEPTED_EVIDENCE_REQUIRED')
    expiry=float(scene['expires_at_ms']);source_contexts={};observed=[]
    for eid in ids:
        r=records[eid]
        if ((r.get('frame_id') and str(r['frame_id'])!=fid) or r.get('coordinate_space')!=scene['coordinate_space']
                or r.get('entity_id')!=entity['entity_id'] or r.get('resolved_position')!=entity['position']
                or (r.get('frame_id') and any(r.get(k)!=frame.get(k) for k in ('materialization_id','source_generation','backend_id',
                    'backend_generation','device_generation','window_generation')))):
            return reject('SCENE_TARGET_EVIDENCE_LINEAGE_MISMATCH')
        if independent:
            if r.get('observation_id')!=oid:return reject('SCENE_TARGET_EVIDENCE_LINEAGE_MISMATCH')
            for provenance in r.get('source_provenance',[]):
                source=provenance.get('structured_state')
                owner=provenance.get('observer_id')
                if not source and provenance.get('frame_identity') == frame:
                    observed.append(float(frame['captured_at_monotonic']))
                    continue
                if not source or source!=observation['sources'].get(owner):
                    return reject('SCENE_TARGET_EVIDENCE_LINEAGE_MISMATCH')
                source_contexts[owner]=source
                observed.append(float(source['observed_at_monotonic']))
        end=float(r['expires_at_monotonic'])*1000
        if not math.isfinite(end) or end<=now_ms:return reject('SCENE_TARGET_EVIDENCE_EXPIRED')
        expiry=min(expiry,end)
    if independent and not observed:return reject('SCENE_TARGET_ACCEPTED_EVIDENCE_REQUIRED')
    proof=dict(ok=True,reason='SCENE_TARGET_CURRENT_ACCEPTED_ENTITY',entity=dict(entity),expires_at_ms=expiry,input_authority=False)
    if independent:proof.update(source_kind='observation',source_contexts=source_contexts,observed_at_monotonic=min(observed),
        target_identity=entity.get('track_id') or entity['entity_id'])
    return proof


def scene_target_final_admission_policy(scene, proof, *, max_age_ms):
    """Use the existing exact-issue barrier/position/identity/deadline protocol."""
    frame=_mapping(_mapping(scene.get('perception')).get('frame_manifest'))
    if proof.get('source_kind')=='observation':
        return dict(schema_version='output_dispatch_final_admission_policy_v0_1',
            contract=OUTPUT_DISPATCH_FINAL_ADMISSION_CONTRACT,required=True,source_kind='observation',
            max_source_observation_age_ms=max_age_ms,max_scene_observation_age_ms=max_age_ms,
            source_observed_at_monotonic=proof['observed_at_monotonic'],
            source_contexts=proof['source_contexts'],deadline_at_monotonic_ms=proof['expires_at_ms'],
            scene_identity=scene_identity_from_scene_state(scene),target_identity=proof['target_identity'],
            position_revalidation=dict(configured=True,max_delta_px=0,automatic_coordinate_refresh=False,blocking_wait_allowed=False),
            priority_revalidation=dict(configured=False,required=False))
    return dict(schema_version='output_dispatch_final_admission_policy_v0_1',
        contract=OUTPUT_DISPATCH_FINAL_ADMISSION_CONTRACT,required=True,
        max_source_frame_age_ms=max_age_ms,max_revalidated_source_frame_age_ms=max_age_ms,
        max_scene_observation_age_ms=max_age_ms,source_frame_captured_at_monotonic=frame['captured_at_monotonic'],
        deadline_at_monotonic_ms=proof['expires_at_ms'],scene_identity=scene_identity_from_scene_state(scene),
        target_identity=proof['entity']['track_id'],
        position_revalidation=dict(configured=True,max_delta_px=0,automatic_coordinate_refresh=False,blocking_wait_allowed=True),
        priority_revalidation=dict(configured=False,required=False))


def _targets_from_metadata(metadata: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    raw = _mapping(metadata)
    targets: list[dict[str, Any]] = []
    for key in ("action_target", "from_target", "to_target", "semantic_action_request"):
        value = raw.get(key)
        if isinstance(value, Mapping):
            targets.append(dict(value))
    return targets


def _target_identity(target: Mapping[str, Any]) -> str:
    meta = _mapping(target.get("metadata"))
    return str(
        meta.get("target_identity")
        or meta.get("target_track_id")
        or meta.get("target_id")
        or target.get("target_identity")
        or target.get("track_id")
        or target.get("entity_id")
        or ""
    )


def _find_scene_entity(
    scene_state: Mapping[str, Any], target: Mapping[str, Any]
) -> dict[str, Any] | None:
    return find_scene_target_entity(scene_state, target)


def _generation_identity_matches(expected: Mapping[str, Any], current: Mapping[str, Any]) -> bool:
    if expected.get('source_kind')=='observation':
        return all(expected.get(k)==current.get(k) for k in (
            'source_kind','materialization_id','coordinate_space','source_epochs'))
    keys = (
        "materialization_id",
        "source_generation",
        "backend_generation",
        "device_generation",
        "window_generation",
        "coordinate_space",
    )
    for key in keys:
        left = expected.get(key)
        right = current.get(key)
        if left in (None, ""):
            continue
        if str(left) != str(right):
            return False
    return True


def _scene_captured_at_monotonic(scene_state: Mapping[str, Any]) -> float:
    perception = _mapping(scene_state.get("perception"))
    manifest = _mapping(perception.get("frame_manifest"))
    observation = _mapping(perception.get("observation_manifest"))
    if observation.get('sources'):
        return min(float(s['observed_at_monotonic']) for s in observation['sources'].values())
    try:
        return float(manifest.get("captured_at_monotonic", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _scene_observed_at_ms(scene_state: Mapping[str, Any]) -> float:
    try:
        return float(scene_state.get("observed_at_ms", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _scene_expires_at_ms(scene_state: Mapping[str, Any]) -> float:
    try:
        return float(scene_state.get("expires_at_ms", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _latest_scene_is_newer_than_source(
    latest_scene: Mapping[str, Any],
    *,
    latest_captured_at: float,
    source_captured_at: float,
    source_scene_identity: Mapping[str, Any],
) -> bool:
    """Return whether a caller-provided latest SceneState is newer than the source.

    Capture timestamps remain the primary ordering fact.  Some Windows/test capture
    clocks may quantize two consecutive frames to the same monotonic timestamp, so
    an equal timestamp must not collapse a distinct, same-generation frame into
    "same scene".  In that narrow tie case the latest-cache contract plus a changed
    frame_id is sufficient evidence of a newer observation.  An actually older
    timestamp never receives this fallback.
    """

    if latest_captured_at <= 0.0 or source_captured_at <= 0.0:
        return False
    epsilon = 1e-9
    if latest_captured_at > source_captured_at + epsilon:
        return True
    if latest_captured_at < source_captured_at - epsilon:
        return False

    expected_identity = _mapping(source_scene_identity)
    observations = _mapping(latest_scene.get('observations'))
    if (expected_identity.get('source_kind')=='observation' and observations
            and all(row.get('reason')=='structured_state_unchanged' for row in observations.values())):
        # Re-reading the identical source revision is neither new authority nor
        # authoritative absence. Its original producer expiry still applies.
        return False
    identity_key = 'observation_id' if expected_identity.get('source_kind')=='observation' else 'frame_id'
    expected_frame_id = str(expected_identity.get(identity_key, "") or "")
    if not expected_frame_id:
        return False
    actual_identity = scene_identity_from_scene_state(latest_scene)
    actual_frame_id = str(actual_identity.get(identity_key, "") or "")
    return bool(
        actual_frame_id
        and actual_frame_id != expected_frame_id
        and _generation_identity_matches(expected_identity, actual_identity)
    )


def _point(value: Mapping[str, Any] | None) -> tuple[float, float] | None:
    if not isinstance(value, Mapping):
        return None
    try:
        return float(value.get("x")), float(value.get("y"))
    except (TypeError, ValueError):
        return None


def _target_point(target: Mapping[str, Any]) -> tuple[float, float] | None:
    nested = _mapping(target.get("target"))
    nested_position = _point(_mapping(nested.get("position")))
    if nested_position is not None:
        return nested_position
    try:
        return float(target.get("x")), float(target.get("y"))
    except (TypeError, ValueError):
        return None


def _candidate_stable_key(candidate: Mapping[str, Any]) -> str:
    return str(
        candidate.get("stable_key")
        or candidate.get("dedupe_key")
        or candidate.get("candidate_id")
        or ""
    )


def _candidate_target_point(candidate: Mapping[str, Any]) -> tuple[float, float] | None:
    target_ref = _mapping(candidate.get("target_ref"))
    return _point(_mapping(target_ref.get("position")))


def _evaluate_revalidation_context(
    latest_scene: Mapping[str, Any],
    context: Mapping[str, Any],
    *,
    now_ms: int,
    strategy_utility_projector: Any = None,
) -> tuple[bool, bool, str, str, list[dict[str, Any]], dict[str, Any], str]:
    schema = str(context.get("schema_version", "") or "")
    if schema == "declarative_candidate_revalidation_context_v0_1":
        rules = context.get("rules")
        try:
            ttl = int(context.get("default_candidate_ttl_ms", 800) or 800)
        except (TypeError, ValueError):
            ttl = 800
        if not isinstance(rules, list) or not rules:
            return False, False, "failure", "declarative_rules_missing", [], {}, "declarative"
        evaluation = evaluate_declarative_candidate_rules(
            latest_scene,
            rules,
            now_ms=int(now_ms),
            default_candidate_ttl_ms=max(1, ttl),
            strategy_utility_projector=strategy_utility_projector,
        )
        payload = evaluation.to_dict()
        return (
            bool(evaluation.ok),
            bool(evaluation.scene_fresh),
            str(evaluation.outcome),
            str(evaluation.detail),
            [item.to_dict() for item in evaluation.candidates],
            dict(evaluation.diagnostics),
            "declarative",
        )
    if schema == DECISION_PROFILE_STACK_REVALIDATION_SCHEMA:
        stack_payload = context.get("decision_profile_stack_payload")
        if not isinstance(stack_payload, Mapping) or not stack_payload.get("compiled_profile_bindings"):
            return False, False, "failure", "decision_profile_stack_payload_missing", [], {}, "decision_profile_stack"
        reval_channel_state = (
            context.get("channel_state")
            if isinstance(context.get("channel_state"), Mapping)
            else None
        )
        evaluation = evaluate_contextual_decision_profile_stack(
            dict(latest_scene),
            dict(stack_payload),
            now_ms=int(now_ms),
            strategy_utility_projector=strategy_utility_projector,
            require_strategy_projection=False,
            channel_state=reval_channel_state,
        )
        return (
            bool(evaluation.get("ok", False)),
            bool(evaluation.get("scene_fresh", False)),
            str(evaluation.get("outcome", "failure") or "failure"),
            str(evaluation.get("detail", "") or ""),
            [dict(item) for item in list(evaluation.get("candidates", []) or []) if isinstance(item, Mapping)],
            {
                "selected_bindings": list(evaluation.get("selected_bindings", []) or []),
                "selection_decisions": list(evaluation.get("selection_decisions", []) or []),
                "profile_results": list(evaluation.get("profile_results", []) or []),
            },
            "decision_profile_stack",
        )
    return False, False, "failure", "unsupported_revalidation_context_schema", [], {}, "unknown"


@dataclass(frozen=True)
class OutputDispatchFinalAdmissionResult:
    ok: bool
    admitted: bool
    outcome: str
    reason: str
    issue_boundary_monotonic: float
    source_frame_age_ms: float | None = None
    max_source_frame_age_ms: float = 0.0
    deadline_at_monotonic_ms: int = 0
    target_identity: str = ""
    arbitration_revision: str = ""
    latest_scene_checked: bool = False
    latest_scene_is_newer: bool = False
    source_age_revalidated: bool = False
    scene_observation_age_ms: float | None = None
    diagnostics: dict[str, Any] = field(default_factory=dict)
    schema_version: str = OUTPUT_DISPATCH_FINAL_ADMISSION_SCHEMA
    contract: str = OUTPUT_DISPATCH_FINAL_ADMISSION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "admitted": bool(self.admitted),
            "outcome": str(self.outcome),
            "reason": str(self.reason),
            "issue_boundary_monotonic": float(self.issue_boundary_monotonic),
            "source_frame_age_ms": (
                None if self.source_frame_age_ms is None else float(self.source_frame_age_ms)
            ),
            "max_source_frame_age_ms": float(self.max_source_frame_age_ms),
            "deadline_at_monotonic_ms": int(self.deadline_at_monotonic_ms),
            "target_identity": str(self.target_identity),
            "arbitration_revision": str(self.arbitration_revision),
            "latest_scene_checked": bool(self.latest_scene_checked),
            "latest_scene_is_newer": bool(self.latest_scene_is_newer),
            "source_age_revalidated": bool(self.source_age_revalidated),
            "scene_observation_age_ms": (
                None
                if self.scene_observation_age_ms is None
                else float(self.scene_observation_age_ms)
            ),
            "diagnostics": dict(self.diagnostics),
            "schema_version": self.schema_version,
            "contract": self.contract,
            "real_input": False,
        }


def evaluate_output_dispatch_final_admission(
    metadata: Mapping[str, Any] | None,
    *,
    issue_boundary_monotonic: float | None = None,
    latest_scene_state: Mapping[str, Any] | None = None,
    clock: Callable[[], float] | None = None,
    desktop_scope_geometry: Mapping[str, Any] | None = None,
    desktop_scope_points: tuple[tuple[int, int], ...] = (),
    desktop_scope_target_age_ms: float = 0.0,
    desktop_target_context: Mapping[str, Any] | None = None,
    desktop_target_observation: tuple[float, Mapping[str, Any]] | None = None,
    strategy_utility_projector: Any = None,
) -> OutputDispatchFinalAdmissionResult:
    """Fail-closed guard evaluated immediately before a real transport issues input.

    The pure Blueprint admission node proves that a selection was valid when it
    emitted an ActionTarget or admitted targetless semantic request.  This guard
    closes the remaining scheduling gap by
    rechecking source-frame age and monotonic deadline at the exact backend issue
    boundary.  A non-blocking latest-scene snapshot may additionally invalidate
    a target or generation when a newer observation already exists.  It never
    captures a frame, chooses an Intent, dispatches input, or verifies effects.
    """

    moment = float(
        issue_boundary_monotonic
        if issue_boundary_monotonic is not None
        else (clock or time.monotonic)()
    )
    targets = _targets_from_metadata(metadata)
    if desktop_scope_geometry is not None:
        reason = ""
        if any(not any(screen_point_in_region(point, display["region"])
                       for display in desktop_scope_geometry["displays"])
               for point in desktop_scope_points):
            reason = "EXECUTION_SCOPE_POINT_OUT_OF_BOUNDS"
        for target in targets:
            if reason:
                break
            target_meta = _mapping(target.get("metadata"))
            manifest = _mapping(target_meta.get("source_frame_manifest"))
            captured_at = float(target_meta.get("source_frame_captured_at_monotonic", 0) or 0)
            frame_metadata = _mapping(manifest.get("metadata"))
            if desktop_target_context and any(
                str(frame_metadata.get(key, "")) != str(value)
                for key, value in desktop_target_context.items()
            ):
                reason = "DESKTOP_HANDOFF_ACTION_TARGET_STALE"
            elif frame_metadata.get("execution_scope_geometry") != desktop_scope_geometry:
                reason = "EXECUTION_SCOPE_TARGET_TOPOLOGY_MISMATCH"
            elif not (0 < captured_at <= moment
                      and (moment - captured_at) * 1000 <= desktop_scope_target_age_ms):
                reason = "EXECUTION_SCOPE_TARGET_EXPIRED"
        if not reason and desktop_target_context:
            client = tuple(map(int, desktop_target_context["target_handoff_client_rect"].split(",")))
            if any(not screen_point_in_region(point, client) for point in desktop_scope_points):
                reason = "DESKTOP_HANDOFF_POINT_OUTSIDE_TARGET"
            elif (desktop_target_observation is None or desktop_target_observation[1] != desktop_target_context
                    or not 0 <= (moment - desktop_target_observation[0]) * 1000 <= desktop_scope_target_age_ms):
                reason = "DESKTOP_HANDOFF_FRESH_OBSERVATION_REQUIRED"
        if reason:
            return OutputDispatchFinalAdmissionResult(
                False, False, "cancelled_before_issue", reason, moment,
                diagnostics={"execution_scope": desktop_scope_geometry["scope"]},
            )
    if not targets:
        return OutputDispatchFinalAdmissionResult(
            True,
            True,
            "not_required",
            "no_target_bound_final_admission_policy",
            moment,
            diagnostics={"target_count": 0},
        )

    admitted_target_audits: list[dict[str, Any]] = []
    latest_scene_checked_any = False
    latest_scene_is_newer_any = False

    # A drag may carry two targets.  Every target must remain valid.
    for index, target in enumerate(targets):
        target_meta = _mapping(target.get("metadata"))
        policy = _mapping(target_meta.get("dispatch_final_admission"))
        observation_source = policy.get('source_kind')=='observation'
        try:
            max_age_ms = float(
                policy.get(
                    "max_source_observation_age_ms" if observation_source else "max_source_frame_age_ms",
                    target_meta.get("max_dispatch_source_frame_age_ms", 0.0),
                )
                or 0.0
            )
        except (TypeError, ValueError):
            max_age_ms = 0.0
        try:
            max_revalidated_age_ms = float(
                policy.get(
                    "max_revalidated_source_frame_age_ms",
                    target_meta.get("max_revalidated_source_frame_age_ms", 0.0),
                )
                or 0.0
            )
        except (TypeError, ValueError):
            max_revalidated_age_ms = 0.0
        try:
            max_scene_observation_age_ms = float(
                policy.get(
                    "max_scene_observation_age_ms",
                    target_meta.get("max_scene_observation_age_ms", 0.0),
                )
                or 0.0
            )
        except (TypeError, ValueError):
            max_scene_observation_age_ms = 0.0
        try:
            max_target_delta_px = float(
                policy.get(
                    "max_target_revalidation_delta_px",
                    target_meta.get("max_target_revalidation_delta_px", 0.0),
                )
                or 0.0
            )
        except (TypeError, ValueError):
            max_target_delta_px = 0.0
        position_revalidation = _mapping(policy.get("position_revalidation"))
        position_revalidation_configured = bool(
            position_revalidation.get(
                "configured",
                position_revalidation.get("enabled", False),
            )
        )
        if position_revalidation_configured:
            try:
                max_target_delta_px = float(
                    position_revalidation.get(
                        "max_delta_px",
                        max_target_delta_px,
                    )
                    or 0.0
                )
            except (TypeError, ValueError):
                max_target_delta_px = 0.0
        try:
            deadline_ms = int(
                policy.get(
                    "deadline_at_monotonic_ms",
                    target_meta.get("deadline_at_monotonic_ms", 0),
                )
                or 0
            )
        except (TypeError, ValueError):
            deadline_ms = 0
        priority_policy = _mapping(policy.get("priority_revalidation"))
        priority_revalidation_configured = bool(
            priority_policy.get(
                "configured",
                priority_policy.get("enabled", priority_policy.get("required", False)),
            )
        )
        priority_revalidation_required = False
        try:
            selected_priority = int(
                priority_policy.get(
                    "selected_priority",
                    target_meta.get("selected_intent_priority", 0),
                )
                or 0
            )
        except (TypeError, ValueError):
            selected_priority = 0
        required = bool(
            policy.get("required", False)
            or max_age_ms > 0.0
            or max_revalidated_age_ms > 0.0
            or deadline_ms > 0
            or priority_revalidation_configured
            or position_revalidation_configured
        )
        if not required:
            continue

        target_identity = _target_identity(target)
        target_reference_kind = str(target_meta.get("target_reference_kind", "entity" if target_identity else "") or "")
        target_stable_key = str(target_meta.get("target_stable_key", "") or "")
        arbitration_revision = str(
            policy.get("arbitration_revision", target_meta.get("arbitration_revision", ""))
            or ""
        )
        try:
            captured_at = float(
                policy.get(
                    "source_observed_at_monotonic" if observation_source else "source_frame_captured_at_monotonic",
                    target_meta.get("source_frame_captured_at_monotonic", 0.0),
                )
                or 0.0
            )
        except (TypeError, ValueError):
            captured_at = 0.0
        source_age_ms = (
            max(0.0, (moment - captured_at) * 1000.0)
            if captured_at > 0.0
            else None
        )

        base = {
            "target_index": index,
            "target_count": len(targets),
            "source_observed_at_monotonic" if observation_source else "source_frame_captured_at_monotonic": captured_at,
            "source_kind": "observation" if observation_source else "capture",
            "issue_boundary_monotonic": moment,
            "policy": dict(policy),
        }
        if position_revalidation_configured and not target_identity:
            return OutputDispatchFinalAdmissionResult(
                True,
                False,
                "cancelled_before_issue",
                "target_revalidation_identity_missing_at_issue",
                moment,
                source_frame_age_ms=source_age_ms,
                max_source_frame_age_ms=max_age_ms,
                deadline_at_monotonic_ms=deadline_ms,
                target_identity=target_identity,
                arbitration_revision=arbitration_revision,
                diagnostics={
                    **base,
                    "position_revalidation": dict(position_revalidation),
                },
            )
        if max_age_ms > 0.0 and captured_at <= 0.0:
            return OutputDispatchFinalAdmissionResult(
                True,
                False,
                "cancelled_before_issue",
                "source_frame_timestamp_missing_at_issue",
                moment,
                source_frame_age_ms=None,
                max_source_frame_age_ms=max_age_ms,
                deadline_at_monotonic_ms=deadline_ms,
                target_identity=target_identity,
                arbitration_revision=arbitration_revision,
                diagnostics=base,
            )
        if deadline_ms > 0 and moment * 1000.0 >= float(deadline_ms):
            return OutputDispatchFinalAdmissionResult(
                True,
                False,
                "cancelled_before_issue",
                "target_deadline_expired_at_issue",
                moment,
                source_frame_age_ms=source_age_ms,
                max_source_frame_age_ms=max_age_ms,
                deadline_at_monotonic_ms=deadline_ms,
                target_identity=target_identity,
                arbitration_revision=arbitration_revision,
                diagnostics=base,
            )

        latest = dict(latest_scene_state) if isinstance(latest_scene_state, Mapping) else None
        latest_is_newer = False
        latest_entity: dict[str, Any] | None = None
        latest_scene_fresh = False
        scene_observation_age_ms: float | None = None
        target_position_delta_px: float | None = None
        priority_revalidation_checked = False
        higher_priority_candidates: list[dict[str, Any]] = []
        priority_revalidation_evaluation: dict[str, Any] = {}
        selected_candidate_continuity_checked = False
        selected_candidate_continuity_ok = False
        latest_selected_candidate: dict[str, Any] | None = None
        latest_spatial_target_delta_px: float | None = None
        canonical_candidate_ranking_used = False
        selected_candidate_rank_key: tuple[int, int, int, float, int, str, str] | None = None
        canonical_outranking_candidates: list[dict[str, Any]] = []
        soft_outranking_candidates: list[dict[str, Any]] = []
        if latest is not None:
            latest_scene_checked_any = True
            latest_captured_at = _scene_captured_at_monotonic(latest)
            expected_identity = _mapping(policy.get("scene_identity"))
            latest_is_newer = _latest_scene_is_newer_than_source(
                latest,
                latest_captured_at=latest_captured_at,
                source_captured_at=captured_at,
                source_scene_identity=expected_identity,
            )
            latest_scene_is_newer_any = latest_scene_is_newer_any or latest_is_newer
            actual_identity = scene_identity_from_scene_state(latest)
            if expected_identity and not _generation_identity_matches(expected_identity, actual_identity):
                return OutputDispatchFinalAdmissionResult(
                    True,
                    False,
                    "cancelled_before_issue",
                    "scene_generation_changed_at_issue",
                    moment,
                    source_frame_age_ms=source_age_ms,
                    max_source_frame_age_ms=max_age_ms,
                    deadline_at_monotonic_ms=deadline_ms,
                    target_identity=target_identity,
                    arbitration_revision=arbitration_revision,
                    latest_scene_checked=True,
                    latest_scene_is_newer=latest_is_newer,
                    diagnostics={**base, "actual_scene_identity": actual_identity},
                )
            bound_proof = target_meta.get("entity_evidence_admission")
            if target_identity:
                latest_entity = _find_scene_entity(latest, target)
                if latest_is_newer and bound_proof:
                    # Position alone is not current evidence. The track may be retained,
                    # duplicated, or have lost its accepted observation at the same point.
                    proof = inspect_scene_target_evidence(
                        latest, now_ms=moment * 1000, expected_target_id=target_meta["target_entity_id"])
                    if not proof["ok"]:
                        latest_entity = None
                if latest_is_newer and (
                    latest_entity is None or latest_entity.get("visible") is not True
                ):
                    return OutputDispatchFinalAdmissionResult(
                        True,
                        False,
                        "cancelled_before_issue",
                        "target_invalidated_by_newer_scene_at_issue",
                        moment,
                        source_frame_age_ms=source_age_ms,
                        max_source_frame_age_ms=max_age_ms,
                        deadline_at_monotonic_ms=deadline_ms,
                        target_identity=target_identity,
                        arbitration_revision=arbitration_revision,
                        latest_scene_checked=True,
                        latest_scene_is_newer=True,
                        diagnostics={**base, "latest_scene_frame_id": latest.get("frame_id")},
                    )
            latest_observed_at_ms = _scene_observed_at_ms(latest)
            latest_expires_at_ms = _scene_expires_at_ms(latest)
            scene_observation_age_ms = (
                max(0.0, moment * 1000.0 - latest_observed_at_ms)
                if latest_observed_at_ms > 0.0
                else None
            )
            latest_scene_fresh = bool(
                latest.get("fresh", False) is True
                and latest_observed_at_ms > 0.0
                and (latest_expires_at_ms <= 0.0 or moment * 1000.0 < latest_expires_at_ms)
            )
            # Compare the same observed anchor in both frames. The intended
            # click can include an authored offset, which is not target motion.
            source_point = _point(bound_proof["entity"]["position"]) if bound_proof else _target_point(target)
            latest_point = _point(latest_entity.get("position") if latest_entity else None)
            if source_point is not None and latest_point is not None:
                dx = latest_point[0] - source_point[0]
                dy = latest_point[1] - source_point[1]
                target_position_delta_px = (dx * dx + dy * dy) ** 0.5

            # P2S12: position revalidation is an opportunistic exact-issue brake.
            # It never captures or waits for another frame. When a newer cached
            # SceneState already exists and the ActionTarget carries a stable
            # identity, reject a materially moved target instead of clicking the
            # stale coordinate. The normal Blueprint/Controller loop owns any
            # subsequent re-observation or retry.
            if position_revalidation_configured and latest_is_newer:
                if source_point is None or latest_point is None:
                    return OutputDispatchFinalAdmissionResult(
                        True,
                        False,
                        "cancelled_before_issue",
                        "target_position_revalidation_unavailable_at_issue",
                        moment,
                        source_frame_age_ms=source_age_ms,
                        max_source_frame_age_ms=max_age_ms,
                        deadline_at_monotonic_ms=deadline_ms,
                        target_identity=target_identity,
                        arbitration_revision=arbitration_revision,
                        latest_scene_checked=True,
                        latest_scene_is_newer=True,
                        diagnostics={
                            **base,
                            "position_revalidation": dict(position_revalidation),
                            "source_point_available": source_point is not None,
                            "latest_point_available": latest_point is not None,
                        },
                    )
                if (
                    target_position_delta_px is not None
                    and target_position_delta_px > max_target_delta_px
                ):
                    return OutputDispatchFinalAdmissionResult(
                        True,
                        False,
                        "cancelled_before_issue",
                        "target_moved_beyond_revalidation_budget_at_issue",
                        moment,
                        source_frame_age_ms=source_age_ms,
                        max_source_frame_age_ms=max_age_ms,
                        deadline_at_monotonic_ms=deadline_ms,
                        target_identity=target_identity,
                        arbitration_revision=arbitration_revision,
                        latest_scene_checked=True,
                        latest_scene_is_newer=True,
                        diagnostics={
                            **base,
                            "position_revalidation": dict(position_revalidation),
                            "target_position_delta_px": target_position_delta_px,
                            "max_target_revalidation_delta_px": max_target_delta_px,
                        },
                    )

        expired_visible_suppressions: list[dict[str, Any]] = []
        # Priority revalidation is a conditional exact-issue brake, not a
        # mandatory second-frame barrier.  The selected ActionTarget already
        # came from a fresh, arbitrated SceneState.  Re-evaluate only when a
        # newer SceneState is already cached at the atomic issue boundary.
        priority_revalidation_required = bool(
            priority_revalidation_configured and latest_is_newer
        )
        if priority_revalidation_required:
            revalidation_context = _mapping(priority_policy.get("revalidation_context"))
            raw_reval_min_utility = priority_policy.get("min_utility")
            reval_min_utility: float | None = None
            if raw_reval_min_utility is not None:
                if (
                    isinstance(raw_reval_min_utility, bool)
                    or not isinstance(raw_reval_min_utility, (int, float))
                    or not math.isfinite(float(raw_reval_min_utility))
                ):
                    return OutputDispatchFinalAdmissionResult(
                        False,
                        False,
                        "cancelled_before_issue",
                        "priority_revalidation_min_utility_invalid",
                        moment,
                        source_frame_age_ms=source_age_ms,
                        max_source_frame_age_ms=max_age_ms,
                        deadline_at_monotonic_ms=deadline_ms,
                        target_identity=target_identity,
                        arbitration_revision=arbitration_revision,
                        latest_scene_checked=True,
                        latest_scene_is_newer=True,
                        diagnostics={**base, "min_utility": raw_reval_min_utility},
                    )
                reval_min_utility = float(raw_reval_min_utility)
            effective_projector = (
                strategy_utility_projector
                if strategy_utility_projector is not None
                else priority_policy.get("strategy_utility_projector")
            )
            (
                evaluation_ok,
                evaluation_scene_fresh,
                evaluation_outcome,
                evaluation_detail,
                evaluation_candidates,
                evaluation_diagnostics,
                revalidation_context_kind,
            ) = _evaluate_revalidation_context(
                latest,
                revalidation_context,
                now_ms=int(round(moment * 1000.0)),
                strategy_utility_projector=effective_projector,
            )
            selected_abstained_by_min_utility = False
            if reval_min_utility is not None:
                filtered_candidates: list[dict[str, Any]] = []
                for item in evaluation_candidates:
                    if float(item.get("utility", 0) or 0) < reval_min_utility:
                        if (
                            target_stable_key
                            and _candidate_stable_key(item) == target_stable_key
                            and str(item.get("intent_kind", "") or "")
                            == str(priority_policy.get("selected_intent_kind", "") or "")
                        ):
                            selected_abstained_by_min_utility = True
                        continue
                    filtered_candidates.append(item)
                evaluation_candidates = filtered_candidates
            priority_revalidation_checked = True
            priority_revalidation_evaluation = {
                "ok": evaluation_ok,
                "scene_fresh": evaluation_scene_fresh,
                "outcome": evaluation_outcome,
                "detail": evaluation_detail,
                "candidates": evaluation_candidates,
                "diagnostics": evaluation_diagnostics,
                "context_kind": revalidation_context_kind,
            }
            if not evaluation_ok or not evaluation_scene_fresh:
                return OutputDispatchFinalAdmissionResult(
                    True,
                    False,
                    "cancelled_before_issue",
                    (
                        "priority_revalidation_context_invalid_at_issue"
                        if evaluation_detail in {
                            "declarative_rules_missing",
                            "decision_profile_stack_payload_missing",
                            "unsupported_revalidation_context_schema",
                        }
                        else "priority_revalidation_evaluation_failed_at_issue"
                    ),
                    moment,
                    source_frame_age_ms=source_age_ms,
                    max_source_frame_age_ms=max_age_ms,
                    deadline_at_monotonic_ms=deadline_ms,
                    target_identity=target_identity,
                    arbitration_revision=arbitration_revision,
                    latest_scene_checked=True,
                    latest_scene_is_newer=True,
                    diagnostics={
                        **base,
                        "selected_priority": selected_priority,
                        "evaluation_outcome": evaluation_outcome,
                        "evaluation_detail": evaluation_detail,
                        "evaluation_diagnostics": evaluation_diagnostics,
                        "revalidation_context_schema": str(revalidation_context.get("schema_version", "") or ""),
                    },
                )
            if selected_abstained_by_min_utility:
                return OutputDispatchFinalAdmissionResult(
                    True,
                    False,
                    "cancelled_before_issue",
                    "selected_candidate_abstained_below_min_utility_at_issue",
                    moment,
                    source_frame_age_ms=source_age_ms,
                    max_source_frame_age_ms=max_age_ms,
                    deadline_at_monotonic_ms=deadline_ms,
                    target_identity=target_identity,
                    arbitration_revision=arbitration_revision,
                    latest_scene_checked=True,
                    latest_scene_is_newer=True,
                    diagnostics={
                        **base,
                        "selected_priority": selected_priority,
                        "selected_stable_key": target_stable_key,
                        "min_utility": reval_min_utility,
                        "evaluation_diagnostics": evaluation_diagnostics,
                    },
                )

            # Resolve the refreshed version of the originally selected candidate
            # whenever the revalidation context can reproduce it.  The
            # decision-profile-stack path requires this continuity as before;
            # declarative contexts may also provide it so exact-issue ranking can
            # reuse the same canonical comparator as IntentArbiter.
            if target_stable_key:
                for item in evaluation_candidates:
                    if (
                        target_stable_key
                        and _candidate_stable_key(item) == target_stable_key
                        and str(item.get("intent_kind", "") or "")
                        == str(priority_policy.get("selected_intent_kind", "") or "")
                    ):
                        latest_selected_candidate = dict(item)
                        break
            if revalidation_context_kind == "decision_profile_stack":
                selected_candidate_continuity_checked = True
                selected_candidate_continuity_ok = latest_selected_candidate is not None
                if not selected_candidate_continuity_ok:
                    return OutputDispatchFinalAdmissionResult(
                        True,
                        False,
                        "cancelled_before_issue",
                        "selected_candidate_invalidated_at_issue",
                        moment,
                        source_frame_age_ms=source_age_ms,
                        max_source_frame_age_ms=max_age_ms,
                        deadline_at_monotonic_ms=deadline_ms,
                        target_identity=target_identity,
                        arbitration_revision=arbitration_revision,
                        latest_scene_checked=True,
                        latest_scene_is_newer=True,
                        diagnostics={
                            **base,
                            "selected_priority": selected_priority,
                            "selected_stable_key": target_stable_key,
                            "latest_candidate_stable_keys": [
                                _candidate_stable_key(item) for item in evaluation_candidates
                            ],
                            "evaluation_diagnostics": evaluation_diagnostics,
                        },
                    )
                if target_reference_kind == "spatial":
                    source_point = _target_point(target)
                    latest_point = _candidate_target_point(latest_selected_candidate or {})
                    if source_point is not None and latest_point is not None:
                        dx = latest_point[0] - source_point[0]
                        dy = latest_point[1] - source_point[1]
                        latest_spatial_target_delta_px = (dx * dx + dy * dy) ** 0.5

            if latest_selected_candidate is not None:
                try:
                    selected_candidate_rank_key = intent_candidate_rank_key(
                        latest_selected_candidate
                    )
                    canonical_candidate_ranking_used = True
                except (TypeError, ValueError):
                    # Revalidation candidates are produced by the same formal
                    # evaluators as arbitration.  If an unexpected malformed
                    # payload reaches this boundary, retain the legacy strict
                    # priority fallback rather than crashing the input brake.
                    selected_candidate_rank_key = None
                    canonical_candidate_ranking_used = False

            issue_now_ms = int(round(moment * 1000.0))
            comparison_priority = int(
                (latest_selected_candidate or {}).get("priority", selected_priority) or selected_priority
            )
            for payload in evaluation_candidates:
                if not bool(payload.get("enabled", True)) or not bool(payload.get("valid", True)):
                    continue

                # The full Arbiter ranking remains useful diagnostic evidence, but
                # exact-issue cancellation is a hard preemption brake. Soft
                # ranking dimensions participate in the next normal arbitration
                # cycle; they must not impersonate a strictly higher priority and
                # revoke an already admitted input at the final issue boundary.
                if latest_selected_candidate is not None and canonical_candidate_ranking_used:
                    try:
                        if intent_candidate_outranks(payload, latest_selected_candidate):
                            ranked = dict(payload)
                            canonical_outranking_candidates.append(ranked)
                            if int(payload.get("priority", 0) or 0) <= comparison_priority:
                                soft_outranking_candidates.append(ranked)
                    except (TypeError, ValueError):
                        pass

                if int(payload.get("priority", 0) or 0) <= comparison_priority:
                    continue

                deadline_expired = bool(
                    int(payload.get("deadline_at_monotonic_ms", 0) or 0) > 0
                    and issue_now_ms >= int(payload.get("deadline_at_monotonic_ms", 0) or 0)
                )
                ttl_expired = bool(
                    int(payload.get("expires_at_ms", 0) or 0) > 0
                    and issue_now_ms > int(payload.get("expires_at_ms", 0) or 0)
                )
                item = dict(payload)
                if deadline_expired:
                    item["suppression_reason"] = "candidate_deadline_expired_but_target_visible"
                    expired_visible_suppressions.append(item)
                elif not ttl_expired:
                    higher_priority_candidates.append(item)

            if higher_priority_candidates:
                highest_priority = max(
                    int(item.get("priority", 0) or 0)
                    for item in higher_priority_candidates
                )
                return OutputDispatchFinalAdmissionResult(
                    True,
                    False,
                    "cancelled_before_issue",
                    "higher_priority_candidate_available_at_issue",
                    moment,
                    source_frame_age_ms=source_age_ms,
                    max_source_frame_age_ms=max_age_ms,
                    deadline_at_monotonic_ms=deadline_ms,
                    target_identity=target_identity,
                    arbitration_revision=arbitration_revision,
                    latest_scene_checked=True,
                    latest_scene_is_newer=True,
                    diagnostics={
                        **base,
                        "selected_priority": selected_priority,
                        "highest_latest_priority": highest_priority,
                        "higher_priority_candidate_count": len(
                            higher_priority_candidates
                        ),
                        "outranking_candidate_count": len(canonical_outranking_candidates),
                        "outranking_candidates": canonical_outranking_candidates,
                        "soft_outranking_candidate_count": len(soft_outranking_candidates),
                        "soft_outranking_candidates": soft_outranking_candidates,
                        "hard_preemption_rule": "strict_priority_only",
                        "canonical_candidate_ranking_used": canonical_candidate_ranking_used,
                        "selected_candidate_rank_key": (
                            list(selected_candidate_rank_key)
                            if selected_candidate_rank_key is not None
                            else []
                        ),
                        "ranking_dimensions": [
                            "priority",
                            "deadline",
                            "utility",
                            "confidence",
                            "created_at",
                            "target_identity",
                            "candidate_id",
                        ],
                        "higher_priority_candidates": higher_priority_candidates,
                        "expired_visible_suppression_count": len(expired_visible_suppressions),
                        "expired_visible_suppressions": expired_visible_suppressions,
                        "priority_revalidation_contract": str(
                            priority_policy.get("contract", "") or ""
                        ),
                    },
                )
            if expired_visible_suppressions:
                highest_suppressed_priority = max(
                    int(item.get("priority", 0) or 0)
                    for item in expired_visible_suppressions
                )
                return OutputDispatchFinalAdmissionResult(
                    True,
                    False,
                    "cancelled_before_issue",
                    "higher_priority_expired_visible_suppression_at_issue",
                    moment,
                    source_frame_age_ms=source_age_ms,
                    max_source_frame_age_ms=max_age_ms,
                    deadline_at_monotonic_ms=deadline_ms,
                    target_identity=target_identity,
                    arbitration_revision=arbitration_revision,
                    latest_scene_checked=True,
                    latest_scene_is_newer=True,
                    diagnostics={
                        **base,
                        "selected_priority": selected_priority,
                        "highest_suppressed_priority": highest_suppressed_priority,
                        "higher_priority_candidate_count": 0,
                        "outranking_candidate_count": len(canonical_outranking_candidates),
                        "outranking_candidates": canonical_outranking_candidates,
                        "soft_outranking_candidate_count": len(soft_outranking_candidates),
                        "soft_outranking_candidates": soft_outranking_candidates,
                        "hard_preemption_rule": "strict_priority_only",
                        "canonical_candidate_ranking_used": canonical_candidate_ranking_used,
                        "selected_candidate_rank_key": (
                            list(selected_candidate_rank_key)
                            if selected_candidate_rank_key is not None
                            else []
                        ),
                        "expired_visible_suppression_count": len(expired_visible_suppressions),
                        "expired_visible_suppressions": expired_visible_suppressions,
                        "priority_revalidation_contract": str(
                            priority_policy.get("contract", "") or ""
                        ),
                    },
                )

        source_age_revalidated = False
        if source_age_ms is not None and max_age_ms > 0.0 and source_age_ms > max_age_ms:
            target_revalidation_ok = bool(
                (
                    target_reference_kind == "entity"
                    and latest_entity is not None
                    and latest_entity.get("visible") is True
                    and target_position_delta_px is not None
                    and target_position_delta_px <= max_target_delta_px
                )
                or (
                    target_reference_kind == "spatial"
                    and selected_candidate_continuity_checked
                    and selected_candidate_continuity_ok
                    and latest_spatial_target_delta_px is not None
                    and latest_spatial_target_delta_px <= max_target_delta_px
                )
                or (
                    target_reference_kind == "semantic"
                    and selected_candidate_continuity_checked
                    and selected_candidate_continuity_ok
                )
            )
            source_age_revalidated = bool(
                latest_is_newer
                and max_revalidated_age_ms > max_age_ms
                and source_age_ms <= max_revalidated_age_ms
                and max_scene_observation_age_ms > 0.0
                and scene_observation_age_ms is not None
                and scene_observation_age_ms <= max_scene_observation_age_ms
                and latest_scene_fresh
                and target_revalidation_ok
            )
            if not source_age_revalidated:
                return OutputDispatchFinalAdmissionResult(
                    True,
                    False,
                    "cancelled_before_issue",
                    "source_frame_too_old_at_issue",
                    moment,
                    source_frame_age_ms=source_age_ms,
                    max_source_frame_age_ms=max_age_ms,
                    deadline_at_monotonic_ms=deadline_ms,
                    target_identity=target_identity,
                    arbitration_revision=arbitration_revision,
                    latest_scene_checked=latest is not None,
                    latest_scene_is_newer=latest_is_newer,
                    scene_observation_age_ms=scene_observation_age_ms,
                    diagnostics={
                        **base,
                        "max_revalidated_source_frame_age_ms": max_revalidated_age_ms,
                        "max_scene_observation_age_ms": max_scene_observation_age_ms,
                        "max_target_revalidation_delta_px": max_target_delta_px,
                        "latest_scene_fresh": latest_scene_fresh,
                        "target_position_delta_px": target_position_delta_px,
                    },
                )

        admitted_target_audits.append({
            "target_index": index,
            "target_identity": target_identity,
            "arbitration_revision": arbitration_revision,
            "source_frame_age_ms": source_age_ms,
            "max_source_frame_age_ms": max_age_ms,
            "deadline_at_monotonic_ms": deadline_ms,
            "source_observed_at_monotonic" if observation_source else "source_frame_captured_at_monotonic": captured_at,
            "source_kind": "observation" if observation_source else "capture",
            "latest_scene_checked": latest is not None,
            "latest_scene_is_newer": latest_is_newer,
            "source_age_revalidated": source_age_revalidated,
            "scene_observation_age_ms": scene_observation_age_ms,
            "max_revalidated_source_frame_age_ms": max_revalidated_age_ms,
            "max_scene_observation_age_ms": max_scene_observation_age_ms,
            "max_target_revalidation_delta_px": max_target_delta_px,
            "position_revalidation_configured": position_revalidation_configured,
            "position_revalidation": dict(position_revalidation),
            "latest_scene_fresh": latest_scene_fresh,
            "target_position_delta_px": target_position_delta_px,
            "target_reference_kind": target_reference_kind,
            "target_stable_key": target_stable_key,
            "selected_candidate_continuity_checked": selected_candidate_continuity_checked,
            "selected_candidate_continuity_ok": selected_candidate_continuity_ok,
            "latest_spatial_target_delta_px": latest_spatial_target_delta_px,
            "priority_revalidation_configured": priority_revalidation_configured,
            "priority_revalidation_required": priority_revalidation_required,
            "priority_revalidation_checked": priority_revalidation_checked,
            "priority_revalidation_trigger": (
                "newer_cached_scene" if priority_revalidation_required else "not_triggered"
            ),
            "blocking_wait_performed": False,
            "selected_priority": selected_priority,
            "higher_priority_candidate_count": len(higher_priority_candidates),
            "outranking_candidate_count": len(canonical_outranking_candidates),
            "soft_outranking_candidate_count": len(soft_outranking_candidates),
            "hard_preemption_rule": "strict_priority_only",
            "canonical_candidate_ranking_used": canonical_candidate_ranking_used,
            "selected_candidate_rank_key": (
                list(selected_candidate_rank_key)
                if selected_candidate_rank_key is not None
                else []
            ),
            "expired_visible_suppression_count": len(expired_visible_suppressions),
            "priority_revalidation_evaluation_outcome": str(
                priority_revalidation_evaluation.get("outcome", "") or ""
            ),
        })

    primary = admitted_target_audits[0] if admitted_target_audits else {}

    return OutputDispatchFinalAdmissionResult(
        True,
        True,
        "admitted",
        (
            "fresh_scene_revalidation_grace"
            if bool(primary.get("source_age_revalidated", False))
            else "exact_pre_issue_checks_passed"
        ),
        moment,
        source_frame_age_ms=primary.get("source_frame_age_ms"),
        max_source_frame_age_ms=float(primary.get("max_source_frame_age_ms", 0.0) or 0.0),
        deadline_at_monotonic_ms=int(primary.get("deadline_at_monotonic_ms", 0) or 0),
        target_identity=str(primary.get("target_identity", "") or ""),
        arbitration_revision=str(primary.get("arbitration_revision", "") or ""),
        source_age_revalidated=bool(primary.get("source_age_revalidated", False)),
        scene_observation_age_ms=primary.get("scene_observation_age_ms"),
        diagnostics={
            "target_count": len(targets),
            "audited_target_count": len(admitted_target_audits),
            "admitted_target_count": len(admitted_target_audits),
            "admitted_targets": admitted_target_audits,
        },
        latest_scene_checked=latest_scene_checked_any,
        latest_scene_is_newer=latest_scene_is_newer_any,
    )


__all__ = [
    "OUTPUT_DISPATCH_FINAL_ADMISSION_CONTRACT",
    "OUTPUT_DISPATCH_FINAL_ADMISSION_SCHEMA",
    "OutputDispatchFinalAdmissionResult",
    "evaluate_output_dispatch_final_admission",
]
