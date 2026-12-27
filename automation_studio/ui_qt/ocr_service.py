from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap

from automation_studio.runtime_adapters import OCRBackendRegistry, OCRImageFrame
from automation_studio.runtime_plan.ocr_runtime import OCRBackendRequest, OCRBackendResult
from automation_studio.services.window_service import WindowInfo

from .capture_service import CaptureResult, CaptureService

OCR_HOST_CAPTURE_BRIDGE_CONTRACT = "ocr_host_capture_region_bridge_v0_1"
OCR_UI_PREVIEW_CONTRACT = "ocr_ui_preview_v0_1"


@dataclass
class OCRHostExecution:
    ok: bool
    backend_result: OCRBackendResult
    capture_result: CaptureResult | None = None
    annotated_pixmap: QPixmap | None = None
    backend_manifest: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""
    contract: str = OCR_HOST_CAPTURE_BRIDGE_CONTRACT

    def summary_lines(self) -> list[str]:
        result = self.backend_result
        lines = [
            "OCR 宿主后端执行",
            "",
            f"成功      : {self.ok}",
            f"后端      : {result.backend_id or '-'}",
            f"文本命中  : {'是' if bool(result.text.strip()) else '否'}",
            f"置信度    : {float(result.confidence or 0.0):.4f}",
            f"文本长度  : {len(result.text or '')}",
            f"行数      : {len(result.lines or [])}",
            f"词数      : {len(result.words or [])}",
            f"框数      : {len(result.boxes or [])}",
        ]
        if self.error_code:
            lines.append(f"错误分类  : {self.error_code}")
        if result.detail:
            lines.append(f"详情      : {result.detail}")
        if self.capture_result is not None:
            lines.extend(["", "截图桥"])
            lines.extend(self.capture_result.summary_lines())
        lines.extend(["", "识别文本", result.text or "<empty>"])
        if result.lines:
            lines.extend(["", "文本行"])
            lines.extend(f"  {index + 1}. {text}" for index, text in enumerate(result.lines))
        if result.words:
            lines.extend(["", "词 / 框（最多显示 30 项）"])
            for item in result.words[:30]:
                box = item.get("box", {}) if isinstance(item, dict) else {}
                lines.append(
                    "  · {text} conf={confidence:.3f} box=({x},{y},{w},{h})".format(
                        text=str(item.get("text", "") if isinstance(item, dict) else ""),
                        confidence=float(item.get("confidence", 0.0) if isinstance(item, dict) else 0.0),
                        x=int(box.get("x", 0) or 0),
                        y=int(box.get("y", 0) or 0),
                        w=int(box.get("width", 0) or 0),
                        h=int(box.get("height", 0) or 0),
                    )
                )
        lines.extend([
            "",
            "边界",
            "  · OCR 图像不会写入 Blueprint v2、RuntimePlan 或调试产物；Tesseract CLI 可使用调用后立即删除的临时 PNG。",
            "  · 节点预览是显式手动动作；普通 Runtime 仍需要单独开启只读 OCR gate。",
            "  · OCR 结果不会直接触发真实输入、Global Watcher 或 SubBlueprint 权限扩张。",
        ])
        return lines


