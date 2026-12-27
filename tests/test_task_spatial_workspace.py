from __future__ import annotations

from PySide6.QtCore import QPointF, QSize
from PySide6.QtWidgets import QDialog

from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.models import Position
from automation_studio.nodes import default_registry
from automation_studio.run_reports import read_run_battle_report, write_run_reports
from automation_studio.task_workspace_authoring import TaskWorkspaceAuthoring
from automation_studio.ui_qt.dialogs.conditional_task_dialog import ConditionalTaskDialog
from tests.graphcanvas_product_surface_assertions import assert_graphcanvas_only_product_surface
from tests.test_blueprint_debug_navigation import app, isolated, shell
from tests.test_scoped_watcher_handoff import PanelPixels, recording_services
from tests.test_task_flow_timed_directional_action import execute, isolated_inputs, owner
from tests.test_task_workspace_authoring import source


REGRESSION_META = {
    "tiers": ("focused",),
    "area": "task_spatial_workspace",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _build_staged_saved_project(tmp_path):
    """Build a real 2-phase, 3-watcher Blueprint v2 through official TaskWorkspaceAuthoring."""
    path = source(tmp_path)
    registry = default_registry()
    proj = load_blueprint_v2(path)
    graph = TaskWorkspaceAuthoring(proj, registry, path)
    proj = graph.set_goal("持续巡检目标")
    graph = TaskWorkspaceAuthoring(proj, registry, path)
    proj, phase_a = graph.set_phase("巡检阶段 A", "goal", initial=True)
    graph = TaskWorkspaceAuthoring(proj, registry, path)
    proj, phase_b = graph.set_phase("恢复阶段 B", "goal_b", initial=False)
    graph = TaskWorkspaceAuthoring(proj, registry, path)
    child_a = "conditional_action_instance"
    proj = graph.add_watched_task(
        phase_a,
        name="条件一 · 颜色命中",
        observer="watch_a",
        child_entry=next(iter(graph.child_inputs[child_a])),
        success_exit=next(iter(graph.child_outputs[child_a])),
        check="postcondition",
        exit_target=("done", "exec_in"),
        next_phase="",
        interval_ms=300,
        stable_hits=1,
        cooldown_ms=2000,
        priority=60,
    )
    graph = TaskWorkspaceAuthoring(proj, registry, path)
    proj = graph.add_watched_task(
        phase_a,
        name="条件二 · 切入阶段 B",
        observer="watch_b",
        child_entry=next(iter(graph.child_inputs["transfer"])),
        success_exit=next(iter(graph.child_outputs["transfer"])),
        check="",
        exit_target=("done", "exec_in"),
        next_phase=phase_b,
        interval_ms=300,
        stable_hits=1,
        cooldown_ms=2000,
        priority=50,
    )
    graph = TaskWorkspaceAuthoring(proj, registry, path)
    proj = graph.add_watched_task(
        phase_b,
        name="条件三 · 阶段 B 动作",
        observer="watch_c",
        child_entry=next(iter(graph.child_inputs["followup"])),
        success_exit=next(iter(graph.child_outputs["followup"])),
        check="",
        exit_target=("done", "exec_in"),
        next_phase="",
        interval_ms=300,
        stable_hits=1,
        cooldown_ms=2000,
        priority=50,
    )
    save_blueprint_v2(proj, path)
    return path, phase_a, phase_b


def test_spatial_workspace_continuous_focus_history_and_edit_roundtrip(shell, tmp_path, monkeypatch):
    path, phase_a, phase_b = _build_staged_saved_project(tmp_path)
    shell.load_project(path)
    assert_graphcanvas_only_product_surface(shell)

    shell.enter_task_spatial_workspace()
    ws = shell.task_spatial_workspace
    ws.set_reduced_motion(True)
    canvas = ws.spatial_canvas
    assert shell.final_workbench_shell.is_spatial_task_workspace_visible()
    assert_graphcanvas_only_product_surface(shell)

    snap = ws.snapshot
    assert snap is not None
    assert snap.mode == "staged"
    assert snap.goal_name == "持续巡检目标"
    assert len(snap.phases) == 2
    assert len(snap.all_tasks) == 3
    assert len(snap.phase_tasks(phase_a)) == 2
    assert len(snap.phase_tasks(phase_b)) == 1
    assert snap.battle_bound is False

    # Core Interaction A & B: Continuous focus L1 Overview -> L2 Phase A -> L3 Task Organelle -> Back restores exact camera
    canvas.focus_overview(record_history=False)
    assert canvas.focus_level == "overview"
    overview_scale = canvas.scale_factor

    canvas.focus_phase(phase_a)
    assert canvas.focus_level == "phase"
    assert canvas.focus_id == phase_a
    assert canvas.lod_band == "L2"
    assert canvas.can_navigate_back() is True
    phase_scale = canvas.scale_factor
    phase_pan = QPointF(canvas._pan)
    assert phase_scale > overview_scale

    task_a_key = snap.phase_tasks(phase_a)[0].key
    canvas.focus_task(task_a_key)
    assert canvas.focus_level == "task"
    assert canvas.focus_id == task_a_key
    assert canvas.lod_band == "L3"
    assert canvas.scale_factor > phase_scale

    # Window resize must NOT reset the user's focused camera position
    locked_scale = canvas.scale_factor
    locked_pan = QPointF(canvas._pan)
    ws.resize(QSize(1120, 680))
    assert abs(canvas.scale_factor - locked_scale) < 1e-6
    assert abs(canvas._pan.x() - locked_pan.x()) < 1e-6

    # Navigate back restores Phase A viewport, then Overview
    assert canvas.navigate_back() is True
    assert canvas.focus_level == "phase"
    assert canvas.focus_id == phase_a
    assert abs(canvas.scale_factor - phase_scale) < 1e-6
    assert abs(canvas._pan.x() - phase_pan.x()) < 1e-6

    assert canvas.navigate_back() is True
    assert canvas.focus_level == "overview"

    # Edit a conditional task directly from the Spatial Workspace + Z-order check + Undo/Redo + Save/Reopen
    watcher_id = snap.phase_tasks(phase_a)[0].watcher_id
    observer_id = snap.phase_tasks(phase_a)[0].observer_id

    def edit_watcher(dialog):
        assert dialog.trigger.currentData() == observer_id
        dialog.watch_numbers["interval_ms"].setValue(180)
        dialog.apply_button.click()
        return dialog.result()

    monkeypatch.setattr(ConditionalTaskDialog, "exec", edit_watcher)
    ws._edit_conditional_task(observer_id, task_a_key)

    assert shell.project.watchers[0].interval_ms == 180
    assert ws.snapshot.find_task(task_a_key).interval_ms == 180
    center_children = shell.final_workbench_shell.center_region.children()
    assert center_children.index(ws) > center_children.index(shell.document_workspace)

    shell.save_project()
    reloaded = load_blueprint_v2(path)
    assert next(w for w in reloaded.watchers if w.id == watcher_id).interval_ms == 180

    shell.undo()
    assert shell.project.watchers[0].interval_ms == 300
    assert ws.snapshot.find_task(task_a_key).interval_ms == 300
    shell.redo()
    assert shell.project.watchers[0].interval_ms == 180
    assert ws.snapshot.find_task(task_a_key).interval_ms == 180

    # Node-graph edit re-projects cleanly back into Spatial Workspace
    shell.enter_node_canvas_workspace()
    assert not shell.final_workbench_shell.is_spatial_task_workspace_visible()
    shell.project.watchers[0].cooldown_ms = 4500
    shell._refresh_project_views("节点视图更新冷却")
    shell.enter_task_spatial_workspace()
    assert ws.snapshot.find_task(task_a_key).cooldown_ms == 4500


def test_spatial_workspace_subblueprint_drilldown_and_return(shell, tmp_path):
    path, phase_a, _ = _build_staged_saved_project(tmp_path)
    shell.load_project(path)
    parent_doc_id = shell.active_document.document_id
    shell.enter_task_spatial_workspace()
    ws = shell.task_spatial_workspace
    first_task = ws.snapshot.phase_tasks(phase_a)[0]
    assert first_task.child_instance_id

    ws._on_task_double_clicked(first_task.key)
    assert shell.active_document.document_id != parent_doc_id
    assert not shell.final_workbench_shell.is_spatial_task_workspace_visible()
    assert shell.final_workbench_shell.spatial_return_button.isVisibleTo(shell.final_workbench_shell)

    shell.return_to_task_spatial_workspace()
    assert shell.active_document.document_id == parent_doc_id
    assert shell.final_workbench_shell.is_spatial_task_workspace_visible()
    assert not shell.final_workbench_shell.spatial_return_button.isVisibleTo(shell.final_workbench_shell)

    # Repeated drilldown + direct tab bar switch back restores Spatial Workspace cleanly
    ws._on_task_double_clicked(first_task.key)
    assert shell.active_document.document_id != parent_doc_id
    shell.document_workspace.activate_document(parent_doc_id)
    assert shell.active_document.document_id == parent_doc_id
    assert shell.final_workbench_shell.is_spatial_task_workspace_visible()
    assert not shell.final_workbench_shell.spatial_return_button.isVisibleTo(shell.final_workbench_shell)


def test_spatial_workspace_real_runner_causal_replay_and_provenance(shell, owner, tmp_path, monkeypatch):
    """Core Interaction C: Real Runner + L3 Battle Report causal step-through."""
    path, phase_a, _ = _build_staged_saved_project(tmp_path)
    shell.load_project(path)

    service, ports = isolated_inputs(monkeypatch)

    def visible(_):
        if "q" in ports.held:
            return ("ack",)
        downs = sum(row["action"] == "key_down" and row["key"] == "d" for row in ports.events)
        return ("a",) if downs == 1 else ()

    services = recording_services(service, PanelPixels(visible))
    ticket = execute(owner, path, services, reserved=True)
    key_down = ports.keyDown

    def stop_after_resume(key):
        key_down(key)
        if key == "d" and sum(row["action"] == "key_down" and row["key"] == "d" for row in ports.events) == 2:
            owner.command(ticket.run_id, "stop", reason="H2 spatial causal replay")

    ports.keyDown = stop_after_resume
    outcome = owner.execute(ticket, services=services)
    assert outcome.receipt.unique_runner and outcome.receipt.standard_compiler
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]

    evidence_path = write_run_reports(
        outcome.result,
        canonical_outcome=outcome,
        output_dir=tmp_path / "reports",
        include_project_mirror=False,
    )["canonical_run_evidence.json"]
    battle = read_run_battle_report(evidence_path)

    shell.runtime_debug.show_current_run_battle_report(battle)
    from automation_studio.ui_qt.main_window import BlueprintAuthoringRevision, RunDocumentBinding

    doc = shell.active_document
    shell._battle_document_binding = RunDocumentBinding(
        document_id=doc.document_id,
        canvas=doc.canvas,
        project_name=doc.project.name,
        project_path=str(path),
        label="H2 因果验收",
        started_at_ms=0,
        authoring_fingerprint=BlueprintAuthoringRevision.capture(doc.project).presentation_fingerprint,
        definition_fingerprints=shell._debug_definition_fingerprints(doc),
        run_id=battle["run_id"],
        active=False,
    )
    shell.enter_task_spatial_workspace()
    ws = shell.task_spatial_workspace
    ws.set_reduced_motion(True)
    snap = ws.snapshot

    assert snap.battle_bound is True
    assert snap.battle_run_id == battle["run_id"]
    assert snap.battle_run_state == "stopped"
    assert snap.battle_input_release is True
    assert snap.battle_total_handoffs == 1
    assert snap.battle_total_releases == 1
    assert snap.battle_total_resumes == 1
    assert len(snap.causal_steps) >= 4

    # Verify real causal stages are projected from genuine ProductRunTrace events
    stages = {s.semantic_stage for s in snap.causal_steps}
    assert "release" in stages
    assert "resume" in stages
    assert "terminal" in stages

    # Step through real causal evidence on the spatial canvas
    release_step = next(s for s in snap.causal_steps if s.semantic_stage == "release")
    ws.set_replay_step_index(release_step.index, follow_camera=True)
    assert ws.active_replay_step == release_step
    assert release_step.release_confirmed is True
    assert "非实时" in ws.replay_mode_badge.text()

    resume_step = next(s for s in snap.causal_steps if s.semantic_stage == "resume")
    ws.set_replay_step_index(resume_step.index, follow_camera=True)
    assert ws.active_replay_step == resume_step
    assert resume_step.highlight_path == "resume"

    ws.stop_replay()
    assert ws.active_replay_step is None

    # Editing clears stale battle report immediately; reloading archive warns of SHA mismatch honestly
    ws._apply_goal_name("变更后的主目标")
    assert ws.snapshot.goal_name == "变更后的主目标"
    assert ws.snapshot.battle_bound is False
    assert ws.snapshot.causal_steps == ()

    shell.save_project()
    ws.load_historical_battle_report(evidence_path)
    assert ws.snapshot.battle_bound is True
    assert ws.snapshot.battle_historical_override is True
    assert "SHA-256" in ws.snapshot.battle_provenance_warning


