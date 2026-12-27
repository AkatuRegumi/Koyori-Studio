"""Transparent desktop presentation for the companion state."""

from pathlib import Path
import sys

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QVBoxLayout, QWidget,
)

from automation_studio.koyori_companion_service import CompanionState
from automation_studio.koyori_companion_settings import EMOTIONS


_PALETTE = {
    "idle": ("#3EE8A8", "#232D3F"),
    "happy": ("#5CF2BE", "#232D3F"),
    "working": ("#5AC8FF", "#1E2D40"),
    "alert": ("#FF7E96", "#3A2232"),
    "thinking": ("#A99BFF", "#2A2644"),
}


def _shape(start, *curves):
    path = QPainterPath(QPointF(*start))
    for curve in curves:
        path.cubicTo(*curve)
    path.closeSubpath()
    return path


_MIN_SPOUT_HEIGHT = 160
_MAX_SPOUT_HEIGHT = 960


class _ResizeGrip(QLabel):
    resized = Signal(int)
    resize_finished = Signal(int)

    def __init__(self, parent):
        super().__init__("⤢", parent)
        self.setFixedSize(24, 24)
        self.setAlignment(Qt.AlignCenter)
        self.setCursor(Qt.SizeBDiagCursor)
        self.setToolTip("按住拖拽自由缩放（也可用鼠标滚轮缩放）")
        self.setStyleSheet(
            "QLabel { background: rgba(24, 29, 46, 205); color: #F7EEF4;"
            " border: 1px solid #6E7692; border-radius: 12px; font-size: 13px; }"
            "QLabel:hover { background: rgba(88, 72, 118, 235); }"
        )
        self.hide()
        self._start_y: int | None = None
        self._start_height = 380
        self._current_height = 380

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._start_y = event.globalPosition().toPoint().y()
            self._start_height = self._current_height = self.parentWidget().height()
            event.accept()

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._start_y is None:
            return
        delta = self._start_y - event.globalPosition().toPoint().y()
        height = max(_MIN_SPOUT_HEIGHT, min(_MAX_SPOUT_HEIGHT, self._start_height + delta))
        if height != self._current_height:
            self._current_height = height
            self.resized.emit(height)
        event.accept()

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton and self._start_y is not None:
            self._start_y = None
            self.resize_finished.emit(self._current_height)
            event.accept()


