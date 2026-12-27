from __future__ import annotations

import logging
from pathlib import Path

import pytest

from automation_studio.koyori_project_home import (
    KoyoriProjectHomeError,
    KoyoriProjectHomeStore,
)


def _files(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*") if path.is_file()
    }


@pytest.mark.parametrize("exists", (False, True))
def test_new_project_preflight_is_read_only(tmp_path, exists):
    store = KoyoriProjectHomeStore(tmp_path / "state")
    root = tmp_path / "new-project"
    if exists:
        root.mkdir()

    assert store.validate_new_project_root(root) == root.resolve()
    assert root.exists() is exists
    assert _files(root) == {}
    assert not store.state_dir.exists()


@pytest.mark.parametrize("interaction", (
    "assets", "existing-project", "late-file", "cancel-directory", "cancel-name",
    "create", "preflight-error", "create-error", "unknown-home-error",
))
def test_home_new_project_button_preserves_files_and_explains_rejection(
    tmp_path, monkeypatch, caplog, interaction,
):
    from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (
        QApplication, QFileDialog, QInputDialog, QMessageBox, QSystemTrayIcon,
    )
    from automation_studio import koyori_desktop_shell as shell
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.ui_qt.global_hotkeys import GlobalRuntimeHotkeyManager

    app = QApplication.instance() or QApplication([])
    previous = (
        app.applicationName(), app.applicationVersion(),
        app.quitOnLastWindowClosed(), app.styleSheet(),
    )
    old_trays = set(app.findChildren(QSystemTrayIcon))
    state_dir = tmp_path / "shell-state"
    home = KoyoriProjectHomeStore(state_dir)
    active = home.create_project(tmp_path / "active", display_name="Current project")
    active_files = _files(Path(active.project_root))
    chosen = tmp_path / "chosen"
    chosen.mkdir()
    if interaction == "assets":
        (chosen / "keep.txt").write_bytes(b"user material")
        (chosen / "nested").mkdir()
        (chosen / "nested" / ".keep").write_bytes(b"hidden material")
    elif interaction == "existing-project":
        KoyoriProjectHomeStore(tmp_path / "other-home").create_project(
            chosen, display_name="Existing project",
        )
    expected_files = _files(chosen)
    warnings, names, creates, requests, windows = [], [], [], [], []
    original_create = KoyoriProjectHomeStore.create_project

    def forbidden_request(*args, **kwargs):
        requests.append((args, kwargs))
        raise AssertionError("Home creation must not contact Resident")

    monkeypatch.setattr(KoyoriDesktopShellController, "_request_result", forbidden_request)
    monkeypatch.setattr(GlobalRuntimeHotkeyManager, "register", lambda self: {})
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(QTimer, "singleShot", lambda *args: None)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args, **kwargs:
                        "" if interaction == "cancel-directory" else str(chosen))
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, message:
                        warnings.append((title, message)))

    def name_dialog(*args):
        names.append(args)
        if interaction == "late-file":
            (chosen / "arrived.txt").write_bytes(b"arrived while naming")
            expected_files.update(_files(chosen))
        return "New project", interaction != "cancel-name"

    monkeypatch.setattr(QInputDialog, "getText", name_dialog)

    def create(store, *args, **kwargs):
        creates.append(args)
        if interaction == "create-error":
            raise OSError("controlled creation failure")
        if interaction == "unknown-home-error":
            raise KoyoriProjectHomeError("KOYORI_PROJECT_HOME_UNEXPECTED_TEST_FAILURE")
        return original_create(store, *args, **kwargs)

    monkeypatch.setattr(KoyoriProjectHomeStore, "create_project", create)

    def application_exec(self):
        window = next(widget for widget in app.topLevelWidgets()
                      if type(widget).__name__ == "ShellWindow" and widget.isVisible())
        windows.append(window)
        for timer in window.findChildren(QTimer):
            timer.stop()
        if interaction == "preflight-error":
            def fail_preflight(*args):
                raise PermissionError("controlled preflight failure")
            monkeypatch.setattr(KoyoriProjectHomeStore, "validate_new_project_root", fail_preflight)
        before = home.path.read_bytes()
        window.home_scroll.ensureWidgetVisible(window.project_home_new_button)
        QTest.mouseClick(window.project_home_new_button, Qt.MouseButton.LeftButton)

        assert requests == []
        assert _files(Path(active.project_root)) == active_files
        if interaction == "create":
            assert warnings == [] and len(names) == len(creates) == 1
            created = home.inspect_project(chosen)
            assert created.display_name == "New project"
            assert created.asset_count == created.context_selection_count == 0
            assert home.load().active_project_id == created.project_id
            assert window._active_home_project.project_id == created.project_id
            assert "New project" in window.project_home_active.text()
            return 0

        assert home.path.read_bytes() == before
        assert home.load().active_project_id == active.project_id
        assert window._active_home_project.project_id == active.project_id
        assert _files(chosen) == expected_files
        early = interaction in ("assets", "existing-project", "cancel-directory", "preflight-error")
        assert len(names) == (0 if early else 1)
        assert len(creates) == (0 if early or interaction == "cancel-name" else 1)
        if interaction in ("cancel-directory", "cancel-name"):
            assert warnings == []
        else:
            assert len(warnings) == 1
            title, message = warnings[0]
            assert all(token not in title + message for token in (
                "KoyoriProjectHomeError", "KOYORI_", "Traceback", "PermissionError", "OSError",
            ))
            if interaction in ("assets", "existing-project", "late-file"):
                assert title == "目录已有文件"
                assert all(text in message for text in (
                    "新建项目需要空文件夹", "请选择或创建", "打开项目…", "导入现有项目…", "普通素材文件夹",
                ))
            else:
                assert title == "新建项目未完成"
                assert "运行错误诊断" in message
                assert any(record.name == shell.__name__ and record.exc_info
                           for record in caplog.records)
        return 0

    monkeypatch.setattr(QApplication, "exec", application_exec)
    args = shell.build_parser().parse_args([
        "--project-root", str(tmp_path), "--state-dir", str(state_dir),
        "--no-autostart-resident",
    ])
    try:
        with caplog.at_level(logging.ERROR, logger=shell.__name__):
            assert shell.run_desktop_shell(args) == 0
    finally:
        for window in windows:
            window._status_refresh_lifetime.close()
            window.request_real_close()
            window.deleteLater()
        for tray in app.findChildren(QSystemTrayIcon):
            if tray not in old_trays:
                tray.hide()
                tray.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
        app.setApplicationName(previous[0])
        app.setApplicationVersion(previous[1])
        app.setQuitOnLastWindowClosed(previous[2])
        app.setStyleSheet(previous[3])
