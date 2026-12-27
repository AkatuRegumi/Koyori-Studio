from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QFileDialog, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTabWidget, QTableWidget

from automation_studio import gameplay_trial_workbench as surface
from automation_studio.koyori_project_asset_adoption import adopt_observation_blueprint
from automation_studio.project_observation_layer_stack import inspect_project_observation_layer_stack
from tests.test_gameplay_project_authoring_owner import gameplay_window
from tests.test_training_project_home_continuity import project_windows


def _button(dialog, text):
    return next(w for w in dialog.findChildren(QPushButton) if w.text() == text)


def _show_tab(dialog, name):
    dialog.show()
    for tabs in dialog.findChildren(QTabWidget):
        for i in range(tabs.count()):
            if tabs.tabText(i) == name:
                tabs.setCurrentIndex(i)
    QApplication.instance().processEvents()
    for timer in dialog.findChildren(QTimer):
        timer.stop()


@pytest.fixture(params=("a", "b"))
def owned_gameplay(gameplay_window, request):
    env = gameplay_window
    owner = request.param
    env.activate(owner)
    dialog = env.dialog if owner == "a" else surface.open_gameplay_trial_workbench(None, env.controller)
    if owner != "a":
        def close():
            dialog._facts_refresh_lifetime.close()
            dialog._layout_refresh_lifetime.close()
            dialog.close()
            dialog.deleteLater()
            QApplication.instance().processEvents()
        request.addfinalizer(close)
    _show_tab(dialog, "图层")
    table = next(w for w in dialog.findChildren(QTableWidget) if w.columnCount() == 4 and w.rowCount() == 1)
    table.selectRow(0)
    env.requests.clear()
    return SimpleNamespace(env=env, dialog=dialog, owner=owner, row=env.projects[owner], table=table)


def test_gameplay_normal_setup_and_advanced_tools_share_the_same_controls(gameplay_window):
    from automation_studio.ui_qt.authoritative_live_canvas import INTERACTION_ACCEPTED_DETECTION

    env, dialog = gameplay_window, gameplay_window.dialog
    before = env.files()
    _show_tab(dialog, "向导")
    advanced = dialog.findChild(QPushButton, "gameplayAdvancedTools")
    inputs = dialog.findChild(QComboBox, "gameplayInputMethod")
    assert not advanced.isChecked() and inputs.currentIndex() == -1
    assert not dialog.findChild(QPushButton, "gameplayStartTrial").isEnabled()
    assert all(_button(dialog, name).isVisible() for name in (
        "绑定全局窗口…", "登记到项目…", "快速采集画面…", "制作数值条观察器…", "冻结画面", "检查是否可以开始",
    ))
    tools = [_button(dialog, name) for name in ("精确取证快照", "观察一次场景", "暂停后台感知", "恢复后台感知", "按当前窗口新建练习许可")]
    assert not any(button.isVisible() for button in tools)
    mode = dialog.findChild(QComboBox, "gameplayRecordingMode")
    frames = dialog.findChild(QPushButton, "gameplayRecordingStart")
    video = dialog.findChild(QPushButton, "gameplayVideoRecordingStart")
    assert mode.currentData() == "frames" and frames.isVisible() and not video.isVisible()
    mode.setCurrentIndex(mode.findData("video"))
    assert not frames.isVisible() and video.isVisible()
    assert dialog.findChild(QComboBox, "gameplayVideoDuration").isVisible()
    assert not video.isEnabled() and dialog._gtw12_recording_state["job"] is None
    advanced.click()
    assert all(button.isVisible() for button in tools)
    advanced.click()
    assert not any(button.isVisible() for button in tools)
    assert _button(dialog, "刷新指南").isVisible() and inputs.currentIndex() == -1
    _show_tab(dialog, "画布工具")
    _button(dialog, "点选识别框").click()
    tool = next(c for c in dialog.findChildren(QComboBox) if c.findData("region") >= 0)
    assert tool.currentData() == INTERACTION_ACCEPTED_DETECTION
    _button(dialog, "框选区域").click()
    assert tool.currentData() == "region"
    for name in ("制作数值条测量…", "制作图像模板…", "制作动态目标…", "误识别 → 加入困难样本…"):
        assert not _button(dialog, name).isEnabled()
    assert env.files() == before
    assert not any("start" in op or "author" in op or "configure" in op for op in env.requests)


