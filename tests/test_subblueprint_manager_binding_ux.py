from __future__ import annotations

import ast
from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import BlueprintV2Node, BlueprintV2SubBlueprintRef
from automation_studio.blueprint_v2.demo import make_minimal_demo_project
from automation_studio.subblueprint_contract import (
    SUBBLUEPRINT_BINDING_UX_CONTRACT,
    SUBBLUEPRINT_CALL_SPEC,
    SUBBLUEPRINT_MANAGER_CONTRACT,
    coerce_subblueprint_binding_map,
    collect_subblueprint_call_usage,
    migrate_subblueprint_reference_ids,
    is_supported_subblueprint_json_path,
    strip_blueprint_json_suffix,
)


def test_subblueprint_binding_map_coercion_is_strict() -> None:
    assert coerce_subblueprint_binding_map(None) == {}
    assert coerce_subblueprint_binding_map('{"count":"enemy_count"}') == {
        "count": "enemy_count"
    }
    with pytest.raises(ValueError, match="BINDING_NOT_OBJECT"):
        coerce_subblueprint_binding_map([])
    with pytest.raises(ValueError, match="LOCAL_BINDING_INVALID"):
        coerce_subblueprint_binding_map({"count": "bad field"})



def test_subblueprint_json_extension_policy_accepts_plain_json() -> None:
    assert is_supported_subblueprint_json_path("child.blueprint_v2.json") is True
    assert is_supported_subblueprint_json_path("child.json") is True
    assert is_supported_subblueprint_json_path("child.txt") is False
    assert strip_blueprint_json_suffix("child.blueprint_v2.json") == "child"
    assert strip_blueprint_json_suffix("1template.json") == "1template"


def test_reference_rename_migration_updates_only_call_nodes() -> None:
    project = make_minimal_demo_project()
    project.subblueprints = [
        BlueprintV2SubBlueprintRef("child_old", "child.blueprint_v2.json")
    ]
    project.nodes.extend(
        [
            BlueprintV2Node(
                id="call_a",
                spec=SUBBLUEPRINT_CALL_SPEC,
                params={"reference_id": "child_old"},
            ),
            BlueprintV2Node(
                id="call_b",
                spec=SUBBLUEPRINT_CALL_SPEC,
                params={"reference_id": "child_old"},
            ),
            BlueprintV2Node(
                id="ordinary",
                spec="core.log",
                params={"message": "child_old"},
            ),
        ]
    )
    assert collect_subblueprint_call_usage(project) == {"child_old": 2}
    assert migrate_subblueprint_reference_ids(project, {"child_old": "child_new"}) == 2
    assert project.nodes[-3].params["reference_id"] == "child_new"
    assert project.nodes[-2].params["reference_id"] == "child_new"
    assert project.nodes[-1].params["message"] == "child_old"


def test_subblueprint_manager_and_binding_ux_source_contract() -> None:
    root = Path(__file__).resolve().parents[1]
    main = (root / "automation_studio" / "ui_qt" / "main_window.py").read_text(encoding="utf-8")
    details = (root / "automation_studio" / "ui_qt" / "panels" / "details_panel.py").read_text(encoding="utf-8")
    dialogs = (root / "automation_studio" / "ui_qt" / "dialogs" / "subblueprint_manager_dialogs.py").read_text(encoding="utf-8")

    assert SUBBLUEPRINT_MANAGER_CONTRACT in dialogs
    assert SUBBLUEPRINT_BINDING_UX_CONTRACT in dialogs
    for marker in (
        "def manage_subblueprint_interface",
        "def manage_subblueprint_references",
        "def edit_subblueprint_call_bindings",
        "migrate_subblueprint_reference_ids",
    ):
        assert marker in main

    # Menu copy may evolve as legacy and canonical interface surfaces are
    # separated.  The stable contract is that both product actions remain
    # wired to their exact handlers, not that a historical Chinese label is
    # preserved forever.
    tree = ast.parse(main)
    menu_action_handlers = {
        argument.attr
        for call in ast.walk(tree)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "addAction"
        for argument in call.args[1:2]
        if isinstance(argument, ast.Attribute)
        and isinstance(argument.value, ast.Name)
        and argument.value.id == "self"
    }
    assert "manage_subblueprint_interface" in menu_action_handlers
    assert "manage_subblueprint_references" in menu_action_handlers
    assert "subblueprint_binding_edit_requested = Signal(str, str)" in details
    assert 'QPushButton("可视化编辑接口绑定")' in details
    assert "*.blueprint_v2.json *.json" in dialogs
    assert "is_supported_subblueprint_json_path" in dialogs
