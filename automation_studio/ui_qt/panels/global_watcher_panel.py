from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from automation_studio.blueprint_v2 import BlueprintV2Project
from automation_studio.global_watcher_contract import (
    GLOBAL_WATCHER_CONTRACT,
    build_watcher_service_plan,
    validate_global_watcher_definitions,
)
from automation_studio.nodes.registry import NodeRegistry

GLOBAL_WATCHER_PANEL_CONTRACT = "global_watcher_panel_v0_1"
GLOBAL_WATCHER_SIDEBAR_NAVIGATION_CONTRACT = "global_watcher_sidebar_navigation_v0_1"


class GlobalWatcherPanel(QWidget):
    """Project-level Global Watcher editor with list/editor sidebar navigation.

    V4.34.3.3.1 keeps the contract-only scheduler boundary from V4.34.3, but
    replaces the cramped list+form split view with two deterministic pages:
    a searchable scrollable watcher list and a separately scrollable editor.
    """

    add_requested = Signal()
    duplicate_requested = Signal(str)
    delete_requested = Signal(str)
    update_requested = Signal(str, dict)
    focus_node_requested = Signal(str)
    scheduler_setting_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("GlobalWatcherPanel")
        self.setProperty("sidebar_navigation_contract", GLOBAL_WATCHER_SIDEBAR_NAVIGATION_CONTRACT)
        self.project: BlueprintV2Project | None = None
        self.registry: NodeRegistry | None = None
        self._selected_watcher_id = ""
        self._loading = False
        self._issue_codes_by_id: dict[str, list[str]] = {}

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(6, 6, 6, 6)
        root_layout.setSpacing(0)

        self.pages = QStackedWidget(self)
        self.pages.setObjectName("GlobalWatcherSidebarPages")
        self.list_page = self._build_list_page()
        self.editor_page = self._build_editor_page()
        self.pages.addWidget(self.list_page)
        self.pages.addWidget(self.editor_page)
        root_layout.addWidget(self.pages, 1)

        self._set_editor_enabled(False)
        self.show_list_page()

    def _build_list_page(self) -> QWidget:
        page = QWidget(self)
        page.setObjectName("GlobalWatcherListPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        header = QHBoxLayout()
        title = QLabel("全局监视器")
        title.setObjectName("GlobalWatcherPageTitle")
        self.add_btn = QPushButton("＋ 新增")
        self.add_btn.clicked.connect(self.add_requested.emit)
        header.addWidget(title, 1)
        header.addWidget(self.add_btn, 0)
        layout.addLayout(header)

        notice = QLabel(
            "Global Watcher Scheduler 已可生产启用，但默认关闭；启用后只在本次 Runtime Run 内"
            "以 run-owned cooperative 方式推进，不创建后台线程。"
        )
        notice.setWordWrap(True)
        notice.setObjectName("GlobalWatcherContractNotice")
        notice.setToolTip(GLOBAL_WATCHER_CONTRACT)
        layout.addWidget(notice)

        self.scheduler_enabled_check = QCheckBox("随 Runtime Run 启用 Global Watcher Scheduler")
        self.scheduler_enabled_check.setObjectName("GlobalWatcherSchedulerEnabled")
        self.scheduler_enabled_check.setToolTip("显式项目级开关；Runner 仍会执行独立 feature gate 与 fail-closed 校验。")
        self.scheduler_enabled_check.toggled.connect(self._on_scheduler_setting_toggled)
        layout.addWidget(self.scheduler_enabled_check)

        search_row = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("GlobalWatcherSearch")
        self.search_edit.setPlaceholderText("搜索名称、观察节点、目标节点……")
        self.search_edit.textChanged.connect(self._on_filter_changed)
        self.filter_combo = QComboBox()
        self.filter_combo.setObjectName("GlobalWatcherFilter")
        self.filter_combo.addItem("全部", "all")
        self.filter_combo.addItem("仅启用", "enabled")
        self.filter_combo.addItem("仅错误", "issues")
        self.filter_combo.currentIndexChanged.connect(self._on_filter_changed)
        search_row.addWidget(self.search_edit, 1)
        search_row.addWidget(self.filter_combo, 0)
        layout.addLayout(search_row)

        self.watcher_list = QListWidget()
        self.watcher_list.setObjectName("GlobalWatcherCardList")
        self.watcher_list.setAlternatingRowColors(False)
        self.watcher_list.setUniformItemSizes(False)
        self.watcher_list.itemClicked.connect(self._on_list_item_clicked)
        self.watcher_list.itemDoubleClicked.connect(self._on_list_item_double_clicked)
        layout.addWidget(self.watcher_list, 1)

        buttons = QHBoxLayout()
        self.duplicate_btn = QPushButton("复制")
        self.delete_btn = QPushButton("删除")
        self.edit_btn = QPushButton("编辑")
        self.duplicate_btn.setEnabled(False)
        self.delete_btn.setEnabled(False)
        self.edit_btn.setEnabled(False)
        self.duplicate_btn.clicked.connect(self._emit_duplicate)
        self.delete_btn.clicked.connect(self._emit_delete)
        self.edit_btn.clicked.connect(self._open_selected_editor)
        buttons.addWidget(self.edit_btn)
        buttons.addWidget(self.duplicate_btn)
        buttons.addWidget(self.delete_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.list_summary = QLabel("未加载蓝图。")
        self.list_summary.setObjectName("GlobalWatcherListSummary")
        self.list_summary.setWordWrap(True)
        layout.addWidget(self.list_summary)
        return page

    def _build_editor_page(self) -> QWidget:
        page = QWidget(self)
        page.setObjectName("GlobalWatcherEditorPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        header = QHBoxLayout()
        self.back_btn = QPushButton("‹ 返回列表")
        self.back_btn.setObjectName("GlobalWatcherBackButton")
        self.back_btn.clicked.connect(self.show_list_page)
        self.editor_title = QLabel("编辑全局监视器")
        self.editor_title.setObjectName("GlobalWatcherPageTitle")
        self.apply_btn = QPushButton("应用修改")
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(self._emit_update)
        header.addWidget(self.back_btn, 0)
        header.addWidget(self.editor_title, 1)
        header.addWidget(self.apply_btn, 0)
        layout.addLayout(header)

        scroll = QScrollArea(page)
        scroll.setObjectName("GlobalWatcherEditorScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        editor_host = QWidget(scroll)
        editor_layout = QVBoxLayout(editor_host)
        editor_layout.setContentsMargins(2, 2, 8, 8)
        editor_layout.setSpacing(8)

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)

        self.enabled = QCheckBox("启用")
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("例如：全局断线提示")
        self.watch_node_combo = QComboBox()
        self.watch_node_combo.setEditable(False)
        self.action_combo = QComboBox()
        self.action_combo.addItem("发布 DetectionBus 事件", "publish_event")
        self.action_combo.addItem("条件任务安全交接", "handoff")
        self.action_combo.addItem("旧实验跳转（普通运行不支持）", "jump")
        self.target_node_combo = QComboBox()
        self.target_node_combo.setEditable(False)

        self.priority_spin = QSpinBox()
        self.priority_spin.setRange(0, 100)
        self.priority_spin.setValue(50)
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(50, 3_600_000)
        self.interval_spin.setSuffix(" ms")
        self.interval_spin.setValue(300)
        self.stable_hits_spin = QSpinBox()
        self.stable_hits_spin.setRange(1, 10_000)
        self.stable_hits_spin.setValue(1)
        self.cooldown_spin = QSpinBox()
        self.cooldown_spin.setRange(0, 86_400_000)
        self.cooldown_spin.setSuffix(" ms")
        self.cooldown_spin.setValue(2000)
        self.rearm_check = QCheckBox("目标消失后重新武装")
        self.rearm_check.setChecked(True)
        self.max_age_spin = QSpinBox()
        self.max_age_spin.setRange(0, 86_400_000)
        self.max_age_spin.setSuffix(" ms")
        self.max_age_spin.setValue(1000)
        self.startup_combo = QComboBox()
        self.startup_combo.addItem("随 Runtime Run 启动", "with_run")
        self.startup_combo.addItem("手动启动（未来）", "manual")
        self.scope_edit = QLineEdit("global")
        self.scope_edit.setToolTip("交接可使用阶段 scope 或 global。发布事件仅使用 global。")
        self.note_edit = QPlainTextEdit()
        self.note_edit.setPlaceholderText("用途、事件含义、恢复策略等说明……")
        self.note_edit.setMinimumHeight(110)

        form.addRow("状态", self.enabled)
        form.addRow("名称", self.name_edit)
        form.addRow("观察节点", self.watch_node_combo)
        form.addRow("作用域", self.scope_edit)
        form.addRow("动作", self.action_combo)
        form.addRow("目标节点", self.target_node_combo)
        form.addRow("优先级", self.priority_spin)
        form.addRow("轮询间隔", self.interval_spin)
        form.addRow("稳定命中", self.stable_hits_spin)
        form.addRow("冷却", self.cooldown_spin)
        form.addRow("重新武装", self.rearm_check)
        form.addRow("事件最大年龄", self.max_age_spin)
        form.addRow("启动策略", self.startup_combo)
        form.addRow("备注", self.note_edit)
        editor_layout.addLayout(form)

        editor_buttons = QHBoxLayout()
        self.focus_btn = QPushButton("定位观察节点")
        self.editor_duplicate_btn = QPushButton("复制")
        self.editor_delete_btn = QPushButton("删除")
        self.focus_btn.setEnabled(False)
        self.editor_duplicate_btn.setEnabled(False)
        self.editor_delete_btn.setEnabled(False)
        self.focus_btn.clicked.connect(self._emit_focus)
        self.editor_duplicate_btn.clicked.connect(self._emit_duplicate)
        self.editor_delete_btn.clicked.connect(self._emit_delete)
        editor_buttons.addWidget(self.focus_btn)
        editor_buttons.addStretch(1)
        editor_buttons.addWidget(self.editor_duplicate_btn)
        editor_buttons.addWidget(self.editor_delete_btn)
        editor_layout.addLayout(editor_buttons)

        self.contract_summary = QPlainTextEdit()
        self.contract_summary.setObjectName("GlobalWatcherContractSummary")
        self.contract_summary.setReadOnly(True)
        self.contract_summary.setMaximumHeight(105)
        editor_layout.addWidget(self.contract_summary)
        editor_layout.addStretch(1)
        scroll.setWidget(editor_host)
        layout.addWidget(scroll, 1)
        return page

    def set_project(self, project: BlueprintV2Project, registry: NodeRegistry) -> None:
        previous_id = self._selected_watcher_id
        was_editor = self.pages.currentWidget() is self.editor_page
        self.project = project
        self.registry = registry
        self._reload_node_choices()
        self.refresh(select_id=previous_id)
        if was_editor and previous_id and self._find_watcher(previous_id) is not None:
            self.select_watcher(previous_id, open_editor=True)
        else:
            self.show_list_page()

    def refresh(self, *, select_id: str = "") -> None:
        previous_id = select_id or self._selected_watcher_id
        self._selected_watcher_id = ""
        self._set_editor_enabled(False)
        self.watcher_list.clear()
        self._issue_codes_by_id = {}
        if self.project is None or self.registry is None:
            self.list_summary.setText("未加载蓝图。")
            self.contract_summary.setPlainText("未加载蓝图。")
            self.show_list_page()
            return

        report = validate_global_watcher_definitions(self.project, self.registry)
        for issue in report.issues:
            self._issue_codes_by_id.setdefault(issue.watcher_id, []).append(issue.code)

        plan = build_watcher_service_plan(self.project, self.registry)
        self.scheduler_enabled_check.blockSignals(True)
        self.scheduler_enabled_check.setChecked(bool(plan.scheduler_enabled))
        self.scheduler_enabled_check.blockSignals(False)
        scheduler_text = "已配置随运行启动" if plan.scheduler_enabled else "项目开关关闭"
        summary = (
            f"共 {len(self.project.watchers)} 个 · 启用 {plan.enabled_count} 个 · "
            f"错误 {len(report.errors)} · 警告 {len(report.warnings)} · Scheduler {scheduler_text}"
        )
        self.list_summary.setText(summary)
        self.contract_summary.setPlainText(
            "Global Watcher Contract v0.1\n"
            f"定义={len(self.project.watchers)} 启用={plan.enabled_count} 有效={plan.valid_count}\n"
            f"错误={len(report.errors)} 警告={len(report.warnings)}\n"
            f"Scheduler={plan.scheduler_status}（run-owned cooperative，无后台线程）"
        )
        self._rebuild_list(select_id=previous_id)

    def selected_watcher_id(self) -> str:
        return self._selected_watcher_id

    def select_watcher(self, watcher_id: str, *, open_editor: bool = True) -> None:
        watcher = self._find_watcher(watcher_id)
        if watcher is None:
            return
        self._selected_watcher_id = watcher_id
        self._load_watcher(watcher)
        self._sync_list_selection(watcher_id)
        self._sync_selection_buttons()
        if open_editor:
            self.show_editor_page()

    def show_list_page(self) -> None:
        self.pages.setCurrentWidget(self.list_page)
        self.search_edit.setFocus(Qt.OtherFocusReason)

    def show_editor_page(self) -> None:
        if not self._selected_watcher_id:
            return
        self.pages.setCurrentWidget(self.editor_page)
        self.name_edit.setFocus(Qt.OtherFocusReason)

    def _rebuild_list(self, *, select_id: str = "") -> None:
        self.watcher_list.clear()
        if self.project is None:
            return
        query = self.search_edit.text().strip().casefold()
        mode = str(self.filter_combo.currentData() or "all")
        for watcher in self.project.watchers:
            issue_codes = self._issue_codes_by_id.get(watcher.id, [])
            if mode == "enabled" and not watcher.enabled:
                continue
            if mode == "issues" and not issue_codes:
                continue
            haystack = " ".join(
                [str(watcher.id or ""), str(watcher.name or ""), str(watcher.watch_node or ""), str(watcher.action or ""), str(watcher.target_node or "")]
            ).casefold()
            if query and query not in haystack:
                continue
            action_text = {
                "publish_event": "发布事件",
                "handoff": f"安全交接 → {watcher.target_node or '未设置'}",
                "jump": f"旧实验跳转 → {watcher.target_node or '未设置'}",
            }.get(watcher.action, watcher.action)
            state = "✓" if watcher.enabled else "○"
            issue_text = f" · ⚠ {len(issue_codes)}" if issue_codes else ""
            text = (
                f"{state} {watcher.name or watcher.id}{issue_text}\n"
                f"{watcher.watch_node or '<未绑定>'} · {action_text}\n"
                f"P{watcher.priority} · {watcher.interval_ms} ms · 冷却 {watcher.cooldown_ms} ms"
            )
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, watcher.id)
            item.setSizeHint(QSize(0, 70))
            if issue_codes:
                item.setToolTip(" / ".join(issue_codes))
            self.watcher_list.addItem(item)
        if select_id and self._find_watcher(select_id) is not None:
            self._selected_watcher_id = select_id
        self._sync_list_selection(select_id)
        self._sync_selection_buttons()

    def _sync_list_selection(self, watcher_id: str) -> None:
        for index in range(self.watcher_list.count()):
            item = self.watcher_list.item(index)
            if str(item.data(Qt.UserRole) or "") == watcher_id:
                self.watcher_list.blockSignals(True)
                self.watcher_list.setCurrentItem(item)
                self.watcher_list.blockSignals(False)
                return

    def _sync_selection_buttons(self) -> None:
        enabled = bool(self._selected_watcher_id)
        self.edit_btn.setEnabled(enabled)
        self.duplicate_btn.setEnabled(enabled)
        self.delete_btn.setEnabled(enabled)
        self.editor_duplicate_btn.setEnabled(enabled)
        self.editor_delete_btn.setEnabled(enabled)

    def _on_scheduler_setting_toggled(self, checked: bool) -> None:
        if self._loading or self.project is None:
            return
        self.scheduler_setting_changed.emit(bool(checked))

    def _on_filter_changed(self, *_args) -> None:
        self._rebuild_list(select_id=self._selected_watcher_id)

    def _on_list_item_clicked(self, item: QListWidgetItem) -> None:
        watcher_id = str(item.data(Qt.UserRole) or "")
        if watcher_id:
            self.select_watcher(watcher_id, open_editor=True)

    def _on_list_item_double_clicked(self, item: QListWidgetItem) -> None:
        watcher_id = str(item.data(Qt.UserRole) or "")
        watcher = self._find_watcher(watcher_id)
        if watcher is not None and watcher.watch_node:
            self.focus_node_requested.emit(watcher.watch_node)

    def _open_selected_editor(self) -> None:
        if self._selected_watcher_id:
            self.show_editor_page()

    def _find_watcher(self, watcher_id: str) -> Any | None:
        if self.project is None:
            return None
        return next((item for item in self.project.watchers if item.id == watcher_id), None)

    def _reload_node_choices(self) -> None:
        self.watch_node_combo.clear()
        self.target_node_combo.clear()
        self.watch_node_combo.addItem("<请选择 watcher.* 节点>", "")
        self.target_node_combo.addItem("<无目标>", "")
        if self.project is None or self.registry is None:
            return
        for node in sorted(self.project.nodes, key=lambda item: (item.title or item.id, item.id)):
            label = f"{node.title or node.id} [{node.id}]"
            self.target_node_combo.addItem(label, node.id)
            if not self.registry.has(node.spec):
                continue
            spec = self.registry.get(node.spec)
            tags = set(getattr(spec, "role_tags", []) or [])
            task_type = str(getattr(getattr(spec, "runtime", None), "task_type", "") or "")
            if "watcher" in tags or task_type == "watcher":
                self.watch_node_combo.addItem(label, node.id)

    def _load_watcher(self, watcher: Any) -> None:
        self._loading = True
        try:
            self._set_editor_enabled(True)
            self.editor_title.setText(str(watcher.name or watcher.id))
            self.enabled.setChecked(bool(watcher.enabled))
            self.name_edit.setText(str(watcher.name or ""))
            self._set_combo_data(self.watch_node_combo, str(watcher.watch_node or ""))
            self._set_combo_data(self.action_combo, str(watcher.action or "publish_event"))
            self.scope_edit.setText(watcher.scope)
            self._set_combo_data(self.target_node_combo, str(watcher.target_node or ""))
            self.priority_spin.setValue(int(watcher.priority))
            self.interval_spin.setValue(int(getattr(watcher, "interval_ms", 300)))
            self.stable_hits_spin.setValue(int(getattr(watcher, "stable_hits", 1)))
            self.cooldown_spin.setValue(int(getattr(watcher, "cooldown_ms", 2000)))
            self.rearm_check.setChecked(bool(getattr(watcher, "rearm_on_disappear", True)))
            self.max_age_spin.setValue(int(getattr(watcher, "max_event_age_ms", 1000)))
            self._set_combo_data(self.startup_combo, str(getattr(watcher, "startup_policy", "with_run")))
            self.note_edit.setPlainText(str(watcher.note or ""))
            self.focus_btn.setEnabled(bool(watcher.watch_node))
        finally:
            self._loading = False

    def _set_editor_enabled(self, enabled: bool) -> None:
        for widget in (
            self.enabled,
            self.name_edit,
            self.watch_node_combo,
            self.action_combo,
            self.scope_edit,
            self.target_node_combo,
            self.priority_spin,
            self.interval_spin,
            self.stable_hits_spin,
            self.cooldown_spin,
            self.rearm_check,
            self.max_age_spin,
            self.startup_combo,
            self.note_edit,
        ):
            widget.setEnabled(enabled)
        active = enabled and bool(self._selected_watcher_id)
        self.apply_btn.setEnabled(active)
        self.focus_btn.setEnabled(active and bool(self.watch_node_combo.currentData()))
        self._sync_selection_buttons()

    @staticmethod
    def _set_combo_data(combo: QComboBox, value: str) -> None:
        index = combo.findData(value)
        combo.setCurrentIndex(index if index >= 0 else 0)

    def _emit_update(self) -> None:
        watcher_id = self._selected_watcher_id
        if not watcher_id:
            return
        payload = {
            "enabled": self.enabled.isChecked(),
            "name": self.name_edit.text().strip(),
            "watch_node": str(self.watch_node_combo.currentData() or ""),
            "scope": self.scope_edit.text().strip(),
            "action": str(self.action_combo.currentData() or "publish_event"),
            "target_node": str(self.target_node_combo.currentData() or ""),
            "priority": self.priority_spin.value(),
            "interval_ms": self.interval_spin.value(),
            "stable_hits": self.stable_hits_spin.value(),
            "cooldown_ms": self.cooldown_spin.value(),
            "rearm_on_disappear": self.rearm_check.isChecked(),
            "max_event_age_ms": self.max_age_spin.value(),
            "startup_policy": str(self.startup_combo.currentData() or "with_run"),
            "note": self.note_edit.toPlainText(),
        }
        self.update_requested.emit(watcher_id, payload)

    def _emit_duplicate(self) -> None:
        if self._selected_watcher_id:
            self.duplicate_requested.emit(self._selected_watcher_id)

    def _emit_delete(self) -> None:
        if self._selected_watcher_id:
            self.delete_requested.emit(self._selected_watcher_id)

    def _emit_focus(self) -> None:
        node_id = str(self.watch_node_combo.currentData() or "")
        if node_id:
            self.focus_node_requested.emit(node_id)


__all__ = [
    "GlobalWatcherPanel",
    "GLOBAL_WATCHER_PANEL_CONTRACT",
    "GLOBAL_WATCHER_SIDEBAR_NAVIGATION_CONTRACT",
]
