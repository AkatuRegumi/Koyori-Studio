from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import json
import pytest
from PySide6.QtWidgets import QPlainTextEdit

from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest, CanonicalApplicationRunService, resolve_saved_blueprint_live_execution_request,
)
from automation_studio.ui_qt.panels.runtime_debug_panel import RuntimeDebugPanel
from tests.test_b4_g0_control_baseline import ASSETS, Window
from tests.test_blueprint_debug_navigation import app, isolated, shell
from tools.b4_g0_input_receiver import summarize


REGRESSION_META = {"tiers": ("focused",), "area": "workbench_input_diagnostics",
                   "serial": True, "parallel_safe": False, "source_chain": True, "writes": ("tmp_path",)}
TIMED_DEMO = Path("examples/task_flow_timed_directional_action.blueprint_v2.json")
PRODUCT_TARGET = {
    "status": "BOUND_RESOLVED",
    "runtime_lease": {"current_title": "Receiver", "process_executable": r"C:\Example\python.exe", "runtime_hwnd": 4444},
}


def keyboard_event(kind, key, time_ms, *, repeat=False):
    return {"kind": kind, "wparam": ord(key), "received_ns": round(time_ms * 1e6), "auto_repeat": repeat}


def test_receiver_overlap_and_legacy_pressure_test():
    pairs = [keyboard_event(kind, key, stamp) for kind, key, stamp in (
        ("key_down", "A", 0), ("key_down", "W", 4), ("key_up", "W", 3000), ("key_up", "A", 3001),
    )]
    summary = summarize(pairs)
    assert summary["q_down_count"] == summary["q_up_count"] == 0
    keyboard = summary["keyboard"]
    assert keyboard["down_count"] == keyboard["up_count"] == 2
    assert {row["key"]: (row["down"], row["up"], row["matched"]) for row in keyboard["keys"]} == {
        "A": (1, 1, 1), "W": (1, 1, 1),
    }
    assert not keyboard["pending_keys"] and not keyboard["unmatched_up"] and not keyboard["unmatched_down"]
    assert keyboard["longest_overlap"] == {"keys": ["A", "W"], "duration_ms": 2996}

    events = [keyboard_event(f"key_{action}", "Q", i * 100 + duration) for i in range(100)
              for action, duration in (("down", 0), ("up", 10))]
    summary = summarize(events, 10)
    assert summary["actual_received_hz"] == 10 and summary["sample_count_complete"]
    assert summary["q_down_count"] == summary["q_up_count"] == 100
    assert summary["keyboard"]["keys"][0]["last_hold_ms"] == 10


def test_receiver_keeps_unpaired_and_repeat_only_events_uncertain():
    sample = [keyboard_event(kind, key, ms) for kind, key, ms in (
        ("key_up", "W", 0), ("key_down", "A", 5),
        ("syskey_down", "E", 9), ("syskey_down", "E", 10), ("syskey_up", "E", 20),
    )]
    sample.append(keyboard_event("key_down", "Q", 30, repeat=True))
    data = summarize(sample)["keyboard"]
    assert data["pending_keys"] == ["A", "Q"]
    assert data["unmatched_down"] == 4 and data["unmatched_up"] == 2
    assert not data["longest_overlap"]
    assert all(row["matched"] == 0 and row["last_hold_ms"] is None for row in data["keys"])


@pytest.mark.parametrize("status", ["BOUND_RESOLVED", "BOUND_TARGET_UNAVAILABLE", "BOUND_TARGET_AMBIGUOUS"])
def test_product_window_target_preflight_reports_owner_snapshot(tmp_path, status):
    request = CanonicalApplicationRunRequest(TIMED_DEMO, execution_mode="live_auto")
    report = CanonicalApplicationRunService.preview_input_target(TIMED_DEMO, window_service=Window(),
        window_target_status=lambda: {**PRODUCT_TARGET, "status": status})
    assert report["compile_ok"], report
    assert not report["input_authorization_created"] and not report["runtime_authorized"]
    assert not report["runner_started"] and not report["input_dispatched"]
    target = report["input_target_preview"]
    assert target["status"] == status and target["source"] == "Product Window Target"
    if status == "BOUND_RESOLVED":
        assert target["title"] == "Receiver" and target["hwnd"] == 4444
    else:
        assert "hwnd" not in target and "title" not in target
    with pytest.raises(ValueError, match="OPERATOR_PERMISSION_REQUIRED"):
        resolve_saved_blueprint_live_execution_request(request)
    assert not list(tmp_path.glob("*.json"))


@pytest.mark.parametrize("match_count,expected", [(0, "WINDOW_TARGET_NOT_FOUND"), (1, "RESOLVED"), (2, "WINDOW_TARGET_AMBIGUOUS")])
def test_explicit_window_binding_has_precedence(tmp_path, match_count, expected):
    class Windows(Window):
        def list_windows(self, **_kwargs):
            return [self.info] * match_count

    def unintended_resident_lookup():
        pytest.fail("explicit Blueprint WindowBinding must take precedence")

    report = CanonicalApplicationRunService.preview_input_target(ASSETS / "tap_20hz_key_press.blueprint_v2.json",
        window_service=Windows(),
        window_target_status=unintended_resident_lookup)
    target = report["input_target_preview"]
    assert target["source"] == "Blueprint WindowBinding" and target["status"] == expected
    assert target.get("title") == (Window.info.title if match_count == 1 else None)
    assert not report["input_authorization_created"]


