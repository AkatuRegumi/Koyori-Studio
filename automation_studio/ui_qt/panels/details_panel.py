from __future__ import annotations

from pathlib import Path
import json
from typing import Any, Optional

from PySide6.QtCore import Qt, Signal, QUrl, QRect, QPoint, QSignalBlocker
from PySide6.QtGui import QBrush, QColor, QDesktopServices, QImageReader, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QFileDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QPlainTextEdit,
    QRubberBand,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Group,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    BlueprintV2SubBlueprintRef,
)
from automation_studio.nodes import NodeSpec, ParamSpec
from automation_studio.nodes.task_flow import TASK_GOAL_SPEC_ID
from automation_studio.ocr_languages import OCR_LANGUAGE_PRESETS
from automation_studio.runtime_plan.models import RuntimePlan
from automation_studio.temporal_scene_state import TemporalSceneStateProfile
from automation_studio.ui_qt.resource_types import RESOURCE_TYPE_IDS, default_resource_value, label_for_resource_type, merge_default_value
from automation_studio.formal_resource_authoring import compatible_resources, descriptor_for_resource_type, get_path
from automation_studio.capture_source_registry import CAPTURE_SOURCE_SCHEMA
from automation_studio.ui_qt.capture_service import CaptureService
from automation_studio.ui_qt.widgets.guided_resource_editor import GuidedResourceEditor
from automation_studio.ui_qt.widgets.key_capture import KeyCaptureWidget
from automation_studio.ui_qt.widgets.goal_adapter_profile_editor import GoalAdapterProfileEditor
from automation_studio.yolo_real_model_validation import inspect_yolo_model_resource

RESOURCE_NODE_TYPE_BY_SPEC = {
    "resource.template_image": "template_image",
    "resource.color_point_set": "color_point_set",
    "resource.capture_source": "capture_source",
    "resource.region": "region",
    "resource.yolo_model": "yolo_model",
    "resource.window_binding": "window_binding",
    "resource.capture_transport": "capture_transport",
    "resource.output_transport": "output_transport",
    "resource.input_execution_policy": "input_execution_policy",
    "resource.supervised_desktop_io_policy": "supervised_desktop_io_policy",
    "resource.game_control_profile": "game_control_profile",
    "resource.weighted_action_pool": "weighted_action_pool",
    "resource.controller_profile": "controller_profile",
}

def _descriptor_for_resource_value(resource_type: str, value: Any):
    descriptor = descriptor_for_resource_type(resource_type)
    if (
        str(resource_type or "") == "capture_source"
        and isinstance(value, dict)
        and str(value.get("schema", "") or "") != CAPTURE_SOURCE_SCHEMA
    ):
        # Historical source_type/region_space capture_source stays on the legacy
        # editor. Product capture_source_resource_v0_1 uses GuidedResourceEditor.
        return None
    return descriptor


def resource_type_for_node_spec(spec_id: str) -> str:
    return RESOURCE_NODE_TYPE_BY_SPEC.get(spec_id, "")


def resource_value_summary(value: dict[str, Any]) -> str:
    if not isinstance(value, dict):
        return "-"
    if {"x", "y"}.issubset(value) and ({"w", "h"}.issubset(value) or {"width", "height"}.issubset(value)):
        return (f"region=({value['x']},{value['y']},{value.get('width', value.get('w'))},"
                f"{value.get('height', value.get('h'))})"
                f" · {value.get('coordinate_space', value.get('space', 'screen'))}")
    for key in ("path", "source_type", "coordinate_space", "backend"):
        if key in value:
            return f"{key}={value.get(key)!r}"
    if "points" in value:
        points = value.get("points")
        try:
            return f"points={len(points)}"
        except Exception:
            return "points=?"
    return "-"


def resource_file_name(value: dict[str, Any]) -> str:
    if not isinstance(value, dict):
        return ""
    path = str(value.get("path", "") or "")
    if not path:
        return ""
    return Path(path).name


def resource_combo_label(resource: BlueprintV2Resource) -> str:
    """Short visible label for resource binding combo.

    The combo's current text must stay compact. Full path/id/type live in the
    tooltip and Details summary so long paths never force the dock/window wider.
    """
    return resource.name or resource.id


def resource_combo_tooltip(resource: BlueprintV2Resource) -> str:
    lines = [
        f"名称: {resource.name or '-'}",
        f"ID: {resource.id}",
        f"类型: {resource.resource_type}",
    ]
    if isinstance(resource.value, dict):
        path = str(resource.value.get("path", "") or "")
        if path:
            lines.append(f"路径: {path}")
        source_type = str(resource.value.get("source_type", "") or "")
        if source_type:
            lines.append(f"截图源: {source_type}")
        if "points" in resource.value:
            try:
                lines.append(f"颜色点: {len(resource.value.get('points') or [])}")
            except Exception:
                lines.append("颜色点: ?")
    return "\n".join(lines)


def _short_value(value: Any, default: str = "-") -> str:
    if value is None or value == "":
        return default
    return str(value)


def _node_by_id(nodes: list[BlueprintV2Node] | None) -> dict[str, BlueprintV2Node]:
    return {node.id: node for node in (nodes or [])}


def _resource_by_id(resources: list[BlueprintV2Resource] | None) -> dict[str, BlueprintV2Resource]:
    return {resource.id: resource for resource in (resources or [])}


def _resource_node_bound_resource(
    node: BlueprintV2Node | None,
    resources_by_id: dict[str, BlueprintV2Resource],
) -> tuple[str, BlueprintV2Resource | None, dict[str, Any]]:
    if node is None:
        return "", None, {}
    resource_id = str(node.params.get("resource_id", "") or "")
    resource = resources_by_id.get(resource_id) if resource_id else None
    if resource is not None and isinstance(resource.value, dict):
        return resource_id, resource, dict(resource.value)
    return resource_id, None, dict(node.params or {})


def _template_binding_line(
    index: int,
    edge: BlueprintV2Edge,
    nodes_by_id: dict[str, BlueprintV2Node],
    resources_by_id: dict[str, BlueprintV2Resource],
) -> str:
    source_node = nodes_by_id.get(edge.src_node)
    resource_id, resource, value = _resource_node_bound_resource(source_node, resources_by_id)
    display = (resource.name if resource else "") or resource_id or edge.src_node
    priority = value.get("priority", source_node.params.get("priority") if source_node else "")
    threshold = value.get("threshold", source_node.params.get("threshold") if source_node else "")
    score = value.get("mock_score", value.get("score", source_node.params.get("mock_score") if source_node else ""))
    hit = value.get("mock_hit", value.get("hit", source_node.params.get("mock_hit") if source_node else ""))
    path = value.get("path", "")
    path_suffix = f" path={Path(str(path)).name}" if path else ""
    return (
        f"  · #{index} {edge.src_node}.{edge.src_port} -> {edge.dst_port} | "
        f"resource={display} priority={_short_value(priority)} threshold={_short_value(threshold)} "
        f"mock_score={_short_value(score)} mock_hit={_short_value(hit)}{path_suffix}"
    )


def _resource_binding_summary_lines(
    node: BlueprintV2Node,
    spec: Optional[NodeSpec],
    resources: list[BlueprintV2Resource] | None,
    nodes: list[BlueprintV2Node] | None,
    edges: list[BlueprintV2Edge] | None,
) -> list[str]:
    if spec is None:
        return []
    incoming: dict[str, list[BlueprintV2Edge]] = {}
    for edge in (edges or []):
        if edge.enabled and edge.kind == "resource" and edge.dst_node == node.id:
            incoming.setdefault(edge.dst_port, []).append(edge)
    if not incoming and not any(getattr(port, "multiple", False) for port in spec.inputs):
        return []
    nodes_by_id = _node_by_id(nodes)
    resources_by_id = _resource_by_id(resources)
    lines = ["", "资源输入绑定"]
    for port in spec.inputs:
        if port.layer != "resource":
            continue
        items = incoming.get(port.name, [])
        multi = bool(getattr(port, "multiple", False))
        label = port.label or port.name
        suffix = " [多输入]" if multi else ""
        lines.append(f"{label} / {port.name}{suffix}: {len(items)} 条连接")
        if not items:
            if multi:
                inline = node.params.get(port.name, [])
                inline_count = len(inline) if isinstance(inline, list) else 0
                if inline_count:
                    lines.append(f"  · 使用内联候选：{inline_count} 个")
                else:
                    lines.append("  · 未连接资源；运行时将使用内联 candidates 或默认 mock 参数。")
            else:
                lines.append("  · 未连接")
            continue
        for idx, edge in enumerate(items, start=1):
            if port.name == "templates":
                lines.append(_template_binding_line(idx, edge, nodes_by_id, resources_by_id))
            else:
                source_node = nodes_by_id.get(edge.src_node)
                resource_id, resource, value = _resource_node_bound_resource(source_node, resources_by_id)
                display = (resource.name if resource else "") or resource_id or edge.src_node
                lines.append(f"  · #{idx} {edge.src_node}.{edge.src_port} -> {edge.dst_port} | resource={display} summary={resource_value_summary(value)}")
    return lines


def _group_scope_label(role: str) -> str:
    return {
        "visual_group": "视觉分组（不影响运行）",
        "monitor_scope_contract": "Monitor Scope 占位（V4.15.6 只显示/契约）",
        "global_future": "Global Monitor 未来项（等待 DetectionBus）",
    }.get(str(role or "visual_group"), "视觉分组（不影响运行）")

def _group_scope_lifecycle_label(lifecycle: str) -> str:
    return {
        "none": "无运行生命周期",
        "while_inside_scope_future": "进入框启用 / 离开框停用（未来）",
        "global_future": "全局常驻（未来，需要 DetectionBus）",
    }.get(str(lifecycle or "none"), "无运行生命周期")

def _group_scope_runtime_note(role: str) -> str:
    if role == "monitor_scope_contract":
        return "当前版本只作为 UI/文档契约，不会改变 RuntimePlan；未来 MonitorScope 会在进入框时启用、离开框时停用。"
    if role == "global_future":
        return "全局监控必须等 DetectionBus / ttl / max_age / frame_id，当前不会后台常驻。"
    return "仅用于画布整理，不接管 Watcher/Monitor。"


class _ScreenOverlayDialog(QDialog):
    """Fullscreen helper base that paints a desktop snapshot as the background.

    On some Windows/Qt combinations a stylesheet rgba background on a fullscreen
    tool window becomes an opaque black window. The resource helpers need to show
    the desktop while picking points/regions, so the overlay first captures the
    target screen and paints that snapshot before drawing a light dim layer.
    """

    def __init__(self, parent: QWidget | None = None, *, overlay_alpha: int = 72) -> None:
        super().__init__(parent)
        self._overlay_alpha = overlay_alpha
        self._background_pixmap = QPixmap()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)
        screen = self._current_screen(parent)
        if screen is not None:
            self.setGeometry(screen.geometry())
            try:
                self._background_pixmap = screen.grabWindow(0)
            except Exception:
                self._background_pixmap = QPixmap()
        self.setStyleSheet("QLabel { color: white; }")

    def _current_screen(self, parent: QWidget | None):
        try:
            if parent is not None and parent.window() is not None and parent.window().windowHandle() is not None:
                screen = parent.window().windowHandle().screen()
                if screen is not None:
                    return screen
        except Exception:
            pass
        app = QApplication.instance()
        return app.primaryScreen() if app is not None else None

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        if not self._background_pixmap.isNull():
            painter.drawPixmap(self.rect(), self._background_pixmap)
        else:
            painter.fillRect(self.rect(), QColor(12, 16, 22))
        painter.fillRect(self.rect(), QColor(8, 12, 18, self._overlay_alpha))
        painter.end()
        super().paintEvent(event)


class ScreenPointPicker(_ScreenOverlayDialog):
    """Small fullscreen helper used by resource editors to pick one screen point.

    The picker deliberately writes screen-space coordinates only. Resource editors
    can then decide whether to keep or convert that coordinate space later.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, overlay_alpha=64)
        self.selected_point = None
        self.setWindowTitle("屏幕取点")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        label = QLabel("左键点击取点，Esc 取消")
        label.setStyleSheet("QLabel { background-color: rgba(0, 0, 0, 150); border-radius: 6px; padding: 8px; }")
        layout.addWidget(label, 0, Qt.AlignTop | Qt.AlignLeft)
        layout.addStretch(1)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.LeftButton:
            self.selected_point = event.globalPosition().toPoint()
            self.accept()
        elif event.button() == Qt.RightButton:
            self.reject()

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key_Escape:
            self.reject()
        else:
            super().keyPressEvent(event)


class ScreenRegionPicker(_ScreenOverlayDialog):
    """Fullscreen rubber-band helper used by region/capture_source editors."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, overlay_alpha=72)
        self.selected_rect: QRect | None = None
        self._origin = None
        self._global_origin = None
        self._rubber_band = QRubberBand(QRubberBand.Rectangle, self)
        self.setWindowTitle("屏幕框选区域")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        label = QLabel("左键拖拽框选区域，右键或 Esc 取消")
        label.setStyleSheet("QLabel { background-color: rgba(0, 0, 0, 150); border-radius: 6px; padding: 8px; }")
        layout.addWidget(label, 0, Qt.AlignTop | Qt.AlignLeft)
        layout.addStretch(1)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.LeftButton:
            self._origin = event.position().toPoint()
            self._global_origin = event.globalPosition().toPoint()
            self._rubber_band.setGeometry(QRect(self._origin, self._origin))
            self._rubber_band.show()
        elif event.button() == Qt.RightButton:
            self.reject()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._origin is not None:
            self._rubber_band.setGeometry(QRect(self._origin, event.position().toPoint()).normalized())

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.LeftButton and self._global_origin is not None:
            rect = QRect(self._global_origin, event.globalPosition().toPoint()).normalized()
            if rect.width() > 0 and rect.height() > 0:
                self.selected_rect = rect
                self.accept()
            else:
                self.reject()

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key_Escape:
            self.reject()
        else:
            super().keyPressEvent(event)



class FrozenCaptureRegionCanvas(QWidget):
    """Image-space rectangle picker for frozen CaptureService frames."""

    def __init__(self, pixmap: QPixmap, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.pixmap = pixmap
        self._origin: QPoint | None = None
        self._current: QPoint | None = None
        self._selected_widget_rect: QRect | None = None
        self.setMinimumSize(720, 420)
        self.setMouseTracking(True)

    def image_rect(self) -> QRect:
        if self.pixmap.isNull() or self.width() <= 0 or self.height() <= 0:
            return QRect(0, 0, 0, 0)
        scale = min(self.width() / max(1, self.pixmap.width()), self.height() / max(1, self.pixmap.height()))
        w = max(1, int(self.pixmap.width() * scale))
        h = max(1, int(self.pixmap.height() * scale))
        x = int((self.width() - w) / 2)
        y = int((self.height() - h) / 2)
        return QRect(x, y, w, h)

    def _clamp_to_image(self, point: QPoint) -> QPoint:
        rect = self.image_rect()
        if rect.isEmpty():
            return QPoint(0, 0)
        x = min(max(point.x(), rect.left()), rect.right())
        y = min(max(point.y(), rect.top()), rect.bottom())
        return QPoint(x, y)

    def selected_pixmap_rect(self) -> QRect | None:
        if self._selected_widget_rect is None or self._selected_widget_rect.isEmpty():
            return None
        image_rect = self.image_rect()
        if image_rect.isEmpty():
            return None
        rect = self._selected_widget_rect.intersected(image_rect)
        if rect.isEmpty():
            return None
        scale_x = self.pixmap.width() / max(1, image_rect.width())
        scale_y = self.pixmap.height() / max(1, image_rect.height())
        x = int(round((rect.x() - image_rect.x()) * scale_x))
        y = int(round((rect.y() - image_rect.y()) * scale_y))
        w = int(round(rect.width() * scale_x))
        h = int(round(rect.height() * scale_y))
        x = max(0, min(x, self.pixmap.width()))
        y = max(0, min(y, self.pixmap.height()))
        w = max(0, min(w, self.pixmap.width() - x))
        h = max(0, min(h, self.pixmap.height() - y))
        if w <= 0 or h <= 0:
            return None
        return QRect(x, y, w, h)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.LeftButton:
            self._origin = self._clamp_to_image(event.position().toPoint())
            self._current = self._origin
            self._selected_widget_rect = QRect(self._origin, self._origin)
            self.update()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._origin is not None:
            self._current = self._clamp_to_image(event.position().toPoint())
            self._selected_widget_rect = QRect(self._origin, self._current).normalized()
            self.update()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.LeftButton and self._origin is not None:
            self._current = self._clamp_to_image(event.position().toPoint())
            self._selected_widget_rect = QRect(self._origin, self._current).normalized()
            self._origin = None
            self.update()
        else:
            super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(10, 14, 20))
        img_rect = self.image_rect()
        if not img_rect.isEmpty():
            painter.drawPixmap(img_rect, self.pixmap)
        if self._selected_widget_rect is not None and not self._selected_widget_rect.isEmpty():
            rect = self._selected_widget_rect.intersected(img_rect)
            if not rect.isEmpty():
                painter.fillRect(rect, QColor(80, 160, 255, 45))
                painter.setPen(QColor(80, 170, 255))
                painter.drawRect(rect.adjusted(0, 0, -1, -1))
        painter.end()


