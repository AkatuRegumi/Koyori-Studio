"""Review-only gateway proposals and same-document Workbench application."""

import hashlib
import json

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPlainTextEdit, QPushButton

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_live_patch import canonical_blueprint_sha256, preview_blueprint_patch
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge, BlueprintV2Group, BlueprintV2Node, BlueprintV2Resource,
    load_blueprint_v2, save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import BlueprintV2Watcher
from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway, KoyoriMcpGatewayError
from automation_studio.project_editing_identity import materialize_project_editing_identity
from tests.test_blueprint_debug_navigation import app, isolated, shell
from tests.test_subblueprint_inline_expand_ux_qt import _make_parent_with_instances


@pytest.fixture
def saved(tmp_path):
    folder = tmp_path / "examples"
    path, child_path = _make_parent_with_instances(folder)
    child = load_blueprint_v2(child_path)
    child.edges = [edge for edge in child.edges if edge.kind == "exec"]
    save_blueprint_v2(child, child_path)
    project = load_blueprint_v2(path)
    project.edges[0].src_port = "success"
    project.nodes.extend([
        BlueprintV2Node("log", "core.log", params={"message": "原文"}),
        BlueprintV2Node("old", "core.log"),
        BlueprintV2Node("watch", "watcher.color_match"),
    ])
    project.edges.extend([
        BlueprintV2Edge("child_out", "exec", "inst_a", "out_exec", "log", "exec_in"),
        BlueprintV2Edge("old_edge", "exec", "log", "success", "old", "exec_in"),
    ])
    project.groups.append(BlueprintV2Group("group", node_ids=["old", "inst_a"]))
    project.watchers.append(BlueprintV2Watcher("sample", "颜色", watch_node="watch", target_node="log"))
    project.resources.append(BlueprintV2Resource(
        "roi", "region", value={"x": 1, "y": 1, "width": 10, "height": 12, "space": "screen"},
    ))
    materialize_project_editing_identity(project)
    save_blueprint_v2(project, path)
    return path


@pytest.fixture
def gateway(tmp_path):
    return KoyoriMcpGateway(tmp_path, runs_root=tmp_path / "runs")


def _log_edit(message):
    return {"op": "update_node_params", "node_id": "log", "params": {"message": message}}


def _propose(gateway, path, operations, title="联调补丁"):
    read = gateway.koyori_read_blueprint(str(path))
    return gateway.koyori_propose_blueprint_patch(str(path), read["base_sha256"], operations, title=title)


def _click(bar, title):
    next(button for button in bar.findChildren(QPushButton) if button.text() == title).click()


