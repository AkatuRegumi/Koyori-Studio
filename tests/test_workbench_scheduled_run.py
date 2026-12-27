import ctypes
from datetime import datetime, time, timedelta
from hashlib import sha256
import time as system_time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTime
from PySide6.QtWidgets import QDialogButtonBox, QMessageBox, QPushButton

from automation_studio import workbench_scheduled_run as scheduled
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, save_blueprint_v2
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_DRY_RUN, APPLICATION_MODE_LIVE_AUTO, CanonicalApplicationAdmissionError,
)
from automation_studio.project_editing_identity import materialize_project_editing_identity
from automation_studio.ui_qt import main_window, runtime_worker
from automation_studio.ui_qt.dialogs import workbench_scheduled_run_dialog as dialog_module
from tests.test_blueprint_debug_navigation import app, isolated
from tests.test_koyori_companion_ui_qt import _wait, make_window
from tests.test_s3_physical_text_blueprint import _owner


def test_local_time_and_delay_choose_the_next_future_time():
    now = datetime(2026, 1, 15, 18, 17, 9)
    epoch_s = now.timestamp()
    assert scheduled.next_local_run_time(epoch_s, time(19, 30)) == now.replace(
        hour=19, minute=30, second=0,
    ).timestamp()
    assert scheduled.next_local_run_time(epoch_s, time(6, 2)) == (now + timedelta(days=1)).replace(
        hour=6, minute=2, second=0,
    ).timestamp()
    assert scheduled.next_local_run_time(epoch_s, time(18, 17)) == (now + timedelta(days=1)).replace(
        second=0,
    ).timestamp()
    assert scheduled.delayed_run_time(epoch_s, 1) == epoch_s + 60
    assert scheduled.delayed_run_time(epoch_s, 1440) == epoch_s + 86400
    with pytest.raises(ValueError, match="1 到 1440"):
        scheduled.delayed_run_time(epoch_s, 1441)


