from threading import Event
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QDialog, QGraphicsLineItem, QGraphicsPathItem, QGraphicsTextItem, QPlainTextEdit, QPushButton,
)

from automation_studio.blueprint_live_patch import (
    build_stage_context_packet, canonical_blueprint_sha256, preview_blueprint_patch, preview_outline_stage_fill_patch,
)
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge, BlueprintV2Group, BlueprintV2Node, BlueprintV2Project, load_blueprint_v2,
    make_blank_project, save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.brain_provider_host import BrainProviderHost
from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway, KoyoriMcpGatewayError
from automation_studio.nodes import default_registry
from automation_studio.project_editing_identity import materialize_project_editing_identity
from automation_studio.task_outline_authoring import FILL_SCHEMA, materialize_outline_scaffold
from automation_studio.ui_qt.dialogs import stage_ai_dialog
from automation_studio.ui_qt.widgets.task_stage_flow import stage_flow
from tests.test_b2_computer_use_workbench_ui import wait_until
from tests.test_blueprint_debug_navigation import app, isolated, shell
from tests.test_task_outline_authoring import match_fill, match_outline, resource_project


REGRESSION_META = {
    "tiers": ("focused",), "area": "task_space_stage_review", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True,
    "materializes_shared_artifact": False,
}


def _ordinary():
    project = BlueprintV2Project(
        name="阶段计划", entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start"),
               BlueprintV2Node("local", "core.wait", params={"seconds": 1}),
               BlueprintV2Node("outside", "core.log", params={"message": "独立阶段"}),
               BlueprintV2Node("roi", "resource.region", params={"x": 1, "y": 1, "width": 20, "height": 20})],
        edges=[BlueprintV2Edge("start_local", "exec", "start", "success", "local", "exec_in"),
               BlueprintV2Edge("stage_next", "exec", "local", "success", "outside", "exec_in")],
        groups=[BlueprintV2Group("prepare", "准备阶段", node_ids=["local"]),
                BlueprintV2Group("finish", "收尾阶段", position=Position(0, 300), node_ids=["outside"])],
    )
    materialize_project_editing_identity(project)
    return project


def _outline(*, with_policy=False):
    return materialize_outline_scaffold(resource_project() if with_policy else make_blank_project(),
                                        match_outline(), default_registry())


def _fill(stage_id="stage_02"):
    return {"schema": FILL_SCHEMA, "stages": {stage_id: {
        "nodes": [{"id": "wait", "spec": "core.wait", "params": {"seconds": 2}}],
        "entry_node": "wait", "edges": [], "exit_bindings": {
            "ok": [{"from": "wait", "from_port": "success"}],
            "failure": [{"from": "wait", "from_port": "failure"}],
        },
    }}}


def _save(project, tmp_path, name):
    path = tmp_path / "examples" / f"{name}.blueprint_v2.json"
    save_blueprint_v2(project, path)
    return path


def _edit(seconds):
    return {"op": "update_node_params", "node_id": "local", "params": {"seconds": seconds}}


def _button(parent, name):
    return next(button for button in parent.findChildren(QPushButton) if button.text() == name)


def test_stage_patch_scope_and_read_only_resource_link():
    project = _ordinary()
    operations = [
        _edit(3),
        {"op": "add_node", "node": {"id": "check", "spec": "watcher.color_match"}},
        {"op": "add_edge", "edge": {"id": "roi_check", "kind": "resource", "src_node": "roi",
                                   "src_port": "region", "dst_node": "check", "dst_port": "region"}},
        {"op": "add_edge", "edge": {"id": "check_before", "kind": "exec", "src_node": "check",
                                   "src_port": "success", "dst_node": "local", "dst_port": "exec_in"}},
    ]
    result = preview_blueprint_patch(project, operations, scope_group_id="prepare")
    assert result["ok"], result["issues"]
    assert result["scope_group_id"] == "prepare" and result["scope_stage_id"] is None
    assert result["candidate"].groups[0].node_ids == ["local", "check"]
    assert result["candidate"].node_map()["local"].params["seconds"] == 3
    assert result["candidate"].node_map()["roi"] == project.node_map()["roi"]
    assert project.groups[0].node_ids == ["local"]
    assert build_stage_context_packet(result["candidate"], None, group_id="prepare")["resource_refs"][0]["id"] == "roi"
    assert preview_blueprint_patch(project, operations, scope_group_id="missing")["issues"][0]["code"] == (
        "PATCH_SCOPE_GROUP_NOT_FOUND"
    )


