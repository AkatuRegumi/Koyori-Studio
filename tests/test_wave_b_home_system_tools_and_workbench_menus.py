from pathlib import Path
from threading import Event
from types import SimpleNamespace

from PySide6.QtCore import QTimer
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QPlainTextEdit, QPushButton, QSystemTrayIcon, QWidget

from automation_studio import koyori_desktop_shell
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.run_storage_settings import load_run_storage_settings
from automation_studio.services import environment_check
from automation_studio.ui_qt import computer_use_app
from automation_studio.ui_qt.dialogs import computer_use_dialog, mcp_registry_dialog, run_storage_dialog
from automation_studio.ui_qt.global_hotkeys import GlobalRuntimeHotkeyManager
from automation_studio.ui_qt.main_window import ModularShellWindow
from automation_studio.ui_qt.widgets import safety_recovery_dialog
from tests.test_b2_computer_use_workbench_ui import wait_until
from tests.test_blueprint_debug_navigation import app, isolated, shell


REGRESSION_META = {
    "tiers": ("focused",), "area": "desktop_shell", "serial": True, "parallel_safe": False,
    "writes": ("tmp_path",), "source_chain": True,
}


def test_studio_menus_keep_action_ids_and_handlers(request, monkeypatch):
    methods = {
        "open_l2_replay": "open_l2_replay_dialog",
        "open_scheduled_run": "open_scheduled_run_dialog",
        "open_computer_use": "open_computer_use_dialog",
        "open_run_storage": "open_run_storage_dialog",
        "open_mcp_registry": "open_mcp_registry_dialog",
        "open_task_workspace": "edit_task_workspace_dialog",
        "open_task_spatial_workspace": "toggle_task_spatial_workspace",
        "nlba_author_blueprint": "author_blueprint_natural_language",
        "prepare_navigation_trials": "prepare_navigation_trials",
    }
    triggered = []
    for name, method in methods.items():
        monkeypatch.setattr(ModularShellWindow, method, lambda _self, *, action_name=name: triggered.append(action_name))

    window = request.getfixturevalue("shell")
    menus = {action.text(): action.menu() for action in window.menuBar().actions()}
    run_actions = [action for action in menus["运行"].actions() if not action.isSeparator()]
    resource_actions = [action for action in menus["资源"].actions() if not action.isSeparator()]
    assert [action.text() for action in run_actions] == [
        "识别运行（真实截图识别）", "录像回放验证 (L2)…", "运行配置与预算…", "计划定时运行…", "模型运行准入 (RM1)…",
        "调试面板", "打开独立运行监视器", "显示截图浮窗",
        "窗口绑定", "后台 Worker 与热键", "全局工具与计划 (Home)",
    ]
    assert [action.text() for action in resource_actions] == [
        "显示资源面板", "组合资源检查 / 整理…", "资源审计当前蓝图", "装配场景感知...", "挂接场景配置...",
        "Bundle 与高级诊断", "全局工具 (Home)",
    ]
    assert all(action.menu() is not None for action in (*run_actions[8:], *resource_actions[5:]))
    assert [action.text() for action in run_actions[8].menu().actions()] == [
        "绑定窗口", "绑定窗口（显示全部）", "重新解析绑定窗口", "显示窗口绑定状态", "解绑窗口", "截图测试...",
    ]
    assert [action.objectName() for action in run_actions[-1].menu().actions()[:2]] == [
        "open_computer_use", "open_run_storage",
    ]
    assert resource_actions[-1].menu().actions()[0].objectName() == "open_mcp_registry"
    for name in methods:
        action = window.findChild(QAction, name)
        assert action is not None
        action.trigger()
    assert triggered == list(methods)


