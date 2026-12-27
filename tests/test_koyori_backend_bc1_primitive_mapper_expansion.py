from __future__ import annotations

import ast
from pathlib import Path

from automation_studio.blueprint_draft_authoring import (
    materialize_action_realization_fragment_draft,
)
from automation_studio.human_demonstration_primitive_expansion import (
    classify_keyboard_group,
    classify_mouse_drag,
)
from automation_studio.human_demonstration_primitive_expansion_mapping import (
    map_grouped_keyboard_if_exact,
    map_mouse_drag_exact_points,
)
from automation_studio.human_demonstration_primitive_mapper import (
    HUMAN_DEMONSTRATION_PRODUCTIZED_ATOM_KINDS,
    _COORDINATE_SPACE_MAP,
    _MOUSE_BUTTONS,
    _normalize_recorded_vk,
    human_demonstration_primitive_support_profile,
)
from automation_studio.nodes.builtin import default_registry


ROOT = Path(__file__).resolve().parents[1]


def _hotkey_events() -> list[dict]:
    return [
        {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_CONTROL"},
        {"sequence": 1, "offset_ms": 120, "device": "keyboard", "action": "key_down", "control": "VK_S"},
        {"sequence": 2, "offset_ms": 160, "device": "keyboard", "action": "key_up", "control": "VK_S"},
        {"sequence": 3, "offset_ms": 180, "device": "keyboard", "action": "key_up", "control": "VK_CONTROL"},
    ]


def _drag_events(*, end_x: int = 180) -> list[dict]:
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
            "x": 130,
            "y": 95,
            "coordinate_space": "bound_client",
        },
        {
            "sequence": 2,
            "offset_ms": 150,
            "device": "mouse",
            "action": "mouse_move",
            "control": "",
            "x": 160,
            "y": 110,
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


def test_bc1_pure_classifiers_keep_raw_timing_as_evidence_not_macro_truth() -> None:
    keyboard = classify_keyboard_group(
        _hotkey_events(),
        normalize_key=_normalize_recorded_vk,
    )
    assert keyboard is not None
    assert keyboard.family == "keyboard_hotkey"
    assert keyboard.keys == ("ctrl", "s")

    drag = classify_mouse_drag(
        _drag_events(),
        coordinate_space_map=_COORDINATE_SPACE_MAP,
        allowed_buttons=_MOUSE_BUTTONS,
    )
    assert drag is not None
    assert (drag.start_x, drag.start_y) == (100, 80)
    assert (drag.end_x, drag.end_y) == (180, 120)
    assert drag.duration_ms == 90


def test_bc1_two_independent_scene_families_compile_as_normal_dr3_fragments(
    tmp_path: Path,
) -> None:
    registry = default_registry()

    keyboard_observations = [
        {
            "source_episode_id": f"keyboard.{index}",
            "segment_atom_kinds": ["keyboard_press"],
            "events": [_hotkey_events()[0], _hotkey_events()[3]],
            "structural_alternative_events": [[_hotkey_events()[1], _hotkey_events()[2]]],
        }
        for index in range(3)
    ]
    keyboard_mapping = map_grouped_keyboard_if_exact(
        "requirement.keyboard",
        keyboard_observations,
        ["evidence.keyboard"],
        registry,
        normalize_key=_normalize_recorded_vk,
    )
    assert keyboard_mapping is not None
    assert keyboard_mapping.primitive_family == "keyboard_hotkey"
    assert keyboard_mapping.fragment is not None
    assert keyboard_mapping.fragment.nodes[0].nodespec_id == "input.hotkey"
    assert keyboard_mapping.fragment.evidence_summary["recorded_timing_replayed_as_macro"] is False

    keyboard_draft = materialize_action_realization_fragment_draft(
        keyboard_mapping.fragment,
        registry,
        target_path=tmp_path / "keyboard.blueprint_v2.json",
        project_name="BC1 keyboard scene",
        source_candidate_id="realization.candidate.bc1.keyboard",
        environment_contract_id="env.bc1.keyboard",
        semantic_action_role="save_panel",
    )
    assert keyboard_draft.standard_validation_ok is True
    assert keyboard_draft.standard_compile_preview_ok is True
    assert keyboard_draft.compile_preview_runtime_node_count == 1

    drag_observations = [
        {
            "source_episode_id": f"drag.{index}",
            "segment_atom_kinds": ["mouse_button_click", "mouse_motion_stroke"],
            "events": _drag_events(),
        }
        for index in range(3)
    ]
    drag_mapping = map_mouse_drag_exact_points(
        "requirement.drag",
        drag_observations,
        ["evidence.drag"],
        registry,
        coordinate_space_map=_COORDINATE_SPACE_MAP,
        allowed_buttons=_MOUSE_BUTTONS,
    )
    assert drag_mapping.primitive_family == "mouse_drag_exact_points"
    assert drag_mapping.fragment is not None
    assert [item.nodespec_id for item in drag_mapping.fragment.nodes] == [
        "target.point",
        "target.point",
        "input.drag_target",
    ]
    assert drag_mapping.fragment.evidence_summary["intermediate_motion_path_replayed"] is False

    drag_draft = materialize_action_realization_fragment_draft(
        drag_mapping.fragment,
        registry,
        target_path=tmp_path / "drag.blueprint_v2.json",
        project_name="BC1 drag scene",
        source_candidate_id="realization.candidate.bc1.drag",
        environment_contract_id="env.bc1.drag",
        semantic_action_role="move_widget",
    )
    assert drag_draft.standard_validation_ok is True
    assert drag_draft.standard_compile_preview_ok is True
    assert drag_draft.compile_preview_runtime_node_count == 3


def test_bc1_drag_variance_fails_closed_for_bc2_target_abstraction() -> None:
    registry = default_registry()
    observations = [
        {
            "source_episode_id": "drag.a",
            "segment_atom_kinds": ["mouse_button_click", "mouse_motion_stroke"],
            "events": _drag_events(end_x=180),
        },
        {
            "source_episode_id": "drag.b",
            "segment_atom_kinds": ["mouse_button_click", "mouse_motion_stroke"],
            "events": _drag_events(end_x=220),
        },
    ]
    mapping = map_mouse_drag_exact_points(
        "requirement.drag.vary",
        observations,
        ["evidence.drag.vary"],
        registry,
        coordinate_space_map=_COORDINATE_SPACE_MAP,
        allowed_buttons=_MOUSE_BUTTONS,
    )
    assert mapping.mapping_status == "ambiguous"
    assert mapping.fragment is None
    assert mapping.diagnostics == (
        "DR2_HD_MOUSE_DRAG_TARGET_VARIANCE_REQUIRES_TARGET_ABSTRACTION",
    )
    assert mapping.provenance["coordinate_averaging_performed"] is False
    assert mapping.provenance["semantic_target_inferred_from_coordinates"] is False


def test_bc1_support_profile_and_source_fence_keep_one_dr2_owner() -> None:
    profile = human_demonstration_primitive_support_profile(
        ["keyboard_press", "mouse_button_click", "mouse_motion_stroke"]
    )
    assert "mouse_motion_stroke" in HUMAN_DEMONSTRATION_PRODUCTIZED_ATOM_KINDS
    assert profile["observed_not_yet_productized_atom_kinds"] == []
    assert profile["exact_mapping_still_required"] is True

    mapper_path = ROOT / "automation_studio" / "human_demonstration_primitive_mapper.py"
    mapper_source = mapper_path.read_text(encoding="utf-8")
    mapper_tree = ast.parse(mapper_source)
    mapper_classes = [
        node
        for node in ast.walk(mapper_tree)
        if isinstance(node, ast.ClassDef)
        and node.name == "HumanDemonstrationPrimitiveMapper"
    ]
    assert len(mapper_classes) == 1
    assert "map_grouped_keyboard_if_exact" in mapper_source
    assert "map_mouse_drag_exact_points" in mapper_source
    assert "select_exact_mouse_drag_activity_window" in mapper_source

    for relative in (
        "automation_studio/human_demonstration_primitive_expansion.py",
        "automation_studio/human_demonstration_primitive_expansion_mapping.py",
    ):
        source = (ROOT / relative).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imports = {
            str(node.module or "")
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
        }
        assert not any(name.startswith("automation_studio.runtime_plan") for name in imports)
        assert "automation_studio.services.input_service" not in imports
        assert "automation_studio.capture_backend_v2_runtime" not in imports


def test_bc1_living_checklist_has_oc10_sealed_and_bc1_active_or_sealed() -> None:
    checklist = (
        ROOT / "TEMP_KOYORI_ORGAN_MATURITY_COMPLETION_CHECKLIST.md"
    ).read_text(encoding="utf-8")
    active, ledger = checklist.split("# Completed Ledger", 1)
    assert "## OC10 — YOLO / Training Ordinary Mode Simplification" not in active
    assert ledger.count("OC10 YOLO / Training Ordinary Mode Simplification — SEALED") == 1
    active_count = active.count("## BC1 — Human Demonstration Primitive Mapper Expansion")
    sealed_count = ledger.count("BC1 Human Demonstration Primitive Mapper Expansion — SEALED")
    assert (active_count, sealed_count) in {(1, 0), (0, 1)}
