from __future__ import annotations

import ast
from pathlib import Path

import pytest

from automation_studio.action_realization import ActionRealizationService
from automation_studio.action_realization_primitive_mapping import (
    ACTION_REALIZATION_PRIMITIVE_MAPPING_CONTRACT,
    MAPPING_STATUS_AMBIGUOUS,
    MAPPING_STATUS_MAPPED,
    MAPPING_STATUS_UNMAPPED,
    ActionRealizationPrimitiveMappingError,
    ActionRealizationPrimitiveMappingService,
    resolve_unique_nodespec,
)
from automation_studio.human_demonstration_action_realization_provider import (
    HumanDemonstrationActionRealizationProvider,
)
from automation_studio.human_demonstration_primitive_mapper import (
    HumanDemonstrationPrimitiveMapper,
)
from automation_studio.human_demonstration_episode_evidence import (
    HumanDemonstrationEpisodeEvidenceStore,
    HumanDemonstrationEpisodeSnapshot,
    build_human_demonstration_episode,
    make_scene_anchor,
)
from automation_studio.human_demonstration_episode_segmentation import (
    project_human_demonstration_segments,
)
from automation_studio.human_demonstration_segment_transition_evidence import (
    project_human_demonstration_segment_transitions,
)
from automation_studio.human_demonstration_segment_visual_transition_evidence import (
    project_human_demonstration_segment_visual_transitions,
)
from automation_studio.human_demonstration_semantic_transition_hypothesis import (
    project_human_demonstration_semantic_transition_hypotheses,
)
from automation_studio.human_demonstration_visual_anchor_evidence import (
    HUMAN_DEMONSTRATION_VISUAL_ANCHOR_CONTRACT,
    HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA,
    compute_visual_anchor_record_hash,
    validate_visual_anchor_record,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.nodes.specs import NodeSpec, ParamSpec, RuntimeMapping
from automation_studio import human_demonstration_cross_episode_alignment_evidence as hd8a
from automation_studio import human_demonstration_cross_episode_recurrent_pattern_evidence as hd8b
from automation_studio import human_demonstration_cross_episode_recurrence_consolidation_evidence as hd8c
from automation_studio import human_demonstration_stable_recurrence_core_evidence as hd9a
from automation_studio import human_demonstration_supervised_semantic_grounding_evidence as hd9b
from automation_studio import supervised_typed_semantic_transition_proposal as hd9c
from automation_studio import supervised_semantic_state_predicate_proposal as hd9d
from automation_studio import supervised_semantic_state_pair_recurrence_evidence as hd9e
from automation_studio import supervised_semantic_precondition_effect_signature_proposal as hd9f
from automation_studio import supervised_transition_support_semantic_effect_correspondence_evidence as hd9g
from automation_studio import supervised_correspondence_contrast_counterevidence as hd9h
from automation_studio import supervised_semantic_capability_boundary_hypothesis as hd9i
from tests.test_dr1_action_realization_seam import _ground_hd9i_projection
from tests.test_hd9c_supervised_typed_semantic_transition_proposal import _sha, _write_image


def _build_hd7_with_episode(
    tmp_path: Path,
    *,
    tag: str,
    raw_events: list[dict],
    image_specs: list[tuple[int, int, int, int] | None] | None = None,
    offsets: list[int] | None = None,
    phases: list[str] | None = None,
    environment_ref: str | None = None,
    scene_states: list[dict] | None = None,
) -> tuple[dict, dict]:
    root = tmp_path / tag
    root.mkdir(parents=True)
    square = (8, 8, 22, 20)
    image_specs = list(image_specs) if image_specs is not None else [None, square]
    offsets = list(offsets) if offsets is not None else [0, 1000]
    phases = list(phases) if phases is not None else ["before", "after"]
    if not (len(image_specs) == len(offsets) == len(phases)):
        raise ValueError("DR2_TEST_SCENE_PROFILE_LENGTH_MISMATCH")
    scene_states = (
        list(scene_states)
        if scene_states is not None
        else [
            {"fresh": True, "facts": {"stage": "steady"}, "entities": []}
            for _ in offsets
        ]
    )
    if len(scene_states) != len(offsets):
        raise ValueError("DR2_TEST_SCENE_STATE_LENGTH_MISMATCH")

    paths: list[Path] = []
    anchors = []
    for index, (image_square, offset, phase) in enumerate(zip(image_specs, offsets, phases)):
        path = root / f"anchor_{index}.png"
        _write_image(path, square=image_square)
        paths.append(path)
        anchors.append(
            make_scene_anchor(
                sequence=index,
                offset_ms=offset,
                phase=phase,
                scene_state_id=f"scene.{tag}.{index}",
                scene_state=scene_states[index],
            )
        )

    episode = build_human_demonstration_episode(
        episode_id=f"dr2.fixture.{tag}",
        session_id=f"dr2.fixture.session.{tag}",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=10_000 + len(tag) * 100,
        ended_at_ms=11_000 + len(tag) * 100,
        environment_ref=str(environment_ref or f"fixture.environment.{tag}"),
        window_binding_ref="fixture.window",
        input_events=raw_events,
        scene_anchors=anchors,
        artifact_hashes=[_sha(path) for path in paths],
        recorded_at_ms=20_000 + len(tag) * 100,
    )

    visual_anchors = []
    for index, (scene, path) in enumerate(zip(anchors, paths)):
        visual_anchors.append(
            {
                "anchor_sequence": index,
                "offset_ms": int(scene["offset_ms"]),
                "phase": str(scene["phase"]),
                "scene_state_id": str(scene["scene_state_id"]),
                "scene_state_hash": str(scene["scene_state_hash"]),
                "artifact_sha256": _sha(path),
                "artifact_relative_path": path.name,
                "artifact_byte_size": path.stat().st_size,
                "artifact_width": 64,
                "artifact_height": 48,
                "artifact_mime_type": "image/png",
                "artifact_role": "foreground_window",
                "source_artifact_id": f"fixture.visual.{tag}.{index}",
                "source_frame_manifest": {"frame_id": f"frame:{tag}:{index}"},
                "source_region_screen": {
                    "left": 0,
                    "top": 0,
                    "right": 64,
                    "bottom": 48,
                    "width": 64,
                    "height": 48,
                },
                "source_region_frame": {
                    "left": 0,
                    "top": 0,
                    "right": 64,
                    "bottom": 48,
                    "width": 64,
                    "height": 48,
                },
                "identity_fields_compared": ["frame_id"],
                "scene_visual_identity_proven": True,
            }
        )
    visual_record = {
        "schema": HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_VISUAL_ANCHOR_CONTRACT,
        "source_episode_id": episode["episode_id"],
        "source_episode_content_hash": episode["content_hash"],
        "anchor_evidence": visual_anchors,
        "recorded_at_ms": 30_000 + len(tag) * 100,
        "visual_pixels_are_semantic_state": False,
        "causal_attribution_claimed": False,
        "capability_candidate_formed": False,
        "capability_induction_performed": False,
        "registry_mutated": False,
        "blueprint_materialized": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "second_capture_producer": False,
        "input_observed": False,
        "input_dispatched": False,
    }
    visual_record["content_hash"] = compute_visual_anchor_record_hash(visual_record)
    visual_record = validate_visual_anchor_record(visual_record)
    segmentation = project_human_demonstration_segments(episode)
    transition = project_human_demonstration_segment_transitions(episode, segmentation)
    visual_transition = project_human_demonstration_segment_visual_transitions(
        episode,
        segmentation,
        transition,
        visual_record,
        visual_artifact_root=root,
    )
    return (
        project_human_demonstration_semantic_transition_hypotheses(
            transition, visual_transition
        ),
        episode,
    )


def _manual_hd9b_custom(
    tmp_path: Path,
    *,
    prefix: str,
    event_factory,
    before: str,
    after: str,
    label: str,
    environment_ref: str | None = None,
    scene_state_factory=None,
) -> tuple[dict, list[dict]]:
    hd7_sources: list[dict] = []
    episodes: list[dict] = []
    for suffix_index, suffix in enumerate(("a", "bb", "ccc")):
        raw_events = event_factory(prefix, suffix_index)
        source, episode = _build_hd7_with_episode(
            tmp_path,
            tag=f"{prefix}-{suffix}",
            raw_events=raw_events,
            environment_ref=environment_ref,
            scene_states=(
                scene_state_factory(prefix, suffix_index)
                if callable(scene_state_factory)
                else None
            ),
        )
        hd7_sources.append(source)
        episodes.append(episode)
    aligned = hd8a.project_human_demonstration_cross_episode_alignment_evidence(hd7_sources)
    recurrent = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(aligned)
    consolidated = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(recurrent)
    stable = hd9a.project_human_demonstration_stable_recurrence_core_evidence(consolidated)
    assert stable["stable_recurrence_core_candidate_count"] == 1
    review = hd9b.prepare_human_demonstration_supervised_semantic_grounding_review(stable)
    review["human_review_completed"] = True
    item = review["review_items"][0]
    item["review_disposition"] = "grounded"
    item["human_semantic_label"] = label
    item["human_transition_description"] = f"The reviewed interface changes from {before} to {after}."
    item["human_before_state_description"] = before
    item["human_after_state_description"] = after
    item["human_notes"] = "Explicit human wording for DR2 primitive mapping fixture."
    projection = hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(
        stable, review
    )
    return projection, episodes


def _manual_hd9b_with_one_structurally_dominated_member_ambiguity(
    tmp_path: Path,
    *,
    prefix: str,
    before: str,
    after: str,
    label: str,
) -> tuple[dict, list[dict]]:
    hd7_sources: list[dict] = []
    episodes: list[dict] = []
    for suffix_index, suffix in enumerate(("a", "bb", "ccc")):
        if suffix_index == 2:
            # Live-product shape: one unrelated atomic press occurs before the
            # demonstrated press, while an intermediate unchanged visual anchor
            # proves only the later press carries the transition.  HD7/HD9A then
            # preserve one interaction_atom plus one broader activity_window with
            # the same support signature.  DR2 may select the unique atomic member
            # only because it is strictly contained by the broader window.
            raw_events = [
                {
                    "sequence": 0,
                    "offset_ms": 100,
                    "device": "keyboard",
                    "action": "key_down",
                    "control": "VK_X",
                },
                {
                    "sequence": 1,
                    "offset_ms": 140,
                    "device": "keyboard",
                    "action": "key_up",
                    "control": "VK_X",
                },
                {
                    "sequence": 2,
                    "offset_ms": 500,
                    "device": "keyboard",
                    "action": "key_down",
                    "control": "VK_O",
                },
                {
                    "sequence": 3,
                    "offset_ms": 540,
                    "device": "keyboard",
                    "action": "key_up",
                    "control": "VK_O",
                },
            ]
            source, episode = _build_hd7_with_episode(
                tmp_path,
                tag=f"{prefix}-{suffix}",
                raw_events=raw_events,
                image_specs=[None, None, (8, 8, 22, 20)],
                offsets=[0, 300, 1000],
                phases=["before", "during", "after"],
            )
        else:
            source, episode = _build_hd7_with_episode(
                tmp_path,
                tag=f"{prefix}-{suffix}",
                raw_events=[
                    {
                        "sequence": 0,
                        "offset_ms": 500,
                        "device": "keyboard",
                        "action": "key_down",
                        "control": "VK_O",
                    },
                    {
                        "sequence": 1,
                        "offset_ms": 540,
                        "device": "keyboard",
                        "action": "key_up",
                        "control": "VK_O",
                    },
                ],
            )
        hd7_sources.append(source)
        episodes.append(episode)

    aligned = hd8a.project_human_demonstration_cross_episode_alignment_evidence(hd7_sources)
    recurrent = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(aligned)
    consolidated = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(recurrent)
    stable = hd9a.project_human_demonstration_stable_recurrence_core_evidence(consolidated)
    assert stable["stable_recurrence_core_candidate_count"] == 1
    core = stable["stable_recurrence_core_candidates"][0]
    assert core["within_episode_member_identity_ambiguous"] is True
    ambiguous_options = [
        item for item in core["episode_member_options"] if not bool(item["member_identity_resolved"])
    ]
    assert len(ambiguous_options) == 1
    assert int(ambiguous_options[0]["member_hypothesis_option_count"]) == 2

    review = hd9b.prepare_human_demonstration_supervised_semantic_grounding_review(stable)
    review["human_review_completed"] = True
    item = review["review_items"][0]
    item["review_disposition"] = "grounded"
    item["human_semantic_label"] = label
    item["human_transition_description"] = f"The reviewed interface changes from {before} to {after}."
    item["human_before_state_description"] = before
    item["human_after_state_description"] = after
    item["human_notes"] = "Explicit human wording for DR2 dominated-member ambiguity fixture."
    projection = hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(
        stable, review
    )
    return projection, episodes


def _grounded_with_one_structurally_dominated_member_ambiguity(
    tmp_path: Path,
) -> tuple[dict, str, HumanDemonstrationEpisodeSnapshot]:
    hd9b_sources: list[dict] = []
    episodes: list[dict] = []
    for subject_index in range(3):
        if subject_index == 0:
            source, source_episodes = _manual_hd9b_with_one_structurally_dominated_member_ambiguity(
                tmp_path,
                prefix=f"dominated-subject-{subject_index}",
                before="indicator inactive",
                after="indicator active",
                label="activate_indicator",
            )
        else:
            source, source_episodes = _manual_hd9b_custom(
                tmp_path,
                prefix=f"dominated-subject-{subject_index}",
                event_factory=_keyboard_events("VK_O"),
                before="indicator inactive",
                after="indicator active",
                label="activate_indicator",
            )
        hd9b_sources.append(source)
        episodes.extend(source_episodes)

    hd9d_sources = []
    for source in hd9b_sources:
        typed = hd9c.project_supervised_typed_semantic_transition_proposals(
            manual_hd9b_projections=[source]
        )
        hd9d_sources.append(hd9d.project_supervised_semantic_state_predicate_proposals([typed]))
    recurrence = hd9e.project_supervised_semantic_state_pair_recurrence_evidence(hd9d_sources)
    signatures = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([recurrence])
    correspondence = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence(
        [signatures]
    )
    contrast = hd9h.project_supervised_correspondence_contrast_counterevidence([correspondence])
    hd9i_projection = hd9i.project_supervised_semantic_capability_boundary_hypotheses([contrast])
    projection, resolution_id = _ground_hd9i_projection(
        hd9i_projection,
        prefix="dominated",
        semantic_role="indicator",
        scene_path="ui.indicator.active",
        environment_contract_id="env.fixture.indicator",
    )
    snapshot = HumanDemonstrationEpisodeSnapshot(
        repository_revision=1,
        records=tuple(episodes),
        state_hash="sha256:" + "2" * 64,
    )
    return projection, resolution_id, snapshot



def _manual_hd9b_with_terminal_control_member_ambiguity(
    tmp_path: Path,
    *,
    prefix: str,
    before: str,
    after: str,
    label: str,
    full_completion_release_peer_atoms: bool = False,
) -> tuple[dict, list[dict]]:
    hd7_sources: list[dict] = []
    episodes: list[dict] = []
    for suffix_index, suffix in enumerate(("a", "bb", "ccc")):
        if suffix_index == 2:
            # Live product shape: the demonstrated key press happens first, then a
            # terminal UI-control hotkey press lands in the same recording before
            # commit. Sparse visual sampling can make HD7 preserve later atomic
            # presses plus a broader activity window containing the demonstrated
            # press. DR2 may recover the earlier press only when cross-observation
            # recurrence makes it the unique control common to every independent
            # observation.
            raw_events = [
                {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_O"},
                {"sequence": 1, "offset_ms": 140, "device": "keyboard", "action": "key_up", "control": "VK_O"},
            ]
            if full_completion_release_peer_atoms:
                raw_events.extend([
                    {"sequence": 2, "offset_ms": 500, "device": "keyboard", "action": "key_down", "control": "VK_CONTROL"},
                    {"sequence": 3, "offset_ms": 510, "device": "keyboard", "action": "key_down", "control": "VK_MENU"},
                    {"sequence": 4, "offset_ms": 520, "device": "keyboard", "action": "key_down", "control": "VK_SHIFT"},
                    {"sequence": 5, "offset_ms": 530, "device": "keyboard", "action": "key_down", "control": "VK_F10"},
                    {"sequence": 6, "offset_ms": 550, "device": "keyboard", "action": "key_up", "control": "VK_F10"},
                    {"sequence": 7, "offset_ms": 560, "device": "keyboard", "action": "key_up", "control": "VK_SHIFT"},
                    {"sequence": 8, "offset_ms": 570, "device": "keyboard", "action": "key_up", "control": "VK_MENU"},
                    {"sequence": 9, "offset_ms": 580, "device": "keyboard", "action": "key_up", "control": "VK_CONTROL"},
                ])
            else:
                raw_events.extend([
                    {"sequence": 2, "offset_ms": 500, "device": "keyboard", "action": "key_down", "control": "VK_F10"},
                    {"sequence": 3, "offset_ms": 540, "device": "keyboard", "action": "key_up", "control": "VK_F10"},
                ])
            source, episode = _build_hd7_with_episode(
                tmp_path,
                tag=f"{prefix}-{suffix}",
                raw_events=raw_events,
                image_specs=[None, None, (8, 8, 22, 20)],
                offsets=[0, 300, 1000],
                phases=["before", "during", "after"],
            )
        else:
            source, episode = _build_hd7_with_episode(
                tmp_path,
                tag=f"{prefix}-{suffix}",
                raw_events=_keyboard_events("VK_O")(prefix, suffix_index),
            )
        hd7_sources.append(source)
        episodes.append(episode)

    aligned = hd8a.project_human_demonstration_cross_episode_alignment_evidence(hd7_sources)
    recurrent = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(aligned)
    consolidated = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(recurrent)
    stable = hd9a.project_human_demonstration_stable_recurrence_core_evidence(consolidated)
    assert stable["stable_recurrence_core_candidate_count"] == 1
    review = hd9b.prepare_human_demonstration_supervised_semantic_grounding_review(stable)
    review["human_review_completed"] = True
    item = review["review_items"][0]
    item["review_disposition"] = "grounded"
    item["human_semantic_label"] = label
    item["human_transition_description"] = f"The reviewed interface changes from {before} to {after}."
    item["human_before_state_description"] = before
    item["human_after_state_description"] = after
    item["human_notes"] = "Explicit human wording for DR2 terminal-control contamination fixture."
    projection = hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(stable, review)
    return projection, episodes


def _grounded_with_terminal_control_member_ambiguity(
    tmp_path: Path,
    *,
    full_completion_release_peer_atoms: bool = False,
) -> tuple[dict, str, HumanDemonstrationEpisodeSnapshot]:
    hd9b_sources: list[dict] = []
    episodes: list[dict] = []
    for subject_index in range(3):
        if subject_index == 0:
            source, source_episodes = _manual_hd9b_with_terminal_control_member_ambiguity(
                tmp_path,
                prefix=f"terminal-control-subject-{subject_index}",
                before="indicator inactive",
                after="indicator active",
                label="activate_indicator",
                full_completion_release_peer_atoms=full_completion_release_peer_atoms,
            )
        else:
            source, source_episodes = _manual_hd9b_custom(
                tmp_path,
                prefix=f"terminal-control-subject-{subject_index}",
                event_factory=_keyboard_events("VK_O"),
                before="indicator inactive",
                after="indicator active",
                label="activate_indicator",
            )
        hd9b_sources.append(source)
        episodes.extend(source_episodes)

    hd9d_sources = []
    for source in hd9b_sources:
        typed = hd9c.project_supervised_typed_semantic_transition_proposals(manual_hd9b_projections=[source])
        hd9d_sources.append(hd9d.project_supervised_semantic_state_predicate_proposals([typed]))
    recurrence = hd9e.project_supervised_semantic_state_pair_recurrence_evidence(hd9d_sources)
    signatures = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([recurrence])
    correspondence = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([signatures])
    contrast = hd9h.project_supervised_correspondence_contrast_counterevidence([correspondence])
    hd9i_projection = hd9i.project_supervised_semantic_capability_boundary_hypotheses([contrast])
    projection, resolution_id = _ground_hd9i_projection(
        hd9i_projection,
        prefix="terminal-control",
        semantic_role="indicator",
        scene_path="ui.indicator.active",
        environment_contract_id="env.fixture.indicator",
    )
    snapshot = HumanDemonstrationEpisodeSnapshot(repository_revision=1, records=tuple(episodes), state_hash="sha256:" + "3" * 64)
    return projection, resolution_id, snapshot

def _grounded_custom(
    tmp_path: Path,
    *,
    prefix: str,
    semantic_role: str,
    event_factory,
    environment_ref: str | None = None,
    scene_state_factory=None,
) -> tuple[dict, str, HumanDemonstrationEpisodeSnapshot]:
    hd9b_sources: list[dict] = []
    episodes: list[dict] = []
    for subject_index in range(3):
        source, source_episodes = _manual_hd9b_custom(
            tmp_path,
            prefix=f"{prefix}-subject-{subject_index}",
            event_factory=event_factory,
            before=f"{semantic_role} before",
            after=f"{semantic_role} after",
            label=f"{prefix}_manual_label_{subject_index}",
            environment_ref=environment_ref,
            scene_state_factory=scene_state_factory,
        )
        hd9b_sources.append(source)
        episodes.extend(source_episodes)

    hd9d_sources = []
    for source in hd9b_sources:
        typed = hd9c.project_supervised_typed_semantic_transition_proposals(
            manual_hd9b_projections=[source]
        )
        hd9d_sources.append(hd9d.project_supervised_semantic_state_predicate_proposals([typed]))
    recurrence = hd9e.project_supervised_semantic_state_pair_recurrence_evidence(hd9d_sources)
    signatures = hd9f.project_supervised_semantic_precondition_effect_signature_proposals(
        [recurrence]
    )
    correspondence = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence(
        [signatures]
    )
    contrast = hd9h.project_supervised_correspondence_contrast_counterevidence(
        [correspondence]
    )
    hd9i_projection = hd9i.project_supervised_semantic_capability_boundary_hypotheses(
        [contrast]
    )
    projection, resolution_id = _ground_hd9i_projection(
        hd9i_projection,
        prefix=prefix,
        semantic_role=semantic_role,
        scene_path=f"ui.{semantic_role}.state",
        environment_contract_id=f"env.fixture.{semantic_role}",
    )
    snapshot = HumanDemonstrationEpisodeSnapshot(
        repository_revision=1,
        records=tuple(episodes),
        state_hash="sha256:" + "1" * 64,
    )
    return projection, resolution_id, snapshot


def _keyboard_events(control: str):
    def factory(_prefix: str, _index: int) -> list[dict]:
        return [
            {
                "sequence": 0,
                "offset_ms": 100,
                "device": "keyboard",
                "action": "key_down",
                "control": control,
            },
            {
                "sequence": 1,
                "offset_ms": 140,
                "device": "keyboard",
                "action": "key_up",
                "control": control,
            },
        ]

    return factory


def _keyboard_events_with_manual_completion_chord(control: str):
    def factory(_prefix: str, _index: int) -> list[dict]:
        # Product-live shape: the demonstrated key is followed by the system-wide
        # Manual Learning completion chord while the exact target stays foreground.
        # WM_HOTKEY may stop observation before releases, so key-down-only suffix
        # is the stricter regression shape.
        return [
            {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": control},
            {"sequence": 1, "offset_ms": 140, "device": "keyboard", "action": "key_up", "control": control},
            {"sequence": 2, "offset_ms": 500, "device": "keyboard", "action": "key_down", "control": "VK_CONTROL"},
            {"sequence": 3, "offset_ms": 520, "device": "keyboard", "action": "key_down", "control": "VK_MENU"},
            {"sequence": 4, "offset_ms": 540, "device": "keyboard", "action": "key_down", "control": "VK_SHIFT"},
            {"sequence": 5, "offset_ms": 560, "device": "keyboard", "action": "key_down", "control": "VK_F10"},
        ]

    return factory


def _mouse_events(*, varying: bool = False):
    def factory(prefix: str, index: int) -> list[dict]:
        # Exact points intentionally vary only when requested; no semantic action/window
        # identity participates in the mapping decision.
        x = 120 + (index if varying else 0) + (1 if varying and "subject-1" in prefix else 0)
        y = 80
        return [
            {
                "sequence": 0,
                "offset_ms": 100,
                "device": "mouse",
                "action": "mouse_down",
                "control": "left",
                "x": x,
                "y": y,
                "coordinate_space": "bound_client",
            },
            {
                "sequence": 1,
                "offset_ms": 140,
                "device": "mouse",
                "action": "mouse_up",
                "control": "left",
                "x": x,
                "y": y,
                "coordinate_space": "bound_client",
            },
        ]

    return factory


def _bc2_position(prefix: str, index: int) -> tuple[int, int]:
    subject = 0
    marker = "subject-"
    if marker in prefix:
        tail = prefix.split(marker, 1)[1]
        digits = ""
        for char in tail:
            if not char.isdigit():
                break
            digits += char
        subject = int(digits or 0)
    return 100 + subject * 70 + index * 24, 70 + subject * 9


def _moving_scene_target_click_events(*, target_id_variant: bool = False):
    del target_id_variant

    def factory(prefix: str, index: int) -> list[dict]:
        target_x, target_y = _bc2_position(prefix, index)
        x, y = target_x + 8, target_y + 4
        return [
            {
                "sequence": 0,
                "offset_ms": 100,
                "device": "mouse",
                "action": "mouse_down",
                "control": "left",
                "x": x,
                "y": y,
                "coordinate_space": "bound_client",
            },
            {
                "sequence": 1,
                "offset_ms": 140,
                "device": "mouse",
                "action": "mouse_up",
                "control": "left",
                "x": x,
                "y": y,
                "coordinate_space": "bound_client",
            },
        ]

    return factory


def _moving_scene_target_states(*, vary_target_id: bool = False):
    def factory(prefix: str, index: int) -> list[dict]:
        target_x, target_y = _bc2_position(prefix, index)
        target_id = (
            f"ui.bc2.target.{index}"
            if vary_target_id
            else "ui.bc2.stable_visual_target"
        )

        def scene(anchor_index: int) -> dict:
            return {
                "schema_version": "scene_state_v0_1",
                "fresh": True,
                "frame_id": f"frame:{prefix}:{index}:{anchor_index}",
                "coordinate_space": "window_client",
                "entities": [
                    {
                        "entity_id": target_id,
                        "role": "target",
                        "visible": True,
                        "confidence": 0.99,
                        "position": {"x": target_x, "y": target_y},
                        "evidence_ids": [
                            f"evidence:{target_id}:{prefix}:{index}:{anchor_index}"
                        ],
                    }
                ],
                "navigation": {
                    "target_id": target_id,
                    "target_track_id": f"track:{prefix}:{index}",
                    "target_visible": True,
                    "target_position": {"x": target_x, "y": target_y},
                    "evidence_ids": [
                        f"evidence:{target_id}:{prefix}:{index}:{anchor_index}"
                    ],
                },
                "facts": {"stage": "steady"},
                "perception": {
                    "scene_state_consumes_only_accepted_resolved_evidence": True,
                    "frame_manifest": {
                        "frame_id": f"frame:{prefix}:{index}:{anchor_index}",
                        "coordinate_space": "window_client",
                    },
                },
            }

        return [scene(0), scene(1)]

    return factory


def _hotkey_events():
    def factory(_prefix: str, _index: int) -> list[dict]:
        return [
            {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_CONTROL"},
            {"sequence": 1, "offset_ms": 120, "device": "keyboard", "action": "key_down", "control": "VK_S"},
            {"sequence": 2, "offset_ms": 160, "device": "keyboard", "action": "key_up", "control": "VK_S"},
            {"sequence": 3, "offset_ms": 180, "device": "keyboard", "action": "key_up", "control": "VK_CONTROL"},
        ]

    return factory


def _key_sequence_events():
    def factory(_prefix: str, _index: int) -> list[dict]:
        return [
            {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_A"},
            {"sequence": 1, "offset_ms": 140, "device": "keyboard", "action": "key_up", "control": "VK_A"},
            {"sequence": 2, "offset_ms": 220, "device": "keyboard", "action": "key_down", "control": "VK_B"},
            {"sequence": 3, "offset_ms": 260, "device": "keyboard", "action": "key_up", "control": "VK_B"},
        ]

    return factory


def _drag_events(*, varying_end: bool = False):
    def factory(prefix: str, index: int) -> list[dict]:
        end_x = 180 + (index if varying_end else 0)
        if varying_end and "subject-1" in prefix:
            end_x += 2
        return [
            {
                "sequence": 0,
                "offset_ms": 100,
                "device": "mouse",
                "action": "mouse_down",
                "control": "left",
                "x": 100,
                "y": 80,
                "coordinate_space": "bound_client",
            },
            {
                "sequence": 1,
                "offset_ms": 125,
                "device": "mouse",
                "action": "mouse_move",
                "control": "",
                "x": 125,
                "y": 92,
                "coordinate_space": "bound_client",
            },
            {
                "sequence": 2,
                "offset_ms": 150,
                "device": "mouse",
                "action": "mouse_move",
                "control": "",
                "x": 155,
                "y": 105,
                "coordinate_space": "bound_client",
            },
            {
                "sequence": 3,
                "offset_ms": 190,
                "device": "mouse",
                "action": "mouse_up",
                "control": "left",
                "x": end_x,
                "y": 120,
                "coordinate_space": "bound_client",
            },
        ]

    return factory


def _services():
    realization = ActionRealizationService([HumanDemonstrationActionRealizationProvider()])
    mapping = ActionRealizationPrimitiveMappingService(
        default_registry(), [HumanDemonstrationPrimitiveMapper()]
    )
    return realization, mapping


def _map_fixture(projection: dict, resolution_id: str, snapshot: HumanDemonstrationEpisodeSnapshot):
    realization, mapping = _services()
    candidate = realization.realize(
        source_kind="human_demonstration",
        source_payload={"projection": projection, "resolution_id": resolution_id},
    ).candidates[0]
    return mapping.map_candidate(
        candidate=candidate,
        source_payload={
            "projection": projection,
            "resolution_id": resolution_id,
            "episode_snapshot": snapshot,
        },
    ).to_dict()


def test_dr2_real_repository_snapshot_thaws_deeply_immutable_episode_json_before_validation(tmp_path: Path) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path / "fixture",
        prefix="repository-snapshot",
        semantic_role="toggle_widget",
        event_factory=_keyboard_events("VK_A"),
    )
    store = HumanDemonstrationEpisodeEvidenceStore(tmp_path / "episodes")
    revision = 0
    for record in snapshot.records:
        store.append(record, expected_repository_revision=revision)
        revision += 1

    product_snapshot = store.snapshot()
    assert isinstance(product_snapshot.records[0]["input_events"], tuple)
    assert isinstance(product_snapshot.records[0]["scene_anchors"], tuple)

    result = _map_fixture(projection, resolution_id, product_snapshot)
    assert result["ready_for_blueprint_draft"] is True
    assert result["mapped_count"] == 1
    assert result["mappings"][0]["primitive_family"] == "keyboard_press"


def test_dr2_keyboard_press_maps_exact_human_evidence_to_generic_keypress_nodespec(tmp_path: Path) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path,
        prefix="keyboard",
        semantic_role="toggle_widget",
        event_factory=_keyboard_events("VK_A"),
    )
    result = _map_fixture(projection, resolution_id, snapshot)
    assert result["contract"] == ACTION_REALIZATION_PRIMITIVE_MAPPING_CONTRACT
    assert result["ready_for_blueprint_draft"] is True
    assert result["mapped_count"] == 1
    mapping = result["mappings"][0]
    assert mapping["mapping_status"] == MAPPING_STATUS_MAPPED
    assert mapping["primitive_family"] == "keyboard_press"
    fragment = mapping["fragment"]
    assert [(node["nodespec_id"], node["runtime_op"]) for node in fragment["nodes"]] == [
        ("input.key_press", "key_press")
    ]
    assert fragment["nodes"][0]["params"] == {"key": "a", "duration": 0.0}
    assert fragment["evidence_summary"]["independent_observation_count"] == 9
    assert fragment["evidence_summary"]["observed_hold_duration_ms_min"] == 40
    assert fragment["evidence_summary"]["duration_param_source"].startswith("nodespec_default")
    assert mapping["nodespec_selection_performed"] is True
    assert mapping["param_mapping_performed"] is True
    for key in (
        "blueprint_materialized",
        "runtime_plan_constructed",
        "runner_invoked",
        "capture_authority",
        "input_authority",
        "execution_authority",
        "registry_mutated",
        "admission_performed",
    ):
        assert result[key] is False


def test_dr2_resident_manual_completion_chord_is_control_plane_not_demonstrated_action(
    tmp_path: Path,
) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path,
        prefix="manual-control-chord",
        semantic_role="open_hatch",
        event_factory=_keyboard_events_with_manual_completion_chord("VK_P"),
        environment_ref="resident.learning.manual",
    )
    raw_controls = [
        str(event["control"])
        for record in snapshot.records
        for event in record["input_events"]
    ]
    assert "VK_F10" in raw_controls
    assert "VK_CONTROL" in raw_controls

    result = _map_fixture(projection, resolution_id, snapshot)
    assert result["ready_for_blueprint_draft"] is True
    assert result["mapped_count"] == 1
    mapping = result["mappings"][0]
    assert mapping["primitive_family"] == "keyboard_press"
    assert mapping["fragment"]["nodes"][0]["params"]["key"] == "p"
    assert mapping["fragment"]["evidence_summary"]["manual_completion_control_event_count_excluded"] > 0
    assert mapping["provenance"]["manual_completion_control_exclusion_performed"] is True
    assert any(
        str(ref).startswith("dr2.manual_completion_control_exclusion:")
        for ref in mapping["evidence_refs"]
    )


def test_dr2_structurally_dominated_activity_window_ambiguity_resolves_to_unique_atomic_interaction(
    tmp_path: Path,
) -> None:
    projection, resolution_id, snapshot = _grounded_with_one_structurally_dominated_member_ambiguity(
        tmp_path
    )
    result = _map_fixture(projection, resolution_id, snapshot)
    assert result["ready_for_blueprint_draft"] is True
    assert result["mapped_count"] == 1
    mapping = result["mappings"][0]
    assert mapping["primitive_family"] == "keyboard_press"
    assert mapping["fragment"]["nodes"][0]["params"]["key"] == "o"
    assert any(
        ref.startswith("dr2.structural_member_disambiguation:")
        for ref in mapping["evidence_refs"]
    )


def test_dr2_terminal_control_contamination_uses_unique_cross_observation_keyboard_consensus(
    tmp_path: Path,
) -> None:
    projection, resolution_id, snapshot = _grounded_with_terminal_control_member_ambiguity(tmp_path)
    result = _map_fixture(projection, resolution_id, snapshot)
    assert result["ready_for_blueprint_draft"] is True
    mapping = result["mappings"][0]
    assert mapping["primitive_family"] == "keyboard_press"
    assert mapping["fragment"]["nodes"][0]["params"]["key"] == "o"
    assert mapping["fragment"]["evidence_summary"]["cross_observation_structural_disambiguation_performed"] is True
    assert mapping["provenance"]["cross_observation_structural_disambiguation_performed"] is True


def test_dr2_multiple_peer_atomic_members_defer_to_unique_cross_observation_keyboard_consensus(
    tmp_path: Path,
) -> None:
    projection, resolution_id, snapshot = _grounded_with_terminal_control_member_ambiguity(
        tmp_path,
        full_completion_release_peer_atoms=True,
    )
    result = _map_fixture(projection, resolution_id, snapshot)
    assert result["ready_for_blueprint_draft"] is True
    mapping = result["mappings"][0]
    assert mapping["primitive_family"] == "keyboard_press"
    assert mapping["fragment"]["nodes"][0]["params"]["key"] == "o"
    assert mapping["fragment"]["evidence_summary"]["cross_observation_structural_disambiguation_performed"] is True
    assert mapping["provenance"]["cross_observation_structural_disambiguation_performed"] is True
    assert mapping["provenance"]["fixed_key_rule_used"] is False
    assert mapping["provenance"]["semantic_action_name_rule_used"] is False


def test_dr2_mouse_click_maps_through_target_point_and_connected_action_target(tmp_path: Path) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path,
        prefix="mouse",
        semantic_role="activate_widget",
        event_factory=_mouse_events(),
    )
    result = _map_fixture(projection, resolution_id, snapshot)
    assert result["ready_for_blueprint_draft"] is True
    mapping = result["mappings"][0]
    assert mapping["mapping_status"] == MAPPING_STATUS_MAPPED
    assert mapping["primitive_family"] == "mouse_button_click_exact_point"
    fragment = mapping["fragment"]
    by_id = {node["local_id"]: node for node in fragment["nodes"]}
    assert by_id["target"]["nodespec_id"] == "target.point"
    assert by_id["target"]["params"] == {
        "x": 120,
        "y": 80,
        "coordinate_space": "window_client",
        "source_label": "human_demonstration_exact_point",
    }
    assert by_id["action"]["nodespec_id"] == "input.mouse_click"
    assert by_id["action"]["params"] == {
        "target_mode": "connected_action_target",
        "button": "left",
    }
    assert {
        (item["source_local_id"], item["source_port"], item["target_local_id"], item["target_port"])
        for item in fragment["connections"]
    } == {
        ("target", "success", "action", "exec_in"),
        ("target", "target", "action", "target"),
    }
    assert fragment["evidence_summary"]["semantic_target_inferred_from_coordinates"] is False
    assert fragment["evidence_summary"]["coordinate_averaging_performed"] is False


def test_bc1_grouped_hotkey_maps_to_existing_generic_hotkey_nodespec_without_macro_replay(
    tmp_path: Path,
) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path / "hotkey",
        prefix="bc1-hotkey",
        semantic_role="save_panel",
        event_factory=_hotkey_events(),
    )
    result = _map_fixture(projection, resolution_id, snapshot)
    assert result["ready_for_blueprint_draft"] is True
    mapping = result["mappings"][0]
    assert mapping["primitive_family"] == "keyboard_hotkey"
    node = mapping["fragment"]["nodes"][0]
    assert node["nodespec_id"] == "input.hotkey"
    assert node["runtime_op"] == "hotkey"
    assert node["params"] == {"keys": "ctrl+s"}
    assert mapping["fragment"]["evidence_summary"]["recorded_timing_replayed_as_macro"] is False
    assert mapping["provenance"]["group_selected_by_exact_cross_observation_lifecycle_consensus"] is True


