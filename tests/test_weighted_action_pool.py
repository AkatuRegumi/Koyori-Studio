from random import Random
import sys
from types import SimpleNamespace

import pytest

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.blueprint_v2 import (
    BlueprintInterfaceBinding, BlueprintInterfaceDefinition, BlueprintInterfacePort, BlueprintV2Edge,
    BlueprintV2Node, BlueprintV2Project, BlueprintV2Resource, BlueprintV2SubBlueprintRef, SubBlueprintInstance,
    load_blueprint_v2, save_blueprint_v2,
)
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest, CanonicalApplicationRunService,
)
from automation_studio.canonical_interface_authoring import canonical_interface_revision
from automation_studio.game_control_profile import default_wasd_game_control_profile
from automation_studio.runtime_plan.run_control import RunControl
from automation_studio.runtime_plan.runner import RuntimeInputResult
from automation_studio.weighted_action_pool import POOL_SCHEMA, POOL_TYPE, RESET_SPEC, SELECT_SPEC, select_action
from tests.test_b4_g0_control_baseline import ASSETS, Window
from tests.test_b4_g05_key_press import isolated_inputs
from tests.test_blueprint_debug_navigation import app, isolated, shell


REGRESSION_META = {
    "tiers": ("focused",), "area": "weighted_action_pool", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True,
}


def action(action_id, key="q", weight=1, cooldown=60_000, *, enabled=True, wait=0, semantic=""):
    return {
        "action_id": action_id, "name": action_id, "enabled": enabled, "weight": weight,
        "cooldown_ms": cooldown, "hold_ms": 10, "wait_ms": wait,
        "key": key if not semantic else "", "semantic_action": semantic,
    }


def resource(resource_id, *actions):
    return BlueprintV2Resource(resource_id, POOL_TYPE, resource_id, {"schema_version": POOL_SCHEMA, "actions": list(actions)})


def test_spatial_pool_filters_roles_count_range_and_cooldown(monkeypatch):
    import automation_studio.weighted_action_pool as pool

    legacy = action("legacy")
    condition = {"min_dx": 20, "max_dx": 100, "max_abs_dy": 19,
                 "requires_facing": "toward_target", "target_roles": ["enemy"], "min_target_count": 2}
    shot = dict(action("direct"), spatial_condition=condition)
    rows = pool.parse_actions(resource("shared", legacy, shot).value)
    assert "spatial_condition" not in rows[0] and rows[1]["spatial_condition"] == condition
    with pytest.raises(ValueError):
        pool.parse_spatial_condition({"min_dx": 30, "max_dx": 10})

    def sample(frame, now, facing_hint=None):
        return [
            dict(dx=x, dy=y, track_id=str(i), target_role=role, facing_x=facing,
                 identity={"window_hwnd": 3}, frame_id=4)
            for i, (role, x, y, facing) in enumerate(frame)
        ]

    monkeypatch.setattr(pool, "spatial_target_candidates", sample)
    scene = [("enemy", 70, 22, -1), ("boss", 51, 0, 1)]
    spatial = {}
    assert pool.select_action(rows[1:], {}, 1, scene=scene, spatial=spatial)[0] is None
    assert spatial["status"] == "no_target"
    scene.append(("enemy", 110, 17, -1))
    assert pool.select_action(rows[1:], {}, 1, scene=scene, spatial=spatial)[0] is None
    assert spatial["status"] == "reposition_required"
    assert spatial["engagement_envelopes"][0]["max_abs_dy"] == 19
    scene[0] = ("enemy", 70, 12, -1)
    selected, weights, remaining = pool.select_action(rows, {"legacy": 2}, 1, scene=scene, spatial=spatial)
    assert weights == {"direct": 1.0} and remaining["legacy"] == 1000
    assert selected["spatial_target"]["turn_direction"] == 1
    selected, _, _ = pool.select_action(rows[1:], {"direct": 2}, 1, scene=scene, spatial=spatial)
    assert selected is None and spatial["status"] == "cooldown"


