from __future__ import annotations

import ast
from pathlib import Path

from automation_studio.blueprint_draft_authoring import (
    materialize_action_realization_fragment_draft,
    save_materialized_action_realization_fragment_draft,
)
from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    run_saved_blueprint_product,
)
from automation_studio.human_demonstration_primitive_mapper import (
    _COORDINATE_SPACE_MAP,
    _MOUSE_BUTTONS,
)
from automation_studio.human_demonstration_visual_target_abstraction import (
    derive_scene_target_binding,
)
from automation_studio.human_demonstration_visual_target_mapping import (
    map_mouse_click_via_scene_target_if_exact,
)
from automation_studio.nodes.builtin import default_registry


ROOT = Path(__file__).resolve().parents[1]
TARGET_ID = "ui.bc2.stable_visual_target"


def _scene(
    x: int,
    y: int,
    *,
    target_id: str = TARGET_ID,
    frame_id: str = "frame:bc2",
) -> dict:
    return {
        "schema_version": "scene_state_v0_1",
        "fresh": True,
        "frame_id": frame_id,
        "coordinate_space": "window_client",
        "entities": [
            {
                "entity_id": target_id,
                "role": "target",
                "visible": True,
                "confidence": 0.99,
                "position": {"x": x, "y": y},
                "evidence_ids": [f"evidence:{target_id}:{frame_id}"],
            }
        ],
        "navigation": {
            "target_id": target_id,
            "target_track_id": f"track:{target_id}:{frame_id}",
            "target_continuity": "continued",
            "target_visible": True,
            "target_position": {"x": x, "y": y},
            "evidence_ids": [f"evidence:{target_id}:{frame_id}"],
        },
        "facts": {},
        "measurements": {},
        "perception": {
            "scene_state_consumes_only_accepted_resolved_evidence": True,
            "frame_manifest": {
                "frame_id": frame_id,
                "materialization_id": "materialization:bc2",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_client",
            },
        },
    }


def _click(x: int, y: int) -> list[dict]:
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


def _observations(*, mismatch: bool = False) -> list[dict]:
    rows = []
    for index, (x, y) in enumerate(((100, 70), (180, 95), (260, 140))):
        target_id = f"{TARGET_ID}.{index}" if mismatch else TARGET_ID
        rows.append(
            {
                "source_episode_id": f"episode.bc2.{index}",
                "segment_atom_kinds": ["mouse_button_click"],
                "events": _click(x + 8, y + 4),
                "before_scene_state": _scene(
                    x,
                    y,
                    target_id=target_id,
                    frame_id=f"frame:demo:{index}",
                ),
            }
        )
    return rows


def test_bc2_abstraction_requires_same_existing_scene_target_and_exact_relative_offset() -> None:
    binding = derive_scene_target_binding(
        _observations(),
        coordinate_space_map=_COORDINATE_SPACE_MAP,
        allowed_buttons=_MOUSE_BUTTONS,
    )
    assert binding is not None
    assert binding.target_id == TARGET_ID
    assert binding.button == "left"
    assert binding.navigation_path == "navigation.target_position"
    assert binding.coordinate_space == "window_client"
    assert (binding.offset_x, binding.offset_y) == (8, 4)
    assert len(set(binding.observed_click_points)) == 3
    assert len(set(binding.observed_target_points)) == 3

    assert derive_scene_target_binding(
        _observations(mismatch=True),
        coordinate_space_map=_COORDINATE_SPACE_MAP,
        allowed_buttons=_MOUSE_BUTTONS,
    ) is None