@pytest.mark.parametrize("op", [
    {"op": "update_node_params", "node_id": "outside", "params": {"message": "越界"}},
    {"op": "remove_node", "node_id": "outside"},
    {"op": "add_node", "node": {"id": "outside", "spec": "core.wait"}},
    {"op": "update_group", "group_id": "finish", "title": "越界"},
    {"op": "update_group", "group_id": "prepare", "add_node_ids": ["outside"]},
    {"op": "update_resource_value", "resource_id": "shared", "value": {"threshold": .9}},
    {"op": "add_edge", "edge": {"id": "bypass", "kind": "exec", "src_node": "local",
                               "src_port": "failure", "dst_node": "outside", "dst_port": "exec_in"}},
])
def test_scoped_proposal_rejects_outside_changes(op):
    result = preview_blueprint_patch(_ordinary(), [op], scope_group_id="prepare")
    assert result["issues"][0]["code"] == "PATCH_OUT_OF_STAGE_SCOPE"


def test_outline_scope_preserves_outer_flow_and_input_policy():
    project = _outline(with_policy=True)
    group_id = "outline_group_stage_04"
    extra = preview_blueprint_patch(project, [
        {"op": "add_node", "node": {"id": "new_step", "spec": "core.wait"}},
    ], scope_group_id=group_id)
    assert extra["ok"]
    assert extra["candidate"].node_map()["new_step"].ui["task_outline_body"] == "stage_04"
    for op in (
        {"op": "remove_node", "node_id": "stage_04__outline_entry"},
        {"op": "remove_edge", "edge_id": next(edge.id for edge in project.edges
                                               if edge.src_node == "stage_04__outline_exit_game_end")},
        {"op": "add_edge", "edge": {
            "id": "skip_stage", "kind": "exec", "src_node": "stage_04__outline_entry",
            "src_port": "success", "dst_node": "stage_04__outline_exit_game_end", "dst_port": "exec_in",
        }},
    ):
        result = preview_blueprint_patch(project, [op], scope_group_id=group_id)
        assert result["issues"][0]["code"] == "PATCH_OUT_OF_STAGE_SCOPE"
    blocked = preview_outline_stage_fill_patch(project, "stage_04", match_fill())
    assert blocked["issues"][0]["code"] == "PATCH_OUTLINE_FILL_INVALID"
    assert "请先在资源面板批准" in blocked["issues"][0]["message"]
    next(item for item in project.resources if item.id == "policy").value["allowed_actions"] += ["key_down", "key_up"]
    project.node_map()["stage_03__outline_entry"].title = "用户手动标题"
    result = preview_outline_stage_fill_patch(project, "stage_04", match_fill())
    assert result["ok"], result["issues"]
    candidate = result["candidate"]
    assert candidate.resources == project.resources and candidate.settings == project.settings
    assert candidate.node_map()["stage_03__outline_entry"].title == "用户手动标题"
    assert [edge for edge in candidate.edges if ":stage_04:" not in edge.id] == [
        edge for edge in project.edges if ":stage_04:" not in edge.id
    ]
    assert candidate.node_map()["stage_04__outline_hold_0"].params["key"] == "x"
    assert candidate.node_map()["stage_04__outline_release_game_end_0"].params["key"] == "x"


