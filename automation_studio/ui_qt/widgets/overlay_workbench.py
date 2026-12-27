from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPropertyAnimation,
    QRect,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)


AUTO_HIDE_OVERLAY_WORKBENCH_CONTRACT = "auto_hide_overlay_workbench_v0_2"
LEGACY_AUTO_HIDE_OVERLAY_WORKBENCH_CONTRACT = "auto_hide_overlay_workbench_v0_1"
OVERLAY_DRAWER_PIN_CONTRACT = "overlay_drawer_pin_v0_1"
DOCUMENT_TAB_SAFE_AREA_CONTRACT = "document_tab_safe_area_v0_1"
OVERLAY_EDGE_RAIL_CONTRACT = "overlay_edge_rail_v0_1"
OVERLAY_DRAWER_CONTRACT = "overlay_drawer_v0_1"
OVERLAY_PLACEMENT_CONTRACT = "overlay_placement_manager_v0_1"


@dataclass(frozen=True)
class _PanelEntry:
    key: str
    label: str
    side: str
    widget: QWidget
    order: int


class _ResizeHandle(QFrame):
    resize_delta = Signal(int)

    def __init__(self, side: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.side = side
        self._start_global = None
        self.setObjectName("OverlayDrawerResizeHandle")
        if side in {"left", "right"}:
            self.setFixedWidth(5)
            self.setCursor(Qt.SizeHorCursor)
        else:
            self.setFixedHeight(5)
            self.setCursor(Qt.SizeVerCursor)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._start_global = event.globalPosition().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._start_global is None or not (event.buttons() & Qt.LeftButton):
            super().mouseMoveEvent(event)
            return
        point = event.globalPosition().toPoint()
        if self.side == "left":
            delta = point.x() - self._start_global.x()
        elif self.side == "right":
            delta = self._start_global.x() - point.x()
        else:
            delta = self._start_global.y() - point.y()
        if delta:
            self.resize_delta.emit(int(delta))
            self._start_global = point
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._start_global = None
        super().mouseReleaseEvent(event)


class OverlayDrawer(QFrame):
    close_requested = Signal(str)
    pin_changed = Signal(str, bool)
    size_delta_requested = Signal(str, int)

    def __init__(self, side: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        if side not in {"left", "right", "bottom"}:
            raise ValueError(f"unsupported drawer side: {side}")
        self.side = side
        self.active_key = ""
        self.setObjectName(f"OverlayDrawer_{side}")
        self.setFrameShape(QFrame.StyledPanel)
        self.setAttribute(Qt.WA_StyledBackground, True)

        self.stack = QStackedWidget(self)
        self.stack.setObjectName(f"OverlayDrawerStack_{side}")
        self.title = QLabel("", self)
        self.title.setObjectName("OverlayDrawerTitle")
        self.pin_button = QToolButton(self)
        self.pin_button.setObjectName("OverlayDrawerPinButton")
        self.pin_button.setText("钉")
        self.pin_button.setCheckable(True)
        self.pin_button.setFixedSize(30, 26)
        self.pin_button.setToolTip("固定抽屉：点击画布或按 Esc 时保持打开")
        self.pin_button.toggled.connect(self._on_pin_toggled)

        self.close_button = QPushButton("×", self)
        self.close_button.setObjectName("OverlayDrawerCloseButton")
        self.close_button.setFixedSize(26, 26)
        self.close_button.setToolTip("关闭面板")
        self.close_button.clicked.connect(lambda: self.close_requested.emit(self.side))

        header = QWidget(self)
        header.setObjectName("OverlayDrawerHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(10, 6, 6, 6)
        header_layout.setSpacing(6)
        header_layout.addWidget(self.title, 1)
        header_layout.addWidget(self.pin_button, 0)
        header_layout.addWidget(self.close_button, 0)

        content = QWidget(self)
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        content_layout.addWidget(header, 0)
        content_layout.addWidget(self.stack, 1)

        self.resize_handle = _ResizeHandle(side, self)
        self.resize_handle.resize_delta.connect(
            lambda delta: self.size_delta_requested.emit(self.side, int(delta))
        )

        if side == "left":
            root = QHBoxLayout(self)
            root.addWidget(content, 1)
            root.addWidget(self.resize_handle, 0)
        elif side == "right":
            root = QHBoxLayout(self)
            root.addWidget(self.resize_handle, 0)
            root.addWidget(content, 1)
        else:
            root = QVBoxLayout(self)
            root.addWidget(self.resize_handle, 0)
            root.addWidget(content, 1)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.hide()


    def _on_pin_toggled(self, checked: bool) -> None:
        self.pin_button.setToolTip(
            "取消固定：恢复点击画布或按 Esc 自动收回"
            if checked
            else "固定抽屉：点击画布或按 Esc 时保持打开"
        )
        self.pin_changed.emit(self.side, bool(checked))

    def set_pinned(self, pinned: bool) -> None:
        pinned = bool(pinned)
        self.pin_button.blockSignals(True)
        self.pin_button.setChecked(pinned)
        self.pin_button.blockSignals(False)
        self.pin_button.setToolTip(
            "取消固定：恢复点击画布或按 Esc 自动收回"
            if pinned
            else "固定抽屉：点击画布或按 Esc 时保持打开"
        )

    def is_pinned(self) -> bool:
        return bool(self.pin_button.isChecked())

    def add_panel(self, widget: QWidget) -> int:
        widget.setParent(self.stack)
        return self.stack.addWidget(widget)

    def set_panel(self, key: str, label: str, widget: QWidget) -> None:
        index = self.stack.indexOf(widget)
        if index < 0:
            index = self.add_panel(widget)
        self.stack.setCurrentIndex(index)
        self.active_key = str(key)
        self.title.setText(str(label))


class WorkbenchEdgeRail(QFrame):
    panel_clicked = Signal(str)

    def __init__(self, side: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        if side not in {"left", "right", "bottom"}:
            raise ValueError(f"unsupported rail side: {side}")
        self.side = side
        self.setObjectName(f"WorkbenchEdgeRail_{side}")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._buttons: dict[str, QToolButton] = {}
        if side == "bottom":
            layout = QHBoxLayout(self)
            layout.addStretch(1)
        else:
            layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        self._layout = layout

    def add_panel(self, key: str, label: str) -> None:
        button = QToolButton(self)
        button.setObjectName(f"EdgeRailButton_{key}")
        button.setCheckable(True)
        button.setAutoRaise(False)
        if self.side == "bottom":
            button.setText(str(label))
            button.setMinimumWidth(78)
            insert_index = max(0, self._layout.count() - 1)
            self._layout.insertWidget(insert_index, button)
        else:
            compact = str(label).replace("全局监视器", "全局\n监视").replace("节点库", "节点\n库")
            button.setText(compact)
            button.setFixedWidth(40)
            button.setMinimumHeight(48)
            self._layout.addWidget(button)
        button.clicked.connect(lambda _checked=False, panel_key=key: self.panel_clicked.emit(panel_key))
        self._buttons[str(key)] = button

    def set_active(self, key: str) -> None:
        normalized = str(key or "")
        for panel_key, button in self._buttons.items():
            button.blockSignals(True)
            button.setChecked(panel_key == normalized)
            button.blockSignals(False)


class WorkbenchOverlayHost(QWidget):
    panel_visibility_changed = Signal(str, bool)
    current_panel_changed = Signal(str)

    DEFAULT_SIZES = {"left": 340, "right": 400, "bottom": 300}
    MIN_SIZES = {"left": 240, "right": 280, "bottom": 180}
    MAX_RATIOS = {"left": 0.55, "right": 0.60, "bottom": 0.65}

    def __init__(self, base_widget: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("WorkbenchOverlayHost")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.base_widget = base_widget
        self.base_widget.setParent(self)
        self._entries: dict[str, _PanelEntry] = {}
        self._active_by_side = {"left": "", "right": "", "bottom": ""}
        self._pinned_by_side = {"left": False, "right": False, "bottom": False}
        self._drawer_sizes = dict(self.DEFAULT_SIZES)
        self._animations: dict[str, QPropertyAnimation] = {}
        self._runtime_island: QWidget | None = None
        self._relayout_pending = False

        self.rails = {
            side: WorkbenchEdgeRail(side, self) for side in ("left", "right", "bottom")
        }
        self.drawers = {
            side: OverlayDrawer(side, self) for side in ("left", "right", "bottom")
        }
        for side, rail in self.rails.items():
            rail.panel_clicked.connect(self.toggle_panel)
        for side, drawer in self.drawers.items():
            drawer.close_requested.connect(self.close_side)
            drawer.pin_changed.connect(self.set_side_pinned)
            drawer.size_delta_requested.connect(self._resize_drawer)

        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self.base_widget.installEventFilter(self)
        tab_bar_getter = getattr(self.base_widget, "tabBar", None)
        if callable(tab_bar_getter):
            tab_bar = tab_bar_getter()
            if tab_bar is not None:
                tab_bar.installEventFilter(self)
        current_changed = getattr(self.base_widget, "currentChanged", None)
        if current_changed is not None:
            current_changed.connect(lambda _index: self._schedule_layout())

    def set_runtime_island(self, widget: QWidget) -> None:
        self._runtime_island = widget
        widget.setParent(self)
        layout_changed = getattr(widget, "layout_changed", None)
        if layout_changed is not None:
            layout_changed.connect(self._schedule_layout)
        widget.show()
        self._layout_children()

    def add_panel(self, key: str, label: str, widget: QWidget, *, side: str) -> None:
        normalized = str(key or "").strip()
        if not normalized:
            raise ValueError("panel key must not be empty")
        if normalized in self._entries:
            raise ValueError(f"duplicate panel key: {normalized}")
        if side not in self.drawers:
            raise ValueError(f"unsupported panel side: {side}")
        entry = _PanelEntry(normalized, str(label or normalized), side, widget, len(self._entries))
        self._entries[normalized] = entry
        self.drawers[side].add_panel(widget)
        self.rails[side].add_panel(normalized, entry.label)
        widget.show()

    def panel(self, key: str) -> QWidget | None:
        entry = self._entries.get(str(key or ""))
        return entry.widget if entry else None

    def panel_keys(self) -> list[str]:
        return [item.key for item in sorted(self._entries.values(), key=lambda item: item.order)]

    def active_panel_key(self, side: str | None = None) -> str:
        if side is not None:
            return self._active_by_side.get(side, "")
        for candidate in ("left", "right", "bottom"):
            if self.drawers[candidate].isVisible():
                return self._active_by_side[candidate]
        return ""

    def is_panel_visible(self, key: str) -> bool:
        entry = self._entries.get(str(key or ""))
        if entry is None:
            return False
        return bool(
            self.drawers[entry.side].isVisible()
            and self._active_by_side[entry.side] == entry.key
        )

    def is_side_pinned(self, side: str) -> bool:
        return bool(self._pinned_by_side.get(str(side or ""), False))

    def set_side_pinned(self, side: str, pinned: bool) -> None:
        normalized = str(side or "")
        if normalized not in self.drawers:
            return
        value = bool(pinned)
        self._pinned_by_side[normalized] = value
        self.drawers[normalized].set_pinned(value)
        self._layout_children()

    def set_panel_pinned(self, key: str, pinned: bool) -> bool:
        entry = self._entries.get(str(key or ""))
        if entry is None:
            return False
        self.set_side_pinned(entry.side, pinned)
        return True

    def show_panel(self, key: str, *, animate: bool = True) -> bool:
        entry = self._entries.get(str(key or ""))
        if entry is None:
            return False
        # Keep pinned drawers open; only transient drawers auto-hide when another
        # side is activated. This preserves canvas-first behavior without bringing
        # back fixed splitter columns.
        for side in self.drawers:
            if side != entry.side and not self.is_side_pinned(side):
                self.close_side(side, animate=False)
        drawer = self.drawers[entry.side]
        previous_key = self._active_by_side[entry.side]
        was_visible = drawer.isVisible()
        drawer.set_panel(entry.key, entry.label, entry.widget)
        self._active_by_side[entry.side] = entry.key
        self.rails[entry.side].set_active(entry.key)
        self._layout_children()
        target = self._drawer_target_geometry(entry.side)
        if not drawer.isVisible():
            drawer.show()
            drawer.raise_()
            self._layout_runtime_island(self.rect(), rail_w=46)
            self._animate_geometry(
                entry.side,
                drawer,
                self._drawer_closed_geometry(entry.side, target),
                target,
                hide_after=False,
                enabled=animate,
            )
        else:
            drawer.setGeometry(target)
            drawer.raise_()
        self._raise_overlay_order()
        if previous_key != entry.key:
            if previous_key and was_visible:
                self.panel_visibility_changed.emit(previous_key, False)
            self.panel_visibility_changed.emit(entry.key, True)
            self.current_panel_changed.emit(entry.key)
        elif not was_visible:
            self.panel_visibility_changed.emit(entry.key, True)
            self.current_panel_changed.emit(entry.key)
        return True

    def hide_panel(self, key: str, *, animate: bool = True) -> bool:
        entry = self._entries.get(str(key or ""))
        if entry is None or self._active_by_side[entry.side] != entry.key:
            return False
        self.close_side(entry.side, animate=animate)
        return True

    def toggle_panel(self, key: str) -> None:
        if self.is_panel_visible(key):
            self.hide_panel(key)
        else:
            self.show_panel(key)

    def close_side(self, side: str, *, animate: bool = True) -> None:
        drawer = self.drawers.get(side)
        if drawer is None or not drawer.isVisible():
            return
        key = self._active_by_side.get(side, "")
        target = self._drawer_target_geometry(side)
        closed = self._drawer_closed_geometry(side, target)
        self._animate_geometry(side, drawer, target, closed, hide_after=True, enabled=animate)
        self.rails[side].set_active("")
        if key:
            self.panel_visibility_changed.emit(key, False)

    def close_all_drawers(self, *, animate: bool = False) -> None:
        for side in ("left", "right", "bottom"):
            self.close_side(side, animate=animate)

    def reset_default_layout(self) -> None:
        self._drawer_sizes = dict(self.DEFAULT_SIZES)
        for side in ("left", "right", "bottom"):
            # A default-layout fallback is also the recovery path for damaged or
            # incompatible persisted workbench state.  It must therefore clear
            # both visibility and remembered active drawer keys instead of only
            # hiding currently visible drawers; otherwise a stale active key can
            # be resurrected by Qt visibility/state churn during window startup.
            animation = self._animations.pop(side, None)
            if animation is not None:
                animation.stop()
                animation.deleteLater()
            self._pinned_by_side[side] = False
            self._active_by_side[side] = ""
            self.drawers[side].active_key = ""
            self.drawers[side].set_pinned(False)
            self.drawers[side].hide()
            self.rails[side].set_active("")
        self._layout_children()

    def export_state(self) -> dict[str, Any]:
        return {
            "schema_version": AUTO_HIDE_OVERLAY_WORKBENCH_CONTRACT,
            "drawer_sizes": dict(self._drawer_sizes),
            "active_by_side": dict(self._active_by_side),
            "pinned_by_side": dict(self._pinned_by_side),
            "open_sides": [
                side for side, drawer in self.drawers.items() if drawer.isVisible()
            ],
        }

    def restore_state(self, state: Any) -> bool:
        if not isinstance(state, dict):
            return False
        if str(state.get("schema_version") or "") not in {
            "",
            LEGACY_AUTO_HIDE_OVERLAY_WORKBENCH_CONTRACT,
            AUTO_HIDE_OVERLAY_WORKBENCH_CONTRACT,
        }:
            return False
        sizes = state.get("drawer_sizes")
        if isinstance(sizes, dict):
            for side in self._drawer_sizes:
                try:
                    self._drawer_sizes[side] = max(
                        self.MIN_SIZES[side],
                        int(sizes.get(side, self.DEFAULT_SIZES[side])),
                    )
                except Exception:
                    self._drawer_sizes[side] = self.DEFAULT_SIZES[side]
        active = state.get("active_by_side")
        if isinstance(active, dict):
            for side in self._active_by_side:
                key = str(active.get(side) or "")
                if key in self._entries and self._entries[key].side == side:
                    self._active_by_side[side] = key
        pinned = state.get("pinned_by_side")
        for side in self._pinned_by_side:
            value = bool(pinned.get(side, False)) if isinstance(pinned, dict) else False
            self._pinned_by_side[side] = value
            self.drawers[side].set_pinned(value)

        self.close_all_drawers(animate=False)
        open_sides = state.get("open_sides")
        if not isinstance(open_sides, list):
            legacy_open = str(state.get("open_side") or "")
            open_sides = [legacy_open] if legacy_open else []
        ordered_sides = [side for side in ("left", "right", "bottom") if side in open_sides]
        # Restore pinned sides first so show_panel() does not auto-close them.
        ordered_sides.sort(key=lambda side: (not self.is_side_pinned(side), ("left", "right", "bottom").index(side)))
        for side in ordered_sides:
            key = self._active_by_side.get(side, "")
            if key:
                self.show_panel(key, animate=False)
        self._layout_children()
        return True

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._layout_children()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if watched is self.base_widget or watched is self._document_tab_bar():
            if event.type() in {
                QEvent.Resize,
                QEvent.Show,
                QEvent.Hide,
                QEvent.LayoutRequest,
                QEvent.StyleChange,
            }:
                self._schedule_layout()

        if event.type() == QEvent.KeyPress and getattr(event, "key", lambda: None)() == Qt.Key_Escape:
            if self.close_unpinned_drawers(animate=True):
                return True
        if event.type() == QEvent.MouseButtonPress and any(
            drawer.isVisible() and not self.is_side_pinned(side)
            for side, drawer in self.drawers.items()
        ):
            try:
                global_point = event.globalPosition().toPoint()
            except Exception:
                return False
            local = self.mapFromGlobal(global_point)
            if not self.rect().contains(local):
                return False
            widget = QApplication.widgetAt(global_point)
            if self._is_overlay_widget(widget):
                return False
            self.close_unpinned_drawers(animate=True)
        return False

    def close_unpinned_drawers(self, *, animate: bool = True) -> bool:
        closed = False
        for side, drawer in self.drawers.items():
            if drawer.isVisible() and not self.is_side_pinned(side):
                self.close_side(side, animate=animate)
                closed = True
        return closed

    def _is_overlay_widget(self, widget: QWidget | None) -> bool:
        current = widget
        while current is not None:
            if current in self.drawers.values() or current in self.rails.values():
                return True
            if self._runtime_island is not None and current is self._runtime_island:
                return True
            current = current.parentWidget()
        return False

    def _document_tab_bar(self) -> QWidget | None:
        getter = getattr(self.base_widget, "tabBar", None)
        if not callable(getter):
            return None
        try:
            return getter()
        except Exception:
            return None

    def _content_top(self) -> int:
        """Return the first y-coordinate below the document tab bar.

        Edge rails, drawers and the runtime island must never cover the first
        document tab. The value is derived from the live QTabBar geometry so DPI
        and platform style changes do not require hard-coded offsets.
        """
        tab_bar = self._document_tab_bar()
        if tab_bar is None or not tab_bar.isVisible():
            return 0
        try:
            mapped = tab_bar.mapTo(self, QPoint(0, tab_bar.height()))
            return max(0, min(self.height(), int(mapped.y())))
        except Exception:
            return max(0, int(tab_bar.height()))

    def _schedule_layout(self) -> None:
        if self._relayout_pending:
            return
        self._relayout_pending = True

        def _apply() -> None:
            self._relayout_pending = False
            self._layout_children()

        QTimer.singleShot(0, _apply)

    def _layout_children(self) -> None:
        rect = self.rect()
        self.base_widget.setGeometry(rect)
        rail_w = 46
        rail_h = 34
        content_top = self._content_top()
        bottom_y = max(content_top, rect.height() - rail_h)
        side_height = max(0, bottom_y - content_top)
        self.rails["left"].setGeometry(0, content_top, rail_w, side_height)
        self.rails["right"].setGeometry(
            max(0, rect.width() - rail_w), content_top, rail_w, side_height
        )
        self.rails["bottom"].setGeometry(0, bottom_y, rect.width(), rail_h)
        for side, drawer in self.drawers.items():
            if drawer.isVisible() and side not in self._animations:
                drawer.setGeometry(self._drawer_target_geometry(side))
        self._layout_runtime_island(rect, rail_w=rail_w, content_top=content_top)
        self._raise_overlay_order()

    # compact_runtime_hud_v0_1 keeps the expanded one-line HUD readable.
    def _layout_runtime_island(self, rect: QRect, *, rail_w: int, content_top: int | None = None) -> None:
        island = self._runtime_island
        if island is None:
            return
        margin = 10
        if content_top is None:
            content_top = self._content_top()
        safe_left = rail_w + margin
        safe_right = rect.width() - rail_w - margin
        left_drawer = self.drawers["left"]
        right_drawer = self.drawers["right"]
        if left_drawer.isVisible():
            safe_left = max(safe_left, self._drawer_target_geometry("left").right() + margin)
        if right_drawer.isVisible():
            safe_right = min(safe_right, self._drawer_target_geometry("right").left() - margin)
        available = max(180, safe_right - safe_left)
        desired_normal = 680
        compact = available < desired_normal
        setter = getattr(island, "set_compact", None)
        if callable(setter):
            setter(compact)
        island.ensurePolished()
        island.updateGeometry()
        hint = island.sizeHint()
        minimum_width = 230 if compact else 460
        width = max(minimum_width, min(760, hint.width()))
        width = min(width, available)
        height = max(48, hint.height())
        x = max(safe_left, safe_right - width)
        island.setGeometry(x, content_top + margin, width, height)
        island.setProperty("placement_contract", OVERLAY_PLACEMENT_CONTRACT)

    def _raise_overlay_order(self) -> None:
        for drawer in self.drawers.values():
            if drawer.isVisible():
                drawer.raise_()
        for rail in self.rails.values():
            rail.raise_()
        if self._runtime_island is not None:
            self._runtime_island.raise_()

    def _drawer_target_geometry(self, side: str) -> QRect:
        rail_w = 46
        rail_h = 34
        content_top = self._content_top()
        bottom_rail_y = max(content_top, self.height() - rail_h)

        bottom_drawer = self.drawers["bottom"]
        bottom_height = (
            self._bounded_size("bottom", self._drawer_sizes["bottom"])
            if bottom_drawer.isVisible()
            else 0
        )
        side_bottom = max(content_top + 120, bottom_rail_y - bottom_height)

        if side == "left":
            width = self._bounded_size(side, self._drawer_sizes[side])
            return QRect(rail_w, content_top, width, max(120, side_bottom - content_top))
        if side == "right":
            width = self._bounded_size(side, self._drawer_sizes[side])
            return QRect(
                max(rail_w, self.width() - rail_w - width),
                content_top,
                width,
                max(120, side_bottom - content_top),
            )

        height = self._bounded_size(side, self._drawer_sizes[side])
        left_inset = rail_w
        right_inset = rail_w
        if self.drawers["left"].isVisible():
            left_inset += self._bounded_size("left", self._drawer_sizes["left"])
        if self.drawers["right"].isVisible():
            right_inset += self._bounded_size("right", self._drawer_sizes["right"])
        available_width = max(200, self.width() - left_inset - right_inset)
        return QRect(
            left_inset,
            max(content_top, bottom_rail_y - height),
            available_width,
            height,
        )

    def _drawer_closed_geometry(self, side: str, target: QRect) -> QRect:
        if side == "left":
            return QRect(-target.width(), target.y(), target.width(), target.height())
        if side == "right":
            return QRect(self.width(), target.y(), target.width(), target.height())
        return QRect(target.x(), self.height(), target.width(), target.height())

    def _animate_geometry(
        self,
        side: str,
        widget: QWidget,
        start: QRect,
        end: QRect,
        *,
        hide_after: bool,
        enabled: bool,
    ) -> None:
        old = self._animations.pop(side, None)
        if old is not None:
            old.stop()
            old.deleteLater()
        if not enabled:
            widget.setGeometry(end)
            if hide_after:
                widget.hide()
            self._layout_children()
            return
        animation = QPropertyAnimation(widget, b"geometry", self)
        animation.setDuration(140)
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.setEasingCurve(QEasingCurve.OutCubic)

        def _finished() -> None:
            self._animations.pop(side, None)
            if hide_after:
                widget.hide()
            else:
                widget.setGeometry(self._drawer_target_geometry(side))
            self._layout_children()
            animation.deleteLater()

        animation.finished.connect(_finished)
        self._animations[side] = animation
        animation.start()

    def _bounded_size(self, side: str, value: int) -> int:
        minimum = self.MIN_SIZES[side]
        if side == "bottom":
            maximum = max(minimum, int(self.height() * self.MAX_RATIOS[side]))
        else:
            maximum = max(minimum, int(self.width() * self.MAX_RATIOS[side]))
        return max(minimum, min(maximum, int(value)))

    def _resize_drawer(self, side: str, delta: int) -> None:
        self._drawer_sizes[side] = self._bounded_size(
            side, int(self._drawer_sizes.get(side, self.DEFAULT_SIZES[side])) + int(delta)
        )
        drawer = self.drawers[side]
        if drawer.isVisible():
            drawer.setGeometry(self._drawer_target_geometry(side))
