from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
import tempfile

import pytest

from automation_studio.approved_model_runtime_admission_v4253 import (
    _copy_fixture as _copy_v4253_runtime_fixture,
    _admit_ready_runtime_bindings as _admit_v4253_runtime_bindings,
)
from automation_studio.generic_capture_source_window_binding_v4246 import (
    _StaticProvider,
    _WindowService,
    _toy_window,
)
from automation_studio.resident_environment_context import (
    OBSERVATION_MODE_ON_DEMAND,
    ResidentEnvironmentContext,
)
from automation_studio.resolved_evidence_scene_state_closure_product_v4239 import _record
from automation_studio.resolved_evidence_scene_projection import ResolvedEvidenceSceneProjector
from automation_studio.unified_perception import ObserverOutputProfile

MODEL_PROJECT = Path("examples/reactive_approved_model_resource_runtime_v4253.blueprint_v2.json")
MODEL_TOY_TITLE = "Automation Studio V4.253 Approved Model Runtime Toy"


def _resident_model_scene(rgb: tuple[int, int, int]):
    provider = _StaticProvider(
        "mss_window_client",
        width=16,
        height=16,
        rgb=bytes(rgb) * (16 * 16),
    )
    service = _WindowService([
        _toy_window(width=16, height=16, title=MODEL_TOY_TITLE, hwnd=4253)
    ])
    with tempfile.TemporaryDirectory(prefix="maintenance_rm2_model_") as temp:
        project_path = _copy_v4253_runtime_fixture(Path(temp))
        _admit_v4253_runtime_bindings(
            project_path,
            reason="maintenance resident model fixture explicit RM2 admission",
        )
        with patch(
            "automation_studio.capture_backend_product.create_explicit_mss_provider",
            return_value=provider,
        ):
            context = ResidentEnvironmentContext(capture_window_service=service)
            context.configure(
                mode=OBSERVATION_MODE_ON_DEMAND,
                source_blueprint_path=project_path,
            )
            return context.observe_once()


def test_presence_flag_accepts_generic_ui_semantic_root_and_projects_at_scene_root() -> None:
    output = ObserverOutputProfile.from_dict({
        "kind": "presence_flag",
        "scene_path": "ui.panel.open",
        "present_value": True,
    })
    assert output.scene_path == "ui.panel.open"
    record = _record(
        evidence_id="ui-panel-open",
        output_kind="presence_flag",
        scene_path="ui.panel.open",
        presence=True,
    )
    projection = ResolvedEvidenceSceneProjector().project(
        [record],
        frame_id="7",
        coordinate_space="toy_window_content",
    )
    assert projection.ok is True
    assert projection.ui == {"panel": {"open": True}}
    assert projection.facts == {}


def test_presence_flag_rejects_structural_scene_root() -> None:
    with pytest.raises(ValueError, match="facts\\. or ui\\."):
        ObserverOutputProfile.from_dict({
            "kind": "presence_flag",
            "scene_path": "frame_id.fake",
        })


def test_semantic_prefix_collision_fails_closed_instead_of_last_write_wins() -> None:
    parent = _record(
        evidence_id="parent",
        output_kind="presence_flag",
        scene_path="ui.panel",
        presence=True,
    )
    child = _record(
        evidence_id="child",
        output_kind="presence_flag",
        scene_path="ui.panel.open",
        presence=True,
    )
    projection = ResolvedEvidenceSceneProjector().project(
        [parent, child],
        frame_id="7",
        coordinate_space="toy_window_content",
    )
    assert projection.ok is False
    assert projection.ui == {}
    assert any(
        row.get("reason") == "semantic_scene_path_prefix_collision"
        for row in projection.projection_errors
    )



