from __future__ import annotations

import sys
from typing import Any

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from automation_studio.services.input_service import WINDOWS_SIDED_MODIFIER_VKS


_SIDED_MODIFIERS_BY_VK = {vk: name for name, vk in WINDOWS_SIDED_MODIFIER_VKS.items()}
_SIDED_MODIFIERS_BY_SCAN = {
    0x2A: "shiftleft",
    0x36: "shiftright",
    0x1D: "ctrlleft",
    0xE01D: "ctrlright",
    0x38: "altleft",
    0xE038: "altright",
}


def _qt_key_to_pyautogui_name(event: QKeyEvent) -> str:
    """Convert one Qt key press into the PyAutoGUI-style key name used by InputService.

    Qt reports many numpad keys with the same logical key as the main keyboard
    and adds KeypadModifier.  Preserve that physical keypad intent as num0-num9
    so key capture does not collapse numpad 1 into the main-row "1".
    """
    key = int(event.key())
    modifiers = event.modifiers()
    is_keypad = bool(modifiers & Qt.KeypadModifier)

    if sys.platform == "win32" and key in {Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_AltGr}:
        # Qt's logical modifier may be generic. Its Windows native scan code
        # carries the E0 prefix for right Ctrl and right Alt.
        name = _SIDED_MODIFIERS_BY_VK.get(event.nativeVirtualKey()) or _SIDED_MODIFIERS_BY_SCAN.get(
            event.nativeScanCode()
        )
        if name:
            return name

    if is_keypad:
        if int(Qt.Key_0) <= key <= int(Qt.Key_9):
            return f"num{key - int(Qt.Key_0)}"
        keypad_digit_by_navigation = {
            int(Qt.Key_Insert): "num0",
            int(Qt.Key_End): "num1",
            int(Qt.Key_Down): "num2",
            int(Qt.Key_PageDown): "num3",
            int(Qt.Key_Left): "num4",
            int(Qt.Key_Clear): "num5",
            int(Qt.Key_Right): "num6",
            int(Qt.Key_Home): "num7",
            int(Qt.Key_Up): "num8",
            int(Qt.Key_PageUp): "num9",
            int(Qt.Key_Delete): "decimal",
        }
        mapped_keypad_digit = keypad_digit_by_navigation.get(key)
        if mapped_keypad_digit:
            return mapped_keypad_digit
        keypad_ops = {
            int(Qt.Key_Plus): "add",
            int(Qt.Key_Minus): "subtract",
            int(Qt.Key_Asterisk): "multiply",
            int(Qt.Key_Slash): "divide",
            int(Qt.Key_Period): "decimal",
            int(Qt.Key_Comma): "separator",
            int(Qt.Key_Enter): "enter",
            int(Qt.Key_Return): "enter",
        }
        mapped_keypad_op = keypad_ops.get(key)
        if mapped_keypad_op:
            return mapped_keypad_op

    if int(Qt.Key_A) <= key <= int(Qt.Key_Z):
        return chr(ord("a") + key - int(Qt.Key_A))
    if int(Qt.Key_0) <= key <= int(Qt.Key_9):
        return chr(ord("0") + key - int(Qt.Key_0))
    if int(Qt.Key_F1) <= key <= int(Qt.Key_F24):
        return f"f{key - int(Qt.Key_F1) + 1}"

    mapping = {
        int(Qt.Key_Return): "enter",
        int(Qt.Key_Enter): "enter",
        int(Qt.Key_Escape): "esc",
        int(Qt.Key_Space): "space",
        int(Qt.Key_Tab): "tab",
        int(Qt.Key_Backspace): "backspace",
        int(Qt.Key_Delete): "delete",
        int(Qt.Key_Insert): "insert",
        int(Qt.Key_Home): "home",
        int(Qt.Key_End): "end",
        int(Qt.Key_PageUp): "pageup",
        int(Qt.Key_PageDown): "pagedown",
        int(Qt.Key_Up): "up",
        int(Qt.Key_Down): "down",
        int(Qt.Key_Left): "left",
        int(Qt.Key_Right): "right",
        int(Qt.Key_Shift): "shift",
        int(Qt.Key_Control): "ctrl",
        int(Qt.Key_Alt): "alt",
        int(Qt.Key_Meta): "win",
        int(Qt.Key_CapsLock): "capslock",
        int(Qt.Key_NumLock): "numlock",
        int(Qt.Key_ScrollLock): "scrolllock",
        int(Qt.Key_Print): "printscreen",
        int(Qt.Key_Pause): "pause",
    }
    mapped = mapping.get(key)
    if mapped:
        return mapped
    text = event.text()
    if text and len(text) == 1 and text.isprintable():
        return text.lower()
    return ""


