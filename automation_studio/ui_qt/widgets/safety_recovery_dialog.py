from __future__ import annotations

from typing import Any, Callable, Mapping

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


def format_safety_recovery_summary(status: Mapping[str, Any]) -> str:
    """Render truthful operator safety recovery inspection text without side effects."""
    quarantined = bool(status.get("quarantined", False))
    old_host_verified = status.get("old_host_stopped_verified")
    if old_host_verified is True:
        same_epoch = status.get("blocked_host_epoch") and (
            status.get("blocked_host_epoch") == status.get("current_host_epoch")
        )
        old_host_text = "同一宿主，原 Run 已结束" if same_epoch else "已通过进程检查确认停止"
    elif old_host_verified is False:
        old_host_text = "未停止（检测到旧宿主仍在运行）"
    else:
        old_host_text = "未核验（旧宿主 PID 缺失或进程状态不可访问）"
    ownership_clean = bool(status.get("physical_ownership_clean", False))
    release_verified = bool(status.get("physical_release_verified", False))
    release_text = (
        f"True ({status.get('physical_release_detail') or '-'})"
        if release_verified
        else (
            "False（仅当前进程 InputOwnership 净空，旧进程物理键鼠释放须由操作员现场核实）"
            if ownership_clean
            else f"False ({status.get('physical_release_detail') or '当前进程仍有未释放输入占用'})"
        )
    )
    lines = [
        f"当前安全状态: {'QUARANTINED（安全阻断激活）' if quarantined else 'SAFE（未处于安全阻断）'}",
        f"阻断原因: {status.get('blocked_reason') or '-'}",
        f"原 Run ID: {status.get('blocked_run_id') or '-'}",
        f"原 Host Epoch: {status.get('blocked_host_epoch') or '-'}",
        f"当前 Host Epoch: {status.get('current_host_epoch') or '-'}",
        f"旧宿主 PID: {status.get('previous_host_pid') or 0}",
        f"输入安全不确定: {bool(status.get('input_safety_uncertain', False))}",
        f"原 Run 输入释放确认: {bool(status.get('terminal_input_release_confirmed', False))}（人工恢复不会篡改历史记录）",
        f"旧宿主停止核验: {old_host_text}",
        f"当前进程 InputOwnership 净空: {ownership_clean}",
        f"外部物理键鼠释放核验: {release_text}",
    ]
    held_keys = tuple(status.get("held_keys") or ())
    held_buttons = tuple(status.get("held_mouse_buttons") or ())
    if held_keys or held_buttons:
        lines.append(f"仍占用按键/鼠标: keys={list(held_keys)} buttons={list(held_buttons)}")
    blockers = list(status.get("recovery_blockers") or [])
    lines.append(f"当前阻断条件: {', '.join(blockers) if blockers else '无'}")
    for blocker in blockers:
        if blocker.startswith("OLD_HOST_PROCESS_STILL_ACTIVE:pid="):
            pid = blocker.partition("=")[2]
            lines.append(f"旧宿主进程（PID {pid}）仍在后台运行。请先关闭该进程，"
                         "必要时在任务管理器中结束它，然后点击「重新核验安全条件」。")
    if status.get("owned_input_release_retry_available"):
        lines.append("确认后将通过原窗口和原输入通道尝试松开残余按键或鼠标键，收到释放确认后才解除阻断。")
    lines.append(
        "恢复边界: 确认仅允许以全新请求、全新准入、新鲜观察与全新授权开始新 Run；"
        "禁止恢复旧 Run、旧 Runner、旧动作或旧授权，原不确定历史永久保留。"
    )
    return "\n".join(lines)


