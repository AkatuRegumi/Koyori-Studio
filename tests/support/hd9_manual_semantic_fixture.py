from __future__ import annotations

"""Reusable single-subject manual HD9B/HD9C fixtures for downstream contract tests.

Ambient GR2 is intentionally a three-independent-session recurrence object and HD9C
expands it into one grounded subject per exact source session.  Generic downstream
cardinality tests therefore must not use one Ambient receipt as a synthetic
"single subject" fixture.  This helper builds a real manual HD9A -> HD9B source,
which remains exactly one grounded subject, while allowing tests to vary the
visual transition-support signature independently from the human semantic words.
"""

from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import tempfile

from PIL import Image, ImageDraw

from automation_studio.human_demonstration_episode_evidence import (
    build_human_demonstration_episode,
    make_scene_anchor,
)
from automation_studio.human_demonstration_episode_segmentation import (
    project_human_demonstration_segments,
)
from automation_studio.human_demonstration_segment_transition_evidence import (
    project_human_demonstration_segment_transitions,
)
from automation_studio.human_demonstration_visual_anchor_evidence import (
    HUMAN_DEMONSTRATION_VISUAL_ANCHOR_CONTRACT,
    HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA,
    compute_visual_anchor_record_hash,
    validate_visual_anchor_record,
)
from automation_studio.human_demonstration_segment_visual_transition_evidence import (
    project_human_demonstration_segment_visual_transitions,
)
from automation_studio.human_demonstration_semantic_transition_hypothesis import (
    project_human_demonstration_semantic_transition_hypotheses,
)
from automation_studio import human_demonstration_cross_episode_alignment_evidence as hd8a
from automation_studio import human_demonstration_cross_episode_recurrent_pattern_evidence as hd8b
from automation_studio import human_demonstration_cross_episode_recurrence_consolidation_evidence as hd8c
from automation_studio import human_demonstration_stable_recurrence_core_evidence as hd9a
from automation_studio import human_demonstration_supervised_semantic_grounding_evidence as hd9b
from automation_studio import supervised_typed_semantic_transition_proposal as hd9c


