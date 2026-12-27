from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QMouseEvent, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

try:
    from shiboken6 import isValid as _is_qt_object_valid
except Exception:  # pragma: no cover - PySide6 always ships shiboken6
    def _is_qt_object_valid(_obj) -> bool:
        return True


CAPTURE_PREVIEW_LIFECYCLE_CONTRACT = "capture_preview_stable_owner_canvas_anchor_v0_1"

class CapturePreviewOverlay(QFrame):
    """Small movable screenshot preview floating over the canvas.

    The overlay is intentionally independent from RuntimeDebugPanel. Runtime /
    Debug Dock remains text-first; screenshots live near the canvas and can later
    be upgraded to live preview without stretching the diagnostics area.
    """

    open_requested = Signal()
    visibility_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CapturePreviewOverlay")
        self.setFrameShape(QFrame.StyledPanel)
        self.setWindowFlags(Qt.Widget)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            "#CapturePreviewOverlay {"
            " background: rgba(11, 17, 24, 230);"
            " border: 1px solid #2B8CFF;"
            " border-radius: 8px;"
            "}"
            "#CapturePreviewOverlay QLabel { color: #D6E2F0; }"
            "#CapturePreviewOverlay QPushButton { padding: 2px 8px; }"
        )

        self._pixmap: QPixmap | None = None
        self._collapsed = False
        self._expanded_size = (300, 202)
        self._collapsed_size = (178, 34)
        self._dragging = False
        self._drag_offset = QPoint()
        self._user_moved = False
        self._anchor_widget: QWidget | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 8)
        root.setSpacing(6)

        header = QHBoxLayout()
        self.title_label = QLabel("截图预览")
        self.title_label.setToolTip("最近一次截图测试的缩略图。拖动浮窗可移动；双击缩略图或点击“打开”查看完整截图。")
        header.addWidget(self.title_label, 1)

        self.open_button = QPushButton("打开")
        self.open_button.setToolTip("打开完整截图预览窗口。")
        self.open_button.clicked.connect(self.open_requested.emit)
        header.addWidget(self.open_button)

        self.collapse_button = QPushButton("−")
        self.collapse_button.setFixedWidth(28)
        self.collapse_button.setToolTip("收起 / 展开截图预览。")
        self.collapse_button.clicked.connect(self.toggle_collapsed)
        header.addWidget(self.collapse_button)

        self.close_button = QPushButton("×")
        self.close_button.setFixedWidth(28)
        self.close_button.setToolTip("隐藏截图预览。下次截图测试会重新显示。")
        self.close_button.clicked.connect(self.hide)
        header.addWidget(self.close_button)
        root.addLayout(header)

        self.image_label = QLabel("暂无截图")
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setMinimumSize(260, 160)
        self.image_label.setStyleSheet("QLabel { border: 1px solid #243244; border-radius: 6px; background: #05080D; color: #AAB7C4; }")
        self.image_label.setToolTip("拖动浮窗可移动；双击打开完整截图。")
        root.addWidget(self.image_label, 1)

        self.resize(*self._expanded_size)
        self.hide()


    def set_anchor_widget(self, widget: QWidget | None) -> None:
        """Anchor the preview to a canvas viewport without owning its lifetime.

        The preview itself is parented to the stable workbench overlay host.  A
        document canvas may be deleted when a tab is closed or replaced, so it
        must never own this widget as a QObject child.
        """
        previous = self._valid_anchor_widget()
        if previous is not None:
            previous.removeEventFilter(self)
        self._anchor_widget = widget if widget is not None and _is_qt_object_valid(widget) else None
        current = self._valid_anchor_widget()
        if current is not None:
            current.installEventFilter(self)
        self.update_position(force=True)

    def _valid_anchor_widget(self) -> QWidget | None:
        widget = self._anchor_widget
        if widget is None:
            return None
        try:
            if not _is_qt_object_valid(widget):
                self._anchor_widget = None
                return None
        except RuntimeError:
            self._anchor_widget = None
            return None
        return widget

    def _anchor_rect(self) -> QRect:
        parent = self.parentWidget()
        if parent is None:
            return QRect()
        anchor = self._valid_anchor_widget()
        if anchor is None or anchor is parent:
            return parent.rect()
        try:
            top_left = anchor.mapTo(parent, QPoint(0, 0))
            return QRect(top_left, anchor.size())
        except RuntimeError:
            self._anchor_widget = None
            return parent.rect()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self._anchor_widget:
            if event.type() == QEvent.Destroy:
                self._anchor_widget = None
            elif event.type() in {QEvent.Resize, QEvent.Move, QEvent.Show}:
                self.update_position()
        return super().eventFilter(watched, event)

    def set_pixmap(self, pixmap: QPixmap | None, *, title: str = "截图预览") -> None:
        self._pixmap = pixmap if pixmap is not None and not pixmap.isNull() else None
        self.title_label.setText(title)
        if self._pixmap is None:
            self.image_label.clear()
            self.image_label.setText("暂无截图")
            self.open_button.setEnabled(False)
        else:
            scaled = self._pixmap.scaled(270, 160, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.image_label.setPixmap(scaled)
            self.image_label.setText("")
            self.open_button.setEnabled(True)
        self.show()
        self.raise_()
        self.update_position()

    def clear_preview(self) -> None:
        self._pixmap = None
        self.image_label.clear()
        self.image_label.setText("暂无截图")
        self.open_button.setEnabled(False)

    def toggle_collapsed(self) -> None:
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = collapsed
        self.image_label.setVisible(not collapsed)
        self.open_button.setVisible(not collapsed)
        self.collapse_button.setText("+" if collapsed else "−")
        self.resize(*(self._collapsed_size if collapsed else self._expanded_size))
        self.update_position()

    def reset_position(self) -> None:
        """Return the overlay to the canvas top-right auto position."""
        self._user_moved = False
        self.update_position(force=True)
        self.raise_()

    def update_position(self, *, force: bool = False) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        if self._user_moved and not force:
            self._move_clamped(self.pos())
            return
        bounds = self._anchor_rect()
        margin = 14
        x = max(bounds.left() + margin, bounds.right() - self.width() - margin + 1)
        y = bounds.top() + margin
        self.move(x, y)

    def _move_clamped(self, pos: QPoint) -> None:
        parent = self.parentWidget()
        if parent is None:
            self.move(pos)
            return
        bounds = self._anchor_rect()
        margin = 4
        min_x = bounds.left() + margin
        min_y = bounds.top() + margin
        max_x = max(min_x, bounds.right() - self.width() - margin + 1)
        max_y = max(min_y, bounds.bottom() - self.height() - margin + 1)
        x = min(max(min_x, pos.x()), max_x)
        y = min(max(min_y, pos.y()), max_y)
        self.move(x, y)


    def showEvent(self, event) -> None:  # noqa: N802
        self.visibility_changed.emit(True)
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self.visibility_changed.emit(False)
        super().hideEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self._drag_offset = event.pos()
            self.raise_()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._dragging:
            self._user_moved = True
            self._move_clamped(self.mapToParent(event.pos() - self._drag_offset))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._dragging and event.button() == Qt.LeftButton:
            self._dragging = False
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._pixmap is not None:
            self.open_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
