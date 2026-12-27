from dataclasses import replace
import json
import os
from pathlib import Path
from random import Random
import sys

import pytest
from PIL import Image
from PySide6.QtWidgets import QPlainTextEdit

from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore, preview_blueprint_patch
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_READONLY_LIVE_PERCEPTION, CanonicalApplicationRunRequest, CanonicalApplicationRunService,
)
from automation_studio.recognition_repair import (
    LIVE_RECHECK_REQUIRED, analyze_recognition_repair, queue_recognition_repair,
)
from automation_studio.run_reports import (
    CANONICAL_RUN_EVIDENCE_JSON, read_canonical_run_summary, summarize_canonical_run_record, write_run_reports,
)
from automation_studio.run_storage_settings import RUN_OUTPUT_DIR_ENV, RUNS_ROOT_ENV
from automation_studio.runtime_plan.headless_template_probe import evaluate_template_pixels
from automation_studio.runtime_plan.recognition_flight_recorder import RecognitionFlightRecorder
from automation_studio.ui_qt.dialogs.home_run_history_dialog import HomeRunHistoryDialog
from automation_studio.ui_qt.widgets.failure_repair_panel import FailureRepairPanel
from tests.test_blueprint_debug_navigation import app
from tests.test_canonical_ocr_window_client_product import _WindowFrameProvider, _project as _ocr_project, _services, _window
from tests.test_canonical_yolo_action_target_product import FrameProvider, _project
from tests.test_home_run_history_dialog import _wait_for
from tests.test_product_window_target_binding_wb4 import _MutableWindowService


def test_diagnoses_near_miss_ambiguity_uniform_timeout_and_ocr():
    recorder = RecognitionFlightRecorder()
    base = dict(matched=True, score=.96, threshold=.92, ambiguous_candidate_count=1,
                second_best_score=.45, score_margin=.51)
    recorder.record("limit", "template_match", 1, base)
    recorder.record("limit", "template_match", 2, base)
    recorder.record("limit", "template_match", 3, dict(base, score=.93), detail=r"C:\Private\source.png")
    recorder.record("duplicates", "template_match", 4, dict(
        base, score=1., ambiguous_candidate_count=2, second_best_score=.99, score_margin=.01,
    ))
    recorder.record("uniform", "template_match", 5, dict(
        matched=False, score=0., threshold=.92, reason="TEMPLATE_UNIFORM_OR_LOW_VARIANCE",
    ))
    recorder.record("late", "wait_template_match", 6, dict(
        base, score=.89, matched=False, probe_outcome="timeout", probe_attempts=4, wait_first_score=.5,
    ))
    health, _ = recorder.finish()
    health["anomalies"][0]["snapshot"] = "flight_recorder/00.jpg"
    result = analyze_recognition_repair({
        "run_id": "run_123", "recognition_health": health,
        "failure_provenance": {"node_id": "ocr", "node_op": "ocr_read",
                               "node_detail": 'expected="Ready" actual="Loading"'},
    })
    rows = {row["evidence"]["node_id"]: row for row in result["suggestions"]}
    assert {node: row["kind"] for node, row in rows.items()} == {
        "ocr": "inspect_ocr", "uniform": "recapture_texture", "duplicates": "restrict_search",
        "late": "extend_wait", "limit": "adjust_threshold",
    }
    assert rows["limit"]["value"] == .91
    assert rows["limit"]["evidence"]["detail"] == "[path redacted]"
    assert rows["duplicates"]["evidence"]["score_margin"] == .01
    assert rows["duplicates"]["evidence"]["kind"] == "ambiguous"
    assert rows["uniform"]["value"] is None and rows["uniform"]["evidence"]["thumbnail_available"]
    assert rows["ocr"]["evidence"]["detail"] == 'expected="Ready" actual="Loading"'
    assert all(row["evidence"]["sample_ref"] and row["evidence"]["run_id"] == "run_123" for row in rows.values())
    assert result["offline_review"] == {"status": "not_run"}
    assert result["pixel_review"] == LIVE_RECHECK_REQUIRED
    assert "flight_recorder/" not in json.dumps(result)