def test_spatial_optional_values_round_trip_in_editors(app):
    from PySide6.QtWidgets import QLineEdit
    from automation_studio.nodes import default_registry
    from automation_studio.ui_qt.panels.details_panel import DetailsPanel
    from automation_studio.ui_qt.widgets.guided_resource_editor import WeightedActionPoolTable

    rows = [action("legacy"), dict(action("melee"), spatial_condition={
        "min_dx": 18, "max_dx": 90, "max_abs_dy": 15, "requires_facing": "toward_target",
        "target_roles": ["enemy", "boss"],
    })]
    editor = WeightedActionPoolTable([])
    editor.load_value(rows)
    assert editor.collect_value() == rows
    spec = default_registry().get("controller.continuous_move_to_task")
    radius = next(param for param in spec.params if param.name == "stop_radius_x")
    value = QLineEdit()
    assert DetailsPanel._widget_value(None, radius, value) is None
    value.setText("0")
    assert DetailsPanel._widget_value(None, radius, value) == 0.0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows native key metadata")
@pytest.mark.parametrize("logical_key, modifiers, scan, native_vk, key_name, output_vk, extended", [
    ("Shift", "ShiftModifier", 0x2A, 0x10, "shiftleft", 0xA0, False),
    ("Shift", "ShiftModifier", 0x36, 0x10, "shiftright", 0xA1, False),
    ("Control", "ControlModifier", 0xE01D, 0x11, "ctrlright", 0xA3, True),
    ("Alt", "AltModifier", 0xE038, 0x12, "altright", 0xA5, True),
    ("1", "NoModifier", 0x02, 0x31, "1", 0x31, False),
    ("1", "KeypadModifier", 0x4F, 0x61, "num1", 0x61, False),
    ("Slash", "KeypadModifier", 0xE035, 0x6F, "divide", 0x6F, True),
])
def test_pool_records_physical_key_through_existing_scan_code_backend(
    app, monkeypatch, logical_key, modifiers, scan, native_vk, key_name, output_vk, extended,
):
    import ctypes
    from PySide6.QtCore import QEvent, QTimer, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtTest import QTest
    from automation_studio.services.input_service import (
        InputRequest, _windows_sendinput_scancode_event, validate_keyboard_request,
    )
    from automation_studio.ui_qt.widgets.guided_resource_editor import WeightedActionPoolTable

    table = WeightedActionPoolTable([])
    table.load_value([action("physical_slot")])
    table.show()
    table.table.selectRow(0)
    assert table.record_key_button.isEnabled()

    def capture():
        dialog = app.activeModalWidget()
        event = QKeyEvent(QEvent.KeyPress, getattr(Qt, f"Key_{logical_key}"),
                          getattr(Qt, modifiers), scan, native_vk, 0)
        app.sendEvent(dialog, event)
        if dialog.isVisible():
            dialog.reject()

    QTimer.singleShot(0, capture)
    QTest.mouseClick(table.record_key_button, Qt.LeftButton)
    saved = table.collect_value()
    assert saved[0]["key"] == key_name
    table.load_value(saved)
    assert table.collect_value() == saved
    assert validate_keyboard_request(InputRequest(action="key_press", key=key_name))[0]

    # Query the local layout, but intercept SendInput before it reaches Windows.
    mapper = ctypes.windll.user32.MapVirtualKeyW
    user32 = SimpleNamespace(MapVirtualKeyW=mapper, SendInput=lambda *_: 1)
    kernel32 = SimpleNamespace(GetLastError=lambda: 0, SetLastError=lambda _: None)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32, kernel32=kernel32))
    for key_up in (False, True):
        evidence = _windows_sendinput_scancode_event(saved[0]["key"], key_up=key_up)
        assert evidence["virtual_key"] == output_vk
        assert evidence["scan_code"] == scan & 0xFF
        assert evidence["flags"] == 0x8 | int(extended) | (0x2 if key_up else 0)
    table.close()


def link(source, port, destination, kind="exec", destination_port=None):
    return BlueprintV2Edge(f"{source}-{port}-{destination}", kind, source, port, destination,
                           destination_port or ("exec_in" if kind == "exec" else port))


def add_pool(project, pool):
    project.resources.append(pool)
    node_id = f"{pool.id}_ref"
    project.nodes.append(BlueprintV2Node(node_id, "resource.weighted_action_pool", params={"resource_id": pool.id}))
    return node_id


def product_project():
    fixture = load_blueprint_v2(ASSETS / "tap_20hz_key_press.blueprint_v2.json")
    return BlueprintV2Project(name="Isolated keyboard actions", entry_node="start",
        settings=fixture.settings, resources=fixture.resources, nodes=fixture.nodes[:3] + [BlueprintV2Node("start", "core.start")])


