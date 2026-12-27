from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import shutil

import pytest

from automation_studio.koyori_project_home import KoyoriProjectHomeError, KoyoriProjectHomeStore
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController


def _files(*roots):
    return {str(p): p.read_bytes() for root in roots for p in Path(root).rglob("*") if p.is_file()}


@pytest.fixture
def projects(tmp_path):
    ticks = iter(range(1000, 2000))
    home = KoyoriProjectHomeStore(tmp_path / "home", now_ms=lambda: next(ticks))
    a = home.create_project(tmp_path / "A", display_name="Project A")
    b = home.create_project(tmp_path / "B", display_name="Project B")
    # B owns a real, distinct Project Context selection.
    from automation_studio.training_dataset_project import AnnotationProjectStore
    from automation_studio.koyori_project_asset_adoption import adopt_annotation_project
    dataset = Path(b.project_root) / "dataset"
    AnnotationProjectStore(dataset).create(project_id="annotation_project.home_b", display_name="B dataset", classes=("target",))
    adopt_annotation_project(b.manifest_path, dataset)
    home.open_project(a.manifest_path)
    return home, a, b


@pytest.mark.parametrize("active", (False, True))
def test_remove_exact_recent_hint_preserves_project_files_and_can_reopen(projects, active):
    home, a, b = projects
    target = a if active else b
    before = _files(a.project_root, b.project_root)
    state = home.load()
    if active:
        with pytest.raises(KoyoriProjectHomeError, match="ACTIVE_PROJECT_CLOSE_REQUIRED"):
            home.remove_recent_project(target.project_id, expected_revision=state.home_revision,
                                       expected_manifest_path=target.manifest_path)
        assert home.load() == state
    removed = home.remove_recent_project(target.project_id, expected_revision=state.home_revision,
                                         expected_manifest_path=target.manifest_path, close_active_project=active)
    assert removed.home_revision == state.home_revision + 1
    assert removed.active_project_id == ("" if active else a.project_id)
    assert {e.project_id for e in removed.entries} == ({a.project_id, b.project_id} - {target.project_id})
    assert _files(a.project_root, b.project_root) == before
    assert KoyoriProjectHomeStore(home.state_dir).load() == removed
    with pytest.raises(KoyoriProjectHomeError, match="REVISION_CONFLICT"):
        home.remove_recent_project(target.project_id, expected_revision=state.home_revision,
                                   expected_manifest_path=target.manifest_path, close_active_project=True)
    assert home.load() == removed
    reopened = home.register_existing_project(target.project_root)
    assert reopened.project_id == target.project_id
    assert KoyoriProjectHomeStore(home.state_dir).load().active_project_id == target.project_id
    assert _files(a.project_root, b.project_root) == before


@pytest.mark.parametrize("operation", ("stale-remove", "wrong-locator", "unknown-id", "stale-open", "wrong-open-id"))
def test_recent_mutations_reject_stale_revision_or_foreign_identity(projects, operation):
    home, a, b = projects
    state = home.load()
    before = home.path.read_bytes(), _files(a.project_root, b.project_root)
    with pytest.raises(KoyoriProjectHomeError):
        if operation.endswith("open") or operation == "wrong-open-id":
            home.open_project(b.manifest_path, expected_revision=state.home_revision - 1 if operation == "stale-open" else state.home_revision,
                              expected_project_id=a.project_id if operation == "wrong-open-id" else b.project_id)
        else:
            home.remove_recent_project(
                "kproj_" + "0" * 32 if operation == "unknown-id" else b.project_id,
                expected_revision=state.home_revision - 1 if operation == "stale-remove" else state.home_revision,
                expected_manifest_path=a.manifest_path if operation in {"unknown-id", "wrong-locator"} else b.manifest_path,
            )
    assert (home.path.read_bytes(), _files(a.project_root, b.project_root)) == before


