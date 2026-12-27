from __future__ import annotations

"""DR2 Human Demonstration provider for generic primitive realization mapping.

This module follows exact provenance from an already-grounded DR1 candidate back to
its manually reviewed HD9B/HD9A/HD7 evidence, then reads the corresponding immutable
HD1 episode snapshot to recover the observed input atoms.  It resolves only generic,
authoring-visible NodeSpec/PortSpec/ParamSpec fragments.

It never treats raw input as capability truth, never invents a semantic target from a
coordinate, and never materializes/executes a Blueprint.
"""

from copy import deepcopy
from typing import Any, Mapping

from automation_studio.action_realization import ActionRealizationCandidate
from automation_studio.action_realization_primitive_mapping import (
    MAPPING_STATUS_AMBIGUOUS,
    MAPPING_STATUS_MAPPED,
    MAPPING_STATUS_UNMAPPED,
    ActionRealizationPrimitiveMappingError,
    PrimitiveConnectionDraft,
    PrimitiveNodeDraft,
    PrimitiveRequirementMapping,
    build_fragment,
    resolve_unique_nodespec,
    validate_nodespec_params,
)
from automation_studio.human_demonstration_action_realization_provider import (
    HUMAN_DEMONSTRATION_REALIZATION_SOURCE_KIND,
    HumanDemonstrationActionRealizationProvider,
)
from automation_studio.human_demonstration_episode_evidence import (
    HumanDemonstrationEpisodeSnapshot,
    validate_human_demonstration_episode,
)
from automation_studio.human_demonstration_episode_segmentation import (
    project_human_demonstration_segments,
)
from automation_studio.human_demonstration_primitive_expansion_mapping import (
    map_grouped_keyboard_if_exact,
    map_mouse_drag_exact_points,
)
from automation_studio.human_demonstration_primitive_expansion import (
    select_exact_mouse_drag_activity_window,
)
from automation_studio.human_demonstration_visual_target_mapping import (
    map_mouse_click_via_scene_target_if_exact,
)
from automation_studio.identity_memory_repository import deep_thaw
from automation_studio.human_demonstration_supervised_semantic_grounding_evidence import (
    HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA,
    validate_human_demonstration_supervised_semantic_grounding_evidence,
)
from automation_studio.nodes.registry import NodeRegistry

from automation_studio.manual_learning_control_input import (
    manual_learning_completion_suffix_sequences,
)


HUMAN_DEMONSTRATION_PRIMITIVE_MAPPER_ID = (
    "human_demonstration_exact_generic_primitive_mapper_v0_1"
)

# Product guidance must describe the mapper that actually exists, not maintain a
# second support matrix in Conversation/Teacher.  These are *family-scope* facts:
# exact key normalization, click coordinates/target identity and cross-episode
# consistency still pass through the normal DR2 mapping/review path.
HUMAN_DEMONSTRATION_PRODUCTIZED_ATOM_KINDS = frozenset({
    "keyboard_press",
    "mouse_button_click",
    "mouse_motion_stroke",
})
HUMAN_DEMONSTRATION_ATOM_KIND_LABELS = {
    "keyboard_press": "普通单键",
    "mouse_button_click": "单次鼠标点击",
    "mouse_motion_stroke": "鼠标移动/拖动轨迹（需与完整鼠标按键生命周期组合）",
    "mouse_wheel_gesture": "鼠标滚轮",
    "unpaired_input_event": "未完整成对的输入",
    "residual_input_event": "其他单次输入",
}