def test_outline_mcp_stage_fill_review_and_undo(shell, tmp_path):
    path = _save(_outline(), tmp_path, "outline")
    gateway = KoyoriMcpGateway(tmp_path)
    original = path.read_bytes()
    doc = shell.load_project(path)
    shell.enter_task_spatial_workspace()
    ws = shell.task_spatial_workspace
    assert ws.stage_workbench.isVisible()
    assert len(ws.stage_workbench.cards) == 5
    assert ws.stage_workbench.side["outline_group_stage_05"] == "outline_group_stage_01"
    assert any(edge[-1] for edge in ws.stage_workbench.edges)
    items = ws.stage_workbench.view.scene().items()
    note, = [item for item in items if isinstance(item, QGraphicsTextItem)
             and item.toPlainText() == "AI 编辑\n仅此阶段"]
    branch_label, = [item for item in items if isinstance(item, QGraphicsTextItem) and item.toPlainText() == "上限"]
    assert note.isVisible() and branch_label.isVisible() and note.sceneBoundingRect().bottom() < branch_label.y()
    packet = gateway.koyori_read_stage_context(str(path), "stage_02")
    assert packet["real_input"] is False and packet["recommended_mode"] == "outline_stage_fill"
    assert all(node["id"].startswith("stage_02__") for node in packet["nodes"])
    assert "koyori_propose_outline_stage_fill" in packet["mcp_handoff_prompt"]
    with pytest.raises(KoyoriMcpGatewayError, match="MCP_PATH_OUTSIDE_ALLOWED_ROOTS"):
        gateway.koyori_read_stage_context(str(tmp_path / "outside.blueprint_v2.json"), "stage_02")
    propose = gateway.koyori_propose_outline_stage_fill
    assert propose(str(path), "stale", "stage_02", _fill())["error_code"] == "PATCH_BASE_SHA_MISMATCH"
    wrong = _fill()
    wrong["stages"].update(_fill("stage_03")["stages"])
    assert propose(str(path), packet["base_sha256"], "stage_02", wrong)["issues"][0]["code"] == (
        "PATCH_OUT_OF_STAGE_SCOPE"
    )
    result = propose(str(path), packet["base_sha256"], "stage_02", _fill())
    assert result["ok"], result
    assert result["proposal_kind"] == "outline_stage_fill"
    proposals = gateway.patch_store.list_pending(path, scope_stage_id="stage_02", scope_group_id=packet["scope_group_id"])
    assert len(proposals) == 1
    shell._blueprint_patch_timer.timeout.emit()
    ws.stage_workbench.view.stage_clicked.emit(packet["scope_group_id"])
    ws.stage_workbench.review_button.click()
    review = next(dialog for dialog in shell.findChildren(QDialog) if dialog.windowTitle() == "外部蓝图提案差异")
    _button(review, "应用到当前画布").click()
    assert len(doc.undo_stack) == 1, shell.status.currentMessage()
    assert ws.snapshot.outline_stages[1].filled
    assert gateway.koyori_get_patch_status(result["proposal_id"])["status"] == "applied"
    QTest.keyClick(ws.stage_workbench.view, Qt.Key_Z, Qt.ControlModifier)
    assert not ws.snapshot.outline_stages[1].filled
    assert doc.last_disk_sha256 == packet["base_sha256"]
    assert path.read_bytes() == original and list(path.parent.glob("*.blueprint_v2.json")) == [path]
    ws.stage_workbench.brief.setPlainText("由人填写的阶段说明")
    ws.stage_workbench.save_brief.click()
    assert ws.snapshot.outline_stages[1].goal == "由人填写的阶段说明"


