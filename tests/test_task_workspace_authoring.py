from copy import deepcopy
from dataclasses import replace

import pytest
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton, QSpinBox

from automation_studio.blueprint_v2 import BlueprintV2Resource, load_blueprint_v2, make_blank_project, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest
from automation_studio.canonical_parent_instance_authoring import (
    apply_canonical_parent_instance_creation, plan_canonical_parent_instance_creation,
)
from automation_studio.nodes import default_registry
from automation_studio.run_battle_report import BATTLE_REPORT_VIEW
from automation_studio.run_reports import read_run_battle_report, write_run_reports
from automation_studio.task_workspace_authoring import TaskWorkspaceAuthoring
from automation_studio.ui_qt.dialogs.conditional_task_dialog import ConditionalTaskDialog
from automation_studio.ui_qt.dialogs.task_workspace_dialog import TaskWorkspaceDialog
from tests.test_blueprint_debug_navigation import app, isolated, shell
from tests.test_scoped_watcher_handoff import PanelPixels, add_observer, recording_services, watched_project
from tests.test_task_flow_timed_directional_action import execute, isolated_inputs, owner


REGRESSION_META = {
    "tiers": ("focused",), "area": "task_workspace_authoring", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True,
    "materializes_shared_artifact": False,
}


def source(tmp_path):
    path = watched_project(tmp_path)
    project = load_blueprint_v2(path)
    base = load_blueprint_v2("examples/task_flow_timed_directional_action.blueprint_v2.json")
    copied_nodes = {"goal", "module", "invoke"}
    project.nodes = base.nodes + [n for n in project.nodes if n.id in {
        "source", "watch_a", "watch_a_points", "postcondition", "postcondition_points",
    }]
    project.edges = base.edges + [e for e in project.edges if e.kind == "resource" and e not in base.edges]
    project.watchers.clear()
    project.settings["max_steps"] = 350
    next(n for n in project.nodes if n.id == "module").params.update(direction="右", hold_ms=4000)
    for node in tuple(project.nodes):
        if node.id in copied_nodes:
            modified = replace(node, id=node.id + "_b", title="阶段 B " + node.title, params=dict(node.params))
            if node.id == "module":
                modified.params["direction"] = "左"
            project.nodes.append(modified)
    for edge in base.edges:
        if edge.src_node in copied_nodes or edge.dst_node in copied_nodes:
            project.edges.append(replace(edge, id=edge.id + "_b",
                src_node=edge.src_node + "_b" if edge.src_node in copied_nodes else edge.src_node,
                dst_node=edge.dst_node + "_b" if edge.dst_node in copied_nodes else edge.dst_node))
    add_observer(project, "watch_b", "b")
    add_observer(project, "watch_c", "a")
    for node in project.nodes:
        if node.id in {"watch_a", "watch_b", "watch_c", "postcondition"}:
            node.title = node.id
    registry = default_registry()
    original = project.subblueprint_instances[0].instance_id
    for instance, name in (("transfer", "转入下一阶段"), ("followup", "下一阶段任务")):
        plan = plan_canonical_parent_instance_creation(project, parent_path=path,
            child_path=tmp_path / "modules/conditional_action.blueprint_v2.json", registry=registry,
            instance_id=instance, display_name=name)
        apply_canonical_parent_instance_creation(project, plan)
        project.edges.extend(replace(e, id=e.id + instance, dst_node=instance) for e in tuple(project.edges)
                             if e.kind == "resource" and e.dst_node == original)
    # Each phase can reach this same terminal without constructing a parallel runner.
    project.resources = [next((r for r in project.resources if r.id == item.id), item) for item in base.resources] + [
        item for item in project.resources if item.id not in {r.id for r in base.resources}]
    save_blueprint_v2(project, path)
    return path


def pick(widget, value):
    values = [widget.itemData(index) for index in range(widget.count())]
    assert value in values, (value, values)
    index = values.index(value)
    widget.setCurrentIndex(index)


