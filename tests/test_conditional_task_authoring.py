from dataclasses import replace
from pathlib import Path

import pytest

from automation_studio.architecture_guard import guard_project_and_compiled_plan
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, load_blueprint_v2, save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import BlueprintV2Group
from automation_studio.canonical_product_run_service import CanonicalProductRunRequest, run_canonical_product
from automation_studio.conditional_task_authoring import ConditionalTaskAuthoring
from automation_studio.nodes import default_registry
from automation_studio.selected_graph_subblueprint_authoring import (
    SelectedGraphSubBlueprintRequest,
    extract_selected_graph_to_subblueprint,
)


def extracted_task(tmp_path: Path):
    registry = default_registry()
    path = tmp_path / "task.blueprint_v2.json"
    project = BlueprintV2Project(
        name="Conditional data task",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start"),
            BlueprintV2Node("phase", "state.set", params={"state_id": "review", "scope": "review"}),
            BlueprintV2Node("test", "logic.branch", params={"default_condition": True}),
            BlueprintV2Node("action", "core.log", params={"message": "Task executed"}),
            BlueprintV2Node("check", "state.assert", params={"expected_state": "review"}),
            BlueprintV2Node("done", "core.log", params={"message": "Check passed"}),
            BlueprintV2Node("recover", "core.log", params={"message": "Check failed"}),
            BlueprintV2Node("default", "core.log", params={"message": "Default executed"}),
        ],
        edges=[
            BlueprintV2Edge("s_p", "exec", "start", "success", "phase", "exec_in"),
            BlueprintV2Edge("p_t", "exec", "phase", "success", "test", "exec_in"),
            BlueprintV2Edge("t_a", "exec", "test", "true", "action", "exec_in"),
            BlueprintV2Edge("t_d", "exec", "test", "false", "default", "exec_in"),
            BlueprintV2Edge("a_d", "exec", "action", "success", "done", "exec_in"),
        ],
        groups=[BlueprintV2Group("context", "Context", node_ids=["test"], ui={"title_visible": True})],
    )
    save_blueprint_v2(project, path)
    extracted = extract_selected_graph_to_subblueprint(
        project, parent_path=path, registry=registry, selected_node_ids=["action"],
        request=SelectedGraphSubBlueprintRequest(module_id="task", display_name="Task"),
    )
    return path, registry, extracted


@pytest.mark.parametrize(
    ("condition", "expected_state", "ending", "executes"),
    [(True, "review", "done", True), (True, "other", "recover", True), (False, "review", "default", False)],
)
def test_routes_roundtrip_through_canonical_run(tmp_path, condition, expected_state, ending, executes):
    path, registry, extracted = extracted_task(tmp_path)
    graph = ConditionalTaskAuthoring(extracted.parent_candidate, registry, path)
    child_id = extracted.parent_plan.instance.instance_id
    child_exit = next(iter(graph.child_outputs[child_id]))
    before = extracted.child_path.read_bytes()
    candidate = graph.candidate(
        {
            child_exit: ("check", "exec_in"),
            ("check", "success"): ("done", "exec_in"),
            ("check", "failure"): ("recover", "exec_in"),
        },
        {"test": {"default_condition": condition}, "check": {"expected_state": expected_state}},
    )
    save_blueprint_v2(candidate, path)
    reopened = load_blueprint_v2(path)
    view = ConditionalTaskAuthoring(reopened, registry, path)
    assert view.route(child_exit) == ("check", "exec_in")
    assert view.route(("test", "true")) in view.child_inputs[child_id]
    assert view.route(("test", "false")) == ("default", "exec_in")
    assert extracted.child_path.read_bytes() == before
    guard = guard_project_and_compiled_plan(path, registry)
    assert guard.ok, [issue.format() for issue in guard.issues]

    outcome = run_canonical_product(CanonicalProductRunRequest(path))
    assert outcome.result is not None and outcome.result.ok, outcome.receipt
    assert outcome.result.visited[-1] == ending
    assert (f"{child_id}/action" in outcome.result.visited) is executes
    assert outcome.product_run.compiled.plan.meta["canonical_hierarchical_unique_runner"]

    next(edge for edge in reopened.edges if edge.id == "t_d").dst_node = "recover"
    save_blueprint_v2(reopened, path)
    assert ConditionalTaskAuthoring(load_blueprint_v2(path), registry, path).route(("test", "false")) == (
        "recover", "exec_in",
    )


def test_ambiguous_exec_route_cannot_be_replaced(tmp_path):
    path, registry, extracted = extracted_task(tmp_path)
    project = extracted.parent_candidate
    project.edges.append(BlueprintV2Edge("other", "exec", "test", "false", "recover", "exec_in"))
    before = project.to_dict()
    graph = ConditionalTaskAuthoring(project, registry, path)
    with pytest.raises(ValueError, match=r"test.false"):
        graph.candidate({("test", "false"): ("done", "exec_in")}, {})
    assert project.to_dict() == before


