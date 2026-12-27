from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Mapping

from automation_studio.intent_arbiter import normalize_scene_identity, scene_identity_from_scene_state
from automation_studio.scene_state_source import compare_scene_state_recency
from automation_studio.target_bound_semantics import (
    target_entity_matches,
    target_identity,
    target_identity_components,
    target_lineage_compatible,
)

ENCOUNTER_STATE_OP = "encounter_state_reducer"
ENCOUNTER_STATE_SCHEMA = "encounter_state_v0_1"
ENCOUNTER_STATE_CONTRACT = "run_scoped_compact_verified_encounter_reduction_v0_1"
ENCOUNTER_TRANSITION_SCHEMA = "encounter_transition_v0_1"
ENCOUNTER_VERIFIED_TERMINAL_FACT_SCHEMA = "encounter_verified_terminal_fact_v0_1"
ENCOUNTER_POLICY_SCHEMA = "encounter_policy_v0_1"

NO_ENCOUNTER = "NO_ENCOUNTER"
ACTIVE = "ACTIVE"
COMPLETED = "COMPLETED"
ENCOUNTER_LIFECYCLES = frozenset({NO_ENCOUNTER, ACTIVE, COMPLETED})

MEMBER_ACTIVE = "active"
MEMBER_TEMPORARILY_LOST = "temporarily_lost"
MEMBER_LOST_UNRESOLVED = "lost_unresolved"
MEMBER_COMPLETED = "completed"


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _tuple_str(values: Any) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple)):
        return ()
    return tuple(str(item).strip() for item in values if str(item).strip())


def _path_value(payload: Mapping[str, Any], path: str) -> Any:
    current: Any = payload
    for part in str(path or "").split("."):
        if not part:
            continue
        if not isinstance(current, Mapping) or part not in current:
            return None
        current = current[part]
    return current


def _scene_order_reference(scene_state: Mapping[str, Any]) -> dict[str, Any]:
    scene = _mapping(scene_state)
    identity = scene_identity_from_scene_state(scene)
    manifest = _mapping(_mapping(scene.get("perception")).get("frame_manifest"))
    return {
        "frame_id": str(identity.get("frame_id", "") or ""),
        "observed_at_ms": int(scene.get("observed_at_ms", 0) or 0),
        "coordinate_space": str(identity.get("coordinate_space", "") or ""),
        "perception": {
            "frame_manifest": {
                **identity,
                "captured_at_monotonic": float(manifest.get("captured_at_monotonic", 0.0) or 0.0),
            }
        },
    }


def _source_lineage(identity: Mapping[str, Any]) -> tuple[Any, ...]:
    value = normalize_scene_identity(identity)
    return (
        value.get("materialization_id", ""),
        int(value.get("source_generation", 0) or 0),
        int(value.get("backend_generation", 0) or 0),
        int(value.get("device_generation", 0) or 0),
        int(value.get("window_generation", 0) or 0),
        value.get("coordinate_space", ""),
    )


