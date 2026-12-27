import os
from copy import deepcopy
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
pytest.importorskip("PySide6")
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QDialogButtonBox
from automation_studio.ui_qt.dialogs.composition_authoring_dialogs import CompositionResourcesDialog, ExecutionBudgetDialog
from automation_studio.blueprint_v2 import BlueprintV2Edge, save_blueprint_v2, load_blueprint_v2
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
from tests.test_composition_resources_product import project_with_policies
from tests.test_composition_execution_budget import loop_graph
from tests.test_subblueprint_product_authoring_qt import editor


def test_canonical_instance_latched_connection_uses_mainwindow_undo_and_saved_edges(editor, monkeypatch):
    from automation_studio.subblueprint_authoring import publish_definition_and_plan
    from automation_studio.canonical_parent_instance_authoring import apply_canonical_parent_instance_creation
    from tests.test_subblueprint_product_authoring import completed_child
    window, app, module, path, errors = editor
    project = window.project
    plan = publish_definition_and_plan(project, parent_path=path, target=path.parent/"child.json",
        child=completed_child(window.registry), registry=window.registry)
    apply_canonical_parent_instance_creation(project, plan)
    project.subblueprint_instances[0].position.x = 13000
    window._refresh_project_views("Wide Canonical Instance")
    c = window.canvas
    c.centerOn(c._node_items["log"]); app.processEvents()
    source = c.mapFromScene(c._node_items["log"].port_scene_pos("success", "output"))
    QTest.mouseClick(c.viewport(), Qt.LeftButton, Qt.NoModifier, source)
    assert c._connect_latched
    instance = c._instance_items[plan.instance.instance_id]
    c.centerOn(instance); app.processEvents()
    target = c.mapFromScene(instance.port_scene_pos("begin", "input"))
    before = len(project.edges)
    QTest.mouseClick(c.viewport(), Qt.LeftButton, Qt.NoModifier, target)
    assert len(project.edges) == before + 1
    assert project.edges[-1].dst_node == plan.instance.instance_id
    window.undo(); assert len(window.project.edges) == before
    window.redo(); assert len(window.project.edges) == before + 1
    window.save_project()
    assert load_blueprint_v2(path).edges[-1].dst_node == plan.instance.instance_id
    assert not errors


def test_resource_preview_cancel_is_zero_mutation_and_explicit_apply_is_undoable(editor, monkeypatch):
    window, app, module, path, errors = editor
    project = project_with_policies()
    window.active_document.project = project
    window._refresh_project_views("Two Policies")
    before = project.to_dict()
    dialog = CompositionResourcesDialog(project, window.registry, path, window)
    dialog.show(); app.processEvents()
    dialog.target.setCurrentIndex(2)
    dialog.sources.item(0).setCheckState(Qt.Checked)
    QTest.mouseClick(dialog.rebind, Qt.LeftButton)
    assert len(dialog.candidate.resources) == 1
    assert project.to_dict() == before
    dialog.consumers.item(0).setCheckState(Qt.Unchecked)
    assert dialog.candidate.to_dict() == before  # changing selection invalidates old preview
    dialog.consumers.item(0).setCheckState(Qt.Checked)
    QTest.mouseClick(dialog.rebind, Qt.LeftButton)
    assert len(dialog.candidate.resources) == 1
    buttons = dialog.findChild(QDialogButtonBox)
    QTest.mouseClick(buttons.button(QDialogButtonBox.Cancel), Qt.LeftButton)
    assert dialog.result() == QDialog.Rejected and project.to_dict() == before
    candidate = dialog.candidate
    class ApprovedDialog:
        def __init__(self, *a): self.candidate = candidate
        def exec(self): return QDialog.Accepted
    monkeypatch.setattr(module, "CompositionResourcesDialog", ApprovedDialog)
    window.organize_composition_resources()
    assert len(window.project.resources) == 1
    window.undo(); assert len(window.project.resources) == 2
    window.redo(); assert len(window.project.resources) == 1
    window.save_project()
    assert len(load_blueprint_v2(path).resources) == 1
    assert not errors


def test_continuous_mode_is_saved_and_compiled_through_run_budget_dialog(editor, monkeypatch):
    window, _, module, path, errors = editor
    before = window.project.to_dict()

    class ContinuousBudget(ExecutionBudgetDialog):
        def exec(self):
            self.continuous.setChecked(True)
            self._refresh_analysis()
            assert "累计步数只作统计" in self.report.toPlainText()
            self.accept()
            return self.result()

    monkeypatch.setattr(module, "ExecutionBudgetDialog", ContinuousBudget)
    window.edit_execution_budget()
    assert window.project.settings["run_budget_mode"] == "continuous"
    window.undo()
    assert window.project.to_dict() == before
    window.redo()
    window.save_project()
    assert compile_saved_blueprint_product(path).plan.settings["run_budget_mode"] == "continuous"
    assert not window.runtime_command_island.live_test_enabled()
    assert not errors


