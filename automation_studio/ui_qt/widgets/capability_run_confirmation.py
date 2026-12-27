"""Show the exact approved capability before a Home live-input request."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox


def capability_run_details(entry):
    scope = "、".join(f"{key}={value}" for key, value in entry.applicability.items()) or "按蓝图准入"
    return (
        f"{entry.display_name} · {entry.revision[:12]}\n{entry.description}\n"
        f"副作用：{entry.side_effect_policy}\n适用范围：{scope}"
    )


def confirm_live_capability(parent, entry):
    dialog = QMessageBox(QMessageBox.Warning, "运行已学能力（真实输入）",
                         capability_run_details(entry), QMessageBox.Ok | QMessageBox.Cancel, parent)
    dialog.setTextFormat(Qt.PlainText)
    dialog.setInformativeText("本次运行将通过 Resident 发送真实键鼠输入。急停热键与人工接管继续生效。")
    dialog.button(QMessageBox.Ok).setText("确认本次真实运行")
    dialog.setDefaultButton(QMessageBox.Cancel)
    confirmed = dialog.exec() == QMessageBox.Ok
    dialog.deleteLater()
    return confirmed