def test_ocr_failure_repair_through_authored_failure_terminal(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOMATION_STUDIO_DATA_ROOT", str(tmp_path / "data"))
    project = _ocr_project()
    project.node_map()["ocr"].params.update(match_mode="contains", expected_text="目标 42")
    terminal = project.node_map()["miss"]
    terminal.spec, terminal.params = "core.fail", {"reason": "OCR_EXPECTATION_MISMATCH"}
    path = tmp_path / "ocr.blueprint_v2.json"
    save_blueprint_v2(project, path)
    outcome = CanonicalApplicationRunService().run(
        CanonicalApplicationRunRequest(path, execution_mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION),
        services=_services(_WindowFrameProvider()),
    )
    assert outcome.receipt.unique_runner and not outcome.receipt.ok
    summary = summarize_canonical_run_record(outcome.receipt.to_dict(), {})
    suggestion, = analyze_recognition_repair(summary)["suggestions"]
    assert suggestion["kind"] == "inspect_ocr" and suggestion["value"] is None
    assert suggestion["evidence"]["node_id"] == "ocr"
    assert suggestion["evidence"]["sample_ref"] == "failure_provenance.cause_node_detail"
    assert suggestion["evidence"]["detail"] == 'expected="目标 42" actual="角色A 188"'


@pytest.fixture
def failed_template_run(tmp_path, monkeypatch):
    import cv2
    import numpy as np

    monkeypatch.setenv("AUTOMATION_STUDIO_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv(RUNS_ROOT_ENV, str(tmp_path / "runs"))
    monkeypatch.setenv(RUN_OUTPUT_DIR_ENV, str(tmp_path / "runs/latest"))
    path = tmp_path / "examples" / "repair.blueprint_v2.json"
    path.parent.mkdir()
    provider = FrameProvider()
    template = provider.image.crop((31, 24, 39, 30))
    alternative = Image.frombytes("RGB", template.size, Random(22).randbytes(8 * 6 * 3))
    last = provider.image.copy()
    last.paste(Image.blend(template, alternative, .30), (31, 24))
    _, measured = evaluate_template_pixels(np.asarray(last), np.asarray(template), threshold=.95, cv2=cv2)
    threshold = round(measured["score"] + .02, 5)
    assert .80 < threshold < .99
    frames = tmp_path / "recording"
    frames.mkdir()
    images = (provider.image, provider.image, last)
    for index, image in enumerate(images):
        image.save(frames / f"{index:02d}.png")
    template.save(path.parent / "marker.png")

    capture_frame = provider.capture_frame

    def capture(**kwargs):
        provider.image = images[len(provider.calls)]
        return capture_frame(**kwargs)

    provider.capture_frame = capture
    project = _project("vision.template_match", region=None)
    project.nodes = [node for node in project.nodes if node.id not in {"target", "click"}]
    project.nodes.append(BlueprintV2Node("budget", "orchestrator.bounded_cycle_gate",
                                         params={"max_cycles": 3, "max_dispatches": 0}))
    project.node_map()["observe"].params["threshold"] = threshold
    project.edges = [edge for edge in project.edges if edge.kind == "resource"]
    project.edges.extend(BlueprintV2Edge(f"{source}_{port}", "exec", source, port, target, "exec_in")
                         for source, port, target in (
                             ("start", "success", "budget"), ("budget", "continue", "observe"),
                             ("budget", "completed", "done"), ("observe", "success", "budget"),
                             ("observe", "failure", "missing"),
                         ))
    save_blueprint_v2(project, path)
    host = CanonicalApplicationRunService()
    outcome = host.run(CanonicalApplicationRunRequest(
        path, execution_mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION,
    ), services=replace(_services(provider), capture_window_service=_MutableWindowService([_window()])))
    assert outcome.receipt.unique_runner and not outcome.receipt.ok, outcome.receipt.error
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    evidence = write_run_reports(
        outcome.result, project_path=str(path), output_dir=tmp_path / "runs/latest",
        canonical_outcome=outcome,
    )[CANONICAL_RUN_EVIDENCE_JSON]
    return path, frames, read_canonical_run_summary(evidence), host, outcome


def test_typed_repair_preserves_source_and_optionally_compares_recordings(tmp_path, failed_template_run):
    path, frames, run, _, _ = failed_template_run
    original = path.read_bytes()
    store = BlueprintPatchProposalStore(tmp_path / "state")
    suggestion, = analyze_recognition_repair(run)["suggestions"]
    assert suggestion["kind"] == "adjust_threshold", suggestion
    assert suggestion["evidence"]["thumbnail_available"]
    with pytest.raises(ValueError, match="THUMBNAIL_NOT_RECORDING"):
        queue_recognition_repair(run, suggestion, store, frames=Path(run["evidence_dir"]) / "flight_recorder")
    assert not store.list_pending()
    record = queue_recognition_repair(run, suggestion, store, frames=frames)
    assert record["status"] == "pending" and store.get_proposal(record["proposal_id"]) == record
    assert preview_blueprint_patch(load_blueprint_v2(path), record["operations"], source_path=path)["ok"]
    review = record["repair_evidence"]["offline_review"]
    assert review["real_input"] is False
    baseline, candidate = review["variants"]
    assert baseline["repeat_equal"] and not baseline["ok"], baseline
    assert candidate["repeat_equal"] and candidate["ok"], candidate
    assert path.read_bytes() == original
    assert not (tmp_path / "data" / "learned_behavior_library").exists()
    path.write_bytes(original + b"\n")
    with pytest.raises(ValueError, match="REPAIR_SOURCE_SHA_MISMATCH"):
        queue_recognition_repair(run, suggestion, store)
    assert len(store.list_pending()) == 1


def test_home_and_workbench_share_repair_evidence(tmp_path, app, failed_template_run):
    path, _, run, host, outcome = failed_template_run
    source = path.read_bytes()
    store = BlueprintPatchProposalStore(tmp_path / "state")
    controller = type("IdleResident", (), {
        "active_run_ids": lambda self: (), "completed_run_summaries": lambda self: (),
    })()
    dialog = HomeRunHistoryDialog(controller, proposal_store=store)
    workbench = FailureRepairPanel()
    try:
        dialog._show_archive([run])
        workbench.set_outcome(outcome, host, "saved", lambda: "saved", proposal_store=store)
        for actions in (dialog.recognition_repair, workbench.recognition_repair):
            actions.analyze.click()
            assert actions.options.currentData()["evidence"]["run_id"] == run["run_id"]
            assert LIVE_RECHECK_REQUIRED in actions.description.text()
            assert actions.propose.isEnabled()
        dialog.recognition_repair.propose.click()
        _wait_for(lambda: "已进入待审队列" in dialog.recognition_repair.description.text())
        record, = store.list_pending()
        assert record["repair_evidence"]["offline_review"] == {"status": "not_run"}
        assert any("L2 离线复核未做" in view.toPlainText() for view in dialog.findChildren(QPlainTextEdit))
        assert not dialog.review_run.isEnabled() and path.read_bytes() == source
    finally:
        dialog.reject()
        workbench.close()


def test_stdio_diagnosis_is_read_only_and_uses_existing_patch_tool(tmp_path, failed_template_run):
    from anyio import run as anyio_run
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    path, _, run, _, _ = failed_template_run
    source = path.read_bytes()
    repo = Path(__file__).resolve().parents[1]
    args = [str(repo / "integration_workers/koyori_mcp_server.py"), "--project-root", str(tmp_path)]
    env = dict(os.environ, KOYORI_RESIDENT_STATE_DIR=str(tmp_path / "state"))

    async def exercise():
        params = StdioServerParameters(command=sys.executable, args=args, cwd=str(repo), env=env)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                assert "koyori_diagnose_run_repair" in {tool.name for tool in (await session.list_tools()).tools}
                result = (await session.call_tool("koyori_diagnose_run_repair", {"run_id": run["run_id"]})).structured_content
                assert result["ok"] and result["offline_review"]["status"] == "not_run", result
                assert str(tmp_path).replace("\\", "/") not in json.dumps(result)
                assert result["blueprint_path"] == "examples/repair.blueprint_v2.json"
                assert not list(tmp_path.rglob("pending_blueprint_patches"))
                suggestion, = result["suggestions"]
                response = (await session.call_tool(result["next_tool"], {
                    "blueprint_path": result["blueprint_path"], "base_sha256": result["base_sha256"],
                    "operations": suggestion["operations"], "reason": suggestion["message"],
                })).structured_content
                assert response["ok"] and response["status"] == "pending", response

    anyio_run(exercise)
    assert path.read_bytes() == source