def test_ordinary_task_space_context_mcp_async_proposal_and_l2(shell, tmp_path, monkeypatch):
    path = _save(_ordinary(), tmp_path, "plain")
    doc = shell.load_project(path)
    shell.enter_task_spatial_workspace()
    ws = shell.task_spatial_workspace
    work = ws.stage_workbench
    assert work.isVisible() and ws.spatial_canvas.isHidden()
    assert work.current == "prepare" and ("prepare", "finish", "success", False) in work.edges
    assert ws.inspector_frame.isHidden() and ws.replay_bar.isHidden()
    legacy_controls = (ws.back_btn, ws.lod_label, ws.zoom_out_btn, ws.zoom_in_btn, ws.reduced_motion_btn,
                       ws.inspector_toggle_btn, ws.new_phase_btn, ws.add_task_btn)
    assert all(control.isHidden() for control in legacy_controls)
    assert all(button.isHidden() for button in (ws.add_outline_btn, ws.export_outline_btn, ws.import_outline_btn))
    assert ws.flow_title.text() == "阶段计划" and ws.fit_btn.text() == "适配流程图"
    ws.evidence_view_btn.click()
    assert ws.spatial_canvas.isVisible() and work.isHidden()
    assert ws.inspector_frame.isVisible() and ws.replay_bar.isVisible()
    assert all(control.isVisible() for control in legacy_controls)
    ws.evidence_view_btn.click()
    assert work.isVisible() and ws.inspector_frame.isHidden()
    work.brief.setPlainText("等待角色到位")
    work.save_brief.click()
    assert shell.project.groups[0].ui["stage_brief"] == "等待角色到位"
    _button(work, "导出阶段上下文").click()
    export = next(dialog for dialog in ws.findChildren(QDialog) if dialog.windowTitle() == "阶段上下文")
    _button(export, "复制阶段上下文").click()
    assert "等待角色到位" in QApplication.clipboard().text()
    export.close()

    entered, unblock = Event(), Event()

    class IsolatedTextProvider:
        def diagnostics(self):
            return {"registered_identities": [{"provider_id": "isolated", "model_id": "text"}]}

        def resolve(self, *_):
            return SimpleNamespace(worker_argv=("python", "isolated_worker.py"), network_scope="LOOPBACK_ONLY")

        def provider_configuration(self, *_):
            return {"requires_key": False}

        def invoke(self, projection, request, **kwargs):
            assert request.goal_summary == "缩短等待时间"
            assert kwargs["provider_id"] == "isolated" and not kwargs["cloud_consent"]
            turn = BrainProviderHost._provider_turn_input(projection, request)
            assert str(path) not in str(turn)
            assert "等待角色到位" in str(turn)
            entered.set()
            assert unblock.wait(10)
            intent = SimpleNamespace(intent_kind="RESPOND", capability_handle="", arguments={"operations": [_edit(.5)]})
            return SimpleNamespace(response=SimpleNamespace(intent=intent), error_code="")

    monkeypatch.setattr(stage_ai_dialog, "create_stage_provider_host", IsolatedTextProvider)
    _button(work, "交给外部 AI 修改").click()
    dialog = shell.findChild(stage_ai_dialog.StageAIDialog)
    assert not dialog.generate.isEnabled()
    assert not _button(dialog, "复制 MCP 指令").isEnabled()
    dialog.close()
    QApplication.sendPostedEvents()
    shell.save_project()
    existing = set(shell.findChildren(stage_ai_dialog.StageAIDialog))
    _button(work, "交给外部 AI 修改").click()
    dialog, = set(shell.findChildren(stage_ai_dialog.StageAIDialog)) - existing
    _button(dialog, "复制 MCP 指令").click()
    assert '"scope_group_id": "prepare"' in QApplication.clipboard().text()
    assert "koyori_propose_blueprint_patch" in QApplication.clipboard().text()
    dialog.goal.setPlainText("缩短等待时间")
    _button(dialog, "复制 MCP 指令").click()
    copied_with_goal = QApplication.clipboard().text()
    assert copied_with_goal.startswith("## 本次修改目的\n缩短等待时间\n\n")
    assert '"scope_group_id": "prepare"' in copied_with_goal
    dialog.generate.click()
    try:
        wait_until(lambda: entered.is_set() or dialog.generate.isEnabled())
        assert entered.is_set(), dialog.status.text()
        assert not dialog.generate.isEnabled()
        assert shell.project.node_map()["local"].params["seconds"] == 1
    finally:
        unblock.set()
    wait_until(lambda: work.review_button.isEnabled())
    assert work.review_button.text() == "审阅当前阶段补丁 (1)"
    assert canonical_blueprint_sha256(load_blueprint_v2(path)) == doc.last_disk_sha256
    dialog.close()
    work.review_button.click()
    review = next(dialog for dialog in shell.findChildren(QDialog) if dialog.windowTitle() == "外部蓝图提案差异")
    assert any("0.5" in view.toPlainText() for view in review.findChildren(QPlainTextEdit))
    _button(review, "应用到当前画布").click()
    assert shell.project.node_map()["local"].params["seconds"] == .5
    QApplication.processEvents()
    QTest.keyClick(work.view, Qt.Key_Z, Qt.ControlModifier)
    assert shell.project.node_map()["local"].params["seconds"] == 1
    shell.save_project()
    _button(work, "L2 回放验证").click()
    l2 = shell._l2_replay_dialog
    assert l2.isVisible() and str(path) in l2.blueprint.text()
    l2.close()