@pytest.mark.parametrize("condition", ("idle", "run", "thread", "reservation", "quarantine", "missing", "unreachable", "learning", "editor"))
def test_project_switch_guard_reads_canonical_lifecycle_and_fails_closed(tmp_path, monkeypatch, condition):
    from automation_studio.resident_local_control import CONTROL_HEALTH
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "state")
    offline = controller.status()
    monkeypatch.setattr(controller, "status", lambda: replace(
        offline, connected=condition != "unreachable", process_state="UNREACHABLE" if condition == "unreachable" else "RUNNING",
        learning_state="ACTIVE" if condition == "learning" else "IDLE",
    ))
    safety = {"active_run_count": 1 if condition == "reservation" else 0, "active_run_ids": [],
              "quarantined": condition == "quarantine", "state": "SAFE"}
    host = {"state": "IDLE", "active_run_id": "run.one" if condition == "run" else "",
            "run_thread_alive": condition == "thread", "canonical_safety": safety}
    requests = []
    def request(operation, *args, **kwargs):
        requests.append(operation)
        return {} if condition == "missing" else {"host": host}
    monkeypatch.setattr(controller, "_request_result", request)
    if condition == "editor":
        controller._project_surface_processes.append(SimpleNamespace(poll=lambda: None))
    assert bool(controller.project_change_block_reason()) == (condition != "idle")
    assert set(requests) <= {CONTROL_HEALTH}