def test_workbench_reviews_new_blueprint_and_never_overwrites(saved, gateway, shell, app, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    payload = load_blueprint_v2(saved).to_dict()
    target = saved.with_name("new.blueprint_v2.json")
    bad = {**payload, "entry_node": "missing"}
    rejected = gateway.koyori_propose_new_blueprint(str(target), bad)
    assert not rejected["ok"] and not gateway.patch_store.list_pending()
    pending = gateway.koyori_propose_new_blueprint(str(target), payload, title="新建演示")
    assert pending["ok"] and not target.exists()
    assert all(row["qualification"] == "author_proposed" for row in pending["step_evidence"])
    shell._blueprint_patch_store = gateway.patch_store
    monkeypatch.setattr(QInputDialog, "getItem", lambda _parent, _title, _label, choices, **_: (choices[0], True))
    shell._review_new_blueprint_proposals()
    review = next(dialog for dialog in shell.findChildren(QPlainTextEdit) if "已验证步骤" in dialog.toPlainText())
    assert "作者提议" in review.toPlainText()
    _click(review.window(), "确认保存新蓝图")
    app.processEvents()
    assert gateway.koyori_get_patch_status(pending["proposal_id"])["status"] == "applied"
    assert shell.project_path == target and not guard_blueprint_file(target).issues

    race = saved.with_name("occupied.blueprint_v2.json")
    queued = gateway.koyori_propose_new_blueprint(str(race), payload)
    race.write_bytes(b"user file")
    proposal = gateway.patch_store.get_proposal(queued["proposal_id"])
    assert not shell._apply_blueprint_patch(proposal=proposal)
    assert race.read_bytes() == b"user file" and shell._reject_blueprint_patch(proposal=proposal)


def test_typed_patch_full_blueprint_is_deterministic_and_keeps_the_source(saved):
    project = load_blueprint_v2(saved)
    initial = project.to_dict()
    original_bytes = saved.read_bytes()
    data = json.dumps(initial, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    assert canonical_blueprint_sha256(project) == "sha256:" + hashlib.sha256(data.encode()).hexdigest()
    operations = [
        _log_edit("修改后"),
        {"op": "update_node_meta", "node_id": "log", "title": "记录", "position": {"x": 420, "y": 96}},
        {"op": "add_node", "node": {"id": "new", "spec": "core.log", "params": {"message": "下一步"}}},
        {"op": "remove_edge", "edge_id": "child_out"},
        {"op": "add_edge", "edge": {"id": "new_in", "kind": "exec", "src_node": "inst_a",
                                   "src_port": "out_exec", "dst_node": "log", "dst_port": "exec_in"}},
        {"op": "remove_node", "node_id": "old"},
        {"op": "update_group", "group_id": "group", "title": "步骤", "color": "#527A72",
         "add_node_ids": ["new"], "remove_node_ids": ["inst_a"]},
        {"op": "update_resource_value", "resource_id": "roi", "value": {"width": 20}},
    ]
    checked = preview_blueprint_patch(project, operations, source_path=saved)
    assert checked["ok"], checked["issues"]
    assert checked["issues"] == []
    assert checked["candidate_sha256"] == preview_blueprint_patch(
        project, operations, source_path=saved,
    )["candidate_sha256"]
    candidate = checked["candidate"]
    by_id = {node.id: node for node in candidate.nodes}
    assert by_id["log"].position.to_dict() == {"x": 420.0, "y": 96.0}
    assert by_id["new"].position.x >= max(node.position.x for node in project.nodes) + 290
    assert candidate.groups[0].node_ids == ["new"]
    assert candidate.watchers == project.watchers
    assert candidate.subblueprint_instances == project.subblueprint_instances
    assert candidate.resources[0].value["width"] == 20
    assert {edge.id for edge in candidate.edges} == {"e_start_a", "new_in"}
    assert checked["diff"]["nodes"]["modified"][0]["changes"]["params"]["message"] == {
        "before": "原文", "after": "修改后",
    }
    assert checked["diff"]["summary_lines"] == [
        "节点 +1 · −1 · ~1", "连线 +1 · −2", "分组 ~1", "资源 ~1", "参数 ~1", "校验与编译通过",
    ]
    assert project.to_dict() == initial
    assert saved.read_bytes() == original_bytes
    assert not guard_blueprint_file(saved).issues


@pytest.mark.parametrize("resource_type", [
    "input_execution_policy", "supervised_desktop_io_policy", "window_binding",
    "window_target_v1", "model_resource", "vision_model_v1", "yolo_model",
])
def test_authority_resource_patch_rejected(saved, resource_type):
    project = load_blueprint_v2(saved)
    project.resources.append(BlueprintV2Resource("authority", resource_type))
    result = preview_blueprint_patch(project, [
        {"op": "update_resource_value", "resource_id": "authority", "value": {"enabled": True}},
    ], source_path=saved)
    assert not result["ok"]
    assert result["issues"][0]["code"] == "PATCH_SENSITIVE_AUTHORITY_FORBIDDEN"


@pytest.mark.parametrize(("operation", "code"), [
    ({"op": "update_node_meta", "node_id": "log", "settings": {"real_input": True}},
     "PATCH_SENSITIVE_AUTHORITY_FORBIDDEN"),
    ({"op": "update_node_params", "node_id": "log", "params": {"execution_scope": "DESKTOP"}},
     "PATCH_SENSITIVE_AUTHORITY_FORBIDDEN"),
    ({"op": "add_node", "node": {"id": "unsafe", "spec": "desktop.consume_target_binding"}},
     "PATCH_SENSITIVE_AUTHORITY_FORBIDDEN"),
    ({"op": "remove_node", "node_id": "start"}, "PATCH_NODE_IN_USE"),
    ({"op": "remove_node", "node_id": "watch"}, "PATCH_NODE_IN_USE"),
    ({"op": "remove_node", "node_id": "log"}, "PATCH_NODE_IN_USE"),
    ({"op": "add_node", "node": {"id": "invalid", "spec": "unknown.operation"}}, "BLUEPRINT_VALIDATOR_ERROR"),
    ({"op": "add_edge", "edge": {"id": "invalid", "kind": "exec", "src_node": "log", "src_port": "invented",
                               "dst_node": "old", "dst_port": "exec_in"}}, "BLUEPRINT_VALIDATOR_ERROR"),
])
def test_bad_patch_has_no_proposal(saved, gateway, operation, code):
    rejected = _propose(gateway, saved, [operation])
    assert not rejected["ok"] and not rejected["real_input"]
    assert code in {item["code"] for item in rejected["issues"]}
    assert not gateway.patch_store.list_pending()


def test_gateway_cas_path_boundary_and_no_blueprint_writes(saved, gateway, tmp_path):
    original = saved.read_bytes()
    initial_files = sorted(saved.parent.rglob("*.blueprint_v2.json"))
    read = gateway.koyori_read_blueprint(str(saved))
    assert read["subblueprint_instances"][0]["instance_id"] == "inst_a"
    assert read["resources"] == [{"id": "roi", "name": "", "resource_type": "region"}]
    stale = gateway.koyori_propose_blueprint_patch(str(saved), "stale", [_log_edit("修改后")])
    assert stale["error_code"] == "PATCH_BASE_SHA_MISMATCH"
    assert "koyori_read_blueprint" in stale["hint"] and "current_sha256" in stale["hint"]
    assert stale["current_sha256"] == read["base_sha256"]
    assert not gateway.patch_store.list_pending()
    with pytest.raises(KoyoriMcpGatewayError, match="MCP_PATH_OUTSIDE_ALLOWED_ROOTS"):
        gateway.koyori_read_blueprint(str(tmp_path / "outside.blueprint_v2.json"))
    with pytest.raises(KoyoriMcpGatewayError, match="PATCH_PROPOSAL_ID_INVALID"):
        gateway.koyori_get_patch_status("../outside")
    queued = _propose(gateway, saved, [_log_edit("修改后")])
    assert queued["ok"] and queued["status"] == "pending" and queued["real_input"] is False
    receipt = gateway.koyori_get_patch_status(queued["proposal_id"])
    assert receipt["status"] == "pending" and receipt["updated_at"]
    assert sorted(saved.parent.rglob("*.blueprint_v2.json")) == initial_files
    assert saved.read_bytes() == original


def test_workbench_review_applies_as_one_undo_and_saves_same_path(saved, gateway, shell, app):
    doc = shell.load_project(saved)
    original = saved.read_bytes()
    base = canonical_blueprint_sha256(doc.project)
    assert doc.last_disk_sha256 == base
    doc.canvas.resetTransform()
    doc.canvas.scale(.71, .71)
    queued = _propose(gateway, saved, [_log_edit("新的日志"), {
        "op": "update_node_meta", "node_id": "log", "title": "新标题",
    }])
    assert queued["ok"], queued
    shell._blueprint_patch_timer.timeout.emit()
    assert shell.blueprint_patch_bar.isVisible()
    assert "联调补丁" in shell.blueprint_patch_bar.label.text()
    _click(shell.blueprint_patch_bar, "查看差异…")
    diff, = [view for view in shell.findChildren(QPlainTextEdit) if "新的日志" in view.toPlainText()]
    assert "原文" in diff.toPlainText()
    diff.window().close()
    before = len(doc.undo_stack)
    _click(shell.blueprint_patch_bar, "应用到当前画布")
    assert shell.active_document is doc and doc.dirty
    assert canonical_blueprint_sha256(doc.project) == queued["candidate_sha256"]
    assert len(doc.undo_stack) == before + 1
    assert saved.read_bytes() == original and doc.canvas.transform().m11() == pytest.approx(.71)
    assert gateway.koyori_get_patch_status(queued["proposal_id"])["status"] == "applied"
    QTest.keyClick(doc.canvas.viewport(), Qt.Key_Z, Qt.ControlModifier)
    assert canonical_blueprint_sha256(doc.project) == base
    QTest.keyClick(doc.canvas.viewport(), Qt.Key_Y, Qt.ControlModifier)
    assert canonical_blueprint_sha256(doc.project) == queued["candidate_sha256"]
    QTest.keyClick(doc.canvas.viewport(), Qt.Key_S, Qt.ControlModifier)
    assert not doc.dirty and doc.project_path == saved
    assert canonical_blueprint_sha256(load_blueprint_v2(saved)) == queued["candidate_sha256"]


def test_workbench_refuses_running_or_stale_patch_and_allows_reject(saved, gateway, shell, monkeypatch):
    doc = shell.load_project(saved)
    queued = _propose(gateway, saved, [_log_edit("提案")])
    shell._check_external_blueprint_changes()
    monkeypatch.setattr(shell, "_runtime_worker_is_running", lambda: True)
    _click(shell.blueprint_patch_bar, "应用到当前画布")
    assert "运行中不可热改" in shell.status.currentMessage()
    monkeypatch.setattr(shell, "_runtime_worker_is_running", lambda: False)
    doc.project.node_map()["log"].params["message"] = "未保存编辑"
    shell._mark_dirty()
    _click(shell.blueprint_patch_bar, "应用到当前画布")
    assert "画布版本冲突" in shell.status.currentMessage()
    assert gateway.koyori_get_patch_status(queued["proposal_id"])["status"] == "pending"
    assert doc.project.node_map()["log"].params["message"] == "未保存编辑"
    _click(shell.blueprint_patch_bar, "拒绝")
    assert not shell.blueprint_patch_bar.isVisible()
    assert gateway.koyori_get_patch_status(queued["proposal_id"])["status"] == "rejected"


def test_external_disk_change_ignore_reload_and_dirty_confirmation(saved, gateway, shell, monkeypatch):
    doc = shell.load_project(saved)
    queued = _propose(gateway, saved, [_log_edit("旧版本提案")])
    external = load_blueprint_v2(saved)
    external.node_map()["log"].params["message"] = "外部工具编辑"
    save_blueprint_v2(external, saved)
    QApplication.sendEvent(shell, QEvent(QEvent.WindowActivate))
    assert shell.blueprint_disk_bar.isVisible()
    assert shell.blueprint_disk_bar.label.text() == "磁盘蓝图已在外部更新"
    _click(shell.blueprint_patch_bar, "应用到当前画布")
    assert "磁盘版本冲突" in shell.status.currentMessage()
    assert gateway.koyori_get_patch_status(queued["proposal_id"])["status"] == "pending"
    _click(shell.blueprint_disk_bar, "忽略")
    assert not shell.blueprint_disk_bar.isVisible()
    assert doc.project.node_map()["log"].params["message"] == "原文"
    external.node_map()["log"].params["message"] = "外部后续编辑"
    save_blueprint_v2(external, saved)
    QApplication.sendEvent(shell, QEvent(QEvent.WindowActivate))
    _click(shell.blueprint_disk_bar, "重新加载")
    assert doc.project.node_map()["log"].params["message"] == "外部后续编辑"
    assert not doc.dirty and not shell.blueprint_disk_bar.isVisible()

    doc.project.node_map()["log"].params["message"] = "本地未保存"
    shell._mark_dirty()
    external.node_map()["log"].params["message"] = "磁盘第三版"
    save_blueprint_v2(external, saved)
    QApplication.sendEvent(shell, QEvent(QEvent.WindowActivate))
    assert "未保存编辑" in shell.blueprint_disk_bar.label.text()
    monkeypatch.setattr(shell, "_runtime_worker_is_running", lambda: True)
    _click(shell.blueprint_disk_bar, "重新加载")
    assert "运行中不可重新加载" in shell.status.currentMessage()
    monkeypatch.setattr(shell, "_runtime_worker_is_running", lambda: False)
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.No)
    _click(shell.blueprint_disk_bar, "重新加载")
    assert doc.dirty and doc.project.node_map()["log"].params["message"] == "本地未保存"
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    _click(shell.blueprint_disk_bar, "重新加载")
    assert not doc.dirty and doc.project.node_map()["log"].params["message"] == "磁盘第三版"
    assert doc.last_disk_sha256 == canonical_blueprint_sha256(external)


def test_other_tab_pending_and_legacy_identity_still_requires_saving(saved, gateway, shell):
    raw = load_blueprint_v2(saved).to_dict()
    for key in ("project_editing_identity", "project_editing_identity_schema",
                "project_editing_identity_schema_version"):
        raw.pop(key)
    saved.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    doc = shell.load_project(saved)
    assert doc.dirty  # The existing project-space migration adds a permanent project UID.
    original_sha = doc.last_disk_sha256
    shell.new_blank_project()
    proposal = _propose(gateway, saved, [_log_edit("旧蓝图提案")])
    shell._blueprint_patch_timer.timeout.emit()
    assert not shell.blueprint_patch_bar.isVisible()
    assert "其他蓝图标签有外部提案" in shell.status.currentMessage()
    shell.document_workspace.activate_document(doc.document_id)
    assert shell.blueprint_patch_bar.isVisible()
    _click(shell.blueprint_patch_bar, "应用到当前画布")
    assert "画布版本冲突" in shell.status.currentMessage()
    assert gateway.koyori_get_patch_status(proposal["proposal_id"])["status"] == "pending"
    _click(shell.blueprint_patch_bar, "拒绝")
    shell.save_project()
    assert not doc.dirty and doc.last_disk_sha256 != original_sha
    proposal = _propose(gateway, saved, [_log_edit("保存身份后的提案")])
    shell._blueprint_patch_timer.timeout.emit()
    _click(shell.blueprint_patch_bar, "应用到当前画布")
    assert gateway.koyori_get_patch_status(proposal["proposal_id"])["status"] == "applied"