def test_group_flow_from_entry_breadth_first_with_resources_and_separate_loop_rails(shell, tmp_path):
    project = _ordinary()
    title = "进入任务后先校验前置条件并验证数据完整性，然后同步工作区并等待初始化完成，确认初始化结果后再执行下一阶段"
    project.groups = [
        BlueprintV2Group("resources", "模板配置", position=Position(-3000, -3000), node_ids=["roi"]),
        BlueprintV2Group("first", title, position=Position(800, 500), node_ids=["start"]),
        BlueprintV2Group("prepare", "准备", position=Position(-800, -200), node_ids=["local"]),
        BlueprintV2Group("finish", "收尾", position=Position(-900, -700), node_ids=["outside"]),
        BlueprintV2Group("last", "完成", position=Position(-950, -900), node_ids=["later"]),
        BlueprintV2Group("unused_right", "备用右侧", position=Position(300, -100), node_ids=["r0", "r1"]),
        BlueprintV2Group("unused_left", "备用左侧", position=Position(-120, 600), node_ids=["l0", "l1"]),
        BlueprintV2Group("unwired", "未接执行线", position=Position(-5000, 0), node_ids=["unwired"]),
    ]
    project.nodes.extend(BlueprintV2Node(node_id, "core.wait")
                         for node_id in ("later", "l0", "l1", "r0", "r1", "unwired"))
    project.edges.extend([
        BlueprintV2Edge("parallel", "exec", "start", "success", "local", "exec_in"),
        BlueprintV2Edge("direct", "exec", "start", "success", "outside", "exec_in"),
        BlueprintV2Edge("to_later", "exec", "outside", "success", "later", "exec_in"),
        BlueprintV2Edge("back1", "exec", "later", "success", "local", "exec_in"),
        BlueprintV2Edge("back2", "exec", "outside", "success", "start", "exec_in"),
        BlueprintV2Edge("left", "exec", "l0", "success", "l1", "exec_in"),
        BlueprintV2Edge("right", "exec", "r0", "success", "r1", "exec_in"),
    ])
    cards, edges, _ = stage_flow(project, ())
    assert list(cards) == ["first", "prepare", "finish", "last", "unused_left", "unused_right", "unwired", "resources"]
    assert cards["resources"].state == "只读共享资源 · 1 项"
    assert cards["unwired"].is_resource_group and not cards["unused_left"].is_resource_group
    assert [edge for edge in edges if edge[:2] == ("first", "prepare")] == [
        ("first", "prepare", "success ×2", False),
    ]

    shell.load_project(_save(project, tmp_path, "flow"))
    shell.enter_task_spatial_workspace()
    work = shell.task_spatial_workspace.stage_workbench
    assert work.current == "first"
    scene = work.view.scene()
    items = scene.items()
    text = {item.toPlainText(): item for item in items if isinstance(item, QGraphicsTextItem)}
    for label in ("AI 编辑\n仅此阶段", "success ×2", title):
        item = text[label]
        assert item.isVisible() and scene.sceneRect().contains(item.sceneBoundingRect())
    assert text["AI 编辑\n仅此阶段"].parentItem() is None
    assert text[title].document().size().height() > 20
    card = next(item.sceneBoundingRect() for item in items if item.data(0) == "first")
    callout, = [item.line() for item in items if isinstance(item, QGraphicsLineItem)]
    assert callout.x1() == pytest.approx(card.right(), abs=1.2)
    assert callout.y1() == pytest.approx(card.center().y()) and callout.y1() == callout.y2()
    assert callout.length() == pytest.approx(34)
    tracks = {item.path().boundingRect().left() for item in items if isinstance(item, QGraphicsPathItem)
              and item.pen().style() == Qt.DashLine}
    assert len(tracks) == 2 and max(tracks) < card.left()
    # Clicking non-card scene items (arrow labels, callout text, lines) must never delete them via PySide6 itemAt.
    import gc
    count_before = len(scene.items())
    for label in ("AI 编辑\n仅此阶段", "success ×2"):
        pt = work.view.mapFromScene(text[label].sceneBoundingRect().center())
        QTest.mouseClick(work.view.viewport(), Qt.LeftButton, Qt.NoModifier, pt)
    QApplication.processEvents()
    gc.collect()
    assert len(scene.items()) == count_before
    # Clicking directly on a card rect still selects that stage cleanly.
    prep_rect = work.view._card_rects["prepare"]
    QTest.mouseClick(work.view.viewport(), Qt.LeftButton, Qt.NoModifier, work.view.mapFromScene(prep_rect.center()))
    QApplication.processEvents()
    assert work.current == "prepare"
    work.view.stage_clicked.emit("resources")
    assert work.resource_hint.isVisible() and work.editor.isHidden() and not work.editor.isEnabled()
    assert "只读" in work.heading.text()
    assert all("AI 编辑" not in item.toPlainText() for item in scene.items() if isinstance(item, QGraphicsTextItem))


