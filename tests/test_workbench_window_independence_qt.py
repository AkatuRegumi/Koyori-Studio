from __future__ import annotations
import sys

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMenu, QMessageBox, QPushButton, QSystemTrayIcon, QVBoxLayout, QWidget
from shiboken6 import isValid

from automation_studio.ui_qt.workbench_windows import activate_window, existing_workbench, show_workbench, workbench_windows


@pytest.fixture
def windows():
    app = QApplication.instance() or QApplication([])
    old = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)
    home = QWidget()
    home.setWindowTitle("Isolated Koyori Home — UX test")
    home.resize(400, 260)
    home.show()
    yield app, home
    if isValid(home):
        workbench_windows(home).close_all()
        home.close()
        home.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    app.setQuitOnLastWindowClosed(old)


def _dialog(home, key):
    dialog = QDialog(home)
    dialog.setWindowTitle("Isolated workbench " + key)
    QVBoxLayout(dialog).addWidget(QLabel(key, dialog))
    dialog.resize(420, 280)
    timer = QTimer(dialog)
    timer.start(1000)
    return show_workbench(home, key, dialog), timer


def test_modeless_lifetime_navigation_reuse_and_timer_cleanup(windows):
    app, home = windows
    first, timer = _dialog(home, "one")
    second, second_timer = _dialog(home, "two")
    registry = workbench_windows(home)
    assert first.parentWidget() is second.parentWidget() is None
    assert not first.isModal() and first.windowType() == Qt.Window
    assert set(registry.live()) == {first, second}
    assert existing_workbench(home, "one") is first
    other_home = QWidget()
    assert existing_workbench(other_home, "one") is None
    menu = QMenu()
    registry.populate_menu(menu)
    assert [a.text() for a in menu.actions()] == ["Home", first.windowTitle(), second.windowTitle()]
    first.hide()  # even hidden draft windows remain tracked
    assert first in registry.live()
    assert existing_workbench(home, "one") is first and first.isVisible()
    assert first.close()
    assert not timer.isActive()
    assert second.isVisible() and second_timer.isActive()
    assert first not in registry.live()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(first)
    assert second.close()
    other_home.deleteLater()


def test_close_guard_blocks_exit_without_force_and_keeps_project_window(windows):
    app, home = windows
    class Draft(QDialog):
        allow = False
        def closeEvent(self, event):
            event.accept() if self.allow else event.ignore()
    draft = Draft(home)
    QVBoxLayout(draft)
    show_workbench(home, "draft", draft)
    assert not workbench_windows(home).close_all()
    assert draft in workbench_windows(home).live() and draft.isVisible()
    draft.allow = True
    assert workbench_windows(home).close_all()
    assert workbench_windows(home).live() == ()


def test_restore_offscreen_preserves_maximized_state(windows):
    app, home = windows
    dialog, _ = _dialog(home, "screen")
    dialog.move(-50000, -50000)
    activate_window(dialog)
    app.processEvents()
    assert any(dialog.frameGeometry().intersects(s.availableGeometry()) for s in app.screens())
    dialog.showMaximized()
    app.processEvents()
    assert existing_workbench(home, "screen") is dialog and dialog.isMaximized()


def test_owner_destroy_closes_detached_windows(windows):
    app, home = windows
    dialog, timer = _dialog(home, "lifetime")
    home.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    assert not isValid(dialog)


def test_training_center_reuses_owned_instance_and_independent_project_context(tmp_path, monkeypatch, windows):
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.training_models_product_surface import open_training_models_control_center
    app, home = windows
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "resident")
    monkeypatch.setattr(controller, "_request_result", lambda *a, **kw: pytest.fail("No Resident requests"))
    dialog = open_training_models_control_center(home, controller)
    for timer in dialog.findChildren(QTimer): timer.stop()
    again = open_training_models_control_center(home, controller, initial_guide_step="training_dataset")
    assert again is dialog
    assert dialog.parentWidget() is None and not dialog.isModal()
    assert dialog.findChild(QPushButton, "WorkbenchReturnHome") is not None
    assert len(workbench_windows(home).live()) == 1
    # Ordinary close releases the single-instance slot; reopen creates a new UI.
    dialog.close()
    replacement = open_training_models_control_center(home, controller)
    assert replacement is not dialog


