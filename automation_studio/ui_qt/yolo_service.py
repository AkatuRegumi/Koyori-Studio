from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable

from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap

from automation_studio.runtime_adapters import YOLOBackendRegistry, YOLOImageFrame
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendRequest, YOLOBackendResult
from automation_studio.services.window_service import WindowInfo

from .capture_service import CaptureResult, CaptureService

YOLO_HOST_CAPTURE_BRIDGE_CONTRACT = "yolo_host_capture_region_bridge_v0_1"
YOLO_UI_PREVIEW_CONTRACT = "yolo_ui_preview_v0_1"


@dataclass
class YOLOHostExecution:
    ok: bool
    backend_result: YOLOBackendResult
    capture_result: CaptureResult | None = None
    annotated_pixmap: QPixmap | None = None
    backend_manifest: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""
    contract: str = YOLO_HOST_CAPTURE_BRIDGE_CONTRACT

    def summary_lines(self) -> list[str]:
        result = self.backend_result
        lines = [
            "YOLO 宿主后端执行",
            "",
            f"成功      : {self.ok}",
            f"后端      : {result.backend_id or '-'}",
            f"模型      : {result.model_id or '-'}",
            f"检测数量  : {len(result.detections or [])}",
        ]
        if self.error_code:
            lines.append(f"错误分类  : {self.error_code}")
        if result.detail:
            lines.append(f"详情      : {result.detail}")
        if self.capture_result is not None:
            lines.extend(["", "截图桥"])
            lines.extend(self.capture_result.summary_lines())
        if result.detections:
            lines.extend(["", "检测结果（最多显示 50 项）"])
            for item in result.detections[:50]:
                box = item.get("box", {}) if isinstance(item, dict) else {}
                lines.append(
                    "  · {label} id={class_id} conf={confidence:.3f} box=({x},{y},{w},{h})".format(
                        label=str(item.get("label", "") if isinstance(item, dict) else "") or "-",
                        class_id=int(item.get("class_id", -1) if isinstance(item, dict) else -1),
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
            "  · 仅允许显式本地模型文件；不会自动下载模型。",
            "  · 图像不写入 Blueprint v2、RuntimePlan 或调试产物；临时 PNG 会在调用结束后删除。",
            "  · 模型对象只存在于当前 UI 会话的有界缓存中，不序列化进项目。",
            "  · YOLO 仍是默认关闭、只读结果；不会开放 Watcher、真实输入、SubBlueprint 或持久推理任务。",
            "  · backend_timeout_ms 目前是预算意图，宿主 adapter 不创建不可控后台线程，因此不承诺硬中断。",
        ])
        return lines


