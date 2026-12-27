"""B1 formal Project owners + ordinary offscreen Qt; no physical I/O/cloud."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from uuid import uuid4

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from automation_studio.project_task_plan import ProjectTaskPlanService, TaskPlanDefinition, TaskPlanError, new_task_plan
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.koyori_project_context import ROLE_TASK_PLAN
from automation_studio.koyori_project_asset_resolution import KoyoriProjectAssetResolver
from automation_studio.brain_context_projection import brain_source_fact_from_task_plan
from automation_studio.ui_qt.dialogs.task_plan_dialog import TaskPlanDialog


def project(tmp_path, name="desktop"):
    home = KoyoriProjectHomeStore(tmp_path / "home")
    p = home.create_project(tmp_path / name, display_name=name)
    home.open_project(p.manifest_path)
    return home, ProjectTaskPlanService(p.manifest_path)


def draft(service, title="整理文档"):
    d = new_task_plan(service.manifest.manifest.project_id); d["goal"]["title"] = title
    milestone = {"item_id": "item_" + uuid4().hex, "kind": "MILESTONE", "parent_id": "",
        "title": title, "description": "用户声明的目标，不是完成证据", "dependencies": [], "completion": {"kind": "MANUAL_REVIEW"}}
    d["items"].append(milestone)
    for title, kind in (("准备目标窗口", "OBSERVATION_ONLY"), ("完成指定操作", "ACTION_VERIFIED"), ("确认结果", "MANUAL_REVIEW")):
        previous = d["items"][-1]["item_id"] if len(d["items"]) > 1 else None
        d["items"].append({"item_id": "item_" + uuid4().hex, "kind": "SUBTASK", "parent_id": milestone["item_id"],
            "title": title, "description": "普通任务的可读说明", "dependencies": [previous] if previous else [], "completion": {"kind": kind}})
    return d


def save(service, d):
    return service.save(d, expected_revision=d["revision"], expected_content_hash=d["content_hash"])


def select(service, plan):
    return service.select("task.plan." + plan.payload["plan_id"], expected_context_revision=service.context.load().context_revision)


def test_project_content_index_context_cas_and_move(tmp_path):
    home, service = project(tmp_path)
    other_home, other = project(tmp_path / "independent", "game")
    first = save(service, draft(service)); select(service, first)
    game_draft = draft(other, "清理副本")
    game_draft["items"][2]["title"] = "执行攻击技能"
    game_draft["items"][3].update(title="确认房间清理", completion={"kind": "SCENE_PREDICATE", "predicate": {
        "scene_path": "facts.room_clear", "operator": "eq", "expected": True}})
    game = save(other, game_draft); select(other, game)
    assert service.selected().payload == first.payload
    assert other.selected().payload == game.payload
    assert game.payload["items"][2]["completion"] != game.payload["items"][3]["completion"]
    changed = first.payload; changed["goal"]["description"] = "已编辑"
    second = save(service, changed)
    assert second.payload["revision"] == 2 and second.payload["content_hash"] != first.payload["content_hash"]
    with pytest.raises(TaskPlanError, match="REVISION_CONFLICT"): save(service, changed)
    assert service.selected().payload == second.payload
    assert other.selected().payload == game.payload
    index = service.index.load().index
    asset = service.plans()[0]
    assert set(asset.fingerprint) == {"sha256"} and asset.asset_kind == "task.plan"
    raw = (service.manifest.project_root / asset.locator.relative_path).read_bytes()
    assert asset.fingerprint["sha256"] == "sha256:" + sha256(raw).hexdigest()
    assert dict(asset.stable_identity.identity)["plan_id"] == second.payload["plan_id"]
    assert index.index_revision == 2
    old_root = service.manifest.project_root.resolve(); new_root = (tmp_path / "moved").resolve()
    assert old_root.parent == new_root.parent == tmp_path.resolve()
    manifest_name = service.manifest.manifest_path.name
    shutil.move(str(old_root), str(new_root))
    reopened = ProjectTaskPlanService(new_root / manifest_name)
    assert reopened.selected().payload == second.payload
    assert reopened.context.resolve_selection(ROLE_TASK_PLAN).status == "RESOLVED"
    assert KoyoriProjectAssetResolver(reopened.index).resolve_asset(asset.asset_id).exact_identity_verified


@pytest.mark.parametrize("bad", ["self", "missing", "cycle", "ancestor", "bad-predicate", "fake-progress", "wrong-project"])
def test_invalid_declarations_do_not_publish(tmp_path, bad):
    _, service = project(tmp_path)
    d = draft(service)
    if bad == "self": d["items"][1]["dependencies"] = [d["items"][1]["item_id"]]
    if bad == "missing": d["items"][1]["dependencies"] = ["item_" + "f" * 32]
    if bad == "cycle": d["items"][1]["dependencies"] = [d["items"][3]["item_id"]]
    if bad == "ancestor": d["items"][1]["dependencies"] = [d["items"][0]["item_id"]]
    if bad == "bad-predicate": d["items"][1]["completion"] = {"kind": "SCENE_PREDICATE", "predicate": {"scene_path": "private.bad", "operator": "wish", "expected": True}}
    if bad == "fake-progress": d["items"][1]["verified"] = True
    if bad == "wrong-project": d["project_id"] = "kproj_" + "f" * 32
    with pytest.raises(ValueError): save(service, d)
    assert service.index.load().index.index_revision == 0
    assert not service.plans() and service.selected() is None


def test_fingerprint_drift_is_not_loaded_as_old_truth(tmp_path):
    _, service = project(tmp_path)
    p = save(service, draft(service)); select(service, p)
    a = service.plans()[0]; f = service.manifest.project_root / a.locator.relative_path
    f.write_bytes(f.read_bytes() + b" ")
    assert service.context.resolve_selection(ROLE_TASK_PLAN).status == "DRIFTED"
    with pytest.raises(TaskPlanError, match="DRIFTED"): service.selected()


def test_index_cas_race_preserves_published_content(tmp_path, monkeypatch):
    _, service = project(tmp_path)
    p = save(service, draft(service)); select(service, p)
    before = service.index.load().index
    original = service.index.compare_and_swap_write
    def concurrent(next_index, *, expected_revision):
        from dataclasses import replace
        original(replace(before, index_revision=before.index_revision + 1), expected_revision=before.index_revision)
        return original(next_index, expected_revision=expected_revision)
    monkeypatch.setattr(service.index, "compare_and_swap_write", concurrent)
    d = p.payload; d["goal"]["title"] = "competing edit"
    with pytest.raises(ValueError, match="REVISION_CONFLICT"): save(service, d)
    assert service.selected().payload == p.payload
    assert len(service.plans()) == 1


def test_be1_bounded_semantic_readonly_plan_definition(tmp_path):
    _, service = project(tmp_path)
    d = draft(service)
    for i in range(80):
        row = deepcopy(d["items"][1]); row.update(item_id="item_" + uuid4().hex, title=f"独立任务 {i}", description="语义说明" * 100)
        d["items"].append(row)
    p = save(service, d)
    fact = brain_source_fact_from_task_plan(p)
    assert fact.kind == "USER_CONTEXT" and fact.kind != "OUTSTANDING_WORK"
    assert fact.freshness == "NOT_APPLICABLE" and fact.expires_at_ms == 0
    assert fact.observed_at_ms == p.payload["saved_at_ms"]
    assert fact.source_content_hash == p.payload["content_hash"]
    v = fact.payload
    assert v["definition_only"] and not v["execution_authorized"] and not v["execution_state_known"]
    assert len(v["items"]) <= 8 and v["omitted_items"] > 0 and fact.payload_bytes <= 8192
    assert v["items"][2]["dependencies"][0]["title"] == "准备目标窗口"
    v["goal"]["title"] = "model mutation"
    assert fact.payload["goal"]["title"] != v["goal"]["title"]
    assert service.load("task.plan." + d["plan_id"]).payload == p.payload
    from automation_studio.brain_context_projection import project_brain_context
    projected = project_brain_context(goal_ref="goal:read-plan", goal_summary="理解当前计划", source_facts=(fact,))
    assert fact.ref in {r.source.ref for r in projected.selected}
    assert projected.total_payload_bytes < projected.policy.max_total_payload_bytes


@pytest.fixture
def qt(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("scenario", ["Windows 文档整理", "DNF 副本计划"])
def test_normal_qt_home_entry_edit_save_select_and_process_reopen(tmp_path, monkeypatch, qt, scenario):
    from test_cend_observation_source_ux import configured_product
    from automation_studio import koyori_desktop_shell as shell
    from automation_studio.ui_qt.dialogs.runtime_resources_dialog import RuntimeResourcesDialog
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    with configured_product(tmp_path, 0, monkeypatch) as (bundle, env, owner, controller, ops):
        home = KoyoriProjectHomeStore(controller.state_dir)
        p = home.create_project(tmp_path / "project", display_name=scenario)
        home.open_project(p.manifest_path); controller.activate_koyori_project(p.manifest_path)
        observed = {}; errors = []
        def author():
            dialog = QApplication.activeModalWidget()
            try:
                assert isinstance(dialog, TaskPlanDialog)
                dialog.goal_title.setText(scenario)
                dialog.goal_description.setText("纯定义编辑，不执行应用或游戏。")
                dialog.findChild(QPushButton, "AddTaskPlanMilestone").click()
                dialog.title.setText("阶段目标")
                for title in ("准备窗口" if scenario.startswith("Windows") else "进入副本",
                              "完成指定操作" if scenario.startswith("Windows") else "执行攻击技能",
                              "确认结果" if scenario.startswith("Windows") else "确认房间清理"):
                    dialog.findChild(QPushButton, "AddTaskPlanSubtask").click()
                    dialog.title.setText(title)
                    dialog.description.setPlainText("任务语义描述")
                    dialog.completion.setCurrentIndex(dialog.completion.findData("ACTION_VERIFIED" if "操作" in title or "攻击" in title else "MANUAL_REVIEW"))
                    if len(dialog.draft["items"]) > 2:
                        preceding = dialog.draft["items"][-2]["item_id"]
                        for n in range(dialog.dependencies.count()):
                            row = dialog.dependencies.item(n)
                            if row.data(Qt.ItemDataRole.UserRole) == preceding: row.setSelected(True)
                dialog.findChild(QPushButton, "SaveTaskPlan").click()
                assert "已保存" in dialog.status.text(), dialog.status.text()
                dialog.findChild(QPushButton, "SelectCurrentTaskPlan").click()
                observed["payload"] = dialog.service.selected().payload
                # Edit the same saved plan through the ordinary UI, then save r2.
                dialog.goal_description.setText("第二修订")
                dialog.findChild(QPushButton, "SaveTaskPlan").click()
                observed["payload"] = dialog.service.selected().payload
                assert observed["payload"]["revision"] == 2
            except Exception as exc: errors.append(exc)
            finally: dialog.accept()
        def application_exec(app):
            window = next(w for w in app.topLevelWidgets() if type(w).__name__ == "ShellWindow" and w.isVisible())
            try:
                for timer in window.findChildren(QTimer):
                    timer.stop()
                button = window.findChild(QPushButton, "OpenProjectTaskPlans")
                assert button.isEnabled() and "跨运行" in button.text()
                QTimer.singleShot(0, author)
                button.click()
                manager = RuntimeResourcesDialog(window, controller)
                assert manager.findChild(QPushButton, "OpenProjectTaskPlans") is None
                assert "task_plan：RESOLVED" in manager.project_status.toPlainText()
                manager.close()
                window.enter_projectless_home()
                assert not button.isEnabled() and window.blueprint_button.isEnabled()
            finally:
                window._status_refresh_lifetime.close()
                window.request_real_close()
            return 0

        monkeypatch.setattr(shell, "KoyoriDesktopShellController", lambda **_: controller)
        with monkeypatch.context() as ui:
            ui.setattr(QApplication, "exec", application_exec)
            args = shell.build_parser().parse_args([
                "--project-root", str(tmp_path), "--state-dir", str(controller.state_dir),
                "--no-autostart-resident", "--koyori-project", str(p.manifest_path),
            ])
            assert shell.run_desktop_shell(args) == 0
        assert not errors, errors
        assert not warnings, warnings
        reopened = TaskPlanDialog(None, p.manifest_path)
        assert reopened.draft == observed["payload"]
        assert reopened.title.text() and reopened.current_id
        reopened.close()
        # A fresh interpreter + actual Qt dialog reopens the persisted Project.
        code = """import json,sys
