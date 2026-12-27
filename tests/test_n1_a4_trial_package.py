"""New combined acceptance asset exercised via recording I/O and rendered Host pixels."""

from dataclasses import replace
from pathlib import Path
from threading import RLock
import time

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QImage, QKeyEvent, QPainter

from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP, CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.services.window_service import RectInfo
from automation_studio.strategy_memory_repository import DurableStrategyRepository
from tests.test_b4_g05_key_press import isolated_inputs
from tests.test_random_target_moveto_acceptance import app
from tests.test_scoped_watcher_handoff import recording_services
from tools.n1_a4_dungeon_host import DungeonWindow, HEIGHT, TITLE, WIDTH, paint_dungeon


REGRESSION_META = {"tiers": ("focused",), "area": "n1_a4_windows_trial_package", "serial": True,
                   "parallel_safe": False, "source_chain": True, "writes": ("tmp_path",)}


class TrialPixels:
    def __init__(self, widget, *, device_changes=False):
        self.widget = widget
        self.lock = RLock()
        self.completed = []
        self.device_changes = device_changes
        self.capture_count = 0

    def advance(self, now):
        with self.lock:
            self.widget.world.advance(now)

    def key(self, key, down, now):
        with self.lock:
            if key == "f8":
                event_type = QEvent.KeyPress if down else QEvent.KeyRelease
                event = QKeyEvent(event_type, Qt.Key.Key_F8, Qt.KeyboardModifier.NoModifier)
                if down:
                    self.widget.keyPressEvent(event)
                else:
                    self.completed.append(self.widget.world)
                    self.widget.keyReleaseEvent(event)
            else:
                self.widget.world.key(key, down, now)

    def is_available(self):
        return True

    def capture_frame(self, *, region=None, frame_id=1, require_fresh_frame=False):
        with self.lock:
            self.capture_count += 1
            self.advance(time.monotonic())
            image = QImage(WIDTH, HEIGHT, QImage.Format.Format_RGB888)
            painter = QPainter(image)
            paint_dungeon(painter, self.widget.world)
            painter.end()
            metadata = {"synthetic_test": True, "window_generation": 1}
            if self.device_changes and self.capture_count > 1:
                metadata["device_generation"] = 2
            return FrameSnapshot(WIDTH, HEIGHT, "RGB", bytes(image.constBits()), image.bytesPerLine(), frame_id,
                                 provider_id="wgc_window", coordinate_space="window_client",
                                 region=(0, 0, WIDTH, HEIGHT), captured_at_monotonic=time.monotonic(),
                                 metadata=metadata)

    def close(self, reason=""):
        pass


@pytest.mark.parametrize("device_changes", [False, True], ids=["stable_device", "device_changes_before_issue"])
def test_saved_trial_exact_room_then_calibrates_two_winning_pools(app, tmp_path, monkeypatch, device_changes):
    window = DungeonWindow(2831, tmp_path)
    window.timer.stop()
    pixels = TrialPixels(window, device_changes=device_changes)
    service, ports = isolated_inputs(monkeypatch)
    bundle = recording_services(service, pixels)
    target = bundle.input_window_service
    rect = RectInfo(0, 0, WIDTH, HEIGHT)
    target.info = replace(target.info, title=TITLE, process_executable="python.exe",
                          rect=rect, client_rect=rect)
    key_down, key_up = ports.keyDown, ports.keyUp

    def on_down(key):
        key_down(key)
        pixels.key(key, True, time.monotonic())

    def on_up(key):
        key_up(key)
        pixels.key(key, False, time.monotonic())

    ports.keyDown, ports.keyUp = on_down, on_up
    repo = DurableStrategyRepository(tmp_path / "memory.json")
    path = Path("examples/n1_a4_dungeon_trial.blueprint_v2.json")
    request = CanonicalApplicationRunRequest(project_path=path, execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True, emergency_stop_armed=True, human_takeover_priority=True,
        run_timeout_ms=190000, strategy_memory_commit_authorized=True)
    events = []
    owner = CanonicalApplicationRunService(strategy_memory_repository=repo, journal_path=tmp_path / "journal.db")
    try:
        outcome = owner.run(request, services=bundle,
            runtime_event_callback=lambda event: events.append(dict(event))
            if event.get("event") == "orchestrator_stage_strategy_selected" else None)
    finally:
        owner.close_task_journal()
        window.close()
    if device_changes:
        assert not outcome.receipt.ok
        assert outcome.result.visited[-2:] == ["move", "failed"]
        assert outcome.receipt.error == "N1_A4_WINDOWS_NAVIGATION_OR_COMBAT_ADMISSION_FAILED"
        admission = outcome.result.controller_task_results["move"]["controller_result"]["last_final_admission"]
        assert admission["reason"] == "scene_generation_changed_at_issue"
        assert admission["diagnostics"]["policy"]["scene_identity"]["device_generation"] == 1
        assert admission["diagnostics"]["actual_scene_identity"]["device_generation"] == 2
        assert not ports.events
        assert not events and not outcome.result.strategy_memory_commit_receipts
        assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        return
    assert outcome.receipt.ok, outcome.receipt.error + "\n" + (
        "\n".join(outcome.result.log_lines[-26:]) if outcome.result else "")
    assert outcome.receipt.standard_compiler and outcome.receipt.unique_runner
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert not ports.held
    assert outcome.result.visited.count("same_room") == 20
    assert outcome.result.data_outputs["same_room"]["result"] is True
    finished = [*pixels.completed, window.world]
    assert len(finished) == 5
    assert all(r.clear_at is not None and not r.held and not r.cooldown_violations for r in finished)
    expected = [[2, 0], [1, 0], [1, 1], [0, 1], [0, 2]]
    assert all([row["room"] for row in r.room_history] == expected for r in finished)
    assert len({r.speed_x for r in finished}) == 2
    assert [event["strategy_id"] for event in events] == ["poke_small_skills", "burst_cd_priority",
        "poke_small_skills", "burst_cd_priority", "burst_cd_priority"]
    assert events[-1]["calibration_deficit"] == 0 and events[-1]["effective_utility"] > events[-1]["base_utility"]
    persisted = DurableStrategyRepository(repo.path).load().state
    assert persisted["revision"] == 5
    assert all(ep["verified"] is True and ep["success"] is True for ep in persisted["episodes"])
    print(outcome.run_id, [event["strategy_id"] for event in events],
          [ep["duration_ms"] for ep in persisted["episodes"]], "revision", persisted["revision"])