def test_qt_workspace_authors_saved_phase_handoff_and_reads_battle(shell, owner, tmp_path, monkeypatch):
    path = source(tmp_path)
    child_path = tmp_path / "modules/conditional_action.blueprint_v2.json"
    child_bytes = child_path.read_bytes()
    shell.load_project(path)
    original = shell.project.to_dict()
    interactions = []
    inner = iter([
        ("新建阶段", "阶段 A", "goal"), ("新建阶段", "阶段 B", "goal_b"),
        ("添加条件任务", "第一条件", "watch_a", "conditional_action_instance", "postcondition", None),
        ("添加条件任务", "切换条件", "watch_b", "transfer", "", "阶段 B"),
        ("添加条件任务", "新阶段条件", "watch_c", "followup", "", None),
    ])

    def apply_form(dialog):
        title, name, *values = next(inner)
        assert title == dialog.windowTitle()
        dialog.findChild(QLineEdit).setText(name)
        combos = dialog.findChildren(QComboBox)
        if title == "新建阶段":
            pick(combos[0], values[0])
        else:
            observer, child, check, phase = values
            pick(combos[0], observer)
            pick(combos[1], child)
            pick(combos[4], check)
            failure_selector = next(combo for combo in combos if combo.itemText(0) == "选择出口…")
            pick(failure_selector, ("done", "exec_in"))
            if phase:
                next(combo for combo in combos if combo.itemText(0) == "按原输入契约恢复默认行为").setCurrentText(phase)
            interactions.append(7 if phase or check else 6)
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
        assert dialog.result() == QDialog.Accepted, [label.text() for label in dialog.findChildren(QLabel)]
        return dialog.result()

    def make_workspace(dialog):
        dialog.goal_name.setText("持续执行任务")
        buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
        buttons["应用主目标"].click()
        phases = buttons["新建阶段…"]
        phases.click()
        phases.click()
        dialog.phase.setCurrentText("阶段 A")
        dialog.add_task.click()
        dialog.add_task.click()
        assert dialog.tasks.count() == 2
        dialog.phase.setCurrentText("阶段 B")
        dialog.add_task.click()
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Close).click()
        return dialog.result()

    monkeypatch.setattr(QDialog, "exec", apply_form)
    monkeypatch.setattr(TaskWorkspaceDialog, "exec", make_workspace)
    shell.edit_task_workspace_dialog()
    assert interactions == [7, 7, 6]
    assert len(shell.project.watchers) == 3 and shell.project.nodes[0].params["goal_name"] == "持续执行任务"
    changed = shell.project.to_dict()
    for _ in range(6):
        shell.undo()
    assert shell.project.to_dict() == original
    for _ in range(6):
        shell.redo()
    assert shell.project.to_dict() == changed
    shell.save_project()
    shell.load_project(path)
    saved = load_blueprint_v2(path)
    graph = TaskWorkspaceAuthoring(saved, default_registry(), path)
    assert graph.goal().params["goal_name"] == "持续执行任务"
    assert [len(graph.watched_tasks(key)) for key in graph.phases] == [2, 1]
    assert graph.labels["transfer"] == "转入下一阶段"
    assert child_path.read_bytes() == child_bytes
    assert len([e for e in saved.edges if e.enabled and e.kind == "exec"]) - len([
        e for e in original["edges"] if e["enabled"] and e["kind"] == "exec"]) == 21

    service, ports = isolated_inputs(monkeypatch)

    def visible(_):
        if "q" in ports.held:
            return ("ack",)
        if "a" in ports.held:
            return ("a", "b")
        downs = sum(row["action"] == "key_down" and row["key"] == "d" for row in ports.events)
        return ("a",) if downs == 1 else ("b",)

    services = recording_services(service, PanelPixels(visible))
    ticket = execute(owner, path, services, reserved=True)
    key_down = ports.keyDown

    def stop_on_second_phase_resume(key):
        assert not ports.held
        key_down(key)
        if key == "a" and sum(row["action"] == "key_down" and row["key"] == "a" for row in ports.events) == 2:
            owner.command(ticket.run_id, "stop", reason="H1 independent acceptance")

    ports.keyDown = stop_on_second_phase_resume
    outcome = owner.execute(ticket, services=services)
    assert outcome.receipt.unique_runner and outcome.receipt.standard_compiler
    assert outcome.receipt.run_state == "stopped", outcome.receipt.error
    assert [event["key"] for event in ports.events] == list("ddqqddqqaaqqaa")
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert outcome.result.condition_handoff_counts == {watcher.id: 1 for watcher in saved.watchers}
    assert any(e.node_id == "postcondition" and e.outcome == "success" for e in outcome.result.trace)
    report = read_run_battle_report(write_run_reports(outcome.result, canonical_outcome=outcome,
        output_dir=tmp_path / "reports", include_project_mirror=False)["canonical_run_evidence.json"])
    dialog = TaskWorkspaceDialog(graph, battle_report=report)
    phase_a = next(iter(graph.phases))
    pick(dialog.phase, phase_a)
    assert "已接纳交接 1" in dialog.task_status.text()
    assert "确认释放 1" in dialog.task_status.text()
    assert "获准恢复 1" in dialog.task_status.text()
    dialog.findChild(QListWidget).setCurrentRow(1)
    dialog.locate.click()
    assert dialog.location == ("node", "watch_b")

    def edit_existing(card):
        assert card.trigger.currentData() == "watch_a"
        card.watch_numbers["interval_ms"].setValue(150)
        card.apply_button.click()
        return card.result()

    monkeypatch.setattr(ConditionalTaskDialog, "exec", edit_existing)
    dialog = TaskWorkspaceDialog(graph, battle_report=report)
    pick(dialog.phase, phase_a)
    dialog.edit_task.click()
    updated = dialog.graph.project
    assert updated.watchers[0].interval_ms == 150
    assert updated.edges == saved.edges and updated.subblueprint_instances == saved.subblueprint_instances
    assert dialog.task_status.text() == ""