def human_demonstration_primitive_support_profile(
    observed_atom_kinds: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    """Read-only product description of the exact current DR2 family boundary."""

    observed = tuple(sorted({
        str(item or "").strip()
        for item in observed_atom_kinds
        if str(item or "").strip()
    }))
    supported = tuple(
        item for item in observed if item in HUMAN_DEMONSTRATION_PRODUCTIZED_ATOM_KINDS
    )
    not_productized = tuple(
        item for item in observed if item not in HUMAN_DEMONSTRATION_PRODUCTIZED_ATOM_KINDS
    )
    if not observed:
        status = "NOT_OBSERVED_YET"
    elif not_productized:
        status = "NOT_YET_PRODUCTIZED_FAMILY_OBSERVED"
    else:
        status = "CURRENT_MAPPER_FAMILY_SCOPE_ONLY"
    return {
        "mapper_id": HUMAN_DEMONSTRATION_PRIMITIVE_MAPPER_ID,
        "support_status": status,
        "current_productized_atom_kinds": sorted(HUMAN_DEMONSTRATION_PRODUCTIZED_ATOM_KINDS),
        "current_productized_atom_labels": [
            HUMAN_DEMONSTRATION_ATOM_KIND_LABELS[item]
            for item in sorted(HUMAN_DEMONSTRATION_PRODUCTIZED_ATOM_KINDS)
        ],
        "observed_atom_kinds": list(observed),
        "observed_supported_atom_kinds": list(supported),
        "observed_not_yet_productized_atom_kinds": list(not_productized),
        "observed_atom_labels": [
            HUMAN_DEMONSTRATION_ATOM_KIND_LABELS.get(item, item)
            for item in observed
        ],
        "observed_not_yet_productized_labels": [
            HUMAN_DEMONSTRATION_ATOM_KIND_LABELS.get(item, item)
            for item in not_productized
        ],
        "family_scope_is_exact_mapping_success": False,
        "exact_mapping_still_required": True,
        "semantic_truth_inferred": False,
        "read_only": True,
    }

_VK_SPECIAL = {
    "VK_BACK": "backspace",
    "VK_TAB": "tab",
    "VK_RETURN": "enter",
    "VK_SHIFT": "shift",
    "VK_CONTROL": "ctrl",
    "VK_MENU": "alt",
    "VK_ESCAPE": "esc",
    "VK_SPACE": "space",
    "VK_PRIOR": "pageup",
    "VK_NEXT": "pagedown",
    "VK_END": "end",
    "VK_HOME": "home",
    "VK_LEFT": "left",
    "VK_UP": "up",
    "VK_RIGHT": "right",
    "VK_DOWN": "down",
    "VK_INSERT": "insert",
    "VK_DELETE": "delete",
}
_MOUSE_BUTTONS = frozenset({"left", "right", "middle"})
_COORDINATE_SPACE_MAP = {
    "screen": "screen",
    # HD1 records target-bound client coordinates as ``bound_client`` while the
    # canonical NodeSpec/ActionTarget coordinate-space name is ``window_client``.
    "bound_client": "window_client",
    "window_client": "window_client",
}


def _normalize_recorded_vk(control: str) -> str:
    raw = str(control or "").strip().upper()
    if raw in _VK_SPECIAL:
        return _VK_SPECIAL[raw]
    if len(raw) == 4 and raw.startswith("VK_") and raw[3].isalpha():
        return raw[3].lower()
    if len(raw) == 4 and raw.startswith("VK_") and raw[3].isdigit():
        return raw[3]
    if raw.startswith("VK_F") and raw[4:].isdigit():
        number = int(raw[4:])
        if 1 <= number <= 24:
            return f"f{number}"
    # Recorder fallback ``VK_0xXX`` is deliberately not guessed.  A future mapping
    # table may extend this only when the canonical InputService supports it.
    raise ActionRealizationPrimitiveMappingError(
        "DR2_HD_KEY_CONTROL_UNSUPPORTED", str(control or "")
    )


def _walk_dicts(value: Any):
    if isinstance(value, Mapping):
        yield value
        for item in value.values():
            yield from _walk_dicts(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk_dicts(item)


def _manual_hd9b_projections(projection: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    found: dict[str, dict[str, Any]] = {}
    for item in _walk_dicts(projection):
        if item.get("schema") != HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA:
            continue
        normalized = validate_human_demonstration_supervised_semantic_grounding_evidence(item)
        found[str(normalized["projection_hash"])] = normalized
    return tuple(found[key] for key in sorted(found))


def _episode_index(snapshot: HumanDemonstrationEpisodeSnapshot) -> dict[str, dict[str, Any]]:
    if not isinstance(snapshot, HumanDemonstrationEpisodeSnapshot):
        raise ActionRealizationPrimitiveMappingError("DR2_HD_EPISODE_SNAPSHOT_REQUIRED")
    result: dict[str, dict[str, Any]] = {}
    for raw in snapshot.records:
        # Product snapshots are deeply immutable: repository JSON lists become tuples.
        # Thaw the snapshot record back to its JSON shape before applying the strict
        # durable-episode validator.  DR2 tests previously constructed unfrozen
        # snapshots directly, which hid this product-only integration failure.
        record = validate_human_demonstration_episode(deep_thaw(raw))
        episode_id = str(record["episode_id"])
        if episode_id in result:
            raise ActionRealizationPrimitiveMappingError(
                "DR2_HD_EPISODE_SNAPSHOT_DUPLICATE_ID", episode_id
            )
        result[episode_id] = record
    if not result:
        raise ActionRealizationPrimitiveMappingError("DR2_HD_EPISODE_SNAPSHOT_EMPTY")
    return result


def _before_scene_state_from_exact_segment_provenance(
    episode: Mapping[str, Any],
    hypothesis: Mapping[str, Any],
) -> tuple[int, dict[str, Any]]:
    """Recover the HD3-owned before anchor without inventing a second bracketing rule.

    HD8/HD9 historical snapshots intentionally retain the exact HD3 segment identity
    but do not carry before_anchor_sequence. BC2 therefore resolves that exact segment
    back through the deterministic HD3 projection over the same immutable HD1 episode.
    This keeps old durable evidence usable without changing historical projection
    schemas or duplicating scene-range semantics inside DR2.
    """

    before_sequence_raw = hypothesis.get("before_anchor_sequence")
    if (
        isinstance(before_sequence_raw, int)
        and not isinstance(before_sequence_raw, bool)
        and before_sequence_raw >= 0
    ):
        before_sequence = int(before_sequence_raw)
    else:
        segment_candidate_id = str(hypothesis.get("segment_candidate_id", "") or "").strip()
        if not segment_candidate_id:
            raise ActionRealizationPrimitiveMappingError(
                "DR2_HD_SOURCE_SEGMENT_CANDIDATE_ID_REQUIRED"
            )
        segmentation = project_human_demonstration_segments(episode)
        matches = [
            dict(item)
            for item in segmentation.get("segment_candidates", [])
            if isinstance(item, Mapping)
            and str(item.get("segment_candidate_id", "") or "") == segment_candidate_id
        ]
        if len(matches) != 1:
            raise ActionRealizationPrimitiveMappingError(
                "DR2_HD_SOURCE_SEGMENT_CANDIDATE_RESOLUTION_INVALID",
                f"{segment_candidate_id}:matches={len(matches)}",
            )
        candidate = matches[0]
        candidate_sequences = [
            int(value) for value in candidate.get("raw_event_sequences", [])
        ]
        hypothesis_sequences = [
            int(value) for value in hypothesis.get("raw_event_sequences", [])
        ]
        candidate_atom_kinds = tuple(
            str(value) for value in candidate.get("atom_kinds", [])
        )
        hypothesis_atom_kinds = tuple(
            str(value) for value in hypothesis.get("segment_atom_kinds", [])
        )
        if (
            candidate_sequences != hypothesis_sequences
            or candidate_atom_kinds != hypothesis_atom_kinds
        ):
            raise ActionRealizationPrimitiveMappingError(
                "DR2_HD_SOURCE_SEGMENT_PROVENANCE_MISMATCH",
                segment_candidate_id,
            )
        scene_context = candidate.get("scene_context")
        if not isinstance(scene_context, Mapping):
            raise ActionRealizationPrimitiveMappingError(
                "DR2_HD_SOURCE_SEGMENT_SCENE_CONTEXT_REQUIRED",
                segment_candidate_id,
            )
        try:
            before_sequence = int(scene_context["preceding_anchor_sequence"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ActionRealizationPrimitiveMappingError(
                "DR2_HD_SOURCE_BEFORE_ANCHOR_INVALID",
                segment_candidate_id,
            ) from exc

    anchors = [
        item
        for item in episode.get("scene_anchors", [])
        if isinstance(item, Mapping)
        and int(item.get("sequence", -1)) == before_sequence
    ]
    if len(anchors) != 1:
        raise ActionRealizationPrimitiveMappingError(
            "DR2_HD_SOURCE_BEFORE_ANCHOR_INVALID",
            f"sequence={before_sequence}:matches={len(anchors)}",
        )
    scene_state = anchors[0].get("scene_state")
    if not isinstance(scene_state, Mapping):
        raise ActionRealizationPrimitiveMappingError(
            "DR2_HD_SOURCE_BEFORE_SCENE_STATE_REQUIRED",
            f"sequence={before_sequence}",
        )
    return before_sequence, deepcopy(dict(scene_state))


def _candidate_source_subjects(projection: Mapping[str, Any], resolution_id: str) -> list[dict[str, Any]]:
    provider = HumanDemonstrationActionRealizationProvider()
    normalized = provider.realize(
        {"projection": projection, "resolution_id": resolution_id}
    )
    if len(normalized) != 1:
        raise ActionRealizationPrimitiveMappingError("DR2_HD_SINGLE_REALIZATION_CANDIDATE_REQUIRED")

    # Reuse DR1's validated source lookup so DR2 never invents a second interpretation
    # of the HD10C candidate identity.
    from automation_studio.human_demonstration_capability_candidate_grounding_resolution import (
        validate_human_demonstration_capability_candidate_grounding_resolution,
    )

    validated_projection = validate_human_demonstration_capability_candidate_grounding_resolution(
        projection
    )
    resolution = provider._resolution(validated_projection, resolution_id)
    source_candidate = provider._candidate_from_projection(
        validated_projection,
        str(resolution["source_capability_candidate_proposal_id"]),
    )
    subjects = source_candidate.get("supporting_grounded_source_subjects")
    if not isinstance(subjects, list) or not subjects:
        raise ActionRealizationPrimitiveMappingError("DR2_HD_GROUNDED_SOURCE_SUBJECTS_REQUIRED")
    return [deepcopy(dict(item)) for item in subjects]


def _find_core(hd9b_projection: Mapping[str, Any], core_id: str) -> dict[str, Any] | None:
    source = hd9b_projection.get("source_hd9a_projection")
    if not isinstance(source, Mapping):
        return None
    matches = [
        deepcopy(dict(item))
        for item in source.get("stable_recurrence_core_candidates", [])
        if isinstance(item, Mapping)
        and str(item.get("stable_recurrence_core_candidate_id", "")) == core_id
    ]
    if len(matches) > 1:
        raise ActionRealizationPrimitiveMappingError("DR2_HD_SOURCE_CORE_AMBIGUOUS", core_id)
    return matches[0] if matches else None



def _legacy_manual_control_sequences(episode: Mapping[str, Any]) -> set[int]:
    """Identify only Koyori's reserved terminal completion chord in manual episodes.

    Older committed product-learning episodes may contain the control-plane chord
    because the bound low-level observer was intentionally still active while the
    exact target remained foreground.  Raw durable evidence remains immutable; DR2
    excludes only those exact terminal sequence identities in its derived mapping
    view.
    """

    if str(episode.get("source_kind", "")) != "resident_supervised_human_demonstration":
        return set()
    if str(episode.get("environment_ref", "")) != "resident.learning.manual":
        return set()
    return set(manual_learning_completion_suffix_sequences(episode.get("input_events", [])))

def _resolve_observations(
    *,
    projection: Mapping[str, Any],
    resolution_id: str,
    snapshot: HumanDemonstrationEpisodeSnapshot,
    required_signature: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    subjects = _candidate_source_subjects(projection, resolution_id)
    hd9b_sources = _manual_hd9b_projections(projection)
    if not hd9b_sources:
        raise ActionRealizationPrimitiveMappingError("DR2_HD_MANUAL_HD9B_SOURCE_REQUIRED")
    episodes = _episode_index(snapshot)
    observations: list[dict[str, Any]] = []
    evidence_refs: set[str] = set()

    for subject in subjects:
        signatures = {
            str(value)
            for value in subject.get("transition_support_signature_hashes", [])
        }
        if required_signature not in signatures:
            continue
        core_id = str(subject.get("source_subject_id", "") or "")
        matches: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for hd9b in hd9b_sources:
            core = _find_core(hd9b, core_id)
            if core is not None:
                matches.append((hd9b, core))
        if len(matches) != 1:
            raise ActionRealizationPrimitiveMappingError(
                "DR2_HD_SOURCE_CORE_RESOLUTION_INVALID",
                f"{core_id}:matches={len(matches)}",
            )
        hd9b, core = matches[0]
        if str(core.get("transition_support_signature_hash", "")) != required_signature:
            raise ActionRealizationPrimitiveMappingError("DR2_HD_SOURCE_SIGNATURE_MISMATCH")
        source_hd9a = hd9b["source_hd9a_projection"]
        hypotheses = {
            (str(item["source_episode_id"]), str(item["semantic_transition_hypothesis_id"])): item
            for item in source_hd9a["source_hypotheses"]
        }
        for option in core["episode_member_options"]:
            member_options = list(option.get("member_hypothesis_options", []) or [])
            declared_count = int(option.get("member_hypothesis_option_count", 0))
            if declared_count != len(member_options) or not member_options:
                raise ActionRealizationPrimitiveMappingError(
                    "DR2_HD_WITHIN_EPISODE_MEMBER_IDENTITY_AMBIGUOUS", core_id
                )

            # Legacy product-learning recordings may contain Koyori's own terminal
            # Ctrl+Alt+Shift+F10 completion chord.  It is control-plane input, not
            # demonstration evidence.  Preserve the immutable raw episode and HD9A
            # hypotheses, but derive effective member sequences with only that exact
            # terminal reserved chord removed.
            option_episode_id = str(member_options[0].get("source_episode_id", "") or "")
            option_episode = episodes.get(option_episode_id)
            excluded_control_sequences = (
                _legacy_manual_control_sequences(option_episode)
                if isinstance(option_episode, Mapping)
                else set()
            )

            resolved_options: list[tuple[dict[str, Any], dict[str, Any], list[int]]] = []
            for ref_raw in member_options:
                ref = dict(ref_raw)
                key = (
                    str(ref["source_episode_id"]),
                    str(ref["semantic_transition_hypothesis_id"]),
                )
                hypothesis = hypotheses.get(key)
                if hypothesis is None:
                    raise ActionRealizationPrimitiveMappingError(
                        "DR2_HD_SOURCE_HYPOTHESIS_MISSING", ":".join(key)
                    )
                if str(hypothesis.get("transition_support_signature_hash", "")) != required_signature:
                    raise ActionRealizationPrimitiveMappingError(
                        "DR2_HD_HYPOTHESIS_SIGNATURE_MISMATCH"
                    )
                effective_sequences = [
                    int(value)
                    for value in hypothesis.get("raw_event_sequences", [])
                    if int(value) not in excluded_control_sequences
                ]
                if effective_sequences:
                    resolved_options.append((ref, hypothesis, effective_sequences))

            if not resolved_options:
                raise ActionRealizationPrimitiveMappingError(
                    "DR2_HD_WITHIN_EPISODE_MEMBER_IDENTITY_AMBIGUOUS", core_id
                )

            # If an activity_window differed from a unique interaction_atom only by
            # excluded control-plane events, both collapse to the same effective raw
            # sequence set.  Prefer the atomic hypothesis without inventing semantics.
            by_effective_sequences: dict[tuple[int, ...], list[tuple[dict[str, Any], dict[str, Any], list[int]]]] = {}
            for item in resolved_options:
                by_effective_sequences.setdefault(tuple(item[2]), []).append(item)
            collapsed_options: list[tuple[dict[str, Any], dict[str, Any], list[int]]] = []
            for group in by_effective_sequences.values():
                if len(group) == 1:
                    collapsed_options.append(group[0])
                    continue
                atomic_group = [
                    item
                    for item in group
                    if str(item[1].get("segment_candidate_kind", "")) == "interaction_atom"
                ]
                if len(atomic_group) == 1:
                    collapsed_options.append(atomic_group[0])
                else:
                    collapsed_options.extend(group)
            resolved_options = collapsed_options

            structural_disambiguation = bool(excluded_control_sequences)
            peer_atomic_candidate_set_preserved = False
            structural_alternative_sequence_sets: list[list[int]] = []
            if len(resolved_options) == 1:
                ref, hypothesis, selected_effective_sequences = resolved_options[0]
            else:
                # HD9A intentionally preserves within-episode membership ambiguity.
                # DR2 must not arbitrarily choose between peer atomic actions.  There
                # are two safe structural cases:
                #
                # 1) one interaction_atom is strictly contained by every competing
                #    activity_window; keep the atom and expose each residual window
                #    fragment as an alternative candidate;
                # 2) several peer interaction_atom candidates of the *same atom kind*
                #    survive in one Episode. Preserve the whole candidate set and let
                #    the primitive mapper resolve only a unique value common to all
                #    independent observations. This is evidence intersection, not a
                #    per-Episode guess. If the intersection is not unique the mapper
                #    still fails closed and requires human selection.
                atomic = [
                    item
                    for item in resolved_options
                    if str(item[1].get("segment_candidate_kind", "")) == "interaction_atom"
                ]
                activity_windows = [
                    item
                    for item in resolved_options
                    if str(item[1].get("segment_candidate_kind", "")) == "activity_window"
                ]
                if len(atomic) == 1:
                    ref, hypothesis, selected_effective_sequences = atomic[0]
                    selected_sequences = set(selected_effective_sequences)
                    if not selected_sequences:
                        raise ActionRealizationPrimitiveMappingError(
                            "DR2_HD_RAW_EVENT_PROVENANCE_REQUIRED"
                        )
                    for _other_ref, other, other_effective_sequences in resolved_options:
                        if other is hypothesis:
                            continue
                        if str(other.get("segment_candidate_kind", "")) != "activity_window":
                            raise ActionRealizationPrimitiveMappingError(
                                "DR2_HD_WITHIN_EPISODE_MEMBER_IDENTITY_AMBIGUOUS", core_id
                            )
                        other_sequences = set(other_effective_sequences)
                        if not selected_sequences < other_sequences:
                            raise ActionRealizationPrimitiveMappingError(
                                "DR2_HD_WITHIN_EPISODE_MEMBER_IDENTITY_AMBIGUOUS", core_id
                            )
                        residual_sequences = sorted(other_sequences - selected_sequences)
                        if residual_sequences:
                            structural_alternative_sequence_sets.append(residual_sequences)
                    structural_disambiguation = True
                elif (
                    len(atomic) > 1
                    and (
                        drag_window := select_exact_mouse_drag_activity_window(
                            atomic, activity_windows
                        )
                    )
                    is not None
                ):
                    ref, hypothesis, selected_effective_sequences = drag_window
                    structural_alternative_sequence_sets = [
                        list(item[2]) for item in atomic
                    ]
                    peer_atomic_candidate_set_preserved = True
                    structural_disambiguation = True
                elif len(atomic) > 1:
                    atom_kinds = {
                        tuple(str(value) for value in item[1].get("segment_atom_kinds", []))
                        for item in atomic
                    }
                    if len(atom_kinds) != 1 or not next(iter(atom_kinds), ()):
                        raise ActionRealizationPrimitiveMappingError(
                            "DR2_HD_WITHIN_EPISODE_MEMBER_IDENTITY_AMBIGUOUS", core_id
                        )
                    # Preserve every peer atomic candidate. A broader activity_window
                    # is an envelope, not a third action, but its residual after known
                    # contained atomic members are removed is also evidence: sparse
                    # segmentation can omit the demonstrated interaction_atom while
                    # still retaining it inside the activity window. Expose only exact
                    # raw-sequence residuals here; the family-specific mapper below
                    # decides whether any residual is a valid primitive lifecycle.
                    atomic_sorted = sorted(
                        atomic,
                        key=lambda item: (
                            str(item[1].get("semantic_transition_hypothesis_id", "")),
                            tuple(int(value) for value in item[2]),
                        ),
                    )
                    ref, hypothesis, selected_effective_sequences = atomic_sorted[0]
                    candidate_sequence_sets: list[list[int]] = [
                        list(item[2]) for item in atomic_sorted[1:]
                    ]
                    atomic_sequence_sets = [set(item[2]) for item in atomic_sorted]
                    for _window_ref, _window, window_sequences_raw in activity_windows:
                        window_sequences = set(window_sequences_raw)
                        contained_union: set[int] = set()
                        for atomic_sequences in atomic_sequence_sets:
                            if atomic_sequences and atomic_sequences.issubset(window_sequences):
                                contained_union.update(atomic_sequences)
                        if not contained_union:
                            continue
                        residual_sequences = sorted(window_sequences - contained_union)
                        if residual_sequences:
                            candidate_sequence_sets.append(residual_sequences)
                    seen_sequence_sets: set[tuple[int, ...]] = set()
                    for candidate_sequences in candidate_sequence_sets:
                        identity = tuple(int(value) for value in candidate_sequences)
                        if not identity or identity == tuple(selected_effective_sequences):
                            continue
                        if identity in seen_sequence_sets:
                            continue
                        seen_sequence_sets.add(identity)
                        structural_alternative_sequence_sets.append(list(identity))
                    peer_atomic_candidate_set_preserved = True
                    structural_disambiguation = True
                else:
                    raise ActionRealizationPrimitiveMappingError(
                        "DR2_HD_WITHIN_EPISODE_MEMBER_IDENTITY_AMBIGUOUS", core_id
                    )

            key = (str(ref["source_episode_id"]), str(ref["semantic_transition_hypothesis_id"]))
            if str(hypothesis.get("transition_support_signature_hash", "")) != required_signature:
                raise ActionRealizationPrimitiveMappingError("DR2_HD_HYPOTHESIS_SIGNATURE_MISMATCH")
            episode_id = str(hypothesis["source_episode_id"])
            episode = episodes.get(episode_id)
            if episode is None:
                raise ActionRealizationPrimitiveMappingError(
                    "DR2_HD_EPISODE_EVIDENCE_MISSING", episode_id
                )
            if str(episode["content_hash"]) != str(hypothesis["source_episode_content_hash"]):
                raise ActionRealizationPrimitiveMappingError(
                    "DR2_HD_EPISODE_CONTENT_HASH_MISMATCH", episode_id
                )
            sequences = list(selected_effective_sequences)
            if not sequences:
                raise ActionRealizationPrimitiveMappingError("DR2_HD_RAW_EVENT_PROVENANCE_REQUIRED")
            events_by_sequence = {int(item["sequence"]): item for item in episode["input_events"]}
            if any(sequence not in events_by_sequence for sequence in sequences):
                raise ActionRealizationPrimitiveMappingError(
                    "DR2_HD_RAW_EVENT_SEQUENCE_MISSING", episode_id
                )
            selected = [deepcopy(events_by_sequence[sequence]) for sequence in sequences]
            (
                before_anchor_sequence,
                before_scene_state,
            ) = _before_scene_state_from_exact_segment_provenance(episode, hypothesis)
            structural_alternative_events: list[list[dict[str, Any]]] = []
            for alternative_sequences in structural_alternative_sequence_sets:
                if any(sequence not in events_by_sequence for sequence in alternative_sequences):
                    raise ActionRealizationPrimitiveMappingError(
                        "DR2_HD_RAW_EVENT_SEQUENCE_MISSING", episode_id
                    )
                structural_alternative_events.append(
                    [deepcopy(events_by_sequence[sequence]) for sequence in alternative_sequences]
                )
            observations.append(
                {
                    "source_episode_id": episode_id,
                    "source_episode_content_hash": str(episode["content_hash"]),
                    "semantic_transition_hypothesis_id": str(
                        hypothesis["semantic_transition_hypothesis_id"]
                    ),
                    "segment_candidate_id": str(hypothesis["segment_candidate_id"]),
                    "segment_atom_kinds": list(hypothesis.get("segment_atom_kinds", [])),
                    "events": selected,
                    "before_anchor_sequence": before_anchor_sequence,
                    "before_scene_state": before_scene_state,
                    "structural_alternative_events": structural_alternative_events,
                    "within_episode_member_identity_ambiguous_source_preserved": bool(
                        core.get("within_episode_member_identity_ambiguous", False)
                    ),
                    "primitive_structural_disambiguation_performed": structural_disambiguation,
                    "within_episode_peer_atomic_candidate_set_preserved": peer_atomic_candidate_set_preserved,
                    "within_episode_peer_atomic_candidate_count": (
                        1 + len(structural_alternative_sequence_sets)
                        if peer_atomic_candidate_set_preserved
                        else 0
                    ),
                    "manual_completion_control_event_sequences_excluded": sorted(excluded_control_sequences),
                    "manual_completion_control_event_count_excluded": len(excluded_control_sequences),
                }
            )
            refs_for_observation = {
                f"human_demonstration_episode:{episode_id}#{episode['content_hash']}",
                f"hd7.hypothesis:{hypothesis['semantic_transition_hypothesis_id']}",
                f"hd9b.projection:{hd9b['projection_hash']}",
                f"transition_support_signature:{required_signature}",
            }
            if structural_disambiguation:
                refs_for_observation.add(
                    f"dr2.structural_member_disambiguation:{core_id}:{episode_id}"
                )
            if excluded_control_sequences:
                refs_for_observation.add(
                    f"dr2.manual_completion_control_exclusion:{episode_id}:"
                    + ",".join(str(value) for value in sorted(excluded_control_sequences))
                )
            evidence_refs.update(refs_for_observation)
    if not observations:
        raise ActionRealizationPrimitiveMappingError(
            "DR2_HD_REQUIRED_SIGNATURE_OBSERVATION_MISSING", required_signature
        )
    observations.sort(key=lambda item: (item["source_episode_id"], item["semantic_transition_hypothesis_id"]))
    return observations, sorted(evidence_refs)


def _mapping_unresolved(
    requirement_id: str,
    *,
    status: str,
    diagnostic: str,
    evidence_refs: list[str],
    provenance: Mapping[str, Any],
) -> PrimitiveRequirementMapping:
    return PrimitiveRequirementMapping(
        requirement_id=requirement_id,
        mapping_status=status,
        primitive_family="unresolved_observed_interaction",
        evidence_refs=tuple(sorted(set(evidence_refs))),
        fragment=None,
        diagnostics=(diagnostic,),
        provenance=deepcopy(dict(provenance)),
    )


def _exact_keyboard_pair(events: list[dict[str, Any]]) -> tuple[str, int] | None:
    if len(events) != 2 or [str(item.get("action", "")) for item in events] != ["key_down", "key_up"]:
        return None
    if str(events[0].get("device", "")) != "keyboard" or str(events[1].get("device", "")) != "keyboard":
        return None
    if str(events[0].get("control", "")) != str(events[1].get("control", "")):
        return None
    key = _normalize_recorded_vk(str(events[0].get("control", "")))
    duration = int(events[1]["offset_ms"]) - int(events[0]["offset_ms"])
    return key, duration


def _map_keyboard(
    requirement_id: str,
    observations: list[dict[str, Any]],
    evidence_refs: list[str],
    registry: NodeRegistry,
) -> PrimitiveRequirementMapping:
    per_observation_pairs: list[list[tuple[str, int]]] = []
    per_observation_candidates: list[set[str]] = []
    primary_keys: set[str] = set()
    for observation in observations:
        if observation["segment_atom_kinds"] != ["keyboard_press"]:
            return _mapping_unresolved(
                requirement_id,
                status=MAPPING_STATUS_AMBIGUOUS,
                diagnostic="DR2_HD_ATOM_KIND_NOT_SINGLE_KEYBOARD_PRESS",
                evidence_refs=evidence_refs,
                provenance={"observed_atom_kinds": observation["segment_atom_kinds"]},
            )
        events = observation["events"]
        if len(events) != 2 or [item["action"] for item in events] != ["key_down", "key_up"]:
            return _mapping_unresolved(
                requirement_id,
                status=MAPPING_STATUS_AMBIGUOUS,
                diagnostic="DR2_HD_KEYBOARD_PRESS_LIFECYCLE_NOT_EXACT_PAIR",
                evidence_refs=evidence_refs,
                provenance={"source_episode_id": observation["source_episode_id"]},
            )
        if str(events[0].get("control", "")) != str(events[1].get("control", "")):
            return _mapping_unresolved(
                requirement_id,
                status=MAPPING_STATUS_AMBIGUOUS,
                diagnostic="DR2_HD_KEYBOARD_PRESS_CONTROL_MISMATCH",
                evidence_refs=evidence_refs,
                provenance={"source_episode_id": observation["source_episode_id"]},
            )
        try:
            primary = _exact_keyboard_pair(events)
            if primary is None:
                raise ActionRealizationPrimitiveMappingError("DR2_HD_KEYBOARD_PRESS_LIFECYCLE_NOT_EXACT_PAIR")
            pairs = [primary]
            primary_keys.add(primary[0])
            for alternative in observation.get("structural_alternative_events", []) or []:
                if not isinstance(alternative, list):
                    continue
                pair = _exact_keyboard_pair(alternative)
                if pair is not None and pair not in pairs:
                    pairs.append(pair)
        except ActionRealizationPrimitiveMappingError as exc:
            return _mapping_unresolved(
                requirement_id,
                status=MAPPING_STATUS_UNMAPPED,
                diagnostic=exc.code,
                evidence_refs=evidence_refs,
                provenance={"recorded_control": str(events[0].get("control", ""))},
            )
        per_observation_pairs.append(pairs)
        per_observation_candidates.append({key for key, _duration in pairs})

    common_keys = set.intersection(*per_observation_candidates) if per_observation_candidates else set()
    if len(common_keys) > 1:
        grouped = map_grouped_keyboard_if_exact(
            requirement_id,
            observations,
            evidence_refs,
            registry,
            normalize_key=_normalize_recorded_vk,
        )
        if grouped is not None:
            return grouped
    if len(common_keys) != 1:
        all_candidates = sorted(set().union(*per_observation_candidates)) if per_observation_candidates else []
        return _mapping_unresolved(
            requirement_id,
            status=MAPPING_STATUS_AMBIGUOUS,
            diagnostic="DR2_HD_KEYBOARD_CONTROL_VARIANCE_REQUIRES_HUMAN_SELECTION",
            evidence_refs=evidence_refs,
            provenance={
                "normalized_key_candidates": all_candidates,
                "normalized_key_candidates_common_to_all_observations": sorted(common_keys),
                "per_observation_normalized_key_candidates": [sorted(item) for item in per_observation_candidates],
            },
        )

    key = next(iter(common_keys))
    hold_durations = [
        next(duration for candidate_key, duration in pairs if candidate_key == key)
        for pairs in per_observation_pairs
    ]
    cross_observation_structural_disambiguation = (
        len(primary_keys) != 1
        or any(
            bool(item.get("within_episode_peer_atomic_candidate_set_preserved", False))
            for item in observations
        )
    )
    spec = resolve_unique_nodespec(
        registry, runtime_op="key_press", required_capabilities=("input_action", "keyboard_action")
    )
    params = validate_nodespec_params(spec, {"key": key, "duration": 0.0})
    node = PrimitiveNodeDraft(
        local_id="action",
        nodespec_id=spec.spec_id,
        runtime_op=str(spec.runtime.op),
        params=params,
        evidence_refs=tuple(evidence_refs),
    )
    fragment = build_fragment(
        primitive_family="keyboard_press",
        nodes=(node,),
        connections=(),
        entry_local_id="action",
        entry_port=str(spec.runtime.input_exec),
        success_local_id="action",
        success_port=str(spec.runtime.output_success),
        evidence_summary={
            "independent_observation_count": len(observations),
            "normalized_key": key,
            "observed_hold_duration_ms_min": min(hold_durations),
            "observed_hold_duration_ms_max": max(hold_durations),
            "duration_param_source": "nodespec_default_ordinary_press_not_inferred_from_demo_timing",
            "raw_input_is_capability_truth": False,
            "cross_observation_structural_disambiguation_performed": cross_observation_structural_disambiguation,
            "manual_completion_control_event_count_excluded": sum(
                int(item.get("manual_completion_control_event_count_excluded", 0) or 0)
                for item in observations
            ),
        },
    )
    return PrimitiveRequirementMapping(
        requirement_id=requirement_id,
        mapping_status=MAPPING_STATUS_MAPPED,
        primitive_family="keyboard_press",
        evidence_refs=tuple(evidence_refs),
        fragment=fragment,
        diagnostics=(),
        provenance={
            "nodespec_resolution_mode": "unique_active_runtime_op_and_capability_match",
            "fixed_key_rule_used": False,
            "semantic_action_name_rule_used": False,
            "graduation_fixture_rule_used": False,
            "cross_observation_structural_disambiguation_performed": cross_observation_structural_disambiguation,
            "manual_completion_control_exclusion_performed": any(
                int(item.get("manual_completion_control_event_count_excluded", 0) or 0) > 0
                for item in observations
            ),
        },
    )


def _map_mouse_click(
    requirement_id: str,
    observations: list[dict[str, Any]],
    evidence_refs: list[str],
    registry: NodeRegistry,
) -> PrimitiveRequirementMapping:
    observations_normalized: list[tuple[str, int, int, str]] = []
    for observation in observations:
        if observation["segment_atom_kinds"] != ["mouse_button_click"]:
            return _mapping_unresolved(
                requirement_id,
                status=MAPPING_STATUS_AMBIGUOUS,
                diagnostic="DR2_HD_ATOM_KIND_NOT_SINGLE_MOUSE_BUTTON_CLICK",
                evidence_refs=evidence_refs,
                provenance={"observed_atom_kinds": observation["segment_atom_kinds"]},
            )
        events = observation["events"]
        if len(events) != 2 or [item["action"] for item in events] != ["mouse_down", "mouse_up"]:
            return _mapping_unresolved(
                requirement_id,
                status=MAPPING_STATUS_AMBIGUOUS,
                diagnostic="DR2_HD_MOUSE_CLICK_LIFECYCLE_NOT_EXACT_PAIR",
                evidence_refs=evidence_refs,
                provenance={"source_episode_id": observation["source_episode_id"]},
            )
        down, up = events
        button = str(down.get("control", "") or "").strip().lower()
        if button != str(up.get("control", "") or "").strip().lower():
            return _mapping_unresolved(
                requirement_id,
                status=MAPPING_STATUS_AMBIGUOUS,
                diagnostic="DR2_HD_MOUSE_BUTTON_MISMATCH",
                evidence_refs=evidence_refs,
                provenance={"source_episode_id": observation["source_episode_id"]},
            )
        if button not in _MOUSE_BUTTONS:
            return _mapping_unresolved(
                requirement_id,
                status=MAPPING_STATUS_UNMAPPED,
                diagnostic="DR2_HD_MOUSE_BUTTON_UNSUPPORTED_BY_CANONICAL_NODESPEC",
                evidence_refs=evidence_refs,
                provenance={"recorded_button": button},
            )
        try:
            down_point = (int(down["x"]), int(down["y"]))
            up_point = (int(up["x"]), int(up["y"]))
        except (KeyError, TypeError, ValueError):
            return _mapping_unresolved(
                requirement_id,
                status=MAPPING_STATUS_UNMAPPED,
                diagnostic="DR2_HD_MOUSE_CLICK_COORDINATE_REQUIRED",
                evidence_refs=evidence_refs,
                provenance={"source_episode_id": observation["source_episode_id"]},
            )
        down_space = _COORDINATE_SPACE_MAP.get(str(down.get("coordinate_space", "") or ""))
        up_space = _COORDINATE_SPACE_MAP.get(str(up.get("coordinate_space", "") or ""))
        if down_space is None or up_space is None:
            return _mapping_unresolved(
                requirement_id,
                status=MAPPING_STATUS_UNMAPPED,
                diagnostic="DR2_HD_MOUSE_CLICK_COORDINATE_SPACE_UNSUPPORTED",
                evidence_refs=evidence_refs,
                provenance={
                    "down_space": str(down.get("coordinate_space", "") or ""),
                    "up_space": str(up.get("coordinate_space", "") or ""),
                },
            )
        if down_point != up_point or down_space != up_space:
            return _mapping_unresolved(
                requirement_id,
                status=MAPPING_STATUS_AMBIGUOUS,
                diagnostic="DR2_HD_MOUSE_CLICK_DOWN_UP_TARGET_VARIANCE",
                evidence_refs=evidence_refs,
                provenance={"source_episode_id": observation["source_episode_id"]},
            )
        observations_normalized.append((button, down_point[0], down_point[1], down_space))

    distinct = sorted(set(observations_normalized))
    if len(distinct) != 1:
        dynamic_mapping = map_mouse_click_via_scene_target_if_exact(
            requirement_id,
            observations,
            evidence_refs,
            registry,
            coordinate_space_map=_COORDINATE_SPACE_MAP,
            allowed_buttons=_MOUSE_BUTTONS,
        )
        if dynamic_mapping is not None:
            return dynamic_mapping
        return _mapping_unresolved(
            requirement_id,
            status=MAPPING_STATUS_AMBIGUOUS,
            diagnostic="DR2_HD_MOUSE_TARGET_VARIANCE_REQUIRES_TARGET_ABSTRACTION",
            evidence_refs=evidence_refs,
            provenance={
                "distinct_observed_target_count": len(distinct),
                "no_coordinate_averaging_performed": True,
                "semantic_target_inferred_from_coordinates": False,
            },
        )
    button, x, y, coordinate_space = distinct[0]
    target_spec = resolve_unique_nodespec(
        registry, runtime_op="target_point", required_capabilities=("target_node", "coordinate_sensitive")
    )
    click_spec = resolve_unique_nodespec(
        registry, runtime_op="mouse_click", required_capabilities=("input_action", "mouse_action")
    )
    target_params = validate_nodespec_params(
        target_spec,
        {
            "x": x,
            "y": y,
            "coordinate_space": coordinate_space,
            "source_label": "human_demonstration_exact_point",
        },
    )
    click_params = validate_nodespec_params(
        click_spec,
        {"target_mode": "connected_action_target", "button": button},
    )

    target_node = PrimitiveNodeDraft(
        local_id="target",
        nodespec_id=target_spec.spec_id,
        runtime_op=str(target_spec.runtime.op),
        params=target_params,
        evidence_refs=tuple(evidence_refs),
    )
    click_node = PrimitiveNodeDraft(
        local_id="action",
        nodespec_id=click_spec.spec_id,
        runtime_op=str(click_spec.runtime.op),
        params=click_params,
        evidence_refs=tuple(evidence_refs),
    )
    # Verify exact PortSpec contracts before exposing the draft.
    target_outputs = {item.name: item for item in target_spec.outputs}
    click_inputs = {item.name: item for item in click_spec.inputs}
    for source_port, target_port, expected_layer, expected_type in (
        (str(target_spec.runtime.output_success), str(click_spec.runtime.input_exec), "exec", "exec"),
        ("target", "target", "data", "action_target"),
    ):
        source = target_outputs.get(source_port)
        target = click_inputs.get(target_port)
        if source is None or target is None:
            raise ActionRealizationPrimitiveMappingError(
                "DR2_NODESPEC_PORT_CONTRACT_MISSING", f"{source_port}->{target_port}"
            )
        if source.layer != expected_layer or target.layer != expected_layer:
            raise ActionRealizationPrimitiveMappingError("DR2_NODESPEC_PORT_LAYER_MISMATCH")
        if source.port_type != expected_type or target.port_type != expected_type:
            raise ActionRealizationPrimitiveMappingError("DR2_NODESPEC_PORT_TYPE_MISMATCH")

    connections = (
        PrimitiveConnectionDraft(
            "target",
            str(target_spec.runtime.output_success),
            "action",
            str(click_spec.runtime.input_exec),
            "exec",
            "exec",
        ),
        PrimitiveConnectionDraft(
            "target", "target", "action", "target", "data", "action_target"
        ),
    )
    fragment = build_fragment(
        primitive_family="mouse_button_click_exact_point",
        nodes=(target_node, click_node),
        connections=connections,
        entry_local_id="target",
        entry_port=str(target_spec.runtime.input_exec),
        success_local_id="action",
        success_port=str(click_spec.runtime.output_success),
        evidence_summary={
            "independent_observation_count": len(observations),
            "button": button,
            "x": x,
            "y": y,
            "coordinate_space": coordinate_space,
            "target_kind": "exact_observed_point_only",
            "semantic_target_inferred_from_coordinates": False,
            "coordinate_averaging_performed": False,
            "raw_input_is_capability_truth": False,
        },
    )
    return PrimitiveRequirementMapping(
        requirement_id=requirement_id,
        mapping_status=MAPPING_STATUS_MAPPED,
        primitive_family="mouse_button_click_exact_point",
        evidence_refs=tuple(evidence_refs),
        fragment=fragment,
        diagnostics=(),
        provenance={
            "nodespec_resolution_mode": "unique_active_runtime_op_and_capability_match",
            "coordinate_space_translation": {
                "bound_client": "window_client",
                "semantic_equivalence": "target_bound_client_to_canonical_window_client",
            },
            "fixed_coordinate_rule_used": False,
            "semantic_action_name_rule_used": False,
            "graduation_fixture_rule_used": False,
        },
    )


class HumanDemonstrationPrimitiveMapper:
    mapper_id = HUMAN_DEMONSTRATION_PRIMITIVE_MAPPER_ID
    source_kind = HUMAN_DEMONSTRATION_REALIZATION_SOURCE_KIND

    def map_candidate(
        self,
        candidate: ActionRealizationCandidate,
        source_payload: Mapping[str, Any],
        *,
        registry: NodeRegistry,
    ) -> tuple[PrimitiveRequirementMapping, ...]:
        if not isinstance(source_payload, Mapping):
            raise ActionRealizationPrimitiveMappingError("DR2_HD_SOURCE_PAYLOAD_OBJECT_REQUIRED")
        projection = source_payload.get("projection")
        resolution_id = str(source_payload.get("resolution_id", "") or "").strip()
        snapshot = source_payload.get("episode_snapshot")
        if not resolution_id:
            raise ActionRealizationPrimitiveMappingError("DR2_HD_RESOLUTION_ID_REQUIRED")
        if not isinstance(snapshot, HumanDemonstrationEpisodeSnapshot):
            raise ActionRealizationPrimitiveMappingError("DR2_HD_EPISODE_SNAPSHOT_REQUIRED")

        # Candidate/source pairing is exact: rerun the source-specific DR1 provider and
        # require the immutable identity to match before consulting raw episode evidence.
        realized = HumanDemonstrationActionRealizationProvider().realize(
            {"projection": projection, "resolution_id": resolution_id}
        )
        if len(realized) != 1 or realized[0].candidate_id != candidate.candidate_id:
            raise ActionRealizationPrimitiveMappingError("DR2_HD_SOURCE_CANDIDATE_IDENTITY_MISMATCH")

        mappings: list[PrimitiveRequirementMapping] = []
        for requirement in candidate.primitive_requirements:
            signatures = [
                ref.split(":", 1)[1]
                for ref in requirement.evidence_refs
                if ref.startswith("transition_support_signature:")
            ]
            if len(signatures) != 1:
                mappings.append(
                    _mapping_unresolved(
                        requirement.requirement_id,
                        status=MAPPING_STATUS_UNMAPPED,
                        diagnostic="DR2_HD_REQUIREMENT_SIGNATURE_REF_INVALID",
                        evidence_refs=list(requirement.evidence_refs),
                        provenance={},
                    )
                )
                continue
            signature = signatures[0]
            observations, refs = _resolve_observations(
                projection=projection,
                resolution_id=resolution_id,
                snapshot=snapshot,
                required_signature=signature,
            )
            atom_shapes = {tuple(item["segment_atom_kinds"]) for item in observations}
            if atom_shapes and all(
                shape and all(item == "keyboard_press" for item in shape)
                for shape in atom_shapes
            ):
                mapping = _map_keyboard(requirement.requirement_id, observations, refs, registry)
            elif atom_shapes == {("mouse_button_click",)}:
                mapping = _map_mouse_click(requirement.requirement_id, observations, refs, registry)
            elif atom_shapes and all(
                shape.count("mouse_button_click") == 1
                and shape.count("mouse_motion_stroke") >= 1
                and all(
                    item in {"mouse_button_click", "mouse_motion_stroke"}
                    for item in shape
                )
                for shape in atom_shapes
            ):
                mapping = map_mouse_drag_exact_points(
                    requirement.requirement_id,
                    observations,
                    refs,
                    registry,
                    coordinate_space_map=_COORDINATE_SPACE_MAP,
                    allowed_buttons=_MOUSE_BUTTONS,
                )
            else:
                mapping = _mapping_unresolved(
                    requirement.requirement_id,
                    status=MAPPING_STATUS_UNMAPPED,
                    diagnostic="DR2_HD_OBSERVED_PRIMITIVE_FAMILY_NOT_YET_SUPPORTED",
                    evidence_refs=refs,
                    provenance={"observed_atom_shapes": [list(item) for item in sorted(atom_shapes)]},
                )
            mappings.append(mapping)
        return tuple(mappings)


__all__ = [
    "HUMAN_DEMONSTRATION_PRIMITIVE_MAPPER_ID",
    "HUMAN_DEMONSTRATION_PRODUCTIZED_ATOM_KINDS",
    "HUMAN_DEMONSTRATION_ATOM_KIND_LABELS",
    "human_demonstration_primitive_support_profile",
    "HumanDemonstrationPrimitiveMapper",
]
