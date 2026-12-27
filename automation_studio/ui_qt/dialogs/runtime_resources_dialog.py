from __future__ import annotations

"""One UI over the existing Resident, Project and Saved Blueprint owners.

Selections are transient editor state. Only explicit buttons call an owner;
opening this dialog never configures observation or changes Project Context.
"""

import json
from pathlib import Path

from PySide6.QtCore import Signal, QThread
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QTabWidget,
    QVBoxLayout, QWidget,
)

from automation_studio.koyori_project_asset_adoption import (
    adopt_window_target_profile, commit_project_blueprint_authoring, preview_project_blueprint_authoring,
)
from automation_studio.koyori_project_context import (
    ROLE_GAMEPLAY_BLUEPRINT, ROLE_OBSERVATION_BLUEPRINT, ROLE_WINDOW_TARGET, load_project_context_store,
)
from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context
from automation_studio.koyori_project_asset_resolution import KoyoriProjectAssetResolver
from automation_studio.project_observation_layer_stack import inspect_project_observation_layer_stack
from automation_studio.product_window_target_binding import WindowTargetProfile, load_window_target_profile_descriptor
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository
from automation_studio.ui_qt.widgets.observation_status import observation_summary


class _ObserveRequest(QThread):
    done = Signal(object)

    def __init__(self, controller, parent):
        super().__init__(parent)
        self.controller = controller

    def run(self):
        try:
            result = self.controller.observe_fresh_once()
        except (OSError, RuntimeError, ValueError) as exc:
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        self.done.emit(result)


