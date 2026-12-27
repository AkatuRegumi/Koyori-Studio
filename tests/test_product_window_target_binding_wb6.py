from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Resource
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.capture_source_registry import CaptureSourceRegistry, CaptureSourceResource, WindowBindingResource
from automation_studio.external_bounded_input import InputExecutionPolicy
from automation_studio.formal_resource_authoring import (
    default_formal_resource_value,
    descriptor_for_resource_type,
    validate_formal_resource_candidate,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.ui_qt.resource_types import (
    RESOURCE_CREATABLE_TYPE_IDS,
    RESOURCE_TYPE_IDS,
    default_resource_value,
)
from automation_studio.window_target_blueprint_migration import (
    WINDOW_TARGET_BLUEPRINT_MIGRATION_BLOCKED,
    WindowTargetBlueprintMigrationError,
    analyze_legacy_window_binding_migration,
    migrate_legacy_window_binding_to_product_target_role,
)

ROOT = Path(__file__).resolve().parents[1]
GRADUATION_OBSERVATION = ROOT / "examples" / "koyori_hd_graduation_panel_semantic_observation.blueprint_v2.json"
LEGACY_CAPTURE_EXAMPLE = ROOT / "examples" / "reactive_capture_source_generation_shared_frame_mss_v4247.blueprint_v2.json"


def _resource(resource_id: str, resource_type: str, value: dict) -> BlueprintV2Resource:
    return BlueprintV2Resource(
        id=resource_id,
        resource_type=resource_type,
        name=resource_id,
        value=deepcopy(value),
        note="",
    )


def _simple_legacy_project(*, with_graph_ref: bool = False, with_supervised_ref: bool = False) -> BlueprintV2Project:
    binding = _resource(
        "legacy_binding",
        "window_binding",
        {
            "schema": "window_binding_resource_v0_1",
            "binding_id": "window_binding:legacy-app",
            "title_match": {"mode": "exact", "value": "Legacy App"},
            "window_class": "LegacyAppWindow",
            "process_executable": "LegacyApp.exe",
            "selected_window_role": "primary",
            "ambiguity_policy": "fail_closed",
            "resource_revision": "rev-0001",
        },
    )
    capture = _resource(
        "capture",
        "capture_source",
        {
            "schema": "capture_source_resource_v0_1",
            "source_id": "capture:legacy-app",
            "source_kind": "window_client",
            "window_binding_id": "window_binding:legacy-app",
            "coordinate_space": "window_client",
            "roi": {"unit": "normalized", "x": 0.0, "y": 0.0, "width": 1.0, "height": 1.0},
            "resource_revision": "rev-0001",
        },
    )
    policy = _resource(
        "policy",
        "input_execution_policy",
        {
            "schema": "input_execution_policy_resource_v0_1",
            "policy_id": "policy:legacy-app",
            "mode": "bounded_foreground_real",
            "backend": "bound_foreground_pyautogui",
            "window_binding_id": "window_binding:legacy-app",
            "allowed_actions": ["interact"],
            "max_dispatches": 1,
            "max_total_duration_ms": 5000,
            "max_press_ms": 120,
            "require_foreground_activation": True,
            "resource_revision": "rev-0001",
        },
    )
    resources = [binding, capture, policy]
    if with_supervised_ref:
        resources.append(
            _resource(
                "supervised",
                "supervised_desktop_io_policy",
                {
                    "schema": "supervised_desktop_io_policy_resource_v0_1",
                    "policy_id": "supervised:legacy-app",
                    "mode": "supervised_live_broad_desktop",
                    "backend": "bound_foreground_pyautogui",
                    "capture_scope": "window",
                    "window_binding_id": "window_binding:legacy-app",
                    "monitor_index": 0,
                    "allowed_actions": ["mouse_click"],
                    "allowed_coordinate_spaces": ["window_client"],
                    "max_actions": 1,
                    "max_total_duration_ms": 1000,
                    "max_actions_per_second": 5,
                    "max_action_burst": 1,
                    "max_target_age_ms": 500,
                    "require_fresh_action_target": True,
                    "require_operator_presence": True,
                    "require_emergency_stop": True,
                    "allow_human_takeover": True,
                    "resource_revision": "rev-0001",
                },
            )
        )
    project = BlueprintV2Project(name="WB6 Migration", entry_node="", resources=resources)
    if with_graph_ref:
        from automation_studio.blueprint_v2.models import BlueprintV2Node

        project.nodes.append(
            BlueprintV2Node(
                id="legacy_binding_ref",
                spec="resource.window_binding",
                title="Legacy Binding",
                params={"resource_id": "legacy_binding"},
            )
        )
    return project


def test_wb6_window_binding_remains_known_editable_compatibility_type_but_is_not_new_product_creatable() -> None:
    assert "window_binding" in RESOURCE_TYPE_IDS
    assert "window_binding" not in RESOURCE_CREATABLE_TYPE_IDS
    descriptor = descriptor_for_resource_type("window_binding")
    assert descriptor is not None
    assert descriptor.legacy_compatibility_only is True
    assert descriptor.creation_policy == "legacy_compatibility_only"

    legacy_value = default_resource_value("window_binding", "legacy_binding")
    legacy_value["title_match"] = {"mode": "exact", "value": "Legacy App"}
    assert validate_formal_resource_candidate(
        "window_binding",
        "legacy_binding",
        legacy_value,
        [],
    ) == []


def test_wb6_new_input_execution_policy_authoring_defaults_to_product_target_role() -> None:
    value = default_resource_value("input_execution_policy", "policy:new")
    assert value["target_role"] == "primary"
    assert value["window_binding_id"] == ""
    assert default_formal_resource_value("input_execution_policy", "policy:new") == value
    assert validate_formal_resource_candidate("input_execution_policy", "policy:new", value, []) == []
    parsed = InputExecutionPolicy.from_dict(value)
    assert parsed.target_role == "primary"
    assert parsed.window_binding_id == ""


def test_wb6_explicit_migration_is_one_way_and_removes_blueprint_owned_target_identity() -> None:
    source = _simple_legacy_project()
    plan = analyze_legacy_window_binding_migration(
        source,
        binding_resource_id="legacy_binding",
    )
    assert plan.can_apply is True
    assert plan.capture_source_resource_ids == ("capture",)
    assert plan.input_policy_resource_ids == ("policy",)
    assert plan.blocking_references == ()
    assert plan.to_dict()["creates_product_target_profile"] is False
    assert plan.to_dict()["binds_runtime_window"] is False

    result = migrate_legacy_window_binding_to_product_target_role(
        source,
        binding_resource_id="legacy_binding",
    )
    migrated = result.project
    assert all(item.resource_type != "window_binding" for item in migrated.resources)
    capture = CaptureSourceResource.from_blueprint_resource(next(item for item in migrated.resources if item.id == "capture"))
    policy = InputExecutionPolicy.from_dict(next(item for item in migrated.resources if item.id == "policy").value)
    assert capture.target_role == "primary"
    assert capture.window_binding_id == ""
    assert policy.target_role == "primary"
    assert policy.window_binding_id == ""

    # Explicit migration returns a copy.  It does not silently alias or mutate the
    # historical Blueprint while a product target authority changes elsewhere.
    assert next(item for item in source.resources if item.id == "capture").value["window_binding_id"] == "window_binding:legacy-app"
    assert next(item for item in source.resources if item.id == "policy").value["window_binding_id"] == "window_binding:legacy-app"
    assert any(item.resource_type == "window_binding" for item in source.resources)


def test_wb6_migration_fails_closed_for_structural_or_not_yet_supported_legacy_consumers() -> None:
    structural = _simple_legacy_project(with_graph_ref=True)
    plan = analyze_legacy_window_binding_migration(structural, binding_resource_id="legacy_binding")
    assert plan.can_apply is False
    assert any("structural reference" in item for item in plan.blocking_references)
    with pytest.raises(WindowTargetBlueprintMigrationError) as exc:
        migrate_legacy_window_binding_to_product_target_role(structural, binding_resource_id="legacy_binding")
    assert exc.value.code == WINDOW_TARGET_BLUEPRINT_MIGRATION_BLOCKED

    supervised = _simple_legacy_project(with_supervised_ref=True)
    plan = analyze_legacy_window_binding_migration(supervised, binding_resource_id="legacy_binding")
    assert plan.can_apply is False
    assert any("supervised_desktop_io_policy" in item for item in plan.blocking_references)


def test_wb6_graduation_semantic_observation_asset_uses_product_target_role_and_no_concrete_window_identity() -> None:
    project = load_blueprint_v2(GRADUATION_OBSERVATION)
    assert not any(item.resource_type == "window_binding" for item in project.resources)
    capture_resource = next(item for item in project.resources if item.resource_type == "capture_source")
    capture = CaptureSourceResource.from_blueprint_resource(capture_resource)
    assert capture.source_kind == "window_client"
    assert capture.target_role == "primary"
    assert capture.window_binding_id == ""

    raw = GRADUATION_OBSERVATION.read_text(encoding="utf-8")
    assert "Koyori Human Demonstration Graduation Target" not in raw
    assert "window_binding:hd_graduation_target" not in raw


def test_wb6_legacy_saved_blueprint_still_loads_validates_and_compiles_under_compatibility_path() -> None:
    project = load_blueprint_v2(LEGACY_CAPTURE_EXAMPLE)
    legacy = next(item for item in project.resources if item.resource_type == "window_binding")
    parsed = WindowBindingResource.from_blueprint_resource(legacy)
    assert parsed.binding_id
    registry = CaptureSourceRegistry.from_project(project)
    source = next(iter(registry.sources.values()))
    assert registry.resolve_window_binding(source.window_binding_id).binding_id == parsed.binding_id
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry(), source_path=LEGACY_CAPTURE_EXAMPLE)
    assert plan is not None