class _PetAvatar(QWidget):
    clicked = Signal()
    menu_requested = Signal(QPoint)
    spout_height_previewed = Signal(int)
    spout_height_committed = Signal(int)

    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedSize(156, 144)
        self.setCursor(Qt.OpenHandCursor)
        self.setAccessibleName("Koyori 桌宠")
        self.state = CompanionState()
        self.sprites: dict[str, QPixmap] = {}
        self.spout_frame = QPixmap()
        self._press_at: QPoint | None = None
        self._origin = QPoint()
        self._dragging = False
        self._wheel_target = 380
        self._wheel_commit = QTimer(self, singleShot=True, interval=300)
        self._wheel_commit.timeout.connect(lambda: self.spout_height_committed.emit(self._wheel_target))
        self.resize_grip = _ResizeGrip(self)
        self.resize_grip.resized.connect(self.spout_height_previewed)
        self.resize_grip.resize_finished.connect(self.spout_height_committed)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self.resize_grip.move(max(0, self.width() - self.resize_grip.width() - 4), 4)

    def enterEvent(self, event):  # noqa: N802
        super().enterEvent(event)
        if not self.spout_frame.isNull() and not self.window().click_through:
            self.resize_grip.show()
            self.resize_grip.raise_()

    def leaveEvent(self, event):  # noqa: N802
        super().leaveEvent(event)
        if self.resize_grip._start_y is None:
            self.resize_grip.hide()

    def wheelEvent(self, event):  # noqa: N802
        if self.spout_frame.isNull() or self.window().click_through:
            super().wheelEvent(event)
            return
        delta = event.angleDelta().y()
        if not delta:
            return
        step = 24 if delta > 0 else -24
        base = self._wheel_target if self._wheel_commit.isActive() else self.height()
        height = max(_MIN_SPOUT_HEIGHT, min(_MAX_SPOUT_HEIGHT, base + step))
        self._wheel_target = height
        self.spout_height_previewed.emit(height)
        self._wheel_commit.start()
        event.accept()

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._press_at = event.globalPosition().toPoint()
            self._origin = self.window().pos()
            self._dragging = False
            event.accept()

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._press_at is None:
            return
        delta = event.globalPosition().toPoint() - self._press_at
        if self._dragging or delta.manhattanLength() >= QApplication.startDragDistance():
            self._dragging = True
            self.setCursor(Qt.ClosedHandCursor)
            self.window().move(self._origin + delta)
        event.accept()

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton and self._press_at is not None:
            clicked = not self._dragging
            self._press_at = None
            self.setCursor(Qt.OpenHandCursor)
            if clicked:
                self.clicked.emit()
            event.accept()

    def contextMenuEvent(self, event):  # noqa: N802
        self.menu_requested.emit(event.globalPos())
        event.accept()

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        if not self.spout_frame.isNull():
            painter.drawPixmap(0, 0, self.spout_frame)
            return
        state = self.state
        sprite = self.sprites.get("talking") if state.speaking and state.mouth_open > .18 else None
        if sprite is None:
            sprite = self.sprites.get(state.emotion)
        if sprite is not None:
            size = sprite.size().scaled(self.size(), Qt.KeepAspectRatio)
            pulse = 1.0 + .045 * state.mouth_open if state.speaking else 1.0
            w, h = size.width() * pulse, size.height() * pulse
            painter.drawPixmap(QRectF((self.width() - w) / 2, self.height() - h, w, h), sprite, QRectF(sprite.rect()))
        else:
            self._paint_mecha_cat(painter)
        painter.end()

    def _paint_mecha_cat(self, painter):
        accent, ink = map(QColor, _PALETTE[self.state.emotion])
        beat = 0.0 if self.state.speaking else max(0.0, min(1.0, float(self.state.music_beat or 0.0)))
        painter.translate(6, 4 - 3.2 * beat)
        painter.setPen(Qt.NoPen)

        def oval(x, y, w, h, color):
            painter.setBrush(QColor(color))
            painter.drawEllipse(QRectF(x, y, w, h))

        # Ground shadow and soft cyber aura
        shadow = QColor("#1A2233")
        shadow.setAlpha(155)
        oval(24, 118 + 3.2 * beat, 98, 13, shadow)
        aura = QColor(accent)
        aura.setAlpha(74 if self.state.speaking else int(44 + 46 * beat))
        oval(14, 34, 118, 92, aura)

        # Mecha cat tail (sleek dark cyber cable + glowing sensor tip)
        tail = QPainterPath(QPointF(96, 114))
        tail.cubicTo(122, 112, 132, 92, 128, 72)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor("#2F3A4E"), 6.5, Qt.SolidLine, Qt.RoundCap))
        painter.drawPath(tail)
        painter.setPen(QPen(QColor("#8E9CB5"), 1.6, Qt.SolidLine, Qt.RoundCap))
        painter.drawPath(tail)
        painter.setPen(Qt.NoPen)
        tail_glow = QColor(accent)
        tail_glow.setAlpha(95)
        oval(119, 59, 18, 18, tail_glow)
        oval(123, 63, 10, 10, accent)
        oval(126, 65, 3.5, 3.5, "#FFFFFF")

        # Chibi mecha torso, white chest plate, and resting paws
        body_grad = QLinearGradient(72, 86, 72, 126)
        body_grad.setColorAt(0, QColor("#364259"))
        body_grad.setColorAt(1, QColor("#222B3B"))
        painter.setBrush(body_grad)
        painter.setPen(QPen(ink, 1.4))
        painter.drawEllipse(QRectF(45, 86, 54, 40))
        painter.setPen(Qt.NoPen)
        oval(56, 97, 32, 26, "#EEF4FC")
        # Shoulder armor trim
        painter.setBrush(QColor("#D5E0EE"))
        painter.drawRoundedRect(QRectF(45, 95, 11, 8), 3, 3)
        painter.drawRoundedRect(QRectF(88, 95, 11, 8), 3, 3)
        # Cute white cat paws
        painter.setBrush(QColor("#FFFFFF"))
        painter.setPen(QPen(ink, 1.3))
        painter.drawEllipse(QRectF(45, 114, 21, 13))
        painter.drawEllipse(QRectF(78, 114, 21, 13))
        painter.setPen(Qt.NoPen)

        # Snowy white coat gradient for ears & face (matches white cat taskbar icon)
        coat = QLinearGradient(72, 10, 72, 108)
        coat.setColorAt(0, QColor("#FFFFFF"))
        coat.setColorAt(0.72, QColor("#F5F9FF"))
        coat.setColorAt(1, QColor("#E2ECF7"))

        # Crisp pointed cat ears with dark mecha headset trim & glowing inner sensors
        left_ear = _shape((31, 56), (25, 38, 25, 14, 34, 10), (44, 11, 56, 26, 62, 39), (53, 49, 43, 55, 31, 56))
        right_ear = _shape((82, 39), (88, 26, 100, 11, 110, 10), (119, 14, 119, 38, 113, 56), (101, 55, 91, 49, 82, 39))
        for ear in (left_ear, right_ear):
            painter.fillPath(ear, coat)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(ink, 1.6))
            painter.drawPath(ear)
        painter.setPen(Qt.NoPen)

        # Inner ear glowing cyber triangles
        inner_glow = QColor(accent)
        inner_glow.setAlpha(185)
        painter.fillPath(_shape((36, 44), (33, 31, 33, 20, 38, 18), (44, 21, 51, 30, 54, 40),
                                (48, 45, 41, 46, 36, 44)), inner_glow)
        painter.fillPath(_shape((90, 40), (93, 30, 100, 21, 106, 18), (111, 20, 111, 31, 108, 44),
                                (103, 46, 96, 45, 90, 40)), inner_glow)

        # Sleek mecha headband / ear-cuff bridge
        headband = QPainterPath(QPointF(30, 52))
        headband.cubicTo(48, 29, 96, 29, 114, 52)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor("#39465E"), 4.2, Qt.SolidLine, Qt.RoundCap))
        painter.drawPath(headband)
        painter.setPen(QPen(QColor("#A9B8CF"), 1.2, Qt.SolidLine, Qt.RoundCap))
        painter.drawPath(headband)
        painter.setPen(Qt.NoPen)

        # Iconic white cat head
        painter.setBrush(coat)
        painter.setPen(QPen(ink, 1.6))
        painter.drawEllipse(QRectF(25, 34, 94, 72))
        painter.setPen(Qt.NoPen)

        # Cute mecha-catgirl side headset pods
        for hx in (21, 111):
            painter.setBrush(QColor("#364259"))
            painter.setPen(QPen(ink, 1.3))
            painter.drawRoundedRect(QRectF(hx, 61, 12, 20), 5, 5)
            painter.setPen(Qt.NoPen)
            painter.setBrush(accent)
            painter.drawRoundedRect(QRectF(hx + 4, 65, 4, 12), 2, 2)

        # Soft inner forehead bangs highlight + cute ahoge
        bangs = _shape(
            (46, 44),
            (57, 36, 67, 37, 72, 46),
            (77, 37, 87, 36, 98, 44),
            (88, 51, 79, 53, 72, 49),
            (65, 53, 56, 51, 46, 44),
        )
        painter.fillPath(bangs, QColor("#E2ECF8"))
        ahoge = QPainterPath(QPointF(71, 34))
        ahoge.cubicTo(69, 25, 78, 22, 81, 27)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(ink, 1.7, Qt.SolidLine, Qt.RoundCap))
        painter.drawPath(ahoge)
        painter.setPen(Qt.NoPen)

        # Subtle cyber cheek whiskers
        painter.setPen(QPen(QColor("#9BAAC0"), 1.2, Qt.SolidLine, Qt.RoundCap))
        for side in (-1, 1):
            cx = 72 + side * 32
            painter.drawLine(QPointF(cx, 74), QPointF(cx + side * 9, 72))
            painter.drawLine(QPointF(cx, 80), QPointF(cx + side * 9, 81))
        painter.setPen(Qt.NoPen)

        # Soft anime cheek blush
        blush = QColor("#F7A6BC")
        blush.setAlpha(145)
        oval(40, 77, 13, 5.5, blush)
        oval(91, 77, 13, 5.5, blush)

        # Expressive dark eyes with subtle cyber iris glint
        for x in (53, 91):
            if self.state.emotion == "happy":
                eye = QPainterPath(QPointF(x - 6.5, 72))
                eye.quadTo(x, 61, x + 6.5, 72)
                painter.setPen(QPen(ink, 2.5, Qt.SolidLine, Qt.RoundCap))
                painter.drawPath(eye)
                painter.setPen(Qt.NoPen)
            else:
                eye_h = 17 if self.state.emotion == "alert" else 13.5
                offset = 2.2 if self.state.emotion == "thinking" else 0.0
                oval(x - 5.5 + offset, 69 - eye_h / 2, 11, eye_h, ink)
                iris = QColor(accent)
                iris.setAlpha(210)
                oval(x - 3.2 + offset, 69 + eye_h / 2 - 5.2, 6.4, 3.6, iris)
                oval(x - 2.8 + offset, 69 - eye_h / 2 + 2.2, 3.6, 3.6, "#FFFFFF")
                if self.state.emotion == "working":
                    painter.setPen(QPen(ink, 1.8, Qt.SolidLine, Qt.RoundCap))
                    tilt = 1.5 if x < 72 else -1.5
                    painter.drawLine(QPointF(x - 6, 58 - tilt), QPointF(x + 6, 58 + tilt))
                    painter.setPen(Qt.NoPen)

        # Tiny cat nose
        oval(70, 76, 4.5, 3, ink)

        # Dynamic 30Hz lip-synced mouth (cute :3 cat mouth when closed)
        level = self.state.mouth_open
        if level > .03 or self.state.emotion == "alert":
            h = 3.5 + level * 12.5
            oval(67 - level * 2.2, 84, 10.5 + level * 4.4, h, ink)
            if h >= 6.5:
                oval(69.2, 85 + h * 0.45, 6, h * 0.36, "#F598AE")
        else:
            cat_mouth = QPainterPath(QPointF(64.5, 85.5))
            cat_mouth.quadTo(68.5, 90.5, 72.2, 85.5)
            cat_mouth.quadTo(76.0, 90.5, 80.0, 85.5)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(ink, 1.7, Qt.SolidLine, Qt.RoundCap))
            painter.drawPath(cat_mouth)

        # Collar cyber core gem
        painter.setPen(Qt.NoPen)
        core_glow = QColor(accent)
        core_glow.setAlpha(80)
        oval(64, 103, 16, 16, core_glow)
        oval(67, 106, 10, 10, accent)
        oval(69.5, 108.5, 3.5, 3.5, "#FFFFFF")

        # Signature taskbar-style glowing online status dot on lower-right cheek rim
        dot_ring = QColor("#FFFFFF")
        oval(101, 88, 15, 15, dot_ring)
        oval(103, 90, 11, 11, accent)
        oval(105.5, 92, 3, 3, "#FFFFFF")


