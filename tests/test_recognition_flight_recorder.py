from collections import Counter
from dataclasses import replace
from io import BytesIO
import json

import pytest
from PIL import Image
from PySide6.QtWidgets import QDialog

from automation_studio.blueprint_v2 import save_blueprint_v2
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_READONLY_LIVE_PERCEPTION, CanonicalApplicationRunRequest, CanonicalApplicationRunService,
)
from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway
from automation_studio.product_run_viewmodel import freeze_value, thaw_value
from automation_studio.resident_local_control import _jsonable
from automation_studio.run_reports import (
    CANONICAL_RUN_EVIDENCE_JSON, read_canonical_run_evidence, read_recent_canonical_run_summaries, write_run_reports,
)
from automation_studio.runtime_adapters.yolo_backend_registry import YOLOBackendRegistry
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.recognition_flight_recorder import RecognitionFlightRecorder
from automation_studio.run_storage_settings import RUN_OUTPUT_DIR_ENV
from automation_studio.ui_qt.dialogs.home_run_history_dialog import HomeRunHistoryDialog
from automation_studio.ui_qt.panels.runtime_debug_panel import RuntimeDebugPanel
from tests.test_blueprint_debug_navigation import app
from tests.test_b07_c05_canonical_input_execution_context import _RecordingInputExecutor
from tests.test_canonical_ocr_window_client_product import _services, _window
from tests.test_canonical_yolo_action_target_product import FrameProvider, IsolatedAdapter, WEIGHTS, _project
from tests.test_product_window_target_binding_wb4 import _MutableWindowService


def _recognition(score, threshold=.70, matched=True):
    return {"score": score, "threshold": threshold, "matched": matched}


def test_ten_thousand_steps_keep_one_low_hit_and_bounded_worst_samples(tmp_path, canonical_run):
    recorder = RecognitionFlightRecorder()
    image = Image.new("RGB", (960, 540), "#407c9a")
    frame = FrameSnapshot(960, 540, pixel_format="RGB", data=image.tobytes(), bytes_per_line=2880)
    for step in range(1, 10001):
        score = .72 if step == 4 else .96
        recorder.record("enter", "template_match", step, _recognition(score), frame=frame)
        if step <= 24:
            # Compete for the same per-run budget. Normal later hits should not change the samples.
            recorder.record(f"other_{step % 8}", "yolo_detect", step, _recognition(.77), frame=frame)
        if step in (6, 7, 8):
            recorder.record("absent", "yolo_detect", step, _recognition(0, matched=False))
    health, jpegs = recorder.finish()
    stats = health["node_stats"]["enter"]
    assert stats == {
        "hit_count": 10000, "miss_count": 0, "near_miss_count": 1,
        "min_score": .72, "max_score": .96, "avg_score": pytest.approx((9999 * .96 + .72) / 10000),
        "last_score": .96, "threshold": .70, "worst_step_index": 4,
    }
    anomalies = health["anomalies"]
    assert len(anomalies) == len(jpegs) == 20
    assert max(Counter(sample["node_id"] for sample in anomalies).values()) == 3
    assert sum(len(jpeg) for jpeg in jpegs) <= 20 * 128 * 1024
    assert all(len(jpeg) <= 128 * 1024 for jpeg in jpegs)
    index = next(i for i, sample in enumerate(anomalies) if sample["node_id"] == "enter")
    assert anomalies[index]["step_index"] == 4
    assert anomalies[index]["kind"] == "near_miss"
    assert anomalies[index]["baseline_avg"] == .96
    assert Image.open(BytesIO(jpegs[index])).size == (480, 270)
    assert len(json.dumps(health)) < 16_000
    path, _, _, _, outcome, _ = canonical_run("vision.yolo_detect")
    outcome.result.recognition_health = health
    outcome.result.recognition_snapshot_jpegs = jpegs
    evidence_path = write_run_reports(
        outcome.result, project_path=str(path), output_dir=tmp_path / "soak-reports", canonical_outcome=outcome,
    )[CANONICAL_RUN_EVIDENCE_JSON]
    snapshots = list((evidence_path.parent / "flight_recorder").glob("*.jpg"))
    assert len(snapshots) == sum(bool(jpeg) for jpeg in jpegs) <= 20
    assert sum(path.stat().st_size for path in snapshots) <= 20 * 128 * 1024


def test_baseline_dip_use_only_prior_hits_and_upper_edge_is_inclusive():
    recorder = RecognitionFlightRecorder()
    for step, (score, matched) in enumerate(((.96, True), (.1, False), (.96, True), (.84, True), (.78, True)), 1):
        recorder.record("door", "wait_template_match", step, _recognition(score, matched=matched))
    health, _ = recorder.finish()
    assert [(sample["kind"], sample["step_index"]) for sample in health["anomalies"]] == [
        ("miss", 2), ("near_miss", 5), ("near_miss", 4),
    ]
    assert health["anomalies"][2]["baseline_avg"] == .96


@pytest.mark.parametrize(("threshold", "score", "near_miss"), [
    (.95, .95, True), (.95, .97, True), (.95, .971, False), (.994, .995, False),
])
def test_high_threshold_scales_the_edge_and_excludes_near_perfect_scores(threshold, score, near_miss):
    recorder = RecognitionFlightRecorder()
    recorder.record("enter", "template_match", 1, _recognition(score, threshold=threshold))
    health, _ = recorder.finish()
    assert health["node_stats"]["enter"]["near_miss_count"] == int(near_miss)