def test_budget_normal_ui_save_undo_and_cancel(editor, monkeypatch):
    window, app, module, path, errors = editor
    project = loop_graph()
    next(node for node in project.nodes if node.id == "body").spec = "core.wait"
    next(node for node in project.nodes if node.id == "body").params = {"seconds": .5}
    window.active_document.project = project
    window._refresh_project_views("Budget fixture")
    before = window.project.to_dict()
    dialog = ExecutionBudgetDialog(window.project, path, window)
    dialog.show(); app.processEvents()
    dialog.automatic.click()
    dialog.steps.setValue(4321)
    assert dialog.max_steps() == 4321
    buttons = dialog.findChild(QDialogButtonBox)
    QTest.mouseClick(buttons.button(QDialogButtonBox.Cancel), Qt.LeftButton)
    assert window.project.to_dict() == before
    class ApprovedBudget(ExecutionBudgetDialog):
        def exec(self):
            self.automatic.setChecked(False)
            self.steps.setValue(4321)
            self.timeout_enabled.setChecked(True)
            self.timeout_seconds.setText("0.12")
            self.gates.item(0, 1).setText("19")
            self.gates.item(0, 2).setText("1100")
            self.gates.item(0, 3).setText("9")
            buttons = self.findChild(QDialogButtonBox)
            QTimer.singleShot(0, buttons.button(QDialogButtonBox.Save).click)
            return super().exec()

    monkeypatch.setattr(module, "ExecutionBudgetDialog", ApprovedBudget)
    window.edit_execution_budget()
    assert window.project.settings["max_steps"] == 4321
    assert window.project.settings["run_timeout_ms"] == 120
    window.undo(); assert window.project.to_dict() == before
    window.redo(); window.save_project()
    saved = load_blueprint_v2(path)
    assert saved.settings == {"max_steps": 4321, "run_timeout_ms": 120}
    plan = compile_saved_blueprint_product(path).plan
    assert plan.settings["run_timeout_ms"] == 120
    gate = plan.node_map()["gate"].params
    assert (gate["max_cycles"], gate["max_elapsed_ms"], gate["max_dispatches"]) == (19, 1100, 9)
    owner = CanonicalApplicationRunService(journal_path=path.parent / "budget-journal.json")
    try:
        outcome = owner.run(CanonicalApplicationRunRequest(path, strategy_memory_commit_authorized=False))
    finally:
        owner.close_task_journal()
    assert outcome.receipt.standard_compiler and outcome.receipt.unique_runner
    assert outcome.receipt.run_state == "timeout", outcome.receipt.error
    assert outcome.result.run_control["run_timeout_ms"] == 120
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]

    class AutomaticBudget(ExecutionBudgetDialog):
        def exec(self):
            self.automatic.setChecked(True)
            self.timeout_enabled.setChecked(False)
            self.accept()
            return self.result()

    monkeypatch.setattr(module, "ExecutionBudgetDialog", AutomaticBudget)
    window.edit_execution_budget()
    window.save_project()
    saved = load_blueprint_v2(path)
    assert "max_steps" not in saved.settings and "run_timeout_ms" not in saved.settings
    assert next(node for node in saved.nodes if node.id == "gate").params["max_cycles"] == 19
    assert not window.runtime_command_island.live_test_enabled()
    assert not errors


def test_budget_preview_only_shows_bound_policy_and_lists_each_enabled_gate(editor, monkeypatch):
    window, _, module, path, errors = editor
    project = load_blueprint_v2(Path("examples/boss_trial/boss_trial_basic.blueprint_v2.json"))
    policy = next(resource for resource in project.resources if resource.id == "policy")
    policy.value["max_total_duration_ms"] = 36_000_000
    unused = deepcopy(policy)
    unused.id, unused.value["policy_id"] = "unbound", "unbound_policy"
    project.resources.append(unused)
    gate = next(node for node in project.nodes if node.id == "gate")
    second = deepcopy(gate)
    second.id, second.title = "other_gate", "另一个闸门"
    second.params["max_elapsed_ms"] = 3_600_000
    disabled = deepcopy(second)
    disabled.id, disabled.enabled = "disabled_gate", False
    project.nodes.extend((second, disabled))
    window.active_document.project = project
    window._refresh_project_views("Policy budget fixture")
    before = project.to_dict()
    dialog = ExecutionBudgetDialog(project, path, window)
    assert dialog.gates.rowCount() == 2
    assert dialog.policy_resources.count() == 1 and dialog.policy_resources.currentData() == policy.id
    report = dialog.policy_summary.toPlainText()
    assert all(item in report for item in ("10 小时", "240 次", "12 次/秒", "突发额度：12 次"))
    assert "unbound" not in report
    dialog.automatic.setChecked(False)
    dialog.steps.setValue(100_000)
    dialog.timeout_enabled.setChecked(True)
    dialog.timeout_seconds.setText("30")
    dialog.gates.item(1, 1).setText("180000")
    dialog._refresh_analysis()
    report = dialog.report.toPlainText()
    assert "other_gate：180,000 个周期" in report
    assert "other_gate：循环时限 1 小时" in report
    assert "other_gate：循环时限长于整次运行超时" in report
    assert project.to_dict() == before
    # Continuous mode with global timeout disabled warns about active internal max_elapsed_ms & policy duration
    dialog.continuous.setChecked(True)
    dialog.timeout_enabled.setChecked(False)
    dialog._refresh_analysis()
    continuous_report = dialog.report.toPlainText()
    assert "累计步数只作统计" in continuous_report
    assert "other_gate 仍启用了内部循环时限" in continuous_report
    assert "已绑定真实输入策略时长为 10 小时" in continuous_report
    # Multi-hour finite budget (10h = 36,000,000 ms) is now valid; >24h (86,400,001 ms) is rejected
    dialog.gates.item(1, 2).setText("36000000")
    dialog._refresh_analysis()
    assert "other_gate：循环时限 10 小时" in dialog.report.toPlainText()
    dialog.gates.item(1, 2).setText("86400001")
    dialog.accept()
    assert dialog.result() == QDialog.Rejected
    assert "other_gate" in dialog.preview_status.text() and project.to_dict() == before

    class OpenPolicy(ExecutionBudgetDialog):
        def exec(self):
            self.open_policy.click()
            return self.result()

    opened = []
    monkeypatch.setattr(module, "ExecutionBudgetDialog", OpenPolicy)
    monkeypatch.setattr(window, "_open_resource_details_inspector", opened.append)
    window.edit_execution_budget()
    assert opened == [policy.id] and project.to_dict() == before and not errors