from PySide6.QtWidgets import QApplication
from automation_studio.ui_qt.dialogs.task_plan_dialog import TaskPlanDialog
app=QApplication([]);d=TaskPlanDialog(None,sys.argv[1]);print(json.dumps(d.draft,ensure_ascii=False));d.close()
"""
        result = subprocess.run([sys.executable, "-B", "-c", code, p.manifest_path],
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONUTF8": "1"}, capture_output=True, text=True, encoding="utf-8", timeout=30)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == observed["payload"]
        assert not bundle[6] and not bundle[-1].requests


def test_resident_reads_selected_plan_without_provider_or_execution(tmp_path):
    from test_s4_resident_proposal import owner
    home, service = project(tmp_path)
    p = save(service, draft(service)); select(service, p)
    resident, _ = owner(tmp_path)
    resident._project_home_store = home
    try:
        snap = resident.proposal(action="snapshot")
        facts = [f for f in snap["public_context"] if f["source_schema"] == "koyori_task_plan_v1"]
        assert len(facts) == 1 and facts[0]["payload"]["goal"]["title"] == "整理文档"
        assert snap["session"] == {} and resident._provider_host.active_worker_count() == 0
        assert not snap["execution_authority"] and not snap["memory_write_authority"]
        d = p.payload; d["goal"]["title"] = "计划更新"
        save(service, d)
        assert resident._project_task_plan_fact().payload["goal"]["title"] == "计划更新"
        asset = service.plans()[0]
        (service.manifest.project_root / asset.locator.relative_path).write_text("{}", encoding="utf-8")
        assert resident._project_task_plan_fact().payload["status"] == "UNAVAILABLE"
    finally: resident.close()


@pytest.mark.parametrize("scenario", ["整理文档", "清理房间"])
def test_plan_revision_supersedes_pending_readonly_brain_request(tmp_path, scenario):
    from test_s4_resident_proposal import owner, submit, finish
    home, service = project(tmp_path)
    p = save(service, draft(service, scenario)); select(service, p)
    resident, _ = owner(tmp_path, delay=350)
    resident._project_home_store = home
    try:
        initial = submit(resident, "请阅读已保存计划，仅给建议")
        assert any(f["source_schema"] == "koyori_task_plan_v1" for f in initial["snapshot"]["selected"])
        d = p.payload; d["goal"]["title"] = scenario + " 新修订"
        save(service, d)
        result = finish(resident)
        assert result["state"] == "REJECTED" and result["reason"] == "BE3_CURRENT_CONTEXT_DIGEST_SUPERSEDED"
        assert result["executed"] is False
    finally: resident.close()


def test_qt_discard_cancel_and_rejected_cycle_keep_saved_revision(tmp_path, monkeypatch, qt):
    _, service = project(tmp_path)
    p = save(service, draft(service)); select(service, p)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.No)
    d = TaskPlanDialog(None, service.manifest.manifest_path)
    try:
        d.goal_title.setText("尚未保存")
        d.findChild(QPushButton, "NewTaskPlan").click()
        assert d.goal_title.text() == "尚未保存"
        assert service.selected().payload == p.payload
        # Select a child, make it depend on its milestone, save through UI.
        d.tree.setCurrentItem(d.tree.topLevelItem(0).child(0))
        for n in range(d.dependencies.count()):
            r = d.dependencies.item(n)
            if r.data(Qt.ItemDataRole.UserRole) == p.payload["items"][0]["item_id"]: r.setSelected(True)
        d.findChild(QPushButton, "SaveTaskPlan").click()
        assert any("CYCLE" in w for w in warnings)
        assert service.selected().payload == p.payload
        assert d.dirty
    finally: d.accept()