def add_selector(project, selector_id, pool_ref=""):
    project.nodes.append(BlueprintV2Node(selector_id, SELECT_SPEC))
    project.edges.extend(link(source, port, selector_id, "resource") for source, port in (
        ("output", "output_transport"), ("policy", "supervised_desktop_io_policy"),
    ))
    if pool_ref:
        project.edges.append(link(pool_ref, POOL_TYPE, selector_id, "resource"))


def save(project, tmp_path, name="pool"):
    path = tmp_path / f"{name}.blueprint_v2.json"
    save_blueprint_v2(project, path)
    return path


def run(path, tmp_path, *, input_service=None, live=False, input_executor=None):
    owner = CanonicalApplicationRunService(journal_path=tmp_path / "journal.json")
    try:
        return owner.run(
            CanonicalApplicationRunRequest(path, execution_mode="live_auto" if live else "dry_run",
                operator_confirmed_real_input=live, strategy_memory_commit_authorized=False),
            services=RuntimeServiceBundle(input_service=input_service, input_window_service=Window(),
                input_executor=input_executor),
        )
    finally:
        owner.close_task_journal()


def result(outcome, node_id):
    return outcome.result.data_outputs[node_id]["pool_result"]


def test_relative_weight_boundaries_and_cooldown_expiration():
    actions = [action("short", weight=10, cooldown=100), action("middle", weight=30, cooldown=500),
        action("long", weight=60), action("zero", weight=0), action("disabled", enabled=False)]

    class FixedRandom(Random):
        def __init__(self, value):
            super().__init__(0)
            self.value = value

        def random(self):
            return self.value

    for probability, expected in ((0, "short"), (.099, "short"), (.101, "middle"), (.399, "middle"), (.401, "long"), (.999, "long")):
        selected, weights, _ = select_action(actions, {}, 10, choose=FixedRandom(probability).choices)
        assert selected["action_id"] == expected
        assert weights == {"short": 10, "middle": 30, "long": 60}
    selected, weights, remaining = select_action(actions, {"short": 10.1, "middle": 10.5, "long": 70}, 10)
    assert selected is None and not weights and remaining["long"] == 60_000
    selected, weights, remaining = select_action(actions, {"short": 10.1, "middle": 10.5, "long": 70}, 10.1)
    assert selected["action_id"] == "short" and weights == {"short": 10} and remaining["short"] == 0


def test_canonical_pool_scope_reset_and_new_run(tmp_path, monkeypatch):
    project = product_project()
    first = add_pool(project, resource("north", action("heavy", "q"), action("light", "w", cooldown=90_000),
        action("off", "z", enabled=False), action("zero", "v", weight=0)))
    other = add_pool(project, resource("south", action("heavy", "e", weight=8, cooldown=100_000)))
    project.nodes.extend([BlueprintV2Node("north_duplicate_ref", "resource.weighted_action_pool",
        params={"resource_id": "north"}), BlueprintV2Node("reset", RESET_SPEC)])
    for name, ref in (("first", first), ("second", "north_duplicate_ref"), ("blocked", first),
                      ("other", other), ("still_blocked", other), ("after_reset", first)):
        add_selector(project, name, ref)
    project.edges.extend([link("start", "success", "first"), link("first", "success", "second"),
        link("second", "success", "blocked"), link("blocked", "no_available_action", "other"),
        link("other", "success", "reset"), link(first, POOL_TYPE, "reset", "resource"),
        link("reset", "success", "still_blocked"), link("still_blocked", "no_available_action", "after_reset")])
    path = save(project, tmp_path)
    input_service, ports = isolated_inputs(monkeypatch)
    for _ in range(2):
        ports.events.clear()
        out = run(path, tmp_path, input_service=input_service, live=True)
        assert out.receipt.ok, out.receipt.error
        assert out.receipt.standard_compiler and out.receipt.unique_runner and not out.receipt.second_runner
        assert out.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] and not ports.held
        assert len(ports.events) == 8
        assert {event["key"] for event in ports.events[:4]} == {"q", "w"}
        assert result(out, "first")["available_weights"] == {"heavy": 1, "light": 1}
        assert result(out, "second")["available_count"] == 1
        for node_id in ("blocked", "still_blocked"):
            assert result(out, node_id)["status"] == "no_available_action"
            assert result(out, node_id)["remaining_ms"] > 0 and node_id not in out.result.input_results
        assert result(out, "after_reset")["available_count"] == 2
        assert result(out, "other")["effect"] == "EFFECT_UNKNOWN"
        receipt = out.result.input_results["first"]["metadata"]
        assert receipt["output_dispatch_lifecycle"]["phase"] == "COMPLETED"
        assert receipt["key_press_release"]["up_confirmed"]
        assert receipt["weighted_action_id"] == result(out, "first")["selected_action"]["action_id"]
    assert all(call["duration"] == .01 for call in input_service.calls)