def test_bc1_ordered_keyboard_sequence_maps_to_existing_nodespec_default_timing(
    tmp_path: Path,
) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path / "sequence",
        prefix="bc1-sequence",
        semantic_role="advance_panel",
        event_factory=_key_sequence_events(),
    )
    result = _map_fixture(projection, resolution_id, snapshot)
    assert result["ready_for_blueprint_draft"] is True
    mapping = result["mappings"][0]
    assert mapping["primitive_family"] == "keyboard_key_sequence"
    node = mapping["fragment"]["nodes"][0]
    assert node["nodespec_id"] == "input.key_sequence"
    assert node["runtime_op"] == "key_sequence"
    assert node["params"]["sequence"] == "a,b"
    assert node["params"]["interval_ms"] == 80
    assert (
        mapping["fragment"]["evidence_summary"]["sequence_interval_param_source"]
        == "existing_nodespec_default_not_inferred_from_demo_timing"
    )
    assert mapping["provenance"]["recorded_macro_replayed"] is False


def test_bc1_mouse_drag_maps_exact_endpoints_to_existing_actiontarget_drag_nodespec(
    tmp_path: Path,
) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path / "drag",
        prefix="bc1-drag",
        semantic_role="move_widget",
        event_factory=_drag_events(),
    )
    result = _map_fixture(projection, resolution_id, snapshot)
    assert result["ready_for_blueprint_draft"] is True
    mapping = result["mappings"][0]
    assert mapping["primitive_family"] == "mouse_drag_exact_points"
    fragment = mapping["fragment"]
    by_id = {node["local_id"]: node for node in fragment["nodes"]}
    assert by_id["from_target"]["nodespec_id"] == "target.point"
    assert by_id["from_target"]["params"]["x"] == 100
    assert by_id["from_target"]["params"]["y"] == 80
    assert by_id["to_target"]["nodespec_id"] == "target.point"
    assert by_id["to_target"]["params"]["x"] == 180
    assert by_id["to_target"]["params"]["y"] == 120
    assert by_id["action"]["nodespec_id"] == "input.drag_target"
    assert by_id["action"]["params"] == {"button": "left", "duration_ms": 300}
    assert fragment["evidence_summary"]["intermediate_motion_path_replayed"] is False
    assert fragment["evidence_summary"]["coordinate_averaging_performed"] is False
    assert fragment["evidence_summary"]["semantic_target_inferred_from_coordinates"] is False