def _sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _safe_token(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()[:16]




def _subject_slot(subject: str) -> str:
    """Reuse a small deterministic pool of real manual source subjects across tests.

    Test prefixes are diagnostic labels, not part of the downstream cardinality
    contract.  The trailing a/b/c or numeric slot is enough to preserve distinct
    subjects inside one projection while avoiding hundreds of expensive HD2-HD9A
    fixture rebuilds across the suite.
    """
    tail = subject.rsplit("-", 1)[-1]
    if tail in {"a", "b", "c", "d", "same"} or tail.isdigit():
        return tail
    return subject

def _support_square(support_tag: str) -> tuple[int, int, int, int]:
    """Map a behavior-support tag to a stable coarse visual support shape."""
    digest = sha256(("manual-hd9-support:" + support_tag).encode("utf-8")).digest()
    # Keep the rectangle away from edges while varying coarse tile location/size.
    x = 4 + (digest[0] % 28)
    y = 4 + (digest[1] % 18)
    width = 9 + (digest[2] % 12)
    height = 7 + (digest[3] % 10)
    right = min(60, x + width)
    bottom = min(44, y + height)
    return (x, y, right, bottom)


def _write_image(path: Path, *, square: tuple[int, int, int, int] | None) -> None:
    image = Image.new("RGB", (64, 48), (245, 245, 245))
    if square is not None:
        ImageDraw.Draw(image).rectangle(square, fill=(20, 40, 220))
    image.save(path, format="PNG")


def _build_hd7(root: Path, *, episode_tag: str, support_tag: str, ambiguous: bool) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    square = _support_square(support_tag)
    if ambiguous:
        # Two same-shaped supported transitions in one Episode preserve member ambiguity.
        image_specs = [None, square, None]
        offsets = [0, 250, 750]
        phases = ["before", "during", "after"]
        raw_events = [
            {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_A"},
            {"sequence": 1, "offset_ms": 140, "device": "keyboard", "action": "key_up", "control": "VK_A"},
            {"sequence": 2, "offset_ms": 500, "device": "keyboard", "action": "key_down", "control": "VK_D"},
            {"sequence": 3, "offset_ms": 540, "device": "keyboard", "action": "key_up", "control": "VK_D"},
        ]
    else:
        image_specs = [None, square]
        offsets = [0, 1000]
        phases = ["before", "after"]
        raw_events = [
            {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_A"},
            {"sequence": 1, "offset_ms": 140, "device": "keyboard", "action": "key_up", "control": "VK_A"},
        ]

    paths: list[Path] = []
    anchors = []
    for index, (image_square, offset, phase) in enumerate(zip(image_specs, offsets, phases, strict=True)):
        path = root / f"anchor_{index}.png"
        _write_image(path, square=image_square)
        paths.append(path)
        anchors.append(
            make_scene_anchor(
                sequence=index,
                offset_ms=offset,
                phase=phase,
                scene_state_id=f"scene.{episode_tag}.{index}",
                scene_state={"fresh": True, "facts": {"stage": "steady"}, "entities": []},
            )
        )

    stable_time = 10_000 + int(_safe_token(episode_tag)[:6], 16) % 10_000
    episode = build_human_demonstration_episode(
        episode_id=f"manual.hd9.fixture.{episode_tag}",
        session_id=f"manual.hd9.fixture.session.{episode_tag}",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=stable_time,
        ended_at_ms=stable_time + 1000,
        environment_ref=f"fixture.environment.{support_tag}",
        window_binding_ref="fixture.window",
        input_events=raw_events,
        scene_anchors=anchors,
        artifact_hashes=[_sha(path) for path in paths],
        recorded_at_ms=stable_time + 2000,
    )

    visual_anchors = []
    for index, (scene, path) in enumerate(zip(anchors, paths, strict=True)):
        visual_anchors.append({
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
            "source_artifact_id": f"fixture.visual.{episode_tag}.{index}",
            "source_frame_manifest": {"frame_id": f"frame:{episode_tag}:{index}"},
            "source_region_screen": {"left": 0, "top": 0, "right": 64, "bottom": 48, "width": 64, "height": 48},
            "source_region_frame": {"left": 0, "top": 0, "right": 64, "bottom": 48, "width": 64, "height": 48},
            "identity_fields_compared": ["frame_id"],
            "scene_visual_identity_proven": True,
        })
    visual_record = {
        "schema": HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_VISUAL_ANCHOR_CONTRACT,
        "source_episode_id": episode["episode_id"],
        "source_episode_content_hash": episode["content_hash"],
        "anchor_evidence": visual_anchors,
        "recorded_at_ms": stable_time + 3000,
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
    return project_human_demonstration_semantic_transition_hypotheses(transition, visual_transition)


@lru_cache(maxsize=None)
def _manual_hd9a_cached(subject: str, support_tag: str, ambiguous: bool) -> dict:
    base = Path(tempfile.gettempdir()) / "automation_studio_hd9_manual_fixture" / _safe_token(
        f"{subject}|{support_tag}|{int(ambiguous)}"
    )
    projections = [
        _build_hd7(base / tag, episode_tag=f"{subject}.{tag}", support_tag=support_tag, ambiguous=ambiguous)
        for tag in ("a", "bb", "ccc")
    ]
    aligned = hd8a.project_human_demonstration_cross_episode_alignment_evidence(projections)
    recurrent = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(aligned)
    consolidated = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(recurrent)
    source = hd9a.project_human_demonstration_stable_recurrence_core_evidence(consolidated)
    if source["stable_recurrence_core_candidate_count"] != 1:
        raise AssertionError(
            f"manual HD9 fixture expected one stable core, got {source['stable_recurrence_core_candidate_count']}"
        )
    return source


def manual_hd9b_projection(
    *,
    subject: str,
    receipt_tag: str,
    support_tag: str = "default",
    before: str = "Inventory panel is closed.",
    after: str = "Inventory panel is visible.",
    label: str = "inventory_visibility_change",
    disposition: str = "grounded",
    ambiguous: bool = False,
) -> dict:
    source = deepcopy(_manual_hd9a_cached(_subject_slot(subject), support_tag, ambiguous))
    review = hd9b.prepare_human_demonstration_supervised_semantic_grounding_review(source)
    review["human_review_completed"] = True
    item = review["review_items"][0]
    item["review_disposition"] = disposition
    if disposition == "grounded":
        item["human_semantic_label"] = label
        item["human_transition_description"] = "The reviewed interface changes between the explicitly described states."
        item["human_before_state_description"] = before
        item["human_after_state_description"] = after
        # Make the HD9B source hash distinct when tests deliberately repeat one subject.
        item["human_notes"] = f"Explicit human wording only; fixture={receipt_tag}."
    elif disposition == "reject":
        item["human_notes"] = f"Rejected by explicit human review; fixture={receipt_tag}."
    elif disposition == "defer":
        pass
    else:
        raise ValueError(f"unsupported disposition: {disposition}")
    return hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(source, review)


def manual_hd9c_projection(**kwargs) -> dict:
    manual = manual_hd9b_projection(**kwargs)
    return hd9c.project_supervised_typed_semantic_transition_proposals(
        manual_hd9b_projections=[manual]
    )


def manual_support_hash(support_tag: str) -> str:
    source = _manual_hd9a_cached(f"support-hash-{support_tag}", support_tag, False)
    return str(source["stable_recurrence_core_candidates"][0]["transition_support_signature_hash"])
