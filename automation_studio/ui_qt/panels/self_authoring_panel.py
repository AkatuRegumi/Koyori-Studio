from __future__ import annotations

"""Normal Qt workbench surface for Self-Authoring / Learning.

Phase 14D keeps the sealed backend boundary: this panel can request one
natural-language Goal authoring job, but it never interprets the Goal itself,
never mutates the active seed, and never executes the generated Blueprint.
"""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from automation_studio.self_authoring_ui_readiness import SelfAuthoringUiReadiness
from automation_studio.self_authoring_ui_learning import SelfAuthoringUiLearningStatus

SELF_AUTHORING_PANEL_CONTRACT = "self_authoring_workbench_goal_authoring_learning_panel_v0_4"


def _set_plain_text_keep_scroll(widget: QPlainTextEdit, text: str) -> None:
    if widget.toPlainText() == text:
        return
    vbar = widget.verticalScrollBar()
    old_v = int(vbar.value())
    widget.setPlainText(text)
    vbar.setValue(min(old_v, int(vbar.maximum())))


class SelfAuthoringPanel(QWidget):
    refresh_requested = Signal()
    environment_seed_requested = Signal()
    setup_resource_requested = Signal(str)
    goal_profile_requested = Signal()
    goal_authoring_requested = Signal(str, str)
    learning_refresh_requested = Signal()
    promotion_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SelfAuthoringPanel")
        self._readiness_ready = False
        self._authoring_busy = False
        self._promotion_busy = False
        self._learning_status: SelfAuthoringUiLearningStatus | None = None

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        scroll = QScrollArea(self)
        scroll.setObjectName("SelfAuthoringScrollArea")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer_layout.addWidget(scroll)

        content = QWidget(scroll)
        scroll.setWidget(content)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel("コヨリ · 自写蓝图")
        title.setObjectName("SelfAuthoringPanelTitle")
        title.setStyleSheet("font-weight: 700;")
        header.addWidget(title)
        header.addStretch(1)
        self.refresh_button = QPushButton("检查当前蓝图")
        self.refresh_button.setObjectName("SelfAuthoringReadinessRefreshButton")
        self.refresh_button.setToolTip("检查当前保存的蓝图是否已具备环境资源，能否用于让 コヨリ 生成新蓝图。")
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        header.addWidget(self.refresh_button)
        layout.addLayout(header)

        self.summary = QLabel(
            "输入自然语言目标即可生成标准蓝图，或将已实跑验证的精确版本显式晋升到已学能力库；均不会自动运行或按键。"
        )
        self.summary.setObjectName("SelfAuthoringReadinessSummary")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.project_label = QLabel("当前蓝图：尚未检查")
        self.project_label.setObjectName("SelfAuthoringReadinessProjectLabel")
        self.project_label.setWordWrap(True)
        layout.addWidget(self.project_label)

        self.status_label = QLabel("就绪状态：尚未检查（READINESS · NOT_CHECKED）")
        self.status_label.setObjectName("SelfAuthoringReadinessStatusLabel")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.quick_hint_label = QLabel(
            "提示：需要先打开一份已保存的环境种子蓝图（含目标窗口与采集等资源）才能生成新蓝图；如需补齐资源请展开下方高级配置。"
        )
        self.quick_hint_label.setObjectName("SelfAuthoringQuickHintLabel")
        self.quick_hint_label.setWordWrap(True)
        self.quick_hint_label.setStyleSheet("color: #8f9cad;")
        layout.addWidget(self.quick_hint_label)

        goal_title = QLabel("一、自然语言生成新蓝图")
        goal_title.setObjectName("SelfAuthoringGoalTitle")
        goal_title.setStyleSheet("font-weight: 700; margin-top: 4px;")
        layout.addWidget(goal_title)

        self.goal_text = QPlainTextEdit()
        self.goal_text.setObjectName("SelfAuthoringGoalText")
        self.goal_text.setPlaceholderText("例如：在目标窗口输入指定文本，然后确认目标状态真的发生变化。")
        self.goal_text.setMaximumBlockCount(64)
        self.goal_text.setMinimumHeight(82)
        self.goal_text.setMaximumHeight(130)
        self.goal_text.textChanged.connect(self._sync_author_button)
        layout.addWidget(self.goal_text)

        action_row = QHBoxLayout()
        action_row.addWidget(QLabel("语言"))
        self.locale_combo = QComboBox()
        self.locale_combo.setObjectName("SelfAuthoringGoalLocaleCombo")
        self.locale_combo.addItem("zh-CN")
        action_row.addWidget(self.locale_combo)
        action_row.addStretch(1)
        self.author_button = QPushButton("生成新的 Blueprint…")
        self.author_button.setObjectName("SelfAuthoringGoalAuthorButton")
        self.author_button.setToolTip("根据上方自然语言目标生成一份新的已保存蓝图文件（优先复用已学能力库），不会自动执行。")
        self.author_button.setEnabled(False)
        self.author_button.clicked.connect(self._emit_goal_authoring)
        action_row.addWidget(self.author_button)
        layout.addLayout(action_row)

        self.authoring_result_label = QLabel("生成状态：空闲（AUTHORING · IDLE）")
        self.authoring_result_label.setObjectName("SelfAuthoringGoalResultLabel")
        self.authoring_result_label.setWordWrap(True)
        layout.addWidget(self.authoring_result_label)

        learning_title_row = QHBoxLayout()
        learning_title = QLabel("二、学习证据与能力库晋升")
        learning_title.setObjectName("SelfAuthoringLearningTitle")
        learning_title.setStyleSheet("font-weight: 700; margin-top: 6px;")
        learning_title_row.addWidget(learning_title)
        learning_title_row.addStretch(1)
        self.learning_refresh_button = QPushButton("刷新学习状态")
        self.learning_refresh_button.setObjectName("SelfAuthoringLearningRefreshButton")
        self.learning_refresh_button.setToolTip("读取当前蓝图在正式运行后的真实效果证据与可晋升版本状态。")
        self.learning_refresh_button.clicked.connect(self.learning_refresh_requested.emit)
        learning_title_row.addWidget(self.learning_refresh_button)
        layout.addLayout(learning_title_row)

        self.learning_status_label = QLabel("学习状态：尚未检查（LEARNING · NOT_CHECKED）")
        self.learning_status_label.setObjectName("SelfAuthoringLearningStatusLabel")
        self.learning_status_label.setWordWrap(True)
        layout.addWidget(self.learning_status_label)

        promotion_row = QHBoxLayout()
        self.learning_revision_combo = QComboBox()
        self.learning_revision_combo.setObjectName("SelfAuthoringLearningRevisionCombo")
        self.learning_revision_combo.setToolTip("选择当前蓝图已记录的候选行为版本。")
        self.learning_revision_combo.currentIndexChanged.connect(self._sync_promotion_button)
        promotion_row.addWidget(self.learning_revision_combo, 1)
        self.promotion_button = QPushButton("显式晋升到 Learned Library")
        self.promotion_button.setObjectName("SelfAuthoringPromotionButton")
        self.promotion_button.setToolTip("将当前已保存且通过验证的精确版本人工晋升到已学能力库，供后续复用。")
        self.promotion_button.setEnabled(False)
        self.promotion_button.clicked.connect(self._emit_promotion)
        promotion_row.addWidget(self.promotion_button)
        layout.addLayout(promotion_row)

        self.promotion_result_label = QLabel("晋升状态：空闲（PROMOTION · IDLE）")
        self.promotion_result_label.setObjectName("SelfAuthoringPromotionResultLabel")
        self.promotion_result_label.setWordWrap(True)
        layout.addWidget(self.promotion_result_label)

        self.learning_details_toggle = QPushButton("▸ 查看学习证据明细")
        self.learning_details_toggle.setObjectName("SelfAuthoringLearningDetailsToggle")
        self.learning_details_toggle.setCheckable(True)
        self.learning_details_toggle.setChecked(False)
        self.learning_details_toggle.setToolTip("展开或收起当前蓝图的详细学习版本与效果证据记录。")
        layout.addWidget(self.learning_details_toggle)

        self.learning_text = QPlainTextEdit()
        self.learning_text.setObjectName("SelfAuthoringLearningDetails")
        self.learning_text.setReadOnly(True)
        self.learning_text.setMinimumHeight(130)
        self.learning_text.setMaximumHeight(190)
        self.learning_text.setPlainText(
            "正常执行后，终态效果证据与历史可靠性会投影到这里。\n"
            "只有当已保存蓝图与合格版本完全一致时，才会开放人工晋升按钮。"
        )
        self.learning_text.setVisible(False)
        self.learning_details_toggle.toggled.connect(self._toggle_learning_details)
        layout.addWidget(self.learning_text)

        self.setup_toggle_button = QPushButton("▸ 三、环境种子与资源配置（高级 · 折叠）")
        self.setup_toggle_button.setObjectName("SelfAuthoringSeedSetupToggle")
        self.setup_toggle_button.setCheckable(True)
        self.setup_toggle_button.setChecked(False)
        self.setup_toggle_button.setToolTip("展开以手动配置环境契约、目标适配器、窗口绑定与采集/输出资源，并查看完整就绪检查明细。")
        layout.addWidget(self.setup_toggle_button)

        self.setup_container = QWidget(content)
        self.setup_container.setObjectName("SelfAuthoringSeedSetupContainer")
        setup_layout = QVBoxLayout(self.setup_container)
        setup_layout.setContentsMargins(0, 4, 0, 0)
        setup_layout.setSpacing(6)

        setup_row = QHBoxLayout()
        self.environment_seed_button = QPushButton("配置 Seed Contract…")
        self.environment_seed_button.setObjectName("SelfAuthoringEnvironmentSeedButton")
        self.environment_seed_button.setToolTip("配置自写蓝图允许的动作边界与效果验证目标（仅写入蓝图资源，不自动运行）。")
        self.environment_seed_button.clicked.connect(self.environment_seed_requested.emit)
        setup_row.addWidget(self.environment_seed_button)
        self.goal_profile_button = QPushButton("添加目标适配器…")
        self.goal_profile_button.setObjectName("SelfAuthoringGoalProfileButton")
        self.goal_profile_button.setToolTip("添加自然语言目标适配器（Goal Adapter Profile），定义自然语言到候选能力的映射边界。")
        self.goal_profile_button.clicked.connect(self.goal_profile_requested.emit)
        setup_row.addWidget(self.goal_profile_button)
        setup_layout.addLayout(setup_row)

        resource_grid = QGridLayout()
        resource_grid.setSpacing(6)
        self.window_binding_button = QPushButton("目标窗口绑定…")
        self.window_binding_button.setObjectName("SelfAuthoringWindowBindingButton")
        self.window_binding_button.setToolTip("添加或配置目标窗口绑定资源（Window Binding）。")
        self.window_binding_button.clicked.connect(
            lambda: self.setup_resource_requested.emit("window_binding")
        )
        resource_grid.addWidget(self.window_binding_button, 0, 0)

        self.capture_source_button = QPushButton("画面采集源…")
        self.capture_source_button.setObjectName("SelfAuthoringCaptureSourceButton")
        self.capture_source_button.setToolTip("添加或配置画面采集源资源（Capture Source）。")
        self.capture_source_button.clicked.connect(
            lambda: self.setup_resource_requested.emit("capture_source")
        )
        resource_grid.addWidget(self.capture_source_button, 0, 1)

        self.capture_transport_button = QPushButton("采集通道…")
        self.capture_transport_button.setObjectName("SelfAuthoringCaptureTransportButton")
        self.capture_transport_button.setToolTip("添加或配置画面采集传输通道（Capture Transport）。")
        self.capture_transport_button.clicked.connect(
            lambda: self.setup_resource_requested.emit("capture_transport")
        )
        resource_grid.addWidget(self.capture_transport_button, 1, 0)

        self.observer_profile_button = QPushButton("观察器配置…")
        self.observer_profile_button.setObjectName("SelfAuthoringObserverProfileButton")
        self.observer_profile_button.setToolTip("添加或配置视觉/状态观察器方案（Observer Profile）。")
        self.observer_profile_button.clicked.connect(
            lambda: self.setup_resource_requested.emit("observer_profile")
        )
        resource_grid.addWidget(self.observer_profile_button, 1, 1)

        self.output_transport_button = QPushButton("输出通道…")
        self.output_transport_button.setObjectName("SelfAuthoringOutputTransportButton")
        self.output_transport_button.setToolTip("添加或配置键鼠输出传输通道（Output Transport）。")
        self.output_transport_button.clicked.connect(
            lambda: self.setup_resource_requested.emit("output_transport")
        )
        resource_grid.addWidget(self.output_transport_button, 2, 0)

        self.io_policy_button = QPushButton("受控输入策略…")
        self.io_policy_button.setObjectName("SelfAuthoringIoPolicyButton")
        self.io_policy_button.setToolTip("添加或配置受控桌面输入安全策略（Supervised Desktop I/O Policy）。")
        self.io_policy_button.clicked.connect(
            lambda: self.setup_resource_requested.emit("supervised_desktop_io_policy")
        )
        resource_grid.addWidget(self.io_policy_button, 2, 1)
        setup_layout.addLayout(resource_grid)

        self.setup_hint = QLabel(
            "以上按钮均复用标准蓝图资源编辑入口，只保存资源记录并放置对应节点，不会授予任何运行或真实输入权限。"
        )
        self.setup_hint.setObjectName("SelfAuthoringSeedSetupHint")
        self.setup_hint.setWordWrap(True)
        self.setup_hint.setStyleSheet("color: #8f9cad;")
        setup_layout.addWidget(self.setup_hint)

        self.checks_text = QPlainTextEdit()
        self.checks_text.setObjectName("SelfAuthoringReadinessChecks")
        self.checks_text.setReadOnly(True)
        self.checks_text.setMinimumHeight(140)
        self.checks_text.setPlainText(
            "打开一个已保存的环境种子蓝图后，点击右上角“检查当前蓝图”。\n\n"
            "工作边界：\n"
            "  当前蓝图 = 显式保存的环境种子\n"
            "  目标适配器 = 自然语言候选边界\n"
            "  能力发现 = 仅检索已注册能力\n"
            "  输出产物 = 标准已保存 Blueprint v2 文件\n"
            "  运行与输入 = 仍需在工作台中人工显式启动。"
        )
        setup_layout.addWidget(self.checks_text, 1)
        self.setup_container.setVisible(False)
        self.setup_toggle_button.toggled.connect(self._toggle_setup_container)
        layout.addWidget(self.setup_container)

        footer = QLabel(
            "流程：Goal → Adapter/Admission → Capability Discovery → 优先复用已学能力库 / 自写新蓝图。"
            "运行、真实输入与能力晋升均由人工显式确认，绝不自动触发。"
        )
        footer.setObjectName("SelfAuthoringReadinessBoundaryLabel")
        footer.setWordWrap(True)
        footer.setStyleSheet("color: #8f9cad;")
        layout.addWidget(footer)
        layout.addStretch(1)

    def _toggle_learning_details(self, expanded: bool) -> None:
        self.learning_text.setVisible(bool(expanded))
        self.learning_details_toggle.setText(
            "▾ 收起学习证据明细" if expanded else "▸ 查看学习证据明细"
        )

    def _toggle_setup_container(self, expanded: bool) -> None:
        self.setup_container.setVisible(bool(expanded))
        self.setup_toggle_button.setText(
            "▾ 三、环境种子与资源配置（高级 · 已展开）"
            if expanded
            else "▸ 三、环境种子与资源配置（高级 · 折叠）"
        )

    def _sync_author_button(self) -> None:
        self.author_button.setEnabled(
            self._readiness_ready
            and not self._authoring_busy
            and bool(self.goal_text.toPlainText().strip())
        )

    def _sync_promotion_button(self) -> None:
        revision_id = str(self.learning_revision_combo.currentData() or "").strip()
        ready = False
        if revision_id and self._learning_status is not None:
            ready = any(
                item.behavior_revision_id == revision_id and item.promotion_ready
                for item in self._learning_status.revisions
            )
        self.promotion_button.setEnabled(
            ready and not self._authoring_busy and not self._promotion_busy
        )

    def _emit_promotion(self) -> None:
        revision_id = str(self.learning_revision_combo.currentData() or "").strip()
        if revision_id and self.promotion_button.isEnabled():
            self.promotion_requested.emit(revision_id)

    def _emit_goal_authoring(self) -> None:
        text = self.goal_text.toPlainText().strip()
        locale = self.locale_combo.currentText().strip()
        if text and locale and self._readiness_ready and not self._authoring_busy:
            self.goal_authoring_requested.emit(text, locale)

    def set_authoring_busy(self, busy: bool) -> None:
        self._authoring_busy = bool(busy)
        self.refresh_button.setEnabled(not self._authoring_busy)
        for button in (
            self.environment_seed_button,
            self.goal_profile_button,
            self.window_binding_button,
            self.capture_source_button,
            self.capture_transport_button,
            self.observer_profile_button,
            self.output_transport_button,
            self.io_policy_button,
        ):
            button.setEnabled(not self._authoring_busy)
        self.goal_text.setReadOnly(self._authoring_busy)
        self.locale_combo.setEnabled(not self._authoring_busy)
        self.learning_refresh_button.setEnabled(not self._authoring_busy and not self._promotion_busy)
        self.learning_revision_combo.setEnabled(not self._authoring_busy and not self._promotion_busy)
        if self._authoring_busy:
            self.authoring_result_label.setText("生成状态：正在生成新蓝图（AUTHORING · WORKING）")
        self._sync_author_button()
        self._sync_promotion_button()

    def set_promotion_busy(self, busy: bool) -> None:
        self._promotion_busy = bool(busy)
        self.learning_refresh_button.setEnabled(not self._promotion_busy and not self._authoring_busy)
        self.learning_revision_combo.setEnabled(not self._promotion_busy and not self._authoring_busy)
        if self._promotion_busy:
            self.promotion_result_label.setText("晋升状态：正在写入已学能力库（PROMOTION · WORKING）")
        self._sync_promotion_button()

    def set_promotion_result(self, *, ok: bool, detail: str) -> None:
        prefix = "晋升状态：已完成（PROMOTION · CREATED）" if ok else "晋升状态：失败（PROMOTION · FAILED）"
        self.promotion_result_label.setText(f"{prefix}\n{detail}")

    def set_authoring_result(self, *, ok: bool, detail: str) -> None:
        prefix = "生成状态：已生成（AUTHORING · CREATED）" if ok else "生成状态：失败（AUTHORING · FAILED）"
        self.authoring_result_label.setText(f"{prefix}\n{detail}")

    def set_learning_status(self, status: SelfAuthoringUiLearningStatus) -> None:
        self._learning_status = status
        previous = str(self.learning_revision_combo.currentData() or "").strip()
        self.learning_revision_combo.blockSignals(True)
        self.learning_revision_combo.clear()
        for item in status.revisions:
            suffix = []
            if item.matches_current_saved_blueprint:
                suffix.append("当前文件")
            if item.already_promoted:
                suffix.append("已入库")
            label = f"{item.status} · {item.verified_success_count}成功/{item.verified_failure_count}失败 · {item.behavior_revision_id[-12:]}"
            if suffix:
                label += " · " + "/".join(suffix)
            self.learning_revision_combo.addItem(label, item.behavior_revision_id)
        if previous:
            for index in range(self.learning_revision_combo.count()):
                if str(self.learning_revision_combo.itemData(index) or "") == previous:
                    self.learning_revision_combo.setCurrentIndex(index)
                    break
        if self.learning_revision_combo.currentIndex() < 0 and self.learning_revision_combo.count():
            self.learning_revision_combo.setCurrentIndex(0)
        self.learning_revision_combo.blockSignals(False)

        library = dict(status.library or {})
        if not bool(library.get("ok", True)):
            library_state = f"已阻断 · {library.get('error_code', '-') or '-'}"
        else:
            library_state = (
                f"可用 {int(library.get('usable_entry_count', 0) or 0)} / "
                f"总计 {int(library.get('entry_count', 0) or 0)}"
            )
        if not status.applicable:
            self.learning_status_label.setText(f"学习状态：不适用（LEARNING · N/A） · 能力库 {library_state}")
        elif status.promotion_ready_revision_ids:
            self.learning_status_label.setText(
                f"学习状态：可显式晋升（ELIGIBLE_FOR_EXPLICIT_PROMOTION） · 能力库 {library_state}"
            )
        elif any(item.already_promoted and item.matches_current_saved_blueprint for item in status.revisions):
            self.learning_status_label.setText(f"学习状态：已晋升（LEARNING · PROMOTED） · 能力库 {library_state}")
        else:
            self.learning_status_label.setText(f"学习状态：证据收集中（LEARNING · NOT_READY） · 能力库 {library_state}")

        lines = [
            f"目标 ID：{status.goal_id or '-'}",
            f"环境契约：{status.environment_contract_id or '-'}",
            f"学习作用域：{status.learning_scope_id or '-'}",
            f"当前蓝图 SHA：{status.current_blueprint_sha256 or '-'}",
            f"目录版本：{status.current_catalog_revision or '-'}",
            f"已验证证据：{status.verified_evidence_count} · 合格版本：{status.eligible_revision_count}",
            f"能力库目录：{library.get('root', '-') or '-'}",
            f"能力库状态：{library_state}",
            "",
        ]
        if not status.revisions:
            lines.append(status.detail or "当前蓝图尚无可归属的学习版本。")
        for item in status.revisions:
            lines.append(
                f"[{item.status}] {item.behavior_revision_id} · 成功={item.verified_success_count} "
                f"失败={item.verified_failure_count} · 匹配当前文件={item.matches_current_saved_blueprint} "
                f"已晋升={item.already_promoted}"
            )
            if item.reasons:
                lines.append("    " + ", ".join(item.reasons))
        lines.append("")
        lines.append("权限边界：仅做证据投影与人工显式晋升；无自动运行、无自动输入、无自动晋升。")
        _set_plain_text_keep_scroll(self.learning_text, "\n".join(lines))
        self._sync_promotion_button()

    def set_readiness(self, readiness: SelfAuthoringUiReadiness) -> None:
        path = readiness.project_path or "<内存 / 未保存>"
        dirty = " · 未保存修改" if readiness.dirty else ""
        self.project_label.setText(f"当前蓝图：{readiness.project_name}{dirty}\n{path}")
        self._readiness_ready = bool(readiness.ready)
        self.status_label.setText(
            "就绪状态：可生成新蓝图（READY_FOR_GOAL_AUTHORING）"
            if readiness.ready
            else "就绪状态：待补齐环境配置（NEEDS_SETUP）"
        )
        missing_count = sum(1 for item in readiness.checks if not item.ok)
        if readiness.ready:
            self.quick_hint_label.setText("当前环境种子已就绪：可直接在下方输入自然语言目标并点击「生成新的 Blueprint…」。")
        elif not readiness.project_path:
            self.quick_hint_label.setText(
                f"当前蓝图尚未保存（缺 {missing_count} 项检查）。请先保存蓝图，或展开下方「环境种子与资源配置」查看缺失项。"
            )
        else:
            self.quick_hint_label.setText(
                f"当前蓝图还差 {missing_count} 项前置环境检查；可展开下方「环境种子与资源配置」补齐后再生成。"
            )

        previous_locale = self.locale_combo.currentText().strip()
        locales = list(readiness.allowed_locales) or ["zh-CN"]
        self.locale_combo.blockSignals(True)
        self.locale_combo.clear()
        self.locale_combo.addItems(locales)
        if previous_locale in locales:
            self.locale_combo.setCurrentText(previous_locale)
        self.locale_combo.blockSignals(False)

        lines: list[str] = []
        for item in readiness.checks:
            marker = "通过" if item.ok else "缺失"
            lines.append(f"[{marker}] {item.label}")
            if item.detail:
                lines.append(f"    {item.detail}")
        lines.extend(
            [
                "",
                f"环境契约 (Environment Contract): {readiness.environment_contract_id or '-'}",
                f"目标适配器 (Goal Adapter Profile): {readiness.goal_adapter_profile_id or '-'}",
                f"适配模式: {readiness.goal_adapter_mode or '-'}",
                f"允许语言: {', '.join(readiness.allowed_locales) or '-'}",
                f"能力目录: {readiness.capability_descriptor_count} 项",
                f"目录版本: {readiness.capability_catalog_revision or '-'}",
                f"选定动作: {readiness.selected_action_spec_id or '-'} -> {readiness.selected_action_runtime_op or '-'}",
                f"必需资源: {', '.join(readiness.required_resource_types) or '-'}",
                f"缺失资源: {', '.join(readiness.missing_resource_types) or '-'}",
                "",
                "Readiness authority: projection only; 仅做只读检查，不授予运行、输入或晋升权限。",
            ]
        )
        _set_plain_text_keep_scroll(self.checks_text, "\n".join(lines))
        self._sync_author_button()


__all__ = ["SelfAuthoringPanel", "SELF_AUTHORING_PANEL_CONTRACT"]