def test_spatial_workspace_blank_partial_legacy_and_idle_discipline(shell, tmp_path):
    # 1. Blank Blueprint -> dormant seed & zero idle timer
    shell.new_blank_project()
    shell.enter_task_spatial_workspace()
    ws = shell.task_spatial_workspace
    assert ws.snapshot.mode == "blank"
    assert ws.spatial_canvas.is_animating() is False

    # 2. Complex Blueprint with task.goal markers but no H3 phases -> honest "partial" projection (NOT misleading empty staged!)
    partial_proj = BlueprintV2Project(
        name="旧复杂含目标蓝图",
        entry_node="g1",
        nodes=[
            BlueprintV2Node("g1", "task.goal", "目标一", Position(0, 0), {"goal_name": "刷图主线", "intent_kind": "custom"}),
            BlueprintV2Node("g2", "task.goal", "目标二", Position(260, 0), {"goal_name": "处理掉落", "intent_kind": "custom"}),
            BlueprintV2Node("w1", "core.wait", "等待1", Position(0, 200), {"seconds": 0.1}),
            BlueprintV2Node("w2", "core.wait", "等待2", Position(260, 200), {"seconds": 0.1}),
            BlueprintV2Node("w3", "core.wait", "等待3", Position(520, 200), {"seconds": 0.1}),
            BlueprintV2Node("w4", "core.wait", "等待4", Position(780, 200), {"seconds": 0.1}),
        ],
    )
    partial_path = tmp_path / "partial_goal_complex.blueprint_v2.json"
    save_blueprint_v2(partial_proj, partial_path)
    shell.load_project(partial_path)
    before = shell.project.to_dict()
    shell.enter_task_spatial_workspace()
    assert ws.snapshot.mode == "partial"
    assert len(ws.snapshot.partial_anchors) == 2
    assert shell.project.to_dict() == before

    # 3. Pure Legacy Blueprint -> read-only legacy guard, zero mutation
    shell.load_project("examples/minimal_demo.blueprint_v2.json")
    before_legacy = shell.project.to_dict()
    shell.enter_task_spatial_workspace()
    assert ws.snapshot.mode == "legacy"
    assert shell.project.to_dict() == before_legacy

    # 4. Reduced Motion keeps animation timer completely stopped even during live run signal
    ws.set_reduced_motion(True)
    ws.update_runtime_live(running=True, state="running", run_id="run_live_test", current_node="start")
    assert ws.spatial_canvas.is_animating() is False