def test_workspace_refuses_to_replace_other_flow(tmp_path):
    from automation_studio.blueprint_v2 import BlueprintV2Edge

    path = source(tmp_path)
    graph = TaskWorkspaceAuthoring(load_blueprint_v2(path), default_registry(), path)
    project, phase = graph.set_phase("Current phase", "goal", initial=True)
    project.edges.append(BlueprintV2Edge("owned-dispatch", "exec", "invoke", "dispatched", "done", "exec_in"))
    graph = TaskWorkspaceAuthoring(project, default_registry(), path)
    before = project.to_dict()
    child = "conditional_action_instance"
    with pytest.raises(ValueError, match="出口属于其他流程"):
        graph.add_watched_task(phase, name="Candidate", observer="watch_a",
            child_entry=next(iter(graph.child_inputs[child])), success_exit=next(iter(graph.child_outputs[child])),
            check="postcondition", exit_target=("done", "exec_in"), next_phase="",
            interval_ms=300, stable_hits=1, cooldown_ms=2000, priority=50)
    assert project.to_dict() == before


def prepare_h3_resources(project):
    existing = load_blueprint_v2("examples/task_flow_timed_directional_action.blueprint_v2.json")
    next(resource for resource in existing.resources if resource.id == "policy").value["max_actions"] = 32
    project.resources = [*existing.resources,
        BlueprintV2Resource("window", "capture_source", "测试窗口", value={
            "schema": "capture_source_resource_v0_1", "source_id": "window", "source_kind": "window_client",
            "target_role": "primary", "coordinate_space": "window_client",
            "roi": {"unit": "normalized", "x": 0, "y": 0, "width": 1, "height": 1},
        }),
        BlueprintV2Resource("points", "color_point_set", "品红测试色", value={
            "space": "window_client", "points": [{"x": 40, "y": 24, "color": "#dc23b4"}],
        }),
        BlueprintV2Resource("region", "region", "测试客户区", value={
            "x": 0, "y": 0, "width": 320, "height": 240, "space": "window_client",
        }),
    ]