class FrozenCaptureRegionPickerDialog(QDialog):
    """Pick a region from a frozen capture frame instead of the live desktop."""

    def __init__(self, pixmap: QPixmap, title: str, meta: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.canvas = FrozenCaptureRegionCanvas(pixmap, self)
        self.selected_rect: QRect | None = None

        layout = QVBoxLayout(self)
        hint = QLabel("在冻结截图上拖拽框选区域。后台窗口请优先使用这个工具，不依赖当前前台桌面是否被遮挡。")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addWidget(self.canvas, 1)
        meta_label = QLabel(meta)
        meta_label.setWordWrap(True)
        meta_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(meta_label)

        button_row = QWidget()
        button_layout = QHBoxLayout(button_row)
        button_layout.setContentsMargins(0, 0, 0, 0)
        use_btn = QPushButton("使用选区")
        cancel_btn = QPushButton("取消")
        use_btn.clicked.connect(self._accept_selection)
        cancel_btn.clicked.connect(self.reject)
        button_layout.addStretch(1)
        button_layout.addWidget(use_btn)
        button_layout.addWidget(cancel_btn)
        layout.addWidget(button_row)
        self.resize(900, 650)

    def _accept_selection(self) -> None:
        rect = self.canvas.selected_pixmap_rect()
        if rect is None or rect.isEmpty():
            return
        self.selected_rect = rect
        self.accept()



class _TemporalSceneProfileEditor(QTabWidget):
    def __init__(self, value: Any) -> None:
        super().__init__()
        guided = QWidget()
        form = QFormLayout(guided)
        self.raw = QPlainTextEdit(value if isinstance(value, str) else json.dumps(value or {}, ensure_ascii=False, indent=2))
        self.raw.setMaximumHeight(170)
        self.addTab(guided, "引导配置")
        self.addTab(self.raw, "高级 / 原始数据")
        self.controls = {"enabled": QCheckBox(), "association_distance_px": QDoubleSpinBox(),
                         "replacement_distance_px": QDoubleSpinBox(), "max_retained_age_ms": QSpinBox()}
        for key, label in (
            ("enabled", "启用追踪"),
            ("association_distance_px", "常规关联步长 (px)"),
            ("replacement_distance_px", "大位移关联上限 (px)"),
            ("max_retained_age_ms", "轨迹最大保留时长 (ms)"),
        ):
            control = self.controls[key]
            control.setObjectName(key)
            form.addRow(label, control)
            if isinstance(control, QCheckBox):
                control.toggled.connect(lambda changed, field=key: self._edit(field, changed))
            else:
                control.setMaximum(2_147_483_647)
                if isinstance(control, QDoubleSpinBox):
                    control.setDecimals(4)
                control.valueChanged.connect(lambda changed, field=key: self._edit(field, changed))
        self.raw.textChanged.connect(self._sync_from_raw)
        self._sync_from_raw()

    def value(self) -> dict[str, Any]:
        value = json.loads(self.raw.toPlainText() or "{}")
        if not isinstance(value, dict):
            raise ValueError("时序场景配置必须是 JSON 对象。")
        TemporalSceneStateProfile.from_dict(value)
        return value

    def _sync_from_raw(self) -> None:
        try:
            profile = TemporalSceneStateProfile.from_dict(self.value())
        except (TypeError, ValueError):
            self.setTabEnabled(0, False)
            return
        self.setTabEnabled(0, True)
        for field, control in self.controls.items():
            with QSignalBlocker(control):
                if isinstance(control, QCheckBox):
                    control.setChecked(profile.enabled)
                else:
                    control.setValue(getattr(profile, field))

    def _edit(self, field: str, changed: Any) -> None:
        value = self.value() or {"enabled": False}
        value[field] = changed
        self.raw.setPlainText(json.dumps(value, ensure_ascii=False, indent=2))


class DetailsPanel(QWidget):
    node_update_requested = Signal(str, object)
    edge_update_requested = Signal(str, object)
    group_update_requested = Signal(str, object)
    group_export_context_requested = Signal(str)
    group_ai_edit_requested = Signal(str)
    group_review_patches_requested = Signal(str)
    resource_update_requested = Signal(str, object)
    capture_source_test_requested = Signal(str, object)
    capture_source_frozen_region_pick_requested = Signal(str, object)
    region_preview_requested = Signal(str, object)
    region_frozen_region_pick_requested = Signal(str, object)
    template_image_match_requested = Signal(str, object)
    color_point_set_match_requested = Signal(str, object)
    vision_node_probe_requested = Signal(str, object)
    subblueprint_open_requested = Signal(str)
    subblueprint_binding_edit_requested = Signal(str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DetailsPanel")
        self._capture_source_type_ids = tuple(
            CaptureService().source_type_ids(include_node=True)
        )
        self.tabs = QTabWidget()
        self.summary = QPlainTextEdit()
        self.summary.setReadOnly(True)

        self.edit_root = QWidget()
        self.edit_layout = QVBoxLayout(self.edit_root)
        self.edit_layout.setContentsMargins(10, 10, 10, 10)

        self.raw = QPlainTextEdit()
        self.raw.setReadOnly(True)

        self.tabs.addTab(self.summary, "摘要")
        self.tabs.addTab(self.edit_root, "编辑")
        self.tabs.addTab(self.raw, "原始数据")
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.addWidget(self.tabs, 1)

        self._edit_node_id: str = ""
        self._edit_node_spec_id: str = ""
        self._title_edit: QLineEdit | None = None
        self._note_edit: QLineEdit | None = None
        self._enabled_edit: QCheckBox | None = None
        self._param_widgets: dict[str, tuple[ParamSpec, QWidget]] = {}
        self._node_resource_id_edit: QComboBox | None = None
        self._node_resource_type: str = ""
        self._goal_adapter_profile_editor: GoalAdapterProfileEditor | None = None
        self._node_apply_issue_label: QLabel | None = None
        self._edit_edge_id: str = ""
        self._edge_binding_options: dict[str, Any] = {}
        self._edge_priority_edit: QLineEdit | None = None
        self._edit_group_id: str = ""
        self._group_title_edit: QLineEdit | None = None
        self._group_stage_brief_edit: QPlainTextEdit | None = None
        self._group_review_button: QPushButton | None = None
        self._group_pending_patch_counts: dict[str, int] = {}
        self._group_color_edit: QLineEdit | None = None
        self._group_width_edit: QLineEdit | None = None
        self._group_height_edit: QLineEdit | None = None
        self._group_scope_role_edit: QComboBox | None = None
        self._group_scope_lifecycle_edit: QComboBox | None = None
        self._edit_resource_id: str = ""
        self._resource_id_edit: QLineEdit | None = None
        self._resource_type_edit: QComboBox | None = None
        self._resource_name_edit: QLineEdit | None = None
        self._resource_note_edit: QLineEdit | None = None
        self._resource_value_edit: QPlainTextEdit | None = None
        self._resource_path_edit: QLineEdit | None = None
        self._resource_template_preview_label: QLabel | None = None
        self._resource_template_meta_label: QLabel | None = None
        self._resource_threshold_edit: QLineEdit | None = None
        self._resource_template_match_source_edit: QComboBox | None = None
        self._resource_template_match_threshold_edit: QLineEdit | None = None
        self._resource_project_path: Path | None = None
        self._authoring_frame_capture = None
        self._resource_all_resources: list[BlueprintV2Resource] = []
        self._resource_coordinate_space_edit: QComboBox | None = None
        self._resource_tolerance_edit: QLineEdit | None = None
        self._resource_points_edit: QPlainTextEdit | None = None
        self._resource_color_points_table: QTableWidget | None = None
        self._resource_color_points_meta_label: QLabel | None = None
        self._resource_color_match_source_edit: QComboBox | None = None
        self._resource_color_match_mode_edit: QComboBox | None = None
        self._resource_color_match_ratio_edit: QLineEdit | None = None
        self._resource_source_type_edit: QComboBox | None = None
        self._resource_region_edit: QPlainTextEdit | None = None
        self._resource_region_space_edit: QComboBox | None = None
        self._resource_region_meta_label: QLabel | None = None
        self._resource_capture_meta_label: QLabel | None = None
        self._resource_capture_region_enabled_edit: QCheckBox | None = None
        self._resource_region_preview_source_edit: QComboBox | None = None
        self._resource_helper_status_label: QLabel | None = None
        self._current_edges: list[BlueprintV2Edge] = []
        self._current_subblueprints: list[BlueprintV2SubBlueprintRef] = []
        self._resource_x_edit: QLineEdit | None = None
        self._resource_y_edit: QLineEdit | None = None
        self._resource_w_edit: QLineEdit | None = None
        self._resource_h_edit: QLineEdit | None = None
        self._resource_backend_edit: QComboBox | None = None
        self._resource_language_edit: QLineEdit | None = None
        self._resource_params_edit: QPlainTextEdit | None = None
        self._resource_yolo_backend_edit: QComboBox | None = None
        self._resource_yolo_model_resource_edit: QComboBox | None = None
        self._resource_yolo_device_edit: QComboBox | None = None
        self._resource_yolo_labels_edit: QPlainTextEdit | None = None
        self._resource_yolo_enabled_edit: QCheckBox | None = None
        self._resource_yolo_status_label: QLabel | None = None
        self._guided_resource_editor: GuidedResourceEditor | None = None
        self._window_service: Any = None
        self._set_edit_placeholder("选择节点、分组或资源后可编辑基础属性。")


    def set_capture_source_type_ids(self, source_type_ids: Any) -> None:
        """Subscribe resource and preview selectors to CaptureService truth."""
        values: list[str] = []
        for raw in list(source_type_ids or []):
            value = str(raw or "").strip()
            if value and value not in values:
                values.append(value)
        if values:
            self._capture_source_type_ids = tuple(values)

    def _capture_source_choices(self, *, include_node: bool) -> list[str]:
        values = list(self._capture_source_type_ids)
        if include_node:
            return values
        return [item for item in values if item != "node"]

    def set_window_service(self, window_service: Any) -> None:
        """Provide read-only window enumeration to the WindowBinding editor."""
        self._window_service = window_service

    def set_authoring_frame_capture(self, capture) -> None:
        self._authoring_frame_capture = capture

    def _reset_edit_widget_references(self) -> None:
        """Drop Python references to editor widgets before Qt schedules deletion.

        Details forms are rebuilt in-place when selection changes.  Keeping a
        wrapper such as QLineEdit after its owning form is deleteLater()'d can
        leave a valid Python object around a deleted C++ object.  Any later
        focus/apply path that touches that wrapper then raises a libshiboken
        RuntimeError.  Reset every form-owned widget reference as one lifecycle
        operation instead of teaching individual callers to tolerate stale
        wrappers.
        """

        self._edit_node_id = ""
        self._edit_node_spec_id = ""
        self._title_edit = None
        self._note_edit = None
        self._enabled_edit = None
        self._param_widgets.clear()
        self._node_resource_id_edit = None
        self._node_resource_type = ""
        self._goal_adapter_profile_editor = None
        self._node_apply_issue_label = None

        self._edit_edge_id = ""
        self._edge_binding_options = {}
        self._edge_priority_edit = None

        self._edit_group_id = ""
        self._group_title_edit = None
        self._group_stage_brief_edit = None
        self._group_review_button = None
        self._group_color_edit = None
        self._group_width_edit = None
        self._group_height_edit = None
        self._group_scope_role_edit = None
        self._group_scope_lifecycle_edit = None

        self._edit_resource_id = ""
        self._resource_id_edit = None
        self._resource_type_edit = None
        self._resource_name_edit = None
        self._resource_note_edit = None
        self._resource_value_edit = None
        self._resource_path_edit = None
        self._resource_template_preview_label = None
        self._resource_template_meta_label = None
        self._resource_threshold_edit = None
        self._resource_template_match_source_edit = None
        self._resource_template_match_threshold_edit = None
        self._resource_coordinate_space_edit = None
        self._resource_tolerance_edit = None
        self._resource_points_edit = None
        self._resource_color_points_table = None
        self._resource_color_points_meta_label = None
        self._resource_color_match_source_edit = None
        self._resource_color_match_mode_edit = None
        self._resource_color_match_ratio_edit = None
        self._resource_source_type_edit = None
        self._resource_region_edit = None
        self._resource_region_space_edit = None
        self._resource_region_meta_label = None
        self._resource_capture_meta_label = None
        self._resource_capture_region_enabled_edit = None
        self._resource_region_preview_source_edit = None
        self._resource_helper_status_label = None
        self._resource_x_edit = None
        self._resource_y_edit = None
        self._resource_w_edit = None
        self._resource_h_edit = None
        self._resource_backend_edit = None
        self._resource_language_edit = None
        self._resource_params_edit = None
        self._resource_yolo_backend_edit = None
        self._resource_yolo_model_resource_edit = None
        self._resource_yolo_device_edit = None
        self._resource_yolo_labels_edit = None
        self._resource_yolo_enabled_edit = None
        self._resource_yolo_status_label = None
        self._guided_resource_editor = None

    def _clear_edit_layout(self) -> None:
        self._reset_edit_widget_references()
        while self.edit_layout.count():
            item = self.edit_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _set_edit_placeholder(self, text: str) -> None:
        self._clear_edit_layout()
        placeholder = QPlainTextEdit()
        placeholder.setReadOnly(True)
        placeholder.setPlainText(text)
        self.edit_layout.addWidget(placeholder)

    def _widget_value(self, spec: ParamSpec, widget: QWidget) -> Any:
        if isinstance(widget, _TemporalSceneProfileEditor):
            return widget.value()
        if isinstance(widget, QCheckBox):
            return bool(widget.isChecked())
        if isinstance(widget, QComboBox):
            if bool(widget.property("editable_text_value")):
                text = str(widget.currentText() or "")
                data = widget.currentData()
                current_item_text = widget.itemText(widget.currentIndex()) if widget.currentIndex() >= 0 else ""
                if data is not None and text == current_item_text:
                    return str(data)
                return text
            if bool(widget.property("value_from_data")):
                data = widget.currentData()
                return "" if data is None else str(data)
            return widget.currentText()
        if isinstance(widget, KeyCaptureWidget):
            return widget.text()
        if isinstance(widget, QPlainTextEdit):
            raw = widget.toPlainText().strip()
            if spec.param_type == "json":
                if not raw:
                    return {} if isinstance(spec.default, dict) else spec.default
                try:
                    return json.loads(raw)
                except json.JSONDecodeError:
                    return spec.default
            return raw
        if isinstance(widget, QLineEdit):
            text = widget.text()
            if not text.strip() and spec.param_type in {"int", "float"} and spec.default is None and not spec.required:
                return None
            if spec.param_type == "int":
                try:
                    return int(text)
                except ValueError:
                    return int(spec.default or 0)
            if spec.param_type == "float":
                try:
                    return float(text)
                except ValueError:
                    return float(spec.default or 0.0)
            return text
        return spec.default

    def _build_target_mode_combo(self, value: Any, choices: list[str] | None = None) -> QComboBox:
        combo = QComboBox()
        combo.setProperty("value_from_data", True)

        # Keep the C-end editor projection aligned with the owning ParamSpec.
        # target_mode is shared by multiple node families, so hard-coding one
        # historical pair here silently hides newer canonical modes such as
        # input.mouse_click=current_pointer.
        presentation = {
            "explicit": (
                "固定坐标 explicit",
                "使用本节点 X/Y 坐标。适合手动测试。",
            ),
            "connected_action_target": (
                "已连接动作目标",
                "Strict Port Contract：目标口只接收 ActionTarget。识别结果请先经过 target.from_recognition，Watcher/Monitor 请先经过 target.from_watcher_event。",
            ),
            "current_pointer": (
                "当前鼠标位置 current_pointer",
                "不读取 X/Y 或 ActionTarget；由精确绑定的前台输入后端在物理 issue-time 校验当前鼠标仍位于绑定窗口内，并在当前位置原地点击。",
            ),
            "scene_path": (
                "场景路径 scene_path",
                "按节点声明的 SceneState 路径解析目标。",
            ),
            "action_target": (
                "动作目标 action_target",
                "消费节点声明的 ActionTarget 输入。",
            ),
        }
        allowed = [str(choice) for choice in (choices or [])]
        if not allowed:
            allowed = ["explicit", "connected_action_target"]

        for data in allowed:
            label, tip = presentation.get(
                data,
                (data, "该目标模式由当前节点 ParamSpec 声明。"),
            )
            combo.addItem(label, data)
            combo.setItemData(combo.count() - 1, f"保存值: {data}\n{tip}", Qt.ToolTipRole)

        current = "" if value is None else str(value)
        idx = combo.findData(current)
        if idx < 0 and current:
            combo.addItem(f"{current} · 未知目标模式", current)
            idx = combo.findData(current)
        combo.setCurrentIndex(max(0, idx))
        combo.setToolTip(combo.itemData(combo.currentIndex(), Qt.ToolTipRole) or "")
        combo.currentIndexChanged.connect(
            lambda _index, c=combo: c.setToolTip(c.itemData(c.currentIndex(), Qt.ToolTipRole) or "")
        )
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(22)
        combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        return combo

    def _build_target_node_combo(self, value: Any, nodes: list[BlueprintV2Node] | None) -> QComboBox:
        combo = QComboBox()
        combo.setProperty("value_from_data", True)
        combo.addItem("保留字段：新主线不再隐式读取识别节点", "")
        vision_specs = {
            "vision.template_match",
            "vision.wait_template_match",
            "vision.color_match",
            "vision.multi_color_match",
            "vision.ocr_read",
            "vision.yolo_detect",
        }
        added = 0
        for item in nodes or []:
            if item.spec not in vision_specs:
                continue
            title = item.title or item.id
            label = f"{title}  ({item.id})"
            combo.addItem(label, item.id)
            combo.setItemData(combo.count() - 1, f"节点 ID: {item.id}\nSpec: {item.spec}\n标题: {title}", Qt.ToolTipRole)
            added += 1
        if added == 0:
            combo.addItem("当前画布没有可选视觉识别节点", "")
            combo.setItemData(combo.count() - 1, "请使用 target.from_recognition 把识别结果显式转换为 ActionTarget，再连接到输入节点。", Qt.ToolTipRole)
        current = "" if value is None else str(value)
        idx = combo.findData(current)
        if idx < 0 and current:
            combo.addItem(f"{current} · 未找到识别节点", current)
            idx = combo.findData(current)
        combo.setCurrentIndex(max(0, idx))
        combo.setToolTip(combo.itemData(combo.currentIndex(), Qt.ToolTipRole) or "Strict Port Contract：新主线不再通过 target_node 隐式读取识别结果。")
        combo.currentIndexChanged.connect(
            lambda _index, c=combo: c.setToolTip(c.itemData(c.currentIndex(), Qt.ToolTipRole) or "Strict Port Contract：新主线不再通过 target_node 隐式读取识别结果。")
        )
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(24)
        combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        return combo

    def _build_event_source_node_combo(self, value: Any, nodes: list[BlueprintV2Node] | None = None) -> QComboBox:
        """Build an editable source_node filter picker for target.from_event_bus.

        The stored value is the runtime node id. The combo is editable on purpose so users can
        intentionally type a wrong id when testing consumer_guard rejection paths.
        """
        combo = QComboBox()
        combo.setEditable(True)
        combo.setProperty("editable_text_value", True)
        combo.addItem("不限来源节点（任意 source_node）", "")
        combo.setItemData(0, "留空表示不限制 source_node；适合先确认 EventBus 能找到候选。", Qt.ToolTipRole)
        event_producer_specs = {
            "vision.template_match",
            "vision.wait_template_match",
            "vision.color_match",
            "vision.multi_color_match",
            "logic.condition_group",
            "logic.wait_any",
        }
        added = 0
        for item in nodes or []:
            if item.spec not in event_producer_specs and not item.spec.startswith("vision."):
                continue
            title = item.title or item.id
            label = f"{item.id} · {title}" if title != item.id else item.id
            combo.addItem(label, item.id)
            combo.setItemData(
                combo.count() - 1,
                f"保存值: {item.id}\nSpec: {item.spec}\n标题: {title}\n用于精确测试 source_node_mismatch / source_node 命中。",
                Qt.ToolTipRole,
            )
            added += 1
        current = "" if value is None else str(value)
        idx = combo.findData(current)
        if idx < 0 and current:
            combo.addItem(f"{current} · 未找到节点/手动输入", current)
            idx = combo.findData(current)
        combo.setCurrentIndex(max(0, idx))
        combo.setToolTip(combo.itemData(combo.currentIndex(), Qt.ToolTipRole) or "可直接输入任意节点 ID 来测试拒绝路径。")
        combo.currentIndexChanged.connect(
            lambda _index, c=combo: c.setToolTip(c.itemData(c.currentIndex(), Qt.ToolTipRole) or "可直接输入任意节点 ID 来测试拒绝路径。")
        )
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(24)
        combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        return combo

    def _add_event_bus_target_params(self, form: QFormLayout, node: BlueprintV2Node, spec: NodeSpec, nodes: list[BlueprintV2Node] | None = None) -> None:
        """EventBus target consumer editor.

        V4.16.2.2 exposes source_node explicitly because it is the safest precision filter
        for testing and preventing accidental consumption of a detection event from another node.
        """
        params_by_name = {param.name: param for param in spec.params}
        self._add_form_section(
            form,
            "EventBus Consumer Guard / 事件总线目标",
            "显式 opt-in 消费 EventBus 候选事件；默认旧 target.from_recognition 路径不变。",
        )
        source_node_param = params_by_name.get("source_node")
        if source_node_param is not None:
            widget = self._build_event_source_node_combo(node.params.get("source_node", source_node_param.default), nodes)
            widget.setToolTip(source_node_param.description + "\n留空=不限；填写错误 ID 可测试 source_node_mismatch。")
            self._param_widgets[source_node_param.name] = (source_node_param, widget)
            form.addRow("来源节点过滤 source_node", widget)

        for name in ("source_type", "source", "scope", "scope_policy", "coordinate_space_filter", "coordinate_space"):
            param = params_by_name.get(name)
            if param is not None:
                self._add_param_row(form, param, node, nodes)

        guard_hint = QLabel(
            "安全候选条件：同 run_id、未过期、符合 source/source_node/source_type/scope/坐标空间/分数过滤，"
            "并且默认要求 matched=True 且存在 point。scope_policy=active_scope 时会自动按当前 active_scope 过滤。没有安全候选时本节点走 failure，不会点击。"
        )
        guard_hint.setWordWrap(True)
        guard_hint.setStyleSheet("color: #94a3b8;")
        form.addRow("消费规则", guard_hint)

        for name in ("min_score", "max_age_ms", "active_only", "matched_only", "require_point"):
            param = params_by_name.get(name)
            if param is not None:
                self._add_param_row(form, param, node, nodes)

        route_hint = QLabel(
            f"success 输出：{'已连接' if self._outgoing_exec_connected(node, 'success') else '未连接'}；"
            f"failure 输出：{'已连接' if self._outgoing_exec_connected(node, 'failure') else '未连接'}。"
            "建议测试拒绝路径时把 failure 接到日志节点。"
        )
        route_hint.setWordWrap(True)
        route_hint.setStyleSheet("color: #94a3b8;")
        form.addRow("输出状态", route_hint)

        for name in ("offset_x", "offset_y", "random_radius"):
            param = params_by_name.get(name)
            if param is not None:
                self._add_param_row(form, param, node, nodes)

    def _build_param_widget(self, spec: ParamSpec, value: Any, nodes: list[BlueprintV2Node] | None = None) -> QWidget:
        if spec.name == "temporal_scene_profile":
            return _TemporalSceneProfileEditor(value)
        if spec.name == "target_mode":
            # V4.13.1.3: target_mode uses user-facing labels but still stores stable internal values.
            return self._build_target_mode_combo(value, spec.choices)
        if spec.name == "target_node":
            return self._build_target_node_combo(value, nodes)
        if spec.name == "key" and spec.param_type == "string":
            return KeyCaptureWidget(value)
        if spec.name == "languages":
            box = QComboBox()
            box.setProperty("value_from_data", True)
            current = str(value or "eng")
            for preset in OCR_LANGUAGE_PRESETS:
                box.addItem(preset.label, preset.value)
                index = box.count() - 1
                box.setItemData(index, preset.description, Qt.ToolTipRole)
            index = box.findData(current)
            if index < 0:
                box.addItem(f"自定义 / 历史值（{current}）", current)
                index = box.findData(current)
            box.setCurrentIndex(max(0, index))
            box.setToolTip(box.itemData(box.currentIndex(), Qt.ToolTipRole) or "OCR 语言预设")
            box.currentIndexChanged.connect(
                lambda _index, c=box: c.setToolTip(c.itemData(c.currentIndex(), Qt.ToolTipRole) or "OCR 语言预设")
            )
            return box
        if spec.choices:
            box = QComboBox()
            for choice in spec.choices:
                box.addItem(str(choice))
            if value is not None:
                idx = box.findText(str(value))
                if idx >= 0:
                    box.setCurrentIndex(idx)
            return box
        if spec.param_type == "json":
            editor = QPlainTextEdit()
            editor.setMaximumHeight(120)
            if isinstance(value, str):
                editor.setPlainText(value)
            else:
                editor.setPlainText(json.dumps(value if value is not None else {}, ensure_ascii=False, indent=2))
            return editor
        if spec.param_type == "bool":
            chk = QCheckBox()
            chk.setChecked(bool(value))
            return chk
        edit = QLineEdit()
        edit.setText("" if value is None else str(value))
        return edit

    def _is_previewable_vision_node(self, spec_id: str) -> bool:
        return spec_id in {
            "vision.template_match",
            "vision.wait_template_match",
            "vision.color_match",
            "vision.multi_color_match",
            "vision.ocr_read",
            "vision.yolo_detect",
        }

    def _request_vision_node_probe(self) -> None:
        """Ask the main window to run a preview probe for the currently edited vision node."""
        if not self._edit_node_id:
            return
        params: dict[str, Any] = {}
        for name, (spec, widget) in self._param_widgets.items():
            params[name] = self._widget_value(spec, widget)
        if self._node_resource_id_edit is not None:
            params["resource_id"] = str(self._node_resource_id_edit.currentData() or "")
        payload = {
            "title": self._title_edit.text() if self._title_edit else "",
            "note": self._note_edit.text() if self._note_edit else "",
            "enabled": self._enabled_edit.isChecked() if self._enabled_edit else True,
            "params": params,
        }
        self.vision_node_probe_requested.emit(self._edit_node_id, payload)

    def _add_form_section(self, form: QFormLayout, title: str, hint: str = "") -> None:
        label = QLabel(title if not hint else f"{title}\n{hint}")
        label.setWordWrap(True)
        label.setStyleSheet("color: #93c5fd; font-weight: 600; margin-top: 10px;")
        form.addRow(label)

    def _add_param_row(self, form: QFormLayout, param: ParamSpec, node: BlueprintV2Node, nodes: list[BlueprintV2Node] | None = None) -> None:
        value = node.params.get(param.name, param.default)
        widget = self._build_param_widget(param, value, nodes)
        widget.setToolTip(param.description)
        self._param_widgets[param.name] = (param, widget)
        form.addRow(param.label or param.name, widget)

    def _incoming_data_edge_for_port(self, node: BlueprintV2Node, port_name: str, edges: list[BlueprintV2Edge] | None = None) -> BlueprintV2Edge | None:
        for edge in (edges or self._current_edges or []):
            if edge.enabled and edge.kind == "data" and edge.dst_node == node.id and edge.dst_port == port_name:
                return edge
        return None

    def _outgoing_exec_connected(self, node: BlueprintV2Node, port_name: str, edges: list[BlueprintV2Edge] | None = None) -> bool:
        return any(
            edge.enabled and edge.kind == "exec" and edge.src_node == node.id and edge.src_port == port_name
            for edge in (edges or self._current_edges or [])
        )

    def _edge_label(self, edge: BlueprintV2Edge | None) -> str:
        if edge is None:
            return "UNBOUND"
        return f"{edge.src_node}.{edge.src_port}"

    def _add_condition_group_params(self, form: QFormLayout, node: BlueprintV2Node, spec: NodeSpec, nodes: list[BlueprintV2Node] | None = None, edges: list[BlueprintV2Edge] | None = None) -> None:
        """ConditionGroup editor.

        V4.15.9.2 intentionally keeps the runtime/spec fixed at five cases, but changes the Inspector
        from a parameter wall into a list + current-case editor. This is the UI shape that can later
        unlock Dynamic Ports v1 without changing the user's mental model.
        """
        params_by_name = {param.name: param for param in spec.params}
        self._add_form_section(
            form,
            "ConditionGroup v2 / 条件组",
            "固定 5 个 case；右侧按“条件列表 + 当前条件编辑”展示。流程口只负责路由，数据口单独输出。",
        )
        if "evaluation_mode" in params_by_name:
            self._add_param_row(form, params_by_name["evaluation_mode"], node, nodes)

        # Compact condition list. It mirrors the old editor's usability while keeping the v2 params stable.
        list_box = QWidget()
        list_layout = QVBoxLayout(list_box)
        list_layout.setContentsMargins(0, 0, 0, 0)
        list_layout.setSpacing(6)
        hint = QLabel("条件列表：当前版本固定 5 条；只要 case_N_bool 已连接就视为显式参与评估。Dynamic Ports v1 后这里会变成真正可追加条件。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #93c5fd;")
        list_layout.addWidget(hint)

        table = QTableWidget(5, 6)
        table.setHorizontalHeaderLabels(["启用", "绑定", "优先级", "类型", "名称", "输出"])
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.setMinimumHeight(148)
        table.setMaximumHeight(190)
        for i in range(1, 6):
            prefix = f"case_{i}"
            enabled = bool(node.params.get(f"{prefix}_enabled", params_by_name[f"{prefix}_enabled"].default))
            priority = node.params.get(f"{prefix}_priority", params_by_name[f"{prefix}_priority"].default)
            typ = str(node.params.get(f"{prefix}_type", params_by_name[f"{prefix}_type"].default) or "")
            name = str(node.params.get(f"{prefix}_name", params_by_name[f"{prefix}_name"].default) or f"case_{i}")
            binding_edge = self._incoming_data_edge_for_port(node, f"{prefix}_bool", edges)
            bound = binding_edge is not None
            exec_connected = self._outgoing_exec_connected(node, f"case_{i}", edges)
            values = ["✓" if enabled or bound else "—", "已连接" if bound else "未连接", str(priority), typ, name, "已连接" if exec_connected else "未连接"]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if not enabled and not bound:
                    item.setForeground(QBrush(QColor("#64748b")))
                elif bound and col == 1:
                    item.setForeground(QBrush(QColor("#86efac")))
                elif not exec_connected and col == 5:
                    item.setForeground(QBrush(QColor("#fbbf24")))
                table.setItem(i - 1, col, item)
        table.resizeColumnsToContents()
        list_layout.addWidget(table)

        button_row = QHBoxLayout()
        for text in ("新增条件", "删除条件", "上移", "下移"):
            button = QPushButton(text)
            button.setEnabled(False)
            button.setToolTip("当前 ConditionGroup v2 固定 5 cases；动态新增/删除/排序按钮预留给 Dynamic Ports v1。")
            button_row.addWidget(button)
        list_layout.addLayout(button_row)
        form.addRow(list_box)

        selector = QComboBox()
        first_enabled = 0
        for i in range(1, 6):
            prefix = f"case_{i}"
            enabled = bool(node.params.get(f"{prefix}_enabled", params_by_name[f"{prefix}_enabled"].default))
            bound = self._incoming_data_edge_for_port(node, f"{prefix}_bool", edges) is not None
            if (enabled or bound) and first_enabled == 0:
                first_enabled = i
            name = str(node.params.get(f"{prefix}_name", params_by_name[f"{prefix}_name"].default) or f"case_{i}")
            typ = str(node.params.get(f"{prefix}_type", params_by_name[f"{prefix}_type"].default) or "")
            bind_tag = "已连接" if bound else "未连接"
            selector.addItem(f"Case {i} · {name} · {typ} · {bind_tag}", i)
        selector.setCurrentIndex(max(0, (first_enabled or 1) - 1))
        form.addRow("当前条件", selector)

        case_stack = QWidget()
        case_stack_layout = QVBoxLayout(case_stack)
        case_stack_layout.setContentsMargins(0, 0, 0, 0)
        case_stack_layout.setSpacing(8)
        case_widgets: list[QWidget] = []
        case_suffixes = (
            "enabled",
            "name",
            "type",
            "priority",
            "bool",
            "expression",
            "min_score",
            "mock_hit",
            "mock_score",
            "mock_x",
            "mock_y",
            "mock_width",
            "mock_height",
            "coordinate_space",
        )
        for i in range(1, 6):
            prefix = f"case_{i}"
            body = QWidget()
            body_layout = QFormLayout(body)
            body_layout.setContentsMargins(0, 0, 0, 0)
            body_layout.setSpacing(8)
            title = QLabel(f"Case {i} 当前条件编辑")
            title.setWordWrap(True)
            title.setStyleSheet("color: #e2e8f0; font-weight: 600; margin-top: 4px;")
            body_layout.addRow(title)
            binding_edge = self._incoming_data_edge_for_port(node, f"{prefix}_bool", edges)
            binding_label = QLabel(f"布尔输入：{self._edge_label(binding_edge)}\nCase 输出：{'已连接' if self._outgoing_exec_connected(node, f'case_{i}', edges) else '未连接'}")
            binding_label.setWordWrap(True)
            binding_label.setStyleSheet("color: #94a3b8;")
            body_layout.addRow("连接状态", binding_label)
            for suffix in case_suffixes:
                name = f"{prefix}_{suffix}"
                param = params_by_name.get(name)
                if param is not None:
                    self._add_param_row(body_layout, param, node, nodes)
            body.setVisible(i == selector.currentData())
            case_stack_layout.addWidget(body)
            case_widgets.append(body)
        form.addRow(case_stack)

        def _show_case(index: int) -> None:
            selected = int(selector.itemData(index) or 1)
            for idx, widget in enumerate(case_widgets, start=1):
                widget.setVisible(idx == selected)
            if 0 <= selected - 1 < table.rowCount():
                table.selectRow(selected - 1)

        selector.currentIndexChanged.connect(_show_case)
        table.currentCellChanged.connect(lambda row, _col, _prev_row, _prev_col: selector.setCurrentIndex(max(0, row)))
        _show_case(selector.currentIndex())

        boundary = QLabel(
            "布局边界：画布上方是固定数据/控制接口；下方是可向下延长的条件路由区。"
            "当前仍固定 5 cases，不改 RuntimePlan；无限条件留给 Dynamic Ports v1。"
        )
        boundary.setWordWrap(True)
        boundary.setStyleSheet("color: #94a3b8;")
        form.addRow(boundary)


    def _add_wait_any_params(self, form: QFormLayout, node: BlueprintV2Node, spec: NodeSpec, nodes: list[BlueprintV2Node] | None = None, edges: list[BlueprintV2Edge] | None = None) -> None:
        """WaitAny v2 editor using the same list + current condition shape as ConditionGroup.

        The runtime/spec still expose five fixed condition_N_bool ports. This editor deliberately
        avoids the old flat parameter wall and establishes the UI shape for future Dynamic Ports v1.
        """
        params_by_name = {param.name: param for param in spec.params}
        self._add_form_section(
            form,
            "WaitAny v2 / 等待任意条件",
            "固定 5 个 condition；任意已连接/启用条件命中后统一走 success，全部未命中到结束走 timeout。",
        )
        for name in ("evaluation_mode", "timeout_ms", "interval_ms", "max_attempts"):
            param = params_by_name.get(name)
            if param is not None:
                self._add_param_row(form, param, node, nodes)

        list_box = QWidget()
        list_layout = QVBoxLayout(list_box)
        list_layout.setContentsMargins(0, 0, 0, 0)
        list_layout.setSpacing(6)
        hint = QLabel(
            "条件列表：当前版本固定 5 条；只要 condition_N_bool 已连接就视为显式启用。"
            "新增/删除按钮先作为 Dynamic Ports v1 预留。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #93c5fd;")
        list_layout.addWidget(hint)

        table = QTableWidget(5, 5)
        table.setHorizontalHeaderLabels(["启用", "绑定", "优先级", "类型", "名称"])
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.setMinimumHeight(148)
        table.setMaximumHeight(190)
        for i in range(1, 6):
            prefix = f"condition_{i}"
            enabled = bool(node.params.get(f"{prefix}_enabled", params_by_name[f"{prefix}_enabled"].default))
            priority = node.params.get(f"{prefix}_priority", params_by_name[f"{prefix}_priority"].default)
            typ = str(node.params.get(f"{prefix}_type", params_by_name[f"{prefix}_type"].default) or "")
            name = str(node.params.get(f"{prefix}_name", params_by_name[f"{prefix}_name"].default) or f"condition_{i}")
            binding_edge = self._incoming_data_edge_for_port(node, f"{prefix}_bool", edges)
            bound = binding_edge is not None
            values = ["✓" if enabled or bound else "—", "已连接" if bound else "未连接", str(priority), typ, name]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if not enabled and not bound:
                    item.setForeground(QBrush(QColor("#64748b")))
                elif bound and col == 1:
                    item.setForeground(QBrush(QColor("#86efac")))
                table.setItem(i - 1, col, item)
        table.resizeColumnsToContents()
        list_layout.addWidget(table)

        button_row = QHBoxLayout()
        for text in ("新增条件", "删除条件", "上移", "下移"):
            button = QPushButton(text)
            button.setEnabled(False)
            button.setToolTip("当前 WaitAny v2 固定 5 conditions；动态新增/删除/排序按钮预留给 Dynamic Ports v1。")
            button_row.addWidget(button)
        list_layout.addLayout(button_row)
        form.addRow(list_box)

        selector = QComboBox()
        first_active = 0
        for i in range(1, 6):
            prefix = f"condition_{i}"
            enabled = bool(node.params.get(f"{prefix}_enabled", params_by_name[f"{prefix}_enabled"].default))
            bound = self._incoming_data_edge_for_port(node, f"{prefix}_bool", edges) is not None
            if (enabled or bound) and first_active == 0:
                first_active = i
            name = str(node.params.get(f"{prefix}_name", params_by_name[f"{prefix}_name"].default) or f"condition_{i}")
            typ = str(node.params.get(f"{prefix}_type", params_by_name[f"{prefix}_type"].default) or "")
            bind_tag = "已连接" if bound else "未连接"
            selector.addItem(f"Condition {i} · {name} · {typ} · {bind_tag}", i)
        selector.setCurrentIndex(max(0, (first_active or 1) - 1))
        form.addRow("当前条件", selector)

        condition_stack = QWidget()
        condition_stack_layout = QVBoxLayout(condition_stack)
        condition_stack_layout.setContentsMargins(0, 0, 0, 0)
        condition_stack_layout.setSpacing(8)
        condition_widgets: list[QWidget] = []
        condition_suffixes = (
            "enabled",
            "name",
            "type",
            "priority",
            "bool",
            "expression",
            "min_score",
        )
        for i in range(1, 6):
            prefix = f"condition_{i}"
            body = QWidget()
            body_layout = QFormLayout(body)
            body_layout.setContentsMargins(0, 0, 0, 0)
            body_layout.setSpacing(8)
            title = QLabel(f"Condition {i} 当前条件编辑")
            title.setWordWrap(True)
            title.setStyleSheet("color: #e2e8f0; font-weight: 600; margin-top: 4px;")
            body_layout.addRow(title)
            binding_edge = self._incoming_data_edge_for_port(node, f"{prefix}_bool", edges)
            binding_label = QLabel(f"布尔输入：{self._edge_label(binding_edge)}")
            binding_label.setWordWrap(True)
            binding_label.setStyleSheet("color: #94a3b8;")
            body_layout.addRow("连接状态", binding_label)
            for suffix in condition_suffixes:
                name = f"{prefix}_{suffix}"
                param = params_by_name.get(name)
                if param is not None:
                    self._add_param_row(body_layout, param, node, nodes)
            body.setVisible(i == selector.currentData())
            condition_stack_layout.addWidget(body)
            condition_widgets.append(body)
        form.addRow(condition_stack)

        def _show_condition(index: int) -> None:
            selected = int(selector.itemData(index) or 1)
            for idx, widget in enumerate(condition_widgets, start=1):
                widget.setVisible(idx == selected)
            if 0 <= selected - 1 < table.rowCount():
                table.selectRow(selected - 1)

        selector.currentIndexChanged.connect(_show_condition)
        table.currentCellChanged.connect(lambda row, _col, _prev_row, _prev_col: selector.setCurrentIndex(max(0, row)))
        _show_condition(selector.currentIndex())

        exit_hint = QLabel(
            "出口语义：success=任意条件命中；timeout=全部未命中直到结束；failure=执行异常。"
            f" 当前 success 输出：{'已连接' if self._outgoing_exec_connected(node, 'success', edges) else '未连接'}；"
            f"timeout 输出：{'已连接' if self._outgoing_exec_connected(node, 'timeout', edges) else '未连接'}；"
            f"failure 输出：{'已连接' if self._outgoing_exec_connected(node, 'failure', edges) else '未连接'}。"
        )
        exit_hint.setWordWrap(True)
        exit_hint.setStyleSheet("color: #94a3b8;")
        form.addRow(exit_hint)

    def _build_subblueprint_reference_combo(
        self,
        value: Any,
        subblueprints: list[BlueprintV2SubBlueprintRef] | None,
    ) -> QComboBox:
        combo = QComboBox()
        combo.setProperty("value_from_data", True)
        combo.addItem("未绑定子蓝图引用", "")
        for ref in subblueprints or []:
            label = ref.alias or ref.id
            state = "" if ref.enabled else " · 已禁用"
            combo.addItem(f"{label} ({ref.id}){state}", ref.id)
            combo.setItemData(
                combo.count() - 1,
                f"引用 ID: {ref.id}\n路径: {ref.path}\n启用: {ref.enabled}\n备注: {ref.note or '-'}",
                Qt.ToolTipRole,
            )
        current = str(value or "")
        index = combo.findData(current)
        if index < 0 and current:
            combo.addItem(f"{current} · 未找到引用", current)
            index = combo.findData(current)
        combo.setCurrentIndex(max(0, index))
        combo.setToolTip(combo.itemData(combo.currentIndex(), Qt.ToolTipRole) or "")
        combo.currentIndexChanged.connect(
            lambda _index, c=combo: c.setToolTip(c.itemData(c.currentIndex(), Qt.ToolTipRole) or "")
        )
        return combo

    def _request_open_subblueprint(self) -> None:
        if self._edit_node_id:
            self.subblueprint_open_requested.emit(self._edit_node_id)

    def _request_edit_subblueprint_bindings(self) -> None:
        if not self._edit_node_id:
            return
        reference_id = ""
        binding = self._param_widgets.get("reference_id")
        if binding is not None:
            _spec, widget = binding
            if isinstance(widget, QComboBox):
                reference_id = str(widget.currentData() or widget.currentText() or "").strip()
        self.subblueprint_binding_edit_requested.emit(self._edit_node_id, reference_id)

    def _build_node_edit_form(
        self,
        node: BlueprintV2Node,
        spec: Optional[NodeSpec],
        resources: list[BlueprintV2Resource] | None = None,
        nodes: list[BlueprintV2Node] | None = None,
        edges: list[BlueprintV2Edge] | None = None,
        subblueprints: list[BlueprintV2SubBlueprintRef] | None = None,
    ) -> None:
        self._clear_edit_layout()
        self._edit_node_id = node.id
        self._edit_node_spec_id = node.spec
        self._param_widgets.clear()
        self._node_resource_id_edit = None
        self._node_resource_type = ""
        self._goal_adapter_profile_editor = None
        self._node_apply_issue_label = None

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        form = QFormLayout(body)
        form.setContentsMargins(4, 4, 4, 4)
        form.setSpacing(8)

        id_view = QLineEdit(node.id)
        id_view.setReadOnly(True)
        form.addRow("节点 ID", id_view)

        spec_view = QLineEdit(node.spec)
        spec_view.setReadOnly(True)
        form.addRow("规格 ID", spec_view)

        self._title_edit = QLineEdit(node.title)
        form.addRow("标题", self._title_edit)

        self._enabled_edit = QCheckBox()
        self._enabled_edit.setChecked(bool(node.enabled))
        form.addRow("启用", self._enabled_edit)

        self._note_edit = QLineEdit(node.note)
        form.addRow("备注", self._note_edit)

        resource_type = resource_type_for_node_spec(node.spec)
        if resource_type:
            self._node_resource_type = resource_type
            resource_list = [r for r in (resources or []) if r.resource_type == resource_type]
            combo = QComboBox()
            combo.addItem("未绑定", "")
            current = str(node.params.get("resource_id", ""))
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
            combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            combo.setMaxVisibleItems(16)
            for resource in sorted(resource_list, key=lambda item: (resource_combo_label(item), item.id)):
                label = resource_combo_label(resource)
                file_name = resource_file_name(resource.value)
                if file_name and file_name not in label:
                    # Keep the popup useful but compact. Do not include full path here.
                    label = f"{label} · {file_name}"
                combo.addItem(label, resource.id)
                item_index = combo.count() - 1
                combo.setItemData(item_index, resource_combo_tooltip(resource), Qt.ToolTipRole)
                combo.setItemData(item_index, resource.id, Qt.UserRole)
            index = combo.findData(current)
            if index < 0 and current:
                combo.addItem(f"{current} · 未找到/类型不匹配", current)
                index = combo.findData(current)
            combo.setCurrentIndex(max(0, index))
            combo.setToolTip(combo.itemData(combo.currentIndex(), Qt.ToolTipRole) or "")
            combo.currentIndexChanged.connect(
                lambda _index, c=combo: c.setToolTip(c.itemData(c.currentIndex(), Qt.ToolTipRole) or "")
            )
            self._node_resource_id_edit = combo
            form.addRow(f"引用资源（{resource_type}）", combo)

        if node.spec in {"input.mouse_click", "input.mouse_move"}:
            target_help = QLabel("绿色=流程；蓝色=动作目标数据。鼠标节点目标口只接收 ActionTarget。")
            target_help.setWordWrap(True)
            target_help.setToolTip(
                "Strict Port Contract：识别结果不能直接接鼠标目标口。\n"
                "请使用 vision.*.result → target.from_recognition → input.mouse_click.target。\n"
                "数据线不触发执行；执行线仍需单独连接。"
            )
            form.addRow("目标接口", target_help)

        if spec and spec.params:
            if node.spec == "resource.goal_adapter_profile":
                self._goal_adapter_profile_editor = GoalAdapterProfileEditor(dict(node.params or {}))
                form.addRow("正式 GoalAdapterProfile", self._goal_adapter_profile_editor)
                hint = QLabel(
                    "短语映射、目标描述符、约束与请求副作用均通过结构化字段保存；"
                    "schema_constrained_llm 只作者化配置，Phase 11C 前默认产品 resolver 仍 fail-closed。"
                )
                hint.setWordWrap(True)
                hint.setStyleSheet("color: #93c5fd;")
                form.addRow("产品边界", hint)
            elif node.spec == "logic.condition_group":
                self._add_condition_group_params(form, node, spec, nodes, edges)
            elif node.spec == "logic.wait_any":
                self._add_wait_any_params(form, node, spec, nodes, edges)
            elif node.spec == "target.from_event_bus":
                self._add_event_bus_target_params(form, node, spec, nodes)
            elif node.spec in {
                "vision.multi_template_match",
                "vision.wait_multi_template_match",
            }:
                params_by_name = {param.name: param for param in spec.params}
                mock_names = {
                    "mock_hit",
                    "mock_score",
                    "mock_x",
                    "mock_y",
                    "mock_width",
                    "mock_height",
                }
                live_hint = QLabel(
                    "正式 Canonical Live 使用真实 Capture Frame 对全部模板候选执行匹配；"
                    "下面的 Mock 字段仅用于 Toy / Dry-run / deterministic test，"
                    "不得作为真实输入证据。"
                )
                live_hint.setWordWrap(True)
                live_hint.setStyleSheet("color: #86efac;")
                form.addRow("Real / Mock 边界", live_hint)
                for param in spec.params:
                    if param.name not in mock_names:
                        self._add_param_row(form, param, node, nodes)
                self._add_form_section(
                    form,
                    "测试 / Mock / Developer",
                    "仅测试用途。Real Input 会拒绝 mock / synthetic RecognitionResult 作为动作证据。",
                )
                for name in (
                    "mock_hit",
                    "mock_score",
                    "mock_x",
                    "mock_y",
                    "mock_width",
                    "mock_height",
                ):
                    param = params_by_name.get(name)
                    if param is not None:
                        self._add_param_row(form, param, node, nodes)
            elif node.spec == "subblueprint.call":
                call_hint = QLabel(
                    "V4.34.6.3 提供统一 JSON 引用、可视化绑定与非执行 RuntimePlan 调用计划预览。Runner 调用栈仍关闭。"
                )
                call_hint.setWordWrap(True)
                call_hint.setStyleSheet("color: #fbbf24;")
                form.addRow("运行边界", call_hint)
                for param in spec.params:
                    if param.name == "reference_id":
                        widget = self._build_subblueprint_reference_combo(
                            node.params.get(param.name, param.default), subblueprints
                        )
                        widget.setToolTip(param.description + "\n双击调用节点可打开绑定的子蓝图。")
                        self._param_widgets[param.name] = (param, widget)
                        form.addRow(param.label, widget)
                    else:
                        self._add_param_row(form, param, node, nodes)
            else:
                for param in spec.params:
                    self._add_param_row(form, param, node, nodes)

        if resource_type == "region" and spec is not None:
            geometry_fields = ("x", "y", "width", "height", "space")
            bound_regions = {item.id: item for item in resource_list}
            summary = QLabel()
            form.addRow("生效区域", summary)

            def show_resolved_region():
                resource = bound_regions.get(combo.currentData())
                summary.setText(resource_value_summary(resource.value) if resource else "")
                form.setRowVisible(summary, resource is not None)
                for name in geometry_fields:
                    form.setRowVisible(self._param_widgets[name][1], resource is None)

            combo.currentIndexChanged.connect(show_resolved_region)
            show_resolved_region()

        self._node_apply_issue_label = QLabel()
        self._node_apply_issue_label.setWordWrap(True)
        self._node_apply_issue_label.setStyleSheet("color: #fca5a5;")
        form.addRow(self._node_apply_issue_label)

        scroll.setWidget(body)
        apply_btn = QPushButton("应用节点修改")
        apply_btn.clicked.connect(self._emit_apply_node_update)

        self.edit_layout.addWidget(scroll, 1)
        if node.spec == "subblueprint.call":
            binding_btn = QPushButton("可视化编辑接口绑定")
            binding_btn.setToolTip("读取所选子蓝图的显式 interface，按端口编辑输入/输出映射。")
            binding_btn.clicked.connect(self._request_edit_subblueprint_bindings)
            self.edit_layout.addWidget(binding_btn)
            open_btn = QPushButton("打开绑定子蓝图")
            open_btn.clicked.connect(self._request_open_subblueprint)
            self.edit_layout.addWidget(open_btn)
        if spec and self._is_previewable_vision_node(node.spec):
            probe_hint_text = "节点级识别测试会使用当前节点参数、已连接的资源节点，以及当前窗口绑定。"
            if node.spec == "vision.ocr_read":
                probe_hint_text += " OCR 会先探测宿主真实后端；图像不写入蓝图、RuntimePlan 或调试产物，Tesseract 临时 PNG 会在调用后删除。"
            if node.spec == "vision.yolo_detect":
                probe_hint_text += " YOLO 只接受显式本地模型与显式区域；不会自动下载模型，图像与模型对象都不会写入蓝图或 RuntimePlan。"
            probe_hint = QLabel(probe_hint_text)
            probe_hint.setWordWrap(True)
            self.edit_layout.addWidget(probe_hint)
            probe_btn = QPushButton("测试此识别节点")
            probe_btn.clicked.connect(self._request_vision_node_probe)
            self.edit_layout.addWidget(probe_btn)
        self.edit_layout.addWidget(apply_btn)

    def _emit_apply_node_update(self) -> None:
        if not self._edit_node_id:
            return
        if self._node_apply_issue_label is not None:
            self._node_apply_issue_label.setText("")
        params: dict[str, Any] = {}
        if self._goal_adapter_profile_editor is not None:
            params, issues = self._goal_adapter_profile_editor.candidate_profile()
            if issues:
                if self._node_apply_issue_label is not None:
                    self._node_apply_issue_label.setText(
                        "无法应用：GoalAdapterProfile 候选未通过正式校验；节点、dirty 与 undo 均未修改。\n"
                        + "\n".join(f"• {item}" for item in issues)
                    )
                return
        else:
            try:
                for name, (spec, widget) in self._param_widgets.items():
                    params[name] = self._widget_value(spec, widget)
            except (TypeError, ValueError) as exc:
                self._node_apply_issue_label.setText(f"无法应用节点配置。{exc}")
                return
        if self._node_resource_id_edit is not None:
            params["resource_id"] = str(self._node_resource_id_edit.currentData() or "")
        payload = {
            "title": self._title_edit.text() if self._title_edit else "",
            "note": self._note_edit.text() if self._note_edit else "",
            "enabled": self._enabled_edit.isChecked() if self._enabled_edit else True,
            "params": params,
        }
        self.node_update_requested.emit(self._edit_node_id, payload)


    def _build_group_edit_form(self, group: BlueprintV2Group) -> None:
        self._clear_edit_layout()
        self._edit_group_id = group.id

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        form = QFormLayout(body)
        form.setContentsMargins(4, 4, 4, 4)
        form.setSpacing(8)

        id_view = QLineEdit(group.id)
        id_view.setReadOnly(True)
        form.addRow("分组 ID", id_view)

        self._group_title_edit = QLineEdit(group.title)
        form.addRow("标题", self._group_title_edit)

        self._group_color_edit = QLineEdit(group.color)
        self._group_color_edit.setPlaceholderText("#2D3A4A")
        form.addRow("颜色", self._group_color_edit)

        self._group_width_edit = QLineEdit(str(group.width))
        form.addRow("宽度", self._group_width_edit)

        self._group_height_edit = QLineEdit(str(group.height))
        form.addRow("高度", self._group_height_edit)

        ui = group.ui
        self._group_stage_brief_edit = QPlainTextEdit(str(ui.get("stage_brief") or ""))
        self._group_stage_brief_edit.setMaximumHeight(76)
        form.addRow("阶段目标说明", self._group_stage_brief_edit)

        actions = QHBoxLayout()
        export_button = QPushButton("导出上下文")
        ai_button = QPushButton("交给 AI 修改")
        self._group_review_button = QPushButton()
        for button, signal in (
            (export_button, self.group_export_context_requested),
            (ai_button, self.group_ai_edit_requested),
            (self._group_review_button, self.group_review_patches_requested),
        ):
            button.clicked.connect(lambda _checked=False, request=signal: request.emit(group.id))
            actions.addWidget(button)
        form.addRow(actions)
        self.set_group_pending_patch_counts(self._group_pending_patch_counts)

        scope_role = str(ui.get("scope_role", ui.get("scope_type", "visual_group")) or "visual_group")
        self._group_scope_role_edit = QComboBox()
        self._group_scope_role_edit.setProperty("value_from_data", True)
        for value in ("visual_group", "monitor_scope_contract", "global_future"):
            self._group_scope_role_edit.addItem(_group_scope_label(value), value)
        idx = self._group_scope_role_edit.findData(scope_role)
        self._group_scope_role_edit.setCurrentIndex(max(0, idx))
        self._group_scope_role_edit.setToolTip("V4.15.6：这是 Scope 可视化/契约占位，不会让 UI 分组直接改变 RuntimePlan。")
        form.addRow("分组用途", self._group_scope_role_edit)

        lifecycle = str(ui.get("lifecycle", "none") or "none")
        self._group_scope_lifecycle_edit = QComboBox()
        self._group_scope_lifecycle_edit.setProperty("value_from_data", True)
        for value in ("none", "while_inside_scope_future", "global_future"):
            self._group_scope_lifecycle_edit.addItem(_group_scope_lifecycle_label(value), value)
        idx = self._group_scope_lifecycle_edit.findData(lifecycle)
        self._group_scope_lifecycle_edit.setCurrentIndex(max(0, idx))
        self._group_scope_lifecycle_edit.setToolTip("只记录成品期作用域意图；真正运行生命周期等 V4.16 DetectionBus / MonitorScope Runtime。")
        form.addRow("生命周期", self._group_scope_lifecycle_edit)

        hint = QLabel("V4.15.6：Scope 先做可视化与契约占位。Watcher 默认不全局；Monitor 只能调度连线或显式订阅的 Watcher；全局监控等待 DetectionBus。")
        hint.setWordWrap(True)
        form.addRow("Scope 契约", hint)

        scroll.setWidget(body)
        apply_btn = QPushButton("应用分组修改")
        apply_btn.clicked.connect(self._emit_apply_group_update)

        self.edit_layout.addWidget(scroll, 1)
        self.edit_layout.addWidget(apply_btn)

    def set_group_pending_patch_counts(self, counts: dict[str, int]) -> None:
        self._group_pending_patch_counts = counts
        if self._group_review_button is not None:
            count = counts.get(self._edit_group_id, 0)
            self._group_review_button.setText(f"审阅补丁 ({count})" if count else "审阅补丁")
            self._group_review_button.setEnabled(count > 0)

    def _emit_apply_group_update(self) -> None:
        if not self._edit_group_id:
            return
        try:
            width = float(self._group_width_edit.text()) if self._group_width_edit else 480.0
        except ValueError:
            width = 480.0
        try:
            height = float(self._group_height_edit.text()) if self._group_height_edit else 300.0
        except ValueError:
            height = 300.0
        scope_role = str(self._group_scope_role_edit.currentData() if self._group_scope_role_edit else "visual_group")
        lifecycle = str(self._group_scope_lifecycle_edit.currentData() if self._group_scope_lifecycle_edit else "none")
        payload = {
            "title": self._group_title_edit.text() if self._group_title_edit else "",
            "color": self._group_color_edit.text() if self._group_color_edit else "#2D3A4A",
            "width": max(80.0, width),
            "height": max(60.0, height),
            "ui": {
                "stage_brief": self._group_stage_brief_edit.toPlainText().strip(),
                "scope_contract_v1": True,
                "scope_role": scope_role or "visual_group",
                "scope_type": scope_role or "visual_group",
                "lifecycle": lifecycle or "none",
                "runtime_semantics": "ui_contract_only",
                "global_requires_detection_bus": (scope_role == "global_future"),
            },
        }
        self.group_update_requested.emit(self._edit_group_id, payload)

    def activate_edit_tab(self, *, focus_primary: bool = True) -> None:
        """Prefer the authoring surface after creating an empty object."""

        self.tabs.setCurrentWidget(self.edit_root)
        if not focus_primary:
            return
        for candidate in (
            self._resource_name_edit,
            self._resource_id_edit,
            self._title_edit,
            self._note_edit,
        ):
            if candidate is not None and candidate.isEnabled():
                candidate.setFocus(Qt.OtherFocusReason)
                if hasattr(candidate, "selectAll"):
                    candidate.selectAll()
                break

    def show_project(self, project: BlueprintV2Project, path: Optional[Path]) -> None:
        lines = [
            "项目详情",
            "",
            f"名称      : {project.name}",
            f"路径      : {path if path else '<内存>'}",
            f"Schema    : {project.schema} v{project.schema_version}",
            f"入口      : {project.entry_node}",
            "",
            "数量",
            f"节点      : {len(project.nodes)}",
            f"连线      : {len(project.edges)}",
            f"资源      : {len(project.resources)}",
            f"分组      : {len(project.groups)}",
            f"监视器    : {len(project.watchers)}",
            f"接口输入  : {len(project.interface.inputs)}",
            f"接口输出  : {len(project.interface.outputs)}",
            f"子蓝图引用: {len(project.subblueprints)}",
        ]
        self.summary.setPlainText("\n".join(lines))
        self.raw.setPlainText(str(project.to_dict()))
        self._set_edit_placeholder("当前选择的是项目。选择节点后可编辑。")
        self.tabs.setCurrentWidget(self.summary)

    def show_node(
        self,
        node: BlueprintV2Node,
        spec: Optional[NodeSpec],
        resources: list[BlueprintV2Resource] | None = None,
        nodes: list[BlueprintV2Node] | None = None,
        edges: list[BlueprintV2Edge] | None = None,
        subblueprints: list[BlueprintV2SubBlueprintRef] | None = None,
    ) -> None:
        lines = [
            "节点详情",
            "",
            f"ID       : {node.id}",
            f"标题     : {node.title or node.id}",
            f"Spec     : {node.spec}",
            f"启用     : {node.enabled}",
            f"位置     : ({node.position.x:.0f}, {node.position.y:.0f})",
            f"备注     : {node.note or '-'}",
        ]

        resource_type = resource_type_for_node_spec(node.spec)
        if resource_type:
            resource_id = str(node.params.get("resource_id", ""))
            matched = next(
                (r for r in (resources or []) if r.id == resource_id and r.resource_type == resource_type),
                None,
            )
            lines.extend([
                "",
                "资源绑定",
                f"类型     : {resource_type}",
                f"资源 ID  : {resource_id or '未绑定'}",
                f"状态     : {'已绑定' if matched else ('资源不存在/类型不匹配' if resource_id else '未绑定')}",
            ])
            if matched:
                lines.extend([
                    f"资源名称 : {matched.name or '-'}",
                    f"资源摘要 : {resource_value_summary(matched.value)}",
                ])

        if node.spec == "subblueprint.call":
            reference_id = str(node.params.get("reference_id", "") or "")
            ref = next((item for item in (subblueprints or []) if item.id == reference_id), None)
            lines.extend([
                "",
                "子蓝图调用绑定",
                f"引用 ID  : {reference_id or '未绑定'}",
                f"引用状态 : {'已解析' if ref and ref.enabled else ('已禁用' if ref else '未找到')}",
                f"目标路径 : {ref.path if ref else '-'}",
                "运行状态 : 关闭（仅审计与编辑器导航）",
            ])

        lines.extend(_resource_binding_summary_lines(node, spec, resources, nodes, edges))

        if node.spec == TASK_GOAL_SPEC_ID and edges is not None:
            destinations = [
                f"{edge.dst_node}.{edge.dst_port}"
                for edge in edges
                if edge.enabled and edge.kind == "data"
                and edge.src_node == node.id and edge.src_port == "active_goal"
            ]
            lines.extend(["", "蓝图内活动目标（数据）"])
            if destinations:
                lines.append("已连接：" + "、".join(destinations))
                lines.append("是否派发、执行或验证完成，请查看对应 Run 回执。")
            else:
                lines.append("未接到消费者。经过此节点时会建立目标数据，后续仍由现有执行线决定。")

        lines.extend([
            "",
            "参数",
        ])
        if node.params:
            lines.extend(f"  · {k}: {v!r}" for k, v in node.params.items())
        else:
            lines.append("  · 无")

        if spec:
            lines.extend([
                "",
                "规格摘要",
                f"名称     : {spec.label}",
                f"分类     : {spec.category}",
                f"说明     : {spec.description}",
            ])
            if node.spec == "logic.condition_group":
                lines.extend([
                    "",
                    "ConditionGroup UX",
                    "  · 当前固定 5 cases；动态无限条件留到 Dynamic Ports v1。",
                    "  · 上半区为数据端口，下半区为 exec 条件路由端口。",
                    "  · case_1~case_5 / none_matched / failure 不携带数据。",
                    "  · condition_result / recognition_result / action_target / matched_* 独立输出。",
                ])
            lines.extend([
                "",
                "输入端口",
            ])
            lines.extend(f"  · {p.name} ({p.layer}/{p.port_type}{' / 多输入' if getattr(p, 'multiple', False) else ''})" for p in spec.inputs)
            lines.append("")
            lines.append("输出端口")
            lines.extend(f"  · {p.name} ({p.layer}/{p.port_type})" for p in spec.outputs)

        self._current_edges = list(edges or [])
        self._current_subblueprints = list(subblueprints or [])
        self.summary.setPlainText("\n".join(lines))
        self.raw.setPlainText(str(node.to_dict()))
        self._build_node_edit_form(node, spec, resources, nodes, edges, subblueprints)
        self.tabs.setCurrentWidget(self.summary)




    def _safe_json_loads(self, raw: str, fallback: Any) -> Any:
        try:
            return json.loads(raw or "")
        except Exception:
            return fallback

    def _combo_with_values(self, values: list[str], current: str) -> QComboBox:
        combo = QComboBox()
        for item in values:
            combo.addItem(item, item)
        index = combo.findData(current)
        if index < 0:
            combo.addItem(current, current)
            index = combo.findData(current)
        combo.setCurrentIndex(max(0, index))
        return combo

    def _resource_current_common(self) -> tuple[str, str, str, str, dict[str, Any]]:
        resource_id = self._resource_id_edit.text().strip() if self._resource_id_edit else self._edit_resource_id
        resource_type = str(self._resource_type_edit.currentData()) if self._resource_type_edit else "template_image"
        name = self._resource_name_edit.text() if self._resource_name_edit else ""
        note = self._resource_note_edit.text() if self._resource_note_edit else ""
        if self._guided_resource_editor is not None:
            self._guided_resource_editor.set_resource_id(resource_id)
            value, _issues = self._guided_resource_editor.candidate_value()
            value = value if isinstance(value, dict) else {}
        else:
            raw = self._resource_value_edit.toPlainText() if self._resource_value_edit else "{}"
            value = self._safe_json_loads(raw, {})
            if not isinstance(value, dict):
                value = {"value": value}
        return resource_id, resource_type, name, note, value

    def _on_resource_type_changed(self) -> None:
        if not self._edit_resource_id or not self._resource_type_edit:
            return
        resource_id, resource_type, name, note, value = self._resource_current_common()
        value = merge_default_value(resource_type, value)
        resource = BlueprintV2Resource(
            id=resource_id or self._edit_resource_id,
            resource_type=resource_type,
            name=name,
            note=note,
            value=value,
        )
        self._build_resource_edit_form(resource)

    def _project_base_dir(self) -> Path | None:
        if self._resource_project_path:
            try:
                return self._resource_project_path.parent.resolve()
            except Exception:
                return self._resource_project_path.parent
        return None

    def _resolve_resource_path(self, path_text: str) -> Path:
        raw = str(path_text or "").strip().strip('"')
        if not raw:
            return Path("")
        path = Path(raw).expanduser()
        if path.is_absolute():
            return path
        base_dir = self._project_base_dir()
        if base_dir:
            return base_dir / path
        return Path.cwd() / path

    def _display_path_for_project(self, path_text: str) -> str:
        """Prefer a project-relative path when the selected file lives under the project folder."""
        raw = str(path_text or "").strip()
        if not raw:
            return ""
        selected = Path(raw).expanduser()
        if not selected.is_absolute():
            return selected.as_posix()

        base_dir = self._project_base_dir()
        if not base_dir:
            return selected.as_posix()

        try:
            relative = selected.resolve().relative_to(base_dir.resolve())
            return relative.as_posix()
        except Exception:
            return selected.as_posix()

    def _sync_template_path_to_value_json(self) -> None:
        if not self._resource_value_edit or not self._resource_path_edit:
            return
        value = self._safe_json_loads(self._resource_value_edit.toPlainText() or "{}", {})
        if not isinstance(value, dict):
            value = {"value": value}
        value["path"] = self._resource_path_edit.text()
        if self._resource_threshold_edit:
            text = self._resource_threshold_edit.text()
            try:
                value["threshold"] = float(text)
            except ValueError:
                value["threshold"] = text
        self._resource_value_edit.blockSignals(True)
        self._resource_value_edit.setPlainText(json.dumps(value, ensure_ascii=False, indent=2))
        self._resource_value_edit.blockSignals(False)

    def _set_template_preview_message(self, message: str) -> None:
        if self._resource_template_preview_label:
            self._resource_template_preview_label.setPixmap(QPixmap())
            self._resource_template_preview_label.setText(message)
        if self._resource_template_meta_label:
            self._resource_template_meta_label.setText(message)

    def _refresh_template_image_preview(self) -> None:
        if not self._resource_path_edit:
            return
        path_text = self._resource_path_edit.text().strip()
        self._resource_path_edit.setToolTip(path_text)

        if not path_text:
            self._set_template_preview_message("未选择图片")
            return

        image_path = self._resolve_resource_path(path_text)
        if not image_path.exists():
            self._set_template_preview_message(f"文件不存在：{image_path}")
            return
        if not image_path.is_file():
            self._set_template_preview_message(f"不是文件：{image_path}")
            return

        reader = QImageReader(str(image_path))
        size = reader.size()
        size_text = "尺寸未知"
        if size.isValid():
            size_text = f"{size.width()} x {size.height()}"

        pixmap = QPixmap(str(image_path))
        if pixmap.isNull():
            self._set_template_preview_message(f"无法加载图片：{image_path}\n{size_text}")
            return

        preview = pixmap.scaled(260, 180, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if self._resource_template_preview_label:
            self._resource_template_preview_label.setText("")
            self._resource_template_preview_label.setPixmap(preview)
        if self._resource_template_meta_label:
            rel_hint = path_text
            base_dir = self._project_base_dir()
            if base_dir:
                try:
                    rel_hint = image_path.resolve().relative_to(base_dir.resolve()).as_posix()
                except Exception:
                    rel_hint = str(image_path)
            self._resource_template_meta_label.setText(
                f"状态：可加载\n尺寸：{size_text}\n文件：{image_path.name}\n路径：{rel_hint}"
            )

    def _open_template_image_folder(self) -> None:
        if not self._resource_path_edit:
            return
        path_text = self._resource_path_edit.text().strip()
        if not path_text:
            self._set_template_preview_message("未选择图片，无法打开目录")
            return
        image_path = self._resolve_resource_path(path_text)
        folder = image_path.parent if image_path.suffix else image_path
        if not folder.exists():
            self._set_template_preview_message(f"目录不存在：{folder}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _make_template_match_source_combo(self) -> QComboBox:
        combo = QComboBox()
        for source in self._capture_source_choices(include_node=False):
            combo.addItem(source, source)
        capture_resources = [
            resource
            for resource in self._resource_all_resources
            if resource.resource_type == "capture_source"
        ]
        if capture_resources:
            combo.insertSeparator(combo.count())
            for resource in sorted(capture_resources, key=lambda item: (item.name or item.id, item.id)):
                label = f"资源: {resource.name or resource.id}"
                combo.addItem(label, f"capture_source:{resource.id}")
                idx = combo.count() - 1
                combo.setItemData(idx, resource_combo_tooltip(resource), Qt.ToolTipRole)
        combo.setToolTip("选择模板匹配测试使用的截图源。推荐优先选择已调好的 capture_source 资源。")
        combo.currentIndexChanged.connect(
            lambda _idx, c=combo: c.setToolTip(c.itemData(c.currentIndex(), Qt.ToolTipRole) or "选择模板匹配测试使用的截图源。")
        )
        return combo

    def _make_color_match_source_combo(self) -> QComboBox:
        combo = QComboBox()
        for source in self._capture_source_choices(include_node=False):
            combo.addItem(source, source)
        capture_resources = [
            resource
            for resource in self._resource_all_resources
            if resource.resource_type == "capture_source"
        ]
        if capture_resources:
            combo.insertSeparator(combo.count())
            for resource in sorted(capture_resources, key=lambda item: (item.name or item.id, item.id)):
                label = f"资源: {resource.name or resource.id}"
                combo.addItem(label, f"capture_source:{resource.id}")
                idx = combo.count() - 1
                combo.setItemData(idx, resource_combo_tooltip(resource), Qt.ToolTipRole)
        combo.setToolTip("选择颜色点集测试使用的截图源。推荐优先选择已调好的 capture_source 资源。")
        combo.currentIndexChanged.connect(
            lambda _idx, c=combo: c.setToolTip(c.itemData(c.currentIndex(), Qt.ToolTipRole) or "选择颜色点集测试使用的截图源。")
        )
        return combo

    def _request_color_point_set_match(self) -> None:
        if not self._edit_resource_id:
            return
        self._sync_color_point_set_to_value_json()
        resource_id, resource_type, name, note, value = self._resource_current_common()
        value = self._collect_typed_resource_value("color_point_set", value)
        mode = str(self._resource_color_match_mode_edit.currentData()) if self._resource_color_match_mode_edit else "all"
        ratio_text = self._resource_color_match_ratio_edit.text().strip() if self._resource_color_match_ratio_edit else "1.0"
        try:
            ratio_threshold = float(ratio_text) if ratio_text else 1.0
        except Exception:
            ratio_threshold = 1.0
        payload = {
            "id": resource_id or self._edit_resource_id,
            "resource_type": resource_type,
            "name": name,
            "note": note,
            "value": value,
            "match_source": str(self._resource_color_match_source_edit.currentData()) if self._resource_color_match_source_edit else "auto",
            "match_mode": mode,
            "ratio_threshold": ratio_threshold,
        }
        self.color_point_set_match_requested.emit(self._edit_resource_id, payload)

    def _request_template_image_match(self) -> None:
        if not self._edit_resource_id:
            return
        self._sync_template_path_to_value_json()
        resource_id, resource_type, name, note, value = self._resource_current_common()
        value = self._collect_typed_resource_value("template_image", value)
        threshold_text = ""
        if self._resource_template_match_threshold_edit:
            threshold_text = self._resource_template_match_threshold_edit.text().strip()
        if not threshold_text and self._resource_threshold_edit:
            threshold_text = self._resource_threshold_edit.text().strip()
        try:
            threshold = float(threshold_text) if threshold_text else float(value.get("threshold", 0.85))
        except Exception:
            threshold = value.get("threshold", 0.85)
        payload = {
            "id": resource_id or self._edit_resource_id,
            "resource_type": resource_type,
            "name": name,
            "note": note,
            "value": value,
            "threshold": threshold,
            "match_source": str(self._resource_template_match_source_edit.currentData()) if self._resource_template_match_source_edit else "auto",
        }
        self.template_image_match_requested.emit(self._edit_resource_id, payload)

    def _add_file_picker_row(
        self,
        form: QFormLayout,
        label: str,
        edit: QLineEdit,
        *,
        dialog_title: str = "选择图片",
        file_filter: str = "Images (*.png *.jpg *.jpeg *.bmp *.webp);;All Files (*.*)",
    ) -> QPushButton:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(edit, 1)
        button = QPushButton("选择")
        def pick() -> None:
            start_dir = ""
            current_path = edit.text().strip()
            if current_path:
                resolved = self._resolve_resource_path(current_path)
                if resolved.exists():
                    start_dir = str(resolved.parent if resolved.is_file() else resolved)
            if not start_dir:
                base_dir = self._project_base_dir()
                if base_dir:
                    start_dir = str(base_dir)
            path, _ = QFileDialog.getOpenFileName(self, dialog_title, start_dir, file_filter)
            if path:
                edit.setText(self._display_path_for_project(path))
        button.clicked.connect(pick)
        layout.addWidget(button)
        form.addRow(label, row)
        return button

    def _add_template_image_fields(self, form: QFormLayout, value: dict[str, Any]) -> None:
        self._resource_path_edit = QLineEdit(str(value.get("path", "")))
        self._resource_path_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._resource_path_edit.setMinimumWidth(120)
        self._resource_path_edit.setToolTip(self._resource_path_edit.text())
        self._add_file_picker_row(form, "图片路径", self._resource_path_edit)

        preview_root = QWidget()
        preview_layout = QVBoxLayout(preview_root)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.setSpacing(6)

        self._resource_template_preview_label = QLabel("未选择图片")
        self._resource_template_preview_label.setAlignment(Qt.AlignCenter)
        self._resource_template_preview_label.setMinimumSize(260, 120)
        self._resource_template_preview_label.setMaximumHeight(190)
        self._resource_template_preview_label.setStyleSheet(
            "QLabel { border: 1px solid #3b4252; border-radius: 6px; padding: 6px; background: #151922; }"
        )
        self._resource_template_preview_label.setWordWrap(True)
        preview_layout.addWidget(self._resource_template_preview_label)

        self._resource_template_meta_label = QLabel("未选择图片")
        self._resource_template_meta_label.setWordWrap(True)
        self._resource_template_meta_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        preview_layout.addWidget(self._resource_template_meta_label)

        action_row = QWidget()
        action_layout = QHBoxLayout(action_row)
        action_layout.setContentsMargins(0, 0, 0, 0)
        action_layout.setSpacing(6)
        reload_btn = QPushButton("重新检查")
        reload_btn.clicked.connect(self._refresh_template_image_preview)
        folder_btn = QPushButton("打开所在目录")
        folder_btn.clicked.connect(self._open_template_image_folder)
        action_layout.addWidget(reload_btn)
        action_layout.addWidget(folder_btn)
        action_layout.addStretch(1)
        preview_layout.addWidget(action_row)

        form.addRow("图片预览", preview_root)

        self._resource_path_edit.textChanged.connect(self._refresh_template_image_preview)
        self._resource_path_edit.textChanged.connect(self._sync_template_path_to_value_json)
        self._resource_threshold_edit = QLineEdit(str(value.get("threshold", 0.85)))
        self._resource_threshold_edit.textChanged.connect(self._sync_template_path_to_value_json)
        form.addRow("默认阈值", self._resource_threshold_edit)

        match_root = QWidget()
        match_layout = QVBoxLayout(match_root)
        match_layout.setContentsMargins(0, 0, 0, 0)
        match_layout.setSpacing(6)

        match_source_row = QWidget()
        match_source_layout = QHBoxLayout(match_source_row)
        match_source_layout.setContentsMargins(0, 0, 0, 0)
        match_source_layout.setSpacing(6)
        self._resource_template_match_source_edit = self._make_template_match_source_combo()
        self._resource_template_match_source_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._resource_template_match_threshold_edit = QLineEdit(str(value.get("threshold", 0.85)))
        self._resource_template_match_threshold_edit.setPlaceholderText("阈值")
        self._resource_template_match_threshold_edit.setToolTip("仅用于本次匹配测试；保存资源时仍使用上方默认阈值。")
        self._resource_template_match_threshold_edit.setMaximumWidth(90)
        match_source_layout.addWidget(self._resource_template_match_source_edit, 1)
        match_source_layout.addWidget(QLabel("阈值"))
        match_source_layout.addWidget(self._resource_template_match_threshold_edit)
        match_layout.addWidget(match_source_row)

        match_button_row = QWidget()
        match_button_layout = QHBoxLayout(match_button_row)
        match_button_layout.setContentsMargins(0, 0, 0, 0)
        match_btn = QPushButton("测试模板匹配")
        match_btn.setToolTip("按当前截图源抓图，然后用当前 template_image 路径和阈值做 OpenCV 模板匹配预览。")
        match_btn.clicked.connect(self._request_template_image_match)
        match_button_layout.addWidget(match_btn)
        match_button_layout.addStretch(1)
        match_layout.addWidget(match_button_row)

        match_hint = QLabel("先调好 capture_source，再在这里测试模板图是否能命中；结果会进入 Debug Dock，并在截图浮窗中显示匹配框。")
        match_hint.setWordWrap(True)
        match_hint.setTextInteractionFlags(Qt.TextSelectableByMouse)
        match_layout.addWidget(match_hint)
        form.addRow("匹配测试", match_root)

        self._refresh_template_image_preview()

    def _sync_yolo_model_to_value_json(self) -> None:
        if not self._resource_value_edit:
            return
        value = self._safe_json_loads(self._resource_value_edit.toPlainText() or "{}", {})
        if not isinstance(value, dict):
            value = {"value": value}
        if self._resource_path_edit:
            value["path"] = self._resource_path_edit.text()
        self._collect_yolo_reference(value)
        if self._resource_yolo_backend_edit:
            value["backend_id"] = str(self._resource_yolo_backend_edit.currentData() or "auto")
        if self._resource_yolo_device_edit:
            value["device"] = str(self._resource_yolo_device_edit.currentData() or "auto")
        if self._resource_yolo_labels_edit:
            value["labels"] = self._safe_json_loads(self._resource_yolo_labels_edit.toPlainText() or "[]", [])
        if self._resource_yolo_enabled_edit:
            value["enabled"] = bool(self._resource_yolo_enabled_edit.isChecked())
        self._resource_value_edit.blockSignals(True)
        self._resource_value_edit.setPlainText(json.dumps(value, ensure_ascii=False, indent=2))
        self._resource_value_edit.blockSignals(False)

    def _collect_yolo_reference(self, value: dict[str, Any]) -> None:
        if self._resource_yolo_model_resource_edit is not None:
            model_id = self._resource_yolo_model_resource_edit.currentData()
            if model_id or "model_resource_id" in value:
                value["model_resource_id"] = model_id or ""

    def _refresh_yolo_model_preflight(self) -> None:
        if not self._resource_yolo_status_label:
            return
        path_text = self._resource_path_edit.text().strip() if self._resource_path_edit else ""
        backend_id = str(self._resource_yolo_backend_edit.currentData() or "auto") if self._resource_yolo_backend_edit else "auto"
        device = str(self._resource_yolo_device_edit.currentData() or "auto") if self._resource_yolo_device_edit else "auto"
        result = inspect_yolo_model_resource(
            path_text,
            backend_id=backend_id,
            device=device,
            project_dir=self._project_base_dir(),
        )
        status = result.get("backend_status", {}) if isinstance(result.get("backend_status"), dict) else {}
        if result.get("ready"):
            headline = "✓ 模型资源预检通过"
        elif result.get("path_state") == "required":
            headline = "需要选择本地模型文件"
        elif result.get("path_state") == "missing":
            headline = "模型文件不存在"
        else:
            headline = "请检查所选的本地模型格式、推理后端与可用设备"
        lines = [
            headline,
            f"路径: {result.get('resolved_path') or '-'}",
            f"文件: {'存在' if result.get('exists') else '缺失'} | 大小: {int(result.get('size_bytes', 0) or 0)} bytes | 扩展名: {result.get('suffix') or '-'}",
            f"后端: {status.get('label') or result.get('backend_id')} | available={status.get('available')} | version={status.get('version') or '-'}",
            f"设备意图: {device} | 自动下载: False | 仅本地模型: True",
        ]
        detail = str(status.get("detail", "") or "")
        if detail:
            lines.append(f"说明: {detail}")
        warnings = list(result.get("warnings") or [])
        if warnings:
            lines.append("提醒: " + ", ".join(str(item) for item in warnings))
        self._resource_yolo_status_label.setText("\n".join(lines))

    def _add_yolo_model_fields(self, form: QFormLayout, value: dict[str, Any]) -> None:
        models = {
            item.value["model_resource_id"]: item
            for item in compatible_resources(self._resource_all_resources, "model_resource")
            if item.value.get("model_resource_id")
            and get_path(item.value, "artifact_descriptor.kind") == "yolo_local_artifact_v0_1"
        }
        model_combo = QComboBox()
        self._resource_yolo_model_resource_edit = model_combo
        model_combo.setObjectName("yoloModelResourcePicker")
        model_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        model_combo.setMinimumContentsLength(18)
        model_combo.addItem("仅使用本地权重路径", "")
        for model_id, model in models.items():
            digest = str(get_path(model.value, "artifact_descriptor.sha256", "") or "")
            label = f"{model.name or model.id} · {model_id} · {model.value.get('approval_status') or '—'} · {digest[:12] or '—'}"
            model_combo.addItem(label, model_id)
            model_combo.setItemData(model_combo.count() - 1, label, Qt.ToolTipRole)
        current_model_id = str(value.get("model_resource_id") or "")
        if current_model_id and current_model_id not in models:
            model_combo.addItem(f"当前引用 · {current_model_id}", current_model_id)
        model_combo.setCurrentIndex(model_combo.findData(current_model_id))
        form.addRow("蓝图模型资源", model_combo)

        self._resource_path_edit = QLineEdit(str(value.get("path", "")))
        self._resource_path_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._resource_path_edit.setMinimumWidth(120)
        browse = self._add_file_picker_row(
            form,
            "模型路径",
            self._resource_path_edit,
            dialog_title="选择本地 YOLO 模型",
            file_filter="YOLO Models (*.pt *.onnx *.engine *.torchscript *.tflite *.pb *.yaml *.yml);;All Files (*.*)",
        )

        self._resource_yolo_backend_edit = self._combo_with_values(["auto", "onnx_yolo", "ultralytics", "host"], str(value.get("backend_id", "auto") or "auto"))
        self._resource_yolo_backend_edit.setToolTip("自动模式下 .onnx 使用 ONNX Runtime（默认 CPU）。CUDA 和 DirectML 需要安装对应的运行时。")
        form.addRow("YOLO 后端", self._resource_yolo_backend_edit)

        self._resource_yolo_device_edit = self._combo_with_values(["auto", "cpu", "cuda", "dml"], str(value.get("device", "auto") or "auto"))
        form.addRow("推理设备", self._resource_yolo_device_edit)

        self._resource_yolo_labels_edit = QPlainTextEdit()
        self._resource_yolo_labels_edit.setMaximumHeight(90)
        self._resource_yolo_labels_edit.setPlainText(json.dumps(value.get("labels", []), ensure_ascii=False, indent=2))
        self._resource_yolo_labels_edit.setToolTip("按类别编号从 0 开始填写名称列表。ONNX 本地路径模型优先使用此表，留空时读取模型内的 names。要筛选目标，请在检测节点设置类别过滤。")
        form.addRow("类别表 labels", self._resource_yolo_labels_edit)

        self._resource_yolo_enabled_edit = QCheckBox("启用此模型资源")
        self._resource_yolo_enabled_edit.setChecked(bool(value.get("enabled", True)))
        form.addRow("启用", self._resource_yolo_enabled_edit)

        status_root = QWidget()
        status_layout = QVBoxLayout(status_root)
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.setSpacing(6)
        self._resource_yolo_status_label = QLabel()
        self._resource_yolo_status_label.setWordWrap(True)
        self._resource_yolo_status_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._resource_yolo_status_label.setStyleSheet(
            "QLabel { border: 1px solid #3b4252; border-radius: 6px; padding: 8px; background: #151922; }"
        )
        check_btn = QPushButton("重新检查模型与后端")
        check_btn.clicked.connect(self._refresh_yolo_model_preflight)
        status_layout.addWidget(self._resource_yolo_status_label)
        status_layout.addWidget(check_btn)
        form.addRow("资源预检", status_root)

        self._resource_path_edit.textChanged.connect(lambda *_: self._sync_yolo_model_to_value_json())
        self._resource_path_edit.textChanged.connect(lambda *_: self._refresh_yolo_model_preflight())
        self._resource_yolo_backend_edit.currentIndexChanged.connect(lambda *_: self._sync_yolo_model_to_value_json())
        self._resource_yolo_backend_edit.currentIndexChanged.connect(lambda *_: self._refresh_yolo_model_preflight())
        self._resource_yolo_device_edit.currentIndexChanged.connect(lambda *_: self._sync_yolo_model_to_value_json())
        self._resource_yolo_device_edit.currentIndexChanged.connect(lambda *_: self._refresh_yolo_model_preflight())
        self._resource_yolo_labels_edit.textChanged.connect(self._sync_yolo_model_to_value_json)
        self._resource_yolo_enabled_edit.toggled.connect(lambda *_: self._sync_yolo_model_to_value_json())

        def update_linked_path() -> None:
            model = models.get(model_combo.currentData())
            self._resource_path_edit.setReadOnly(model is not None)
            browse.setEnabled(model is None)
            if model is not None:
                self._resource_path_edit.setText(str(get_path(model.value, "artifact_descriptor.path", "") or ""))
            self._sync_yolo_model_to_value_json()

        model_combo.currentIndexChanged.connect(update_linked_path)
        update_linked_path()
        self._refresh_yolo_model_preflight()

    def _normalize_color_text(self, color: Any) -> str:
        text = str(color or "").strip()
        if not text:
            return "#FFFFFF"
        if "," in text and not text.startswith("#"):
            parts = [part.strip() for part in text.replace("rgb", "").replace("(", "").replace(")", "").split(",")]
            if len(parts) >= 3:
                try:
                    r, g, b = [max(0, min(255, int(float(part)))) for part in parts[:3]]
                    return f"#{r:02X}{g:02X}{b:02X}"
                except Exception:
                    pass
        candidate = text if text.startswith("#") else f"#{text}"
        qcolor = QColor(candidate)
        if qcolor.isValid():
            return qcolor.name().upper()
        return text

    def _color_item(self, color: Any) -> QTableWidgetItem:
        text = self._normalize_color_text(color)
        item = QTableWidgetItem(text)
        qcolor = QColor(text)
        if qcolor.isValid():
            item.setBackground(QBrush(qcolor))
            item.setToolTip(f"颜色预览：{text}")
        else:
            item.setToolTip(f"颜色格式可能无效：{text}")
        return item

    def _table_text(self, row: int, column: int) -> str:
        table = self._resource_color_points_table
        if table is None:
            return ""
        item = table.item(row, column)
        return item.text().strip() if item else ""

    def _number_or_text(self, text: str) -> Any:
        text = str(text or "").strip()
        if not text:
            return 0
        try:
            value = float(text)
            if value.is_integer():
                return int(value)
            return value
        except Exception:
            return text

    def _normalize_color_point(self, point: Any) -> dict[str, Any]:
        if isinstance(point, dict):
            known = {"enabled", "x", "y", "color", "tolerance", "tol", "note", "label", "name"}
            extra = {key: value for key, value in point.items() if key not in known}
            return {
                "enabled": bool(point.get("enabled", True)),
                "x": point.get("x", 0),
                "y": point.get("y", 0),
                "color": self._normalize_color_text(point.get("color", "#FFFFFF")),
                "tolerance": point.get("tolerance", point.get("tol", "")),
                "note": str(point.get("note", point.get("label", point.get("name", ""))) or ""),
                "extra": extra,
            }
        if isinstance(point, (list, tuple)):
            values = list(point)
            return {
                "enabled": True,
                "x": values[0] if len(values) > 0 else 0,
                "y": values[1] if len(values) > 1 else 0,
                "color": self._normalize_color_text(values[2] if len(values) > 2 else "#FFFFFF"),
                "tolerance": values[3] if len(values) > 3 else "",
                "note": "",
                "extra": {},
            }
        return {"enabled": True, "x": 0, "y": 0, "color": "#FFFFFF", "tolerance": "", "note": "", "extra": {}}

    def _set_color_points_table_rows(self, points: Any) -> None:
        table = self._resource_color_points_table
        if table is None:
            return
        if not isinstance(points, list):
            points = []
        table.blockSignals(True)
        table.setRowCount(0)
        for point in points:
            self._append_color_point_row(self._normalize_color_point(point), block_signals=False)
        table.blockSignals(False)
        self._update_color_points_meta()

    def _append_color_point_row(self, point: dict[str, Any] | None = None, block_signals: bool = True) -> None:
        table = self._resource_color_points_table
        if table is None:
            return
        point = point or {"enabled": True, "x": 0, "y": 0, "color": "#FFFFFF", "tolerance": "", "note": "", "extra": {}}
        if block_signals:
            table.blockSignals(True)
        row = table.rowCount()
        table.insertRow(row)

        enabled_item = QTableWidgetItem("")
        enabled_item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        enabled_item.setCheckState(Qt.Checked if bool(point.get("enabled", True)) else Qt.Unchecked)
        table.setItem(row, 0, enabled_item)
        table.setItem(row, 1, QTableWidgetItem(str(point.get("x", 0))))
        table.setItem(row, 2, QTableWidgetItem(str(point.get("y", 0))))
        table.setItem(row, 3, self._color_item(point.get("color", "#FFFFFF")))
        table.setItem(row, 4, QTableWidgetItem(str(point.get("tolerance", ""))))
        table.setItem(row, 5, QTableWidgetItem(str(point.get("note", ""))))
        table.setItem(row, 6, QTableWidgetItem(json.dumps(point.get("extra", {}) or {}, ensure_ascii=False)))
        if block_signals:
            table.blockSignals(False)
            self._sync_color_point_set_to_value_json()

    def _collect_color_points_from_table(self) -> list[dict[str, Any]]:
        table = self._resource_color_points_table
        if table is None:
            return []
        points: list[dict[str, Any]] = []
        for row in range(table.rowCount()):
            enabled_item = table.item(row, 0)
            enabled = enabled_item.checkState() == Qt.Checked if enabled_item else True
            color = self._normalize_color_text(self._table_text(row, 3))
            point: dict[str, Any] = {
                "enabled": enabled,
                "x": self._number_or_text(self._table_text(row, 1)),
                "y": self._number_or_text(self._table_text(row, 2)),
                "color": color,
            }
            tolerance_text = self._table_text(row, 4)
            if tolerance_text:
                point["tolerance"] = self._number_or_text(tolerance_text)
            note_text = self._table_text(row, 5)
            if note_text:
                point["note"] = note_text
            extra_item = table.item(row, 6)
            if extra_item:
                extra = self._safe_json_loads(extra_item.text(), {})
                if isinstance(extra, dict):
                    point.update(extra)
            points.append(point)
        return points

    def _update_color_points_meta(self) -> None:
        table = self._resource_color_points_table
        if not table or not self._resource_color_points_meta_label:
            return
        total = table.rowCount()
        enabled = 0
        for row in range(total):
            item = table.item(row, 0)
            if item is None or item.checkState() == Qt.Checked:
                enabled += 1
        self._resource_color_points_meta_label.setText(f"点数量：{total}  /  启用：{enabled}")

    def _sync_color_point_set_to_value_json(self) -> None:
        self._update_color_points_meta()
        if not self._resource_value_edit:
            return
        value = self._safe_json_loads(self._resource_value_edit.toPlainText() or "{}", {})
        if not isinstance(value, dict):
            value = {"value": value}
        if self._resource_coordinate_space_edit:
            value["coordinate_space"] = str(self._resource_coordinate_space_edit.currentData())
        if self._resource_tolerance_edit:
            text = self._resource_tolerance_edit.text()
            try:
                value["tolerance"] = float(text)
            except ValueError:
                value["tolerance"] = text
        value["points"] = self._collect_color_points_from_table()
        self._resource_value_edit.blockSignals(True)
        self._resource_value_edit.setPlainText(json.dumps(value, ensure_ascii=False, indent=2))
        self._resource_value_edit.blockSignals(False)

    def _on_color_points_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() == 3 and self._resource_color_points_table:
            row = item.row()
            self._resource_color_points_table.blockSignals(True)
            self._resource_color_points_table.setItem(row, 3, self._color_item(item.text()))
            self._resource_color_points_table.blockSignals(False)
        self._sync_color_point_set_to_value_json()

    def _add_color_point(self) -> None:
        default_tolerance = self._resource_tolerance_edit.text() if self._resource_tolerance_edit else ""
        self._append_color_point_row({
            "enabled": True,
            "x": 0,
            "y": 0,
            "color": "#FFFFFF",
            "tolerance": default_tolerance,
            "note": "",
            "extra": {},
        })

    def _delete_selected_color_points(self) -> None:
        table = self._resource_color_points_table
        if table is None:
            return
        rows = sorted({index.row() for index in table.selectedIndexes()}, reverse=True)
        if not rows and table.currentRow() >= 0:
            rows = [table.currentRow()]
        table.blockSignals(True)
        for row in rows:
            table.removeRow(row)
        table.blockSignals(False)
        self._sync_color_point_set_to_value_json()

    def _copy_selected_color_points(self) -> None:
        table = self._resource_color_points_table
        if table is None:
            return
        rows = sorted({index.row() for index in table.selectedIndexes()})
        if not rows and table.currentRow() >= 0:
            rows = [table.currentRow()]
        existing = self._collect_color_points_from_table()
        for row in rows:
            if 0 <= row < len(existing):
                self._append_color_point_row(self._normalize_color_point(existing[row]))

    def _refresh_color_point_previews(self) -> None:
        table = self._resource_color_points_table
        if table is None:
            return
        table.blockSignals(True)
        for row in range(table.rowCount()):
            table.setItem(row, 3, self._color_item(self._table_text(row, 3)))
        table.blockSignals(False)
        self._sync_color_point_set_to_value_json()

    def _set_resource_helper_status(self, text: str) -> None:
        if self._resource_helper_status_label is not None:
            self._resource_helper_status_label.setText(text)

    def _current_qt_screen(self):
        try:
            if self.window() is not None and self.window().windowHandle() is not None:
                screen = self.window().windowHandle().screen()
                if screen is not None:
                    return screen
        except Exception:
            pass
        app = QApplication.instance()
        return app.primaryScreen() if app is not None else None

    def _grab_screen_pixmap(self):
        screen = self._current_qt_screen()
        if screen is None:
            self._set_resource_helper_status("无法访问当前屏幕，辅助工具不可用。")
            return None, None
        try:
            pixmap = screen.grabWindow(0)
        except Exception as exc:
            self._set_resource_helper_status(f"截图失败：{exc}")
            return None, screen.geometry()
        if pixmap.isNull():
            self._set_resource_helper_status("截图为空，可能被系统/窗口权限限制。")
            return None, screen.geometry()
        return pixmap, screen.geometry()

    def _add_screen_color_point(self) -> None:
        pixmap, geometry = self._grab_screen_pixmap()
        if pixmap is None or geometry is None:
            return
        picker = ScreenPointPicker(self)
        if picker.exec() != QDialog.Accepted or picker.selected_point is None:
            self._set_resource_helper_status("取点已取消。")
            return
        point = picker.selected_point
        local_x = int(point.x() - geometry.x())
        local_y = int(point.y() - geometry.y())
        color_text = "#FFFFFF"
        if 0 <= local_x < pixmap.width() and 0 <= local_y < pixmap.height():
            image = pixmap.toImage()
            color_text = image.pixelColor(local_x, local_y).name().upper()
        else:
            self._set_resource_helper_status("取点坐标不在当前屏幕截图内，颜色使用默认白色。")
        default_tolerance = self._resource_tolerance_edit.text() if self._resource_tolerance_edit else ""
        self._append_color_point_row({
            "enabled": True,
            "x": int(point.x()),
            "y": int(point.y()),
            "color": color_text,
            "tolerance": default_tolerance,
            "note": "screen_pick",
            "extra": {},
        })
        space = str(self._resource_coordinate_space_edit.currentData()) if self._resource_coordinate_space_edit else "screen"
        self._set_resource_helper_status(
            f"已追加屏幕取点：x={int(point.x())}, y={int(point.y())}, color={color_text}。当前资源坐标空间：{space}。"
        )

    def _add_color_point_set_fields(self, form: QFormLayout, value: dict[str, Any]) -> None:
        self._resource_coordinate_space_edit = self._combo_with_values(
            ["screen", "window", "capture"], str(value.get("coordinate_space", "screen"))
        )
        self._resource_coordinate_space_edit.currentIndexChanged.connect(lambda *_: self._sync_color_point_set_to_value_json())
        form.addRow("坐标空间", self._resource_coordinate_space_edit)

        self._resource_tolerance_edit = QLineEdit(str(value.get("tolerance", 12)))
        self._resource_tolerance_edit.textChanged.connect(lambda *_: self._sync_color_point_set_to_value_json())
        form.addRow("默认容差", self._resource_tolerance_edit)

        table_root = QWidget()
        table_layout = QVBoxLayout(table_root)
        table_layout.setContentsMargins(0, 0, 0, 0)
        table_layout.setSpacing(6)

        self._resource_color_points_meta_label = QLabel("点数量：0  /  启用：0")
        table_layout.addWidget(self._resource_color_points_meta_label)

        self._resource_color_points_table = QTableWidget(0, 7)
        self._resource_color_points_table.setHorizontalHeaderLabels(["启用", "x", "y", "颜色", "容差", "备注", "额外JSON"])
        self._resource_color_points_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._resource_color_points_table.setAlternatingRowColors(True)
        self._resource_color_points_table.setMinimumHeight(180)
        self._resource_color_points_table.setColumnHidden(6, True)
        self._resource_color_points_table.horizontalHeader().setStretchLastSection(True)
        self._resource_color_points_table.itemChanged.connect(self._on_color_points_item_changed)
        table_layout.addWidget(self._resource_color_points_table)

        button_row = QWidget()
        button_layout = QHBoxLayout(button_row)
        button_layout.setContentsMargins(0, 0, 0, 0)
        button_layout.setSpacing(6)
        add_btn = QPushButton("新增点")
        add_btn.clicked.connect(self._add_color_point)
        copy_btn = QPushButton("复制选中")
        copy_btn.clicked.connect(self._copy_selected_color_points)
        delete_btn = QPushButton("删除选中")
        delete_btn.clicked.connect(self._delete_selected_color_points)
        refresh_btn = QPushButton("刷新颜色预览")
        refresh_btn.clicked.connect(self._refresh_color_point_previews)
        pick_btn = QPushButton("屏幕取点追加")
        pick_btn.setToolTip("打开半透明取点层，左键点击屏幕位置后追加 x/y/color。当前为屏幕坐标。")
        pick_btn.clicked.connect(self._add_screen_color_point)
        for button in (add_btn, copy_btn, delete_btn, refresh_btn, pick_btn):
            button_layout.addWidget(button)
        button_layout.addStretch(1)
        table_layout.addWidget(button_row)

        test_root = QWidget()
        test_layout = QVBoxLayout(test_root)
        test_layout.setContentsMargins(0, 0, 0, 0)
        test_layout.setSpacing(6)

        source_row = QWidget()
        source_layout = QHBoxLayout(source_row)
        source_layout.setContentsMargins(0, 0, 0, 0)
        source_layout.setSpacing(6)
        self._resource_color_match_source_edit = self._make_color_match_source_combo()
        self._resource_color_match_source_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._resource_color_match_mode_edit = QComboBox()
        for label, data in [("全部命中", "all"), ("任一点命中", "any"), ("按比例命中", "ratio")]:
            self._resource_color_match_mode_edit.addItem(label, data)
        self._resource_color_match_ratio_edit = QLineEdit("1.0")
        self._resource_color_match_ratio_edit.setMaximumWidth(70)
        self._resource_color_match_ratio_edit.setToolTip("匹配模式为“按比例命中”时使用，范围通常为 0~1。")
        source_layout.addWidget(self._resource_color_match_source_edit, 1)
        source_layout.addWidget(self._resource_color_match_mode_edit)
        source_layout.addWidget(QLabel("比例"))
        source_layout.addWidget(self._resource_color_match_ratio_edit)
        test_layout.addWidget(source_row)

        test_button_row = QWidget()
        test_button_layout = QHBoxLayout(test_button_row)
        test_button_layout.setContentsMargins(0, 0, 0, 0)
        test_btn = QPushButton("测试颜色点集")
        test_btn.setToolTip("按当前截图源抓图，然后采样当前 color_point_set 的启用点并显示命中/失败。")
        test_btn.clicked.connect(self._request_color_point_set_match)
        test_button_layout.addWidget(test_btn)
        test_button_layout.addStretch(1)
        test_layout.addWidget(test_button_row)

        test_hint = QLabel("先调好 capture_source，再在这里测试颜色点集。结果会进入 Debug Dock，并在截图浮窗中标出采样点。")
        test_hint.setWordWrap(True)
        test_hint.setTextInteractionFlags(Qt.TextSelectableByMouse)
        test_layout.addWidget(test_hint)
        table_layout.addWidget(test_root)

        self._resource_helper_status_label = QLabel("辅助工具：屏幕取点会按屏幕坐标写入。")
        self._resource_helper_status_label.setWordWrap(True)
        self._resource_helper_status_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        table_layout.addWidget(self._resource_helper_status_label)

        self._set_color_points_table_rows(value.get("points", []))
        form.addRow("颜色点表格", table_root)

    def _parse_resource_number(self, edit: QLineEdit | None, default: float = 0.0) -> Any:
        if edit is None:
            return default
        text = edit.text().strip()
        if not text:
            return default
        try:
            value = float(text)
            if value.is_integer():
                return int(value)
            return value
        except Exception:
            return text

    def _resource_region_dict_from_edits(self) -> dict[str, Any]:
        return {
            "x": self._parse_resource_number(self._resource_x_edit, 0),
            "y": self._parse_resource_number(self._resource_y_edit, 0),
            "w": self._parse_resource_number(self._resource_w_edit, 0),
            "h": self._parse_resource_number(self._resource_h_edit, 0),
        }

    def _set_resource_region_edits(self, region: dict[str, Any] | None) -> None:
        region = region if isinstance(region, dict) else {}
        for key, edit in [
            ("x", self._resource_x_edit),
            ("y", self._resource_y_edit),
            ("w", self._resource_w_edit),
            ("h", self._resource_h_edit),
        ]:
            if edit is not None:
                edit.setText(str(region.get(key, 0)))

    def _set_combo_current_data(self, combo: QComboBox | None, value: str) -> None:
        if combo is None:
            return
        index = combo.findData(value)
        if index < 0:
            index = combo.findText(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _request_capture_source_frozen_region_pick(self) -> None:
        if not self._edit_resource_id:
            return
        self._sync_capture_source_to_value_json()
        resource_id, resource_type, name, note, value = self._resource_current_common()
        value = self._collect_typed_resource_value("capture_source", value)
        payload = {
            "id": resource_id or self._edit_resource_id,
            "resource_type": resource_type,
            "name": name,
            "note": note,
            "value": value,
        }
        self.capture_source_frozen_region_pick_requested.emit(self._edit_resource_id, payload)

    def _region_space_for_frozen_capture_result(self, result: object) -> str:
        backend = str(getattr(result, "final_backend", "") or getattr(result, "backend", "") or "")
        coordinate_space = str(getattr(result, "coordinate_space", "") or "")
        client_rect = getattr(result, "client_rect", None)
        if backend.startswith("bound_") or coordinate_space == "window_client" or client_rect is not None:
            return "window"
        if backend.startswith("screen_") or backend in {"screen", "screen_qt", "screen_mss"} or coordinate_space == "screen":
            return "screen"
        return "capture"

    def apply_capture_source_frozen_region_result(self, result: object) -> bool:
        pixmap = getattr(result, "pixmap", None)
        if pixmap is None or pixmap.isNull():
            self._set_resource_helper_status("截图取景框选失败：没有可用截图。")
            return False
        backend = str(getattr(result, "backend", "") or "-")
        final_backend = str(getattr(result, "final_backend", "") or backend)
        width = int(getattr(result, "width", pixmap.width()) or pixmap.width())
        height = int(getattr(result, "height", pixmap.height()) or pixmap.height())
        meta = "\n".join([
            f"截图源：{backend}",
            f"最终后端：{final_backend}",
            f"截图尺寸：{width} x {height}",
            "提示：这里框选的是冻结截图画面，不依赖当前前台桌面是否遮挡目标窗口。",
        ])
        dialog = FrozenCaptureRegionPickerDialog(
            pixmap,
            f"截图取景框选 - {final_backend} {width}x{height}",
            meta,
            self,
        )
        if dialog.exec() != QDialog.Accepted or dialog.selected_rect is None:
            self._set_resource_helper_status("截图取景框选已取消。")
            return False
        rect = dialog.selected_rect
        space = self._region_space_for_frozen_capture_result(result)
        if self._resource_capture_region_enabled_edit is not None:
            self._resource_capture_region_enabled_edit.setChecked(True)
        self._set_resource_region_edits({"x": rect.x(), "y": rect.y(), "w": rect.width(), "h": rect.height()})
        self._set_combo_current_data(self._resource_region_space_edit, space)
        self._sync_capture_source_to_value_json()
        if space == "window":
            label = "窗口客户区区域"
        elif space == "screen":
            label = "屏幕区域"
        else:
            label = "截图结果内区域"
        self._set_resource_helper_status(
            f"已从冻结截图写入{label}：x={rect.x()}, y={rect.y()}, w={rect.width()}, h={rect.height()}。"
        )
        return True

    def apply_region_frozen_region_result(self, result: object) -> bool:
        """Write a Region from one frozen authoring frame without changing its chosen space."""

        pixmap = getattr(result, "pixmap", None)
        if pixmap is None or pixmap.isNull():
            self._set_resource_helper_status("从截图框选区域失败：没有可用截图。")
            return False

        target_space = str(
            self._resource_coordinate_space_edit.currentData()
            if self._resource_coordinate_space_edit is not None
            else "screen"
        )
        backend = str(getattr(result, "backend", "") or "-")
        final_backend = str(getattr(result, "final_backend", "") or backend)
        result_space = str(getattr(result, "coordinate_space", "") or "")
        client_rect = getattr(result, "client_rect", None)
        width = int(getattr(result, "width", pixmap.width()) or pixmap.width())
        height = int(getattr(result, "height", pixmap.height()) or pixmap.height())

        meta = "\n".join([
            f"截图源：{backend}",
            f"最终后端：{final_backend}",
            f"截图尺寸：{width} x {height}",
            f"Region 坐标空间：{target_space}",
            "这里只改变 Region 几何；截图来源是作者化上下文，不会写入 Region 资源。",
        ])
        dialog = FrozenCaptureRegionPickerDialog(
            pixmap,
            f"Region 截图框选 - {final_backend} {width}x{height}",
            meta,
            self,
        )
        if dialog.exec() != QDialog.Accepted or dialog.selected_rect is None:
            self._set_resource_helper_status("从截图框选区域已取消。")
            return False

        rect = dialog.selected_rect
        x = int(rect.x())
        y = int(rect.y())
        w = int(rect.width())
        h = int(rect.height())
        bound_like = (
            final_backend.startswith("bound_")
            or backend.startswith("bound_")
            or result_space == "window_client"
            or client_rect is not None
        )

        if target_space == "window":
            if not bound_like:
                self._set_resource_helper_status(
                    "当前 Region 是 window 坐标，但冻结截图不是绑定窗口客户区。请使用 auto / bound_* 截图上下文。"
                )
                return False
            # A full bound-client frozen frame is already window-client local.
        elif target_space == "screen":
            if bound_like:
                if client_rect is None:
                    self._set_resource_helper_status(
                        "绑定窗口截图缺少 client_rect，无法可靠转换成 screen 坐标。"
                    )
                    return False
                x += int(getattr(client_rect, "left", 0) or 0)
                y += int(getattr(client_rect, "top", 0) or 0)
            elif result_space == "screen":
                result_region = getattr(result, "region", None)
                if (
                    isinstance(result_region, (tuple, list))
                    and len(result_region) >= 4
                    and int(result_region[2] or 0) == width
                    and int(result_region[3] or 0) == height
                ):
                    x += int(result_region[0] or 0)
                    y += int(result_region[1] or 0)
            else:
                self._set_resource_helper_status(
                    f"冻结截图坐标空间 {result_space or '-'} 无法可靠转换成 screen。"
                )
                return False
        elif target_space == "capture":
            # Frozen-frame local coordinates are exactly capture-local geometry.
            pass
        else:
            self._set_resource_helper_status(f"不支持的 Region 坐标空间：{target_space}")
            return False

        self._set_resource_region_edits({"x": x, "y": y, "w": w, "h": h})
        self._sync_region_resource_to_value_json()
        self._set_resource_helper_status(
            f"已从冻结截图写入 {target_space} Region：x={x}, y={y}, w={w}, h={h}；坐标空间保持不变。"
        )
        return True

    def _resource_region_meta_text(self, region: dict[str, Any], space: str) -> str:
        x = region.get("x", 0)
        y = region.get("y", 0)
        w = region.get("w", 0)
        h = region.get("h", 0)
        try:
            right = float(x) + float(w)
            bottom = float(y) + float(h)
            area = max(0.0, float(w)) * max(0.0, float(h))
            valid = float(w) > 0 and float(h) > 0
            if right.is_integer():
                right = int(right)
            if bottom.is_integer():
                bottom = int(bottom)
            if area.is_integer():
                area = int(area)
            return f"空间：{space}  /  右下：({right}, {bottom})  /  面积：{area}  /  状态：{'有效' if valid else '未设置或无效'}"
        except Exception:
            return f"空间：{space}  /  状态：坐标含非数字，运行前需由后端解释"

    def _update_region_meta(self) -> None:
        if not self._resource_region_meta_label:
            return
        space = str(self._resource_coordinate_space_edit.currentData()) if self._resource_coordinate_space_edit else "screen"
        self._resource_region_meta_label.setText(self._resource_region_meta_text(self._resource_region_dict_from_edits(), space))

    def _update_capture_meta(self) -> None:
        if not self._resource_capture_meta_label:
            return
        source_type = str(self._resource_source_type_edit.currentData()) if self._resource_source_type_edit else "screen"
        region_space = str(self._resource_region_space_edit.currentData()) if self._resource_region_space_edit else "auto"
        region_enabled = bool(self._resource_capture_region_enabled_edit.isChecked()) if self._resource_capture_region_enabled_edit else False
        if region_enabled:
            region_text = self._resource_region_meta_text(self._resource_region_dict_from_edits(), region_space)
        else:
            region_text = "裁剪区域：未启用，使用完整截图"
        self._resource_capture_meta_label.setText(f"截图源：{source_type}\n区域解释：{self._capture_region_space_hint(source_type, region_space)}\n{region_text}")

    def _capture_region_space_hint(self, source_type: str, region_space: str) -> str:
        source_type = (source_type or "auto").strip()
        region_space = (region_space or "auto").strip()
        if region_space == "auto":
            if source_type.startswith("bound"):
                return "auto -> 窗口客户区坐标"
            if source_type in {"screen", "screen_qt", "screen_mss"}:
                return "auto -> 屏幕坐标"
            if source_type in {"auto", "auto_fast"}:
                return "auto -> 已绑定窗口时按窗口客户区；未绑定窗口时按屏幕"
            return "auto -> 由运行时截图后端解释"
        if region_space == "window":
            return "窗口客户区坐标"
        if region_space == "screen":
            return "屏幕坐标；bound 截图会转换到窗口客户区后裁剪"
        if region_space == "capture":
            return "截图结果内坐标"
        return f"未知坐标空间 {region_space!r}，运行时会尽量按截图结果坐标处理"

    def _sync_region_resource_to_value_json(self) -> None:
        self._update_region_meta()
        if not self._resource_value_edit:
            return
        value = self._safe_json_loads(self._resource_value_edit.toPlainText() or "{}", {})
        if not isinstance(value, dict):
            value = {"value": value}
        value.update(self._resource_region_dict_from_edits())
        if self._resource_coordinate_space_edit:
            value["coordinate_space"] = str(self._resource_coordinate_space_edit.currentData())
        self._resource_value_edit.blockSignals(True)
        self._resource_value_edit.setPlainText(json.dumps(value, ensure_ascii=False, indent=2))
        self._resource_value_edit.blockSignals(False)

    def _sync_capture_source_to_value_json(self) -> None:
        self._update_capture_meta()
        if self._resource_value_edit is None:
            return
        try:
            raw_value_text = self._resource_value_edit.toPlainText() or "{}"
        except RuntimeError:
            # The Details form is being rebuilt and the old QPlainTextEdit wrapper
            # may still exist after Qt has already deleted the C++ object.
            # Ignore transient syncs until the new editor is created.
            self._resource_value_edit = None
            return
        value = self._safe_json_loads(raw_value_text, {})
        if not isinstance(value, dict):
            value = {"value": value}
        if self._resource_source_type_edit:
            value["source_type"] = str(self._resource_source_type_edit.currentData())
        if self._resource_region_space_edit:
            value["region_space"] = str(self._resource_region_space_edit.currentData())
        region_enabled = bool(self._resource_capture_region_enabled_edit.isChecked()) if self._resource_capture_region_enabled_edit else False
        value["region"] = self._resource_region_dict_from_edits() if region_enabled else None
        self._resource_value_edit.blockSignals(True)
        self._resource_value_edit.setPlainText(json.dumps(value, ensure_ascii=False, indent=2))
        self._resource_value_edit.blockSignals(False)

    def _set_capture_region_enabled(self, enabled: bool) -> None:
        for edit in (self._resource_x_edit, self._resource_y_edit, self._resource_w_edit, self._resource_h_edit):
            if edit is not None:
                edit.setEnabled(enabled)
        self._sync_capture_source_to_value_json()

    def _sync_current_region_editor(self, capture_mode: bool) -> None:
        if capture_mode:
            self._sync_capture_source_to_value_json()
        else:
            self._sync_region_resource_to_value_json()

    def _set_common_region_preset(self, w: int, h: int, capture_mode: bool = False) -> None:
        self._set_resource_region_edits({"x": 0, "y": 0, "w": w, "h": h})
        if capture_mode and self._resource_capture_region_enabled_edit is not None:
            self._resource_capture_region_enabled_edit.setChecked(w > 0 and h > 0)
        self._sync_current_region_editor(capture_mode)

    def _clear_region_edits(self, capture_mode: bool = False) -> None:
        self._set_resource_region_edits({"x": 0, "y": 0, "w": 0, "h": 0})
        self._sync_current_region_editor(capture_mode)

    def _normalize_region_edits_to_int(self, capture_mode: bool = False) -> None:
        region = self._resource_region_dict_from_edits()
        normalized: dict[str, Any] = {}
        for key, value in region.items():
            try:
                normalized[key] = int(round(float(value)))
            except Exception:
                normalized[key] = value
        self._set_resource_region_edits(normalized)
        self._sync_current_region_editor(capture_mode)

    def _set_combo_data_if_exists(self, combo: QComboBox | None, value: str) -> None:
        if combo is None:
            return
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _pick_screen_region(self, capture_mode: bool = False) -> None:
        picker = ScreenRegionPicker(self)
        if picker.exec() != QDialog.Accepted or picker.selected_rect is None:
            self._set_resource_helper_status("框选已取消。")
            return
        rect = picker.selected_rect
        self._set_resource_region_edits({"x": rect.x(), "y": rect.y(), "w": rect.width(), "h": rect.height()})
        if capture_mode:
            if self._resource_capture_region_enabled_edit is not None:
                self._resource_capture_region_enabled_edit.setChecked(True)
            self._set_combo_data_if_exists(self._resource_region_space_edit, "screen")
        else:
            self._set_combo_data_if_exists(self._resource_coordinate_space_edit, "screen")
        self._sync_current_region_editor(capture_mode)
        self._set_resource_helper_status(
            f"已写入屏幕框选区域：x={rect.x()}, y={rect.y()}, w={rect.width()}, h={rect.height()}。"
        )

    def _preview_screen_region(self, capture_mode: bool = False) -> None:
        pixmap, geometry = self._grab_screen_pixmap()
        if pixmap is None or geometry is None:
            return
        region = self._resource_region_dict_from_edits()
        title = "屏幕截图预览"
        meta = "当前预览使用 Qt 屏幕截图；bound_* 等截图源仍需后续 CaptureService 接入。"
        try:
            x = int(round(float(region.get("x", 0))))
            y = int(round(float(region.get("y", 0))))
            w = int(round(float(region.get("w", 0))))
            h = int(round(float(region.get("h", 0))))
        except Exception:
            self._set_resource_helper_status("区域坐标含非数字，无法预览。")
            return
        if w > 0 and h > 0:
            local_rect = QRect(x - geometry.x(), y - geometry.y(), w, h).intersected(QRect(0, 0, pixmap.width(), pixmap.height()))
            if local_rect.isEmpty():
                self._set_resource_helper_status("当前区域不在屏幕截图范围内，无法预览裁剪。")
                return
            preview_pixmap = pixmap.copy(local_rect)
            title = "当前区域预览"
            meta = f"区域：x={x}, y={y}, w={w}, h={h}\n" + meta
        else:
            preview_pixmap = pixmap
            meta = "区域未设置或无效，显示完整屏幕截图。\n" + meta

        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        layout = QVBoxLayout(dialog)
        label = QLabel()
        label.setAlignment(Qt.AlignCenter)
        label.setMinimumSize(480, 280)
        scaled = preview_pixmap.scaled(760, 480, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        label.setPixmap(scaled)
        layout.addWidget(label)
        meta_label = QLabel(meta)
        meta_label.setWordWrap(True)
        meta_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(meta_label)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(dialog.accept)
        layout.addWidget(close_btn, 0, Qt.AlignRight)
        dialog.resize(820, 620)
        dialog.exec()
        self._set_resource_helper_status("已打开截图预览。")

    def _add_region_editor_widget(self, form: QFormLayout, label: str, value: dict[str, Any], *, capture_mode: bool) -> None:
        region_root = QWidget()
        region_layout = QVBoxLayout(region_root)
        region_layout.setContentsMargins(0, 0, 0, 0)
        region_layout.setSpacing(6)

        grid_root = QWidget()
        grid = QGridLayout(grid_root)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)

        region = value if isinstance(value, dict) else {}
        self._resource_x_edit = QLineEdit(str(region.get("x", 0)))
        self._resource_y_edit = QLineEdit(str(region.get("y", 0)))
        self._resource_w_edit = QLineEdit(str(region.get("w", 0)))
        self._resource_h_edit = QLineEdit(str(region.get("h", 0)))
        for edit in (self._resource_x_edit, self._resource_y_edit, self._resource_w_edit, self._resource_h_edit):
            edit.setPlaceholderText("0")
            edit.textChanged.connect(lambda *_: self._sync_capture_source_to_value_json() if capture_mode else self._sync_region_resource_to_value_json())

        grid.addWidget(QLabel("x"), 0, 0)
        grid.addWidget(self._resource_x_edit, 0, 1)
        grid.addWidget(QLabel("y"), 0, 2)
        grid.addWidget(self._resource_y_edit, 0, 3)
        grid.addWidget(QLabel("w"), 1, 0)
        grid.addWidget(self._resource_w_edit, 1, 1)
        grid.addWidget(QLabel("h"), 1, 2)
        grid.addWidget(self._resource_h_edit, 1, 3)
        region_layout.addWidget(grid_root)

        if capture_mode:
            self._resource_capture_meta_label = QLabel("截图源：-")
            self._resource_capture_meta_label.setWordWrap(True)
            self._resource_capture_meta_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            region_layout.addWidget(self._resource_capture_meta_label)
        else:
            self._resource_region_meta_label = QLabel("区域：-")
            self._resource_region_meta_label.setWordWrap(True)
            self._resource_region_meta_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            region_layout.addWidget(self._resource_region_meta_label)

        button_row = QWidget()
        button_layout = QHBoxLayout(button_row)
        button_layout.setContentsMargins(0, 0, 0, 0)
        button_layout.setSpacing(6)
        clear_btn = QPushButton("清零")
        clear_btn.clicked.connect(lambda _checked=False, cap=capture_mode: self._clear_region_edits(cap))
        int_btn = QPushButton("取整")
        int_btn.clicked.connect(lambda _checked=False, cap=capture_mode: self._normalize_region_edits_to_int(cap))
        preset_720_btn = QPushButton("1280x720")
        preset_720_btn.clicked.connect(lambda _checked=False, cap=capture_mode: self._set_common_region_preset(1280, 720, cap))
        preset_1080_btn = QPushButton("1920x1080")
        preset_1080_btn.clicked.connect(lambda _checked=False, cap=capture_mode: self._set_common_region_preset(1920, 1080, cap))
        for button in (clear_btn, int_btn, preset_720_btn, preset_1080_btn):
            button_layout.addWidget(button)
        button_layout.addStretch(1)
        region_layout.addWidget(button_row)

        helper_row = QWidget()
        helper_layout = QHBoxLayout(helper_row)
        helper_layout.setContentsMargins(0, 0, 0, 0)
        helper_layout.setSpacing(6)
        if capture_mode:
            pick_region_btn = QPushButton("屏幕框选（前台）")
            pick_region_btn.setToolTip(
                "显式从当前真实桌面按 screen 坐标框选；后台窗口建议使用右侧“截图取景框选”。"
            )
        else:
            pick_region_btn = QPushButton("全屏幕框选")
            pick_region_btn.setToolTip(
                "显式从全局桌面按 screen 坐标框选，并把该 Region 的坐标空间切换为 screen。"
                "window / capture 坐标请使用下方“从截图框选区域”。"
            )
        pick_region_btn.clicked.connect(lambda _checked=False, cap=capture_mode: self._pick_screen_region(cap))
        helper_layout.addWidget(pick_region_btn)
        if capture_mode:
            frozen_pick_btn = QPushButton("截图取景框选")
            frozen_pick_btn.setToolTip("先用当前 capture_source 冻结一张截图，再在截图画面上框选；适合后台窗口/PrintWindow/绑定窗口。")
            frozen_pick_btn.clicked.connect(self._request_capture_source_frozen_region_pick)
            helper_layout.addWidget(frozen_pick_btn)
        helper_layout.addStretch(1)
        region_layout.addWidget(helper_row)

        helper_text = (
            "辅助工具：屏幕框选（前台）用于当前桌面/全屏；后台/绑定窗口请用截图取景框选；测试截图源输出会应用当前裁剪区域。"
            if capture_mode
            else "辅助工具：全屏幕框选只用于 screen 坐标；window / capture 请使用下方“从截图框选区域”，它会沿当前截图上下文冻结画面。"
        )
        self._resource_helper_status_label = QLabel(helper_text)
        self._resource_helper_status_label.setWordWrap(True)
        self._resource_helper_status_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        region_layout.addWidget(self._resource_helper_status_label)
        form.addRow(label, region_root)

    def _request_region_frozen_region_pick(self) -> None:
        if not self._edit_resource_id:
            return
        self._sync_region_resource_to_value_json()
        resource_id, resource_type, name, note, value = self._resource_current_common()
        value = self._collect_typed_resource_value("region", value)
        payload = {
            "id": resource_id or self._edit_resource_id,
            "resource_type": resource_type,
            "name": name,
            "note": note,
            "value": value,
            "preview_source": str(self._resource_region_preview_source_edit.currentData()) if self._resource_region_preview_source_edit else "auto",
        }
        self.region_frozen_region_pick_requested.emit(self._edit_resource_id, payload)

    def _request_region_preview(self) -> None:
        if not self._edit_resource_id:
            return
        self._sync_region_resource_to_value_json()
        resource_id, resource_type, name, note, value = self._resource_current_common()
        value = self._collect_typed_resource_value("region", value)
        payload = {
            "id": resource_id or self._edit_resource_id,
            "resource_type": resource_type,
            "name": name,
            "note": note,
            "value": value,
            "preview_source": str(self._resource_region_preview_source_edit.currentData()) if self._resource_region_preview_source_edit else "auto",
        }
        self.region_preview_requested.emit(self._edit_resource_id, payload)

    def _add_capture_source_fields(self, form: QFormLayout, value: dict[str, Any]) -> None:
        self._resource_source_type_edit = self._combo_with_values(
            self._capture_source_choices(include_node=True),
            str(value.get("source_type", "auto")),
        )
        self._resource_source_type_edit.setToolTip(
            "auto=通用自动：有绑定窗口走 bound_auto，否则走屏幕截图；"
            "auto_fast=通用快速自动：有绑定窗口走 bound_auto_fast，否则优先 screen_mss；"
            "bound_auto=绑定窗口质量优先；bound_auto_fast=绑定窗口速度优先；"
            "bound_printwindow=窗口内容截图；bound_mss/bound_client_crop=屏幕可见区域截图；"
            "screen_mss/screen_qt/screen=全屏；node=运行时节点输出截图。"
        )
        self._resource_source_type_edit.currentIndexChanged.connect(lambda *_: self._sync_capture_source_to_value_json())
        form.addRow("截图源类型", self._resource_source_type_edit)

        self._resource_region_space_edit = self._combo_with_values(
            ["auto", "window", "screen", "capture"], str(value.get("region_space", "auto"))
        )
        self._resource_region_space_edit.setToolTip("auto=根据最终后端自动解释：bound 按窗口客户区，screen 按屏幕；window=窗口客户区；screen=屏幕坐标；capture=截图内坐标。")
        self._resource_region_space_edit.currentIndexChanged.connect(lambda *_: self._sync_capture_source_to_value_json())
        form.addRow("区域坐标空间", self._resource_region_space_edit)

        raw_region = value.get("region", None)
        region_enabled = isinstance(raw_region, dict)
        self._resource_capture_region_enabled_edit = QCheckBox("启用裁剪区域")
        self._resource_capture_region_enabled_edit.setChecked(region_enabled)
        self._resource_capture_region_enabled_edit.toggled.connect(self._set_capture_region_enabled)
        form.addRow("裁剪", self._resource_capture_region_enabled_edit)

        self._add_region_editor_widget(form, "裁剪区域", raw_region if isinstance(raw_region, dict) else {}, capture_mode=True)

        test_row = QWidget()
        test_layout = QHBoxLayout(test_row)
        test_layout.setContentsMargins(0, 0, 0, 0)
        test_btn = QPushButton("测试截图源输出")
        test_btn.setToolTip("使用当前 capture_source 表单内容调用 CaptureService；如果启用裁剪区域，会显示最终输出结果。")
        test_btn.clicked.connect(self._request_capture_source_test)
        test_layout.addWidget(test_btn)
        test_layout.addStretch(1)
        form.addRow("截图测试", test_row)

        self._set_capture_region_enabled(region_enabled)
        self._update_capture_meta()

    def _request_capture_source_test(self) -> None:
        if not self._edit_resource_id:
            return
        self._sync_capture_source_to_value_json()
        resource_id, resource_type, name, note, value = self._resource_current_common()
        value = self._collect_typed_resource_value("capture_source", value)
        payload = {
            "id": resource_id or self._edit_resource_id,
            "resource_type": resource_type,
            "name": name,
            "note": note,
            "value": value,
        }
        self.capture_source_test_requested.emit(self._edit_resource_id, payload)

    def _add_region_fields(self, form: QFormLayout, value: dict[str, Any]) -> None:
        self._resource_coordinate_space_edit = self._combo_with_values(
            ["screen", "window", "capture"], str(value.get("coordinate_space", "screen"))
        )
        self._resource_coordinate_space_edit.setToolTip("screen=屏幕坐标；window=窗口客户区；capture=截图内坐标。")
        self._resource_coordinate_space_edit.currentIndexChanged.connect(lambda *_: self._sync_region_resource_to_value_json())
        form.addRow("坐标空间", self._resource_coordinate_space_edit)
        self._add_region_editor_widget(form, "区域矩形", value, capture_mode=False)

        preview_row = QWidget()
        preview_layout = QHBoxLayout(preview_row)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.setSpacing(6)
        self._resource_region_preview_source_edit = self._combo_with_values(self._capture_source_choices(include_node=False), "auto")
        self._resource_region_preview_source_edit.setToolTip(
            "Region 作者化截图上下文。auto 会尊重坐标空间：window=当前绑定窗口，screen=全局屏幕，capture=有绑定窗口优先绑定窗口、否则屏幕。"
        )
        frozen_pick_btn = QPushButton("从截图框选区域")
        frozen_pick_btn.setToolTip(
            "按当前截图上下文冻结一帧后框选；window 坐标会在绑定窗口客户区内框选，capture 坐标写入截图局部坐标。"
        )
        frozen_pick_btn.clicked.connect(self._request_region_frozen_region_pick)
        preview_btn = QPushButton("预览当前区域")
        preview_btn.setToolTip("调用 CaptureService 按当前截图上下文抓图并裁剪当前 Region。")
        preview_btn.clicked.connect(self._request_region_preview)
        preview_layout.addWidget(self._resource_region_preview_source_edit, 1)
        preview_layout.addWidget(frozen_pick_btn)
        preview_layout.addWidget(preview_btn)
        form.addRow("框选 / 预览上下文", preview_row)
        context_hint = QLabel(
            "Region 本身仍只保存 geometry + coordinate_space；这里的截图来源只用于作者化预览/框选，不会写入 Region 资源。"
        )
        context_hint.setWordWrap(True)
        context_hint.setStyleSheet("color: #93c5fd;")
        form.addRow("作者化边界", context_hint)
        self._update_region_meta()

    def _add_ocr_config_fields(self, form: QFormLayout, value: dict[str, Any]) -> None:
        self._resource_backend_edit = self._combo_with_values(
            ["rapidocr", "tesseract", "auto"], str(value.get("backend", "rapidocr"))
        )
        form.addRow("OCR 后端", self._resource_backend_edit)
        self._resource_language_edit = QLineEdit(str(value.get("language", "auto")))
        form.addRow("语言", self._resource_language_edit)
        self._resource_params_edit = QPlainTextEdit()
        self._resource_params_edit.setPlainText(json.dumps(value.get("params", {}), ensure_ascii=False, indent=2))
        form.addRow("附加参数 params", self._resource_params_edit)

    def _build_resource_edit_form(self, resource: BlueprintV2Resource) -> None:
        self._clear_edit_layout()
        self._edit_resource_id = resource.id
        self._resource_value_edit = None
        self._resource_id_edit = None
        self._resource_type_edit = None
        self._resource_name_edit = None
        self._resource_note_edit = None
        self._resource_path_edit = None
        self._resource_template_preview_label = None
        self._resource_template_meta_label = None
        self._resource_threshold_edit = None
        self._resource_template_match_source_edit = None
        self._resource_template_match_threshold_edit = None
        self._resource_coordinate_space_edit = None
        self._resource_tolerance_edit = None
        self._resource_points_edit = None
        self._resource_color_points_table = None
        self._resource_color_points_meta_label = None
        self._resource_color_match_source_edit = None
        self._resource_color_match_mode_edit = None
        self._resource_color_match_ratio_edit = None
        self._resource_source_type_edit = None
        self._resource_region_edit = None
        self._resource_region_space_edit = None
        self._resource_region_meta_label = None
        self._resource_capture_meta_label = None
        self._resource_capture_region_enabled_edit = None
        self._resource_region_preview_source_edit = None
        self._resource_helper_status_label = None
        self._resource_x_edit = None
        self._resource_y_edit = None
        self._resource_w_edit = None
        self._resource_h_edit = None
        self._resource_backend_edit = None
        self._resource_language_edit = None
        self._resource_params_edit = None
        self._resource_yolo_backend_edit = None
        self._resource_yolo_device_edit = None
        self._resource_yolo_labels_edit = None
        self._resource_yolo_enabled_edit = None
        self._resource_yolo_status_label = None
        self._guided_resource_editor = None

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        form = QFormLayout(body)
        form.setContentsMargins(4, 4, 4, 4)
        form.setSpacing(8)

        self._resource_id_edit = QLineEdit(resource.id)
        form.addRow("资源 ID", self._resource_id_edit)

        self._resource_type_edit = QComboBox()
        for type_id in RESOURCE_TYPE_IDS:
            self._resource_type_edit.addItem(label_for_resource_type(type_id), type_id)
        current_index = self._resource_type_edit.findData(resource.resource_type)
        if current_index < 0:
            self._resource_type_edit.addItem(resource.resource_type, resource.resource_type)
            current_index = self._resource_type_edit.findData(resource.resource_type)
        self._resource_type_edit.setCurrentIndex(max(0, current_index))
        resource_descriptor = _descriptor_for_resource_value(resource.resource_type, resource.value)
        if resource_descriptor is not None:
            self._resource_type_edit.setEnabled(False)
            self._resource_type_edit.setToolTip("正式资源类型不能在原地转换；请新建正确类型的资源。")
        self._resource_type_edit.currentIndexChanged.connect(self._on_resource_type_changed)
        form.addRow("类型", self._resource_type_edit)

        self._resource_name_edit = QLineEdit(resource.name)
        form.addRow("名称", self._resource_name_edit)

        self._resource_note_edit = QLineEdit(resource.note)
        form.addRow("备注", self._resource_note_edit)

        value = merge_default_value(resource.resource_type, resource.value)

        descriptor = resource_descriptor
        if descriptor is not None:
            self._guided_resource_editor = GuidedResourceEditor(
                resource.resource_type,
                resource.id,
                resource.value,
                self._resource_all_resources,
                window_service=self._window_service,
                capture_frame=self._authoring_frame_capture,
                project_path=self._resource_project_path,
                parent=body,
            )
            self._guided_resource_editor.model_resource_selected.connect(self._resource_name_edit.setText)
            form.addRow("正式资源配置", self._guided_resource_editor)
        else:
            form.addRow("类型化内容", QWidget())
            if resource.resource_type == "template_image":
                self._add_template_image_fields(form, value)
            elif resource.resource_type == "color_point_set":
                self._add_color_point_set_fields(form, value)
            elif resource.resource_type == "capture_source":
                self._add_capture_source_fields(form, value)
            elif resource.resource_type == "region":
                self._add_region_fields(form, value)
            elif resource.resource_type == "ocr_config":
                self._add_ocr_config_fields(form, value)
            elif resource.resource_type == "yolo_model":
                self._add_yolo_model_fields(form, value)

            self._resource_value_edit = QPlainTextEdit()
            self._resource_value_edit.setPlainText(json.dumps(value, ensure_ascii=False, indent=2))
            form.addRow("高级 value JSON", self._resource_value_edit)
            if resource.resource_type == "color_point_set":
                self._sync_color_point_set_to_value_json()
            elif resource.resource_type == "region":
                self._sync_region_resource_to_value_json()
            elif resource.resource_type == "capture_source":
                self._sync_capture_source_to_value_json()
            elif resource.resource_type == "yolo_model":
                self._sync_yolo_model_to_value_json()

        scroll.setWidget(body)
        apply_btn = QPushButton("应用资源修改")
        apply_btn.clicked.connect(self._emit_apply_resource_update)

        self.edit_layout.addWidget(scroll, 1)
        self.edit_layout.addWidget(apply_btn)

    def _collect_typed_resource_value(self, resource_type: str, base_value: dict[str, Any]) -> dict[str, Any]:
        value = merge_default_value(resource_type, base_value)

        if resource_type == "template_image":
            if self._resource_path_edit:
                value["path"] = self._resource_path_edit.text()
            if self._resource_threshold_edit:
                try:
                    value["threshold"] = float(self._resource_threshold_edit.text())
                except ValueError:
                    value["threshold"] = self._resource_threshold_edit.text()

        elif resource_type == "color_point_set":
            if self._resource_coordinate_space_edit:
                value["coordinate_space"] = str(self._resource_coordinate_space_edit.currentData())
            if self._resource_tolerance_edit:
                try:
                    value["tolerance"] = float(self._resource_tolerance_edit.text())
                except ValueError:
                    value["tolerance"] = self._resource_tolerance_edit.text()
            if self._resource_color_points_table:
                value["points"] = self._collect_color_points_from_table()
            elif self._resource_points_edit:
                raw = self._resource_points_edit.toPlainText()
                value["points"] = self._safe_json_loads(raw, [])

        elif resource_type == "capture_source":
            if self._resource_source_type_edit:
                value["source_type"] = str(self._resource_source_type_edit.currentData())
            if self._resource_region_space_edit:
                value["region_space"] = str(self._resource_region_space_edit.currentData())
            if self._resource_capture_region_enabled_edit is not None:
                value["region"] = self._resource_region_dict_from_edits() if self._resource_capture_region_enabled_edit.isChecked() else None
            elif self._resource_region_edit:
                value["region"] = self._safe_json_loads(self._resource_region_edit.toPlainText(), None)

        elif resource_type == "region":
            for key, edit in [
                ("x", self._resource_x_edit),
                ("y", self._resource_y_edit),
                ("w", self._resource_w_edit),
                ("h", self._resource_h_edit),
            ]:
                if edit:
                    try:
                        value[key] = float(edit.text())
                    except ValueError:
                        value[key] = edit.text()
            if self._resource_coordinate_space_edit:
                value["coordinate_space"] = str(self._resource_coordinate_space_edit.currentData())

        elif resource_type == "ocr_config":
            if self._resource_backend_edit:
                value["backend"] = str(self._resource_backend_edit.currentData())
            if self._resource_language_edit:
                value["language"] = self._resource_language_edit.text()
            if self._resource_params_edit:
                value["params"] = self._safe_json_loads(self._resource_params_edit.toPlainText(), {})

        elif resource_type == "yolo_model":
            if self._resource_path_edit:
                value["path"] = self._resource_path_edit.text()
            self._collect_yolo_reference(value)
            if self._resource_yolo_backend_edit:
                value["backend_id"] = str(self._resource_yolo_backend_edit.currentData() or "auto")
            if self._resource_yolo_device_edit:
                value["device"] = str(self._resource_yolo_device_edit.currentData() or "auto")
            if self._resource_yolo_labels_edit:
                value["labels"] = self._safe_json_loads(self._resource_yolo_labels_edit.toPlainText(), [])
            if self._resource_yolo_enabled_edit:
                value["enabled"] = bool(self._resource_yolo_enabled_edit.isChecked())

        return value

    def _emit_apply_resource_update(self) -> None:
        if not self._edit_resource_id:
            return
        resource_id = self._resource_id_edit.text().strip() if self._resource_id_edit else self._edit_resource_id
        resource_type = str(self._resource_type_edit.currentData()) if self._resource_type_edit else "template_image"
        if self._guided_resource_editor is not None:
            self._guided_resource_editor.set_resource_id(resource_id)
            value, issues = self._guided_resource_editor.candidate_value()
            if value is None or issues:
                return
        else:
            raw_value = self._resource_value_edit.toPlainText() if self._resource_value_edit else "{}"
            try:
                value = json.loads(raw_value or "{}")
                if not isinstance(value, dict):
                    value = {"value": value}
            except Exception as exc:
                if self._resource_value_edit is not None:
                    self._resource_value_edit.setStyleSheet("border: 1px solid #ff5f5f;")
                    self._resource_value_edit.setToolTip(str(exc))
                return
            value = self._collect_typed_resource_value(resource_type, value)

        payload = {
            "id": resource_id,
            "resource_type": resource_type,
            "name": self._resource_name_edit.text() if self._resource_name_edit else "",
            "note": self._resource_note_edit.text() if self._resource_note_edit else "",
            "value": value,
        }
        if self._guided_resource_editor is not None:
            payload["calibration_resources"] = self._guided_resource_editor.calibration_resources(value)
        self.resource_update_requested.emit(self._edit_resource_id, payload)

    def show_resource(
        self,
        resource: BlueprintV2Resource,
        refs: list[str] | None = None,
        project_path: Optional[Path] = None,
        all_resources: list[BlueprintV2Resource] | None = None,
        *,
        prefer_edit: bool = False,
    ) -> None:
        refs = refs or []
        self._resource_project_path = project_path
        self._resource_all_resources = list(all_resources or [])
        value = merge_default_value(resource.resource_type, resource.value)
        lines = [
            "资源详情",
            "",
            f"ID       : {resource.id}",
            f"类型     : {label_for_resource_type(resource.resource_type)}",
            f"名称     : {resource.name or '-'}",
            f"备注     : {resource.note or '-'}",
            f"引用数   : {len(refs)}",
            "",
            "引用位置",
        ]
        if refs:
            lines.extend(f"  · {item}" for item in refs[:80])
            if len(refs) > 80:
                lines.append(f"  ... 还有 {len(refs) - 80} 项")
        else:
            lines.append("  · 未发现引用")
        if resource.resource_type == "color_point_set":
            points = value.get("points", []) if isinstance(value, dict) else []
            enabled = 0
            if isinstance(points, list):
                for point in points:
                    if not isinstance(point, dict) or point.get("enabled", True):
                        enabled += 1
                point_count = len(points)
            else:
                point_count = 0
            lines.extend([
                "",
                "颜色点摘要",
                f"  · 坐标空间：{value.get('coordinate_space', '-')}",
                f"  · 默认容差：{value.get('tolerance', '-')}",
                f"  · 点数量：{point_count}",
                f"  · 启用点：{enabled}",
            ])
        elif resource.resource_type == "region":
            lines.extend([
                "",
                "区域摘要",
                f"  · 坐标空间：{value.get('coordinate_space', '-')}",
                f"  · x/y/w/h：{value.get('x', 0)}, {value.get('y', 0)}, {value.get('w', 0)}, {value.get('h', 0)}",
            ])
        elif resource.resource_type == "capture_source":
            region = value.get("region", None) if isinstance(value, dict) else None
            lines.extend([
                "",
                "截图源摘要",
                f"  · 类型：{value.get('source_type', '-')}",
                f"  · 区域坐标空间：{value.get('region_space', '-')}",
                f"  · 裁剪区域：{region if region else '未启用'}",
            ])
        lines.extend([
            "",
            "value",
            json.dumps(value, ensure_ascii=False, indent=2),
        ])
        self.summary.setPlainText("\n".join(lines))
        self.raw.setPlainText(str(resource.to_dict()))
        self._build_resource_edit_form(resource)
        if prefer_edit:
            self.activate_edit_tab(focus_primary=True)
        else:
            self.tabs.setCurrentWidget(self.summary)

    def show_group(self, group: BlueprintV2Group) -> None:
        ui = dict(getattr(group, "ui", {}) or {})
        scope_role = str(ui.get("scope_role", ui.get("scope_type", "visual_group")) or "visual_group")
        lifecycle = str(ui.get("lifecycle", "none") or "none")
        lines = [
            "分组详情",
            "",
            f"ID       : {group.id}",
            f"标题     : {group.title or group.id}",
            f"阶段目标 : {ui.get('stage_brief') or '未填写'}",
            f"位置     : ({group.position.x:.0f}, {group.position.y:.0f})",
            f"尺寸     : {group.width:.0f} x {group.height:.0f}",
            f"颜色     : {group.color}",
            f"成员数   : {len(group.node_ids)}",
            "",
            "Scope / 接管范围",
            f"用途     : {_group_scope_label(scope_role)}",
            f"生命周期 : {_group_scope_lifecycle_label(lifecycle)}",
            f"运行语义 : {_group_scope_runtime_note(scope_role)}",
            "规则     : Watcher 默认不全局；Monitor 只调度连接/显式订阅 Watcher；Global 等 DetectionBus。",
            "",
            "组内成员",
        ]
        if group.node_ids:
            lines.extend(f"  · {node_id}" for node_id in group.node_ids)
        else:
            lines.append("  · 无")
        lines.extend([
            "",
            "提示",
            "  · 拖动分组框会一起移动组内节点",
            "  · 删除分组不会删除内部节点",
        ])
        self.summary.setPlainText("\n".join(lines))
        self.raw.setPlainText(str(group.to_dict()))
        self._build_group_edit_form(group)
        self.tabs.setCurrentWidget(self.summary)

    def _build_edge_edit_form(self, edge: BlueprintV2Edge) -> None:
        self._clear_edit_layout()
        self._edit_edge_id = edge.id
        self._edge_binding_options = dict(getattr(edge, "binding_options", {}) or {})

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        form = QFormLayout(body)
        form.setContentsMargins(4, 4, 4, 4)
        form.setSpacing(8)

        edge_id = QLineEdit(edge.id)
        edge_id.setReadOnly(True)
        form.addRow("连线 ID", edge_id)
        source = QLineEdit(f"{edge.src_node}.{edge.src_port}")
        source.setReadOnly(True)
        form.addRow("来源", source)
        target = QLineEdit(f"{edge.dst_node}.{edge.dst_port}")
        target.setReadOnly(True)
        form.addRow("目标", target)

        is_template_subscription = (
            edge.kind in {"resource", "data"}
            and edge.dst_port == "templates"
        )
        if is_template_subscription:
            hint = QLabel(
                "这是消费关系/订阅参数，不属于图片资源，也不属于资源引用节点。"
                "同一模板可通过不同连线在不同 MultiTemplate 中使用不同优先级。"
            )
            hint.setWordWrap(True)
            hint.setStyleSheet("color: #86efac;")
            form.addRow("作用域", hint)
            self._edge_priority_edit = QLineEdit(
                str(self._edge_binding_options.get("priority", 0))
            )
            self._edge_priority_edit.setToolTip(
                "仅对这根 templates 绑定生效。priority_then_score 下数值越大越优先；"
                "相同优先级再比较匹配分数。"
            )
            form.addRow("此订阅优先级", self._edge_priority_edit)
        else:
            hint = QLabel("此连线当前没有可编辑的消费参数。")
            hint.setWordWrap(True)
            hint.setStyleSheet("color: #94a3b8;")
            form.addRow("绑定选项", hint)

        scroll.setWidget(body)
        self.edit_layout.addWidget(scroll, 1)
        if is_template_subscription:
            apply_btn = QPushButton("应用连线订阅参数")
            apply_btn.clicked.connect(self._emit_apply_edge_update)
            self.edit_layout.addWidget(apply_btn)

    def _emit_apply_edge_update(self) -> None:
        if not self._edit_edge_id:
            return
        options = dict(self._edge_binding_options or {})
        if self._edge_priority_edit is not None:
            text = self._edge_priority_edit.text().strip()
            try:
                options["priority"] = int(text or "0")
            except ValueError:
                options["priority"] = 0
        self.edge_update_requested.emit(
            self._edit_edge_id,
            {"binding_options": options},
        )

    def show_edge(self, edge: BlueprintV2Edge) -> None:
        options = dict(getattr(edge, "binding_options", {}) or {})
        lines = [
            "连线详情",
            "",
            f"ID       : {edge.id}",
            f"类型     : {edge.kind}",
            f"启用     : {edge.enabled}",
            f"来源     : {edge.src_node}.{edge.src_port}",
            f"目标     : {edge.dst_node}.{edge.dst_port}",
            f"标签     : {edge.label or '-'}",
            f"备注     : {edge.note or '-'}",
        ]
        if edge.kind in {"resource", "data"} and edge.dst_port == "templates":
            lines.extend([
                "",
                "MultiTemplate 订阅",
                f"  · priority={options.get('priority', 0)}",
                "  · 该值只属于这根连线，不修改资源/引用节点",
            ])
        lines.extend([
            "",
            "提示",
            "  · Delete / Backspace 可删除选中连线",
            "  · 右键连线也可以删除",
        ])
        self.summary.setPlainText("\n".join(lines))
        self.raw.setPlainText(str(edge.to_dict()))
        self._build_edge_edit_form(edge)
        self.tabs.setCurrentWidget(self.summary)

    def show_spec(self, spec: NodeSpec) -> None:
        lines = [
            "节点规格详情",
            "",
            f"ID          : {spec.spec_id}",
            f"名称        : {spec.label}",
            f"分类        : {spec.category}",
            f"说明        : {spec.description}",
            "",
            "角色标签",
            *(f"  · {x}" for x in spec.role_tags),
            "",
            "能力标记",
            *(f"  · {x}" for x in spec.capabilities),
            "",
            "执行上下文兼容性",
            *(
                (
                    [
                        *(
                            f"  · supported: {context}"
                            for context in spec.execution_compatibility.supported_contexts
                        ),
                        *(
                            f"  · unsupported: {context}"
                            + (
                                f" ({spec.execution_compatibility.reason_for(context)})"
                                if spec.execution_compatibility.reason_for(context)
                                else ""
                            )
                            for context in spec.execution_compatibility.unsupported_contexts
                        ),
                        *(
                            f"  · requires[{context}]: {', '.join(requirements)}"
                            for context, requirements in sorted(
                                spec.execution_compatibility.required_host_capabilities_by_context.items()
                            )
                            if requirements
                        ),
                    ]
                    if spec.execution_compatibility.declared
                    else ["  · unspecified"]
                )
            ),
            "",
            "输入端口",
            *(f"  · {p.name} ({p.port_type}, {p.layer})" for p in spec.inputs),
            "",
            "输出端口",
            *(f"  · {p.name} ({p.port_type}, {p.layer})" for p in spec.outputs),
            "",
            "参数",
            *(f"  · {p.name}: {p.param_type} default={p.default!r}" for p in spec.params),
        ]
        self.summary.setPlainText("\n".join(lines))
        self.raw.setPlainText(str(spec.to_dict()))
        self._set_edit_placeholder("当前选择的是节点规格。双击节点库条目可添加节点。")
        self.tabs.setCurrentWidget(self.summary)

    def show_validation(self, result) -> None:
        lines = ["验证结果", "", f"通过: {result.ok}", ""]
        if result.errors:
            lines.append("错误")
            lines.extend(f"  · {x}" for x in result.errors)
            lines.append("")
        if result.warnings:
            lines.append("警告")
            lines.extend(f"  · {x}" for x in result.warnings)
            lines.append("")
        if not result.errors and not result.warnings:
            lines.append("没有错误或警告。")
        self.summary.setPlainText("\n".join(lines))
        self.raw.setPlainText(str(result))
        self._set_edit_placeholder("验证结果不可编辑。")
        self.tabs.setCurrentWidget(self.summary)

    def show_runtime_plan_summary(self, plan: RuntimePlan) -> None:
        project_name = getattr(plan, "project_name", "<unknown>")
        project_resources = [r for r in plan.resources if r.source == "blueprint_v2_resource"]
        resource_node_refs = [r for r in plan.resources if r.source == "blueprint_v2_resource_node_ref"]
        resource_node_fallbacks = [r for r in plan.resources if r.source == "blueprint_v2_resource_node"]
        other_resources = [
            r for r in plan.resources
            if r.source not in {
                "blueprint_v2_resource",
                "blueprint_v2_resource_node_ref",
                "blueprint_v2_resource_node",
            }
        ]
        source_counts: dict[str, int] = {}
        for resource in plan.resources:
            source_counts[resource.source] = source_counts.get(resource.source, 0) + 1

        lines = [
            "RuntimePlan 预览",
            "",
            f"项目      : {project_name}",
            f"入口      : {plan.entry_node}",
            f"节点      : {len(plan.nodes)}",
            f"连线      : {len(plan.edges)}",
            f"运行资源  : {len(plan.resources)}",
            f"项目资源  : {len(project_resources)}",
            f"资源节点  : {len(resource_node_refs) + len(resource_node_fallbacks)}",
            f"监视器    : {len(plan.watchers)}",
            "",
            "资源来源统计",
        ]
        if source_counts:
            for source, count in sorted(source_counts.items()):
                lines.append(f"  · {source}: {count}")
        else:
            lines.append("  · 无")
        def format_binding_item(binding) -> str:
            resource_text = f" resource_id={binding.resource_id}" if getattr(binding, "resource_id", "") else ""
            return (
                f"{getattr(binding, 'source_node', '')}.{getattr(binding, 'source_port', '')}"
                f" ({getattr(binding, 'source_type', '')}){resource_text}"
            )

        condition_group_nodes = [node for node in plan.nodes if getattr(node, "op", "") == "condition_group"]
        lines.extend(["", "ConditionGroup 绑定摘要"])
        if not condition_group_nodes:
            lines.append("  · 无")
        for node in condition_group_nodes:
            lines.append(f"  · {node.id}")
            for case_index in range(1, 6):
                prefix = f"case_{case_index}"
                port = f"{prefix}_bool"
                params = getattr(node, "params", {}) or {}
                binding = (getattr(node, "input_bindings", {}) or {}).get(port)
                if isinstance(binding, list):
                    refs = ", ".join(format_binding_item(item) for item in binding) or "UNBOUND"
                    connected = bool(binding)
                elif binding is not None:
                    refs = format_binding_item(binding)
                    connected = True
                else:
                    refs = "UNBOUND"
                    connected = False
                exec_connected = bool(plan.outgoing_exec_edges(node.id, prefix))
                lines.append(
                    f"      {prefix}: enabled={params.get(prefix + '_enabled')} type={params.get(prefix + '_type')} "
                    f"input={refs} exec_out={'yes' if exec_connected else 'no'}"
                )
            lines.append(f"      none_matched_out={'yes' if plan.outgoing_exec_edges(node.id, 'none_matched') else 'no'}")

        wait_any_nodes = [node for node in plan.nodes if getattr(node, "op", "") == "wait_any"]
        lines.extend(["", "WaitAny 绑定摘要"])
        if not wait_any_nodes:
            lines.append("  · 无")
        for node in wait_any_nodes:
            lines.append(f"  · {node.id}")
            params = getattr(node, "params", {}) or {}
            lines.append(
                f"      timeout_ms={params.get('timeout_ms')} interval_ms={params.get('interval_ms')} max_attempts={params.get('max_attempts')}"
            )
            for condition_index in range(1, 6):
                prefix = f"condition_{condition_index}"
                port = f"{prefix}_bool"
                binding = (getattr(node, "input_bindings", {}) or {}).get(port)
                if isinstance(binding, list):
                    refs = ", ".join(format_binding_item(item) for item in binding) or "UNBOUND"
                elif binding is not None:
                    refs = format_binding_item(binding)
                else:
                    refs = "UNBOUND"
                lines.append(
                    f"      {prefix}: enabled={params.get(prefix + '_enabled')} type={params.get(prefix + '_type')} "
                    f"input={refs}"
                )
            lines.append(f"      success_out={'yes' if plan.outgoing_exec_edges(node.id, 'success') else 'no'}")
            lines.append(f"      timeout_out={'yes' if plan.outgoing_exec_edges(node.id, 'timeout') else 'no'}")

        lines.extend(["", "运行节点"])
        for node in plan.nodes:
            lines.append(f"  · {node.id} op={node.op} source={node.source_node}")
            if getattr(node, "input_bindings", None):
                for port, binding in node.input_bindings.items():
                    if isinstance(binding, list):
                        refs = ", ".join(format_binding_item(item) for item in binding)
                    else:
                        refs = format_binding_item(binding)
                    lines.append(f"      input {port} <- {refs}")

        def append_resource_group(title: str, resources: list) -> None:
            lines.extend(["", title])
            if not resources:
                lines.append("  · 无")
                return
            for resource in resources:
                source_resource = ""
                if isinstance(resource.value, dict) and resource.value.get("__resource_id"):
                    source_resource = f" -> {resource.value.get('__resource_id')}"
                missing_resource = ""
                if isinstance(resource.value, dict) and resource.value.get("__missing_resource_id"):
                    missing_resource = f" missing={resource.value.get('__missing_resource_id')}"
                lines.append(
                    f"  · {resource.id} type={resource.resource_type} source={resource.source}"
                    f"{source_resource}{missing_resource}"
                )

        append_resource_group("项目资源（blueprint_v2.resources）", project_resources)
        append_resource_group("资源节点输出（已绑定资源库）", resource_node_refs)
        append_resource_group("资源节点输出（未绑定 / fallback）", resource_node_fallbacks)
        append_resource_group("其他运行资源", other_resources)

        self.summary.setPlainText("\n".join(lines))
        self.raw.setPlainText(str(plan.to_dict()))
        self._set_edit_placeholder("RuntimePlan 预览不可编辑。")
        self.tabs.setCurrentWidget(self.summary)

    def show_run_result(self, result: Any) -> None:
        lines = [
            "自检运行结果",
            "",
            f"通过      : {result.ok}",
            f"模式      : {result.mode}",
            f"访问节点  : {len(result.visited)}",
            f"路径      : {' -> '.join(result.visited) if result.visited else '-'}",
            f"错误      : {result.error or '-'}",
            "",
            "日志",
        ]
        if result.log_lines:
            lines.extend(f"  · {x}" for x in result.log_lines)
        else:
            lines.append("  · 无")
        lines.append("")
        lines.append("Trace")
        if result.trace:
            for event in result.trace:
                detail = f" {event.detail}" if event.detail else ""
                lines.append(f"  · {event.node_id} op={event.op} outcome={event.outcome}{detail}")
        else:
            lines.append("  · 无")
        self.summary.setPlainText("\n".join(lines))
        self.raw.setPlainText(str({
            "ok": result.ok,
            "mode": result.mode,
            "visited": result.visited,
            "error": result.error,
            "log_lines": result.log_lines,
            "trace": [event.to_dict() for event in result.trace],
        }))
        self._set_edit_placeholder("自检结果不可编辑。")
        self.tabs.setCurrentWidget(self.summary)

    def show_text(self, title: str, text: str) -> None:
        self.summary.setPlainText(f"{title}\n\n{text}")
        self.raw.setPlainText(text)
        self._set_edit_placeholder("当前内容不可编辑。")
        self.tabs.setCurrentWidget(self.summary)
