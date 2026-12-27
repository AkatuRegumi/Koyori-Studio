"""Focused verification and scale benchmarks for Stages C, D, and E.

Verifies:
- C1: Bounded SQLite pagination, filtering, and on-demand single-step detail queries
  on ResidentRunJournalRepository / CanonicalApplicationRunService / ResidentApplicationHost.
- C2/C3: Bounded log buffer, non-blocking batch logging, paginated Continuity UI,
  non-destructive diagnostic detail display, and capped oversized artifact previews.
- D1/D2: Unified Run Brief (Runner SUCCEEDED vs EFFECT_UNKNOWN / EFFECT_VERIFIED),
  Debug Center hierarchy, QuickSwitchRoute.FAILURE_DETAIL routing, and clear menu access
  to TaskAgendaPanel / AuthoredSkillReviewPanel.
- D3: Single build_debug_surface_summary calculation shared across run_reports and
  debug_surface_summary without dropping required canonical evidence.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

import automation_studio.canonical_application_run_service as canonical_service
import automation_studio.debug_artifacts as debug_artifacts_mod
import automation_studio.debug_surface_summary as debug_surface_mod
import automation_studio.run_reports as run_reports_mod
from automation_studio.action_effect_verification import CAUSAL_VERIFICATION_CONTRACT, _evidence_hash
from automation_studio.ui_qt.project_quick_switcher import (
    PROJECT_QUICK_SWITCHER_CONTRACT,
    PROJECT_QUICK_SWITCHER_SCHEMA,
    QuickSwitchKind,
    QuickSwitchRoute,
    QuickSwitchTarget,
)
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_run_journal import ResidentRunJournalRepository
from automation_studio.runtime_plan.runner import RuntimeRunResult, RuntimeTraceEvent
from automation_studio.ui_qt import main_window as main_window_mod
from automation_studio.ui_qt.panels.runtime_debug_panel import RuntimeDebugPanel

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "p1_runtime_diagnostics_ux_perf",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
}


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if existing is not None:
        return existing
    return QApplication(sys.argv[:1])


def _make_step(tick: int, *, run_id: str, category: str = "verified", node_id: str = "act") -> dict:
    if category in {"verified", "rejected"}:
        action_id = f"disp:{run_id}:{tick}"
        proof = {
            "contract": CAUSAL_VERIFICATION_CONTRACT,
            "run_id": run_id,
            "action_id": action_id,
            "admissible": True,
            "physical_causality_proven": False,
            "values_observed": True,
            "before_satisfied": False,
            "outcome": "CONFIRMED" if category == "verified" else "REJECTED",
        }
        proof["evidence_ref"] = "causal-verification:" + _evidence_hash(proof)
        if category == "verified":
            return {
                "event": "active_goal_dispatch_resolved",
                "run_id": run_id,
                "tick_index": tick,
                "node_id": f"{node_id}_{tick}",
                "node_op": "active_goal_dispatch",
                "execution_returned": True,
                "dispatch_receipt": {
                    "receipt_id": f"rcpt:{run_id}:{tick}",
                    "dispatch_id": action_id,
                    "payload": {
                        "semantic_action_result": {
                            "input_ok": True,
                            "input_clean": True,
                            "causal_verification": proof,
                        }
                    },
                },
            }
        return {
            "event": "active_goal_dispatch_resolved",
            "run_id": run_id,
            "tick_index": tick,
            "node_id": f"rejected_node_{tick}",
            "node_op": "active_goal_dispatch",
            "execution_returned": True,
            "error": "EFFECT_REJECTED_BY_SENSOR",
            "dispatch_receipt": {
                "receipt_id": f"rcpt:{run_id}:{tick}",
                "dispatch_id": action_id,
                "payload": {
                    "semantic_action_result": {
                        "input_ok": True,
                        "input_clean": True,
                        "error": "EFFECT_REJECTED_BY_SENSOR",
                        "causal_verification": proof,
                    }
                },
            },
        }
    return {
        "event": "node_enter",
        "run_id": run_id,
        "tick_index": tick,
        "node_id": f"wait_unknown_{tick}",
        "node_op": "wait",
        "execution_returned": False,
    }


def _seed_sqlite_journal_with_runs(path: Path, run_specs: list[tuple[str, int]]) -> ResidentRunJournalRepository:
    repo = ResidentRunJournalRepository(path, history_retention=16)
    repo.begin_host_epoch(host_epoch="epoch-1", host_id="host-1", process_id=1234, started_at_ms=1000)
    history = []
    ts = 2000
    for idx, (rid, count) in enumerate(run_specs):
        steps = []
        for t in range(count):
            cat = "verified"
            if t in {7, count // 2}:
                cat = "rejected"
            elif count >= 20 and t == count - 3:
                cat = "unknown"
            steps.append(_make_step(t + 1, run_id=rid, category=cat))
        history.append(
            {
                "run_id": rid,
                "host_epoch": "epoch-1",
                "task_id": "task.long",
                "execution_mode": "dry_run",
                "source_blueprint_path": str(path.with_name("task.blueprint_v2.json")),
                "terminal_confirmed": True,
                "terminal_reason": "COMPLETED" if idx % 2 == 0 else "FAILED_ON_SENSOR",
                "execution_error": "" if idx % 2 == 0 else "SENSOR_MISMATCH",
                "terminal_input_release_confirmed": True,
                "cleanup_complete": True,
                "input_safety_uncertain": False,
                "started_at_ms": ts,
                "terminal_at_ms": ts + 1000,
                "step_definitions": [{"node_id": f"act_{i + 1}", "op": "active_goal_dispatch"} for i in range(min(count, 4))],
                "steps": steps,
            }
        )
        ts += 2000
    payload = repo.read()
    payload["history"] = history
    repo._publish_database(payload)
    return ResidentRunJournalRepository(path, history_retention=16)


def test_c1_sqlite_journal_pagination_filters_and_step_detail(tmp_path, monkeypatch):
    journal_path = tmp_path / "resident_run_journal.json"
    repo = _seed_sqlite_journal_with_runs(
        journal_path,
        [("run_2000", 2000), ("run_16000", 16000), ("run_500", 500)],
    )
    before_bytes = journal_path.read_bytes()

    orig_classify = repo._classify_continuity_step
    classify_calls = 0

    def counting_classify(*args, **kwargs):
        nonlocal classify_calls
        classify_calls += 1
        return orig_classify(*args, **kwargs)

    monkeypatch.setattr(repo, "_classify_continuity_step", counting_classify)
    t0 = time.perf_counter()
    page1 = repo.task_continuity_page(run_id="run_16000", page=1, page_size=50, step_filter="all")
    page_ms = (time.perf_counter() - t0) * 1000.0
    monkeypatch.undo()

    assert journal_path.read_bytes() == before_bytes
    assert page1["schema"] == "resident_task_continuity_page_v0_1"
    assert page1["read_only"] is True
    assert page1["execution_authority"] is False
    assert page1["total_steps"] == 16000
    assert page1["total_matching_steps"] == 16000
    assert page1["total_pages"] == 320
    assert page1["page"] == 1
    assert len(page1["steps"]) == 50
    # Only the current page's 50 full steps are classified in Python (never all 18,500)
    assert classify_calls == 50
    assert page_ms < 500.0

    # Anomaly filter verifies causal proofs via SQLite+UDF and only materializes/classifies matching page rows
    anomaly_classify_calls = 0

    def counting_anomaly_classify(*args, **kwargs):
        nonlocal anomaly_classify_calls
        anomaly_classify_calls += 1
        return orig_classify(*args, **kwargs)

    monkeypatch.setattr(repo, "_classify_continuity_step", counting_anomaly_classify)
    t_anom0 = time.perf_counter()
    anomalies = repo.task_continuity_page(run_id="run_16000", page=1, page_size=50, step_filter="anomalies")
    anom_ms = (time.perf_counter() - t_anom0) * 1000.0
    monkeypatch.undo()
    assert anomalies["total_matching_steps"] == 3
    categories = {item["category"] for item in anomalies["steps"]}
    assert categories == {"rejected", "unknown"}
    assert anomaly_classify_calls == 3
    assert anom_ms < 500.0

    # Pure non-causal steps stay completely inside C SQL with <60 json.loads calls
    plain_steps_path = tmp_path / "non_causal_journal.json"
    plain_steps_repo = ResidentRunJournalRepository(plain_steps_path, history_retention=16)
    plain_steps_repo.begin_host_epoch(host_epoch="ep_nc", host_id="h_nc", process_id=12, started_at_ms=1)
    nc_snap = plain_steps_repo.read()
    nc_snap["history"] = [
        {
            "run_id": "run_nc_2000",
            "host_epoch": "ep_nc",
            "task_id": "task.nc",
            "execution_mode": "dry_run",
            "source_blueprint_path": str(tmp_path / "nc.json"),
            "terminal_confirmed": True,
            "terminal_reason": "COMPLETED",
            "execution_error": "",
            "terminal_input_release_confirmed": True,
            "cleanup_complete": True,
            "input_safety_uncertain": False,
            "started_at_ms": 10,
            "terminal_at_ms": 20,
            "steps": [
                {
                    "event": "node_exit",
                    "run_id": "run_nc_2000",
                    "tick_index": idx + 1,
                    "node_id": f"log_{idx}",
                    "node_op": "log",
                    "execution_returned": False if idx == 999 else True,
                }
                for idx in range(2000)
            ],
        }
    ]
    plain_steps_repo._publish_database(nc_snap)
    real_loads = json.loads
    nc_loads = 0

    def counting_nc_loads(*args, **kwargs):
        nonlocal nc_loads
        nc_loads += 1
        return real_loads(*args, **kwargs)

    monkeypatch.setattr(json, "loads", counting_nc_loads)
    nc_anomalies = ResidentRunJournalRepository(plain_steps_path).task_continuity_page(
        run_id="run_nc_2000", page=1, page_size=50, step_filter="anomalies"
    )
    monkeypatch.undo()
    assert nc_anomalies["total_matching_steps"] == 1
    assert nc_loads < 60

    rejected = repo.task_continuity_page(run_id="run_16000", page=1, page_size=50, step_filter="rejected")
    assert rejected["total_matching_steps"] == 2
    assert all(item["category"] == "rejected" for item in rejected["steps"])

    unknown = repo.task_continuity_page(run_id="run_16000", page=1, page_size=50, step_filter="unknown")
    assert unknown["total_matching_steps"] == 1
    assert unknown["steps"][0]["unknown_kind"] == "incomplete_non_effect"

    node_match = repo.task_continuity_page(run_id="run_16000", page=1, page_size=50, node_query="rejected_node_8001")
    assert node_match["total_matching_steps"] == 1
    assert node_match["steps"][0]["node_id"] == "rejected_node_8001"

    # On-demand single-step receipt lookup
    target_ord = node_match["steps"][0]["ordinal"]
    detail = repo.read_step_detail(run_id="run_16000", ordinal=target_ord)
    assert detail is not None
    assert detail["run_id"] == "run_16000"
    assert detail["step"]["dispatch_receipt"]["receipt_id"] == "rcpt:run_16000:8001"

    # Legacy JSON fallback produces equivalent page contract
    legacy_path = tmp_path / "legacy_journal.json"
    legacy_repo = ResidentRunJournalRepository(legacy_path)
    legacy_repo.begin_host_epoch(host_epoch="e1", host_id="h1", process_id=1, started_at_ms=1)
    legacy_repo.mark_run_admitted(
        host_epoch="e1", run_id="r_legacy", execution_mode="dry_run",
        source_blueprint_path="p.json", admitted_at_ms=2, may_have_real_input=False,
    )
    for t in range(12):
        legacy_repo.record_execution_evidence(
            host_epoch="e1",
            evidence=_make_step(t + 1, run_id="r_legacy", category="rejected" if t == 5 else "verified"),
        )
    # Force non-db legacy JSON read path check
    legacy_data = legacy_repo.read()
    legacy_json = tmp_path / "plain_legacy.json"
    legacy_json.write_text(json.dumps(legacy_data), encoding="utf-8")
    plain_repo = ResidentRunJournalRepository(legacy_json)
    plain_page = plain_repo.task_continuity_page(run_id="r_legacy", page=1, page_size=5, step_filter="rejected")
    assert plain_page["total_steps"] == 12
    assert plain_page["total_matching_steps"] == 1
    assert plain_page["steps"][0]["category"] == "rejected"


def test_c1_service_and_host_expose_paginated_continuity_and_detail(tmp_path, monkeypatch):
    qt_journal_path = tmp_path / "qt_run_journal.json"
    res_journal_path = tmp_path / "resident_run_journal.json"
    _seed_sqlite_journal_with_runs(res_journal_path, [("run_res_1", 120)])
    monkeypatch.setenv("AUTOMATION_STUDIO_RESIDENT_STATE_DIR", str(tmp_path))

    service = canonical_service.CanonicalApplicationRunService(journal_path=qt_journal_path)
    try:
        snap = service.task_continuity_page_snapshot(
            source_owner="Resident",
            run_id="run_res_1",
            page=2,
            page_size=25,
            step_filter="all",
        )
        res_src = next(src for src in snap["sources"] if src["owner"] == "Resident")
        assert res_src["page"] == 2
        assert len(res_src["steps"]) == 25
        first_ord = res_src["steps"][0]["ordinal"]
        step_detail = service.task_continuity_step_detail(owner="Resident", run_id="run_res_1", ordinal=first_ord)
        assert step_detail is not None
        assert step_detail["owner"] == "Resident"
        assert step_detail["ordinal"] == first_ord
    finally:
        service.close_task_journal()

    host = ResidentApplicationHost(journal_path=res_journal_path)
    host_page = host.task_continuity_page_snapshot(run_id="run_res_1", page=1, page_size=20, step_filter="rejected")
    assert host_page["available"] is True
    assert host_page["total_matching_steps"] == 2
    det = host.task_continuity_step_detail(run_id="run_res_1", ordinal=host_page["steps"][0]["ordinal"])
    assert det is not None and det["run_id"] == "run_res_1"


def _make_large_runtime_result(steps: int, *, ok: bool = True, semantic_status: str = "UNVERIFIED") -> RuntimeRunResult:
    visited = [f"node_{i}" for i in range(steps)]
    log_lines = [f"[STEP] executed step {i}" for i in range(steps)]
    trace = [
        RuntimeTraceEvent(
            node_id=f"node_{i}",
            op="active_goal_dispatch" if i % 5 == 0 else "log",
            outcome="failure" if (not ok and i == steps - 1) else "success",
            detail=f"tick={i}",
        )
        for i in range(steps)
    ]
    recognition_results = {
        f"rec_{i}": {
            "node_id": f"rec_{i}",
            "op": "template_match",
            "matched": True,
            "score": 0.91,
            "threshold": 0.85,
            "evidence_origin": "real_capture",
        }
        for i in range(min(steps, 1500))
    }
    input_results = {
        f"inp_{i}": {
            "node_id": f"inp_{i}",
            "action": "mouse_click",
            "backend": "dry_run",
            "dry_run": True,
            "ok": False if (not ok and i == 0) else True,
            "error": "SAMPLE_INPUT_ERR" if (not ok and i == 0) else "",
        }
        for i in range(min(steps, 1500))
    }
    res = RuntimeRunResult(
        ok=ok,
        mode="runtime",
        visited=visited,
        log_lines=log_lines,
        trace=trace,
        recognition_results=recognition_results,
        input_results=input_results,
        error="" if ok else "LAST_NODE_FAILED",
        run_id=f"run_{steps}",
        run_state="completed" if ok else "failed",
        run_elapsed_ms=1234,
    )
    res.metadata = {
        "canonical_application_receipt": {
            "run_id": f"run_{steps}",
            "run_state": "completed" if ok else "failed",
            "ok": ok,
            "semantic_verification": {"status": semantic_status, "goal_id": "goal.demo"},
            "terminal_cleanup_receipt": {
                "cleanup_complete": True,
                "terminal_input_release_confirmed": True,
            },
        }
    }
    return res


def test_c2_c3_d1_qt_panel_bounded_rendering_brief_and_pagination(app, tmp_path):
    panel = RuntimeDebugPanel()
    try:
        assert panel.log_text.document().maximumBlockCount() == 4000

        # 16,000-step RuntimeRunResult renders rapidly with Run Brief distinguishing Runner vs Effect
        big_result = _make_large_runtime_result(16000, ok=True, semantic_status="UNVERIFIED")
        t0 = time.perf_counter()
        panel.show_run_result(big_result)
        render_ms = (time.perf_counter() - t0) * 1000.0

        assert render_ms < 1000.0
        assert panel.log_text.blockCount() < 120
        overview = panel.overview_text.toPlainText()
        assert "Runner 状态：SUCCEEDED" in overview
        assert "效果验证  ：EFFECT_UNKNOWN" in overview
        assert "效果验证  ：EFFECT_VERIFIED" not in overview
        assert "cleanup=True / release=True" in overview

        run_text = panel.run_result_text.toPlainText()
        assert "流程通过  : True" in run_text
        assert "效果验证  : EFFECT_UNKNOWN" in run_text
        assert "已省略中间" in run_text

        # Confirmed effect displays EFFECT_VERIFIED cleanly
        verified_res = _make_large_runtime_result(5, ok=True, semantic_status="CONFIRMED")
        verified_res.metadata["canonical_application_receipt"]["semantic_verification"] = {
            "status": "CONFIRMED",
            "goal_id": "goal.demo",
        }
        panel.show_run_result(verified_res)
        assert "EFFECT_VERIFIED" in panel.overview_text.toPlainText()

        # Paginated continuity UI controls & signal emission
        repo = _seed_sqlite_journal_with_runs(tmp_path / "ui_hist.json", [("run_ui_500", 500)])
        page_snap = {
            "read_only": True,
            "qt_writer_owned": True,
            "current_document": {"task_source": {"document_path": str(tmp_path / "p.json")}},
            "sources": [{"owner": "Resident", "journal_path": str(repo.path), **repo.task_continuity_page(run_id="run_ui_500", page=1, page_size=50)}],
        }
        panel.show_task_continuity(page_snap)
        hist_txt = panel.task_continuity_text.toPlainText()
        assert "run_ui_500" in hist_txt
        assert "VERIFIED" in hist_txt
        assert "第 1/10 页" in panel.history_page_label.text()

        emitted_queries = []
        panel.task_continuity_query_requested.connect(emitted_queries.append)
        panel.history_next_button.click()
        assert emitted_queries and emitted_queries[-1]["page"] == 2

        emitted_details = []
        panel.task_continuity_step_detail_requested.connect(emitted_details.append)
        panel.history_step_detail_button.click()
        assert emitted_details and emitted_details[-1]["run_id"] == "run_ui_500"

        # Oversized recognition_results.json on load_debug_surface_from_dir is bounded on UI
        huge_rec_items = [
            {"node_id": f"rec_{i}", "op": "template_match", "matched": i % 2 == 0, "score": 0.9, "threshold": 0.85}
            for i in range(600)
        ]
        (tmp_path / "recognition_results.json").write_text(
            json.dumps({"schema_version": "debug_artifacts_v1", "items": huge_rec_items}),
            encoding="utf-8",
        )
        panel.load_debug_surface_from_dir(tmp_path, raise_tab=False)
        assert "truncated" in panel.recognition_json_text.toPlainText()
        assert "仅展示前 50 与后 50 条" in panel.recognition_text.toPlainText()
    finally:
        panel.close()


def test_d2_mainwindow_failure_routing_diagnostic_nonoverwrite_and_entries(app, tmp_path, monkeypatch):
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    monkeypatch.setattr(main_window_mod.ModularShellWindow, "_setup_global_runtime_hotkeys", lambda self: None)
    monkeypatch.setenv("AUTOMATION_STUDIO_RESIDENT_STATE_DIR", str(tmp_path / "resident"))
    owner = canonical_service.CanonicalApplicationRunService(journal_path=tmp_path / "qt_journal.json")
    monkeypatch.setattr(canonical_service, "_DEFAULT_APPLICATION_RUN_SERVICE", owner)

    window = main_window_mod.ModularShellWindow()
    window._confirm_close_document = lambda *_: True
    window._confirm_close_workspace_document = lambda *_: True
    try:
        # 1. Verify QuickSwitchRoute.FAILURE_DETAIL routes through real _open_project_quick_switch_target
        target = QuickSwitchTarget(
            schema=PROJECT_QUICK_SWITCHER_SCHEMA,
            contract=PROJECT_QUICK_SWITCHER_CONTRACT,
            target_id="failure:node_x",
            kind=QuickSwitchKind.FAILURE,
            route=QuickSwitchRoute.FAILURE_DETAIL,
            project_id=getattr(getattr(window.project, "identity", None), "project_id", ""),
            document_id=window.active_document.document_id,
            label="失败节点 node_x",
            subtitle="失败诊断",
            search_text="失败节点 node_x",
        )
        window.runtime_debug.tabs.setCurrentWidget(window.runtime_debug.overview_text)
        window._open_project_quick_switch_target(target)
        assert window.runtime_debug.tabs.currentWidget().objectName() == "DebugCenterErrorTabs"
        assert window.runtime_debug._current_leaf_widget(window.runtime_debug.tabs) is window.runtime_debug.failure_report_text

        # 2. Verify jumping to a single diagnostic fact never overwrites run_summary_text ("运行报告")
        window.runtime_debug.run_summary_text.setPlainText("CANONICAL_RUN_SUMMARY_PRESERVED")
        nav_projects = window._project_navigation_projects()
        if nav_projects:
            proj_id = nav_projects[0].identity.project_id
            doc_id = nav_projects[0].identity.document_id
            window._project_run_viewmodels[doc_id] = SimpleNamespace(
                run_id="run_diag_1",
                revision=1,
                run_trace=SimpleNamespace(
                    entries=[SimpleNamespace(sequence=1, to_dict=lambda: {"sequence": 1, "status": "FAILED"})]
                ),
                runtime_topology=SimpleNamespace(nodes=[], freshness=[]),
            )
            jump = main_window_mod.FailureEvidenceJumpTarget(
                kind=main_window_mod.FailureEvidenceJumpKind.RUN_TRACE,
                label="Run Trace #1",
                project_id=proj_id,
                trace_sequence=1,
            )
            window._open_failure_evidence_jump(jump)
            assert "Run Trace #1" in window.runtime_debug.diagnostic_detail_text.toPlainText()
        else:
            window.runtime_debug.show_text("单条诊断详情", "Evidence · node_1", '{"status":"OK"}')
            window.runtime_debug.focus_diagnostic_detail()
        assert window.runtime_debug.run_summary_text.toPlainText() == "CANONICAL_RUN_SUMMARY_PRESERVED"
        assert window.runtime_debug._current_leaf_widget(window.runtime_debug.tabs) is window.runtime_debug.diagnostic_detail_text

        # 3. Verify explicit non-debug menu entry helpers focus TaskAgendaPanel and AuthoredSkillReviewPanel
        window.open_task_agenda_panel()
        assert window.runtime_debug._current_leaf_widget(window.runtime_debug.tabs) is window.runtime_debug.task_agenda
        window.open_authored_skill_review_panel()
        assert window.runtime_debug._current_leaf_widget(window.runtime_debug.tabs) is window.runtime_debug.skill_review
    finally:
        window.close()
        app.processEvents()
        owner.close_task_journal()


def test_d3_report_pipeline_computes_debug_surface_summary_once(tmp_path, monkeypatch):
    calls = 0
    real_builder = debug_surface_mod.build_debug_surface_summary

    def spy_builder(result, *, project_path=""):
        nonlocal calls
        calls += 1
        return real_builder(result, project_path=project_path)

    monkeypatch.setattr(debug_surface_mod, "build_debug_surface_summary", spy_builder)
    monkeypatch.setattr(run_reports_mod, "build_debug_surface_summary", spy_builder)

    result = _make_large_runtime_result(500, ok=True, semantic_status="UNVERIFIED")
    out_dir = tmp_path / "out"
    project_path = str(tmp_path / "bench.blueprint_v2.json")

    summary = debug_surface_mod.build_debug_surface_summary(result, project_path=project_path)
    debug_artifacts_mod.write_debug_artifacts(result, project_path=project_path, output_dir=out_dir)
    run_reports_mod.write_run_reports(
        result,
        project_path=project_path,
        output_dir=out_dir,
        debug_surface_summary=summary,
    )
    debug_surface_mod.write_debug_surface_summary(
        result,
        project_path=project_path,
        output_dir=out_dir,
        summary=summary,
    )

    assert calls == 1
    assert run_reports_mod.check_run_reports(root=out_dir, report_dir=out_dir).ok
    assert debug_surface_mod.check_debug_surface_summary(root=out_dir, summary_dir=out_dir).ok
    # Large artifact sets (>100 items) remain complete and valid JSON
    rec_json = json.loads((out_dir / "recognition_results.json").read_text(encoding="utf-8"))
    assert len(rec_json["items"]) == 500


def test_p2_paginated_next_action_preserves_unknown_guidance_and_preloaded_ui(app, tmp_path, monkeypatch):
    # 1. Paginated continuity preserves exact UNKNOWN next_action guidance without scanning verified runs into Python
    jpath = tmp_path / "next_action_journal.json"
    repo = ResidentRunJournalRepository(jpath, history_retention=16)
    repo.begin_host_epoch(host_epoch="ep1", host_id="h1", process_id=100, started_at_ms=1000)
    payload = repo.read()
    payload["history"] = [
        {
            "run_id": "run_verified_clean",
            "host_epoch": "ep1",
            "task_id": "task.p2",
            "terminal_confirmed": True,
            "terminal_reason": "COMPLETED",
            "steps": [_make_step(1, run_id="run_verified_clean", category="verified")],
        },
        {
            "run_id": "run_incomplete_wait",
            "host_epoch": "ep1",
            "task_id": "task.p2",
            "terminal_confirmed": True,
            "terminal_reason": "ABORTED_HOST_RESTART",
            "steps": [_make_step(1, run_id="run_incomplete_wait", category="unknown")],
        },
        {
            "run_id": "run_unknown_effect",
            "host_epoch": "ep1",
            "task_id": "task.p2",
            "terminal_confirmed": True,
            "terminal_reason": "ABORTED_HOST_RESTART",
            "steps": [
                {
                    "event": "active_goal_dispatch_resolved",
                    "run_id": "run_unknown_effect",
                    "tick_index": 1,
                    "node_id": "act_uncertain",
                    "node_op": "active_goal_dispatch",
                    "execution_returned": True,
                    "dispatch_receipt": {"receipt_id": "rcpt:u1", "dispatch_id": "d:u1", "payload": {}},
                }
            ],
        },
    ]
    repo._publish_database(payload)
    repo = ResidentRunJournalRepository(jpath, history_retention=16)

    page = repo.task_continuity_page(page=1, page_size=20)
    by_id = {row["run_id"]: row["next_action"] for row in page["runs"]}
    assert by_id["run_verified_clean"] == "REOBSERVE_AND_DECIDE_NEW_RUN"
    assert by_id["run_incomplete_wait"] == "REVIEW_INCOMPLETE_EXECUTION_BEFORE_NEW_RUN"
    assert by_id["run_unknown_effect"] == "REVIEW_UNKNOWN_EFFECT_BEFORE_NEW_RUN"

    # Matches legacy task_continuity() run-by-run
    legacy = repo.task_continuity()
    legacy_by_id = {row["run"]["run_id"]: row["next_action"] for row in legacy["runs"]}
    assert by_id == legacy_by_id

    # 2. Qt completion helper avoids redundant mirror subdirs and skips disk re-read via preloaded
    import automation_studio.debug_preview as dp
    import automation_studio.watcher_monitor_report as wm

    res = _make_large_runtime_result(120, ok=True, semantic_status="UNVERIFIED")
    res.action_targets = {
        "t1": {
            "node_id": "t1",
            "x": 100,
            "y": 200,
            "coordinate_space": "screen",
            "source_kind": "template_match",
        }
    }
    out_dir = tmp_path / "qt_out"
    panel = RuntimeDebugPanel()
    receiver = SimpleNamespace(
        _run_output_dir=out_dir,
        project_path=tmp_path / "demo.blueprint_v2.json",
        runtime_debug=panel,
    )
    try:
        read_calls = 0
        orig_read_json = panel._read_optional_json

        def spy_read_json(path: Path):
            nonlocal read_calls
            read_calls += 1
            return orig_read_json(path)

        monkeypatch.setattr(panel, "_read_optional_json", spy_read_json)
        from automation_studio.ui_qt.runtime_worker import write_runtime_debug_artifacts
        artifacts = write_runtime_debug_artifacts(res, output_dir=out_dir,
            project_path=str(tmp_path / "demo.blueprint_v2.json"))
        main_window_mod.ModularShellWindow._handle_runtime_worker_reports_ready(receiver, artifacts)
        # Only non-generated optional audits (resource_audit.json, etc.) hit disk read; core artifacts come from preloaded!
        assert not (out_dir / "debug_artifacts").exists()
        assert not (out_dir / "run_reports").exists()
        assert not (out_dir / "debug_previews").exists()
        assert not (out_dir / "watcher_monitor_reports").exists()
        assert run_reports_mod.check_run_reports(root=out_dir, report_dir=out_dir).ok
        assert debug_surface_mod.check_debug_surface_summary(root=out_dir, summary_dir=out_dir).ok
        assert dp.check_debug_preview(root=out_dir, preview_dir=out_dir).ok
        assert (out_dir / wm.WATCHER_MONITOR_SUMMARY_JSON).exists()
        assert json.loads((out_dir / wm.WATCHER_MONITOR_SUMMARY_JSON).read_text(encoding="utf-8"))["schema_version"] == wm.WATCHER_MONITOR_SCHEMA_VERSION
        assert "run_120" in panel.run_summary_text.toPlainText()
        assert "recognition_count=120" in panel.recognition_text.toPlainText()
        assert read_calls < 10
    finally:
        panel.close()


def test_p2_continuity_page_matches_legacy_on_malformed_mismatched_and_missing_proofs(tmp_path):
    import sqlite3

    def _proof(
        run_id: str,
        action_id: str,
        outcome: str = "CONFIRMED",
        *,
        tamper_hash: bool = False,
        tamper_field: bool = False,
        drop_fields: tuple[str, ...] = (),
        **overrides,
    ) -> dict:
        p = {
            "contract": CAUSAL_VERIFICATION_CONTRACT,
            "run_id": run_id,
            "action_id": action_id,
            "admissible": True,
            "physical_causality_proven": False,
            "values_observed": True,
            "before_satisfied": False,
            "outcome": outcome,
        }
        p.update(overrides)
        for key in drop_fields:
            p.pop(key, None)
        ref = "causal-verification:" + _evidence_hash(p)
        if tamper_field:
            p["reason"] = "FORGED_AFTER_HASH"
        if tamper_hash:
            ref = "causal-verification:sha256:" + ("0" * 64)
        p["evidence_ref"] = ref
        return p

    def _step(tick: int, node_id: str, *, execution_returned=True, node_op="active_goal_dispatch", error=None, rcpt=..., ctrl=None) -> dict:
        row = {"event": "test", "tick_index": tick, "node_id": node_id, "node_op": node_op}
        if execution_returned is not None:
            row["execution_returned"] = execution_returned
        if error is not None:
            row["error"] = error
        if rcpt is not ...:
            row["dispatch_receipt"] = rcpt
        if ctrl is not None:
            row["controller_task_result"] = ctrl
        return row

    rid_m = "run_matrix"
    matrix_steps = [
        _step(1, "ok_confirmed", rcpt={"receipt_id": "r1", "dispatch_id": "d1", "payload": {"semantic_action_result": {"input_ok": True, "input_clean": True, "causal_verification": _proof(rid_m, "d1", "CONFIRMED")}}}),
        _step(2, "ok_no_exec_ret", execution_returned=None, rcpt={"receipt_id": "r2", "dispatch_id": "d2", "payload": {"semantic_action_result": {"input_ok": True, "input_clean": True, "causal_verification": _proof(rid_m, "d2", "CONFIRMED")}}}),
        _step(3, "confirmed_bad_hash", rcpt={"receipt_id": "r3", "dispatch_id": "d3", "payload": {"semantic_action_result": {"input_ok": True, "input_clean": True, "causal_verification": _proof(rid_m, "d3", "CONFIRMED", tamper_hash=True)}}}),
        _step(4, "confirmed_tamper_field", rcpt={"receipt_id": "r4", "dispatch_id": "d4", "payload": {"semantic_action_result": {"input_ok": True, "input_clean": True, "causal_verification": _proof(rid_m, "d4", "CONFIRMED", tamper_field=True)}}}),
        _step(5, "confirmed_wrong_run", rcpt={"receipt_id": "r5", "dispatch_id": "d5", "payload": {"semantic_action_result": {"input_ok": True, "input_clean": True, "causal_verification": _proof("other_run", "d5", "CONFIRMED")}}}),
        _step(6, "confirmed_wrong_action", rcpt={"receipt_id": "r6", "dispatch_id": "d6", "payload": {"semantic_action_result": {"input_ok": True, "input_clean": True, "causal_verification": _proof(rid_m, "other_act", "CONFIRMED")}}}),
        _step(7, "confirmed_no_dispatch_id", rcpt={"receipt_id": "r7", "payload": {"semantic_action_result": {"input_ok": True, "input_clean": True, "causal_verification": _proof(rid_m, "", "CONFIRMED")}}}),
        _step(8, "rejected_bad_hash", rcpt={"receipt_id": "r8", "dispatch_id": "d8", "payload": {"semantic_action_result": {"input_ok": True, "input_clean": True, "causal_verification": _proof(rid_m, "d8", "REJECTED", tamper_hash=True)}}}),
        _step(9, "ok_rejected", rcpt={"receipt_id": "r9", "dispatch_id": "d9", "payload": {"semantic_action_result": {"input_ok": True, "input_clean": True, "causal_verification": _proof(rid_m, "d9", "REJECTED")}}}),
        _step(10, "confirmed_missing_in_ok", rcpt={"receipt_id": "r10", "dispatch_id": "d10", "payload": {"semantic_action_result": {"input_clean": True, "causal_verification": _proof(rid_m, "d10", "CONFIRMED")}}}),
        _step(11, "confirmed_missing_in_clean", rcpt={"receipt_id": "r11", "dispatch_id": "d11", "payload": {"semantic_action_result": {"input_ok": True, "causal_verification": _proof(rid_m, "d11", "CONFIRMED")}}}),
        _step(12, "rejected_missing_in_clean", rcpt={"receipt_id": "r12", "dispatch_id": "d12", "payload": {"semantic_action_result": {"input_ok": True, "causal_verification": _proof(rid_m, "d12", "REJECTED")}}}),
        _step(13, "int_input_ok", rcpt={"receipt_id": "r13", "dispatch_id": "d13", "payload": {"semantic_action_result": {"input_ok": 1, "input_clean": True, "causal_verification": _proof(rid_m, "d13", "CONFIRMED")}}}),
        _step(14, "inadmissible", rcpt={"receipt_id": "r14", "dispatch_id": "d14", "payload": {"semantic_action_result": {"input_ok": True, "input_clean": True, "causal_verification": _proof(rid_m, "d14", "CONFIRMED", admissible=False)}}}),
        _step(15, "phys_true", rcpt={"receipt_id": "r15", "dispatch_id": "d15", "payload": {"semantic_action_result": {"input_ok": True, "input_clean": True, "causal_verification": _proof(rid_m, "d15", "CONFIRMED", physical_causality_proven=True)}}}),
        _step(16, "rcpt_string", rcpt="bad_string", execution_returned=True),
        _step(17, "rcpt_empty_dict", rcpt={}, execution_returned=True),
        _step(18, "ctrl_empty", ctrl=[], execution_returned=True),
        _step(19, "ctrl_dict", ctrl={"ok": True}, execution_returned=True),
        _step(20, "wait_inc", node_op="wait", execution_returned=False),
        _step(21, "not_disp", rcpt={"receipt_id": "r21", "dispatch_id": "d21", "payload": {"input_receipt_scope": "semantic_action_invocation", "input_receipt_count": 0, "semantic_action_result": {"input_ok": False}}}),
        _step(22, "in_ok_int_zero", rcpt={"receipt_id": "r22", "dispatch_id": "d22", "payload": {"input_receipt_scope": "semantic_action_invocation", "input_receipt_count": 0, "semantic_action_result": {"input_ok": 0}}}),
        _step(23, "node_100%_raw", node_op="log", execution_returned=True, error="0"),
        _step(24, "verified_with_sem_err", error={}, rcpt={"receipt_id": "r24", "dispatch_id": "d24", "payload": {"semantic_action_result": {"input_ok": True, "input_clean": True, "error": "boom", "causal_verification": _proof(rid_m, "d24", "CONFIRMED")}}}),
        _step(25, "wait_from_def", node_op="", execution_returned=False),
        _step(26, "proof_drop_contract", rcpt={"receipt_id": "r26", "dispatch_id": "d26", "payload": {"semantic_action_result": {"input_ok": True, "input_clean": True, "causal_verification": _proof(rid_m, "d26", "CONFIRMED", drop_fields=("contract",))}}}),
        _step(27, "rcpt_list_payload", rcpt={"receipt_id": "r27", "dispatch_id": "d27", "payload": [1, 2]}),
    ]

    runs_spec = [
        ("run_bad_hash_only", [_step(1, "bad_conf", rcpt={"receipt_id": "r1", "dispatch_id": "d1", "payload": {"semantic_action_result": {"input_ok": True, "input_clean": True, "causal_verification": _proof("run_bad_hash_only", "d1", "CONFIRMED", tamper_hash=True)}}})]),
        ("run_rejected_bad_hash_only", [_step(1, "bad_rej", rcpt={"receipt_id": "r1", "dispatch_id": "d1", "payload": {"semantic_action_result": {"input_ok": True, "input_clean": True, "causal_verification": _proof("run_rejected_bad_hash_only", "d1", "REJECTED", tamper_hash=True)}}})]),
        ("run_missing_in_ok_only", [_step(1, "miss_ok", rcpt={"receipt_id": "r1", "dispatch_id": "d1", "payload": {"semantic_action_result": {"input_clean": True, "causal_verification": _proof("run_missing_in_ok_only", "d1", "CONFIRMED")}}})]),
        ("run_int_zero_input_ok_only", [_step(1, "int_z", rcpt={"receipt_id": "r1", "dispatch_id": "d1", "payload": {"input_receipt_scope": "semantic_action_invocation", "input_receipt_count": 0, "semantic_action_result": {"input_ok": 0}}})]),
        (rid_m, matrix_steps),
    ]

    jpath = tmp_path / "equiv_journal.json"
    repo = ResidentRunJournalRepository(jpath, history_retention=16)
    repo.begin_host_epoch(host_epoch="ep_eq", host_id="h_eq", process_id=42, started_at_ms=100)
    snap = repo.read()
    snap["history"] = [
        {
            "run_id": rid,
            "host_epoch": "ep_eq",
            "task_id": "task.eq",
            "execution_mode": "dry_run",
            "source_blueprint_path": str(tmp_path / "eq.blueprint_v2.json"),
            "terminal_confirmed": True,
            "terminal_reason": "COMPLETED",
            "execution_error": "",
            "terminal_input_release_confirmed": True,
            "cleanup_complete": True,
            "input_safety_uncertain": False,
            "started_at_ms": 200 + idx,
            "terminal_at_ms": 300 + idx,
            "step_definitions": [{"node_id": "wait_from_def", "op": "wait"}],
            "steps": steps,
        }
        for idx, (rid, steps) in enumerate(runs_spec)
    ]
    legacy_file = tmp_path / "legacy_equiv.json"
    legacy_file.write_text(json.dumps(snap), encoding="utf-8")
    repo._publish_database(snap)
    db_repo = ResidentRunJournalRepository(jpath, history_retention=16)
    plain_repo = ResidentRunJournalRepository(legacy_file, history_retention=16)

    # 1. Exact task_continuity() equivalence on next_action and category counts
    legacy_cont = db_repo.task_continuity()
    cont_by_id = {entry["run"]["run_id"]: entry for entry in legacy_cont["runs"]}
    page_all = db_repo.task_continuity_page(run_id=rid_m, page=1, page_size=100, step_filter="all")
    assert {r["run_id"]: r["next_action"] for r in page_all["runs"]} == {
        rid: cont_by_id[rid]["next_action"] for rid in cont_by_id
    }
    for rid in ("run_bad_hash_only", "run_rejected_bad_hash_only", "run_missing_in_ok_only", "run_int_zero_input_ok_only"):
        assert cont_by_id[rid]["next_action"] == "REVIEW_UNKNOWN_EFFECT_BEFORE_NEW_RUN"
    assert cont_by_id["run_rejected_bad_hash_only"]["rejected_steps"] == []
    assert len(cont_by_id["run_rejected_bad_hash_only"]["unknown_steps"]) == 1

    # 2. SQLite page vs plain legacy JSON page vs task_continuity() counts across all filters & wildcards
    for rid, _ in runs_spec:
        for flt in ("all", "anomalies", "failed", "rejected", "unknown"):
            for nq in ("", "100%", "_raw", "missing_in"):
                p_sql = db_repo.task_continuity_page(run_id=rid, page=1, page_size=100, step_filter=flt, node_query=nq)
                p_leg = plain_repo.task_continuity_page(run_id=rid, page=1, page_size=100, step_filter=flt, node_query=nq)
                assert p_sql["steps"] == p_leg["steps"]
                assert p_sql["total_matching_steps"] == p_leg["total_matching_steps"]
                assert [r["next_action"] for r in p_sql["runs"]] == [r["next_action"] for r in p_leg["runs"]]
        m_rej = db_repo.task_continuity_page(run_id=rid, page=1, page_size=100, step_filter="rejected")
        m_unk = db_repo.task_continuity_page(run_id=rid, page=1, page_size=100, step_filter="unknown")
        assert m_rej["total_matching_steps"] == len(cont_by_id[rid]["rejected_steps"])
        assert m_unk["total_matching_steps"] == len(cont_by_id[rid]["unknown_steps"])

    # Specific key boundary assertions on run_matrix
    m_rej_nodes = {s["node_id"] for s in db_repo.task_continuity_page(run_id=rid_m, page=1, page_size=100, step_filter="rejected")["steps"]}
    assert m_rej_nodes == {"ok_rejected"}
    m_unk_nodes = {s["node_id"] for s in db_repo.task_continuity_page(run_id=rid_m, page=1, page_size=100, step_filter="unknown")["steps"]}
    assert m_unk_nodes == {
        "confirmed_bad_hash",
        "confirmed_tamper_field",
        "confirmed_wrong_run",
        "confirmed_wrong_action",
        "confirmed_no_dispatch_id",
        "rejected_bad_hash",
        "confirmed_missing_in_ok",
        "confirmed_missing_in_clean",
        "rejected_missing_in_clean",
        "int_input_ok",
        "inadmissible",
        "phys_true",
        "ctrl_dict",
        "wait_inc",
        "not_disp",
        "in_ok_int_zero",
        "wait_from_def",
        "proof_drop_contract",
        "rcpt_list_payload",
    }
    m_fail_nodes = {s["node_id"] for s in db_repo.task_continuity_page(run_id=rid_m, page=1, page_size=100, step_filter="failed")["steps"]}
    assert "ok_no_exec_ret" not in m_fail_nodes
    assert "verified_with_sem_err" in m_fail_nodes
    assert "node_100%_raw" in m_fail_nodes

    # 3. Direct raw SQLite step payload tampering is detected on read (never trusted blindly)
    tamper_step = _step(
        1,
        "forged_sql_row",
        rcpt={
            "receipt_id": "r_forged",
            "dispatch_id": "d_forged",
            "payload": {
                "semantic_action_result": {
                    "input_ok": True,
                    "input_clean": True,
                    "causal_verification": _proof("run_matrix", "d_forged", "CONFIRMED", tamper_hash=True),
                }
            },
        },
    )
    with sqlite3.connect(jpath) as conn:
        conn.execute("UPDATE steps SET payload=? WHERE run_id=1 AND ordinal=0", (json.dumps(tamper_step),))
    after_tamper = db_repo.task_continuity_page(run_id="run_bad_hash_only", page=1, page_size=20, step_filter="unknown")
    assert after_tamper["total_matching_steps"] == 1
    assert after_tamper["steps"][0]["category"] == "unknown"