class OCRHostService:
    def __init__(
        self,
        capture_service: CaptureService,
        *,
        registry: OCRBackendRegistry | None = None,
        window_info_provider: Callable[[], WindowInfo | None] | None = None,
    ) -> None:
        self.capture_service = capture_service
        self.registry = registry or OCRBackendRegistry()
        self.window_info_provider = window_info_provider
        self.last_execution: OCRHostExecution | None = None

    def backend_manifest(self) -> dict[str, Any]:
        return self.registry.manifest()

    def execute(self, request: OCRBackendRequest, _node: Any = None, _plan: Any = None) -> OCRBackendResult:
        execution = self.execute_with_preview(request)
        return execution.backend_result

    def execute_with_preview(self, request: OCRBackendRequest) -> OCRHostExecution:
        region = dict(request.region or {})
        width = int(region.get("width", 0) or 0)
        height = int(region.get("height", 0) or 0)
        if width <= 0 or height <= 0:
            result = OCRBackendResult(
                ok=False,
                backend_id=str(request.backend_id or "auto"),
                detail="invalid_region: OCR requires a positive explicit region",
                raw={"error_code": "invalid_region", "request": request.to_dict()},
            )
            execution = OCRHostExecution(False, result, error_code="invalid_region", detail=result.detail, backend_manifest=self.backend_manifest())
            self.last_execution = execution
            return execution

        capture_value = self._capture_value(request)
        window_info = self.window_info_provider() if callable(self.window_info_provider) else None
        capture = self.capture_service.capture_from_source_resource(
            str(request.capture_source.get("resource_id", "") or f"ocr:{request.node_id}"),
            capture_value,
            window_info=window_info,
        )
        if not capture.ok or capture.pixmap is None or capture.pixmap.isNull():
            result = OCRBackendResult(
                ok=False,
                backend_id=str(request.backend_id or "auto"),
                detail=f"capture_failed: {capture.error or 'capture pixmap unavailable'}",
                raw={
                    "error_code": "capture_failed",
                    "capture": self._capture_manifest(capture),
                    "request": request.to_dict(),
                    "bridge_contract": OCR_HOST_CAPTURE_BRIDGE_CONTRACT,
                },
            )
            execution = OCRHostExecution(False, result, capture_result=capture, error_code="capture_failed", detail=result.detail, backend_manifest=self.backend_manifest())
            self.last_execution = execution
            return execution

        png_bytes = self._pixmap_png_bytes(capture.pixmap)
        if not png_bytes:
            result = OCRBackendResult(
                ok=False,
                backend_id=str(request.backend_id or "auto"),
                detail="frame_encode_failed: QPixmap could not be encoded as PNG",
                raw={"error_code": "frame_encode_failed", "capture": self._capture_manifest(capture)},
            )
            execution = OCRHostExecution(False, result, capture_result=capture, error_code="frame_encode_failed", detail=result.detail, backend_manifest=self.backend_manifest())
            self.last_execution = execution
            return execution

        coordinate_space = str(region.get("coordinate_space", capture.coordinate_space or "screen") or "screen")
        frame = OCRImageFrame(
            png_bytes=png_bytes,
            width=int(capture.width or capture.pixmap.width()),
            height=int(capture.height or capture.pixmap.height()),
            frame_id=str(capture.frame_id),
            coordinate_space=coordinate_space,
            origin_x=int(region.get("x", 0) or 0),
            origin_y=int(region.get("y", 0) or 0),
            source_id=str(capture.source_id or ""),
            source_type=str(capture.source_type or ""),
            capture_backend=str(capture.final_backend or capture.backend or ""),
            captured_at=str(capture.timestamp or ""),
            metadata={
                "bridge_contract": OCR_HOST_CAPTURE_BRIDGE_CONTRACT,
                "capture_policy": str(capture.capture_policy or ""),
                "occlusion_risk": str(capture.occlusion_risk or ""),
                "capture_region": list(capture.region) if capture.region else [],
                "dpi_scale": capture.dpi_scale,
            },
        )
        result = self.registry.execute(str(request.backend_id or "auto"), frame, request)
        result.raw = dict(result.raw or {})
        result.raw.update({
            "bridge_contract": OCR_HOST_CAPTURE_BRIDGE_CONTRACT,
            "ui_preview_contract": OCR_UI_PREVIEW_CONTRACT,
            "capture": self._capture_manifest(capture),
            "bounded_frame": frame.manifest(),
            "image_persisted": False,
            "blueprint_contains_image": False,
            "runtime_plan_contains_image": False,
        })
        annotated = self._annotate(capture.pixmap, result, frame)
        error_code = str(result.raw.get("error_code", "") or "")
        execution = OCRHostExecution(
            bool(result.ok),
            result,
            capture_result=capture,
            annotated_pixmap=annotated,
            backend_manifest=self.backend_manifest(),
            error_code=error_code,
            detail=result.detail,
        )
        self.last_execution = execution
        return execution

    def _capture_value(self, request: OCRBackendRequest) -> dict[str, Any]:
        source = dict(request.capture_source or {})
        source_type = str(source.get("source_type", source.get("source", "auto")) or "auto")
        region = dict(request.region or {})
        return {
            **source,
            "source_type": source_type,
            "region": {
                "x": int(region.get("x", 0) or 0),
                "y": int(region.get("y", 0) or 0),
                "w": int(region.get("width", 0) or 0),
                "h": int(region.get("height", 0) or 0),
            },
            "region_space": str(region.get("coordinate_space", "screen") or "screen"),
        }

    @staticmethod
    def _pixmap_png_bytes(pixmap: QPixmap) -> bytes:
        data = QByteArray()
        buffer = QBuffer(data)
        if not buffer.open(QIODevice.WriteOnly):
            return b""
        try:
            if not pixmap.save(buffer, "PNG"):
                return b""
            return bytes(data)
        finally:
            buffer.close()

    @staticmethod
    def _capture_manifest(capture: CaptureResult) -> dict[str, Any]:
        return {
            "ok": bool(capture.ok),
            "source_id": str(capture.source_id or ""),
            "source_type": str(capture.source_type or ""),
            "backend": str(capture.backend or ""),
            "final_backend": str(capture.final_backend or capture.backend or ""),
            "frame_id": int(capture.frame_id or 0),
            "timestamp": str(capture.timestamp or ""),
            "width": int(capture.width or 0),
            "height": int(capture.height or 0),
            "region": list(capture.region) if capture.region else [],
            "coordinate_space": str(capture.coordinate_space or ""),
            "elapsed_ms": float(capture.elapsed_ms or 0.0),
            "error": str(capture.error or ""),
            "warnings": list(capture.warnings or []),
            "fallback_chain": list(capture.fallback_chain or []),
        }

    @staticmethod
    def _annotate(pixmap: QPixmap, result: OCRBackendResult, frame: OCRImageFrame) -> QPixmap:
        annotated = QPixmap(pixmap)
        if annotated.isNull():
            return annotated
        painter = QPainter(annotated)
        try:
            pen = QPen(QColor("#22c55e") if result.ok else QColor("#ef4444"))
            pen.setWidth(2)
            painter.setPen(pen)
            for item in list(result.boxes or [])[:200]:
                if not isinstance(item, dict):
                    continue
                x = int(item.get("x", item.get("left", 0)) or 0) - int(frame.origin_x)
                y = int(item.get("y", item.get("top", 0)) or 0) - int(frame.origin_y)
                w = int(item.get("width", 0) or 0)
                h = int(item.get("height", 0) or 0)
                if w > 0 and h > 0:
                    painter.drawRect(x, y, w, h)
        finally:
            painter.end()
        return annotated


__all__ = [
    "OCR_HOST_CAPTURE_BRIDGE_CONTRACT",
    "OCR_UI_PREVIEW_CONTRACT",
    "OCRHostExecution",
    "OCRHostService",
]
