from __future__ import annotations

from dataclasses import dataclass, field
from time import perf_counter
from typing import Any

from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap

from automation_studio.ui_qt.capture_service import CaptureResult


PointXY = tuple[int, int]


@dataclass
class ColorPointCheck:
    index: int
    enabled: bool
    x: int
    y: int
    local_x: int
    local_y: int
    target_color: str
    actual_color: str = ""
    tolerance: float = 12.0
    delta: tuple[int, int, int] | None = None
    max_delta: int | None = None
    matched: bool = False
    in_bounds: bool = False
    note: str = ""
    warning: str = ""

    def summary_line(self) -> str:
        state = "跳过" if not self.enabled else ("命中" if self.matched else "失败")
        actual = self.actual_color or "-"
        delta = "-" if self.max_delta is None else str(self.max_delta)
        warning = f"  warning={self.warning}" if self.warning else ""
        note = f"  note={self.note}" if self.note else ""
        return (
            f"[{self.index}] {state}  src=({self.x},{self.y}) local=({self.local_x},{self.local_y}) "
            f"target={self.target_color} actual={actual} tol={self.tolerance:g} max_delta={delta}{note}{warning}"
        )


@dataclass
class ColorMatchResult:
    ok: bool
    matched: bool = False
    match_mode: str = "all"
    ratio_threshold: float = 1.0
    coordinate_space: str = "screen"
    total_points: int = 0
    enabled_points: int = 0
    matched_points: int = 0
    failed_points: int = 0
    match_ratio: float = 0.0
    capture_source: str = ""
    capture_backend: str = ""
    capture_final_backend: str = ""
    capture_size: tuple[int, int] | None = None
    elapsed_ms: float = 0.0
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    point_results: list[ColorPointCheck] = field(default_factory=list)
    annotated_pixmap: QPixmap | None = None

    def summary_lines(self) -> list[str]:
        lines = [
            f"成功      : {self.ok}",
            f"命中      : {self.matched}",
            f"模式      : {self.match_mode}",
            f"比例阈值  : {self.ratio_threshold:g}",
            f"坐标空间  : {self.coordinate_space}",
            f"总点数    : {self.total_points}",
            f"启用点    : {self.enabled_points}",
            f"命中点    : {self.matched_points}",
            f"失败点    : {self.failed_points}",
            f"命中比例  : {self.match_ratio:.3f}",
            f"截图源    : {self.capture_source or '-'}",
            f"截图后端  : {self.capture_backend or '-'}",
            f"最终后端  : {self.capture_final_backend or self.capture_backend or '-'}",
        ]
        if self.capture_size:
            lines.append(f"截图尺寸  : {self.capture_size[0]} x {self.capture_size[1]}")
        lines.append(f"耗时      : {self.elapsed_ms:.2f} ms")
        if self.point_results:
            lines.extend(["", "颜色点明细"])
            lines.extend(f"  · {item.summary_line()}" for item in self.point_results)
        if self.warnings:
            lines.extend(["", "警告"])
            lines.extend(f"  · {warning}" for warning in self.warnings)
        if self.error:
            lines.extend(["", f"错误      : {self.error}"])
        return lines