def test_qt_card_edits_routes_and_reads_node_view_changes(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QDialog
    from automation_studio.ui_qt.dialogs.conditional_task_dialog import ConditionalTaskDialog
    from automation_studio.ui_qt.main_window import ModularShellWindow
    from tests.qt_workspace_cleanup import clean_close_window

    app = QApplication.instance() or QApplication([])
    path, registry, extracted = extracted_task(tmp_path)
    graph = ConditionalTaskAuthoring(extracted.parent_candidate, registry, path)
    before = graph.project.to_dict()
    dialog = ConditionalTaskDialog(graph, "test")
    child_exit, route = next(iter(dialog.summary.items()))

    def select(combo, endpoint):
        combo.setCurrentIndex(next(row for row in range(combo.count()) if combo.itemData(row) == endpoint))

    select(route, ("check", "exec_in"))
    for source, target in (("success", "done"), ("failure", "recover")):
        combo = dialog.check_links["check", source]
        select(combo, (target, "exec_in"))
    dialog.apply_button.click()
    assert dialog.result() == QDialog.Accepted, dialog.status.text()
    assert graph.project.to_dict() == before
    save_blueprint_v2(dialog.candidate, path)

    reopened = load_blueprint_v2(path)
    next(edge for edge in reopened.edges if edge.id == "t_d").dst_node = "recover"
    save_blueprint_v2(reopened, path)
    dialog = ConditionalTaskDialog(ConditionalTaskAuthoring(load_blueprint_v2(path), registry, path), "test")
    assert dialog.links["test", "false"].currentData() == ("recover", "exec_in")
    assert dialog.summary[child_exit].currentData() == ("check", "exec_in")
    assert dialog.check_links["check", "failure"].currentData() == ("recover", "exec_in")
    dialog.reject()
    assert dialog.candidate is None

    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "qt_settings"))
    window = ModularShellWindow()
    try:
        document = window.load_project(path, replace_active=True, quiet=True)
        assert document is not None

        def change_default(dialog):
            select(dialog.links["test", "false"], ("default", "exec_in"))
            dialog.apply_button.click()
            return dialog.result()

        monkeypatch.setattr(ConditionalTaskDialog, "exec", change_default)
        action = next(action for action in window._subblueprint_menu.actions() if action.text() == "条件任务卡片…")
        action.trigger()
        assert document.dirty
        assert next(edge for edge in document.project.edges if edge.id == "t_d").dst_node == "default"
        window.undo()
        assert next(edge for edge in document.project.edges if edge.id == "t_d").dst_node == "recover"
        assert load_blueprint_v2(path).to_dict() == reopened.to_dict()
    finally:
        clean_close_window(window, app)


@pytest.mark.parametrize("active_scope", ["inspect", "departed"])
def test_card_scope_and_rearm_use_canonical_pixel_watcher(tmp_path, active_scope):
    from test_canonical_ocr_window_client_product import _services, _window
    from test_classic_vision_product_reachability import Pixels, project
    from test_product_window_target_binding_wb4 import _MutableWindowService

    class PanelPixels(Pixels):
        def capture_frame(self, **kwargs):
            self.hit_at = self.calls + 1 if self.calls != 2 else 999
            return super().capture_frame(**kwargs)

    registry = default_registry()
    path = tmp_path / "probe.blueprint_v2.json"
    original = project("watcher.color_match", real=True)
    original.edges = [edge for edge in original.edges if edge.id != "start_probe"]
    original.nodes.extend([
        BlueprintV2Node("phase", "state.set", params={"state_id": active_scope, "scope": active_scope}),
        BlueprintV2Node("gate", "orchestrator.bounded_cycle_gate", params={"max_cycles": 4}),
        BlueprintV2Node("idle", "core.log", params={"message": "Default"}),
        BlueprintV2Node("exit", "core.log", params={"message": "Done"}),
    ])
    original.edges.extend([
        BlueprintV2Edge("start_phase", "exec", "start", "success", "phase", "exec_in"),
        BlueprintV2Edge("phase_gate", "exec", "phase", "success", "gate", "exec_in"),
        BlueprintV2Edge("gate_probe", "exec", "gate", "continue", "probe", "exec_in"),
        BlueprintV2Edge("probe_idle", "exec", "probe", "failure", "idle", "exec_in"),
        BlueprintV2Edge("done_gate", "exec", "done", "success", "gate", "exec_in"),
        BlueprintV2Edge("idle_gate", "exec", "idle", "success", "gate", "exec_in"),
        BlueprintV2Edge("gate_exit", "exec", "gate", "completed", "exit", "exec_in"),
    ])
    save_blueprint_v2(original, path)
    extracted = extract_selected_graph_to_subblueprint(
        original, parent_path=path, registry=registry, selected_node_ids=["done"],
        request=SelectedGraphSubBlueprintRequest(module_id="panel_task", display_name="Panel task"),
    )
    graph = ConditionalTaskAuthoring(extracted.parent_candidate, registry, path)
    child_id = extracted.parent_plan.instance.instance_id
    entry = next(iter(graph.child_inputs[child_id]))
    candidate = graph.candidate(
        {("probe", "success"): entry},
        {"probe": {"scope": "inspect", "scope_policy": "active_scope", "rearm_on_disappear": True}},
    )
    pixels = PanelPixels()
    save_blueprint_v2(candidate, path)
    services = replace(_services(pixels), capture_window_service=_MutableWindowService([_window()]))
    outcome = run_canonical_product(CanonicalProductRunRequest(path, max_steps=40), services=services)
    assert outcome.receipt.ok and outcome.receipt.unique_runner, outcome.receipt.to_dict()
    assert outcome.result.visited[-1] == "exit"
    if active_scope == "inspect":
        assert pixels.calls == 4
        assert outcome.result.visited.count(f"{child_id}/done") == 2
        assert outcome.result.visited.count("idle") == 2
    else:
        assert pixels.calls == 0
        assert f"{child_id}/done" not in outcome.result.visited
        assert outcome.result.visited.count("idle") == 4
    assert outcome.result.input_results == {}
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