@dataclass(frozen=True)
class EncounterPolicy:
    member_roles: tuple[str, ...] = ()
    transient_fact_paths: tuple[str, ...] = ()
    max_tracked_members: int = 16
    schema_version: str = ENCOUNTER_POLICY_SCHEMA

    @classmethod
    def from_dict(cls, value: Mapping[str, Any] | None) -> "EncounterPolicy":
        raw = _mapping(value)
        member_roles = _tuple_str(raw.get("member_roles", ()))
        transient_fact_paths = _tuple_str(raw.get("transient_fact_paths", ()))
        max_tracked_members = int(raw.get("max_tracked_members", 16) or 16)
        if not member_roles:
            raise ValueError("encounter policy requires non-empty member_roles")
        if max_tracked_members < 1 or max_tracked_members > 256:
            raise ValueError("encounter max_tracked_members must be in [1, 256]")
        return cls(
            member_roles=member_roles,
            transient_fact_paths=transient_fact_paths,
            max_tracked_members=max_tracked_members,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EncounterMemberSummary:
    target_identity: str
    entity_id: str = ""
    track_id: str = ""
    role: str = "entity"
    status: str = MEMBER_ACTIVE
    first_seen_scene_identity: dict[str, Any] = field(default_factory=dict)
    last_seen_scene_identity: dict[str, Any] = field(default_factory=dict)
    completed_scene_identity: dict[str, Any] = field(default_factory=dict)
    completion_action: str = ""
    completion_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def identity_probe(self) -> dict[str, Any]:
        return {
            "target_identity": self.target_identity,
            "entity_id": self.entity_id,
            "track_id": self.track_id,
        }


@dataclass(frozen=True)
class EncounterCompletedTargetSummary:
    target_identity: str
    entity_id: str = ""
    track_id: str = ""
    role: str = "entity"
    semantic_action: str = ""
    completion_reason: str = ""
    completed_scene_identity: dict[str, Any] = field(default_factory=dict)
    terminal_fingerprint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EncounterState:
    encounter_id: str = ""
    generation: int = 0
    revision: int = 0
    lifecycle: str = NO_ENCOUNTER
    started_scene_identity: dict[str, Any] = field(default_factory=dict)
    last_updated_scene_identity: dict[str, Any] = field(default_factory=dict)
    completed_scene_identity: dict[str, Any] = field(default_factory=dict)
    members: tuple[EncounterMemberSummary, ...] = ()
    completed_targets: tuple[EncounterCompletedTargetSummary, ...] = ()
    transient_conditions: tuple[str, ...] = ()
    last_scene_reference: dict[str, Any] = field(default_factory=dict)
    last_consumed_terminal_fingerprint: str = ""
    schema_version: str = ENCOUNTER_STATE_SCHEMA
    contract: str = ENCOUNTER_STATE_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "encounter_id": self.encounter_id,
            "generation": int(self.generation),
            "revision": int(self.revision),
            "lifecycle": self.lifecycle,
            "started_scene_identity": dict(self.started_scene_identity),
            "last_updated_scene_identity": dict(self.last_updated_scene_identity),
            "completed_scene_identity": dict(self.completed_scene_identity),
            "members": [item.to_dict() for item in self.members],
            "completed_targets": [item.to_dict() for item in self.completed_targets],
            "transient_conditions": list(self.transient_conditions),
            "last_scene_reference": dict(self.last_scene_reference),
            "last_consumed_terminal_fingerprint": self.last_consumed_terminal_fingerprint,
            "schema_version": self.schema_version,
            "contract": self.contract,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any] | None) -> "EncounterState":
        raw = _mapping(value)
        if not raw:
            return cls()
        lifecycle = str(raw.get("lifecycle", NO_ENCOUNTER) or NO_ENCOUNTER)
        if lifecycle not in ENCOUNTER_LIFECYCLES:
            raise ValueError(f"unsupported encounter lifecycle: {lifecycle}")
        members = tuple(
            EncounterMemberSummary(
                target_identity=str(item.get("target_identity", "") or ""),
                entity_id=str(item.get("entity_id", "") or ""),
                track_id=str(item.get("track_id", "") or ""),
                role=str(item.get("role", "entity") or "entity"),
                status=str(item.get("status", MEMBER_ACTIVE) or MEMBER_ACTIVE),
                first_seen_scene_identity=_mapping(item.get("first_seen_scene_identity")),
                last_seen_scene_identity=_mapping(item.get("last_seen_scene_identity")),
                completed_scene_identity=_mapping(item.get("completed_scene_identity")),
                completion_action=str(item.get("completion_action", "") or ""),
                completion_reason=str(item.get("completion_reason", "") or ""),
            )
            for item in list(raw.get("members", []) or [])
            if isinstance(item, Mapping) and str(item.get("target_identity", "") or "")
        )
        completed = tuple(
            EncounterCompletedTargetSummary(
                target_identity=str(item.get("target_identity", "") or ""),
                entity_id=str(item.get("entity_id", "") or ""),
                track_id=str(item.get("track_id", "") or ""),
                role=str(item.get("role", "entity") or "entity"),
                semantic_action=str(item.get("semantic_action", "") or ""),
                completion_reason=str(item.get("completion_reason", "") or ""),
                completed_scene_identity=_mapping(item.get("completed_scene_identity")),
                terminal_fingerprint=str(item.get("terminal_fingerprint", "") or ""),
            )
            for item in list(raw.get("completed_targets", []) or [])
            if isinstance(item, Mapping) and str(item.get("target_identity", "") or "")
        )
        return cls(
            encounter_id=str(raw.get("encounter_id", "") or ""),
            generation=int(raw.get("generation", 0) or 0),
            revision=int(raw.get("revision", 0) or 0),
            lifecycle=lifecycle,
            started_scene_identity=_mapping(raw.get("started_scene_identity")),
            last_updated_scene_identity=_mapping(raw.get("last_updated_scene_identity")),
            completed_scene_identity=_mapping(raw.get("completed_scene_identity")),
            members=members,
            completed_targets=completed,
            transient_conditions=_tuple_str(raw.get("transient_conditions", ())),
            last_scene_reference=_mapping(raw.get("last_scene_reference")),
            last_consumed_terminal_fingerprint=str(raw.get("last_consumed_terminal_fingerprint", "") or ""),
        )