class ColorMatchService:
    """Color point-set preview/debug matcher for resource editor tooling."""

    def match_points(
        self,
        *,
        capture_result: CaptureResult,
        color_points_value: dict[str, Any],
        match_source_label: str = "",
        match_mode: str = "all",
        ratio_threshold: float = 1.0,
    ) -> ColorMatchResult:
        started = perf_counter()
        coordinate_space = str(color_points_value.get("coordinate_space", "screen") or "screen")
        points = color_points_value.get("points")
        if not isinstance(points, list):
            points = []
        if not capture_result.ok or capture_result.pixmap is None or capture_result.pixmap.isNull():
            return ColorMatchResult(
                ok=False,
                match_mode=match_mode,
                ratio_threshold=float(ratio_threshold),
                coordinate_space=coordinate_space,
                total_points=len(points),
                capture_source=match_source_label,
                capture_backend=capture_result.backend,
                capture_final_backend=capture_result.final_backend or capture_result.backend,
                elapsed_ms=(perf_counter() - started) * 1000.0,
                error=f"截图结果不可用：{capture_result.error or 'capture_result not ok'}",
                warnings=list(capture_result.warnings or []),
            )

        default_tolerance = self._float_or(color_points_value.get("tolerance", 12), 12.0)
        image = capture_result.pixmap.toImage().convertToFormat(QImage.Format_RGBA8888)
        checks: list[ColorPointCheck] = []
        warnings = list(capture_result.warnings or [])

        for index, raw_point in enumerate(points, start=1):
            point = raw_point if isinstance(raw_point, dict) else {}
            enabled = bool(point.get("enabled", True))
            src_x = self._int_or(point.get("x", 0), 0)
            src_y = self._int_or(point.get("y", 0), 0)
            local_x, local_y, coord_warning = self._to_local_xy(src_x, src_y, coordinate_space, capture_result)
            target_color = self._normalize_color(point.get("color", "#FFFFFF"))
            tolerance = self._float_or(point.get("tolerance", default_tolerance), default_tolerance)
            note = str(point.get("note", "") or "")
            check = ColorPointCheck(
                index=index,
                enabled=enabled,
                x=src_x,
                y=src_y,
                local_x=local_x,
                local_y=local_y,
                target_color=target_color,
                tolerance=tolerance,
                note=note,
                warning=coord_warning,
            )
            if not enabled:
                checks.append(check)
                continue
            if local_x < 0 or local_y < 0 or local_x >= image.width() or local_y >= image.height():
                check.in_bounds = False
                check.warning = (check.warning + "; " if check.warning else "") + "采样点超出截图范围"
                checks.append(check)
                continue
            check.in_bounds = True
            actual = image.pixelColor(local_x, local_y)
            check.actual_color = actual.name().upper()
            target = QColor(target_color)
            if not target.isValid():
                check.warning = (check.warning + "; " if check.warning else "") + f"目标颜色无效：{target_color}"
                checks.append(check)
                continue
            delta = (
                abs(int(actual.red()) - int(target.red())),
                abs(int(actual.green()) - int(target.green())),
                abs(int(actual.blue()) - int(target.blue())),
            )
            check.delta = delta
            check.max_delta = max(delta)
            check.matched = check.max_delta <= tolerance
            checks.append(check)

        enabled_checks = [item for item in checks if item.enabled]
        matched_checks = [item for item in enabled_checks if item.matched]
        failed_checks = [item for item in enabled_checks if not item.matched]
        enabled_count = len(enabled_checks)
        matched_count = len(matched_checks)
        ratio = (matched_count / enabled_count) if enabled_count else 0.0
        mode = (match_mode or "all").strip().lower()
        if mode not in {"all", "any", "ratio"}:
            warnings.append(f"未知匹配模式 {match_mode!r}，已按 all 处理。")
            mode = "all"
        if enabled_count <= 0:
            matched = False
            warnings.append("没有启用的颜色点。")
        elif mode == "any":
            matched = matched_count >= 1
        elif mode == "ratio":
            matched = ratio >= float(ratio_threshold)
        else:
            matched = matched_count == enabled_count

        annotated = self._draw_points_overlay(capture_result.pixmap, checks)
        return ColorMatchResult(
            ok=True,
            matched=matched,
            match_mode=mode,
            ratio_threshold=float(ratio_threshold),
            coordinate_space=coordinate_space,
            total_points=len(points),
            enabled_points=enabled_count,
            matched_points=matched_count,
            failed_points=len(failed_checks),
            match_ratio=ratio,
            capture_source=match_source_label,
            capture_backend=capture_result.backend,
            capture_final_backend=capture_result.final_backend or capture_result.backend,
            capture_size=(capture_result.width, capture_result.height),
            elapsed_ms=(perf_counter() - started) * 1000.0,
            warnings=warnings,
            point_results=checks,
            annotated_pixmap=annotated,
        )

    def _to_local_xy(self, x: int, y: int, coordinate_space: str, result: CaptureResult) -> tuple[int, int, str]:
        space = (coordinate_space or "screen").strip().lower()
        warning = ""
        result_space = str(result.coordinate_space or "")
        if space in {"capture", "local"}:
            return int(x), int(y), warning
        if space in {"window", "window_client"}:
            if result_space.startswith("capture_source_crop/window") and result.region is not None:
                return int(x) - int(result.region[0]), int(y) - int(result.region[1]), warning
            return int(x), int(y), warning
        if space == "screen":
            if result_space.startswith("capture_source_crop/window") and result.client_rect is not None and result.region is not None:
                wx = int(x) - int(result.client_rect.left)
                wy = int(y) - int(result.client_rect.top)
                return wx - int(result.region[0]), wy - int(result.region[1]), "screen -> window crop local"
            if result.client_rect is not None and result_space == "window_client":
                return int(x) - int(result.client_rect.left), int(y) - int(result.client_rect.top), "screen -> window local"
            if result.region is not None:
                return int(x) - int(result.region[0]), int(y) - int(result.region[1]), "screen -> capture crop local"
            return int(x), int(y), warning
        return int(x), int(y), f"未知坐标空间 {coordinate_space!r}，按截图结果内坐标处理"

    def _draw_points_overlay(self, pixmap: QPixmap, checks: list[ColorPointCheck]) -> QPixmap:
        annotated = QPixmap(pixmap)
        painter = QPainter(annotated)
        radius = max(5, min(14, int(round(max(annotated.width(), annotated.height()) / 180))))
        for check in checks:
            if not check.enabled:
                color = QColor("#8A8F98")
            elif check.matched:
                color = QColor("#30D158")
            else:
                color = QColor("#FF453A")
            pen = QPen(color, max(2, radius // 3))
            painter.setPen(pen)
            painter.setBrush(QColor(color.red(), color.green(), color.blue(), 45))
            x = int(check.local_x)
            y = int(check.local_y)
            painter.drawEllipse(x - radius, y - radius, radius * 2, radius * 2)
            painter.drawLine(x - radius - 3, y, x + radius + 3, y)
            painter.drawLine(x, y - radius - 3, x, y + radius + 3)
            painter.setPen(QPen(color, 1))
            painter.drawText(x + radius + 4, max(12, y - radius - 2), str(check.index))
        painter.end()
        return annotated

    def _normalize_color(self, value: Any) -> str:
        if isinstance(value, (list, tuple)) and len(value) >= 3:
            try:
                return QColor(int(value[0]), int(value[1]), int(value[2])).name().upper()
            except Exception:
                return "#FFFFFF"
        text = str(value or "#FFFFFF").strip()
        if "," in text and not text.startswith("#"):
            parts = [p.strip() for p in text.replace("rgb", "").replace("(", "").replace(")", "").split(",")]
            if len(parts) >= 3:
                try:
                    return QColor(int(float(parts[0])), int(float(parts[1])), int(float(parts[2]))).name().upper()
                except Exception:
                    pass
        if text and not text.startswith("#"):
            text = f"#{text}"
        color = QColor(text)
        return color.name().upper() if color.isValid() else "#FFFFFF"

    def _float_or(self, value: Any, default: float) -> float:
        try:
            return float(value)
        except Exception:
            return float(default)

    def _int_or(self, value: Any, default: int) -> int:
        try:
            return int(round(float(value)))
        except Exception:
            return int(default)
