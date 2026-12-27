import json
from pathlib import Path
from threading import Event

from PySide6.QtWidgets import QFileDialog, QMessageBox
import pytest

from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway
from automation_studio.run_health_summary import summarize_canonical_run
from automation_studio.training_dataset_project import AnnotationProjectStore, SplitConfig, resolve_frame_splits
from dev_harness.recorded_desktop import CrossAppDesktop
from tests.test_b1_computer_use_brain_loop import _intent, provider_server
from tests.test_b2_computer_use_workbench_ui import make_dialog, provider, wait_until
from tests.test_blueprint_debug_navigation import app, isolated, shell  # noqa: F401
from tests.test_l2_replay_verification_and_l1_checks import _encode_mp4, _paint_frames, _save_blueprint


@pytest.mark.parametrize("video", [False, True])
def test_l2_external_misses_become_pending_grouped_samples(shell, tmp_path, monkeypatch, video):
    frames = _paint_frames(tmp_path, "frames", present=False, count=2)
    source = tmp_path / "recorded.mp4" if video else frames
    if video:
        _encode_mp4(frames, source)
    assets = [source] if video else sorted(frames.glob("*.png"))
    source_bytes = [path.read_bytes() for path in assets]
    store = AnnotationProjectStore(tmp_path / "dataset")
    store.create(project_id="l2", display_name="Reviewed misses", classes=["target"])
    snapshot = store.load()
    store.set_split(SplitConfig(group_by="recording"), expected_revision=snapshot.revision,
                    expected_project_hash=snapshot.project_hash)
    original = store.path.read_bytes()
    shell.open_l2_replay_dialog()
    dialog = shell._l2_replay_dialog
    dialog._run_frames = source
    for index in range(2):
        frame = {"source_index": index}
        if not video:
            frame["file_name"] = assets[index].name
        dialog._add_recognition("door", {"matched": False, "reason": "below_threshold"}, frame)

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(store.root))
    prompts = []
    answer = QMessageBox.StandardButton.Cancel

    def confirm(_parent, _title, message, _buttons):
        prompts.append(message)
        return answer

    monkeypatch.setattr(QMessageBox, "question", confirm)
    dialog.recognition.setCurrentItem(dialog.recognition.topLevelItem(0))
    assert dialog.hard_sample_button.isEnabled()
    dialog.hard_sample_button.click()
    assert store.path.read_bytes() == original
    assert all(text in prompts[-1] for text in (str(source), "帧号 0", "door", "below_threshold"))
    answer = QMessageBox.StandardButton.Yes
    dialog.hard_sample_button.click()
    dialog.recognition.setCurrentItem(dialog.recognition.topLevelItem(1))
    dialog.hard_sample_button.click()
    dialog.hard_sample_button.click()

    project = store.load(verify_frame_files=True)
    assert len(project.frames) == len(project.hard_samples) == 2
    assert [record.metadata["recorded_frame_index"] for record in project.hard_samples] == [0, 1]
    assert all(record.review_status == "pending" and record.failure_reason == "door: below_threshold"
               for record in project.hard_samples)
    assert not project.annotations
    splits, groups = resolve_frame_splits(project)
    assert len(set(splits.values())) == len(set(groups.values())) == 1
    assert next(iter(groups.values())).startswith("video:sha256:" if video else "recording:l2.images.")
    assert [path.read_bytes() for path in assets] == source_bytes
    dialog.close()


