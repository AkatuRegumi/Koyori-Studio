"""Read-only thumbnail and full-size views for recognition templates."""

from pathlib import PurePosixPath

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QScrollArea, QToolButton, QVBoxLayout, QWidget,
)


class TemplatePreviewStrip(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel("识别模板预览"))
        self._scroll = QScrollArea(widgetResizable=True)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setFixedHeight(112)
        layout.addWidget(self._scroll)
        self.hide()

    def set_templates(self, templates):
        images = []
        for relative, data in templates:
            image = QPixmap()
            if not image.loadFromData(data, "PNG"):
                raise ValueError("识别模板 PNG 无法显示")
            images.append((relative, image))
        row = QWidget()
        items = QHBoxLayout(row)
        items.setContentsMargins(4, 2, 4, 2)
        for relative, image in images:
            dimensions = f"{image.width()}×{image.height()}"
            name = PurePosixPath(relative).name
            button = QToolButton(toolButtonStyle=Qt.ToolButtonTextUnderIcon)
            button.setText(f"{name if len(name) <= 24 else name[:9] + '…' + name[-12:]}\n{dimensions}")
            button.setToolTip(f"{relative} · {dimensions}")
            button.setIcon(QIcon(image.scaled(68, 52, Qt.KeepAspectRatio, Qt.FastTransformation)))
            button.setIconSize(QSize(68, 52))
            button.clicked.connect(lambda _=False, path=relative, pixmap=image: self._show_image(path, pixmap))
            items.addWidget(button)
        items.addStretch()
        self._scroll.setWidget(row)
        self.setVisible(bool(images))

    def _show_image(self, relative, image):
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowTitle("识别模板 · " + relative)
        layout = QVBoxLayout(dialog)
        preview = QLabel(alignment=Qt.AlignCenter)
        preview.setPixmap(image.scaled(600, 400, Qt.KeepAspectRatio, Qt.FastTransformation))
        layout.addWidget(preview)
        layout.addWidget(QLabel(f"{relative} · {image.width()}×{image.height()}", textFormat=Qt.PlainText))
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(dialog.close)
        layout.addWidget(close)
        dialog.show()