@pytest.mark.parametrize("with_resource", [False, True])
def test_empty_stage_flow_guides_first_stage(shell, with_resource):
    shell.new_blank_project()
    if with_resource:
        shell.project.nodes.append(BlueprintV2Node("roi", "resource.region"))
    shell.enter_task_spatial_workspace()
    workspace = shell.task_spatial_workspace
    work = workspace.stage_workbench
    assert work.empty.isVisible() and work.view.isHidden() and work.dock.isHidden()
    assert workspace.spatial_canvas.isHidden() and workspace.replay_bar.isHidden()
    assert workspace.add_outline_btn.text() == "+ 添加阶段"
    assert work.first_stage_btn.isVisible() and work.first_stage_btn.isEnabled()


def test_compact_mcp_prompt_includes_recent_stage_diagnostics_and_toggles_full_context(shell, tmp_path):
    import gzip
    import json
    from automation_studio.blueprint_live_patch import build_stage_context_packet

    project = _ordinary()
    bp_path = _save(project, tmp_path, "diag_bp")
    runs_root = tmp_path / "runs_root"
    run_dir = runs_root / "latest" / "canonical_runs" / "run_stage_diag_01"
    run_dir.mkdir(parents=True)
    evidence = {
        "run_id": "run_stage_diag_01",
        "receipt": {"source_blueprint_path": str(bp_path), "ok": False, "run_state": "failed"},
        "result": {
            "run_elapsed_ms": 4200,
            "trace": [
                {"node_id": "local", "outcome": "success"},
                {"node_id": "local", "outcome": "failure"},
                {"node_id": "outside", "outcome": "success"},
            ],
        },
    }
    with gzip.open(run_dir / "canonical_run_evidence.json.gz", "wt", encoding="utf-8") as fh:
        json.dump(evidence, fh)

    packet = build_stage_context_packet(project, bp_path, group_id="prepare", runs_root=runs_root)
    diag = packet["recent_diagnostics"]
    assert diag is not None and diag["run_id"] == "run_stage_diag_01"
    assert diag["first_failure_node"] == "local"
    assert diag["stage_outcomes"] == {"local": {"success": 1, "failure": 1}}
    assert "outside" not in diag["stage_outcomes"]
    assert "run_stage_diag_01" in packet["mcp_compact_prompt"]
    assert "run_stage_diag_01" in packet["context_markdown"]
    assert str(bp_path) not in packet["context_markdown"]
    assert len(packet["mcp_compact_prompt"]) < len(packet["mcp_handoff_prompt"]) / 2

    dialog = stage_ai_dialog.StageAIDialog(
        shell, packet, True, shell._blueprint_patch_store, shell.registry,
        host_factory=lambda: SimpleNamespace(diagnostics=lambda: {"registered_identities": []}),
    )
    assert dialog.compact_mcp.isChecked()
    dialog.goal.setPlainText("修复本阶段失败节点")
    _button(dialog, "复制 MCP 指令").click()
    compact_copied = QApplication.clipboard().text()
    assert compact_copied.startswith("## 本次修改目的\n修复本阶段失败节点\n\n")
    assert "run_stage_diag_01" in compact_copied and "## 可用 NodeSpec" not in compact_copied
    dialog.compact_mcp.setChecked(False)
    _button(dialog, "复制 MCP 指令").click()
    full_copied = QApplication.clipboard().text()
    assert full_copied.startswith("## 本次修改目的\n修复本阶段失败节点\n\n")
    assert "## 可用 NodeSpec" in full_copied
    dialog.close()