def test_project_identity_and_global_binding_do_not_claim_project_registration(owned_gameplay, monkeypatch):
    item = owned_gameplay
    env, dialog = item.env, item.dialog
    before = env.files()
    monkeypatch.setattr(env.controller, "window_target_status", lambda: {
        "status": "BOUND_RESOLVED", "active_profile_id": "window.global.only",
    })
    _show_tab(dialog, "向导")
    QTest.mouseClick(_button(dialog, "刷新指南"), Qt.MouseButton.LeftButton)
    label = dialog.findChild(QLabel, "gameplayProjectIdentity")
    assert item.row.project.project_id.removeprefix("kproj_")[:8] in label.text()
    assert item.row.project.project_id in label.toolTip()
    assert "全局窗口：已绑定" in label.text()
    assert "本项目窗口：未登记" in label.text()
    assert "内部资产" in label.text()
    assert item.row.base.as_posix() in label.toolTip().replace("\\", "/")
    _show_tab(dialog, "画布工具")
    combo = next(w for w in dialog.findChildren(QComboBox) if w.findData("region") >= 0)
    combo.setCurrentIndex(combo.findData("region"))
    assert any("本项目窗口：未登记" in w.text() for w in dialog.findChildren(QLabel))
    assert not _button(dialog, "制作数值条测量…").isEnabled()
    assert env.files() == before
    assert not any("start" in op or "author" in op or "configure" in op for op in env.requests)


@pytest.mark.parametrize("observer", (False, True))
def test_observation_capability_and_actual_location_are_projected_without_asset_copy(owned_gameplay, monkeypatch, observer):
    item = owned_gameplay
    env, dialog = item.env, item.dialog
    before = env.files()
    path = str(item.row.base)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (path, ""))
    inspected = {
        "blueprint_path": path,
        "observer_attached": observer,
        "observer_profile_resource_id": "observer.test" if observer else "",
        "provider_id": "wgc_window",
        "source_kind": "window_client",
        "coordinate_space": "window_client",
        "declared_semantic_scene_paths": [],
    }
    monkeypatch.setattr(env.controller, "inspect_gameplay_observation_blueprint", lambda **kwargs: dict(inspected))
    monkeypatch.setattr(env.controller, "inspect_saved_resource", lambda **kwargs: dict(inspected))
    configured = []
    env_state = {
        "configuration_revision": 1,
        "source_blueprint_path": "",
        "configured_mode": "ON_DEMAND",
        "observation_layer_paths": [],
        "window_target": {"runtime_lease": {"lease_id": "lease-p004"}},
    }

    def configure(**kwargs):
        configured.append(kwargs)
        env_state["configuration_revision"] += 1
        env_state["source_blueprint_path"] = str(kwargs.get("source_blueprint_path", ""))
        env_state["configured_mode"] = str(kwargs.get("mode", "ON_DEMAND"))
        env_state["observation_layer_paths"] = list(kwargs.get("observation_layer_paths", []) or [])
        return dict(env_state)

    monkeypatch.setattr(env.controller, "environment_snapshot", lambda **_kwargs: dict(env_state))
    monkeypatch.setattr(env.controller, "configure_observation", configure)

    from automation_studio.ui_qt.dialogs.runtime_resources_dialog import RuntimeResourcesDialog

    seen_details: list[str] = []

    def drive_resources(resources_dialog):
        assert resources_dialog.tabs.currentIndex() == 2
        resources_dialog.findChild(QPushButton, "BrowseIndependentBlueprint").click()
        resources_dialog.findChild(QPushButton, "InspectIndependentBlueprint").click()
        seen_details.append(resources_dialog.findChild(QPlainTextEdit, "IndependentResourceInspection").toPlainText())
        resources_dialog.findChild(QPushButton, "ApplySavedObservation").click()
        return 1

    monkeypatch.setattr(RuntimeResourcesDialog, "exec", drive_resources)
    _show_tab(dialog, "向导")
    _button(dialog, "选用独立观察蓝图…").click()
    assert len(seen_details) == 1
    details = seen_details[0]
    assert path in details
    assert ("ObserverProfile：observer.test" if observer else "ObserverProfile：无（capture-only）") in details
    if not observer:
        assert "Layer Base 需要正式 ObserverProfile" in details and "Build Meter Observer" in details
        assert "generated_blueprints/" in details and "外部引用" in details
    assert len(configured) == 1
    assert env.files() == before and env.errors == []