def test_same_scalar_scene_path_with_conflicting_units_fails_closed() -> None:
    percent = replace(
        _record(
            evidence_id="hp-percent",
            output_kind="scalar_measurement",
            scene_path="measurements.hp",
            scalar=0.8,
        ),
        scalar_unit="ratio",
    )
    absolute = replace(
        _record(
            evidence_id="hp-absolute",
            output_kind="scalar_measurement",
            scene_path="measurements.hp",
            scalar=80.0,
        ),
        scalar_unit="points",
    )
    projection = ResolvedEvidenceSceneProjector().project(
        [percent, absolute],
        frame_id="7",
        coordinate_space="toy_window_content",
    )
    assert projection.ok is False
    assert projection.measurements == {}
    assert any(
        row.get("reason") == "semantic_scene_path_exact_collision"
        for row in projection.projection_errors
    )

def test_resident_normal_saved_blueprint_materializes_approved_model_through_shared_perception_product() -> None:
    result = _resident_model_scene((0, 255, 0))
    assert result.ok is True, result.to_dict()
    assert result.scene_state.get("facts", {}).get("approved_model_signal") is True
    assert result.session_summary.get("approved_model_runtime_present") is True
    model = dict(result.session_summary.get("approved_model_runtime", {}) or {})
    assert int(model.get("inference_count", 0) or 0) >= 1
    assert model.get("closed") is True
    assert result.session_summary.get("runner_authority") is False
    assert result.session_summary.get("input_authority") is False
    assert result.session_summary.get("second_capture_producer") is False


def test_model_negative_is_explicit_false_evidence_with_provenance_not_unknown() -> None:
    result = _resident_model_scene((255, 0, 0))
    assert result.ok is True, result.to_dict()
    assert result.scene_state.get("facts", {}).get("approved_model_signal") is False
    evidence = list(result.scene_state.get("perception", {}).get("resolved_evidence", []) or [])
    assert len(evidence) == 1
    row = evidence[0]
    assert row.get("presence_value") is False
    assert row.get("status") == "accepted"
    provenance = list(row.get("source_provenance", []) or [])
    assert provenance and provenance[0].get("authoritative_negative") is True
    assert str(provenance[0].get("negative_observation_reason", "")).startswith("approved_model_negative:")


def test_unobserved_ui_fact_is_not_synthesized_false() -> None:
    result = _resident_model_scene((0, 255, 0))
    assert result.ok is True, result.to_dict()
    ui = dict(result.scene_state.get("ui", {}) or {})
    assert "menu_open" not in ui
    navigation = dict(result.scene_state.get("navigation", {}) or {})
    assert "target_visible" not in navigation


def test_target_absent_requires_authoritative_entity_observation_coverage() -> None:
    from automation_studio.action_effect_verification import evaluate_action_effect

    target = {
        "schema_version": "action_target_v1",
        "metadata": {
            "target_identity": "track:target",
            "target_entity_id": "entity:target",
            "target_source_observer_ids": ["target_observer"],
        },
    }
    unknown_scene = {
        "frame_id": "8",
        "observed_at_ms": 100,
        "entities": [],
        "perception": {
            "entity_observation_coverage": {
                "contract": "observer_evaluated_entity_absence_coverage_v0_1",
                "record_count": 0,
                "records": [],
            }
        },
    }
    unknown = evaluate_action_effect(
        unknown_scene,
        target,
        effect_kind="target_absent",
    )
    assert unknown.ok is True
    assert unknown.verified is False
    assert unknown.status == "pending"
    assert unknown.reason == "target_absence_not_authoritatively_observed"
    assert unknown.diagnostics["target_absence_authoritatively_observed"] is False

    covered_scene = {
        **unknown_scene,
        "perception": {
            "entity_observation_coverage": {
                "contract": "observer_evaluated_entity_absence_coverage_v0_1",
                "record_count": 1,
                "records": [{
                    "observer_id": "target_observer",
                    "observer_type": "rgb_color_region",
                    "entity_role": "target",
                    "entity_id": "entity:target",
                    "matched": False,
                    "authoritative_absence": True,
                    "component_extraction_complete": True,
                    "reason": "color_target_missing_or_below_min_pixels",
                }],
            }
        },
    }
    covered = evaluate_action_effect(
        covered_scene,
        target,
        effect_kind="target_absent",
    )
    assert covered.ok is True
    assert covered.verified is True
    assert covered.status == "verified"
    assert covered.reason == "target_absent_verified"
    assert covered.diagnostics["target_absence_authoritatively_observed"] is True