def test_run_storage_saves_and_releases_journal_writer_from_plain_parent(app, isolated, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("AUTOMATION_STUDIO_RUN_STORAGE_SETTINGS_PATH", str(tmp_path / "local" / "run_storage_settings.json"))
    parent = QWidget()
    application = CanonicalApplicationRunService(journal_path=tmp_path / "journal.json")
    monkeypatch.setattr(run_storage_dialog, "get_canonical_application_run_service", lambda: application)
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    dialog = run_storage_dialog.RunStorageDialog(parent)
    dialog.show()
    try:
        output = tmp_path / "output"
        dialog.root.setText(str(output))
        dialog.apply_button.click()
        assert load_run_storage_settings().runs_root == str(output)
        assert "已保存" in dialog.status.text()

        for _ in range(2):
            dialog.compact_button.click()
            wait_until(lambda: dialog._job is None)
            assert "节省" in dialog.status.text()
            assert application._task_journal_writer is None
    finally:
        dialog.close()
        parent.close()
        application.close_task_journal()


def test_home_system_card_opens_tools_and_checks_environment_asynchronously(app, isolated, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(GlobalRuntimeHotkeyManager, "register", lambda _self: {})
    monkeypatch.setattr(QTimer, "singleShot", lambda *_args: None)
    opened = []
    running, release = Event(), Event()
    homes = []
    trays_before = set(app.findChildren(QSystemTrayIcon))
    app_before = (app.applicationName(), app.applicationVersion(), app.quitOnLastWindowClosed(),
                  app.styleSheet(), app.palette())

    def reading():
        running.set()
        assert release.wait(4)
        return SimpleNamespace(to_text=lambda: "环境检测 · 测试报告")

    monkeypatch.setattr(environment_check, "run_environment_check", reading)
    monkeypatch.setattr(mcp_registry_dialog.McpRegistryDialog, "exec", lambda dialog: opened.append(("mcp", dialog.parent())))
    monkeypatch.setattr(run_storage_dialog.RunStorageDialog, "exec", lambda dialog: opened.append(("storage", dialog.parent())))
    monkeypatch.setattr(KoyoriDesktopShellController, "_launch_module", lambda _self, module: opened.append((module, None)))

    def event_loop(_app):
        home = next(widget for widget in app.topLevelWidgets()
                    if type(widget).__name__ == "ShellWindow" and widget.isVisible())
        homes.append(home)
        card = home.findChild(QWidget, "KoyoriHomeSystemToolsCard")
        assert not card.isVisible()
        home.home_nav_buttons["system"].click()
        assert card.isVisible()
        buttons = [card.findChild(QPushButton, f"KoyoriHome{name}Button")
                   for name in ("McpRegistry", "RunStorage", "EnvCheck", "ComputerUse")]
        for button in buttons:
            assert button.isVisible() and button.property("variant") == "feature"
            button.click()
        assert opened == [("mcp", home), ("storage", home), ("automation_studio.ui_qt.computer_use_app", None)]
        wait_until(running.is_set)
        assert home.findChild(QDialog, "KoyoriHomeEnvironmentReport") is None
        release.set()
        wait_until(lambda: home.findChild(QDialog, "KoyoriHomeEnvironmentReport") is not None)
        report = home.findChild(QDialog, "KoyoriHomeEnvironmentReport")
        text = report.findChild(QPlainTextEdit)
        assert report.isVisible() and text.isReadOnly()
        assert text.toPlainText() == "环境检测 · 测试报告"
        next(button for button in report.findChildren(QPushButton) if button.text() == "复制报告").click()
        assert app.clipboard().text() == text.toPlainText()
        report.close()
        assert home.request_real_close()
        return 0

    monkeypatch.setattr(QApplication, "exec", event_loop)
    args = koyori_desktop_shell.build_parser().parse_args(
        ["--project-root", str(tmp_path), "--state-dir", str(tmp_path / "resident"), "--no-autostart-resident"],
    )
    try:
        assert koyori_desktop_shell.run_desktop_shell(args) == 0
        assert not homes[0]._environment_reader.request(reading)
    finally:
        release.set()
        for home in homes:
            home.companion_host.close()
            home._status_refresh_lifetime.close()
            home.deleteLater()
        for tray in set(app.findChildren(QSystemTrayIcon)) - trays_before:
            tray.hide()
            tray.deleteLater()
        app.processEvents()
        name, version, quit_on_close, styles, palette = app_before
        app.setApplicationName(name)
        app.setApplicationVersion(version)
        app.setQuitOnLastWindowClosed(quit_on_close)
        app.setStyleSheet(styles)
        app.setPalette(palette)


def test_standalone_computer_use_evidence_approval_recovery_and_export(app, isolated, tmp_path, monkeypatch):
    application = CanonicalApplicationRunService()
    monkeypatch.setattr(computer_use_dialog.ComputerUseDialog, "refresh_targets", lambda _self: None)
    monkeypatch.setattr(computer_use_app, "get_canonical_application_run_service", lambda: application)
    dialog = computer_use_app.create_computer_use_dialog()
    calls = []
    path = tmp_path / "export.blueprint_v2.json"
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: calls.append(Path(url.toLocalFile())) or True)
    approval_hwnd = int(dialog.winId())
    monkeypatch.setattr(dialog.windows, "foreground_window", lambda: SimpleNamespace(hwnd=approval_hwnd))
    monkeypatch.setattr(dialog, "advance", lambda callback: callback())
    monkeypatch.setattr(dialog, "render_session", lambda: None)
    monkeypatch.setattr(safety_recovery_dialog.OperatorSafetyRecoveryDialog, "exec",
                        lambda recovery: calls.append(recovery.parent()))
    monkeypatch.setattr(KoyoriDesktopShellController, "launch_blueprint_studio",
                        lambda _self, selected: calls.append(selected))
    try:
        dialog.loop = SimpleNamespace(
            output_dir=tmp_path, pending=SimpleNamespace(digest="digest"),
            confirm=lambda digest, **kwargs: calls.append((digest, kwargs["approval_window_hwnd"])),
            export_verified_blueprint=lambda: path,
        )
        assert dialog.parentWidget() is None and dialog.application is application
        dialog._open_evidence_directory()
        dialog.approve_once()
        dialog._open_standalone_safety_recovery()
        dialog.export_blueprint()
        assert calls == [tmp_path, ("digest", approval_hwnd), dialog, path]
        assert dialog.result() == QDialog.DialogCode.Accepted
    finally:
        dialog.loop = None
        dialog.close()