def test_flattened_child_and_parent_share_explicit_resource(tmp_path, monkeypatch):
    child = product_project()
    child.nodes.append(BlueprintV2Node("after", "core.log"))
    add_selector(child, "choose")
    child.edges = child.edges + [link("start", "success", "choose"), link("choose", "no_available_action", "after")]
    child.blueprint_interface = BlueprintInterfaceDefinition("interface.pool", "definition.pool", "",
        ports=[BlueprintInterfacePort("in", direction="input", edge_kind="exec", port_type="exec"),
               BlueprintInterfacePort("out", direction="output", edge_kind="exec", port_type="exec"),
               BlueprintInterfacePort("pool", direction="input", edge_kind="resource", port_type=POOL_TYPE, required=True),
               BlueprintInterfacePort("io", direction="input", edge_kind="resource", port_type="output_transport", required=True),
               BlueprintInterfacePort("policy", direction="input", edge_kind="resource", port_type="supervised_desktop_io_policy", required=True)],
        bindings=[BlueprintInterfaceBinding("in", "start", "exec_in"), BlueprintInterfaceBinding("out", "after", "success"),
                  BlueprintInterfaceBinding("pool", "choose", POOL_TYPE), BlueprintInterfaceBinding("io", "choose", "output_transport"),
                  BlueprintInterfaceBinding("policy", "choose", "supervised_desktop_io_policy")])
    child.nodes = [node for node in child.nodes if node.id not in {"output", "policy", "window"}]
    child.resources.clear()
    child.edges = [edge for edge in child.edges if edge.kind != "resource"]
    # A log exposes an exec_in port for the caller's entry.
    child.nodes[0].spec = "core.log"
    child.blueprint_interface.revision_or_hash = canonical_interface_revision(child.blueprint_interface)
    child_path = save(child, tmp_path, "child")
    root = product_project()
    ref = add_pool(root, resource("shared", action("only")))
    add_selector(root, "parent_choice", ref)
    root.subblueprints = [BlueprintV2SubBlueprintRef("child_ref", child_path.name)]
    root.subblueprint_instances = [SubBlueprintInstance("next_room", "child_ref",
        resolved_definition_document_id=child.blueprint_interface.definition_document_id,
        pinned_interface_revision_or_hash=child.blueprint_interface.revision_or_hash)]
    root.edges.extend([link("start", "success", "parent_choice"), link("parent_choice", "success", "next_room", destination_port="in"),
        link(ref, POOL_TYPE, "next_room", "resource", "pool"), link("output", "output_transport", "next_room", "resource", "io"),
        link("policy", "supervised_desktop_io_policy", "next_room", "resource", "policy")])
    service, ports = isolated_inputs(monkeypatch)
    out = run(save(root, tmp_path, "root"), tmp_path, input_service=service, live=True)
    assert out.receipt.ok, out.receipt.error
    assert result(out, "next_room/choose")["status"] == "no_available_action"
    assert [event["action"] for event in ports.events] == ["key_down", "key_up"]


