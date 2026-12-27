from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..failure_evidence_drilldown import (
    FailureEvidenceDrilldownSnapshot,
    FailureEvidenceJumpTarget,
    FailureEvidenceStatus,
)

FAILURE_EVIDENCE_DRILLDOWN_PANEL_CONTRACT = (
    "scene_first_diagnostic_category_causal_path_and_existing_provider_panel_v0_2"
)


class FailureEvidenceDrilldownPanel(QFrame):
    """Read-only detail panel; jump buttons never mutate runtime facts."""

    jump_requested = Signal(object)
    close_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FailureEvidenceDrilldownPanel")
        self.setAccessibleName("故障与证据详情")
        self.setFrameShape(QFrame.StyledPanel)
        self.setMinimumWidth(330)
        self.setMaximumWidth(460)
        self._snapshot: FailureEvidenceDrilldownSnapshot | None = None
        self._field_widgets: list[QWidget] = []
        self._jump_widgets: list[QWidget] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        header = QHBoxLayout()
        self.title_label = QLabel("故障与证据", self)
        title_font = QFont(self.title_label.font())
        title_font.setBold(True)
        title_font.setPointSize(max(11, title_font.pointSize() + 1))
        self.title_label.setFont(title_font)
        self.title_label.setWordWrap(True)
        header.addWidget(self.title_label, 1)
        close_button = QPushButton("×", self)
        close_button.setObjectName("FailureEvidenceCloseButton")
        close_button.setAccessibleName("关闭故障与证据详情")
        close_button.setFixedWidth(32)
        close_button.clicked.connect(self.close_requested)
        header.addWidget(close_button, 0, Qt.AlignTop)
        root.addLayout(header)

        self.status_label = QLabel("未选择运行事实", self)
        self.status_label.setObjectName("FailureEvidenceStatus")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setProperty("diagnosticStatus", "INFORMATION")
        root.addWidget(self.status_label)

        self.summary_label = QLabel(
            "点击空间中的运行通道或带运行状态的模块，查看其权威来源与因果信息。",
            self,
        )
        self.summary_label.setObjectName("FailureEvidenceSummary")
        self.summary_label.setWordWrap(True)
        self.summary_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.summary_label)

        scroll = QScrollArea(self)
        scroll.setObjectName("FailureEvidenceScrollArea")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        self.scroll_host = QWidget(scroll)
        self.scroll_layout = QVBoxLayout(self.scroll_host)
        self.scroll_layout.setContentsMargins(0, 0, 0, 0)
        self.scroll_layout.setSpacing(8)

        self.fields_title = QLabel("权威事实", self.scroll_host)
        self.fields_title.setObjectName("FailureEvidenceSectionTitle")
        self.scroll_layout.addWidget(self.fields_title)
        self.fields_host = QWidget(self.scroll_host)
        self.fields_layout = QVBoxLayout(self.fields_host)
        self.fields_layout.setContentsMargins(0, 0, 0, 0)
        self.fields_layout.setSpacing(6)
        self.scroll_layout.addWidget(self.fields_host)

        self.causal_title = QLabel("显式因果链", self.scroll_host)
        self.causal_title.setObjectName("FailureEvidenceSectionTitle")
        self.scroll_layout.addWidget(self.causal_title)
        self.causal_label = QLabel("UNKNOWN_UPSTREAM", self.scroll_host)
        self.causal_label.setObjectName("FailureEvidenceCausalChain")
        self.causal_label.setWordWrap(True)
        self.causal_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.scroll_layout.addWidget(self.causal_label)

        self.affected_title = QLabel("受影响的下游", self.scroll_host)
        self.affected_title.setObjectName("FailureEvidenceSectionTitle")
        self.scroll_layout.addWidget(self.affected_title)
        self.affected_label = QLabel("无权威下游信息", self.scroll_host)
        self.affected_label.setObjectName("FailureEvidenceAffected")
        self.affected_label.setWordWrap(True)
        self.affected_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.scroll_layout.addWidget(self.affected_label)

        self.jump_title = QLabel("定位与查看", self.scroll_host)
        self.jump_title.setObjectName("FailureEvidenceSectionTitle")
        self.scroll_layout.addWidget(self.jump_title)
        self.jump_host = QWidget(self.scroll_host)
        self.jump_layout = QVBoxLayout(self.jump_host)
        self.jump_layout.setContentsMargins(0, 0, 0, 0)
        self.jump_layout.setSpacing(6)
        self.scroll_layout.addWidget(self.jump_host)
        self.scroll_layout.addStretch(1)
        scroll.setWidget(self.scroll_host)
        root.addWidget(scroll, 1)

        self.readonly_label = QLabel(
            "只读诊断投影：不会修改 RuntimePlan、模型、运行状态或输入权限。",
            self,
        )
        self.readonly_label.setObjectName("FailureEvidenceReadonlyBoundary")
        self.readonly_label.setWordWrap(True)
        root.addWidget(self.readonly_label)
        self.clear_snapshot()

    @property
    def snapshot(self) -> FailureEvidenceDrilldownSnapshot | None:
        return self._snapshot

    @staticmethod
    def _clear_layout(layout: QVBoxLayout, widgets: list[QWidget]) -> None:
        for widget in widgets:
            layout.removeWidget(widget)
            widget.deleteLater()
        widgets.clear()

    def clear_snapshot(self, reason: str = "") -> None:
        self._snapshot = None
        self.title_label.setText("故障与证据")
        self.status_label.setText("未选择运行事实")
        self.status_label.setProperty("diagnosticStatus", "INFORMATION")
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        self.summary_label.setText(
            reason
            or "点击空间中的运行通道或带运行状态的模块，查看其权威来源与因果信息。"
        )
        self._clear_layout(self.fields_layout, self._field_widgets)
        self._clear_layout(self.jump_layout, self._jump_widgets)
        self.causal_label.setText("UNKNOWN_UPSTREAM")
        self.affected_label.setText("无权威下游信息")

    def set_snapshot(self, snapshot: FailureEvidenceDrilldownSnapshot | None) -> None:
        if snapshot is None:
            self.clear_snapshot()
            return
        if not snapshot.accepted:
            self.clear_snapshot(f"诊断事实不可用：{snapshot.rejection_reason}")
            return
        self._snapshot = snapshot
        self.title_label.setText(snapshot.title)
        self.status_label.setText(f"{snapshot.category.value} · {snapshot.status.value}")
        self.status_label.setProperty("diagnosticStatus", snapshot.status.value)
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        summary = snapshot.summary or "无附加摘要"
        if snapshot.category.value == "CONTROL_CLEANUP":
            summary = f"控制清理事实（不是故障）：{summary}"
        self.summary_label.setText(summary)
        causal_rows = [snapshot.causal_diagnostic_code]
        causal_rows.extend(
            f"{item.relation.value}: {item.source_identity} → {item.target_identity}"
            + ("" if item.mapped else f" [{item.diagnostic_code or 'UNMAPPED_CAUSE'}]")
            for item in snapshot.causal_links
        )
        self.causal_label.setText("\n".join(causal_rows))

        self._clear_layout(self.fields_layout, self._field_widgets)
        for field in snapshot.fields:
            frame = QFrame(self.fields_host)
            frame.setObjectName("FailureEvidenceField")
            layout = QVBoxLayout(frame)
            layout.setContentsMargins(8, 6, 8, 6)
            layout.setSpacing(2)
            name = QLabel(field.name, frame)
            name.setObjectName("FailureEvidenceFieldName")
            value = QLabel(field.value, frame)
            value.setObjectName("FailureEvidenceFieldValue")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            if not field.available:
                value.setProperty("unavailable", True)
            source = QLabel(
                f"来源：{field.source_kind}:{field.source_identity}", frame
            )
            source.setObjectName("FailureEvidenceFieldSource")
            source.setWordWrap(True)
            source.setTextInteractionFlags(Qt.TextSelectableByMouse)
            layout.addWidget(name)
            layout.addWidget(value)
            layout.addWidget(source)
            self.fields_layout.addWidget(frame)
            self._field_widgets.append(frame)

        self.affected_label.setText(
            "\n".join(f"• {item}" for item in snapshot.affected_downstream)
            if snapshot.affected_downstream
            else "没有可由当前权威拓扑确认的下游影响。"
        )

        self._clear_layout(self.jump_layout, self._jump_widgets)
        for target in snapshot.jump_targets:
            button = QPushButton(target.label, self.jump_host)
            button.setObjectName(f"FailureEvidenceJump_{target.kind.value}")
            button.setEnabled(bool(target.enabled))
            button.clicked.connect(
                lambda _checked=False, item=target: self._emit_jump(item)
            )
            self.jump_layout.addWidget(button)
            self._jump_widgets.append(button)
        if not snapshot.jump_targets:
            label = QLabel("当前事实没有可验证的跳转目标。", self.jump_host)
            label.setWordWrap(True)
            self.jump_layout.addWidget(label)
            self._jump_widgets.append(label)

    def _emit_jump(self, target: FailureEvidenceJumpTarget) -> None:
        snapshot = self._snapshot
        if snapshot is None or not snapshot.accepted or not target.enabled:
            return
        if target.project_id != snapshot.project_id:
            return
        self.jump_requested.emit(target)


__all__ = [
    "FAILURE_EVIDENCE_DRILLDOWN_PANEL_CONTRACT",
    "FailureEvidenceDrilldownPanel",
]