def test_bc1_mouse_drag_endpoint_variance_still_requires_future_target_abstraction(
    tmp_path: Path,
) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path / "drag-vary",
        prefix="bc1-drag-vary",
        semantic_role="move_widget",
        event_factory=_drag_events(varying_end=True),
    )
    result = _map_fixture(projection, resolution_id, snapshot)
    assert result["ready_for_blueprint_draft"] is False
    mapping = result["mappings"][0]
    assert mapping["mapping_status"] == MAPPING_STATUS_AMBIGUOUS
    assert mapping["fragment"] is None
    assert mapping["diagnostics"] == [
        "DR2_HD_MOUSE_DRAG_TARGET_VARIANCE_REQUIRES_TARGET_ABSTRACTION"
    ]
    assert mapping["provenance"]["coordinate_averaging_performed"] is False
    assert mapping["provenance"]["recorded_macro_replayed"] is False


def test_bc2_varying_click_coordinates_map_only_through_same_existing_scene_target_identity(
    tmp_path: Path,
) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path / "bc2",
        prefix="bc2-moving",
        semantic_role="activate_moving_target",
        event_factory=_moving_scene_target_click_events(),
        scene_state_factory=_moving_scene_target_states(),
    )
    result = _map_fixture(projection, resolution_id, snapshot)
    assert result["ready_for_blueprint_draft"] is True
    mapping = result["mappings"][0]
    assert mapping["mapping_status"] == MAPPING_STATUS_MAPPED
    assert mapping["primitive_family"] == "mouse_button_click_scene_target"
    fragment = mapping["fragment"]
    by_id = {node["local_id"]: node for node in fragment["nodes"]}
    assert by_id["scene"]["nodespec_id"] == "orchestrator.scene_state_source"
    assert by_id["scene"]["params"] == {"required_fresh": True}
    assert by_id["target"]["nodespec_id"] == "target.from_scene_state"
    assert by_id["target"]["params"] == {
        "navigation_path": "navigation.target_position",
        "require_visible": True,
        "require_fresh": True,
        "expected_target_id": "ui.bc2.stable_visual_target",
        "offset_x": 8,
        "offset_y": 4,
    }
    assert by_id["action"]["nodespec_id"] == "input.mouse_click"
    assert by_id["action"]["params"] == {
        "target_mode": "connected_action_target",
        "button": "left",
    }
    assert fragment["evidence_summary"]["target_position_changed_across_demonstrations"] is True
    assert fragment["evidence_summary"]["coordinate_averaging_performed"] is False
    assert fragment["evidence_summary"]["new_recognition_performed"] is False
    assert mapping["provenance"]["stable_target_identity_source"] == (
        "existing_scene_state_navigation.target_id"
    )
    assert mapping["provenance"]["recognition_authority_added"] is False