@dataclass(frozen=True)
class EncounterTransition:
    transition_kind: str
    from_lifecycle: str
    to_lifecycle: str
    encounter_id: str
    generation: int
    revision: int
    scene_identity: dict[str, Any] = field(default_factory=dict)
    added_member_identities: tuple[str, ...] = ()
    completed_target_identities: tuple[str, ...] = ()
    transient_conditions: tuple[str, ...] = ()
    reason: str = ""
    schema_version: str = ENCOUNTER_TRANSITION_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["added_member_identities"] = list(self.added_member_identities)
        payload["completed_target_identities"] = list(self.completed_target_identities)
        payload["transient_conditions"] = list(self.transient_conditions)
        return payload


@dataclass(frozen=True)
class EncounterReductionResult:
    ok: bool
    state: EncounterState
    transition: EncounterTransition
    detail: str = ""
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "state": self.state.to_dict(),
            "transition": self.transition.to_dict(),
            "detail": self.detail,
            "diagnostics": dict(self.diagnostics),
        }


def _entity_summary(entity: Mapping[str, Any], scene_identity: Mapping[str, Any]) -> EncounterMemberSummary | None:
    components = target_identity_components(entity)
    identity = str(components.get("target_identity", "") or "")
    if not identity:
        return None
    return EncounterMemberSummary(
        target_identity=identity,
        entity_id=str(components.get("entity_id", "") or ""),
        track_id=str(components.get("track_id", "") or ""),
        role=str(entity.get("role", "entity") or "entity"),
        status=MEMBER_ACTIVE,
        first_seen_scene_identity=dict(scene_identity),
        last_seen_scene_identity=dict(scene_identity),
    )


def _member_matches_entity(member: EncounterMemberSummary, entity: Mapping[str, Any]) -> bool:
    return target_entity_matches(member.identity_probe(), entity)


def _terminal_fingerprint(controller_result: Mapping[str, Any] | None) -> str:
    result = _mapping(controller_result)
    if not result:
        return ""
    payload = {
        "controller_id": str(result.get("controller_id", "") or ""),
        "target_identity": str(result.get("target_identity", "") or ""),
        "semantic_action": str(result.get("semantic_action", "") or ""),
        "terminal_scene_frame_id": str(result.get("terminal_scene_frame_id", "") or ""),
        "reason": str(result.get("reason", "") or ""),
        "attempt_count": int(result.get("attempt_count", 0) or 0),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:24]