@pytest.mark.parametrize("interaction", (
    "select", "programmatic", "busy", "draft", "workbench", "missing", "moved", "identity",
    "folder", "folder-missing", "folder-identity", "folder-failure", "cancel-remove",
    "remove-inactive", "remove-active", "remove-busy", "remove-late-busy", "remove-draft", "remove-conflict",
    "open-conflict", "activate-failure", "reopen", "active-identity-refresh", "recover-busy",
))
def test_real_home_recent_selection_and_actions(projects, tmp_path, monkeypatch, interaction):
    from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox, QSystemTrayIcon, QWidget
    from automation_studio import koyori_desktop_shell as shell
    from automation_studio.ui_qt.global_hotkeys import GlobalRuntimeHotkeyManager
    from automation_studio.resident_local_control import CONTROL_HEALTH

    app = QApplication.instance() or QApplication([])
    previous = app.applicationName(), app.applicationVersion(), app.quitOnLastWindowClosed(), app.styleSheet()
    old_trays = set(app.findChildren(QSystemTrayIcon))
    home, a, b = projects
    windows, extras, warnings, questions, urls, ipc, activations, controllers = ([] for _ in range(8))
    original_activate = KoyoriDesktopShellController.activate_koyori_project
    original_status = KoyoriDesktopShellController.status
    expected_files = _files(a.project_root, b.project_root)

    def activate(controller, path):
        if controller not in controllers:
            controllers.append(controller)
        activations.append(str(path))
        result = original_activate(controller, path)
        if windows and str(path) == b.manifest_path and interaction == "activate-failure":
            raise OSError("controlled consumer failure after context load")
        if windows and str(path) == b.manifest_path and interaction == "open-conflict":
            home.open_project(a.manifest_path)
        return result

    monkeypatch.setattr(KoyoriDesktopShellController, "activate_koyori_project", activate)
    monkeypatch.setattr(GlobalRuntimeHotkeyManager, "register", lambda self: {})
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(QTimer, "singleShot", lambda *args: None)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (b.manifest_path, ""))
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, message: warnings.append((title, message)))
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: urls.append(url) or interaction != "folder-failure")
    def confirm(parent, title, message, *args):
        questions.append((title, message))
        assert "不会删除磁盘上的项目文件" in message
        if interaction == "remove-conflict":
            home.open_project(b.manifest_path)
        if interaction == "remove-late-busy":
            monkeypatch.setattr(KoyoriDesktopShellController, "status", lambda self: replace(original_status(self), connected=True, process_state="RUNNING"))
        return QMessageBox.StandardButton.No if interaction == "cancel-remove" else QMessageBox.StandardButton.Yes
    monkeypatch.setattr(QMessageBox, "question", confirm)
    def request(controller, operation, *args, **kwargs):
        ipc.append(operation)
        assert operation == CONTROL_HEALTH
        return {"host": {"state": "RUNNING", "active_run_id": "run.busy", "run_thread_alive": True,
                         "canonical_safety": {"state": "SAFE", "quarantined": False, "active_run_ids": ["run.busy"], "active_run_count": 1}}}
    monkeypatch.setattr(KoyoriDesktopShellController, "_request_result", request)

    def application_exec(self):
        window = next(w for w in app.topLevelWidgets() if type(w).__name__ == "ShellWindow" and w.isVisible())
        windows.append(window)
        for timer in window.findChildren(QTimer):
            timer.stop()
        combo = window.project_home_recent
        assert combo.currentData() == a.manifest_path
        if interaction == "programmatic":
            # A clock change can leave the active project below another recent.
            # Reuse the Owner operation rather than forging the persisted shape.
            home._now_ms = lambda: 0
            home.open_project(a.manifest_path)
            window.refresh_project_home()
            assert combo.findData(b.manifest_path) == 0
            assert combo.currentData() == a.manifest_path and combo.currentIndex() == 1
        before_home = home.path.read_bytes()
        activation_count = len(activations)
        if interaction == "active-identity-refresh":
            from automation_studio.koyori_project_context import KOYORI_PROJECT_CONTEXT_FILENAME
            for name in (Path(a.manifest_path).name, "project_asset_index.json", KOYORI_PROJECT_CONTEXT_FILENAME):
                target = Path(a.project_root) / name
                target.write_bytes((Path(b.project_root) / name).read_bytes())
                expected_files[str(target)] = target.read_bytes()
            window.refresh_project_home()
            assert window._active_home_project.project_id == a.project_id
            assert controllers[-1].koyori_project_manifest_path == Path(a.manifest_path)
            assert home.path.read_bytes() == before_home
            assert len(activations) == activation_count
            assert "暂时不可用" in window.project_home_path.text()
            assert _files(a.project_root, b.project_root) == expected_files
            return 0
        if interaction in {"busy", "remove-busy", "recover-busy"}:
            monkeypatch.setattr(KoyoriDesktopShellController, "status", lambda self: replace(original_status(self), connected=True, process_state="RUNNING"))
        if interaction in {"draft", "remove-draft"}:
            from automation_studio.ui_qt.documents.manager import DocumentManager
            editor = QWidget()
            editor.document_manager = DocumentManager()
            # Reuse the existing document dirty contract; no editor or execution is replaced.
            from automation_studio.ui_qt.main_window import make_blank_project
            editor.document_manager.add_document(make_blank_project(), project_path=None, dirty=True)
            editor.show()  # An actually open dirty editor blocks Home; closed widgets do not.
            extras.append(editor)
        if interaction == "workbench":
            workbench = QDialog(window)
            workbench.show()
            extras.append(workbench)
        if interaction in {"missing", "folder-missing"}:
            Path(b.manifest_path).unlink()
            expected_files.pop(str(Path(b.manifest_path)))
        if interaction == "moved":
            shutil.move(b.project_root, tmp_path / "moved-B")
            expected_files.clear()
            expected_files.update(_files(a.project_root, tmp_path / "moved-B"))
        if interaction in {"identity", "folder-identity"}:
            Path(b.manifest_path).write_bytes(Path(a.manifest_path).read_bytes())
            expected_files[str(Path(b.manifest_path))] = Path(b.manifest_path).read_bytes()
        if interaction in {"remove-active", "remove-busy", "remove-late-busy", "remove-draft", "remove-conflict"}:
            QTest.mouseClick(window.project_home_remove_button, Qt.MouseButton.LeftButton)
        else:
            index = combo.findData(b.manifest_path)
            assert index >= 0
            if interaction in {"select", "busy", "draft", "workbench", "missing", "moved", "identity", "open-conflict", "activate-failure"}:
                combo.setFocus()
                # Home is first in these two-entry fixtures; a keyboard choice is a
                # real user activation, unlike setCurrentIndex/currentIndexChanged.
                QTest.keyClick(combo, Qt.Key.Key_End)
            else:
                combo.setCurrentIndex(index)
                assert "准备选择" in window.project_home_selection_status.text()
                assert len(activations) == activation_count
                if interaction == "programmatic":
                    window.refresh_project_home()
                    assert combo.currentData() == a.manifest_path
                    assert len(activations) == activation_count
                elif interaction.startswith("folder"):
                    QTest.mouseClick(window.project_home_folder_button, Qt.MouseButton.LeftButton)
                elif interaction == "recover-busy":
                    QTest.mouseClick(window.project_home_recover_recent_button, Qt.MouseButton.LeftButton)
                else:
                    QTest.mouseClick(window.project_home_remove_button, Qt.MouseButton.LeftButton)
                    if interaction == "reopen":
                        QTest.mouseClick(window.project_home_open_button, Qt.MouseButton.LeftButton)
        if interaction in {"select", "reopen"}:
            assert warnings == []
            assert home.load().active_project_id == b.project_id
            assert window._active_home_project.project_id == b.project_id
            assert combo.currentData() == b.manifest_path
            assert "Project B" in window.windowTitle()
            assert "assets 1" in window.project_home_path.text()
            assert "context selections 1" in window.project_home_path.text()
            assert "准备选择" not in window.project_home_selection_status.text()
        elif interaction == "remove-active":
            assert warnings == []
            assert home.load().active_project_id == ""
            assert window._active_home_project is None and combo.currentIndex() == -1
            assert "无项目" in window.project_home_active.text()
        else:
            assert window._active_home_project.project_id == a.project_id
            assert "Project A" in window.windowTitle()
            if interaction == "remove-conflict":
                assert home.load().active_project_id == b.project_id
                assert {e.project_id for e in home.load().entries} == {a.project_id, b.project_id}
            else:
                assert home.load().active_project_id == a.project_id
            if interaction == "remove-inactive":
                assert warnings == []
                assert {e.project_id for e in home.load().entries} == {a.project_id}
            elif interaction not in {"open-conflict", "remove-conflict"}:
                assert home.path.read_bytes() == before_home
            if interaction in {"folder", "folder-failure"}:
                assert len(urls) == 1 and urls[0].isLocalFile()
                assert Path(urls[0].toLocalFile()).resolve() == Path(b.project_root).resolve()
            else:
                assert urls == []
            if interaction not in {"programmatic", "folder", "cancel-remove", "remove-inactive"}:
                assert len(warnings) == 1
        assert _files(a.project_root, b.project_root, tmp_path / "moved-B") == expected_files
        expected_path = (None if interaction == "remove-active" else
                         Path(b.manifest_path) if interaction in {"select", "reopen"} else Path(a.manifest_path))
        assert controllers[-1].koyori_project_manifest_path == expected_path
        assert set(ipc) <= {CONTROL_HEALTH}
        if interaction not in {"busy", "remove-busy", "remove-late-busy", "recover-busy"}:
            assert ipc == []
        return 0

    monkeypatch.setattr(QApplication, "exec", application_exec)
    args = shell.build_parser().parse_args([
        "--project-root", str(tmp_path), "--state-dir", str(home.state_dir), "--no-autostart-resident",
    ])
    try:
        assert shell.run_desktop_shell(args) == 0
    finally:
        for widget in extras:
            widget.close()
            widget.deleteLater()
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
        app.setApplicationName(previous[0]); app.setApplicationVersion(previous[1])
        app.setQuitOnLastWindowClosed(previous[2]); app.setStyleSheet(previous[3])