def test_bc2_varying_click_coordinates_fail_closed_when_scene_target_identity_is_not_stable(
    tmp_path: Path,
) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path / "bc2-mismatch",
        prefix="bc2-mismatch",
        semantic_role="activate_moving_target",
        event_factory=_moving_scene_target_click_events(),
        scene_state_factory=_moving_scene_target_states(vary_target_id=True),
    )
    result = _map_fixture(projection, resolution_id, snapshot)
    assert result["ready_for_blueprint_draft"] is False
    mapping = result["mappings"][0]
    assert mapping["mapping_status"] == MAPPING_STATUS_AMBIGUOUS
    assert mapping["fragment"] is None
    assert mapping["diagnostics"] == [
        "DR2_HD_MOUSE_TARGET_VARIANCE_REQUIRES_TARGET_ABSTRACTION"
    ]
    assert mapping["provenance"]["no_coordinate_averaging_performed"] is True
    assert mapping["provenance"]["semantic_target_inferred_from_coordinates"] is False


def test_dr2_mouse_coordinate_variance_fails_closed_without_averaging_or_target_inference(tmp_path: Path) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path,
        prefix="mouse-vary",
        semantic_role="activate_widget",
        event_factory=_mouse_events(varying=True),
    )
    result = _map_fixture(projection, resolution_id, snapshot)
    assert result["ready_for_blueprint_draft"] is False
    mapping = result["mappings"][0]
    assert mapping["mapping_status"] == MAPPING_STATUS_AMBIGUOUS
    assert mapping["fragment"] is None
    assert mapping["diagnostics"] == [
        "DR2_HD_MOUSE_TARGET_VARIANCE_REQUIRES_TARGET_ABSTRACTION"
    ]
    assert mapping["provenance"]["no_coordinate_averaging_performed"] is True
    assert mapping["provenance"]["semantic_target_inferred_from_coordinates"] is False


