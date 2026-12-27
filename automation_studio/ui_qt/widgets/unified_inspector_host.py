from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..failure_evidence_drilldown import FailureEvidenceDrilldownSnapshot
from ..unified_inspector import (
    InspectorTargetIdentity,
    UnifiedInspectorProjection,
)
from .failure_evidence_drilldown_panel import FailureEvidenceDrilldownPanel

UNIFIED_INSPECTOR_HOST_CONTRACT = (
    "scene_first_one_target_identity_existing_readonly_provider_host_v0_2"
)


class UnifiedInspectorHost(QFrame):
    """Single navigation host for existing Inspector/diagnostic providers.

    The host owns no Blueprint, Trace, Topology, Evidence or runtime state.  It
    renders immutable target identities and asks MainWindow to open the existing
    provider selected by each identity.  The existing failure/evidence panel is
    embedded unchanged as one provider rather than copied.
    """

    target_requested = Signal(object)
    failure_jump_requested = Signal(object)
    close_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("UnifiedInspectorHost")
        self.setAccessibleName("统一 Inspector")
        self.setFrameShape(QFrame.StyledPanel)
        self.setMinimumWidth(350)
        self.setMaximumWidth(500)
        self._projection: UnifiedInspectorProjection | None = None
        self._target_buttons: list[QPushButton] = []
        self._active_target: InspectorTargetIdentity | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        header = QHBoxLayout()
        self.title_label = QLabel("统一 Inspector", self)
        self.title_label.setObjectName("UnifiedInspectorTitle")
        header.addWidget(self.title_label, 1)
        self.provider_badge = QLabel("CONTEXT", self)
        self.provider_badge.setObjectName("UnifiedInspectorProviderBadge")
        header.addWidget(self.provider_badge, 0)
        self.close_button = QPushButton("×", self)
        self.close_button.setObjectName("UnifiedInspectorCloseButton")
        self.close_button.setFixedWidth(30)
        self.close_button.clicked.connect(self.close_requested)
        header.addWidget(self.close_button, 0)
        root.addLayout(header)

        self.identity_label = QLabel(
            "选择模块、运行通道或快速目标；所有详情继续来自既有权威 Provider。",
            self,
        )
        self.identity_label.setObjectName("UnifiedInspectorIdentity")
        self.identity_label.setWordWrap(True)
        self.identity_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.identity_label)

        self.quick_title = QLabel("快速导航", self)
        self.quick_title.setObjectName("UnifiedInspectorSectionTitle")
        root.addWidget(self.quick_title)
        self.quick_host = QWidget(self)
        self.quick_layout = QGridLayout(self.quick_host)
        self.quick_layout.setContentsMargins(0, 0, 0, 0)
        self.quick_layout.setHorizontalSpacing(6)
        self.quick_layout.setVerticalSpacing(6)
        root.addWidget(self.quick_host, 0)

        self.provider_stack = QStackedWidget(self)
        self.provider_stack.setObjectName("UnifiedInspectorProviderStack")
        self.context_page = QFrame(self.provider_stack)
        self.context_page.setObjectName("UnifiedInspectorContextPage")
        context_layout = QVBoxLayout(self.context_page)
        context_layout.setContentsMargins(10, 10, 10, 10)
        self.context_title = QLabel("现有详情 Provider", self.context_page)
        self.context_title.setObjectName("UnifiedInspectorContextTitle")
        context_layout.addWidget(self.context_title)
        self.context_detail = QLabel(
            "点击上方目标后，将在同一产品工作台中打开现有 Node Inspector、资源详情、Run Monitor、Trace、Topology、Evidence 或模块配置。",
            self.context_page,
        )
        self.context_detail.setObjectName("UnifiedInspectorContextDetail")
        self.context_detail.setWordWrap(True)
        self.context_detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        context_layout.addWidget(self.context_detail)
        context_layout.addStretch(1)
        self.provider_stack.addWidget(self.context_page)

        self.failure_panel = FailureEvidenceDrilldownPanel(self.provider_stack)
        self.failure_panel.setMinimumWidth(0)
        self.failure_panel.setMaximumWidth(16777215)
        self.failure_panel.jump_requested.connect(self.failure_jump_requested)
        self.failure_panel.close_requested.connect(self._on_failure_close)
        self.provider_stack.addWidget(self.failure_panel)
        root.addWidget(self.provider_stack, 1)

        self.boundary_label = QLabel(
            "只读导航：不复制 Trace / Topology / Evidence，不创建第二 selected-error truth。",
            self,
        )
        self.boundary_label.setObjectName("UnifiedInspectorBoundary")
        self.boundary_label.setWordWrap(True)
        root.addWidget(self.boundary_label)
        self.clear_projection()

    @property
    def projection(self) -> UnifiedInspectorProjection | None:
        return self._projection

    @property
    def active_target(self) -> InspectorTargetIdentity | None:
        return self._active_target

    def _clear_quick_buttons(self) -> None:
        while self.quick_layout.count():
            item = self.quick_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._target_buttons.clear()

    def clear_projection(self, reason: str = "") -> None:
        self._projection = None
        self._active_target = None
        self._clear_quick_buttons()
        self.provider_badge.setText("CONTEXT")
        self.identity_label.setText(
            reason
            or "选择模块、运行通道或快速目标；所有详情继续来自既有权威 Provider。"
        )
        empty = QLabel("当前项目没有可验证的 Inspector 跳转目标。", self.quick_host)
        empty.setWordWrap(True)
        self.quick_layout.addWidget(empty, 0, 0, 1, 2)
        self.context_title.setText("现有详情 Provider")
        self.context_detail.setText(
            "Node Inspector、资源详情、Run Monitor、Trace、Topology、Evidence 与模块配置仍是唯一事实表面。"
        )
        self.provider_stack.setCurrentWidget(self.context_page)

    def set_projection(self, projection: UnifiedInspectorProjection | None) -> None:
        if projection is None or not projection.accepted:
            reason = projection.rejection_reason if projection is not None else ""
            if self._projection is None and not reason:
                return
            self.clear_projection(reason)
            return
        if projection == self._projection:
            # Equivalent immutable projection: preserve the existing buttons and
            # provider page instead of deleting/recreating the whole host.
            return
        self._projection = projection
        self._clear_quick_buttons()
        for index, target in enumerate(projection.targets):
            button = QPushButton(target.label, self.quick_host)
            button.setObjectName(f"UnifiedInspectorTarget_{target.kind.value}")
            button.setToolTip(target.detail)
            button.clicked.connect(
                lambda _checked=False, item=target: self.request_target(item)
            )
            self.quick_layout.addWidget(button, index // 2, index % 2)
            self._target_buttons.append(button)
        if not projection.targets:
            empty = QLabel("当前上下文没有可验证的快速目标。", self.quick_host)
            empty.setWordWrap(True)
            self.quick_layout.addWidget(empty, 0, 0, 1, 2)
        active = projection.target_by_id(projection.active_target_id)
        if active is not None:
            self.select_target(active)
        else:
            self._show_context_page()

    def select_target(self, target: InspectorTargetIdentity) -> bool:
        projection = self._projection
        if projection is None:
            return False
        accepted = projection.target_by_id(target.target_id)
        if accepted != target:
            return False
        self._active_target = target
        self.provider_badge.setText(target.provider.value.upper())
        diagnostic_line = ""
        if target.diagnostic_category or target.diagnostic_status:
            diagnostic_line = (
                f"\n{target.diagnostic_category or 'INFORMATION'}"
                f" · {target.diagnostic_status or 'INFORMATION'}"
            )
        self.identity_label.setText(
            f"{target.label}\n{target.source_kind}:{target.source_identity}{diagnostic_line}"
        )
        self.context_title.setText(target.label)
        causal_line = (
            f"\nCausal availability: {target.causal_diagnostic_code}"
            if target.causal_diagnostic_code
            else ""
        )
        self.context_detail.setText(
            f"{target.detail or '无附加摘要'}\n\n"
            f"Provider: {target.provider.value}\n"
            f"Project: {target.project_id}\n"
            f"Module: {target.module_id or '-'}"
            f"{causal_line}"
        )
        self.provider_stack.setCurrentWidget(self.context_page)
        return True

    def request_target(self, target: InspectorTargetIdentity) -> None:
        if not self.select_target(target):
            return
        self.target_requested.emit(target)

    def set_failure_snapshot(
        self,
        snapshot: FailureEvidenceDrilldownSnapshot | None,
        *,
        reveal: bool = True,
    ) -> None:
        self.failure_panel.set_snapshot(snapshot)
        if snapshot is not None and snapshot.accepted and reveal:
            self.provider_badge.setText("FAILURE_EVIDENCE")
            self.identity_label.setText(
                f"{snapshot.title}\n{snapshot.source_kind}:{snapshot.source_identity}"
            )
            self.provider_stack.setCurrentWidget(self.failure_panel)
        elif self.provider_stack.currentWidget() is self.failure_panel:
            self._show_context_page()

    def show_context_provider(self) -> None:
        """Hide an embedded diagnostic provider without discarding its facts."""
        self._show_context_page()

    def clear_failure_snapshot(self, reason: str = "") -> None:
        self.failure_panel.clear_snapshot(reason)
        if self.provider_stack.currentWidget() is self.failure_panel:
            self._show_context_page()

    def _on_failure_close(self) -> None:
        self.close_requested.emit()

    def _show_context_page(self) -> None:
        self.provider_stack.setCurrentWidget(self.context_page)
        if self._active_target is not None:
            self.provider_badge.setText(self._active_target.provider.value.upper())
        else:
            self.provider_badge.setText("CONTEXT")


__all__ = [
    "UNIFIED_INSPECTOR_HOST_CONTRACT",
    "UnifiedInspectorHost",
]
