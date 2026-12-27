from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from automation_studio.services.opencv_image_io import decode_cv_image_file
from time import perf_counter
from typing import Any

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap

from automation_studio.ui_qt.capture_service import CaptureResult


BoxXYWH = tuple[int, int, int, int]
PointXY = tuple[int, int]


@dataclass
class ImageMatchResult:
    """Template image matching preview result for resource-editor tooling."""

    ok: bool
    matched: bool = False
    score: float = 0.0
    threshold: float = 0.85
    box: BoxXYWH | None = None
    center: PointXY | None = None
    template_size: tuple[int, int] | None = None
    capture_size: tuple[int, int] | None = None
    template_path: str = ""
    capture_source: str = ""
    capture_backend: str = ""
    capture_final_backend: str = ""
    elapsed_ms: float = 0.0
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    annotated_pixmap: QPixmap | None = None

    def summary_lines(self) -> list[str]:
        lines = [
            f"成功      : {self.ok}",
            f"命中      : {self.matched}",
            f"score     : {self.score:.4f}",
            f"threshold : {self.threshold}",
            f"模板      : {self.template_path or '-'}",
            f"截图源    : {self.capture_source or '-'}",
            f"截图后端  : {self.capture_backend or '-'}",
            f"最终后端  : {self.capture_final_backend or self.capture_backend or '-'}",
        ]
        if self.template_size:
            lines.append(f"模板尺寸  : {self.template_size[0]} x {self.template_size[1]}")
        if self.capture_size:
            lines.append(f"截图尺寸  : {self.capture_size[0]} x {self.capture_size[1]}")
        if self.box:
            x, y, w, h = self.box
            lines.append(f"box       : x={x} y={y} w={w} h={h}")
        if self.center:
            lines.append(f"center    : x={self.center[0]} y={self.center[1]}")
        lines.append(f"耗时      : {self.elapsed_ms:.2f} ms")
        if self.warnings:
            lines.extend(["", "警告"])
            lines.extend(f"  · {warning}" for warning in self.warnings)
        if self.error:
            lines.extend(["", f"错误      : {self.error}"])
        return lines


