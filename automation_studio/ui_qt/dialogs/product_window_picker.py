"""Compact picker for Resident product window target candidates."""

from collections.abc import Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QLabel, QVBoxLayout, QWidget

from automation_studio.services.window_service import WindowInfo


def choose_product_window(
    parent: QWidget,
    title: str,
    prompt: str,
    windows: Sequence[WindowInfo],
    *,
    recent_hwnd: int = 0,
) -> WindowInfo | None:
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    width = min(600, parent.screen().availableGeometry().width() - 32)
    dialog.setFixedWidth(width)
    layout = QVBoxLayout(dialog)
    instruction = QLabel(prompt, dialog)
    instruction.setWordWrap(True)
    layout.addWidget(instruction)

    combo = QComboBox(dialog)
    margins = layout.contentsMargins()
    text_width = width - margins.left() - margins.right() - 56
    metrics = combo.fontMetrics()
    for index, window in enumerate(windows):
        prefix = "[最近前台] " if window.hwnd == recent_hwnd else ""
        label = prefix + window.display_label()
        combo.addItem(metrics.elidedText(label, Qt.ElideMiddle, text_width))
        combo.setItemData(index, label, Qt.ToolTipRole)
    combo.currentIndexChanged.connect(lambda index: combo.setToolTip(combo.itemData(index, Qt.ToolTipRole) or ""))
    combo.setToolTip(combo.itemData(0, Qt.ToolTipRole))
    layout.addWidget(combo)

    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, parent=dialog)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    combo.setFocus()
    selected = windows[combo.currentIndex()] if dialog.exec() == QDialog.Accepted else None
    dialog.deleteLater()
    return selected