def test_real_shell_keeps_project_guard_and_modeless_learning_center(tmp_path, monkeypatch):
    from automation_studio import koyori_desktop_shell as shell
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.ui_qt.global_hotkeys import GlobalRuntimeHotkeyManager
    app = QApplication.instance() or QApplication([])
    previous = app.applicationName(), app.applicationVersion(), app.quitOnLastWindowClosed(), app.styleSheet()
    trays_before = set(app.findChildren(QSystemTrayIcon))
    windows = []
    warnings = []
    calls = []
    monkeypatch.setattr(GlobalRuntimeHotkeyManager, "register", lambda self: {})
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(QTimer, "singleShot", lambda *a: None)
    monkeypatch.setattr(KoyoriDesktopShellController, "_request_result", lambda self, *a, **kw: calls.append(a) or {})
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a))

    def application_exec(self):
        home = next(w for w in app.topLevelWidgets() if type(w).__name__ == "ShellWindow" and w.isVisible())
        windows.append(home)
        for timer in home.findChildren(QTimer): timer.stop()
        home.open_training_models_control_center()
        training = home._training_models_control_center_dialog
        for timer in training.findChildren(QTimer): timer.stop()
        home.open_training_models_control_center()
        assert home._training_models_control_center_dialog is training
        training.hide()
        assert not home._allow_home_project_change()
        assert warnings and "保存并关闭" in str(warnings[-1])
        activate_window(training)
        # A native modal loop here would block the test; the actual LCC is modeless.
        home.open_learning_control_center()
        learning = home._learning_control_center_dialog
        assert not learning.isModal() and learning.parentWidget() is None
        home.open_learning_control_center()
        assert home._learning_control_center_dialog is learning
        assert set(workbench_windows(home).live()) == {training, learning}
        home.hide()
        assert training.isVisible() and learning.isVisible()
        QTest.mouseClick(training.findChild(QPushButton, "WorkbenchReturnHome"), Qt.LeftButton)
        assert home.isVisible()
        assert learning.close() and training.isVisible()
        # Exit cancellation respects a workbench's own draft guard.
        class Guarded(QDialog):
            allow = False
            def closeEvent(self, event):
                event.accept() if self.allow else event.ignore()
        guarded = Guarded(home)
        QVBoxLayout(guarded)
        show_workbench(home, "draft", guarded)
        assert home.request_real_close() is False
        assert not home._allow_close
        guarded.allow = True
        assert home.request_real_close()
        assert workbench_windows(home).live() == ()
        return 0
    monkeypatch.setattr(QApplication, "exec", application_exec)
    args = shell.build_parser().parse_args(["--project-root", str(tmp_path), "--state-dir", str(tmp_path / "resident"), "--no-autostart-resident"])
    try:
        assert shell.run_desktop_shell(args) == 0
        # Read-only initial LCC status requests are allowed; mutations/input are not.
        assert all(not any(token in str(c) for token in ("dispatch_input", "submit_saved_blueprint")) for c in calls)
    finally:
        for window in windows:
            workbench_windows(window).close_all()
            window._status_refresh_lifetime.close()
            window.request_real_close()
            window.deleteLater()
        for tray in app.findChildren(QSystemTrayIcon):
            if tray not in trays_before: tray.hide(); tray.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
        app.setApplicationName(previous[0]); app.setApplicationVersion(previous[1])
        app.setQuitOnLastWindowClosed(previous[2]); app.setStyleSheet(previous[3])


@pytest.mark.skipif(sys.platform != "win32", reason="Native Windows HWND qualification")
def test_native_windows_owner_minimize_restore_and_task_switch_eligibility(windows, tmp_path):
    import ctypes
    from ctypes import wintypes
    import json
    app, home = windows
    if app.platformName() != "windows": pytest.skip("Run separately with QT_QPA_PLATFORM=windows")
    user32 = ctypes.windll.user32
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = wintypes.LONG
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.training_models_product_surface import open_training_models_control_center
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "resident")
    controller._request_result = lambda *a, **kw: pytest.fail("No Resident requests")
    first = open_training_models_control_center(home, controller)
    for timer in first.findChildren(QTimer): timer.stop()
    second, _ = _dialog(home, "native two")
    QTest.qWait(100)
    facts = []
    for dialog in (home, first, second):
        hwnd = int(dialog.winId())
        owner = int(user32.GetWindow(hwnd, 4) or 0)
        style = int(user32.GetWindowLongW(hwnd, -16))
        ex_style = int(user32.GetWindowLongW(hwnd, -20))
        facts.append(dict(title=dialog.windowTitle(), owner=owner, style=style, ex_style=ex_style))
        assert owner == 0
        assert not style & 0x40000000  # WS_CHILD
        assert not ex_style & (0x80 | 0x8)  # WS_EX_TOOLWINDOW / TOPMOST
    home.showMinimized()
    QTest.qWait(100)
    assert user32.IsIconic(int(home.winId()))
    assert not user32.IsIconic(int(first.winId())) and user32.IsWindowVisible(int(first.winId()))
    assert not user32.IsIconic(int(second.winId())) and user32.IsWindowVisible(int(second.winId()))
    first.showMinimized()
    activate_window(home)
    QTest.qWait(100)
    assert not home.isMinimized() and first.isMinimized() and not second.isMinimized()
    assert existing_workbench(home, "training_models") is first
    QTest.qWait(100)
    assert not first.isMinimized()
    first.close()
    assert second.isVisible() and home.isVisible()
    (tmp_path / "native-window-facts.json").write_text(json.dumps(facts, indent=2), encoding="utf-8")