def test_blank_saved_workspace_authors_binds_runs_and_restores(shell, owner, tmp_path, monkeypatch):
    child_fixture = tmp_path / "child-fixture"
    child_fixture.mkdir()
    watched_project(child_fixture)
    child_path = child_fixture / "modules/conditional_action.blueprint_v2.json"
    child_bytes = child_path.read_bytes()
    path = tmp_path / "blank.blueprint_v2.json"
    shell.new_blank_project()
    assert shell.project.to_dict()["nodes"] == [] and not shell.project.entry_node
    save_calls = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: save_calls.append(True) or (str(path), ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(child_path), ""))
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Cancel)
    action = next(action for action in shell.menuBar().actions() if action.objectName() == "open_task_workspace")
    action.trigger()
    assert save_calls == [] and shell.project_path is None
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    cancel_card = False

    def button(dialog, text):
        return next(widget for widget in dialog.findChildren(QPushButton) if widget.text() == text)

    def apply_form(dialog):
        title = dialog.windowTitle()
        dialog.findChild(QLineEdit).setText("巡检" if title == "新建阶段" else "观察命中处理")
        form = dialog.findChild(QFormLayout)
        widgets = {form.labelForField(widget).text(): widget for widget in dialog.findChildren(QComboBox) + dialog.findChildren(QSpinBox)
                   if form.labelForField(widget) is not None}
        if title == "新建阶段":
            widgets["方向"].setCurrentText("右")
            widgets["保持时间 ms"].setValue(1200)
        else:
            pick(widgets["观察区域"], "region")
            widgets["采样间隔 ms"].setValue(100)
            widgets["冷却 ms"].setValue(0)
            button(dialog, "选择已保存子蓝图文件…").click()
            if cancel_card:
                assert widgets["执行子蓝图"].count() == 1
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Cancel).click()
                return dialog.result()
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
        assert dialog.result() == QDialog.Accepted, [label.text() for label in dialog.findChildren(QLabel)]
        return dialog.result()

    def run_workspace(dialog):
        nonlocal cancel_card
        assert path.exists() and not load_blueprint_v2(path).nodes
        dialog.goal_name.setText("窗口状态巡检")
        button(dialog, "应用主目标").click()
        assert shell.project.nodes and dialog.graph.project is shell.project
        button(dialog, "新建阶段…").click()
        assert dialog.graph.project is shell.project and dialog.graph.phases
        before = shell.project.to_dict(), len(shell.undo_stack)
        cancel_card = True
        dialog.add_task.click()
        assert (shell.project.to_dict(), len(shell.undo_stack)) == before
        assert child_path.read_bytes() == child_bytes
        cancel_card = False
        dialog.add_task.click()
        assert dialog.graph.project is shell.project and len(shell.project.subblueprint_instances) == 1
        dialog.accept()
        return dialog.result()

    def prepare_resources(dialog):
        assert path.exists() and not load_blueprint_v2(path).entry_node
        button(dialog, "打开资源面板").click()
        return dialog.result()

    monkeypatch.setattr(QDialog, "exec", apply_form)
    monkeypatch.setattr(TaskWorkspaceDialog, "exec", prepare_resources)
    action = next(action for action in shell.menuBar().actions() if action.objectName() == "open_task_workspace")
    action.trigger()
    assert shell.project_path == path and not shell.project.nodes
    shell._begin_edit("添加既有正式资源")
    prepare_h3_resources(shell.project)
    shell._mark_dirty("已准备正式资源")
    save_blueprint_v2(shell.project, tmp_path / "resource-ready.blueprint_v2.json")
    ready = shell.project.to_dict()
    monkeypatch.setattr(TaskWorkspaceDialog, "exec", run_workspace)
    action.trigger()
    authored = shell.project.to_dict()
    shell.undo()
    assert not shell.project.subblueprints and not shell.project.subblueprint_instances and not shell.project.watchers
    shell.redo()
    assert shell.project.to_dict() == authored
    for _ in range(3):
        shell.undo()
    assert shell.project.to_dict() == ready
    for _ in range(3):
        shell.redo()
    shell.save_project()
    shell.load_project(path)
    saved = load_blueprint_v2(path)
    graph = TaskWorkspaceAuthoring(saved, default_registry(), path)
    assert graph.goal().params["goal_name"] == "窗口状态巡检" and len(saved.resources) == len(ready["resources"])
    phase = next(iter(graph.phases))
    goal_id = graph.phase_entry(phase)
    invoke = graph.defaults[goal_id]
    assert goal_id != graph.goal().id
    assert graph.nodes[invoke].params["allow_real_input"] is False
    assert graph._provider(invoke, "executor_bindings", "task.module_reference", "module_reference").params["dry_run_only"] is True
    assert len({(n.position.x, n.position.y) for n in [*saved.nodes, *saved.subblueprint_instances]}) == len(saved.nodes) + 1
    assert child_path.read_bytes() == child_bytes

    watcher = saved.watchers[0]
    assert {(e.dst_port, e.kind) for e in saved.edges if e.dst_node == watcher.watch_node} == {
        ("capture_source", "resource"), ("region", "resource"), ("color_points", "resource"),
    }
    assert any(e.kind == "resource" and e.dst_node == saved.subblueprint_instances[0].instance_id for e in saved.edges)
    _, ports = isolated_inputs(monkeypatch)
    request = CanonicalApplicationRunRequest(path, execution_mode="readonly_live_perception",
        run_timeout_ms=4200, strategy_memory_commit_authorized=False)
    ticket = owner.reserve(request)
    shell._runtime_worker_run_id = ticket.run_id
    shell._begin_runtime_document_binding()
    pixels = PanelPixels(lambda number: ("a",) if number in {1, 3} else ())
    outcome = owner.execute(ticket, services=recording_services(None, pixels))
    assert outcome.receipt.ok, outcome.receipt.error
    assert outcome.receipt.standard_compiler and outcome.receipt.unique_runner and not ports.events
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert outcome.result.condition_handoff_counts == {watcher.id: 2}, outcome.result.global_watcher_scheduler
    child_id = saved.subblueprint_instances[0].instance_id
    children = [event for event in outcome.result.trace if event.node_id.startswith(f"{child_id}/")]
    assert [event.outcome for event in children] == ["success", "success"]
    assert all("backend=dry_run" in event.detail for event in children)
    assert outcome.result.goal_dispatch_results[invoke]["dispatch_envelope"]["goal_id"] == f"task_goal:{goal_id}"
    scheduler = outcome.result.global_watcher_scheduler
    assert any(event["event"] == "watcher_rearmed" for event in scheduler["events"])
    preloaded = {}
    reports = write_run_reports(outcome.result, canonical_outcome=outcome, output_dir=tmp_path / "reports",
                                preloaded_into=preloaded, include_project_mirror=False)
    battle = preloaded[BATTLE_REPORT_VIEW]
    releases = [event for event in battle["timeline"] if event["event"] == "default_handoff_release"]
    assert len({event["frame_id"] for event in releases}) == 2
    assert all(event["release_confirmed"] and event["watcher_id"] == watcher.id for event in releases)
    assert sum(event["event"] == "default_handoff_return" and event["outcome"] == "resume"
               for event in battle["timeline"]) == 2
    shell._handle_runtime_worker_reports_ready({"paths": reports, "preloaded": preloaded})

    def read_workspace(dialog):
        dialog.phase.setCurrentIndex(1)
        assert outcome.run_id in dialog.task_status.text() and "已接纳交接 2" in dialog.task_status.text()
        return QDialog.Rejected

    monkeypatch.setattr(TaskWorkspaceDialog, "exec", read_workspace)
    action.trigger()