@pytest.fixture
def canonical_run(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOMATION_STUDIO_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.chdir(tmp_path)

    def run(spec, confidence=.97, *, capture=FrameProvider):
        provider, adapter = capture(), IsolatedAdapter(confidence=confidence)
        project = _project(spec)
        if spec.endswith("yolo_detect"):
            project.node_map()["observe"].params["confidence_threshold"] = .95
        path = tmp_path / "examples" / "recognition.blueprint_v2.json"
        path.parent.mkdir(exist_ok=True)
        (path.parent / "weights.pt").write_bytes(WEIGHTS)
        provider.image.crop((31, 24, 39, 30)).save(path.parent / "marker.png")
        save_blueprint_v2(project, path)
        inputs = _RecordingInputExecutor()
        services = replace(_services(provider), input_executor=inputs,
                           capture_window_service=_MutableWindowService([_window()]),
                           yolo_backend_registry=YOLOBackendRegistry([adapter]))
        service = CanonicalApplicationRunService()
        outcome = service.run(CanonicalApplicationRunRequest(
            path, execution_mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION,
        ), services=services)
        output_dir = tmp_path / "runs" / "latest"
        evidence = write_run_reports(outcome.result, project_path=str(path), output_dir=output_dir,
                                     canonical_outcome=outcome)[CANONICAL_RUN_EVIDENCE_JSON]
        return path, inputs, provider, service, outcome, evidence

    return run


@pytest.mark.parametrize(("spec", "confidence", "matched"), [
    ("vision.template_match", .97, True),
    ("vision.yolo_detect", .97, True),
    ("watcher.yolo_detect", None, False),
])
def test_canonical_runner_archives_template_and_yolo_health(canonical_run, spec, confidence, matched):
    _, inputs, provider, _, outcome, evidence_path = canonical_run(spec, confidence)
    assert outcome.receipt.standard_compiler and outcome.receipt.unique_runner
    assert outcome.receipt.ok is matched, outcome.receipt.error
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert len(provider.calls) == 1
    if matched:
        assert outcome.result.data_outputs["target"]["target"]["x"] == 35
        assert [(item["x"], item["y"]) for item in inputs.calls] == [(35, 27)]
        assert outcome.result.input_results["click"]["metadata"]["physical_input_issued"] is False
    else:
        assert not inputs.calls
    evidence = read_canonical_run_evidence(evidence_path)
    health = evidence["result"]["recognition_health"]
    stats = health["node_stats"]["observe"]
    assert stats["hit_count"] == int(matched)
    assert stats["miss_count"] == int(not matched)
    if spec == "vision.template_match":
        assert stats["near_miss_count"] == 0 and health["anomalies"] == []
        assert "recognition_snapshots" not in evidence
        return
    sample, = health["anomalies"]
    assert sample["kind"] == ("near_miss" if matched else "miss")
    assert sample["node_op"] == outcome.result.recognition_results["observe"]["op"]
    assert "snapshot" not in sample
    snapshot_path = evidence_path.parent / evidence["recognition_snapshots"]["0"]
    assert snapshot_path.stat().st_size <= 128 * 1024
    assert max(Image.open(snapshot_path).size) <= 480
    assert sorted(snapshot_path.parent.iterdir()) == [snapshot_path]


def test_home_workbench_and_mcp_project_recognition_anomaly(tmp_path, monkeypatch, app, canonical_run):
    path, _, _, service, outcome, evidence_path = canonical_run("vision.yolo_detect")
    output_dir = evidence_path.parents[2]
    monkeypatch.setenv(RUN_OUTPUT_DIR_ENV, str(output_dir))
    rows = read_recent_canonical_run_summaries(output_dir)
    live_rows = service.completed_run_summaries()
    assert live_rows[0]["recognition_health"]["node_stats"]["observe"]["near_miss_count"] == 1
    controller = type("IdleResident", (), {
        "active_run_ids": lambda self: [], "completed_run_summaries": lambda self: [],
    })()
    dialog = HomeRunHistoryDialog(controller)
    panel = RuntimeDebugPanel()
    try:
        dialog._show_archive(rows)
        dialog._show_resident(([], live_rows))
        assert "识别健康与边缘告警" in dialog.details.toPlainText()
        assert "最低 0.97" in dialog.details.toPlainText()
        item = dialog.anomalies.item(0)
        assert "近失" in item.text() and not item.icon().isNull()
        dialog._show_anomaly_snapshot(item)
        assert dialog.findChild(QDialog).windowTitle() == item.text()
        assert dialog.copy_context.isEnabled()
        dialog.copy_context.click()
        copied = json.loads(app.clipboard().text())["recognition_anomalies"]
        assert copied[0]["score"] == .97 and "snapshot" not in copied[0]
        panel.show_run_result(outcome.result)
        assert "最低 0.97" in panel.run_result_text.toPlainText()
        assert "近失" in panel.run_result_text.toPlainText()
    finally:
        dialog.reject()
        panel.close()

    view = service.snapshot(outcome.run_id)
    result = thaw_value(view.result_summary)
    result["recognition_health"]["anomalies"][0].update(
        detail=r"failed near C:\Users\private\asset.png", snapshot=str(path),
    )
    wire_view = _jsonable(replace(view, result_summary=freeze_value(result)))
    gateway = KoyoriMcpGateway(tmp_path, runs_root=output_dir.parent)
    monkeypatch.setattr(gateway, "_resident_call", lambda *_: {"found": True, "run": wire_view})
    received = gateway.koyori_get_run_status(outcome.run_id)["recognition_health"]
    assert received["node_stats"]["observe"]["min_score"] == .97
    assert received["anomalies"][0]["detail"] == "[path redacted]"
    assert "snapshot" not in received["anomalies"][0] and "private" not in json.dumps(received)
    recent, = gateway.koyori_inspect_recent_runs()["runs"]
    assert recent["recognition_health"]["node_stats"] == received["node_stats"]
    assert "snapshot" not in recent["recognition_health"]["anomalies"][0]
    gateway.close()