class KeyCaptureDialog(QDialog):
    """Modal authoring recorder for one key.

    Arrow keys and other navigation keys must be captured as data, not consumed
    by Qt dialog focus/default-button navigation.  A temporary application-level
    event filter is installed only while this modal recorder is visible, then
    removed on every terminal path.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.captured_key: str = ""
        self._capture_filter_active = False
        self._capture_filter_installed = False
        self.setWindowTitle("录制按键")
        self.setModal(True)
        self.setMinimumWidth(380)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        layout = QVBoxLayout(self)
        self.info = QLabel(
            "请按一下要录制的按键。\n"
            "会保存为 PyAutoGUI 风格按键名，例如 f4 / enter / space / up。\n"
            "Windows 下左右 Shift、Ctrl、Alt 分别录制，例如 shiftleft 和 shiftright。\n"
            "小键盘数字会保留为 num1 / num2 这类名称，不会混成主键盘数字。\n"
            "Esc 会被录制为 esc；取消请点下面的按钮。"
        )
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        self.result_label = QLabel("等待按键输入……")
        self.result_label.setWordWrap(True)
        layout.addWidget(self.result_label)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.setDefault(False)
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        app = QApplication.instance()
        if app is not None and not self._capture_filter_installed:
            app.installEventFilter(self)
            self._capture_filter_installed = True
        self._capture_filter_active = True
        self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def done(self, result: int) -> None:
        self._capture_filter_active = False
        if self._capture_filter_installed:
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
            self._capture_filter_installed = False
        super().done(result)

    def _capture_key_event(self, event: QKeyEvent) -> bool:
        key_name = _qt_key_to_pyautogui_name(event)
        if not key_name:
            self.result_label.setText(
                f"无法识别这个按键：Qt key={int(event.key())}。请换一个常规键。"
            )
            event.accept()
            return True
        self.captured_key = key_name
        self.result_label.setText(f"已录制：{key_name}")
        event.accept()
        self.accept()
        return True

    def eventFilter(self, watched, event):  # noqa: N802 - Qt override
        del watched
        if self._capture_filter_active and event.type() == QEvent.Type.KeyPress:
            return self._capture_key_event(event)
        return False

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt override
        # Fallback for platforms/tests where application event filtering is not
        # available. The application filter normally consumes the event first.
        self._capture_key_event(event)


class KeyCaptureWidget(QWidget):
    """Small editor widget: text field + one-key recorder button."""

    def __init__(self, value: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.edit = QLineEdit()
        self.edit.setText("" if value is None else str(value))
        self.edit.setPlaceholderText("f4 / enter / space / up / num1 ...")
        self.edit.setToolTip("可手动输入 PyAutoGUI 风格按键名，也可点击右侧按钮录制。小键盘请使用 num0-num9。")
        self.capture_button = QPushButton("录制按键")
        self.capture_button.setToolTip("点击后按一下键盘，将自动填入 PyAutoGUI 风格按键名，避免填成扫描码/Qt key code。")
        self.capture_button.clicked.connect(self.capture_key)
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.capture_button)

    def text(self) -> str:
        return self.edit.text().strip()

    def setText(self, value: str) -> None:  # noqa: N802 - keep QLineEdit-like API
        self.edit.setText(value)

    def capture_key(self) -> None:
        dialog = KeyCaptureDialog(self)
        if dialog.exec() == QDialog.Accepted and dialog.captured_key:
            self.edit.setText(dialog.captured_key)
            self.edit.setFocus()
            self.edit.selectAll()