class _BubbleTail(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedSize(20, 9)

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(26, 29, 45, 240))
        painter.drawPolygon(QPolygonF([QPointF(0, 0), QPointF(20, 0), QPointF(10, 9)]))
        painter.end()


class KoyoriPetWindow(QWidget):
    chat_submitted = Signal(str)
    ptt_pressed = Signal()
    ptt_released = Signal()
    stop_speaking_requested = Signal()
    mute_toggled = Signal(bool)
    open_settings_requested = Signal(int)
    show_main_window_requested = Signal()
    hide_pet_requested = Signal()
    click_through_requested = Signal(bool)
    chat_profile_menu_requested = Signal(object)
    motion_preset_menu_requested = Signal(object)
    focus_menu_requested = Signal(object)
    visual_chat_requested = Signal()
    spout_height_previewed = Signal(int)
    spout_height_requested = Signal(int)

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setObjectName("KoyoriPetWindow")
        self.setWindowTitle("Koyori 桌宠")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.click_through = False
        self.spout_enabled = False
        self._placed = False
        self._avatar_pack = None
        self._chat_open = False
        self._bubble_dismissed = False
        self._last_text = ""
        self._state = CompanionState()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.setSizeConstraint(QVBoxLayout.SetFixedSize)

        self.bubble = QFrame()
        self.bubble.setObjectName("PetBubble")
        self.bubble.setFixedWidth(292)
        self.bubble.setStyleSheet("""
            QFrame#PetBubble {background:rgba(26,29,45,240);border:1px solid #505569;border-radius:13px}
            QLabel,QCheckBox {color:#F7EEF4}
            QLineEdit {background:#141826;color:#FFF4FA;border:1px solid #636477;border-radius:5px;padding:5px}
            QPushButton {background:#48415F;color:#FFF4FA;border:0;border-radius:5px;padding:5px 8px}
            QPushButton:hover {background:#685780}
            QPushButton:disabled {background:#292938;color:#898391}
        """)
        body = QVBoxLayout(self.bubble)
        body.setContentsMargins(12, 8, 10, 10)
        body.setSpacing(6)
        heading = QHBoxLayout()
        self.bubble_text = QLabel()
        self.bubble_text.setTextFormat(Qt.PlainText)
        self.bubble_text.setWordWrap(True)
        heading.addWidget(self.bubble_text, 1, Qt.AlignTop)
        close = QPushButton("×")
        close.setAccessibleName("收起气泡")
        close.clicked.connect(self._dismiss_bubble)
        heading.addWidget(close, 0, Qt.AlignTop)
        body.addLayout(heading)
        self.chat_area = QWidget()
        chat = QVBoxLayout(self.chat_area)
        chat.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.chat_input = QLineEdit(placeholderText="跟 Koyori 说点什么…")
        self.chat_input.setMaxLength(4000)
        self.chat_input.returnPressed.connect(self._send_chat)
        self.send_button = QPushButton("发送")
        self.send_button.clicked.connect(self._send_chat)
        self.ptt_button = QPushButton("🎙️")
        self.ptt_button.setAccessibleName("按住说话")
        self.ptt_button.setToolTip("按住说话")
        self.ptt_button.hide()
        self.ptt_button.pressed.connect(self.ptt_pressed)
        self.ptt_button.released.connect(self.ptt_released)
        row.addWidget(self.chat_input, 1)
        row.addWidget(self.send_button)
        row.addWidget(self.ptt_button)
        chat.addLayout(row)
        self.cloud_consent = QCheckBox("同意本次对话及勾选画面发送给云端")
        self.cloud_consent.hide()
        chat.addWidget(self.cloud_consent)
        self.attach_window = QCheckBox("📷 陪看绑定窗口")
        chat.addWidget(self.attach_window)
        body.addWidget(self.chat_area)
        self.tail = _BubbleTail(self)
        self.avatar = _PetAvatar(self)
        root.addWidget(self.bubble, 0, Qt.AlignHCenter)
        root.addWidget(self.tail, 0, Qt.AlignHCenter)
        root.addWidget(self.avatar, 0, Qt.AlignHCenter)
        self.avatar.clicked.connect(self.toggle_chat)
        self.avatar.menu_requested.connect(self._show_menu)
        self.avatar.spout_height_previewed.connect(self.spout_height_previewed)
        self.avatar.spout_height_committed.connect(self.spout_height_requested)
        self._sync_bubble()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        if not self._placed:
            self.adjustSize()
            screen = QApplication.primaryScreen().availableGeometry()
            center_x = screen.right() - 18 - self.bubble.width() // 2
            self.move(center_x - self.width() // 2, screen.bottom() - self.height() - 6)
            self._placed = True

    def set_avatar_pack(self, directory: str) -> None:
        if self._avatar_pack == directory:
            return
        self._avatar_pack = directory
        sprites = {}
        if directory:
            for name in (*EMOTIONS, "talking"):
                sprite = QPixmap(str(Path(directory) / f"{name}.png"))
                if not sprite.isNull():
                    sprites[name] = sprite
        self.avatar.sprites = sprites
        self.avatar.update()

    def set_spout_frame(self, frame: QImage) -> None:
        if frame.isNull() and self.avatar.spout_frame.isNull():
            return
        self.avatar.spout_frame = QPixmap.fromImage(frame)
        size = self.avatar.spout_frame.size()
        if frame.isNull():
            size.setWidth(156)
            size.setHeight(144)
            self.avatar.resize_grip.hide()
        if size != self.avatar.size():
            anchor = self.frameGeometry()
            self.avatar.setFixedSize(size)
            self._sync_bubble(anchor)
        self.avatar.update()

    def set_click_through(self, enabled: bool) -> None:
        if self.click_through == enabled:
            return
        if sys.platform == "win32" and QApplication.platformName() == "windows":
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            get_style = user32.GetWindowLongPtrW
            set_style = user32.SetWindowLongPtrW
            get_style.argtypes = (wintypes.HWND, ctypes.c_int)
            get_style.restype = ctypes.c_ssize_t
            set_style.argtypes = (*get_style.argtypes, ctypes.c_ssize_t)
            set_style.restype = ctypes.c_ssize_t
            hwnd = int(self.winId())
            index, transparent = -20, 0x00000020  # GWL_EXSTYLE, WS_EX_TRANSPARENT
            style = get_style(hwnd, index)
            ctypes.set_last_error(0)
            result = set_style(hwnd, index, style | transparent if enabled else style & ~transparent)
            if not result and ctypes.get_last_error():
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            self.setAttribute(Qt.WA_TransparentForMouseEvents, enabled)
        self.click_through = enabled
        if enabled:
            self.avatar.resize_grip.hide()

    def render_state(self, state: CompanionState) -> None:
        self._state = state
        self.avatar.state = state
        self.avatar.update()
        if state.bubble_text != self._last_text:
            self._last_text = state.bubble_text
            self._bubble_dismissed = False
            text = state.bubble_text
            self.bubble_text.setText(text if len(text) <= 360 else text[:359] + "…")
            self._sync_bubble()

    def _sync_bubble(self, geometry=None):
        if geometry is None:
            geometry = self.frameGeometry()
        center_x = geometry.left() + geometry.width() // 2
        bottom_y = geometry.bottom()
        self.chat_area.setVisible(self._chat_open)
        visible = self._chat_open or (bool(self._last_text) and not self._bubble_dismissed)
        self.bubble.setVisible(visible)
        self.tail.setVisible(visible)
        self.layout().activate()
        self.adjustSize()
        if self._placed:
            screen = (QApplication.screenAt(geometry.center()) or self.screen()).availableGeometry()
            x = max(screen.left(), min(center_x - self.width() // 2, screen.right() - self.width() + 1))
            y = max(screen.top(), min(bottom_y, screen.bottom()) - self.height() + 1)
            self.move(x, y)

    def toggle_chat(self) -> None:
        self._chat_open = not self._chat_open
        self._sync_bubble()
        if self._chat_open:
            self.activateWindow()
            self.chat_input.setFocus()

    def _dismiss_bubble(self):
        self._bubble_dismissed = True
        self._chat_open = False
        self.cloud_consent.setChecked(False)
        if not self.cloud_consent.isHidden():
            self.attach_window.setChecked(False)
        self._sync_bubble()

    def set_cloud_consent_required(self, required: bool):
        self.cloud_consent.setVisible(required)
        self.cloud_consent.setChecked(False)

    def take_cloud_consent(self) -> bool:
        accepted = self.cloud_consent.isChecked()
        self.cloud_consent.setChecked(False)
        return accepted

    def take_attach_window(self, *, reset: bool = False) -> bool:
        attached = self.attach_window.isChecked()
        if reset:
            self.attach_window.setChecked(False)
        return attached

    def set_chat_busy(self, busy: bool):
        self.chat_input.setEnabled(not busy)
        self.send_button.setEnabled(not busy)

    def set_ptt_state(self, visible: bool, enabled: bool, held: bool):
        self.ptt_button.setVisible(visible)
        self.ptt_button.setEnabled(enabled)
        self.ptt_button.setText("松开" if held else "🎙️")

    def show_chat_error(self, text: str):
        self.bubble_text.setText(text)
        self._bubble_dismissed = False
        self._sync_bubble()

    def _send_chat(self):
        text = self.chat_input.text().strip()
        if text and self.send_button.isEnabled():
            self.chat_input.clear()
            self.chat_submitted.emit(text)

    def prepare_visual_chat(self, prompt: str) -> None:
        if not self.chat_input.text().strip():
            self.chat_input.setText(prompt)
        self.attach_window.setChecked(True)
        self.set_cloud_consent_required(True)
        self.cloud_consent.setChecked(False)
        if not self._chat_open:
            self.toggle_chat()
        self.cloud_consent.setFocus()

    def _show_menu(self, point: QPoint):
        menu = QMenu(self)
        menu.addAction("收起快捷聊天" if self._chat_open else "展开快捷聊天", self.toggle_chat)
        visual_chat = menu.addAction("看一眼当前画面并聊聊", self.visual_chat_requested.emit)
        visual_chat.setEnabled(self.send_button.isEnabled())
        menu.addAction("打断闭嘴", self.stop_speaking_requested.emit)
        self.focus_menu_requested.emit(menu)
        menu.addAction("恢复语音" if self._state.tts_muted else "静音",
                       lambda: self.mute_toggled.emit(not self._state.tts_muted))
        menu.addAction("锁定鼠标穿透", lambda: self.click_through_requested.emit(True))
        profiles = QMenu("本机模型档位", menu)
        menu.addMenu(profiles)
        self.chat_profile_menu_requested.emit(profiles)
        motion = menu.addMenu("活体动作")
        self.motion_preset_menu_requested.emit(motion)
        if self.spout_enabled:
            menu.addAction("重置桌宠大小（380 px · 可拖右上角或滚轮自由缩放）",
                           lambda: self.spout_height_requested.emit(380))
        menu.addSeparator()
        menu.addAction("打开人设与记忆", lambda: self.open_settings_requested.emit(1))
        menu.addAction("语音与 VTS 设置", lambda: self.open_settings_requested.emit(2))
        menu.addAction("唤起主窗口", self.show_main_window_requested.emit)
        menu.addAction("隐藏桌宠", self.hide_pet_requested.emit)
        menu.exec(point)
        menu.deleteLater()