def test_budget_reads_shared_gate_without_editing_definition(editor):
    from automation_studio.canonical_parent_instance_authoring import apply_canonical_parent_instance_creation
    from automation_studio.subblueprint_authoring import publish_definition_and_plan
    from tests.test_subblueprint_product_authoring import completed_child

    window, _, _, path, _ = editor
    child = completed_child(window.registry)
    gate = child.nodes[-1]
    gate.spec, gate.params = "orchestrator.bounded_cycle_gate", {"max_cycles": 11}
    child.edges[-1].src_port = "continue"
    target = path.parent / "budget-shared-child.json"
    composition = publish_definition_and_plan(window.project, parent_path=path, target=target,
                                              child=child, registry=window.registry)
    apply_canonical_parent_instance_creation(window.project, composition)
    window.project.edges.append(BlueprintV2Edge("invoke", "exec", "log", "success",
                                                composition.instance.instance_id, "begin"))
    original_child = target.read_bytes()
    dialog = ExecutionBudgetDialog(window.project, path, window)
    assert dialog.gates.rowCount() == 1
    assert composition.instance.instance_id in dialog.gates.item(0, 0).text()
    assert dialog.gates.item(0, 1).text() == "11"
    assert not dialog.gates.item(0, 1).flags() & Qt.ItemIsEditable
    dialog.accept()
    assert dialog.result() == QDialog.Accepted and target.read_bytes() == original_child


def test_missing_shared_definition_in_resource_dialog_discards_preview(editor):
    from automation_studio.subblueprint_authoring import publish_definition_and_plan
    from automation_studio.canonical_parent_instance_authoring import apply_canonical_parent_instance_creation
    from tests.test_subblueprint_product_authoring import completed_child
    window, app, module, path, errors = editor
    target = path.parent / "disposable-child.json"
    plan = publish_definition_and_plan(window.project, parent_path=path, target=target,
        child=completed_child(window.registry), registry=window.registry)
    apply_canonical_parent_instance_creation(window.project, plan)
    before = window.project.to_dict()
    target.unlink()  # isolated fixture; no user definition is touched
    dialog = CompositionResourcesDialog(window.project, window.registry, path, window)
    dialog.show(); app.processEvents()
    assert "无法检查" in dialog.details.toPlainText()
    QTest.mouseClick(dialog.reuse, Qt.LeftButton)
    assert dialog.candidate.to_dict() == before
    assert not dialog.requires_unique_policy
    assert "无法检查" in dialog.details.toPlainText()
    buttons = dialog.findChild(QDialogButtonBox)
    QTest.mouseClick(buttons.button(QDialogButtonBox.Save), Qt.LeftButton)
    assert dialog.result() == QDialog.Rejected
    assert window.project.to_dict() == before and not errors


@pytest.mark.parametrize("policy_rebind", [False, True])
def test_dependency_change_at_resource_apply_is_reported_without_edit(editor, monkeypatch, policy_rebind):
    window, app, module, path, errors = editor
    project = project_with_policies()
    window.active_document.project = project
    before = project.to_dict()
    class ApprovedDialog:
        def __init__(self, *a):
            self.candidate = project
            self.requires_unique_policy = policy_rebind
        def exec(self): return QDialog.Accepted
    def unavailable(*a, **kw):
        raise ValueError("shared definition unavailable")
    monkeypatch.setattr(module, "CompositionResourcesDialog", ApprovedDialog)
    monkeypatch.setattr(module, "inspect_composition_resources", unavailable)
    window.organize_composition_resources()
    assert window.project.to_dict() == before
    assert errors and "shared definition unavailable" in errors[-1][1]