def test_bc2_fragment_reuses_scene_state_actiontarget_and_normal_dr3_authoring(
    tmp_path: Path,
) -> None:
    registry = default_registry()
    mapping = map_mouse_click_via_scene_target_if_exact(
        "requirement.bc2.dynamic_click",
        _observations(),
        ["evidence.bc2.dynamic_click"],
        registry,
        coordinate_space_map=_COORDINATE_SPACE_MAP,
        allowed_buttons=_MOUSE_BUTTONS,
    )
    assert mapping is not None
    assert mapping.mapping_status == "mapped"
    assert mapping.primitive_family == "mouse_button_click_scene_target"
    assert mapping.fragment is not None
    assert [node.nodespec_id for node in mapping.fragment.nodes] == [
        "orchestrator.scene_state_source",
        "target.from_scene_state",
        "input.mouse_click",
    ]
    assert mapping.fragment.evidence_summary["coordinate_averaging_performed"] is False
    assert mapping.fragment.evidence_summary["new_recognition_performed"] is False

    target_path = tmp_path / "bc2_dynamic_click.blueprint_v2.json"
    draft = materialize_action_realization_fragment_draft(
        mapping.fragment,
        registry,
        target_path=target_path,
        project_name="BC2 Dynamic Scene Target",
        source_candidate_id="realization.candidate.bc2.dynamic",
        environment_contract_id="env.bc2.dynamic",
        semantic_action_role="activate_visual_target",
    )
    assert draft.standard_validation_ok is True
    assert draft.standard_compile_preview_ok is True
    assert draft.compile_preview_runtime_node_count == 3
    saved = save_materialized_action_realization_fragment_draft(draft, registry)
    assert saved == target_path
    assert target_path.is_file()


def test_bc2_same_saved_blueprint_follows_moved_target_through_canonical_unique_runner(
    tmp_path: Path,
) -> None:
    registry = default_registry()
    mapping = map_mouse_click_via_scene_target_if_exact(
        "requirement.bc2.canonical",
        _observations(),
        ["evidence.bc2.canonical"],
        registry,
        coordinate_space_map=_COORDINATE_SPACE_MAP,
        allowed_buttons=_MOUSE_BUTTONS,
    )
    assert mapping is not None and mapping.fragment is not None
    target_path = tmp_path / "bc2_canonical.blueprint_v2.json"
    draft = materialize_action_realization_fragment_draft(
        mapping.fragment,
        registry,
        target_path=target_path,
        project_name="BC2 Canonical Dynamic Target",
        source_candidate_id="realization.candidate.bc2.canonical",
        environment_contract_id="env.bc2.canonical",
        semantic_action_role="activate_visual_target",
    )
    draft.project.settings = {
        **dict(draft.project.settings or {}),
        "real_input": False,
        "dry_run": True,
    }
    save_materialized_action_realization_fragment_draft(draft, registry)

    results = []
    for run_index, (x, y) in enumerate(((340, 160), (520, 230)), start=1):
        current = _scene(x, y, frame_id=f"frame:runtime:{run_index}")

        def provider(**_kwargs):
            return {
                "ok": True,
                "scene_state": current,
                "detail": "bc2_existing_scene_state_provider",
            }

        product = run_saved_blueprint_product(
            target_path,
            registry=registry,
            services=RuntimeServiceBundle(
                scene_state_provider=provider,
                dry_run_input_requested=True,
            ),
            max_steps=12,
            skip_wait=True,
        )
        assert product.result.ok is True, product.result.error
        assert product.result.visited == [
            "realized_scene",
            "realized_target",
            "realized_action",
        ]
        target = product.result.action_targets["realized_target"]
        assert target["x"] == x + 8
        assert target["y"] == y + 4
        assert target["metadata"]["target_id"] == TARGET_ID
        assert target["metadata"]["expected_target_id"] == TARGET_ID
        assert target["metadata"]["target_identity_matches"] is True
        issued = product.result.input_results["realized_action"]
        assert issued["ok"] is True
        assert issued["dry_run"] is True
        assert issued["real_input_enabled"] is False
        assert issued["metadata"]["physical_input_issued"] is False
        results.append((target["x"], target["y"]))

    assert results == [(348, 164), (528, 234)]