class YOLOHostService:
    def __init__(
        self,
        capture_service: CaptureService,
        *,
        registry: YOLOBackendRegistry | None = None,
        window_info_provider: Callable[[], WindowInfo | None] | None = None,
        model_path_resolver: Callable[[str], Any] | None = None,
    ) -> None:
        self.capture_service = capture_service
        self.registry = registry or YOLOBackendRegistry()
        self.window_info_provider = window_info_provider
        self.model_path_resolver = model_path_resolver
        self.last_execution: YOLOHostExecution | None = None

    def backend_manifest(self) -> dict[str, Any]:
        return self.registry.manifest()

    def execute(self, request: YOLOBackendRequest, _node: Any = None, _plan: Any = None) -> YOLOBackendResult:
        return self.execute_with_preview(request).backend_result

    def execute_with_preview(self, request: YOLOBackendRequest) -> YOLOHostExecution:
        model_path = str(request.model.get("path", "") or "").strip()
        if model_path and callable(self.model_path_resolver):
            resolved = self.model_path_resolver(model_path)
            request = replace(request, model={**dict(request.model or {}), "path": str(resolved)})
        region = dict(request.region or {})
        width = int(region.get("width", 0) or 0)
        height = int(region.get("height", 0) or 0)
        if width <= 0 or height <= 0:
            result = YOLOBackendResult(
                ok=False,
                backend_id=str(request.backend_id or "auto"),
                model_id=str(request.model.get("path", "") or ""),
                detail="invalid_region: YOLO requires a positive explicit region",
                raw={"error_code": "invalid_region", "request": request.to_dict()},
            )
            execution = YOLOHostExecution(False, result, error_code="invalid_region", detail=result.detail, backend_manifest=self.backend_manifest())
            self.last_execution = execution
            return execution

        capture_value = self._capture_value(request)
        window_info = self.window_info_provider() if callable(self.window_info_provider) else None
        capture = self.capture_service.capture_from_source_resource(
            str(request.capture_source.get("resource_id", "") or f"yolo:{request.node_id}"),
            capture_value,
            window_info=window_info,
        )
        if not capture.ok or capture.pixmap is None or capture.pixmap.isNull():
            result = YOLOBackendResult(
                ok=False,
                backend_id=str(request.backend_id or "auto"),
                model_id=str(request.model.get("path", "") or ""),
                detail=f"capture_failed: {capture.error or 'capture pixmap unavailable'}",
                raw={
                    "error_code": "capture_failed",
                    "capture": self._capture_manifest(capture),
                    "request": request.to_dict(),
                    "bridge_contract": YOLO_HOST_CAPTURE_BRIDGE_CONTRACT,
                },
            )
            execution = YOLOHostExecution(False, result, capture_result=capture, error_code="capture_failed", detail=result.detail, backend_manifest=self.backend_manifest())
            self.last_execution = execution
            return execution

        png_bytes = self._pixmap_png_bytes(capture.pixmap)
        if not png_bytes:
            result = YOLOBackendResult(
                ok=False,
                backend_id=str(request.backend_id or "auto"),
                model_id=str(request.model.get("path", "") or ""),
                detail="frame_encode_failed: QPixmap could not be encoded as PNG",
                raw={"error_code": "frame_encode_failed", "capture": self._capture_manifest(capture)},
            )
            execution = YOLOHostExecution(False, result, capture_result=capture, error_code="frame_encode_failed", detail=result.detail, backend_manifest=self.backend_manifest())
            self.last_execution = execution
            return execution

        coordinate_space = str(region.get("coordinate_space", capture.coordinate_space or request.coordinate_space or "screen") or "screen")
        frame = YOLOImageFrame(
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
                "bridge_contract": YOLO_HOST_CAPTURE_BRIDGE_CONTRACT,
                "capture_policy": str(capture.capture_policy or ""),
                "occlusion_risk": str(capture.occlusion_risk or ""),
                "capture_region": list(capture.region) if capture.region else [],
                "dpi_scale": capture.dpi_scale,
            },
        )
        result = self.registry.execute(str(request.backend_id or "auto"), frame, request)
        result.raw = dict(result.raw or {})
        result.raw.update({
            "bridge_contract": YOLO_HOST_CAPTURE_BRIDGE_CONTRACT,
            "ui_preview_contract": YOLO_UI_PREVIEW_CONTRACT,
            "capture": self._capture_manifest(capture),
            "bounded_frame": frame.manifest(),
            "image_persisted": False,
            "blueprint_contains_image": False,
            "runtime_plan_contains_image": False,
            "model_object_serialized": False,
        })
        annotated = self._annotate(capture.pixmap, result, frame)
        error_code = str(result.raw.get("error_code", "") or "")
        execution = YOLOHostExecution(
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

    def _capture_value(self, request: YOLOBackendRequest) -> dict[str, Any]:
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
            "region_space": str(region.get("coordinate_space", request.coordinate_space or "screen") or "screen"),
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
    def _annotate(pixmap: QPixmap, result: YOLOBackendResult, frame: YOLOImageFrame) -> QPixmap:
        annotated = QPixmap(pixmap)
        if annotated.isNull():
            return annotated
        painter = QPainter(annotated)
        try:
            pen = QPen(QColor("#22c55e") if result.ok else QColor("#ef4444"))
            pen.setWidth(2)
            painter.setPen(pen)
            for item in list(result.detections or [])[:300]:
                if not isinstance(item, dict):
                    continue
                box = item.get("box", {}) if isinstance(item.get("box"), dict) else {}
                space = str(item.get("coordinate_space", "region") or "region")
                x = int(box.get("x", box.get("left", 0)) or 0)
                y = int(box.get("y", box.get("top", 0)) or 0)
                if space not in {"region", "capture", "local"}:
                    x -= int(frame.origin_x)
                    y -= int(frame.origin_y)
                w = int(box.get("width", 0) or 0)
                h = int(box.get("height", 0) or 0)
                if w > 0 and h > 0:
                    painter.drawRect(x, y, w, h)
        finally:
            painter.end()
        return annotated


__all__ = [
    "YOLO_HOST_CAPTURE_BRIDGE_CONTRACT",
    "YOLO_UI_PREVIEW_CONTRACT",
    "YOLOHostExecution",
    "YOLOHostService",
]