def verified_terminal_fact_from_controller_result(
    controller_result: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Project a compact, immutable completion fact from a Controller result.

    The projection intentionally exposes only the information EncounterState may
    consume.  The full Controller result remains a terminal/audit surface and is
    not copied into the encounter hot path.
    """

    result = _mapping(controller_result)
    fingerprint = _terminal_fingerprint(result)
    attempts = [item for item in list(result.get("attempts", []) or []) if isinstance(item, Mapping)]
    verified = bool(
        result.get("ok") is True
        and str(result.get("outcome", "") or "") == "success"
        and str(result.get("reason", "") or "") == "bounded_verified_action_post_observation_verified"
        and attempts
        and attempts[-1].get("verified") is True
        and target_identity(_mapping(result.get("bound_target")))
    )
    bound_target = _mapping(result.get("bound_target")) if verified else {}
    return {
        "schema_version": ENCOUNTER_VERIFIED_TERMINAL_FACT_SCHEMA,
        "verified": verified,
        "terminal_fingerprint": fingerprint if verified else "",
        "target": dict(bound_target),
        "target_identity": target_identity(bound_target) if verified else "",
        "semantic_action": str(result.get("semantic_action", "") or "") if verified else "",
        "completion_reason": str(result.get("reason", "") or "") if verified else "",
        "terminal_scene_frame_id": str(result.get("terminal_scene_frame_id", "") or "") if verified else "",
        "input_clean": bool(result.get("input_clean", True)) if verified else True,
        "execution_authority": False,
        "input_authority": False,
    }


def _verified_terminal_target(verified_terminal_fact: Mapping[str, Any] | None) -> tuple[dict[str, Any], str, str, str] | None:
    fact = _mapping(verified_terminal_fact)
    if str(fact.get("schema_version", "") or "") != ENCOUNTER_VERIFIED_TERMINAL_FACT_SCHEMA:
        return None
    if fact.get("verified") is not True or fact.get("input_clean", True) is not True:
        return None
    bound_target = _mapping(fact.get("target"))
    identity = target_identity(bound_target)
    fingerprint = str(fact.get("terminal_fingerprint", "") or "")
    if not identity or not fingerprint:
        return None
    return (
        bound_target,
        str(fact.get("semantic_action", "") or ""),
        str(fact.get("completion_reason", "") or ""),
        fingerprint,
    )

def _temporal_track_sets(scene_state: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    temporal = _mapping(scene_state.get("temporal_scene_state"))
    temporarily_lost = [dict(item) for item in list(temporal.get("temporarily_lost_tracks", []) or []) if isinstance(item, Mapping)]
    lost = [dict(item) for item in list(temporal.get("lost_tracks", []) or []) if isinstance(item, Mapping)]
    return temporarily_lost, lost


def _track_entity_probe(track: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "track_id": str(track.get("track_id", "") or ""),
        "stable_identity": str(track.get("track_id", "") or ""),
        "entity_id": str(track.get("source_entity_id", track.get("entity_id", "")) or ""),
        "role": str(track.get("role", "entity") or "entity"),
    }


def _transient_conditions(scene_state: Mapping[str, Any], policy: EncounterPolicy) -> tuple[str, ...]:
    return tuple(sorted(path for path in policy.transient_fact_paths if bool(_path_value(scene_state, path))))


def reduce_encounter_state(
    *,
    previous_state: Mapping[str, Any] | EncounterState | None,
    scene_state: Mapping[str, Any],
    verified_terminal_fact: Mapping[str, Any] | None,
    policy: Mapping[str, Any] | EncounterPolicy,
    run_id: str,
    reducer_node_id: str,
) -> EncounterReductionResult:
    """Reduce one strictly-newer world observation into compact encounter state.

    The reducer has no execution authority.  It never chooses intents, controllers,
    capture, input, or resumption targets.  Completion is admitted only from a
    target-bound verified terminal result that matches a tracked member.  Mere
    disappearance can only leave an unresolved member active.
    """

    previous = previous_state if isinstance(previous_state, EncounterState) else EncounterState.from_dict(previous_state)
    resolved_policy = policy if isinstance(policy, EncounterPolicy) else EncounterPolicy.from_dict(policy)
    scene = _mapping(scene_state)
    current_identity = scene_identity_from_scene_state(scene)

    def failure(detail: str, diagnostics: Mapping[str, Any] | None = None) -> EncounterReductionResult:
        transition = EncounterTransition(
            transition_kind="rejected",
            from_lifecycle=previous.lifecycle,
            to_lifecycle=previous.lifecycle,
            encounter_id=previous.encounter_id,
            generation=previous.generation,
            revision=previous.revision,
            scene_identity=dict(current_identity),
            reason=detail,
        )
        return EncounterReductionResult(False, previous, transition, detail, dict(diagnostics or {}))

    if scene.get("fresh") is not True:
        return failure("ENCOUNTER_STATE_FRESH_SCENE_REQUIRED", {"fresh": scene.get("fresh")})
    if previous.last_scene_reference:
        recency = compare_scene_state_recency(previous.last_scene_reference, scene)
        if not recency.is_newer:
            return failure(
                "ENCOUNTER_STATE_STRICTLY_NEWER_SCENE_REQUIRED",
                {"recency": recency.to_dict()},
            )
    else:
        recency = None

    if previous.lifecycle == ACTIVE and previous.last_updated_scene_identity:
        if _source_lineage(previous.last_updated_scene_identity) != _source_lineage(current_identity):
            return failure(
                "ENCOUNTER_STATE_ACTIVE_SOURCE_LINEAGE_CHANGED",
                {
                    "previous_scene_identity": dict(previous.last_updated_scene_identity),
                    "current_scene_identity": dict(current_identity),
                },
            )

    relevant_entities = [
        dict(item)
        for item in list(scene.get("entities", []) or [])
        if isinstance(item, Mapping)
        and str(item.get("role", "") or "") in resolved_policy.member_roles
        and item.get("visible") is True
    ]
    transients = _transient_conditions(scene, resolved_policy)
    from_lifecycle = previous.lifecycle
    generation = previous.generation
    encounter_id = previous.encounter_id
    members = list(previous.members)
    completed_targets = list(previous.completed_targets)
    started_scene_identity = dict(previous.started_scene_identity)
    completed_scene_identity = dict(previous.completed_scene_identity)
    last_terminal_fingerprint = previous.last_consumed_terminal_fingerprint
    added_members: list[str] = []
    completed_added: list[str] = []
    transition_kind = "updated"
    transition_reason = "fresh_scene_reduced"

    if previous.lifecycle in {NO_ENCOUNTER, COMPLETED} and relevant_entities:
        generation = int(previous.generation) + 1
        encounter_id = f"encounter:{run_id}:{reducer_node_id}:{generation}"
        members = []
        completed_targets = []
        started_scene_identity = dict(current_identity)
        completed_scene_identity = {}
        # Terminal facts are one-shot run-scoped facts, not encounter-local facts.
        # Keep the consumed fingerprint across encounter generations so a stale
        # downstream Controller output cannot be replayed into a new encounter.
        transition_kind = "started" if previous.lifecycle == NO_ENCOUNTER else "new_encounter"
        transition_reason = "encounter_relevant_entity_observed"

    # Add/update currently observed members.  Exact component matching prevents a
    # recycled track id from inheriting an older entity's completion state.
    for entity in relevant_entities:
        matched_index = next((index for index, item in enumerate(members) if _member_matches_entity(item, entity)), None)
        if matched_index is not None:
            member = members[matched_index]
            if member.status != MEMBER_COMPLETED:
                members[matched_index] = replace(
                    member,
                    status=MEMBER_ACTIVE,
                    last_seen_scene_identity=dict(current_identity),
                )
            continue
        summary = _entity_summary(entity, current_identity)
        if summary is None:
            continue
        if len(members) >= resolved_policy.max_tracked_members:
            return failure(
                "ENCOUNTER_MEMBER_BUDGET_EXCEEDED",
                {
                    "max_tracked_members": resolved_policy.max_tracked_members,
                    "current_member_count": len(members),
                    "candidate_target_identity": summary.target_identity,
                },
            )
        members.append(summary)
        added_members.append(summary.target_identity)

    temporarily_lost_tracks, lost_tracks = _temporal_track_sets(scene)
    for index, member in enumerate(list(members)):
        if member.status == MEMBER_COMPLETED:
            continue
        if any(_member_matches_entity(member, entity) for entity in relevant_entities):
            continue
        temporary = next(
            (track for track in temporarily_lost_tracks if _member_matches_entity(member, _track_entity_probe(track))),
            None,
        )
        if temporary is not None:
            members[index] = replace(member, status=MEMBER_TEMPORARILY_LOST)
            continue
        lost = next(
            (track for track in lost_tracks if _member_matches_entity(member, _track_entity_probe(track))),
            None,
        )
        if lost is not None:
            members[index] = replace(member, status=MEMBER_LOST_UNRESOLVED)

    verified_terminal = _verified_terminal_target(verified_terminal_fact)
    if verified_terminal is not None:
        bound_target, semantic_action, completion_reason, terminal_fingerprint = verified_terminal
        if terminal_fingerprint == last_terminal_fingerprint:
            verified_terminal = None
    if verified_terminal is not None:
        lineage_compatible = target_lineage_compatible(scene, bound_target)
        matched_index = (
            next(
                (
                    index
                    for index, member in enumerate(members)
                    if target_entity_matches(bound_target, member.identity_probe())
                ),
                None,
            )
            if lineage_compatible
            else None
        )
        if matched_index is not None:
            member = members[matched_index]
            if member.status != MEMBER_COMPLETED:
                completed_member = replace(
                    member,
                    status=MEMBER_COMPLETED,
                    completed_scene_identity=dict(current_identity),
                    completion_action=semantic_action,
                    completion_reason=completion_reason,
                )
                members[matched_index] = completed_member
                completed_targets.append(
                    EncounterCompletedTargetSummary(
                        target_identity=completed_member.target_identity,
                        entity_id=completed_member.entity_id,
                        track_id=completed_member.track_id,
                        role=completed_member.role,
                        semantic_action=semantic_action,
                        completion_reason=completion_reason,
                        completed_scene_identity=dict(current_identity),
                        terminal_fingerprint=terminal_fingerprint,
                    )
                )
                completed_added.append(completed_member.target_identity)
        # A verified terminal fact is a one-shot immutable fact even when it does
        # not match a currently tracked encounter member.  Consuming the
        # fingerprint here prevents a stale result from completing a future
        # replacement entity that happens to reuse an identity component.
        last_terminal_fingerprint = terminal_fingerprint

    lifecycle = previous.lifecycle
    if relevant_entities and previous.lifecycle in {NO_ENCOUNTER, COMPLETED}:
        lifecycle = ACTIVE
    elif previous.lifecycle == NO_ENCOUNTER:
        lifecycle = NO_ENCOUNTER
    elif previous.lifecycle == COMPLETED and not relevant_entities:
        lifecycle = COMPLETED
    else:
        lifecycle = ACTIVE

    # Completion is deliberately conservative.  A member must be verified
    # completed and a strictly newer Scene must contain no current relevant
    # member.  Temporarily/lost unresolved members keep the encounter ACTIVE.
    if lifecycle == ACTIVE and members:
        all_completed = all(item.status == MEMBER_COMPLETED for item in members)
        if all_completed and not relevant_entities:
            lifecycle = COMPLETED
            completed_scene_identity = dict(current_identity)
            transition_kind = "completed"
            transition_reason = "all_members_verified_complete_and_no_current_member"

    revision = int(previous.revision) + 1
    state = EncounterState(
        encounter_id=encounter_id,
        generation=generation,
        revision=revision,
        lifecycle=lifecycle,
        started_scene_identity=started_scene_identity,
        last_updated_scene_identity=dict(current_identity),
        completed_scene_identity=completed_scene_identity,
        members=tuple(sorted(members, key=lambda item: (item.role, item.target_identity, item.entity_id, item.track_id))),
        completed_targets=tuple(sorted(completed_targets, key=lambda item: (item.role, item.target_identity, item.entity_id, item.track_id))),
        transient_conditions=transients,
        last_scene_reference=_scene_order_reference(scene),
        last_consumed_terminal_fingerprint=last_terminal_fingerprint,
    )
    transition = EncounterTransition(
        transition_kind=transition_kind,
        from_lifecycle=from_lifecycle,
        to_lifecycle=lifecycle,
        encounter_id=encounter_id,
        generation=generation,
        revision=revision,
        scene_identity=dict(current_identity),
        added_member_identities=tuple(added_members),
        completed_target_identities=tuple(completed_added),
        transient_conditions=transients,
        reason=transition_reason,
    )
    return EncounterReductionResult(
        True,
        state,
        transition,
        "encounter_state_reduced",
        {
            "policy": resolved_policy.to_dict(),
            "member_count": len(state.members),
            "completed_target_count": len(state.completed_targets),
            "strictly_newer_scene": True,
            "recency": recency.to_dict() if recency is not None else {},
            "execution_authority": False,
            "input_authority": False,
            "capture_authority": False,
        },
    )


__all__ = [
    "ACTIVE",
    "COMPLETED",
    "ENCOUNTER_POLICY_SCHEMA",
    "ENCOUNTER_STATE_CONTRACT",
    "ENCOUNTER_STATE_OP",
    "ENCOUNTER_STATE_SCHEMA",
    "ENCOUNTER_TRANSITION_SCHEMA",
    "ENCOUNTER_VERIFIED_TERMINAL_FACT_SCHEMA",
    "EncounterCompletedTargetSummary",
    "EncounterMemberSummary",
    "EncounterPolicy",
    "EncounterReductionResult",
    "EncounterState",
    "EncounterTransition",
    "NO_ENCOUNTER",
    "reduce_encounter_state",
    "verified_terminal_fact_from_controller_result",
]