def test_practice_observers_are_explicit_stepwise_only(tmp_path, monkeypatch, windows):
    import json
    from PySide6.QtWidgets import QCheckBox, QListWidget, QPlainTextEdit
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.practice_control_center import open_practice_control_center
    from tests.test_semantic_observation_product_binding import PANEL_OBSERVATION

    _, home = windows
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "resident")
    calls, errors = [], []
    monkeypatch.setattr(controller, "_request_result", lambda *a, **kw: calls.append(a) or {})
    monkeypatch.setattr(controller, "environment_snapshot", lambda: {
        "source_blueprint_path": str(PANEL_OBSERVATION), "observation_layer_paths": []})
    monkeypatch.setattr(controller, "practice_permission_profiles", lambda: [
        dict(profile_id="pp.test", profile_revision=1, content_hash="sha256:" + "a"*64,
             capability_ids=["cap.f"])])
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[-1]))
    dialog = open_practice_control_center(home, controller)
    initial = list(calls)
    buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
    buttons["载入选中配置"].click()
    stepwise = next(box for box in dialog.findChildren(QCheckBox) if "单目标" in box.text())
    picker = dialog.findChild(QListWidget, "practice_observers")
    assert picker.isHidden()
    stepwise.setChecked(True)
    buttons["读取当前观察器"].click()
    assert not errors and not picker.isHidden(), errors
    assert picker.item(0).text() == "hd_graduation_panel_open_blue"
    assert picker.item(0).checkState() == Qt.Unchecked
    for label in dialog.findChildren(QLabel):
        if label.text() in ("场景状态路径", "目标意图"):
            label.buddy().setText("ui.test.active")
    output = next(box for box in dialog.findChildren(QPlainTextEdit)
                  if "PracticeSessionRequest" in box.placeholderText())
    build = buttons["生成练习会话 JSON"]
    build.click()
    assert not errors, errors
    assert "observer_ids" not in json.loads(output.toPlainText())
    picker.item(0).setCheckState(Qt.Checked)
    build.click()
    assert not errors, errors
    assert json.loads(output.toPlainText())["observer_ids"] == [picker.item(0).text()]
    stepwise.setChecked(False)
    build.click()
    assert "observer_ids" not in json.loads(output.toPlainText())
    assert calls == initial


def test_practice_center_reuses_window_without_starting_work(tmp_path, monkeypatch, windows):
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.practice_control_center import open_practice_control_center
    app, home = windows
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "resident")
    calls = []
    monkeypatch.setattr(controller, "_request_result", lambda *a, **kw: calls.append(a) or {})
    monkeypatch.setattr(QTimer, "singleShot", lambda *a: None)
    first = open_practice_control_center(home, controller)
    count = len(calls)
    again = open_practice_control_center(home, controller)
    assert again is first and len(calls) == count
    assert first.parentWidget() is None and not first.isModal()


# The real Gameplay fixture disables only the existing live subscription and
# uses isolated Projects A/B; opening/reusing a window must not start Capture.
from test_gameplay_project_authoring_owner import gameplay_window


def test_gameplay_center_reuses_existing_owner_and_cleans_ui(gameplay_window, windows):
    from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench
    app, home = windows
    env = gameplay_window
    first = open_gameplay_trial_workbench(home, env.controller)
    for timer in first.findChildren(QTimer): timer.stop()
    requests = tuple(env.requests)
    again = open_gameplay_trial_workbench(home, env.controller)
    assert again is first and tuple(env.requests) == requests
    assert first.parentWidget() is None and not first.isModal()
    assert first.close()
    assert home.isVisible() and env.dialog.isVisible()
    assert not first._v490_poll_timer.isActive()