def test_win32_idle_sleep_flags_preserve_the_display_timer(monkeypatch):
    flags = []

    def set_execution_state(value):
        flags.append(value)
        return scheduled.ES_CONTINUOUS

    monkeypatch.setattr(scheduled, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(ctypes, "WinDLL",
                        lambda name: SimpleNamespace(SetThreadExecutionState=set_execution_state), raising=False)
    scheduled.set_scheduled_run_sleep_prevention(True)
    scheduled.set_scheduled_run_sleep_prevention(False)
    assert flags == [0x80000001, 0x80000000]


def _save(path, name="夜间任务"):
    project = BlueprintV2Project(name, "start", nodes=[
        BlueprintV2Node("start", "core.start"),
        BlueprintV2Node("done", "core.log", params={"message": "scheduled once"}),
    ], edges=[BlueprintV2Edge("next", "exec", "start", "success", "done", "exec_in")])
    materialize_project_editing_identity(project)
    save_blueprint_v2(project, path)


@pytest.fixture
def studio(make_window, tmp_path, monkeypatch):
    window = make_window()
    window._run_output_dir = tmp_path / "reports"
    path = tmp_path / "night.blueprint_v2.json"
    _save(path)
    assert window.load_project(path) is window.active_document
    assert window.project_path == path and not window.dirty
    power_calls = []
    monkeypatch.setattr(main_window, "set_scheduled_run_sleep_prevention", power_calls.append)
    return window, path, power_calls


def _set_plan(window, monkeypatch, *, approve_input=None, prevent_sleep=True, use_clock=False):
    confirmations = []

    def question(_self, title, text, buttons, default):
        confirmations.append((title, text, buttons, default))
        return approve_input

    def exec_dialog(dialog):
        assert not dialog.real_input.isChecked()
        assert dialog.prevent_sleep.isChecked()
        assert dialog.delay.minimum() == 1 and dialog.delay.maximum() == 1440
        if use_clock:
            dialog.local_clock.setTime(QTime(6, 2))
            assert dialog.preview.text() == "明天 2026-01-16 06:02:00"
        else:
            dialog.mode.setCurrentIndex(1)
            next(button for button in dialog.findChildren(QPushButton) if button.text() == "10 分钟").click()
            assert dialog.delay.value() == 10
        dialog.real_input.setChecked(approve_input is not None)
        dialog.prevent_sleep.setChecked(prevent_sleep)
        dialog.buttons.button(QDialogButtonBox.Ok).click()
        if approve_input == QMessageBox.Cancel:
            assert dialog.plan is None
            dialog.reject()
        return dialog.result()

    with monkeypatch.context() as interaction:
        interaction.setattr(QMessageBox, "question", question)
        interaction.setattr(dialog_module.WorkbenchScheduledRunDialog, "exec", exec_dialog)
        if use_clock:
            interaction.setattr(dialog_module, "time", lambda: datetime(2026, 1, 15, 22, 10).timestamp())
            interaction.setattr(main_window, "time", SimpleNamespace(**{
                **vars(system_time), "time": dialog_module.time,
            }))
        window._scheduled_run_action.trigger()
    if approve_input != QMessageBox.Cancel:
        assert window._scheduled_run is not None, window.status.currentMessage()
    return confirmations


def _fire(window, monkeypatch, *, overdue_s=0):
    epoch_s = window._scheduled_run.scheduled_at_epoch_s + overdue_s
    with monkeypatch.context() as clock:
        clock.setattr(main_window, "time", SimpleNamespace(**{**vars(system_time), "time": lambda: epoch_s}))
        window._scheduled_run_timer.timeout.emit()


def test_schedule_countdown_cancel_and_close_release_power(studio, monkeypatch):
    window, path, power_calls = studio
    assert not _set_plan(window, monkeypatch, use_clock=True)
    plan = window._scheduled_run
    assert plan.blueprint_path == path.resolve()
    assert plan.blueprint_sha256 == "sha256:" + sha256(path.read_bytes()).hexdigest()
    assert plan.scheduled_at_epoch_s == datetime(2026, 1, 16, 6, 2).timestamp()
    assert not plan.approved_real_input and power_calls == [True]
    assert window._scheduled_run_bar.isVisible() and window._scheduled_run_timer.isActive()
    assert "06:02" in window._scheduled_run_label.text() and "干跑" in window._scheduled_run_label.text()
    assert not window._scheduled_run_action.isEnabled()

    window._scheduled_run_cancel.click()
    assert window._scheduled_run is None and window._scheduled_run_action.isEnabled()
    assert window._scheduled_run_bar.isHidden() and not window._scheduled_run_timer.isActive()
    assert power_calls == [True, False]

    _set_plan(window, monkeypatch)
    assert window.close()
    assert window._scheduled_run is None and not window._scheduled_run_timer.isActive()
    assert power_calls == [True, False, True, False]


def test_live_approval_defaults_to_cancel_and_uses_no_global_input_toggle(studio, monkeypatch):
    window, path, power_calls = studio
    [confirmation] = _set_plan(window, monkeypatch, approve_input=QMessageBox.Cancel)
    assert confirmation[3] == QMessageBox.Cancel
    assert "夜间任务" in confirmation[1] and str(path) in confirmation[1]
    assert "一次" in confirmation[1] and "急停" in confirmation[1]
    assert window._scheduled_run is None and power_calls == []

    [confirmation] = _set_plan(window, monkeypatch, approve_input=QMessageBox.Yes, prevent_sleep=False)
    plan = window._scheduled_run
    assert plan.approved_real_input and "输入实测" in window._scheduled_run_label.text()
    assert not window.runtime_command_island.live_test_enabled()
    # Even a pending manual bandit trial does not supply the scheduled source or authorization.
    pending = window._pending_bandit_trial = (window.active_document.document_id, object())
    requests = []

    def reserve(request):
        assert window._scheduled_run is None and not window._scheduled_run_timer.isActive()
        requests.append(request)
        raise CanonicalApplicationAdmissionError("APPLICATION_RESIDENT_UNAVAILABLE")

    monkeypatch.setattr(main_window, "reserve_canonical_application_run", reserve)
    monkeypatch.setattr(main_window, "get_canonical_application_run_service", lambda: SimpleNamespace(
        application_safety_snapshot=lambda: {"active_run_ids": (), "quarantined": False},
    ))
    monkeypatch.setattr(window, "_show_run_error_without_receipt", lambda *_args: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: pytest.fail("asked again at the scheduled time"))
    _fire(window, monkeypatch)
    window._scheduled_run_timer.timeout.emit()
    request, = requests
    assert request.project_path == path.resolve() and request.expected_source_sha256 == plan.blueprint_sha256
    assert request.execution_mode == APPLICATION_MODE_LIVE_AUTO and request.operator_confirmed_real_input
    assert window._pending_bandit_trial is pending and power_calls == []
    assert not window.runtime_command_island.live_test_enabled()


@pytest.mark.parametrize(("block", "message"), [
    ("saved_edit", "磁盘蓝图已变更"),
    ("unsaved_edit", "未保存"),
    ("other_tab", "已切换"),
    ("active_run", "已有运行任务"),
    ("quarantine", "安全隔离"),
    ("overdue", "已过期"),
])
def test_due_plan_refuses_to_start_when_preconditions_change(studio, tmp_path, monkeypatch, block, message):
    window, path, power_calls = studio
    _set_plan(window, monkeypatch)
    safety = {"active_run_ids": ("active",) if block == "active_run" else (),
              "quarantined": block == "quarantine"}
    monkeypatch.setattr(main_window, "get_canonical_application_run_service", lambda: SimpleNamespace(
        application_safety_snapshot=lambda: safety,
    ))
    monkeypatch.setattr(window, "run_runtime_plan", lambda **_kwargs: pytest.fail("blocked plan launched"))
    if block == "saved_edit":
        window.project.name = "修改后保存"
        window.dirty = True
        assert window._save_document(window.active_document)
    if block == "unsaved_edit":
        window.dirty = True
    if block == "other_tab":
        other = tmp_path / "other.blueprint_v2.json"
        _save(other)
        window.load_project(other)
    _fire(window, monkeypatch, overdue_s=601 if block == "overdue" else 0)
    assert window._scheduled_run is None and not window._scheduled_run_timer.isActive()
    assert message in window.status.currentMessage() and power_calls == [True, False]


def test_schedule_requires_a_saved_clean_document(studio, monkeypatch):
    window, _path, power_calls = studio
    monkeypatch.setattr(dialog_module.WorkbenchScheduledRunDialog, "exec",
                        lambda *_args: pytest.fail("opened settings without a saved clean document"))
    window.dirty = True
    window._scheduled_run_action.trigger()
    assert "先保存" in window.status.currentMessage()
    window.dirty = False
    window.new_blank_project()
    window._scheduled_run_action.trigger()
    assert "先保存" in window.status.currentMessage() and power_calls == []


@pytest.mark.parametrize("replace_before_reserve", [False, True])
def test_due_plan_reserves_once_and_the_canonical_compiler_rechecks_its_hash(
    studio, app, tmp_path, monkeypatch, replace_before_reserve,
):
    window, path, power_calls = studio
    owner = _owner(tmp_path)
    tickets, outcomes = [], []

    def reserve(request):
        assert window._scheduled_run is None and power_calls == [True, False]
        assert request.execution_mode == APPLICATION_MODE_DRY_RUN and not request.operator_confirmed_real_input
        if replace_before_reserve:
            _save(path, "更换了磁盘内容")
        ticket = owner.reserve(request)
        tickets.append(ticket)
        return ticket

    def execute(ticket, **kwargs):
        outcome = owner.execute(ticket, **kwargs)
        outcomes.append(outcome)
        return outcome

    monkeypatch.setattr(main_window, "get_canonical_application_run_service", lambda: owner)
    monkeypatch.setattr(main_window, "reserve_canonical_application_run", reserve)
    monkeypatch.setattr(runtime_worker, "execute_canonical_application_run", execute)
    monkeypatch.setattr(window.runtime_command_island, "live_test_enabled", lambda: True)
    try:
        _set_plan(window, monkeypatch)
        plan = window._scheduled_run
        _fire(window, monkeypatch, overdue_s=600)
        window._scheduled_run_timer.timeout.emit()
        _wait(app, lambda: window._runtime_worker_thread is None)
        ticket, = tickets
        outcome, = outcomes
        assert ticket.request.expected_source_sha256 == plan.blueprint_sha256
        assert ticket.request.project_path == path.resolve() and ticket.request.source_surface == "qt_main_product_run"
        assert not list(path.parent.glob(".*.canonical_run_*.blueprint_v2.json"))
        assert window._scheduled_run_bar.isHidden() and not window._scheduled_run_timer.isActive()
        if replace_before_reserve:
            assert not outcome.receipt.runner_started
            assert "CANONICAL_COMPILE_SOURCE_HASH_MISMATCH" in outcome.receipt.error
        else:
            assert outcome.receipt.ok and outcome.receipt.runner_started
            assert outcome.receipt.standard_compiler and outcome.receipt.unique_runner and not outcome.second_runner
            assert outcome.receipt.source_blueprint_sha256 == plan.blueprint_sha256
            assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        window._scheduled_run_timer.timeout.emit()
        assert len(tickets) == 1 and not owner.active_run_ids()
    finally:
        owner.close_task_journal()


def test_schedule_blocks_and_offers_recovery_when_already_quarantined(studio, monkeypatch):
    window, _path, power_calls = studio
    state = {"quarantined": True}
    warnings = []
    recovery_calls = []

    monkeypatch.setattr(main_window, "get_canonical_application_run_service", lambda: SimpleNamespace(
        application_safety_snapshot=lambda: {"active_run_ids": (), "quarantined": state["quarantined"]},
    ))
    monkeypatch.setattr(QMessageBox, "warning", lambda _self, title, text, *_a: (warnings.append((title, text)), QMessageBox.Cancel)[1])
    monkeypatch.setattr(window, "open_safety_recovery_dialog", lambda: recovery_calls.append("opened"))
    monkeypatch.setattr(dialog_module.WorkbenchScheduledRunDialog, "exec",
                        lambda *_args: pytest.fail("opened schedule dialog while quarantined"))

    window._scheduled_run_action.trigger()
    assert len(warnings) == 1 and "安全隔离" in warnings[0][1]
    assert recovery_calls == []
    assert window._scheduled_run is None and power_calls == []
    assert "安全隔离" in window.status.currentMessage()


def test_schedule_proceeds_after_inline_safety_recovery_clears_quarantine(studio, monkeypatch):
    window, _path, power_calls = studio
    state = {"quarantined": True}
    recovery_calls = []

    def recover():
        recovery_calls.append("recovered")
        state["quarantined"] = False

    monkeypatch.setattr(main_window, "get_canonical_application_run_service", lambda: SimpleNamespace(
        application_safety_snapshot=lambda: {"active_run_ids": (), "quarantined": state["quarantined"]},
    ))
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args: QMessageBox.Yes)
    monkeypatch.setattr(window, "open_safety_recovery_dialog", recover)

    _set_plan(window, monkeypatch)
    assert recovery_calls == ["recovered"]
    assert window._scheduled_run is not None and power_calls == [True]