def test_run_health_projects_same_receipt_to_workbench_and_gateway(shell, tmp_path):
    receipt = {"run_state": "failed", "terminal_cleanup_receipt": {
        "cleanup_complete": False, "terminal_input_release_confirmed": False,
    }}
    outcomes = {
        "player_seen": ["true", "false"],
        "door_seen": ["false"],
        "minimap_route": ["route_ready", "route_ready", "route_ready", "failure"],
        "move": ["target_lost", "target_lost", "success"],
    }
    controller = {"schema_version": "continuous_move_to_controller_result_v0_1",
                  "unstick_max_attempts": 0, "movement_plane": "xy", "hold_mode": "continuous_differential"}
    result = {"run_elapsed_ms": 42,
              "trace": [{"node_id": node, "outcome": port} for node, ports in outcomes.items() for port in ports],
              "controller_task_results": {"move": {"controller_result": controller}}}
    summary = summarize_canonical_run(receipt, result)
    assert len(summary["hints"]) == 3
    assert summary["metrics"]["navigation"]["minimap_route"] == {"hits": 3, "failures": 1, "total": 4}
    assert summary["metrics"]["move_branches"] == {"target_lost": 2, "success": 1}
    folder = tmp_path / "runs/latest/canonical_runs/run_123"
    folder.mkdir(parents=True)
    (folder / "canonical_run_evidence.json").write_text(json.dumps({"receipt": receipt, "result": result}), encoding="utf-8")
    row, = KoyoriMcpGateway(tmp_path, runs_root=tmp_path / "runs").koyori_inspect_recent_runs()["runs"]
    assert row["metrics"] == summary["metrics"] and row["hints"] == summary["hints"]
    assert row["elapsed_ms"] == 42 and row["node_visits"]["move"] == 3

    blueprint = _save_blueprint(tmp_path)
    shell._handle_runtime_worker_reports_ready({
        "run_health": summary, "run_health_blueprint": str(blueprint), "preloaded": {},
    })
    lines = shell.runtime_debug.run_health_label.text().splitlines()
    assert len(lines) == 5 and all(any(hint in line for line in lines) for hint in summary["hints"])
    shell.runtime_debug.open_l2_health_button.click()
    assert Path(shell._l2_replay_dialog.blueprint.text()) == blueprint
    assert not shell._l2_replay_dialog.isModal()
    shell._l2_replay_dialog.close()

    controller["unstick_max_attempts"] = 2
    result["trace"].append({"node_id": "minimap_route", "outcome": "route_ready"})
    assert len(summarize_canonical_run({}, result)["hints"]) == 0


@pytest.mark.parametrize("expand", [False, True])
def test_computer_use_stows_while_running_and_explicitly_retries_paused_step(
    app, tmp_path, monkeypatch, healthy_device_admission, expand,
):
    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 101
    requests = []
    first = Event()
    second = Event()
    release = Event()

    def respond(_frame, _recent, step):
        if step == 0:
            first.set()
            assert release.wait(10)
            return _intent("INVALID_SCHEMA")
        second.set()
        return _intent("COMPLETE")

    with provider_server(respond, requests) as url:
        spec, host = provider(url, health=healthy_device_admission)
        parent, dialog = make_dialog(tmp_path, monkeypatch, desktop, host, desktop.host(),
                                     activity_armed=not expand)
        try:
            assert dialog.collapse_on_run.isChecked()
            dialog.start.click()
            wait_until(first.is_set)
            assert dialog.mini_bar.isVisible() and not dialog.isVisible()
            if expand:
                dialog.expand_button.click()
                assert dialog.isVisible() and not dialog.mini_bar.isVisible()
            else:
                assert not dialog.expand_button.isVisible() and not dialog.mini_stop_button.isVisible()
                assert "动键鼠可随时接管停止" in dialog.mini_status.text()
            release.set()
            wait_until(lambda: dialog.worker is None)
            assert dialog.loop.session.status == "PAUSED"
            assert dialog.isVisible() and not dialog.mini_bar.isVisible() and dialog.resume_button.isVisible()
            assert len(requests) == 1
            dialog.resume_button.click()
            wait_until(second.is_set)
            wait_until(lambda: dialog.worker is None)
            assert dialog.loop.session.status == "COMPLETED"
            assert dialog.isVisible() and not dialog.mini_bar.isVisible() and not dialog.resume_button.isVisible()
            assert len(requests) == 2
        finally:
            release.set()
            dialog.close()
            parent.close()