class ImageMatchService:
    """Small OpenCV template matching service used by Qt resource previews.

    This is intentionally preview/debug only in V4.12.7.  It does not alter
    RuntimePlan or TemplateMatch node execution yet.
    """

    def __init__(self) -> None:
        self._cv2: Any | None = None
        self._np: Any | None = None
        self._import_error = ""
        try:
            import cv2  # type: ignore
            import numpy as np  # type: ignore

            self._cv2 = cv2
            self._np = np
        except Exception as exc:  # pragma: no cover - optional runtime dep
            self._import_error = str(exc)

    def is_available(self) -> bool:
        return self._cv2 is not None and self._np is not None

    def match_template(
        self,
        *,
        capture_result: CaptureResult,
        template_path: Path,
        threshold: float = 0.85,
        capture_source_label: str = "",
    ) -> ImageMatchResult:
        started = perf_counter()
        if not self.is_available():
            return ImageMatchResult(
                ok=False,
                threshold=threshold,
                template_path=str(template_path),
                capture_source=capture_source_label,
                capture_backend=capture_result.backend,
                capture_final_backend=capture_result.final_backend or capture_result.backend,
                elapsed_ms=(perf_counter() - started) * 1000.0,
                error=f"OpenCV / numpy 不可用，无法测试模板匹配。原始错误：{self._import_error}",
            )
        if not capture_result.ok or capture_result.pixmap is None or capture_result.pixmap.isNull():
            return ImageMatchResult(
                ok=False,
                threshold=threshold,
                template_path=str(template_path),
                capture_source=capture_source_label,
                capture_backend=capture_result.backend,
                capture_final_backend=capture_result.final_backend or capture_result.backend,
                elapsed_ms=(perf_counter() - started) * 1000.0,
                error=f"截图结果不可用：{capture_result.error or 'capture_result not ok'}",
                warnings=list(capture_result.warnings or []),
            )
        if not template_path.exists():
            return ImageMatchResult(
                ok=False,
                threshold=threshold,
                template_path=str(template_path),
                capture_source=capture_source_label,
                capture_backend=capture_result.backend,
                capture_final_backend=capture_result.final_backend or capture_result.backend,
                capture_size=(capture_result.width, capture_result.height),
                elapsed_ms=(perf_counter() - started) * 1000.0,
                error=f"模板图片不存在：{template_path}",
            )
        if not template_path.is_file():
            return ImageMatchResult(
                ok=False,
                threshold=threshold,
                template_path=str(template_path),
                capture_source=capture_source_label,
                capture_backend=capture_result.backend,
                capture_final_backend=capture_result.final_backend or capture_result.backend,
                capture_size=(capture_result.width, capture_result.height),
                elapsed_ms=(perf_counter() - started) * 1000.0,
                error=f"模板路径不是文件：{template_path}",
            )

        try:
            capture_bgr = self._pixmap_to_bgr(capture_result.pixmap)
            template_bgr = self._load_image_bgr(template_path)
            if template_bgr is None:
                raise ValueError(f"OpenCV 无法读取模板图片：{template_path}")
            capture_h, capture_w = capture_bgr.shape[:2]
            template_h, template_w = template_bgr.shape[:2]
            if template_w <= 0 or template_h <= 0:
                raise ValueError("模板图片尺寸无效。")
            if template_w > capture_w or template_h > capture_h:
                return ImageMatchResult(
                    ok=False,
                    matched=False,
                    score=0.0,
                    threshold=threshold,
                    template_path=str(template_path),
                    capture_source=capture_source_label,
                    capture_backend=capture_result.backend,
                    capture_final_backend=capture_result.final_backend or capture_result.backend,
                    template_size=(template_w, template_h),
                    capture_size=(capture_w, capture_h),
                    elapsed_ms=(perf_counter() - started) * 1000.0,
                    error=f"模板图大于截图：template={template_w}x{template_h}, capture={capture_w}x{capture_h}",
                )

            method = self._cv2.TM_CCOEFF_NORMED
            match_map = self._cv2.matchTemplate(capture_bgr, template_bgr, method)
            _min_val, max_val, _min_loc, max_loc = self._cv2.minMaxLoc(match_map)
            score = float(max_val)
            x, y = int(max_loc[0]), int(max_loc[1])
            box = (x, y, int(template_w), int(template_h))
            center = (x + int(template_w) // 2, y + int(template_h) // 2)
            matched = score >= float(threshold)
            annotated = self._draw_match_overlay(capture_result.pixmap, box, center, matched=matched, score=score)
            warnings = list(capture_result.warnings or [])
            if not matched:
                warnings.append("未达到阈值，但已在预览图上标出最高分位置，便于调参。")
            return ImageMatchResult(
                ok=True,
                matched=matched,
                score=score,
                threshold=float(threshold),
                box=box,
                center=center,
                template_size=(int(template_w), int(template_h)),
                capture_size=(int(capture_w), int(capture_h)),
                template_path=str(template_path),
                capture_source=capture_source_label,
                capture_backend=capture_result.backend,
                capture_final_backend=capture_result.final_backend or capture_result.backend,
                elapsed_ms=(perf_counter() - started) * 1000.0,
                warnings=warnings,
                annotated_pixmap=annotated,
            )
        except Exception as exc:
            return ImageMatchResult(
                ok=False,
                threshold=threshold,
                template_path=str(template_path),
                capture_source=capture_source_label,
                capture_backend=capture_result.backend,
                capture_final_backend=capture_result.final_backend or capture_result.backend,
                capture_size=(capture_result.width, capture_result.height),
                elapsed_ms=(perf_counter() - started) * 1000.0,
                error=str(exc),
                warnings=list(capture_result.warnings or []),
            )

    def _load_image_bgr(self, path: Path):
        return decode_cv_image_file(
            path,
            flags=self._cv2.IMREAD_COLOR,
            cv2_module=self._cv2,
            np_module=self._np,
        )

    def _pixmap_to_bgr(self, pixmap: QPixmap):
        image = pixmap.toImage().convertToFormat(QImage.Format_RGBA8888)
        width = int(image.width())
        height = int(image.height())
        bytes_per_line = int(image.bytesPerLine())
        raw = bytes(image.bits()[: image.sizeInBytes()])
        arr = self._np.frombuffer(raw, dtype=self._np.uint8).reshape((height, bytes_per_line))
        arr = arr[:, : width * 4].reshape((height, width, 4))
        return self._cv2.cvtColor(arr, self._cv2.COLOR_RGBA2BGR)

    def _draw_match_overlay(self, pixmap: QPixmap, box: BoxXYWH, center: PointXY, *, matched: bool, score: float) -> QPixmap:
        annotated = QPixmap(pixmap)
        painter = QPainter(annotated)
        color = QColor("#30D158") if matched else QColor("#FFB020")
        pen = QPen(color, max(2, int(round(max(annotated.width(), annotated.height()) / 360))))
        painter.setPen(pen)
        x, y, w, h = box
        painter.drawRect(QRect(int(x), int(y), int(w), int(h)))
        cx, cy = center
        cross = max(6, min(18, int(round(max(w, h) * 0.08))))
        painter.drawLine(cx - cross, cy, cx + cross, cy)
        painter.drawLine(cx, cy - cross, cx, cy + cross)
        painter.setPen(QPen(color, 1))
        painter.drawText(max(0, x), max(14, y - 4), f"score={score:.3f}")
        painter.end()
        return annotated