def test_dr2_unknown_recorded_vk_fails_closed_without_guessing(tmp_path: Path) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path,
        prefix="unknown-vk",
        semantic_role="toggle_widget",
        event_factory=_keyboard_events("VK_0xAB"),
    )
    result = _map_fixture(projection, resolution_id, snapshot)
    mapping = result["mappings"][0]
    assert result["ready_for_blueprint_draft"] is False
    assert mapping["mapping_status"] == MAPPING_STATUS_UNMAPPED
    assert mapping["fragment"] is None
    assert mapping["diagnostics"] == ["DR2_HD_KEY_CONTROL_UNSUPPORTED"]


def test_dr2_missing_exact_episode_snapshot_fails_closed(tmp_path: Path) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path,
        prefix="missing-episode",
        semantic_role="toggle_widget",
        event_factory=_keyboard_events("VK_RETURN"),
    )
    shortened = HumanDemonstrationEpisodeSnapshot(
        repository_revision=snapshot.repository_revision,
        records=snapshot.records[:-1],
        state_hash=snapshot.state_hash,
    )
    with pytest.raises(
        ActionRealizationPrimitiveMappingError, match="DR2_HD_EPISODE_EVIDENCE_MISSING"
    ):
        _map_fixture(projection, resolution_id, shortened)