def test_bc2_runtime_identity_guard_blocks_coordinate_reuse_for_different_target(
    tmp_path: Path,
) -> None:
    registry = default_registry()
    mapping = map_mouse_click_via_scene_target_if_exact(
        "requirement.bc2.identity_guard",
        _observations(),
        ["evidence.bc2.identity_guard"],
        registry,
        coordinate_space_map=_COORDINATE_SPACE_MAP,
        allowed_buttons=_MOUSE_BUTTONS,
    )
    assert mapping is not None and mapping.fragment is not None
    target_path = tmp_path / "bc2_identity_guard.blueprint_v2.json"
    draft = materialize_action_realization_fragment_draft(
        mapping.fragment,
        registry,
        target_path=target_path,
        project_name="BC2 Identity Guard",
        source_candidate_id="realization.candidate.bc2.guard",
        environment_contract_id="env.bc2.guard",
        semantic_action_role="activate_visual_target",
    )
    draft.project.settings = {
        **dict(draft.project.settings or {}),
        "real_input": False,
        "dry_run": True,
    }
    save_materialized_action_realization_fragment_draft(draft, registry)
    wrong = _scene(
        340,
        160,
        target_id="ui.bc2.different_target",
        frame_id="frame:runtime:wrong",
    )

    product = run_saved_blueprint_product(
        target_path,
        registry=registry,
        services=RuntimeServiceBundle(
            scene_state_provider=lambda **_kwargs: {
                "ok": True,
                "scene_state": wrong,
                "detail": "bc2_wrong_identity",
            },
            dry_run_input_requested=True,
        ),
        max_steps=12,
        skip_wait=True,
    )
    target_output = product.result.data_outputs["realized_target"]
    assert target_output["target"] is None
    assert target_output["target_identity_matches"] is False
    assert target_output["expected_target_id"] == TARGET_ID
    assert target_output["current_target_id"] == "ui.bc2.different_target"
    assert "realized_action" not in product.result.input_results


def test_bc2_source_fence_keeps_existing_perception_and_runtime_owners() -> None:
    helper_paths = (
        ROOT / "automation_studio" / "human_demonstration_visual_target_abstraction.py",
        ROOT / "automation_studio" / "human_demonstration_visual_target_mapping.py",
    )
    for path in helper_paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imports = {
            str(node.module or "")
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
        }
        assert not any(name.startswith("automation_studio.runtime_plan") for name in imports)
        assert "automation_studio.services.input_service" not in imports
        assert "automation_studio.capture_backend_v2_runtime" not in imports
        assert "automation_studio.unified_perception" not in imports

    mapper = (
        ROOT / "automation_studio" / "human_demonstration_primitive_mapper.py"
    ).read_text(encoding="utf-8")
    assert "map_mouse_click_via_scene_target_if_exact" in mapper
    assert "coordinate_averaging_performed" not in (
        ROOT / "automation_studio" / "human_demonstration_visual_target_abstraction.py"
    ).read_text(encoding="utf-8")
    assert "expected_target_id" in (
        ROOT / "automation_studio" / "nodes" / "builtin.py"
    ).read_text(encoding="utf-8")
    assert "target_identity_matches" in (
        ROOT / "automation_studio" / "runtime_plan" / "runner.py"
    ).read_text(encoding="utf-8")


def test_bc2_living_checklist_has_bc1_sealed_and_bc2_active_or_sealed() -> None:
    checklist = (
        ROOT / "TEMP_KOYORI_ORGAN_MATURITY_COMPLETION_CHECKLIST.md"
    ).read_text(encoding="utf-8")
    active, ledger = checklist.split("# Completed Ledger", 1)
    assert "## BC1 — Human Demonstration Primitive Mapper Expansion" not in active
    assert ledger.count("BC1 Human Demonstration Primitive Mapper Expansion — SEALED") == 1
    active_count = active.count("## BC2 — Demonstration Visual Target Abstraction")
    sealed_count = ledger.count("BC2 Demonstration Visual Target Abstraction — SEALED")
    assert (active_count, sealed_count) in {(1, 0), (0, 1)}