def test_dry_run_and_semantic_binding(tmp_path):
    project = product_project()
    ref = add_pool(project, resource("semantic", action("swing", semantic="attack", weight=20)))
    add_selector(project, "first", ref)
    add_selector(project, "second", ref)
    project.edges.extend([link("start", "success", "first"), link("first", "success", "second")])
    path = save(project, tmp_path)
    with pytest.raises(ValueError, match="WEIGHTED_ACTION_POOL_BINDING_INVALID"):
        compile_saved_blueprint_product(path)
    profile = default_wasd_game_control_profile()
    project.resources.append(BlueprintV2Resource("controls", "game_control_profile", profile.display_name, profile.to_dict()))
    project.nodes.append(BlueprintV2Node("controls_ref", "resource.game_control_profile", params={"resource_id": "controls"}))
    project.edges.extend(link("controls_ref", "game_control_profile", name, "resource") for name in ("first", "second"))
    out = run(save(project, tmp_path), tmp_path)
    assert out.receipt.ok, out.receipt.error
    for name in ("first", "second"):
        assert result(out, name)["status"] == "simulated"
        assert result(out, name)["input_issue_state"] == "NOT_ISSUED"
        assert result(out, name)["selected_action"]["key"] == "j"
        assert result(out, name)["available_count"] == 1


def test_cooldown_expires_during_post_action_wait(tmp_path, monkeypatch):
    project = product_project()
    ref = add_pool(project, resource("quick", action("one", cooldown=30, wait=60)))
    add_selector(project, "first", ref)
    add_selector(project, "second", ref)
    project.edges.extend([link("start", "success", "first"), link("first", "success", "second")])
    service, ports = isolated_inputs(monkeypatch)
    out = run(save(project, tmp_path), tmp_path, input_service=service, live=True)
    assert out.receipt.ok, out.receipt.error
    assert result(out, "second")["remaining_cooldown_ms"] == {"one": 0}
    assert [event["action"] for event in ports.events] == ["key_down", "key_up"] * 2


@pytest.mark.parametrize("command,terminal", [("stop", "stopped"), ("cancel", "cancelled")])
def test_post_action_wait_responds_to_original_run_control(tmp_path, monkeypatch, command, terminal):
    project = product_project()
    ref = add_pool(project, resource("pause_point", action("first", wait=3_000)))
    add_selector(project, "first", ref)
    add_selector(project, "next", ref)
    project.edges.extend([link("start", "success", "first"), link("first", "success", "next")])
    service, ports = isolated_inputs(monkeypatch)
    owner = CanonicalApplicationRunService(journal_path=tmp_path / "journal.json")
    original_sleep = RunControl.sleep

    def issue_command(control, seconds, **kwargs):
        if kwargs["detail"] == "weighted_action_pool":
            assert seconds == 3 and not ports.held
            assert owner.command(control.run_id, command, reason="explicit test control").accepted
        return original_sleep(control, seconds, **kwargs)

    monkeypatch.setattr(RunControl, "sleep", issue_command)
    try:
        out = owner.run(CanonicalApplicationRunRequest(save(project, tmp_path),
            execution_mode="live_auto", operator_confirmed_real_input=True,
            strategy_memory_commit_authorized=False),
            services=RuntimeServiceBundle(input_service=service, input_window_service=Window()))
    finally:
        owner.close_task_journal()
    assert out.receipt.run_state == terminal
    assert out.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert result(out, "first")["input_issue_state"] == "ISSUED"
    assert [event["action"] for event in ports.events] == ["key_down", "key_up"]
    assert "next" not in out.result.visited


@pytest.mark.parametrize("issue_state", ["NOT_ISSUED", "UNKNOWN"])
def test_missing_issue_evidence_leaves_the_pool_ready(tmp_path, issue_state):
    project = BlueprintV2Project(name="Input result boundary", entry_node="a",
        settings={"real_input": False, "dry_run": True},
        nodes=[BlueprintV2Node("a", SELECT_SPEC), BlueprintV2Node("b", SELECT_SPEC)])
    ref = add_pool(project, resource("sample", action("one")))
    project.edges.extend([link(ref, POOL_TYPE, name, "resource") for name in ("a", "b")])
    project.edges.append(link("a", "failure", "b"))
    attempted = []

    def input_executor(node, _plan, _recognition):
        attempted.append(node.id)
        # This port substitutes only the unavailable backend result. The
        # formal compiler, Runner and branch evaluation still run unchanged.
        if issue_state == "UNKNOWN":
            raise RuntimeError("isolated executor interruption")
        return RuntimeInputResult(False, "isolated refusal", {
            "ok": False, "dry_run": False, "backend": "isolated",
            "metadata": {"input_issued": False}, "error": "isolated refusal",
        })

    out = run(save(project, tmp_path), tmp_path, input_executor=input_executor)
    assert not out.receipt.ok and out.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert attempted == ["a", "b"]  # The second attempt comes only from the authored failure branch.
    for name in attempted:
        assert result(out, name)["input_issue_state"] == issue_state
        assert result(out, name)["available_count"] == 1