def test_dr2_nodespec_resolution_fails_closed_when_generic_runtime_mapping_is_ambiguous() -> None:
    registry = NodeRegistry()
    for spec_id in ("candidate.a", "candidate.b"):
        registry.register(
            NodeSpec(
                spec_id=spec_id,
                label=spec_id,
                category="fixture",
                params=[ParamSpec("key", "key", "string", default="a")],
                capabilities=["input_action", "keyboard_action"],
                runtime=RuntimeMapping(op="key_press", task_type="action"),
            )
        )
    with pytest.raises(
        ActionRealizationPrimitiveMappingError, match="DR2_NODESPEC_MAPPING_AMBIGUOUS"
    ):
        resolve_unique_nodespec(
            registry,
            runtime_op="key_press",
            required_capabilities=("input_action", "keyboard_action"),
        )


def test_dr2_product_modules_have_no_blueprint_runtime_runner_capture_or_dispatch_imports() -> None:
    root = Path(__file__).resolve().parents[1] / "automation_studio"
    for filename in (
        "action_realization_primitive_mapping.py",
        "human_demonstration_primitive_mapper.py",
    ):
        tree = ast.parse((root / filename).read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(str(node.module or ""))
        assert not any(name.startswith("automation_studio.runtime_plan") for name in imported)
        assert "automation_studio.application_service" not in imported
        assert "automation_studio.product_run_service" not in imported
        assert "automation_studio.capture_backend_v2_runtime" not in imported
        assert "automation_studio.blueprint_v2" not in imported
        assert "automation_studio.blueprint_document" not in imported


def test_dr2_mapper_source_has_no_exam_role_or_fixed_key_branch() -> None:
    path = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "human_demonstration_primitive_mapper.py"
    )
    text = path.read_text(encoding="utf-8")
    assert "open_panel" not in text
    assert "Koyori Human Demonstration Graduation Target" not in text
    assert '== "VK_A"' not in text
    assert '== "VK_O"' not in text