def test_external_reference_explanation_uses_asset_index_not_parent_folder(owned_gameplay, tmp_path):
    item = owned_gameplay
    external = tmp_path / "external" / (item.owner + ".blueprint_v2.json")
    external.parent.mkdir()
    from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
    from automation_studio.project_editing_identity import assign_new_project_editing_identity
    document = load_blueprint_v2(item.row.base)
    assign_new_project_editing_identity(document)
    save_blueprint_v2(document, external)
    adopt_observation_blueprint(item.row.project.manifest_path, external, replace_selection=True)
    before = item.env.files(), external.read_bytes()
    defaults = surface.project_gameplay_workbench_defaults(item.row.project.manifest_path)
    assert defaults["observation_blueprint_ownership"] == "external"
    assert Path(defaults["observation_blueprint_path"]) == external
    assert defaults["project_id"] == item.row.project.project_id
    assert (item.env.files(), external.read_bytes()) == before


@pytest.mark.parametrize("failure", ("runtime", "before_delete", "cancel"))
def test_delete_partial_completion_is_explicit_and_never_rolls_back_other_project(owned_gameplay, monkeypatch, failure):
    item = owned_gameplay
    env, dialog = item.env, item.dialog
    before = env.files()
    other_root = Path(env.projects["b" if item.owner == "a" else "a"].project.project_root)
    calls = []
    monkeypatch.setattr(env.controller, "environment_snapshot", lambda: {"active_task": False, "configured_mode": "ON_DEMAND"})
    def configure(**kwargs):
        calls.append(kwargs)
        raise RuntimeError("isolated runtime unavailable")
    monkeypatch.setattr(env.controller, "configure_observation", configure)
    if failure == "cancel":
        from PySide6.QtWidgets import QMessageBox
        env.answer[0] = QMessageBox.StandardButton.No
    elif failure == "before_delete":
        monkeypatch.setattr(env.controller, "delete_gameplay_observation_layer", lambda **kwargs: (_ for _ in ()).throw(ValueError("isolated revision conflict")))
    QTest.mouseClick(_button(dialog, "删除…"), Qt.MouseButton.LeftButton)
    stack = inspect_project_observation_layer_stack(item.row.project.manifest_path, base_observation_path=item.row.base)
    if failure == "runtime":
        assert stack["layer_count"] == 0 and item.table.rowCount() == 0
        assert len(calls) == 1
        assert "已从项目持久化删除，不会自动回滚" in env.errors[-1][1]
        assert "运行态观察更新未确认" in env.errors[-1][1]
        assert any("运行态观察更新未确认" in w.text() for w in dialog.findChildren(QLabel))
        assert item.row.base.read_bytes() == before[item.row.base]
    else:
        assert stack["layer_count"] == 1 and calls == [] and env.files() == before
        if failure == "before_delete":
            assert "删除未确认完成" in env.errors[-1][1]
            assert "已从项目持久化删除" not in env.errors[-1][1]
    assert all(path.read_bytes() == data for path, data in before.items() if path.is_relative_to(other_root))


@pytest.mark.parametrize("owner", ("a", "b"))
def test_snapshot_path_generation_and_read_failure_never_claim_frozen_data(project_windows, owner):
    env = project_windows
    dialog, _ = env.open(owner)
    tabs = dialog.findChild(QTabWidget)
    assert [tabs.tabText(i) for i in range(tabs.count()) if tabs.isTabVisible(i)] == [
        "① 数据集与回放", "② 准备快照与训练", "③ 训练记录与人工审核", "④ 部署到项目与单次验证",
    ]
    advanced = dialog.findChild(QCheckBox, "trainingAdvancedBindings")
    assert not advanced.isChecked()
    advanced.click()
    assert all(tabs.isTabVisible(i) for i in range(8))
    tabs.setCurrentIndex(7)
    advanced.click()
    assert tabs.currentIndex() == 3
    _show_tab(dialog, "② 准备快照与训练")
    before = {p: p.read_bytes() for p in env.tmp_path.rglob("*") if p.is_file()}
    options = dialog.findChild(QCheckBox, "trainingSnapshotOptions")
    assert not options.isChecked()
    options.click()
    _button(dialog, "生成新快照路径").click()
    status = dialog.findChild(QLabel, "trainingSnapshotStatus")
    path = dialog.findChild(QLineEdit, "trainingSnapshotPath")
    assert "仅生成目标路径，尚未冻结" in status.text() and not Path(path.text()).exists()
    assert "冻结当前数据集为训练快照" in status.text()
    proposed = Path(path.text())
    inspect = dialog.findChild(QPushButton, "trainingInspectSnapshot")
    assert not inspect.isEnabled() and not dialog.findChild(QPushButton, "trainingStart").isEnabled()
    inspect.click()
    assert not env.errors and not proposed.exists()
    # An explicitly selected but invalid existing directory must still fail the formal check.
    path.setText(str(env.tmp_path))
    assert inspect.isEnabled()
    inspect.click()
    assert "未能确认有效快照" in status.text()
    assert env.errors and "MANIFEST_MISSING" in env.errors[-1][1]
    assert all(p.read_bytes() == data for p, data in before.items())
    assert not proposed.exists() and env.launches == []