def test_wb6_migration_module_has_no_product_authority_or_runtime_execution_dependency() -> None:
    source = (ROOT / "automation_studio" / "window_target_blueprint_migration.py").read_text(encoding="utf-8")
    forbidden = (
        "ProductWindowTargetAuthority",
        "WindowTargetProfileRepository",
        "runtime_plan.runner",
        "CanonicalApplicationRunService",
        "InputService",
        "CaptureBackendProduct",
    )
    for token in forbidden:
        assert token not in source
    assert "legacy_blueprint_binding_to_product_target_role_only" in source


def test_wb6_migration_cli_requires_explicit_output_or_in_place_and_never_auto_binds() -> None:
    source = (ROOT / "tools" / "migrate_legacy_window_binding_to_product_target_role.py").read_text(encoding="utf-8")
    assert "--binding-resource-id" in source
    assert "--output" in source
    assert "--in-place" in source
    assert "migration requires --output or explicit --in-place" in source
    assert "ProductWindowTargetAuthority" not in source
    assert "bind_selected" not in source


def test_wb6_new_resource_ui_catalog_uses_creatable_ids_not_all_known_compatibility_ids() -> None:
    source = (ROOT / "automation_studio" / "ui_qt" / "main_window.py").read_text(encoding="utf-8")
    assert "RESOURCE_CREATABLE_TYPE_IDS" in source
    assert "labels = [label_for_resource_type(type_id) for type_id in RESOURCE_CREATABLE_TYPE_IDS]" in source
    assert "仅保留用于旧 Blueprint 兼容与显式迁移" in source


def test_wb6_focused_bat_is_validator_only_and_keeps_graduation_paused() -> None:
    path = ROOT / "scripts" / "run_product_window_target_binding_wb6_focused_keep_open.bat"
    source = path.read_text(encoding="utf-8")
    lowered = source.lower()
    assert "focused validator only" in lowered
    assert "tests\\test_product_window_target_binding_wb6.py" in lowered
    assert "tests\\test_product_window_target_binding_wb5.py" in lowered
    assert "tests\\test_product_window_target_binding_wb4.py" in lowered
    assert "tests\\test_product_window_target_binding_wb3.py" in lowered
    assert "tests\\test_product_window_target_binding_wb2.py" in lowered
    assert "tests\\test_product_window_target_binding_wb1.py" in lowered
    assert "tests\\test_semantic_observation_product_binding.py" in lowered
    assert "keep human demonstration graduation paused" in lowered
    forbidden = (
        "approved_real_input",
        "operator_confirmed_real_input",
        "human_demonstration_learning_chapter_graduation_exam.py",
        "hd10e approve",
        "main.py run",
    )
    for token in forbidden:
        assert token not in lowered