def test_target_absent_does_not_accept_unrelated_observer_absence() -> None:
    from automation_studio.action_effect_verification import evaluate_action_effect

    target = {
        "metadata": {
            "target_identity": "track:target",
            "target_entity_id": "entity:target",
            "target_source_observer_ids": ["target_observer"],
        }
    }
    scene = {
        "frame_id": "9",
        "observed_at_ms": 101,
        "entities": [],
        "perception": {
            "entity_observation_coverage": {
                "contract": "observer_evaluated_entity_absence_coverage_v0_1",
                "record_count": 1,
                "records": [{
                    "observer_id": "other_observer",
                    "observer_type": "rgb_color_region",
                    "entity_role": "target",
                    "entity_id": "entity:other",
                    "matched": False,
                    "authoritative_absence": True,
                    "component_extraction_complete": True,
                    "reason": "color_target_missing_or_below_min_pixels",
                }],
            }
        },
    }
    result = evaluate_action_effect(scene, target, effect_kind="target_absent")
    assert result.ok is True
    assert result.verified is False
    assert result.status == "pending"
    assert result.diagnostics["coverage_reason"] == "required_observer_not_evaluated"


def test_real_unified_perception_entity_observer_proves_target_absence_without_synthesizing_entity_false() -> None:
    from automation_studio.action_effect_verification import evaluate_action_effect
    from automation_studio.unified_perception import UnifiedPerceptionSceneSource
    from automation_studio.unified_perception_product_v4233 import (
        SyntheticPerceptionWorld,
        V4233_DEFAULT_PROJECT,
        _profile_from_compiled,
    )

    _, profile = _profile_from_compiled(V4233_DEFAULT_PROJECT)
    world = SyntheticPerceptionWorld(target_x=520.0)
    source = UnifiedPerceptionSceneSource(
        profile=profile,
        capture_provider=world.capture_frame,
        run_id="maintenance_entity_absence_product_path",
    )
    try:
        before = dict(source.provider()["scene_state"])
        target_entity = next(
            dict(item) for item in before.get("entities", [])
            if item.get("role") == "target"
        )
        target = {
            "schema_version": "action_target_v1",
            "metadata": {
                "target_identity": str(target_entity.get("entity_id", "") or ""),
                "target_entity_id": str(target_entity.get("entity_id", "") or ""),
                "target_source_observer_ids": list(target_entity.get("source_observer_ids", []) or []),
            },
        }
        world.target_x = None
        after = dict(source.provider()["scene_state"])
        assert not any(item.get("role") == "target" for item in after.get("entities", []))

        coverage = dict(after.get("perception", {}).get("entity_observation_coverage", {}) or {})
        target_rows = [
            dict(item) for item in coverage.get("records", [])
            if item.get("observer_id") in target["metadata"]["target_source_observer_ids"]
        ]
        assert target_rows
        assert all(item.get("authoritative_absence") is True for item in target_rows)
        assert all(item.get("matched") is False for item in target_rows)

        result = evaluate_action_effect(after, target, effect_kind="target_absent")
        assert result.ok is True
        assert result.verified is True
        assert result.reason == "target_absent_verified"
        assert result.diagnostics["coverage_reason"] == "authoritative_target_absence_observed"
    finally:
        source.close()



def test_current_entity_projection_makes_positive_visibility_explicit() -> None:
    record = _record(
        evidence_id="e:visible",
        output_kind="entity_position",
        role="target",
        entity_id="target:visible",
        position={"x": 10.0, "y": 20.0},
        observer_id="observer:visible",
    )
    projection = ResolvedEvidenceSceneProjector().project(
        [record], frame_id="7", coordinate_space="toy_window_content"
    )
    assert projection.ok is True
    assert projection.entities == ({
        "entity_id": "target:visible",
        "role": "target",
        "visible": True,
        "position": {"x": 10.0, "y": 20.0},
        "confidence": 0.9,
        "evidence_ids": ["e:visible"],
        "source_event_ids": ["event:e:visible"],
        "source_observer_ids": ["observer:visible"],
        "source_types": ["rgb_color_region"],
        "source_count": 1,
        "fusion_policy_id": "",
        "fusion_method": "single_source",
    },)


