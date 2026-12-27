from __future__ import annotations

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import QAbstractButton, QTabWidget, QWidget


class DocumentWorkspace(QTabWidget):
    """Movable, closable tab host for independent Blueprint canvases."""

    document_activated = Signal(str)
    document_close_requested = Signal(str)
    document_order_changed = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("MultiBlueprintDocumentWorkspace")
        self.setDocumentMode(True)
        self.setTabsClosable(True)
        self.setMovable(True)
        self.setElideMode(Qt.ElideRight)
        self.currentChanged.connect(self._emit_current_document)
        self.tabCloseRequested.connect(self._emit_close_document)
        self.tabBar().tabMoved.connect(self._emit_document_order)
        QTimer.singleShot(0, self._localize_tab_close_buttons)

    def add_document(self, document_id: str, widget: QWidget, title: str) -> int:
        index = self.addTab(widget, title)
        self.tabBar().setTabData(index, str(document_id))
        QTimer.singleShot(0, self._localize_tab_close_buttons)
        return index

    def document_id_at(self, index: int) -> str:
        if index < 0 or index >= self.count():
            return ""
        return str(self.tabBar().tabData(index) or "")

    def current_document_id(self) -> str:
        return self.document_id_at(self.currentIndex())

    def index_for_document(self, document_id: str) -> int:
        target = str(document_id or "")
        for index in range(self.count()):
            if self.document_id_at(index) == target:
                return index
        return -1

    def activate_document(self, document_id: str) -> bool:
        index = self.index_for_document(document_id)
        if index < 0:
            return False
        self.setCurrentIndex(index)
        return True

    def set_document_title(self, document_id: str, title: str) -> None:
        index = self.index_for_document(document_id)
        if index >= 0:
            self.setTabText(index, str(title))
            self.setTabToolTip(index, str(title).replace("▶ ", "").replace(" *", ""))

    def remove_document(self, document_id: str) -> QWidget | None:
        index = self.index_for_document(document_id)
        if index < 0:
            return None
        widget = self.widget(index)
        self.removeTab(index)
        return widget

    def ordered_document_ids(self) -> list[str]:
        return [self.document_id_at(index) for index in range(self.count())]

    def _localize_tab_close_buttons(self) -> None:
        for button in self.tabBar().findChildren(QAbstractButton):
            if button.objectName() in {"ScrollLeftButton", "ScrollRightButton"}:
                continue
            button.setToolTip("关闭标签页")

    def _emit_current_document(self, index: int) -> None:
        document_id = self.document_id_at(index)
        if document_id:
            self.document_activated.emit(document_id)

    def _emit_close_document(self, index: int) -> None:
        document_id = self.document_id_at(index)
        if document_id:
            self.document_close_requested.emit(document_id)

    def _emit_document_order(self, _from_index: int, _to_index: int) -> None:
        self.document_order_changed.emit(self.ordered_document_ids())