class OperatorSafetyRecoveryDialog(QDialog):
    """Explicit operator confirmation dialog for HOST_RESTART_INPUT_SAFETY_UNCERTAIN recovery."""

    def __init__(
        self,
        *,
        status_loader: Callable[[], Mapping[str, Any]],
        recover_submitter: Callable[[dict[str, Any]], Mapping[str, Any]],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("OperatorSafetyRecoveryDialog")
        self.setWindowTitle("安全隔离恢复 · Operator 人工确认")
        self.resize(620, 460)
        self._status_loader = status_loader
        self._recover_submitter = recover_submitter
        self._latest_status: dict[str, Any] = {}
        self.recovery_result: dict[str, Any] | None = None

        root = QVBoxLayout(self)
        title = QLabel("检测到安全阻断（例如宿主异常重启后旧输入释放未确认）")
        title.setWordWrap(True)
        root.addWidget(title)

        self.summary_edit = QPlainTextEdit(self)
        self.summary_edit.setObjectName("SafetyRecoverySummaryText")
        self.summary_edit.setReadOnly(True)
        root.addWidget(self.summary_edit, 1)

        note_row = QHBoxLayout()
        note_row.addWidget(QLabel("操作备注（可选）:"))
        self.note_edit = QLineEdit(self)
        self.note_edit.setObjectName("SafetyRecoveryNoteEdit")
        self.note_edit.setPlaceholderText("例如：已现场确认键盘鼠标已松开且旧进程已退出")
        note_row.addWidget(self.note_edit, 1)
        root.addLayout(note_row)

        self.confirm_checkbox = QCheckBox(
            "我已现场确认物理键鼠与目标窗口处于安全状态，同意永久保留历史不确定记录，并仅以全新请求恢复",
            self,
        )
        self.confirm_checkbox.setObjectName("SafetyRecoveryConfirmCheckbox")
        self.confirm_checkbox.toggled.connect(self._sync_buttons)
        root.addWidget(self.confirm_checkbox)

        buttons = QHBoxLayout()
        self.refresh_button = QPushButton("重新核验安全条件", self)
        self.refresh_button.clicked.connect(self.refresh_status)
        self.confirm_button = QPushButton("确认恢复并解除阻断", self)
        self.confirm_button.setObjectName("SafetyRecoveryConfirmButton")
        self.confirm_button.clicked.connect(self._submit_recovery)
        self.cancel_button = QPushButton("取消（保持安全阻断）", self)
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.refresh_button)
        buttons.addStretch(1)
        buttons.addWidget(self.confirm_button)
        buttons.addWidget(self.cancel_button)
        root.addLayout(buttons)

        self.refresh_status()

    def refresh_status(self) -> dict[str, Any]:
        try:
            status = dict(self._status_loader() or {})
        except Exception as exc:
            status = {
                "quarantined": True,
                "blocked_reason": "SAFETY_STATUS_READ_FAILED",
                "recovery_allowed": False,
                "recovery_blockers": [f"STATUS_READ_FAILED:{type(exc).__name__}:{exc}"],
            }
        self._latest_status = status
        self.summary_edit.setPlainText(format_safety_recovery_summary(status))
        self._sync_buttons()
        return status

    def _sync_buttons(self) -> None:
        quarantined = bool(self._latest_status.get("quarantined", False))
        allowed = bool(self._latest_status.get("recovery_allowed", False))
        can_release = bool(self._latest_status.get("owned_input_release_retry_available", False))
        self.confirm_checkbox.setText(
            "我已松开实体键鼠，确认原目标窗口可安全接收松键，同意仅以全新请求恢复"
            if can_release else
            "我已现场确认物理键鼠与目标窗口处于安全状态，同意永久保留历史不确定记录，并仅以全新请求恢复"
        )
        self.confirm_button.setText(
            "尝试释放残余输入并恢复" if can_release else "确认恢复并解除阻断"
        )
        self.confirm_button.setEnabled(
            quarantined and (allowed or can_release) and self.confirm_checkbox.isChecked()
        )

    def _submit_recovery(self) -> None:
        if not self.confirm_checkbox.isChecked():
            return
        payload = {
            "operator_confirmed": True,
            "expected_blocked_run_id": str(self._latest_status.get("blocked_run_id", "") or ""),
            "expected_host_epoch": str(self._latest_status.get("current_host_epoch", "") or ""),
            "operator_note": str(self.note_edit.text() or "").strip(),
        }
        try:
            result = dict(self._recover_submitter(payload) or {})
        except Exception as exc:
            QMessageBox.warning(
                self,
                "安全恢复被拒绝（仍处于阻断）",
                f"无法解除安全阻断：{type(exc).__name__}: {exc}",
            )
            self.refresh_status()
            return
        if result.get("recovered") is not True or bool(result.get("quarantined", True)):
            QMessageBox.warning(
                self,
                "安全恢复未完成（仍处于阻断）",
                f"系统保持安全阻断：{result}",
            )
            self.refresh_status()
            return
        self.recovery_result = result
        QMessageBox.information(
            self,
            "已解除安全阻断",
            "安全隔离已解除。历史不确定记录已永久保留，不会恢复旧 Run；后续操作需发起全新请求与全新授权。",
        )
        self.accept()


def create_canonical_safety_recovery_dialog(parent, service) -> OperatorSafetyRecoveryDialog:
    return OperatorSafetyRecoveryDialog(
        status_loader=service.safety_recovery_snapshot,
        recover_submitter=lambda payload: service.recover_quarantine(
            operator_confirmed=bool(payload.get("operator_confirmed", False)),
            expected_blocked_run_id=str(payload.get("expected_blocked_run_id", "") or ""),
            expected_host_epoch=str(payload.get("expected_host_epoch", "") or ""),
            operator_note=str(payload.get("operator_note", "") or ""),
        ),
        parent=parent,
    )


__all__ = [
    "OperatorSafetyRecoveryDialog",
    "create_canonical_safety_recovery_dialog",
    "format_safety_recovery_summary",
]