def test_shared_read_only_perception_boundary_has_no_runner_input_or_learning_authority() -> None:
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    source_path = root / "automation_studio" / "read_only_perception_product.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(str(node.module or ""))
    forbidden_fragments = (
        "runtime_plan.runner",
        "generic_input_product",
        "input_service",
        "human_demonstration",
        "learning",
    )
    assert not any(
        fragment in module
        for module in imported
        for fragment in forbidden_fragments
    )

    canonical = (root / "automation_studio" / "blueprint_runtime_product.py").read_text(encoding="utf-8")
    resident = (root / "automation_studio" / "resident_environment_context.py").read_text(encoding="utf-8")
    assert "materialize_read_only_perception_product(" in canonical
    assert "materialize_read_only_perception_product(" in resident
    assert "materialize_capture_backend_product(" not in canonical
    assert "materialize_approved_model_runtime(" not in canonical
    assert "materialize_capture_backend_product(" not in resident
    assert "materialize_approved_model_runtime(" not in resident


def test_missing_entity_visibility_remains_unknown_across_target_consumers() -> None:
    from automation_studio.action_effect_verification import target_present
    from automation_studio.intent_arbiter import _scene_target_identities
    from automation_studio.target_bound_semantics import verification_observation

    scene = {
        "frame_id": "frame:visibility-unknown",
        "coordinate_space": "window_client",
        "entities": [{
            "entity_id": "entity:target",
            "role": "target",
            "position": {"x": 10.0, "y": 20.0},
        }],
        "perception": {
            "frame_manifest": {
                "materialization_id": "mat:1",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_client",
            }
        },
    }
    bound_target = {
        "schema_version": "semantic_action_target_binding_v0_1",
        "target_identity": "entity:target",
        "entity_id": "entity:target",
        "coordinate_space": "window_client",
        "scene_identity": {
            "materialization_id": "mat:1",
            "source_generation": 1,
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
            "coordinate_space": "window_client",
        },
    }

    observation = verification_observation(
        scene,
        {"scope": "bound_target", "path": "$visible"},
        bound_target=bound_target,
    )
    assert observation.target_present is True
    assert observation.target_visible is False
    assert observation.path_present is False
    assert observation.value is None
    assert target_present(scene, "entity:target") is False
    assert "entity:target" not in _scene_target_identities(scene)


def test_target_absence_coverage_requires_explicit_complete_negative_observation_fields() -> None:
    from automation_studio.action_effect_verification import evaluate_action_effect

    target = {
        "metadata": {
            "target_identity": "entity:target",
            "target_entity_id": "entity:target",
            "target_source_observer_ids": ["target_observer"],
        }
    }
    base_row = {
        "observer_id": "target_observer",
        "observer_type": "rgb_color_region",
        "entity_role": "target",
        "entity_id": "entity:target",
        "authoritative_absence": True,
        "reason": "target_not_detected",
    }
    for missing_key, row in (
        ("matched", {**base_row, "component_extraction_complete": True}),
        ("component_extraction_complete", {**base_row, "matched": False}),
    ):
        scene = {
            "frame_id": f"frame:missing:{missing_key}",
            "entities": [],
            "perception": {
                "entity_observation_coverage": {
                    "contract": "observer_evaluated_entity_absence_coverage_v0_1",
                    "record_count": 1,
                    "records": [row],
                }
            },
        }
        result = evaluate_action_effect(scene, target, effect_kind="target_absent")
        assert result.ok is True
        assert result.verified is False
        assert result.status == "pending"
        assert result.reason == "target_absence_not_authoritatively_observed"
