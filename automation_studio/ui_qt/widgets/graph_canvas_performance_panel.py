from __future__ import annotations

import json
from typing import Callable

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class GraphCanvasPerformancePanel(QWidget):
    """Independent, read-only panel for the currently active GraphCanvas."""

    def __init__(self, canvas_provider: Callable[[], object | None], parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("GraphCanvasPerformancePanel")
        self.setAccessibleName("画布性能分析")
        self._canvas_provider = canvas_provider
        self._bound_canvas = None
        self._last_payload: dict = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.status_label = QLabel("性能采样未启动", self)
        self.status_label.setObjectName("GraphCanvasPerformanceStatus")
        layout.addWidget(self.status_label)

        controls = QHBoxLayout()
        self.pause_button = QPushButton("暂停采样", self)
        self.pause_button.setCheckable(True)
        self.pause_button.setToolTip("暂停或恢复画布性能实时采样；翻阅下方统计数据时可按需暂停。")
        self.pause_button.toggled.connect(self._on_pause_toggled)
        controls.addWidget(self.pause_button)
        self.reset_button = QPushButton("重置统计", self)
        self.reset_button.setToolTip("清空当前画布已累计的耗时与计数统计，重新开始记录。")
        self.reset_button.clicked.connect(self.reset_metrics)
        controls.addWidget(self.reset_button)
        self.copy_button = QPushButton("复制 JSON", self)
        self.copy_button.setToolTip("将当前原始性能快照（JSON 格式）复制到剪贴板，便于排查卡顿。")
        self.copy_button.clicked.connect(self.copy_json)
        controls.addWidget(self.copy_button)
        controls.addStretch(1)
        layout.addLayout(controls)

        self.summary = QPlainTextEdit(self)
        self.summary.setObjectName("GraphCanvasPerformanceSummary")
        self.summary.setReadOnly(True)
        self.summary.setLineWrapMode(QPlainTextEdit.NoWrap)
        layout.addWidget(self.summary, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self.refresh_snapshot)

    def _set_summary_preserving_scroll(self, rendered: str, *, force: bool = False) -> None:
        """Update live performance text without yanking scroll position or wiping user selection."""

        if self.summary.toPlainText() == rendered:
            return
        vbar = self.summary.verticalScrollBar()
        hbar = self.summary.horizontalScrollBar()
        if not force and (
            vbar.isSliderDown()
            or hbar.isSliderDown()
            or self.summary.textCursor().hasSelection()
        ):
            return
        old_v = int(vbar.value())
        old_v_max = int(vbar.maximum())
        old_h = int(hbar.value())
        was_at_bottom = old_v_max > 0 and old_v >= old_v_max
        self.summary.setUpdatesEnabled(False)
        try:
            self.summary.setPlainText(rendered)
            if was_at_bottom:
                vbar.setValue(int(vbar.maximum()))
            else:
                vbar.setValue(min(old_v, int(vbar.maximum())))
            hbar.setValue(min(old_h, int(hbar.maximum())))
        finally:
            self.summary.setUpdatesEnabled(True)

    def _current_canvas(self):
        try:
            return self._canvas_provider()
        except Exception:
            return None

    def _bind_canvas(self, canvas) -> None:
        if canvas is self._bound_canvas:
            return
        if self._bound_canvas is not None and hasattr(
            self._bound_canvas, "set_performance_recording_enabled"
        ):
            self._bound_canvas.set_performance_recording_enabled(False)
        self._bound_canvas = canvas
        if canvas is not None and hasattr(canvas, "set_performance_recording_enabled"):
            canvas.set_performance_recording_enabled(not self.pause_button.isChecked())

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._bind_canvas(self._current_canvas())
        if not self._timer.isActive():
            self._timer.start()
        self.refresh_snapshot()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        if self._bound_canvas is not None and hasattr(
            self._bound_canvas, "set_performance_recording_enabled"
        ):
            self._bound_canvas.set_performance_recording_enabled(False)
        self._bound_canvas = None
        super().hideEvent(event)

    def _on_pause_toggled(self, paused: bool) -> None:
        self.pause_button.setText("继续采样" if paused else "暂停采样")
        canvas = self._current_canvas()
        self._bind_canvas(canvas)
        if canvas is not None and hasattr(canvas, "set_performance_recording_enabled"):
            canvas.set_performance_recording_enabled(not paused)
        self.refresh_snapshot()

    def reset_metrics(self) -> None:
        canvas = self._current_canvas()
        if canvas is not None and hasattr(canvas, "reset_performance_metrics"):
            canvas.reset_performance_metrics()
        self.refresh_snapshot(force=True)

    def copy_json(self) -> None:
        QGuiApplication.clipboard().setText(
            json.dumps(self._last_payload, ensure_ascii=False, indent=2)
        )

    @staticmethod
    def _duration_line(name: str, payload: dict) -> str:
        return (
            f"{name:<31} 次数={payload.get('count', 0):>6}  "
            f"均值={payload.get('average_ms', 0.0):>8.3f} ms  "
            f"p50={payload.get('p50_ms', 0.0):>8.3f} ms  "
            f"p95={payload.get('p95_ms', 0.0):>8.3f} ms  "
            f"最大={payload.get('max_ms', 0.0):>8.3f} ms"
        )

    def refresh_snapshot(self, *, force: bool = False) -> None:
        canvas = self._current_canvas()
        self._bind_canvas(canvas)
        if canvas is None or not hasattr(canvas, "performance_snapshot"):
            self.status_label.setText("当前活动画布不支持性能快照")
            self._set_summary_preserving_scroll("", force=True)
            self._last_payload = {}
            return
        payload = canvas.performance_snapshot()
        self._last_payload = payload
        state = payload.get("state", {})
        durations = payload.get("durations", {})
        counters = payload.get("counters", {})
        self.status_label.setText(
            "实时采样中（保持滚动位置）" if payload.get("enabled") else "采样已暂停"
        )
        lines = [
            "画布实时性能快照",
            "=" * 78,
            f"当前文档: {state.get('document_name', '-')}",
            f"视口刷新模式: {state.get('viewport_update_mode', '-')}",
            f"细节层级: {state.get('semantic_detail_level', '-')}",
            f"当前缩放: {state.get('scale', 0.0):.4f}",
            "",
            "场景追踪对象数量",
            "-" * 78,
        ]
        tracked_labels = (
            ("nodes", "节点 (nodes)"),
            ("edges", "连线 (edges)"),
            ("groups", "分组 (groups)"),
            ("instances", "子蓝图实例 (instances)"),
            ("expanded_instances", "展开实例 (expanded_instances)"),
            ("resident_child_nodes", "常驻子节点 (resident_child_nodes)"),
            ("resident_child_nested_instances", "嵌套子实例 (resident_child_nested_instances)"),
            ("resident_child_edges", "常驻子连线 (resident_child_edges)"),
            ("resident_interface_bindings", "接口绑定 (resident_interface_bindings)"),
            ("gateway_items", "网关图元 (gateway_items)"),
            ("gateway_binding_guides", "网关引导线 (gateway_binding_guides)"),
            ("tracked_scene_items", "场景总图元 (tracked_scene_items)"),
        )
        for key, label in tracked_labels:
            lines.append(f"{label:<44} {state.get(key, 0)}")
        lines.extend(["", "背景网格缓存", "-" * 78])
        grid_labels = (
            ("background_grid_cache_valid", "缓存有效 (valid)"),
            ("background_grid_cache_tile_pixels", "瓦片像素 (tile_pixels)"),
            ("background_grid_cache_scale", "缓存缩放 (scale)"),
            ("background_grid_cache_viewport_dpr", "视口 DPR (viewport_dpr)"),
            ("background_grid_cache_effective_dpr", "生效 DPR (effective_dpr)"),
            ("background_grid_cache_line_primitives", "网格线段数 (line_primitives)"),
        )
        for key, label in grid_labels:
            lines.append(f"{label:<44} {state.get(key, 0)}")
        lines.extend(["", "阶段耗时统计", "-" * 78])
        if durations:
            for name, metric in durations.items():
                lines.append(self._duration_line(name, metric))
        else:
            lines.append("暂无耗时采样。")
        lines.extend(["", "事件计数器", "-" * 78])
        if counters:
            for name, value in counters.items():
                lines.append(f"{name:<48} {value}")
        else:
            lines.append("暂无计数记录。")
        self._set_summary_preserving_scroll("\n".join(lines), force=force)


__all__ = ["GraphCanvasPerformancePanel"]