def test_h3_missing_ambiguous_and_incompatible_resources_leave_parent_intact(tmp_path):
    path = tmp_path / "blank.blueprint_v2.json"
    registry = default_registry()
    blank = make_blank_project()
    graph = TaskWorkspaceAuthoring(blank, registry, path)
    with pytest.raises(ValueError, match="缺少.*游戏控制配置"):
        graph.create_phase("空白阶段", direction="右", hold_ms=1200, resources={}, initial=True)
    assert not blank.nodes and not blank.entry_node
    prepare_h3_resources(blank)
    graph = TaskWorkspaceAuthoring(blank, registry, path)
    candidate, phase = graph.create_phase("阶段", direction="右", hold_ms=1200, resources={
        "game_control_profile": "controls", "supervised_desktop_io_policy": "policy", "output_transport": "output",
    }, initial=True)
    child_fixture = tmp_path / "child-fixture"
    child_fixture.mkdir()
    incompatible = watched_project(child_fixture)
    child_path = child_fixture / "modules/conditional_action.blueprint_v2.json"
    original = child_path.read_bytes()
    save_blueprint_v2(candidate, path)
    saved = path.read_bytes()
    candidate.resources.append(replace(next(r for r in candidate.resources if r.id == "output"), id="another_output"))
    graph = TaskWorkspaceAuthoring(candidate, registry, path)
    with pytest.raises(ValueError, match="多个父级匹配项"):
        graph.prepare_child(deepcopy(candidate), phase, child_path)
    with pytest.raises(ValueError, match="正式接口"):
        graph.prepare_child(deepcopy(candidate), phase, incompatible)
    assert not candidate.subblueprints and not candidate.subblueprint_instances
    assert path.read_bytes() == saved and child_path.read_bytes() == original
