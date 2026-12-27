"""Exercise the Home exam boundary without real desktop input."""
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
import os

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox, QPushButton

from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.product_run_viewmodel import freeze_value
from automation_studio.resident_local_control import DEFAULT_MAX_MESSAGE_BYTES, ResidentLocalControlServer
from automation_studio.ui_qt.dialogs.navigation_exam_dialog import NavigationExamDialog
from tests.test_n2_scrolling_dungeon_trial import app, run_trial
from tools.n1_a4_dungeon_host import DungeonWindow, publish_trial_inventory
from tools.random_target_tracking_host import write_external_report


@pytest.fixture
def exam(app, tmp_path, monkeypatch):
    host = DungeonWindow(2831, tmp_path, scrolling=True, corridor=True, loot_trial=True)
    host.timer.stop()
    host.show()
    publish_trial_inventory(tmp_path, host)
    window = SimpleNamespace(hwnd=int(host.winId()), process_id=os.getpid(), title=host.windowTitle())
    windows = SimpleNamespace(window_info=lambda hwnd: window, foreground_window=lambda: window)
    lease = dict(runtime_lease=dict(runtime_hwnd=window.hwnd, runtime_pid=window.process_id))
    submissions, commands = [], []

    def submit(**request):
        submissions.append(request)
        return dict(accepted=True, run_id="trial")

    controller = SimpleNamespace(
        launch_navigation_exam=lambda **kw: (tmp_path, SimpleNamespace(poll=lambda: None)),
        bind_window_target_selected=lambda **kw: lease, window_target_status=lambda: lease,
        submit_saved_blueprint=submit,
        command_application_run=lambda **kw: commands.append(kw) or dict(accepted=True),
    )
    dialog = NavigationExamDialog(controller, windows, BlueprintPatchProposalStore(tmp_path / "state"))
    dialog.show()
    dialog.launch.click()
    dialog._tick()
    dialog.plan.click()
    path = Path(dialog.record["blueprint_path"])
    assert not path.exists() and dialog.record["step_evidence"][0]["hypothesis_role"] == "enemy"
    dialog.findChild(QDialog).close()
    dialog.plan.click()
    assert len(dialog.store.list_pending()) == 1
    review = next(item for item in dialog.findChildren(QDialog) if item.isVisible())
    next(b for b in review.findChildren(QPushButton) if b.text() == "确认保存新蓝图").click()
    assert path.exists() and not submissions
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.No)
    dialog.start.click()
    assert not dialog.timer.isActive()
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    dialog.start.click()
    yield dialog, submissions, commands
    dialog.close()
    host.close()


def test_home_exam_pixels_and_report(exam, tmp_path, monkeypatch):
    dialog, submissions, _ = exam
    dialog._tick()
    dialog.timer.stop()
    request, = submissions
    assert request["approved_real_input"] is True
    result, worlds, _ = run_trial(tmp_path/"pixel", monkeypatch, rounds=1, memory_path=tmp_path/"memory.json",
                                  corridor=True, loot_trial=True, saved_blueprint=request["project_path"])
    assert result.receipt.ok, result.result.log_lines[-8:]
    world, = worlds
    assert world.report()["clear"] and len(world.loot_pickups) == 2
    write_external_report(tmp_path / "round-001.json", world.report())
    @dataclass
    class Snapshot:
        run_id: str = "trial"
        lifecycle_state: str = "RUNNING"
        terminal: bool = False
        terminal_reason: str = ""
        receipt_summary: tuple = ()
        run_trace: str = "x" * DEFAULT_MAX_MESSAGE_BYTES

    view = Snapshot()
    state = tmp_path / "resident"
    server = ResidentLocalControlServer(SimpleNamespace(snapshot=lambda run_id: view), SimpleNamespace(),
                                       state_dir=state, request_process_stop=lambda reason: None, started_at_ms=123)
    server.start()
    try:
        controller = KoyoriDesktopShellController(state_dir=state)
        with pytest.raises(RuntimeError, match="CONTROL_RESPONSE_TOO_LARGE"):
            controller.run_snapshot(run_id=view.run_id)
        dialog.controller.run_snapshot = controller.run_snapshot
        monkeypatch.setattr(dialog.reader, "request", lambda read: dialog._snapshot(read()))
        dialog._tick()
        assert dialog.run_id == "trial" and dialog.stop.isEnabled()
        view.lifecycle_state, view.terminal = "SUCCEEDED", True
        view.receipt_summary = freeze_value(result.receipt.to_dict())
        dialog._tick()
        assert not dialog.run_id
    finally:
        server.close()
    assert "拾取 2 次" in dialog.log.toPlainText() and "释键 True" in dialog.log.toPlainText()


def test_lost_binding(exam):
    dialog, submissions, _ = exam
    dialog.controller.window_target_status = lambda: {}
    dialog._tick()
    assert not submissions and "未绑定" in dialog.log.toPlainText()


def test_cancel_focus_wait(exam):
    dialog, submissions, _ = exam
    dialog.windows.foreground_window = lambda: None
    dialog._tick()
    dialog.stop.click()
    assert not dialog.timer.isActive() and not submissions


def test_stop_run(exam):
    dialog, submissions, commands = exam
    dialog._tick()
    dialog.stop.click()
    assert len(submissions) == 1 and commands[0]["command"] == "stop"