@pytest.mark.parametrize("owner", ("a", "b"))
def test_home_guide_routes_meter_preparation_to_existing_gameplay_without_training(tmp_path, monkeypatch, owner):
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QDialog, QSystemTrayIcon
    from automation_studio import koyori_desktop_shell as shell
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.koyori_project_home import KoyoriProjectHomeStore
    from automation_studio.ui_qt.dialogs import product_window_picker
    from automation_studio.ui_qt.global_hotkeys import GlobalRuntimeHotkeyManager
    app = QApplication.instance() or QApplication([])
    previous = app.applicationName(), app.applicationVersion(), app.quitOnLastWindowClosed(), app.styleSheet()
    home = KoyoriProjectHomeStore(tmp_path / "home")
    projects = {name: home.create_project(tmp_path / name, display_name="Similar " + name) for name in ("a", "b")}
    home.open_project(projects[owner].manifest_path)
    scheduled, windows = [], []
    monkeypatch.setattr(GlobalRuntimeHotkeyManager, "register", lambda self: {})
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(QTimer, "singleShot", lambda delay, callback: scheduled.append(callback))
    monkeypatch.setattr(KoyoriDesktopShellController, "_request_result", lambda *args, **kwargs: pytest.fail("No Resident call or training"))
    bind_prompts = []
    monkeypatch.setattr(product_window_picker, "choose_product_window",
                        lambda _parent, _title, prompt, *a, **kw: bind_prompts.append(prompt))
    def guide_exec(dialog):
        button = dialog.findChild(QPushButton, "taskGuidePrepareObservation")
        assert button is not None
        dialog.show()
        app.processEvents()
        assert any("不需要训练识别模型" in w.text() for w in dialog.findChildren(QLabel))
        assert any(w.text() == "用模型识别目标" for w in dialog.findChildren(QLabel))
        scheduled.clear()
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        assert len(scheduled) == 1
        assert scheduled[0].__name__ == "open_gameplay_trial_workbench"
        assert scheduled[0].__self__ is windows[0]
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(QDialog, "exec", guide_exec)
    def shell_exec(self):
        window = next(w for w in app.topLevelWidgets() if type(w).__name__ == "ShellWindow" and w.isVisible())
        windows.append(window)
        for timer in window.findChildren(QTimer): timer.stop()
        before = {p: p.read_bytes() for project in projects.values() for p in Path(project.project_root).rglob("*") if p.is_file()}
        monkeypatch.setattr(window._window_service, "list_windows", lambda **_kwargs: [SimpleNamespace(hwnd=55)])
        monkeypatch.setattr(KoyoriDesktopShellController, "foreground_context", lambda *_a, **_kw: {})
        window._last_window_target_snapshot = {
            "status": "BOUND_RESOLVED", "runtime_lease": {"current_title": "已绑定的样本窗口"},
        }
        assert window.bind_product_window_dialog() == {}
        assert "全局 Resident 当前绑定窗口：已绑定的样本窗口" in bind_prompts[0]
        assert "当前 Project 已登记的 WindowTarget：未登记" in bind_prompts[0]
        assert "当前 Project 资源关联" in bind_prompts[0]
        assert projects[owner].project_id.removeprefix("kproj_")[:8] in window.project_home_active.text()
        window.open_task_guide_dialog()
        assert all(p.read_bytes() == data for p, data in before.items())
        return 0
    monkeypatch.setattr(QApplication, "exec", shell_exec)
    args = shell.build_parser().parse_args(["--project-root", str(tmp_path), "--state-dir", str(home.state_dir), "--no-autostart-resident"])
    try:
        assert shell.run_desktop_shell(args) == 0
    finally:
        for window in windows:
            window._status_refresh_lifetime.close()
            window.request_real_close()
            window.deleteLater()
        for tray in app.findChildren(QSystemTrayIcon):
            tray.hide()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
        app.setApplicationName(previous[0]); app.setApplicationVersion(previous[1])
        app.setQuitOnLastWindowClosed(previous[2]); app.setStyleSheet(previous[3])

