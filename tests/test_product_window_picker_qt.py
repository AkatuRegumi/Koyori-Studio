"""Exercise the Product Target modal with long and similar window titles."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QWidget

from automation_studio.services.window_service import RectInfo, WindowInfo
from automation_studio.ui_qt.dialogs.product_window_picker import choose_product_window
from tests.test_replay_review_hard_sample_navigation import qapp


REGRESSION_META = {
    "tiers": ("focused",), "area": "gameplay_window_authority", "serial": True,
    "parallel_safe": False, "source_chain": True,
}


@pytest.mark.parametrize("accept", [True, False])
def test_product_window_picker_bounds_long_titles_and_returns_exact_candidate(qapp, monkeypatch, accept):
    parent = QWidget()
    title = "Firefox 长标签页 " * 120
    windows = [
        WindowInfo(0x123, title, RectInfo(0, 0, 640, 480), class_name="MozillaWindowClass"),
        WindowInfo(0x456, title, RectInfo(0, 0, 640, 480), class_name="MozillaWindowClass"),
    ]

    def exercise_dialog(dialog):
        dialog.show()
        qapp.processEvents()
        combo = dialog.findChild(QComboBox)
        assert dialog.width() <= min(600, parent.screen().availableGeometry().width())
        assert combo.width() < dialog.width()
        assert combo.itemText(0).endswith("[0x123]")
        assert combo.itemText(1).startswith("[最近前台]")
        assert combo.itemText(1).endswith("[0x456]")
        assert "…" in combo.itemText(1)
        assert combo.itemData(1, Qt.ToolTipRole) == "[最近前台] " + windows[1].display_label()
        combo.showPopup()
        qapp.processEvents()
        assert combo.view().isVisible()
        assert combo.view().window().width() <= dialog.width()
        combo.hidePopup()
        combo.setCurrentIndex(1)
        buttons = dialog.findChild(QDialogButtonBox)
        buttons.button(QDialogButtonBox.Ok if accept else QDialogButtonBox.Cancel).click()
        return dialog.result()

    monkeypatch.setattr(QDialog, "exec", exercise_dialog)
    try:
        chosen = choose_product_window(parent, "Product Target", "选择要绑定的窗口", windows, recent_hwnd=0x456)
        assert chosen is (windows[1] if accept else None)
    finally:
        parent.close()