def test_workbench_add_copy_edit_link_and_reopen(shell, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog, QDialogButtonBox, QPushButton
    from automation_studio.ui_qt import main_window
    from automation_studio.ui_qt.widgets.guided_resource_editor import WeightedActionPoolTable

    profile = default_wasd_game_control_profile()
    path = save(BlueprintV2Project(name="Pool authoring",
        nodes=[BlueprintV2Node("start", "core.start")], entry_node="start",
        resources=[BlueprintV2Resource("keyboard", "game_control_profile", "Keyboard profile", profile.to_dict())]),
        tmp_path)
    document = shell.load_project(path)

    def add_or_copy(dialog):
        widget = dialog.findChild(WeightedActionPoolTable)
        table = widget.table
        if table.rowCount() == 0:
            dialog.name_edit.setText("Workshop")
            add = next(button for button in widget.findChildren(QPushButton) if button.text() == "新增动作")
            for index in range(12):
                add.click()
                item = table.item(index, 1)
                table.closePersistentEditor(item)
                item.setText(f"Action {index + 1}")
                table.item(index, 2).setText(f"f{index + 1}")
                table.item(index, 4).setText(str(index * 10 + 1))
                table.item(index, 5).setText(str(index * 500))
            semantic = table.cellWidget(0, 3)
            semantic.setCurrentIndex(semantic.findData("attack"))
            table.item(11, 0).setCheckState(Qt.Unchecked)
        else:
            dialog.name_edit.setText("Studio")
            table.setCurrentCell(0, 1)
            next(button for button in widget.findChildren(QPushButton) if button.text() == "删除所选").click()
            table.item(0, 2).setText("g")
            table.item(0, 4).setText("25")
            table.item(0, 5).setText("6000")
        dialog.buttons.button(QDialogButtonBox.Save).click()
        assert dialog.result() == QDialog.Accepted, dialog.editor.issue_label.text()
        return dialog.result()

    monkeypatch.setattr(main_window.GuidedResourceCreationDialog, "exec", add_or_copy)
    first = shell._add_resource_of_type(POOL_TYPE)
    shell.resource_panel.select_resource(first.id)
    shell.resource_panel.duplicate_pool_btn.click()
    second = next(pool for pool in document.project.resources if pool.resource_type == POOL_TYPE and pool.id != first.id)
    assert len(first.value["actions"]) == 12
    assert len(second.value["actions"]) == 11 and second.name == "Studio"
    shell.resource_panel.select_resource(second.id)
    shell.resource_panel.create_ref_btn.click()
    reference = next(node for node in document.project.nodes if node.params.get("resource_id") == second.id)
    selector = shell._add_node_at_position(shell.registry.get(SELECT_SPEC), 280, 70)
    reset = shell._add_node_at_position(shell.registry.get(RESET_SPEC), 580, 70)
    for edge in [
        link("start", "success", selector.id), link(selector.id, "success", reset.id),
        link(reference.id, POOL_TYPE, selector.id, "resource"), link(reference.id, POOL_TYPE, reset.id, "resource"),
    ]:
        shell._create_edge_from_ports(
            SimpleNamespace(node_id=edge.src_node, port_name=edge.src_port, layer=edge.kind),
            SimpleNamespace(node_id=edge.dst_node, port_name=edge.dst_port, layer=edge.kind),
        )
    assert len(document.project.edges) == 4
    shell.save_project()
    assert shell.close_document(document.document_id)
    reopened = shell.load_project(path)
    assert [(pool.id, pool.value) for pool in reopened.project.resources if pool.resource_type == POOL_TYPE] == [
        (first.id, first.value), (second.id, second.value),
    ]
    shell._on_resource_selected(second.id)
    table = shell.details._guided_resource_editor.findChild(WeightedActionPoolTable).table
    assert table.item(0, 2).text() == "g" and table.item(0, 5).text() == "6000"
    plan = compile_saved_blueprint_product(path).plan
    for node_id in (selector.id, reset.id):
        assert plan.node_map()[node_id].params["compiled_weighted_action_pool"]["scope"] == second.id