class RuntimeResourcesDialog(QDialog):
    project_changed = Signal()

    def __init__(self, parent, controller, *, bind_window=None):
        super().__init__(parent)
        self.controller = controller
        self.bind_window = bind_window
        self.setWindowTitle("运行环境与资源绑定")
        self.resize(900, 720)
        self.resident = {}
        self.selected_layers = []
        self.observe_worker = None
        self.last_observation_result = None
        layout = QVBoxLayout(self)
        note = QLabel("Resident 生效配置、Project 关联、独立文件互不自动同步。配置成功 ≠ 捕获成功 ≠ 识别成功。", self)
        note.setWordWrap(True)
        layout.addWidget(note)
        self.tabs = QTabWidget(self)
        layout.addWidget(self.tabs)
        runtime = QWidget(self)
        run_layout = QVBoxLayout(runtime)
        self.runtime_status = QPlainTextEdit(self)
        self.runtime_status.setObjectName("ResidentResourceReadback")
        self.runtime_status.setReadOnly(True)
        run_layout.addWidget(self.runtime_status)
        row = QHBoxLayout()
        run_layout.addLayout(row)
        self.button(row, "刷新 Owner 回读", self.refresh, "RefreshRuntimeResources")
        bind = self.button(row, "绑定 Resident 窗口…", self.bind, "BindResidentWindow")
        bind.setEnabled(bind_window is not None)
        self.observe_button = self.button(row, "只读观察一次", self.observe, "ObserveRuntimeOnce")
        self.observation_receipt = self.button(row, "本次完整观察回执…", self.show_observation_receipt, "ShowObservationReceipt")
        self.observation_receipt.setEnabled(False)
        self.tabs.addTab(runtime, "当前 Resident 生效配置")

        project = QWidget(self)
        project_layout = QVBoxLayout(project)
        self.project_status = QPlainTextEdit(self)
        self.project_status.setObjectName("ProjectResourceAssociations")
        self.project_status.setReadOnly(True)
        project_layout.addWidget(self.project_status)
        self.project_role = QComboBox(self)
        self.project_role.addItem("Observation Blueprint", ROLE_OBSERVATION_BLUEPRINT)
        self.project_role.addItem("Gameplay Blueprint", ROLE_GAMEPLAY_BLUEPRINT)
        project_layout.addWidget(self.project_role)
        row = QHBoxLayout()
        project_layout.addLayout(row)
        self.project_select = self.button(row, "从 Project 选择资源", self.select_project, "SelectProjectResource")
        self.project_register = self.button(row, "登记当前独立 Blueprint 到 Project…", self.register, "RegisterProjectResource")
        self.project_window = self.button(project_layout, "将当前 Resident 窗口登记到 Project…", self.register_window_target, "RegisterResidentWindowToProject")
        project_layout.addWidget(QLabel("用「将当前 Resident 窗口登记到 Project…」保存项目窗口关联。\n"
            "登记只修改 Project；应用观察蓝图到 Resident 需单独确认。", self))
        self.tabs.addTab(project, "当前 Project 资源关联")

        standalone = QWidget(self)
        independent = QVBoxLayout(standalone)
        self.role = QComboBox(self)
        self.role.setObjectName("IndependentResourceRole")
        self.role.addItem("Observation Blueprint（含已部署 YOLO 完整观察）", ROLE_OBSERVATION_BLUEPRINT)
        self.role.addItem("Gameplay Blueprint", ROLE_GAMEPLAY_BLUEPRINT)
        independent.addWidget(self.role)
        self.path = QLineEdit(self)
        self.path.setObjectName("IndependentBlueprintPath")
        self.path.setReadOnly(True)
        independent.addWidget(self.path)
        row = QHBoxLayout()
        independent.addLayout(row)
        self.button(row, "选择独立 Blueprint…", self.browse, "BrowseIndependentBlueprint")
        self.button(row, "标准编译 / 资源检查", self.inspect, "InspectIndependentBlueprint")
        self.button(row, "打开原编辑器 / 运行入口", self.edit, "OpenIndependentBlueprint")
        self.button(row, "应用至当前 Resident…", self.apply, "ApplySavedObservation")
        self.details = QPlainTextEdit(self)
        self.details.setReadOnly(True)
        self.details.setObjectName("IndependentResourceInspection")
        independent.addWidget(self.details)
        author = QGroupBox("创建独立观察资源（仅保存；应用 / 登记需另行选择）", self)
        form = QFormLayout(author)
        self.provider = QComboBox(self)
        form.addRow("Capture Provider", self.provider)
        self.meter_key = QLineEdit("signal", self)
        self.meter_rgb = QLineEdit("255,0,0", self)
        self.meter_region = QLineEdit("0,0,32,32", self)
        form.addRow("Meter 测量名", self.meter_key)
        form.addRow("RGB / 容差 20", self.meter_rgb)
        form.addRow("窗口客户区像素 x,y,w,h", self.meter_region)
        row = QHBoxLayout()
        form.addRow(row)
        self.button(row, "保存 Capture-only", lambda: self.author(False), "AuthorCaptureOnly")
        self.author_meter_button = self.button(row, "保存图色 Meter Observer", lambda: self.author(True), "AuthorMeterObserver")
        self.provider.currentIndexChanged.connect(lambda: self.author_meter_button.setEnabled(
            bool(self.provider.currentData()) and self.provider.currentData()[1] == "window_client"))
        self.button(row, "新建 / 高级编辑器（OCR）", lambda: self.controller.launch_blueprint_studio(), "OpenObserverEditor")
        form.addRow(QLabel("OCR 使用原 Blueprint 编辑器的 ObserverProfile / OCR 资源配置；此处没有一键 OCR。\n已部署 YOLO：选择已有完整观察蓝图；模型部署仍使用原训练与模型入口。", self))
        independent.addWidget(author)
        self.tabs.addTab(standalone, "独立 Blueprint / Resource")
        self.button(layout, "关闭", self.accept, "CloseRuntimeResources")
        self.refresh()

    def button(self, layout, text, action, name):
        button = QPushButton(text, self)
        button.setObjectName(name)
        button.clicked.connect(lambda: self.perform(action))
        layout.addWidget(button)
        return button

    def perform(self, action):
        try:
            action()
        except Exception as exc:
            QMessageBox.warning(self, "操作未完成", f"{type(exc).__name__}: {exc}")

    def confirm(self, text):
        return QMessageBox.question(self, "确认作用域", text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def current_observation_summary(self, path):
        """Describe current-file compatibility without gating Owner readback/replacement."""
        if not path:
            return "未配置（未检查）"
        try:
            inspection = self.inspect_path(path, ROLE_OBSERVATION_BLUEPRINT)
        except (ValueError, OSError) as exc:
            return ("未确认\n当前蓝图兼容性：不兼容（未通过 Gameplay 资源检查）\n"
                    f"原因：{type(exc).__name__}: {exc}\n"
                    "基本配置仍由 Resident Owner 回读；旧文件未修改，可显式替换为合规新资源。")
        return (f"{inspection.get('observer_profile_resource_id') or '无（capture-only）'}\n"
                "当前蓝图兼容性：Gameplay 资源检查通过（不代表捕获或识别成功）")

    def refresh(self):
        # A disconnected Resident must not hide usable independent/Project files.
        try:
            self.resident = self.controller.observation_source_status(force_refresh=True)
            status = self.resident
            source = status.get("source_blueprint_path", "")
            current_summary = self.current_observation_summary(source)
            scene = status.get("last_observation", {})
            target = status.get("window_target", {})
            lease = target.get("runtime_lease") or {}
            policy = status.get("capture_policy", {})
            layers = status.get("observation_layer_paths", [])
            lines = [f"全局 Resident 当前绑定窗口：{lease.get('current_title', '未绑定')} · {target.get('status', 'UNKNOWN')}",
                f"身份：HWND {lease.get('runtime_hwnd', '?')} / PID {lease.get('runtime_pid', '?')}",
                f"捕获：{policy.get('provider_id', 'UNKNOWN')} / {policy.get('source_kind', 'UNKNOWN')} / {policy.get('coordinate_space', 'UNKNOWN')}",
                f"实际观察蓝图：{source or '未配置'}",
                f"基础 ObserverProfile：{current_summary}",
                f"应用中观察层：{len(layers)}（以下均启用）", *[f"  {p}" for p in layers],
                f"模式：{status.get('configured_mode')} → 当前 {status.get('effective_mode')} · 配置版本 {status.get('configuration_revision')}",
                f"捕获/观察：{'已有观察记录' if scene else '尚无观察结果'} · 次数 {status.get('observation_count', 0)}",
                "识别：最近语义记录（可能是历史，不代表当前新鲜）",
                json.dumps({"facts": scene.get("facts", {}), "text": scene.get("text", {}),
                    "observed_at_ms": scene.get("observed_at_ms"), "expires_at_ms": scene.get("expires_at_ms"),
                    "原始 Frame provenance": scene.get("perception", {}).get("frame_manifest", {}),
                    "原始来源身份": status.get("last_observation_source_identity", {})}, ensure_ascii=False, indent=2),
                f"依赖检查（不是捕获验收）：{status.get('provider_descriptor', {}).get('readiness', {})}",
                f"错误：{status.get('capture_policy_error') or status.get('last_error') or '无'}",
                "配置已回读不等于捕获成功；Frame ID 不等于语义识别。"]
            self.runtime_status.setPlainText("\n".join(lines))
        except Exception as exc:
            self.resident = {}
            self.runtime_status.setPlainText(f"Resident 回读不可用：{exc}\n独立文件和 Project 关联仍可操作。")
        try:
            self.provider.clear()
            for row in self.controller.gameplay_io_catalog().get("capture_providers", []):
                for kind in row.get("observation_profile_source_kinds", []):
                    self.provider.addItem(f"{row.get('display_label', row['provider_id'])} / {kind}", (row["provider_id"], kind))
            current = self.resident.get("capture_policy", {})
            index = self.provider.findData((current.get("provider_id"), current.get("source_kind")))
            if index >= 0:
                self.provider.setCurrentIndex(index)
        except Exception as exc:
            self.provider.setToolTip(str(exc))
        manifest = self.controller.koyori_project_manifest_path
        target = self.resident.get("window_target", {})
        lease = target.get("runtime_lease") or {}
        global_window = f"全局 Resident 当前绑定窗口：{lease.get('current_title') or '—'} · {target.get('status', '不可用')}"
        for button in (self.project_select, self.project_register, self.project_window):
            button.setEnabled(manifest is not None)
        if manifest is None:
            self.project_status.setPlainText(global_window + "\n未选择项目。独立 Blueprint 和 Resident 配置不依赖 Project。")
        else:
            context = load_koyori_project_workbench_context(manifest)
            store = load_project_context_store(manifest)
            index = store.asset_index_store.load().index
            name = store.manifest_document.manifest.display_name
            project_target = context.role(ROLE_WINDOW_TARGET)
            lines = [f"Project：{name} · {context.project_id.removeprefix('kproj_')[:8]}",
                global_window,
                f"当前 Project 已登记的 WindowTarget：{project_target.asset_id or '未登记'} · {project_target.status}",
                f"完整 Project ID：{context.project_id}", f"位置：{context.project_root}",
                f"Context Revision：{context.context_revision}"]
            for role, item in context.roles.items():
                if item.configured or role in {ROLE_OBSERVATION_BLUEPRINT, ROLE_GAMEPLAY_BLUEPRINT, ROLE_WINDOW_TARGET}:
                    lines.append(f"{role}：{item.status} · {item.asset_id or '未关联'}\n  {item.resolved_path}")
            lines.append("已登记资产（关联不等于应用）")
            resolver = KoyoriProjectAssetResolver(store.asset_index_store)
            for a in index.assets:
                resolved = resolver.resolve_asset(a.asset_id)
                lines.append(f"{a.display_name} · {a.asset_kind} · {a.ownership} · {resolved.status}\n  {resolved.resolved_path or a.locator}")
            self.project_status.setPlainText("\n".join(lines))

    def inspect_path(self, path, role):
        return self.controller.inspect_saved_resource(source_blueprint_path=path, role=role)

    def selected_blueprint_file(self):
        raw = self.path.text().strip()
        if not raw:
            raise ValueError("请先在独立 Blueprint / Resource 页选择一个已保存的 Blueprint。")
        path = Path(raw).expanduser()
        if path.is_dir():
            raise ValueError("请选择 Blueprint 文件，而不是目录。")
        if not path.is_file():
            raise ValueError(f"Blueprint 文件不存在：{path}")
        return path

    def inspect(self):
        result = self.inspect_path(self.selected_blueprint_file(), self.role.currentData())
        lines = ["标准 Validator / Compiler：通过（未执行）", f"文件：{self.path.text()}"]
        if self.role.currentData() == ROLE_OBSERVATION_BLUEPRINT:
            lines.extend([f"Capture：{result.get('provider_id')} / {result.get('source_kind')} / {result.get('coordinate_space')}",
                f"ObserverProfile：{result.get('observer_profile_resource_id') or '无（capture-only）'}",
                f"声明的语义路径：{', '.join(result.get('declared_semantic_scene_paths', [])) or '无'}",
                f"选定附加 Layers：{self.selected_layers}",
                "资源检查通过不代表捕获或识别成功；完整资源图可在原编辑器查看。"])
            if not result.get("observer_attached"):
                lines.append("Layer Base 需要正式 ObserverProfile。请选择已配置的观察蓝图，或到 Gameplay 使用 Build Meter Observer。")
                lines.append("若来自 Quick Capture，文件保存在应用根目录的 generated_blueprints/；"
                    "登记到 Project 后为外部引用。")
        else:
            lines.append("使用原 Workbench 的运行按钮；输入实测默认关闭，真实输入需另行授权。")
        self.details.setPlainText("\n".join(lines))
        return result

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择独立 Saved Blueprint v2", str(self.controller.project_root), "Blueprint v2 (*.json)")
        if path:
            self.path.setText(path)
            self.selected_layers = []
            self.inspect()

    def edit(self):
        self.controller.launch_blueprint_studio(self.path.text() or None)

    def bind(self):
        self.bind_window()
        self.refresh()

    def observe(self):
        if self.observe_worker is not None:
            return
        self.observe_output = (self.runtime_status, self.project_status, self.details)[self.tabs.currentIndex()]
        self.observe_output.appendPlainText("\n正在通过 Resident 只读观察一次；不发送键鼠，不请求模型…")
        self.observe_button.setEnabled(False)
        self.observation_receipt.setEnabled(False)
        self.observe_worker = _ObserveRequest(self.controller, self)
        self.observe_worker.done.connect(self._observation_done)
        self.observe_worker.finished.connect(self._observation_finished)
        self.observe_worker.start()

    def _observation_done(self, result):
        self.last_observation_result = result
        self.observe_output.appendPlainText("\n" + observation_summary(result))
        self.observation_receipt.setEnabled(True)

    def _observation_finished(self):
        self.observe_worker.deleteLater()
        self.observe_worker = None
        self.observe_button.setEnabled(True)

    def show_observation_receipt(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("本次只读观察 · 完整原始回执")
        dialog.resize(760, 550)
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit(dialog)
        text.setReadOnly(True)
        text.setPlainText(json.dumps(self.last_observation_result, ensure_ascii=False, indent=2))
        layout.addWidget(text)
        dialog.exec()

    def closeEvent(self, event):
        if self.observe_worker is not None:
            event.ignore()
            return
        super().closeEvent(event)

    def accept(self):
        if self.observe_worker is None:
            super().accept()

    def reject(self):
        if self.observe_worker is None:
            super().reject()

    def select_project(self):
        manifest = self.controller.koyori_project_manifest_path
        role = self.project_role.currentData()
        path = load_koyori_project_workbench_context(manifest).optional_resolved_path(role)
        if not path:
            raise ValueError("此 Project 角色尚无可解析资源")
        self.role.setCurrentIndex(self.role.findData(role))
        self.path.setText(str(path))
        self.selected_layers = []
        if role == ROLE_OBSERVATION_BLUEPRINT:
            self.selected_layers = list(inspect_project_observation_layer_stack(manifest, base_observation_path=path).get("layer_paths", []))
        self.inspect()
        self.tabs.setCurrentIndex(2)

    def register(self):
        stage = "Preview"
        try:
            manifest = self.controller.koyori_project_manifest_path
            if manifest is None:
                raise ValueError("未选择 Project；独立 Blueprint 仍可打开或使用。")
            path = self.selected_blueprint_file()
            role = self.role.currentData()
            if role != self.project_role.currentData():
                raise ValueError("独立 Blueprint 角色与 Project 登记角色不一致，请先选择一致的角色。")
            preview = preview_project_blueprint_authoring(manifest, role, path)
            project_name = load_project_context_store(manifest).manifest_document.manifest.display_name
            if not self.confirm(f"仅登记 / 替换 Project {project_name}（{preview.project_id.removeprefix('kproj_')[:8]}）的 {role}\n"
                    f"Project：{manifest}\n{preview.candidate_path}\n"
                    f"Asset ID：{preview.candidate.asset_id}\n操作：{preview.action}\n"
                    f"Context Revision：{preview.context_revision}\n不会复制资源、修改 Resident 或授予输入。"):
                self.project_status.appendPlainText(f"\n未登记：用户取消。\nProject：{manifest}\nRole：{role}\n本次未执行 Commit。")
                return
            stage = "Commit"
            if self.controller.koyori_project_manifest_path != manifest:
                raise ValueError("Project 已改变，请重新选择")
            if role != self.role.currentData() or role != self.project_role.currentData():
                raise ValueError("Blueprint 登记角色已改变，请重新选择。")
            result = commit_project_blueprint_authoring(manifest, role, confirmed_preview=preview)
            stage = "Owner 回读（已提交）"
            context = load_koyori_project_workbench_context(manifest)
            actual = context.role(role)
            if (actual.asset_id != result.asset_id or actual.status != "RESOLVED"
                    or not actual.exact_identity_verified or context.context_revision != result.context_revision):
                raise ValueError(f"KOYORI_PROJECT_BLUEPRINT_REGISTRATION_READBACK_UNCONFIRMED:"
                    f"asset={actual.asset_id}:status={actual.status}:context_revision={context.context_revision}"
                    f":expected_asset={result.asset_id}:expected_revision={result.context_revision}")
            self.refresh()
            self.project_status.appendPlainText(f"\n登记成功（Owner 回读）\nProject：{manifest}\n"
                f"Project ID：{context.project_id}\nRole：{role}\nAsset ID：{actual.asset_id}\n"
                f"Context Revision：{context.context_revision}\n最终状态：{actual.status}")
            self.project_changed.emit()
        except (ValueError, OSError) as exc:
            message = f"Project Blueprint 登记未完成 · 阶段：{stage}\n{type(exc).__name__}: {exc}"
            self.project_status.appendPlainText("\n" + message)
            raise ValueError(message) from exc

    def current_window_target_profile(self):
        snapshot = self.controller.window_target_status()
        if snapshot.get("status") != "BOUND_RESOLVED":
            raise ValueError("当前 Resident 窗口未解析为 BOUND_RESOLVED，请使用现有窗口绑定入口。")
        if not snapshot.get("active_profile") or not snapshot.get("repository", {}).get("path"):
            raise ValueError("当前绑定没有可用的持久 WindowTarget Profile 或 Repository 来源，请使用现有窗口绑定入口。")
        try:
            profile = WindowTargetProfile.from_dict(snapshot["active_profile"])
            repository = WindowTargetProfileRepository(snapshot["repository"]["path"])
            persisted = load_window_target_profile_descriptor(repository, profile.profile_id)
        except (ValueError, OSError) as exc:
            raise ValueError(f"持久 WindowTarget Profile 不可用，请使用现有窗口绑定入口。原因：{exc}") from exc
        lease = snapshot.get("runtime_lease", {})
        if (persisted != profile or repository.load()["revision"] != snapshot["profile_store_revision"]
            or snapshot["active_profile_id"] != profile.profile_id or lease.get("profile_id") != profile.profile_id
            or lease.get("profile_content_hash") != profile.content_hash):
            raise ValueError("Resident 与持久 WindowTarget Profile 身份、修订或来源不一致；Project 未修改，请核对现有窗口绑定入口。")
        return snapshot, profile, repository.path

    def register_window_target(self):
        manifest = self.controller.koyori_project_manifest_path
        if manifest is None:
            raise ValueError("未选择 Project；Resident 窗口绑定不受影响。")
        target, profile, repository_path = self.current_window_target_profile()
        context = load_koyori_project_workbench_context(manifest)
        project_name = load_project_context_store(manifest).manifest_document.manifest.display_name
        previous = context.role(ROLE_WINDOW_TARGET)
        if not self.confirm(f"仅登记 / 替换 Project {project_name}（{context.project_id.removeprefix('kproj_')[:8]}）的窗口关联：\n"
            f"当前窗口：{target['runtime_lease'].get('current_title', '')}\n"
            f"持久 Profile：{profile.display_name} / {profile.profile_id}\n"
            f"修订：{profile.profile_revision}\n内容身份：{profile.content_hash}\n来源：{repository_path}\n"
            f"原关联：{previous.asset_id or '未关联'}\n"
            "仅修改 Project 关联；不重新绑定 Resident、不修改观察配置、不授予输入。"):
            return
        if self.controller.koyori_project_manifest_path != manifest:
            raise ValueError("Project 已改变，请重新选择。")
        current, _, current_path = self.current_window_target_profile()
        keys = ("active_profile", "active_profile_id", "profile_store_revision", "binding_generation", "window_generation")
        if current_path != repository_path or any(target[k] != current[k] for k in keys):
            raise ValueError("当前 WindowTarget Profile 或窗口身份已改变，请重新确认。")
        adoption = adopt_window_target_profile(manifest, profile.to_dict(), repository_path=repository_path, replace_selection=True)
        actual = load_koyori_project_workbench_context(manifest).role(ROLE_WINDOW_TARGET)
        if actual.asset_id != adoption.asset_id or actual.status != "RESOLVED" or not actual.exact_identity_verified:
            raise ValueError("Project WindowTarget 登记回读未确认，请核对项目关联。")
        self.refresh()
        self.project_changed.emit()

    def apply(self):
        if self.role.currentData() != ROLE_OBSERVATION_BLUEPRINT:
            raise ValueError("Gameplay 请在原 Workbench 打开，使用正常运行入口与独立输入授权。")
        inspected = self.inspect()
        status = self.controller.observation_source_status(force_refresh=True)
        layers = status.get("observation_layer_paths", [])
        old_summary = self.current_observation_summary(status.get('source_blueprint_path'))
        if not self.confirm(f"完整替换当前 Resident 观察配置（不改 Project）：\n原蓝图：{status.get('source_blueprint_path')}\n原 ObserverProfile：{old_summary}\n原 Layers：{layers}\n新蓝图：{self.path.text()}\n新 ObserverProfile：{inspected.get('observer_profile_resource_id') or '无（capture-only）'}\n新 Layers：{self.selected_layers}\n仅配置；不抓帧、不授权输入。"):
            return
        result = self.controller.apply_saved_observation(source_blueprint_path=self.path.text(),
            expected_configuration_revision=status["configuration_revision"],
            expected_window_lease=status["window_target"].get("runtime_lease", {}),
            observation_layer_paths=self.selected_layers)
        self.refresh()
        if not result["ok"]:
            raise RuntimeError(result["reason"])

    def author(self, meter):
        provider, kind = self.provider.currentData()
        if meter:
            rgb = [int(x.strip()) for x in self.meter_rgb.text().split(",")]
            x, y, width, height = [int(x.strip()) for x in self.meter_region.text().split(",")]
            result = self.controller.author_gameplay_meter_observation_profile(provider_id=provider,
                measurement_key=self.meter_key.text(), target_rgb=rgb, tolerance=20,
                sample_region={"x": x, "y": y, "width": width, "height": height})
        else:
            result = self.controller.author_gameplay_observation_profile(provider_id=provider, source_kind=kind)
        self.role.setCurrentIndex(0)
        self.path.setText(result["blueprint_path"])
        self.selected_layers = []
        self.inspect()