def test_workbench_shows_target_preview_in_live_mode(shell, tmp_path, monkeypatch):
    from automation_studio.ui_qt import main_window

    def unexpected_run_service():
        pytest.fail("target preview must not open the run journal")

    monkeypatch.setattr(main_window, "get_canonical_application_run_service", unexpected_run_service)
    monkeypatch.setattr(shell.window_target_product_client, "window_target_status", lambda: PRODUCT_TARGET)
    shell.load_project(TIMED_DEMO)
    island = shell.runtime_command_island
    assert island.target_preview_button.isHidden()
    island.set_live_test_enabled(True)
    button = island.target_preview_button
    assert not button.isHidden() and button.text().startswith("目标预览")
    assert "Receiver" in button.toolTip() and "python.exe" in button.toolTip()
    assert "Product Window Target" in button.toolTip() and "运行前" in button.toolTip()
    monkeypatch.setattr(shell.window_target_product_client, "window_target_status",
                        lambda: {"status": "BOUND_TARGET_UNAVAILABLE"})
    shell._refresh_live_run_target()
    assert "未解析" in button.text() and "Receiver" not in button.toolTip()
    assert not (tmp_path / "journal.json").exists()
    island.set_live_test_enabled(False)
    assert button.isHidden()


def test_run_refreshes_preview_before_ordinary_reservation(shell, monkeypatch):
    from automation_studio.ui_qt import main_window
    from automation_studio.canonical_application_run_service import CanonicalApplicationAdmissionError

    shell.load_project(TIMED_DEMO)
    current = deepcopy(PRODUCT_TARGET)
    monkeypatch.setattr(shell.window_target_product_client, "window_target_status", lambda: current)
    island = shell.runtime_command_island
    island.set_live_test_enabled(True)
    current["runtime_lease"]["current_title"] = "Changed Resident target"
    started = []

    def capture_reservation(request):
        assert "Changed Resident target" in island.target_preview_button.toolTip()
        assert request.execution_mode == "live_auto" and request.operator_confirmed_real_input
        started.append(request)
        raise CanonicalApplicationAdmissionError("APPLICATION_RUN_BUSY", "isolated reservation fixture")

    monkeypatch.setattr(main_window, "reserve_canonical_application_run", capture_reservation)
    monkeypatch.setattr(main_window, "get_canonical_application_run_service",
                        lambda: SimpleNamespace(application_safety_snapshot=lambda: {}))
    shell.run_runtime_plan()
    assert len(started) == 1
    assert not shell._runtime_worker_is_running()
    island.set_live_test_enabled(False)


def test_debug_input_summary_and_lazy_json(app, tmp_path):
    panel = RuntimeDebugPanel()
    panel.resize(460, 460)
    panel.show()
    receipt = {"run_id": "run_fixture", "run_state": "completed",
        "terminal_cleanup_receipt": {"run_id": "run_fixture", "terminal_input_release_confirmed": True}}
    def input_result(action, stamp):
        return {"input_result": {"action": action, "key": "a", "hwnd": 4444, "ok": True,
            "metadata": {"output_dispatch_lifecycle": {"phase": "COMPLETED", "issued_at_monotonic": stamp}}}}
    payload = {"receipt": receipt, "service_diagnostics": {"supervised_desktop_io": {
        "product_window_target_lease": PRODUCT_TARGET["runtime_lease"], "authorization": {"operator_confirmed": True},
        "receipts": [input_result("key_down", 12), input_result("key_up", 15)],
    }}, "large": "x" * 20_000}
    evidence = tmp_path / "canonical_run_evidence.json"
    evidence.write_text(json.dumps(payload), encoding="utf-8")
    before, original = evidence.read_bytes(), deepcopy(payload)
    panel.show_input_result_json("Canonical Product Run 结果", payload, evidence_path=evidence)
    app.processEvents()
    summary = panel.input_text.toPlainText()
    for fact in ("run_fixture", "completed", "Receiver", "python.exe", "已确认", "key_down", "key_up", "3000.0 ms", "EFFECT_UNKNOWN"):
        assert fact in summary
    assert not panel.input_json_text.toPlainText() and panel.input_json_text.isHidden()
    panel.input_details_button.click()
    app.processEvents()
    preview = panel.input_json_text.toPlainText()
    assert "\n  \"receipt\":" in preview and "_preview_notice" in preview and len(preview) < len(before)
    assert panel.input_json_text.lineWrapMode() == QPlainTextEdit.WidgetWidth
    assert panel.input_json_text.horizontalScrollBar().maximum() == 0
    assert len(preview.splitlines()) > 10
    panel.input_copy_button.click()
    assert app.clipboard().text() == preview
    assert payload == original and evidence.read_bytes() == before
    panel.clear_current_tab()
    assert not panel.input_details_button.isEnabled() and not panel.input_json_text.toPlainText()
    panel.show_input_result_json("Canonical Product Run 结果", payload, evidence_path=evidence)
    panel.input_details_button.click()
    panel.show_input_result_json("下一次运行", {"receipt": {"run_id": "new"}})
    assert "Receiver" not in panel.input_text.toPlainText() and panel.input_json_text.isHidden()
    assert not panel.input_json_text.toPlainText()
    panel.close()
