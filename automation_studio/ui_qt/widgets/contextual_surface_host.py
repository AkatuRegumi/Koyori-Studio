from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..contextual_workbench import ContextualWorkbenchTarget


CONTEXTUAL_SURFACE_HOST_CONTRACT = (
    "scene_dominant_resizable_movable_contextual_surface_host_v0_3"
)


@dataclass(frozen=True, slots=True)
class _SurfaceEntry:
    key: str
    label: str
    widget: QWidget
    order: int


class ContextualSurfaceHost(QFrame):
    """One overlay host for existing workbench capability providers.

    The host changes presentation dominance only.  Provider widgets remain the
    existing objects and keep their own authority.  Inactive widgets are hidden
    and receive an optional context-active callback so high-frequency work can
    be suspended without creating a second provider implementation.
    """

    close_requested = Signal()
    surface_changed = Signal(str)
    visibility_changed = Signal(bool)
    geometry_changed = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ContextualSurfaceHost")
        self.setProperty("contract", CONTEXTUAL_SURFACE_HOST_CONTRACT)
        # Styling must survive the per-panel objectName assigned by the final shell.
        # A stable dynamic property avoids transparent hosts when objectName changes.
        self.setProperty("contextualSurfaceHost", True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("上下文工作表面")
        self.setAccessibleDescription("未选择上下文目标。按 Escape 关闭当前表面。")
        self._entries: dict[str, _SurfaceEntry] = {}
        self._active_key = ""
        self._target: ContextualWorkbenchTarget | None = None
        self._manual_geometry = False
        self._drag_start_global: QPoint | None = None
        self._resize_start_global: QPoint | None = None
        self._press_geometry = QRect()
        self._resize_edges: tuple[bool, bool, bool, bool] = (False, False, False, False)
        self._resize_handles: list[tuple[str, QWidget, tuple[bool, bool, bool, bool]]] = []
        self._edge_margin = 8
        self._corner_handle_extent = 16
        self.setMouseTracking(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.header = QFrame(self)
        self.header.setObjectName("ContextualSurfaceHeader")
        self.header.setCursor(Qt.SizeAllCursor)
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(12, 8, 10, 8)
        header_layout.setSpacing(8)
        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        self.title_label = QLabel("上下文表面", self.header)
        self.title_label.setObjectName("ContextualSurfaceTitle")
        title_box.addWidget(self.title_label)
        self.identity_label = QLabel("未选择上下文目标", self.header)
        self.identity_label.setObjectName("ContextualSurfaceIdentity")
        self.identity_label.setWordWrap(True)
        title_box.addWidget(self.identity_label)
        header_layout.addLayout(title_box, 1)
        self.status_badge = QLabel("IDLE", self.header)
        self.status_badge.setObjectName("ContextualSurfaceStatus")
        header_layout.addWidget(self.status_badge, 0)
        self.close_button = QPushButton("×", self.header)
        self.close_button.setObjectName("ContextualSurfaceCloseButton")
        self.close_button.setAccessibleName("关闭上下文表面")
        self.close_button.setToolTip("关闭上下文表面（Esc）")
        self.close_button.setFixedWidth(30)
        self.close_button.clicked.connect(self.close_requested)
        header_layout.addWidget(self.close_button, 0)
        root.addWidget(self.header, 0)

        for drag_widget in (self.header, self.title_label, self.identity_label):
            drag_widget.installEventFilter(self)

        self.stack = QStackedWidget(self)
        self.stack.setObjectName("ContextualSurfaceProviderStack")
        self.unavailable_page = QFrame(self.stack)
        self.unavailable_page.setObjectName("ContextualSurfaceUnavailablePage")
        unavailable_layout = QVBoxLayout(self.unavailable_page)
        unavailable_layout.setContentsMargins(24, 24, 24, 24)
        unavailable_layout.addStretch(1)
        self.unavailable_title = QLabel("当前目标不可用", self.unavailable_page)
        self.unavailable_title.setObjectName("ContextualSurfaceUnavailableTitle")
        self.unavailable_title.setAlignment(Qt.AlignCenter)
        unavailable_layout.addWidget(self.unavailable_title)
        self.unavailable_detail = QLabel("缺少正式目标身份。", self.unavailable_page)
        self.unavailable_detail.setObjectName("ContextualSurfaceUnavailableDetail")
        self.unavailable_detail.setAlignment(Qt.AlignCenter)
        self.unavailable_detail.setWordWrap(True)
        unavailable_layout.addWidget(self.unavailable_detail)
        unavailable_layout.addStretch(1)
        self.stack.addWidget(self.unavailable_page)
        root.addWidget(self.stack, 1)
        self._create_resize_handles()

        self.setStyleSheet(
            """
            QFrame[contextualSurfaceHost="true"] {
                background: palette(window);
                border: 1px solid palette(highlight);
                border-radius: 12px;
            }
            QFrame#ContextualSurfaceHeader {
                background: palette(alternate-base);
                border: 0;
                border-bottom: 1px solid palette(mid);
                border-top-left-radius: 12px;
                border-top-right-radius: 12px;
            }
            QLabel#ContextualSurfaceTitle { font-weight: 600; }
            QLabel#ContextualSurfaceIdentity { color: palette(mid); }
            QLabel#ContextualSurfaceStatus {
                border: 1px solid palette(mid);
                border-radius: 7px;
                padding: 2px 7px;
            }
            QFrame#ContextualSurfaceUnavailablePage { border: 0; }
            QLabel#ContextualSurfaceUnavailableTitle { font-weight: 600; }
            """
        )
        self.hide()

    def _create_resize_handles(self) -> None:
        """Create stable host-owned resize hit zones above provider widgets.

        Provider descendants are intentionally never observed.  The handles are
        lifetime-stable children of this host, so resizing remains available even
        when a provider fills the entire content area with buttons, tabs or views.
        """

        definitions = (
            ("left", (True, False, False, False), Qt.SizeHorCursor),
            ("right", (False, True, False, False), Qt.SizeHorCursor),
            ("top", (False, False, True, False), Qt.SizeVerCursor),
            ("bottom", (False, False, False, True), Qt.SizeVerCursor),
            ("top_left", (True, False, True, False), Qt.SizeFDiagCursor),
            ("top_right", (False, True, True, False), Qt.SizeBDiagCursor),
            ("bottom_left", (True, False, False, True), Qt.SizeBDiagCursor),
            ("bottom_right", (False, True, False, True), Qt.SizeFDiagCursor),
        )
        for name, edges, cursor in definitions:
            handle = QWidget(self)
            handle.setObjectName(f"ContextualSurfaceResizeHandle_{name}")
            handle.setAttribute(Qt.WA_StyledBackground, False)
            handle.setMouseTracking(True)
            handle.setCursor(cursor)
            handle.installEventFilter(self)
            handle.show()
            self._resize_handles.append((name, handle, edges))
        self._layout_resize_handles()

    def _layout_resize_handles(self) -> None:
        edge = max(6, int(self._edge_margin))
        corner = max(edge * 2, int(self._corner_handle_extent))
        width = max(0, self.width())
        height = max(0, self.height())
        geometries = {
            "left": QRect(0, corner, edge, max(0, height - corner * 2)),
            "right": QRect(max(0, width - edge), corner, edge, max(0, height - corner * 2)),
            "top": QRect(corner, 0, max(0, width - corner * 2), edge),
            "bottom": QRect(corner, max(0, height - edge), max(0, width - corner * 2), edge),
            "top_left": QRect(0, 0, corner, corner),
            "top_right": QRect(max(0, width - corner), 0, corner, corner),
            "bottom_left": QRect(0, max(0, height - corner), corner, corner),
            "bottom_right": QRect(max(0, width - corner), max(0, height - corner), corner, corner),
        }
        for name, handle, _edges in self._resize_handles:
            handle.setGeometry(geometries[name])
            handle.raise_()

    def resize_handle(self, name: str) -> QWidget | None:
        normalized = str(name or "").strip()
        for handle_name, handle, _edges in self._resize_handles:
            if handle_name == normalized:
                return handle
        return None

    @property
    def has_manual_geometry(self) -> bool:
        return bool(self._manual_geometry)

    def reset_manual_geometry(self) -> None:
        self._manual_geometry = False
        self._drag_start_global = None
        self._resize_start_global = None
        self.unsetCursor()

    def geometry_state(self) -> dict[str, int | bool]:
        rect = self.geometry()
        return {
            "manual": bool(self._manual_geometry),
            "x": int(rect.x()),
            "y": int(rect.y()),
            "width": int(rect.width()),
            "height": int(rect.height()),
        }

    def restore_geometry_state(self, state: object) -> bool:
        if not isinstance(state, dict) or not bool(state.get("manual", False)):
            self.reset_manual_geometry()
            return False
        try:
            rect = QRect(
                int(state.get("x", 0)),
                int(state.get("y", 0)),
                max(300, int(state.get("width", 420))),
                max(240, int(state.get("height", 520))),
            )
        except (TypeError, ValueError):
            self.reset_manual_geometry()
            return False
        self._manual_geometry = True
        self.setGeometry(self._constrained_rect(rect))
        return True

    def constrain_to_parent(self) -> None:
        if self.parentWidget() is None:
            return
        constrained = self._constrained_rect(self.geometry())
        if constrained != self.geometry():
            self.setGeometry(constrained)

    def _constrained_rect(self, rect: QRect) -> QRect:
        parent = self.parentWidget()
        if parent is None:
            return QRect(rect)
        bounds = parent.rect().adjusted(6, 6, -6, -6)
        min_width = min(max(300, self.minimumWidth()), max(220, bounds.width()))
        min_height = min(max(240, self.minimumHeight()), max(180, bounds.height()))
        width = max(min_width, min(rect.width(), max(min_width, bounds.width())))
        height = max(min_height, min(rect.height(), max(min_height, bounds.height())))
        x = min(max(bounds.left(), rect.x()), max(bounds.left(), bounds.right() - width + 1))
        y = min(max(bounds.top(), rect.y()), max(bounds.top(), bounds.bottom() - height + 1))
        return QRect(x, y, width, height)

    def _edge_mask(self, pos) -> tuple[bool, bool, bool, bool]:
        x = int(pos.x())
        y = int(pos.y())
        margin = self._edge_margin
        return (
            x <= margin,
            x >= self.width() - margin,
            y <= margin,
            y >= self.height() - margin,
        )

    def _update_resize_cursor(self, pos) -> None:
        left, right, top, bottom = self._edge_mask(pos)
        if (left and top) or (right and bottom):
            self.setCursor(Qt.SizeFDiagCursor)
        elif (right and top) or (left and bottom):
            self.setCursor(Qt.SizeBDiagCursor)
        elif left or right:
            self.setCursor(Qt.SizeHorCursor)
        elif top or bottom:
            self.setCursor(Qt.SizeVerCursor)
        else:
            self.unsetCursor()

    def _position_in_host(self, watched: QWidget, event) -> QPoint:
        local = event.position().toPoint()
        if watched is self:
            return local
        return watched.mapTo(self, local)

    def _begin_resize_with_edges(
        self, event, edges: tuple[bool, bool, bool, bool]
    ) -> bool:
        if event.button() != Qt.LeftButton or not any(edges):
            return False
        self._resize_edges = edges
        self._resize_start_global = event.globalPosition().toPoint()
        self._press_geometry = QRect(self.geometry())
        self._manual_geometry = True
        event.accept()
        return True

    def _continue_resize(self, event) -> bool:
        if self._resize_start_global is None or not (event.buttons() & Qt.LeftButton):
            return False
        point = event.globalPosition().toPoint()
        delta = point - self._resize_start_global
        left, right, top, bottom = self._resize_edges
        rect = QRect(self._press_geometry)
        if left:
            rect.setLeft(rect.left() + delta.x())
        if right:
            rect.setRight(rect.right() + delta.x())
        if top:
            rect.setTop(rect.top() + delta.y())
        if bottom:
            rect.setBottom(rect.bottom() + delta.y())
        self.setGeometry(self._constrained_rect(rect.normalized()))
        self.geometry_changed.emit(self.geometry_state())
        event.accept()
        return True

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        is_drag_source = any(
            watched is source
            for source in (self.header, self.title_label, self.identity_label)
        )
        resize_edges = next(
            (edges for _name, source, edges in self._resize_handles if watched is source),
            None,
        )

        if is_drag_source:
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self.raise_()
                self._drag_start_global = event.globalPosition().toPoint()
                self._press_geometry = QRect(self.geometry())
                self._manual_geometry = True
                event.accept()
                return True
            if event.type() == QEvent.MouseMove and self._drag_start_global is not None:
                point = event.globalPosition().toPoint()
                delta = point - self._drag_start_global
                rect = QRect(self._press_geometry)
                rect.translate(delta)
                self.setGeometry(self._constrained_rect(rect))
                self.geometry_changed.emit(self.geometry_state())
                event.accept()
                return True
            if event.type() == QEvent.MouseButtonRelease and self._drag_start_global is not None:
                self._drag_start_global = None
                self.geometry_changed.emit(self.geometry_state())
                event.accept()
                return True

        if resize_edges is not None:
            if event.type() == QEvent.MouseButtonPress:
                self.raise_()
                if self._begin_resize_with_edges(event, resize_edges):
                    return True
            if event.type() == QEvent.MouseMove and self._continue_resize(event):
                return True
            if event.type() == QEvent.MouseButtonRelease and self._resize_start_global is not None:
                self._resize_start_global = None
                self._resize_edges = (False, False, False, False)
                self.geometry_changed.emit(self.geometry_state())
                event.accept()
                return True
        return super().eventFilter(watched, event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._layout_resize_handles()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.raise_()
            edges = self._edge_mask(event.position())
            if any(edges):
                self._resize_edges = edges
                self._resize_start_global = event.globalPosition().toPoint()
                self._press_geometry = QRect(self.geometry())
                self._manual_geometry = True
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._resize_start_global is not None and event.buttons() & Qt.LeftButton:
            point = event.globalPosition().toPoint()
            delta = point - self._resize_start_global
            left, right, top, bottom = self._resize_edges
            rect = QRect(self._press_geometry)
            if left:
                rect.setLeft(rect.left() + delta.x())
            if right:
                rect.setRight(rect.right() + delta.x())
            if top:
                rect.setTop(rect.top() + delta.y())
            if bottom:
                rect.setBottom(rect.bottom() + delta.y())
            self.setGeometry(self._constrained_rect(rect.normalized()))
            self.geometry_changed.emit(self.geometry_state())
            event.accept()
            return
        self._update_resize_cursor(event.position())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._resize_start_global is not None:
            self._resize_start_global = None
            self._resize_edges = (False, False, False, False)
            self.geometry_changed.emit(self.geometry_state())
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._resize_start_global is None:
            self.unsetCursor()
        super().leaveEvent(event)

    @property
    def active_key(self) -> str:
        return self._active_key

    @property
    def target(self) -> ContextualWorkbenchTarget | None:
        return self._target

    def is_logically_visible(self) -> bool:
        """Return the host's own presentation state, independent of ancestors.

        ``QWidget.isVisible()`` is false while an ancestor window has not yet
        been shown, even after this host has explicitly selected and shown a
        surface.  Layout persistence and contextual ownership need the host's
        logical state instead: one active key and no explicit ``hide()`` on the
        host itself.
        """

        return bool(self._active_key and not self.isHidden())

    def add_surface(self, key: str, label: str, widget: QWidget) -> None:
        normalized = str(key or "").strip()
        if not normalized:
            raise ValueError("surface key must not be empty")
        if normalized in self._entries:
            raise ValueError(f"duplicate contextual surface key: {normalized}")
        entry = _SurfaceEntry(normalized, str(label or normalized), widget, len(self._entries))
        self._entries[normalized] = entry
        widget.setParent(self.stack)
        self.stack.addWidget(widget)
        widget.hide()
        self._set_widget_active(widget, False)

    def surface(self, key: str) -> QWidget | None:
        entry = self._entries.get(str(key or ""))
        return entry.widget if entry is not None else None

    def surface_keys(self) -> tuple[str, ...]:
        return tuple(
            item.key for item in sorted(self._entries.values(), key=lambda item: item.order)
        )

    def show_surface(
        self,
        key: str,
        *,
        target: ContextualWorkbenchTarget | None = None,
        title: str = "",
        identity: str = "",
    ) -> bool:
        entry = self._entries.get(str(key or ""))
        if entry is None:
            return False
        self._deactivate_current()
        self._target = target
        self._active_key = entry.key
        self.stack.setCurrentWidget(entry.widget)
        entry.widget.show()
        self._set_widget_active(entry.widget, True)
        self.title_label.setText(title or (target.title if target is not None else entry.label))
        self.identity_label.setText(
            identity
            or (target.identity_label if target is not None else f"surface={entry.key}")
        )
        self.status_badge.setText("AVAILABLE")
        self.setAccessibleDescription(
            f"{self.title_label.text()}。{self.identity_label.text()}。状态 AVAILABLE。"
        )
        self.show()
        self.raise_()
        self._layout_resize_handles()
        self.surface_changed.emit(entry.key)
        self.visibility_changed.emit(True)
        return True

    def show_unavailable(self, target: ContextualWorkbenchTarget) -> None:
        self._deactivate_current()
        self._target = target
        self._active_key = "unavailable"
        self.title_label.setText(target.title or "上下文目标不可用")
        self.identity_label.setText(target.identity_label or "unmapped contextual target")
        self.status_badge.setText("UNAVAILABLE")
        self.unavailable_title.setText(target.subtitle or "当前目标不可用")
        self.unavailable_detail.setText(
            f"{target.diagnostic_code or 'CONTEXTUAL_TARGET_NOT_AVAILABLE'}\n"
            "未显示旧编辑器、旧视口或任意替代 Provider。"
        )
        self.stack.setCurrentWidget(self.unavailable_page)
        self.setAccessibleDescription(
            f"{self.title_label.text()}。{self.identity_label.text()}。状态 UNAVAILABLE。"
            f"{target.diagnostic_code or 'CONTEXTUAL_TARGET_NOT_AVAILABLE'}。"
        )
        self.show()
        self.raise_()
        self._layout_resize_handles()
        self.surface_changed.emit("unavailable")
        self.visibility_changed.emit(True)

    def clear(self) -> None:
        was_visible = self.is_logically_visible()
        self._deactivate_current()
        self._target = None
        self._active_key = ""
        self.setAccessibleDescription("未选择上下文目标。按 Escape 关闭当前表面。")
        self.hide()
        if was_visible:
            self.visibility_changed.emit(False)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.key() == Qt.Key_Escape and self.is_logically_visible():
            self.close_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def _deactivate_current(self) -> None:
        if self._active_key in self._entries:
            widget = self._entries[self._active_key].widget
            self._set_widget_active(widget, False)
            widget.hide()

    @staticmethod
    def _set_widget_active(widget: QWidget, active: bool) -> None:
        for name in ("set_context_active", "set_contextual_active", "set_active"):
            setter = getattr(widget, name, None)
            if callable(setter):
                try:
                    setter(bool(active))
                except TypeError:
                    pass
                break


__all__ = [
    "CONTEXTUAL_SURFACE_HOST_CONTRACT",
    "ContextualSurfaceHost",
]
