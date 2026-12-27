from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

from dataclasses import dataclass, field
from datetime import datetime, timezone
from time import perf_counter
from typing import Any, Protocol

from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication, QImage, QPixmap

from automation_studio.services.window_service import RectInfo, WindowInfo


RegionXYWH = tuple[int, int, int, int]


@dataclass(frozen=True)
class CaptureRequest:
    """UI-facing capture request used by the V4.12 capture backend layer."""

    source_type: str = "screen"
    source_id: str = "manual_test"
    backend: str = "screen_qt"
    region: RegionXYWH | None = None
    window_info: WindowInfo | None = None


@dataclass
class CaptureResult:
    """Unified capture result for preview/debug tooling."""

    ok: bool
    source_id: str
    source_type: str
    backend: str
    frame_id: int
    timestamp: str
    final_backend: str = ""
    capture_policy: str = ""
    occlusion_risk: str = ""
    pixmap: QPixmap | None = None
    width: int = 0
    height: int = 0
    region: RegionXYWH | None = None
    coordinate_space: str = "screen"
    hwnd: int | None = None
    window_title: str = ""
    window_rect: RectInfo | None = None
    client_rect: RectInfo | None = None
    dpi_scale: float | None = None
    elapsed_ms: float = 0.0
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    fallback_chain: list[str] = field(default_factory=list)

    def summary_lines(self) -> list[str]:
        lines = [
            f"成功      : {self.ok}",
            f"source_id : {self.source_id}",
            f"截图源    : {self.source_type}",
            f"后端      : {self.backend}",
            f"最终后端  : {self.final_backend or self.backend}",
            f"策略      : {self.capture_policy}" if self.capture_policy else "",
            f"遮挡风险  : {self.occlusion_risk}" if self.occlusion_risk else "",
            f"frame_id  : {self.frame_id}",
            f"timestamp : {self.timestamp}",
            f"坐标空间  : {self.coordinate_space}",
            f"尺寸      : {self.width} x {self.height}",
            f"耗时      : {self.elapsed_ms:.2f} ms",
        ]
        lines = [line for line in lines if line]
        if self.region:
            lines.append(f"区域      : x={self.region[0]} y={self.region[1]} w={self.region[2]} h={self.region[3]}")
        if self.dpi_scale is not None:
            lines.append(f"DPI scale : {self.dpi_scale:.3f}")
        if self.hwnd is not None:
            lines.extend([
                "",
                "绑定窗口",
                f"标题      : {self.window_title or '<no title>'}",
                f"HWND      : 0x{int(self.hwnd):X}",
            ])
            if self.window_rect:
                lines.append(f"窗口矩形  : {self.window_rect.summary()}")
            if self.client_rect:
                lines.append(f"客户区矩形: {self.client_rect.summary()}")
        if self.warnings:
            lines.extend(["", "警告"])
            lines.extend(f"  · {warning}" for warning in self.warnings)
        if self.fallback_chain:
            lines.extend(["", "fallback 链"])
            lines.extend(f"  · {item}" for item in self.fallback_chain)
        if self.error:
            lines.extend(["", f"错误      : {self.error}"])
        return lines


class CaptureBackend(Protocol):
    backend_id: str
    label: str

    def capture(self, request: CaptureRequest, *, frame_id: int) -> CaptureResult:
        ...


def _now_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _screen_dpi_scale() -> float | None:
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return None
    try:
        return float(screen.devicePixelRatio())
    except Exception:
        return None


def _invalid_region(region: RegionXYWH | None) -> str:
    if region is None:
        return ""
    x, y, w, h = [int(v) for v in region]
    if w <= 0 or h <= 0:
        return f"无效区域：x={x} y={y} w={w} h={h}"
    return ""


class ScreenQtBackend:
    backend_id = "screen_qt"
    label = "Qt 全屏截图"

    def capture(self, request: CaptureRequest, *, frame_id: int) -> CaptureResult:
        started = perf_counter()
        warnings: list[str] = []
        try:
            screen = QGuiApplication.primaryScreen()
            if screen is None:
                return CaptureResult(False, request.source_id, request.source_type, self.backend_id, frame_id, _now_timestamp(), elapsed_ms=(perf_counter() - started) * 1000.0, error="QGuiApplication.primaryScreen() returned None.", region=request.region)
            pixmap = screen.grabWindow(0)
            if pixmap.isNull():
                return CaptureResult(False, request.source_id, request.source_type, self.backend_id, frame_id, _now_timestamp(), elapsed_ms=(perf_counter() - started) * 1000.0, error="screen.grabWindow(0) returned a null pixmap.", region=request.region, dpi_scale=_screen_dpi_scale())
            region = request.region
            if region:
                x, y, w, h = [int(v) for v in region]
                if w > 0 and h > 0:
                    pixmap = pixmap.copy(QRect(x, y, w, h))
                else:
                    warnings.append(f"忽略无效区域：x={x} y={y} w={w} h={h}")
            return CaptureResult(True, request.source_id, request.source_type, self.backend_id, frame_id, _now_timestamp(), pixmap=pixmap, width=int(pixmap.width()), height=int(pixmap.height()), elapsed_ms=(perf_counter() - started) * 1000.0, region=region, coordinate_space="screen", dpi_scale=_screen_dpi_scale(), warnings=warnings)
        except Exception as exc:
            return CaptureResult(False, request.source_id, request.source_type, self.backend_id, frame_id, _now_timestamp(), elapsed_ms=(perf_counter() - started) * 1000.0, error=str(exc), region=request.region, dpi_scale=_screen_dpi_scale())


class ScreenMssBackend:
    """MSS based screen capture backend.

    The dependency is optional. If ``mss`` is not installed or cannot capture in
    the current session, the backend returns a normal CaptureResult failure
    instead of breaking the Qt workbench.
    """

    backend_id = "screen_mss"
    label = "MSS 屏幕截图"

    def __init__(self) -> None:
        self._mss_module: Any | None = None
        self._import_error = ""
        try:
            import mss  # type: ignore

            self._mss_module = mss
        except Exception as exc:  # pragma: no cover - depends on optional dep
            self._import_error = str(exc)

    def is_available(self) -> bool:
        return self._mss_module is not None

    def _missing_result(self, request: CaptureRequest, frame_id: int, started: float) -> CaptureResult:
        error = "可选依赖 mss 未安装，无法使用 screen_mss / bound_mss。请安装 mss 后重试。"
        if self._import_error:
            error += f" 原始错误：{self._import_error}"
        return CaptureResult(
            False,
            request.source_id,
            request.source_type,
            self.backend_id,
            frame_id,
            _now_timestamp(),
            elapsed_ms=(perf_counter() - started) * 1000.0,
            error=error,
            region=request.region,
            dpi_scale=_screen_dpi_scale(),
            warnings=["mss backend unavailable"],
        )

    def capture(self, request: CaptureRequest, *, frame_id: int) -> CaptureResult:
        started = perf_counter()
        if self._mss_module is None:
            return self._missing_result(request, frame_id, started)
        invalid = _invalid_region(request.region)
        if invalid:
            return CaptureResult(
                False,
                request.source_id,
                request.source_type,
                self.backend_id,
                frame_id,
                _now_timestamp(),
                elapsed_ms=(perf_counter() - started) * 1000.0,
                error=invalid,
                region=request.region,
                dpi_scale=_screen_dpi_scale(),
            )
        try:
            with self._mss_module.mss() as sct:
                if request.region:
                    x, y, w, h = [int(v) for v in request.region]
                    monitor = {"left": x, "top": y, "width": w, "height": h}
                    region = (x, y, w, h)
                else:
                    # monitors[0] is the full virtual desktop, which matches the
                    # global screen coordinate system used by WindowService.
                    monitor_info = dict(sct.monitors[0])
                    monitor = {
                        "left": int(monitor_info.get("left", 0)),
                        "top": int(monitor_info.get("top", 0)),
                        "width": int(monitor_info.get("width", 0)),
                        "height": int(monitor_info.get("height", 0)),
                    }
                    region = (
                        int(monitor["left"]),
                        int(monitor["top"]),
                        int(monitor["width"]),
                        int(monitor["height"]),
                    )
                shot = sct.grab(monitor)
                # MSS exposes BGRA bytes. PySide6's QImage overload is picky on
                # Windows: passing raw bytes without bytesPerLine can fail even
                # when mss is installed correctly.  Use an explicit stride and
                # detach with copy() so QImage no longer references the MSS buffer.
                width = int(shot.width)
                height = int(shot.height)
                stride = width * 4
                bgra = bytes(shot.bgra)
                image_format = getattr(QImage, "Format_BGRA8888", QImage.Format_RGB32)
                image = QImage(bgra, width, height, stride, image_format).copy()
                pixmap = QPixmap.fromImage(image)
                if pixmap.isNull():
                    return CaptureResult(
                        False,
                        request.source_id,
                        request.source_type,
                        self.backend_id,
                        frame_id,
                        _now_timestamp(),
                        elapsed_ms=(perf_counter() - started) * 1000.0,
                        error="mss 截图已返回数据，但转换为 QPixmap 失败。",
                        region=region,
                        dpi_scale=_screen_dpi_scale(),
                    )
                return CaptureResult(
                    True,
                    request.source_id,
                    request.source_type,
                    self.backend_id,
                    frame_id,
                    _now_timestamp(),
                    pixmap=pixmap,
                    width=int(pixmap.width()),
                    height=int(pixmap.height()),
                    elapsed_ms=(perf_counter() - started) * 1000.0,
                    region=region,
                    coordinate_space="screen",
                    dpi_scale=_screen_dpi_scale(),
                )
        except Exception as exc:
            return CaptureResult(
                False,
                request.source_id,
                request.source_type,
                self.backend_id,
                frame_id,
                _now_timestamp(),
                elapsed_ms=(perf_counter() - started) * 1000.0,
                error=str(exc),
                region=request.region,
                dpi_scale=_screen_dpi_scale(),
            )


class BoundClientCropBackend:
    """Capture a bound window client area by cropping a full screen grab."""

    backend_id = "bound_client_crop"
    label = "绑定窗口客户区裁剪"

    def __init__(self, screen_backend: ScreenQtBackend | None = None) -> None:
        self._screen_backend = screen_backend or ScreenQtBackend()

    def capture(self, request: CaptureRequest, *, frame_id: int) -> CaptureResult:
        window = request.window_info
        if window is None:
            started = perf_counter()
            return CaptureResult(False, request.source_id, request.source_type, self.backend_id, frame_id, _now_timestamp(), elapsed_ms=(perf_counter() - started) * 1000.0, error="没有绑定窗口，无法进行 bound_client_crop 截图。", fallback_chain=["bound_client_crop skipped: no bound window"])
        if window.client_rect is None or window.client_rect.width <= 0 or window.client_rect.height <= 0:
            started = perf_counter()
            return CaptureResult(False, request.source_id, request.source_type, self.backend_id, frame_id, _now_timestamp(), hwnd=window.hwnd, window_title=window.title, window_rect=window.rect, client_rect=window.client_rect, elapsed_ms=(perf_counter() - started) * 1000.0, error="绑定窗口客户区矩形无效。", fallback_chain=["bound_client_crop skipped: invalid client rect"])
        region = window.client_rect.to_xywh()
        result = self._screen_backend.capture(CaptureRequest(source_type="bound_client_crop", source_id=request.source_id, backend="screen_qt", region=region, window_info=window), frame_id=frame_id)
        result.source_type = request.source_type
        result.backend = self.backend_id
        result.coordinate_space = "window_client"
        result.region = region
        result.hwnd = window.hwnd
        result.window_title = window.title
        result.window_rect = window.rect
        result.client_rect = window.client_rect
        result.fallback_chain.append("bound_client_crop -> screen_qt crop")
        return result


class BoundMssBackend:
    """Capture a bound window client area directly with MSS."""

    backend_id = "bound_mss"
    label = "绑定窗口 MSS 客户区截图"

    def __init__(self, screen_mss_backend: ScreenMssBackend | None = None) -> None:
        self._screen_mss_backend = screen_mss_backend or ScreenMssBackend()

    def capture(self, request: CaptureRequest, *, frame_id: int) -> CaptureResult:
        window = request.window_info
        if window is None:
            started = perf_counter()
            return CaptureResult(False, request.source_id, request.source_type, self.backend_id, frame_id, _now_timestamp(), elapsed_ms=(perf_counter() - started) * 1000.0, error="没有绑定窗口，无法进行 bound_mss 截图。", fallback_chain=["bound_mss skipped: no bound window"])
        if window.client_rect is None or window.client_rect.width <= 0 or window.client_rect.height <= 0:
            started = perf_counter()
            return CaptureResult(False, request.source_id, request.source_type, self.backend_id, frame_id, _now_timestamp(), hwnd=window.hwnd, window_title=window.title, window_rect=window.rect, client_rect=window.client_rect, elapsed_ms=(perf_counter() - started) * 1000.0, error="绑定窗口客户区矩形无效。", fallback_chain=["bound_mss skipped: invalid client rect"])
        region = window.client_rect.to_xywh()
        result = self._screen_mss_backend.capture(
            CaptureRequest(source_type="bound_mss", source_id=request.source_id, backend="screen_mss", region=region, window_info=window),
            frame_id=frame_id,
        )
        result.source_type = request.source_type
        result.backend = self.backend_id
        result.coordinate_space = "window_client"
        result.region = region
        result.hwnd = window.hwnd
        result.window_title = window.title
        result.window_rect = window.rect
        result.client_rect = window.client_rect
        result.fallback_chain.append("bound_mss -> screen_mss region grab")
        return result


class BoundPrintWindowBackend:
    """Capture a bound window client area through Win32 PrintWindow.

    PrintWindow is important for some background/window-handle workflows, but
    it is not universally reliable. D3D / hardware accelerated / minimized / or
    permission-mismatched windows may return black or empty images. This backend
    keeps that behavior explicit in CaptureResult warnings instead of hiding it
    behind bound_auto.
    """

    backend_id = "bound_printwindow"
    label = "绑定窗口 PrintWindow 客户区截图"

    def capture(self, request: CaptureRequest, *, frame_id: int) -> CaptureResult:
        started = perf_counter()
        window = request.window_info
        if window is None:
            return CaptureResult(
                False,
                request.source_id,
                request.source_type,
                self.backend_id,
                frame_id,
                _now_timestamp(),
                elapsed_ms=(perf_counter() - started) * 1000.0,
                error="没有绑定窗口，无法进行 bound_printwindow 截图。",
                fallback_chain=["bound_printwindow skipped: no bound window"],
            )
        if window.client_rect is None or window.client_rect.width <= 0 or window.client_rect.height <= 0:
            return CaptureResult(
                False,
                request.source_id,
                request.source_type,
                self.backend_id,
                frame_id,
                _now_timestamp(),
                hwnd=window.hwnd,
                window_title=window.title,
                window_rect=window.rect,
                client_rect=window.client_rect,
                elapsed_ms=(perf_counter() - started) * 1000.0,
                error="绑定窗口客户区矩形无效。",
                fallback_chain=["bound_printwindow skipped: invalid client rect"],
            )
        width = int(window.client_rect.width)
        height = int(window.client_rect.height)
        try:
            import ctypes
            from ctypes import wintypes
        except Exception as exc:  # pragma: no cover - platform dependent
            return CaptureResult(
                False,
                request.source_id,
                request.source_type,
                self.backend_id,
                frame_id,
                _now_timestamp(),
                hwnd=window.hwnd,
                window_title=window.title,
                window_rect=window.rect,
                client_rect=window.client_rect,
                elapsed_ms=(perf_counter() - started) * 1000.0,
                error=f"当前环境无法加载 Win32 ctypes：{exc}",
                region=window.client_rect.to_xywh(),
                dpi_scale=_screen_dpi_scale(),
            )

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        class BITMAPINFO(ctypes.Structure):
            _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        hwnd = int(window.hwnd)
        hdc_window = None
        hdc_mem = None
        hbitmap = None
        old_obj = None
        fallback_chain: list[str] = []
        warnings: list[str] = []
        try:
            hdc_window = user32.GetDC(ctypes.c_void_p(hwnd))
            if not hdc_window:
                raise RuntimeError("GetDC(hwnd) failed.")
            hdc_mem = gdi32.CreateCompatibleDC(ctypes.c_void_p(hdc_window))
            if not hdc_mem:
                raise RuntimeError("CreateCompatibleDC failed.")
            hbitmap = gdi32.CreateCompatibleBitmap(ctypes.c_void_p(hdc_window), width, height)
            if not hbitmap:
                raise RuntimeError("CreateCompatibleBitmap failed.")
            old_obj = gdi32.SelectObject(ctypes.c_void_p(hdc_mem), ctypes.c_void_p(hbitmap))

            # Prefer the modern full-content client render flag, then retry the
            # simpler client-only flag. This is still one backend, not bound_auto:
            # the retry only handles PrintWindow flag compatibility.
            PW_CLIENTONLY = 0x00000001
            PW_RENDERFULLCONTENT = 0x00000002
            attempted_flags = [PW_CLIENTONLY | PW_RENDERFULLCONTENT, PW_CLIENTONLY]
            printed = False
            used_flag = 0
            for flag in attempted_flags:
                fallback_chain.append(f"PrintWindow flag=0x{flag:X}")
                if bool(user32.PrintWindow(ctypes.c_void_p(hwnd), ctypes.c_void_p(hdc_mem), int(flag))):
                    printed = True
                    used_flag = flag
                    break
            if not printed:
                return CaptureResult(
                    False,
                    request.source_id,
                    request.source_type,
                    self.backend_id,
                    frame_id,
                    _now_timestamp(),
                    hwnd=window.hwnd,
                    window_title=window.title,
                    window_rect=window.rect,
                    client_rect=window.client_rect,
                    elapsed_ms=(perf_counter() - started) * 1000.0,
                    error="PrintWindow 返回失败。目标可能不支持 PrintWindow，或存在权限/最小化/硬件加速限制。",
                    region=window.client_rect.to_xywh(),
                    coordinate_space="window_client",
                    dpi_scale=_screen_dpi_scale(),
                    fallback_chain=fallback_chain,
                )
            if used_flag == PW_CLIENTONLY:
                warnings.append("PrintWindow full-content flag failed; fell back to PW_CLIENTONLY.")

            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = width
            # Negative height requests a top-down DIB, which matches Qt image orientation.
            bmi.bmiHeader.biHeight = -height
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = 0  # BI_RGB
            bmi.bmiHeader.biSizeImage = width * height * 4
            buffer = ctypes.create_string_buffer(width * height * 4)
            scan_lines = gdi32.GetDIBits(
                ctypes.c_void_p(hdc_mem),
                ctypes.c_void_p(hbitmap),
                0,
                height,
                buffer,
                ctypes.byref(bmi),
                0,  # DIB_RGB_COLORS
            )
            if int(scan_lines) == 0:
                raise RuntimeError("GetDIBits returned 0 scan lines.")
            bgra = bytes(buffer)
            stride = width * 4
            image_format = getattr(QImage, "Format_BGRA8888", QImage.Format_RGB32)
            image = QImage(bgra, width, height, stride, image_format).copy()
            pixmap = QPixmap.fromImage(image)
            if pixmap.isNull():
                raise RuntimeError("PrintWindow returned pixels, but QPixmap conversion failed.")
            warnings.extend(_image_content_warnings(image, "PrintWindow"))
            return CaptureResult(
                True,
                request.source_id,
                request.source_type,
                self.backend_id,
                frame_id,
                _now_timestamp(),
                pixmap=pixmap,
                width=int(pixmap.width()),
                height=int(pixmap.height()),
                elapsed_ms=(perf_counter() - started) * 1000.0,
                region=window.client_rect.to_xywh(),
                coordinate_space="window_client",
                hwnd=window.hwnd,
                window_title=window.title,
                window_rect=window.rect,
                client_rect=window.client_rect,
                dpi_scale=_screen_dpi_scale(),
                warnings=warnings,
                fallback_chain=fallback_chain,
            )
        except Exception as exc:
            return CaptureResult(
                False,
                request.source_id,
                request.source_type,
                self.backend_id,
                frame_id,
                _now_timestamp(),
                hwnd=window.hwnd,
                window_title=window.title,
                window_rect=window.rect,
                client_rect=window.client_rect,
                elapsed_ms=(perf_counter() - started) * 1000.0,
                error=str(exc),
                region=window.client_rect.to_xywh() if window.client_rect else None,
                coordinate_space="window_client",
                dpi_scale=_screen_dpi_scale(),
                warnings=[
                    "PrintWindow 兼容性取决于目标窗口；D3D/硬件加速/最小化/权限不一致时可能失败或黑图。"
                ],
                fallback_chain=fallback_chain,
            )
        finally:
            try:
                if old_obj and hdc_mem:
                    gdi32.SelectObject(ctypes.c_void_p(hdc_mem), ctypes.c_void_p(old_obj))
            except Exception:
                pass
            try:
                if hbitmap:
                    gdi32.DeleteObject(ctypes.c_void_p(hbitmap))
            except Exception:
                pass
            try:
                if hdc_mem:
                    gdi32.DeleteDC(ctypes.c_void_p(hdc_mem))
            except Exception:
                pass
            try:
                if hdc_window:
                    user32.ReleaseDC(ctypes.c_void_p(hwnd), ctypes.c_void_p(hdc_window))
            except Exception:
                pass


def _image_content_warnings(image: QImage, backend_name: str) -> list[str]:
    """Return lightweight warnings for obviously blank capture results."""
    if image.isNull() or image.width() <= 0 or image.height() <= 0:
        return [f"{backend_name} 返回了空图像。"]
    width = int(image.width())
    height = int(image.height())
    samples: list[int] = []
    steps_x = min(8, max(1, width))
    steps_y = min(8, max(1, height))
    for iy in range(steps_y):
        y = min(height - 1, int((iy + 0.5) * height / steps_y))
        for ix in range(steps_x):
            x = min(width - 1, int((ix + 0.5) * width / steps_x))
            color = image.pixelColor(x, y)
            samples.append(int(0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()))
    if not samples:
        return []
    min_luma = min(samples)
    max_luma = max(samples)
    avg_luma = sum(samples) / len(samples)
    spread = max_luma - min_luma
    warnings: list[str] = []
    if max_luma <= 6:
        warnings.append(f"{backend_name} 结果疑似全黑；常见原因：D3D/硬件加速窗口、最小化窗口、权限不一致或目标不支持 PrintWindow。")
    elif min_luma >= 248 and spread <= 5:
        warnings.append(f"{backend_name} 结果疑似全白/空白；请确认目标窗口内容是否可被该后端捕获。")
    elif spread <= 3:
        warnings.append(f"{backend_name} 结果颜色变化极低，可能是空白/冻结帧。平均亮度={avg_luma:.1f}。")
    return warnings


def _has_blank_capture_warning(result: CaptureResult) -> bool:
    """Return True when a backend produced a technically valid but suspicious frame."""
    if not result.ok:
        return True
    if result.pixmap is None or result.pixmap.isNull() or result.width <= 0 or result.height <= 0:
        return True
    suspicious_keywords = (
        "疑似全黑",
        "疑似全白",
        "空白",
        "冻结帧",
        "颜色变化极低",
        "返回了空图像",
    )
    return any(any(keyword in warning for keyword in suspicious_keywords) for warning in result.warnings)


class BoundAutoBackend:
    """Policy driven bound-window auto capture backend.

    The default quality policy prefers window-content capture first because
    visible-screen backends can be polluted by foreground occlusion.  The fast
    policy exists for foreground / live-preview workflows where throughput is
    more important than background correctness.
    """

    def __init__(self, *, backend_id: str, label: str, policy: str, backends: dict[str, CaptureBackend]) -> None:
        self.backend_id = backend_id
        self.label = label
        self.policy = policy
        self._backends = backends

    def _order(self) -> list[str]:
        if self.policy == "fast":
            return ["bound_mss", "bound_client_crop", "bound_printwindow"]
        return ["bound_printwindow", "bound_mss", "bound_client_crop"]

    def _screen_warning(self, backend_id: str) -> str:
        return (
            f"{backend_id} 来自屏幕可见区域；如果目标窗口被其他窗口遮挡，"
            "截图可能被遮挡内容污染。"
        )

    def capture(self, request: CaptureRequest, *, frame_id: int) -> CaptureResult:
        started = perf_counter()
        order = self._order()
        fallback_chain: list[str] = [f"{self.backend_id} policy={self.policy}"]
        collected_warnings: list[str] = []
        last_result: CaptureResult | None = None
        window = request.window_info
        if window is None:
            return CaptureResult(
                False,
                request.source_id,
                request.source_type,
                self.backend_id,
                frame_id,
                _now_timestamp(),
                elapsed_ms=(perf_counter() - started) * 1000.0,
                error="没有绑定窗口，无法进行 bound_auto 截图。",
                capture_policy=self.policy,
                occlusion_risk="unknown",
                fallback_chain=fallback_chain + ["bound_auto skipped: no bound window"],
            )
        for backend_id in order:
            backend = self._backends.get(backend_id)
            if backend is None:
                fallback_chain.append(f"{backend_id}: backend not registered")
                continue
            attempt_started = perf_counter()
            result = backend.capture(
                CaptureRequest(
                    source_type=backend_id,
                    source_id=request.source_id,
                    backend=backend_id,
                    window_info=window,
                ),
                frame_id=frame_id,
            )
            attempt_ms = (perf_counter() - attempt_started) * 1000.0
            last_result = result
            attempt_summary = f"{backend_id}: {'ok' if result.ok else 'failed'} elapsed={attempt_ms:.2f}ms"
            if result.error:
                attempt_summary += f" error={result.error}"
            if result.warnings:
                attempt_summary += " warnings=" + "; ".join(result.warnings)
            fallback_chain.append(attempt_summary)

            if backend_id in {"bound_mss", "bound_client_crop"}:
                collected_warnings.append(self._screen_warning(backend_id))

            quality_problem = _has_blank_capture_warning(result)
            is_last = backend_id == order[-1]
            if result.ok and (not quality_problem or is_last):
                final_warnings = list(result.warnings)
                final_warnings.extend(w for w in collected_warnings if w not in final_warnings)
                if quality_problem and is_last:
                    final_warnings.append("所有可用后端都未得到更可靠结果，返回最后一次截图结果。")
                result.source_id = request.source_id
                result.source_type = request.source_type
                result.backend = self.backend_id
                result.final_backend = backend_id
                result.capture_policy = self.policy
                result.occlusion_risk = "none/low" if backend_id == "bound_printwindow" else "high"
                result.elapsed_ms = (perf_counter() - started) * 1000.0
                result.warnings = final_warnings
                result.fallback_chain = fallback_chain + list(result.fallback_chain)
                return result
            if result.ok and quality_problem:
                fallback_chain.append(f"{backend_id}: suspicious frame, trying next backend")

        error = "bound_auto 所有后端均失败。"
        if last_result is not None and last_result.error:
            error += f" 最后错误：{last_result.error}"
        return CaptureResult(
            False,
            request.source_id,
            request.source_type,
            self.backend_id,
            frame_id,
            _now_timestamp(),
            hwnd=window.hwnd,
            window_title=window.title,
            window_rect=window.rect,
            client_rect=window.client_rect,
            elapsed_ms=(perf_counter() - started) * 1000.0,
            error=error,
            region=window.client_rect.to_xywh() if window.client_rect else None,
            coordinate_space="window_client",
            dpi_scale=_screen_dpi_scale(),
            capture_policy=self.policy,
            occlusion_risk="unknown",
            warnings=collected_warnings,
            fallback_chain=fallback_chain,
        )


class CaptureService:
    """Small capture backend manager for the Qt workbench."""

    def __init__(self) -> None:
        self._frame_id = 0
        self._screen_backend = ScreenQtBackend()
        self._screen_mss_backend = ScreenMssBackend()
        self._bound_client_crop_backend = BoundClientCropBackend(self._screen_backend)
        self._bound_mss_backend = BoundMssBackend(self._screen_mss_backend)
        self._bound_printwindow_backend = BoundPrintWindowBackend()
        self.backends: dict[str, CaptureBackend] = {
            self._screen_backend.backend_id: self._screen_backend,
            self._screen_mss_backend.backend_id: self._screen_mss_backend,
            self._bound_client_crop_backend.backend_id: self._bound_client_crop_backend,
            self._bound_mss_backend.backend_id: self._bound_mss_backend,
            self._bound_printwindow_backend.backend_id: self._bound_printwindow_backend,
        }
        self.backends["bound_auto"] = BoundAutoBackend(
            backend_id="bound_auto",
            label="绑定窗口自动截图（质量优先）",
            policy="quality",
            backends=self.backends,
        )
        self.backends["bound_auto_fast"] = BoundAutoBackend(
            backend_id="bound_auto_fast",
            label="绑定窗口自动截图（速度优先）",
            policy="fast",
            backends=self.backends,
        )

    def next_frame_id(self) -> int:
        self._frame_id += 1
        return self._frame_id

    def backend_ids(self) -> list[str]:
        return sorted(self.backends.keys())

    def backend_label(self, backend_id: str) -> str:
        backend = self.backends.get(backend_id)
        return getattr(backend, "label", backend_id) if backend is not None else backend_id

    def source_type_ids(self, *, include_node: bool = False) -> list[str]:
        """Project user-facing capture_source IDs from this service registry.

        auto / auto_fast are product routing modes and screen is the stable
        alias for screen_qt. Concrete backend IDs come only from self.backends
        so resource/template/color preview UIs cannot drift from CaptureService.
        """

        values = ["auto", "auto_fast", *sorted(self.backends.keys())]
        if "screen_qt" in self.backends:
            values.append("screen")
        if include_node:
            values.append("node")
        seen: set[str] = set()
        projected: list[str] = []
        for item in values:
            if item and item not in seen:
                seen.add(item)
                projected.append(item)
        return projected

    @observe_background_work('ui_qt.capture_service.CaptureService.capture', counter='capture_calls')
    def capture(self, request: CaptureRequest) -> CaptureResult:
        frame_id = self.next_frame_id()
        backend = self.backends.get(request.backend)
        if backend is None:
            return CaptureResult(False, request.source_id, request.source_type, request.backend, frame_id, _now_timestamp(), error=f"未知截图后端：{request.backend}")
        return backend.capture(request, frame_id=frame_id)

    def capture_screen(self, region: RegionXYWH | None = None, *, backend: str = "screen_qt") -> CaptureResult:
        source_type = "screen_mss" if backend == "screen_mss" else "screen"
        source_id = f"manual_{backend}_test"
        return self.capture(CaptureRequest(source_id=source_id, source_type=source_type, backend=backend, region=region))

    def capture_bound_client(self, window_info: WindowInfo | None, *, backend: str = "bound_client_crop") -> CaptureResult:
        if backend in {"bound_mss", "bound_printwindow", "bound_auto", "bound_auto_fast"}:
            source_type = backend
        else:
            source_type = "bound_client_crop"
        source_id = f"manual_{backend}_test"
        return self.capture(CaptureRequest(source_id=source_id, source_type=source_type, backend=backend, window_info=window_info))

    def _is_bound_backend_id(self, backend_id: str) -> bool:
        return backend_id.startswith("bound_")

    def _effective_region_space(
        self,
        region_space: str,
        *,
        backend: str,
        window_info: WindowInfo | None,
        result: CaptureResult | None = None,
    ) -> str:
        """Resolve capture_source.region_space=auto into a concrete space.

        ``auto`` is intentionally not a fixed synonym for screen.  For bound
        window backends it means window-client coordinates; for screen backends
        it means screen coordinates.  This keeps fullscreen workflows and
        background/window workflows from sharing an ambiguous crop meaning.
        """
        space = (region_space or "auto").strip() or "auto"
        if space != "auto":
            return space
        if result is not None:
            if result.client_rect is not None or result.coordinate_space == "window_client" or self._is_bound_backend_id(result.final_backend or result.backend):
                return "window"
            return "screen"
        if self._is_bound_backend_id(backend) or window_info is not None and backend in {"auto", "auto_fast"}:
            return "window"
        return "screen"

    def capture_from_source_resource(
        self,
        resource_id: str,
        value: dict[str, Any] | None,
        *,
        window_info: WindowInfo | None = None,
    ) -> CaptureResult:
        """Capture using a blueprint_v2 ``capture_source`` resource value.

        V4.12.5 intentionally keeps this as a preview/debug helper.  It does
        not change RuntimePlan semantics yet; it only lets the resource editor
        verify the same CaptureService backend chain used by manual screenshot
        tests.
        """
        value = value if isinstance(value, dict) else {}
        source_type = str(value.get("source_type", "auto") or "auto").strip() or "auto"
        region_space = str(value.get("region_space", "auto") or "auto").strip() or "auto"
        region = self._resource_region_to_xywh(value.get("region"))

        if source_type in {"auto", "auto_fast"}:
            result = self._capture_generic_auto_source(
                resource_id,
                source_type,
                region,
                region_space,
                window_info=window_info,
            )
            result.source_id = resource_id
            result.source_type = source_type
            return result

        backend = self._backend_for_capture_source_type(source_type)
        if backend == "node":
            frame_id = self.next_frame_id()
            return CaptureResult(
                False,
                resource_id,
                source_type,
                "node",
                frame_id,
                _now_timestamp(),
                error="capture_source.source_type=node 需要运行时节点输出，当前资源页测试暂不支持。",
                fallback_chain=["capture_source resource test skipped: node source is runtime-only"],
            )
        if backend not in self.backends:
            frame_id = self.next_frame_id()
            return CaptureResult(
                False,
                resource_id,
                source_type,
                backend,
                frame_id,
                _now_timestamp(),
                error=f"capture_source 使用了未知截图后端：{source_type}",
                fallback_chain=[f"capture_source source_type={source_type}"],
            )

        # Screen sources can crop directly when the region is screen-space.  For
        # other coordinate spaces we first capture the full screen, then apply a
        # local crop below so the diagnostics stay explicit.
        if backend in {"screen_qt", "screen_mss"}:
            effective_space = self._effective_region_space(region_space, backend=backend, window_info=None)
            request_region = region if (region is not None and effective_space == "screen") else None
            result = self.capture(
                CaptureRequest(
                    source_id=resource_id,
                    source_type=source_type,
                    backend=backend,
                    region=request_region,
                    window_info=None,
                )
            )
            if region_space == "auto":
                result.fallback_chain.append(f"capture_source region_space=auto -> {effective_space} for backend={backend}")
            if result.ok and region is not None and request_region is None:
                result = self._apply_capture_source_crop(result, region, effective_space, window_info=None, original_region_space=region_space)
            if region is not None and request_region is not None:
                result.fallback_chain.append(
                    f"capture_source region -> {backend} direct screen crop x={region[0]} y={region[1]} w={region[2]} h={region[3]}"
                )
            result.source_id = resource_id
            result.source_type = source_type
            return result

        # Bound-window sources require an active UI binding.  They capture the
        # full client image first; resource crop is applied afterwards in window
        # / capture coordinates so all bound backends behave consistently.
        result = self.capture(
            CaptureRequest(
                source_id=resource_id,
                source_type=source_type,
                backend=backend,
                region=None,
                window_info=window_info,
            )
        )
        if result.ok and region is not None:
            effective_space = self._effective_region_space(region_space, backend=backend, window_info=window_info, result=result)
            if region_space == "auto":
                result.fallback_chain.append(f"capture_source region_space=auto -> {effective_space} for backend={backend}")
            result = self._apply_capture_source_crop(result, region, effective_space, window_info=window_info, original_region_space=region_space)
        result.source_id = resource_id
        result.source_type = source_type
        return result

    def _capture_generic_auto_source(
        self,
        resource_id: str,
        source_type: str,
        region: RegionXYWH | None,
        region_space: str,
        *,
        window_info: WindowInfo | None,
    ) -> CaptureResult:
        """Capture from generic auto sources that do not require a bound window.

        ``auto`` is the default user-facing source.  It uses bound-window auto
        when a target window is available, but falls back to full-screen capture
        when the user intentionally works with a fullscreen game/app without a
        selected window.  ``auto_fast`` follows the same idea but prefers fast
        visible-screen capture.
        """
        frame_id_hint = self._frame_id + 1
        if window_info is not None:
            backend = "bound_auto_fast" if source_type == "auto_fast" else "bound_auto"
            result = self.capture(
                CaptureRequest(
                    source_id=resource_id,
                    source_type=source_type,
                    backend=backend,
                    region=None,
                    window_info=window_info,
                )
            )
            if result.ok and region is not None:
                effective_space = self._effective_region_space(region_space, backend=backend, window_info=window_info, result=result)
                if region_space == "auto":
                    result.fallback_chain.append(f"capture_source region_space=auto -> {effective_space} for backend={backend}")
                result = self._apply_capture_source_crop(result, region, effective_space, window_info=window_info, original_region_space=region_space)
            result.backend = source_type
            if not result.capture_policy:
                result.capture_policy = "fast" if source_type == "auto_fast" else "quality"
            result.fallback_chain.insert(0, f"{source_type} -> {backend} because bound window is available")
            return result

        # No bound window: this is valid for fullscreen games or desktop-wide
        # workflows.  Prefer MSS for speed if available, then fall back to Qt.
        chain: list[str] = [f"{source_type} no bound window -> screen capture mode"]
        warnings = [
            "capture_source 使用通用 auto 且未绑定窗口，已按全屏截图处理；适合无窗口绑定的全屏游戏/全屏应用。"
        ]
        screen_backends = ["screen_mss", "screen_qt"]
        final_failure: CaptureResult | None = None
        for backend in screen_backends:
            effective_space = self._effective_region_space(region_space, backend=backend, window_info=None)
            request_region = region if (region is not None and effective_space == "screen") else None
            result = self.capture(
                CaptureRequest(
                    source_id=resource_id,
                    source_type=source_type,
                    backend=backend,
                    region=request_region,
                    window_info=None,
                )
            )
            if region_space == "auto":
                result.fallback_chain.append(f"capture_source region_space=auto -> {effective_space} for backend={backend}")
            if result.ok and region is not None and request_region is None:
                result = self._apply_capture_source_crop(result, region, effective_space, window_info=None, original_region_space=region_space)
            if result.ok:
                result.backend = source_type
                result.final_backend = backend
                result.capture_policy = "fast" if source_type == "auto_fast" else "quality"
                result.occlusion_risk = "screen"
                result.warnings = warnings + result.warnings
                result.fallback_chain = chain + [f"{backend} ok"] + result.fallback_chain
                return result
            chain.append(f"{backend} failed: {result.error or 'unknown error'}")
            final_failure = result

        if final_failure is None:
            return CaptureResult(
                False,
                resource_id,
                source_type,
                source_type,
                frame_id_hint,
                _now_timestamp(),
                capture_policy="fast" if source_type == "auto_fast" else "quality",
                error="auto screen capture failed before any backend was attempted.",
                warnings=warnings,
                fallback_chain=chain,
            )
        final_failure.backend = source_type
        final_failure.final_backend = final_failure.final_backend or final_failure.backend
        final_failure.capture_policy = "fast" if source_type == "auto_fast" else "quality"
        final_failure.warnings = warnings + final_failure.warnings
        final_failure.fallback_chain = chain + final_failure.fallback_chain
        return final_failure

    def _backend_for_capture_source_type(self, source_type: str) -> str:
        aliases = {
            "screen": "screen_qt",
            "screen_qt": "screen_qt",
            "screen_mss": "screen_mss",
            "auto": "auto",
            "auto_fast": "auto_fast",
            "bound": "bound_auto",
            "bound_client": "bound_client_crop",
            "bound_client_crop": "bound_client_crop",
            "bound_mss": "bound_mss",
            "bound_printwindow": "bound_printwindow",
            "bound_auto": "bound_auto",
            "bound_auto_fast": "bound_auto_fast",
            "node": "node",
        }
        return aliases.get(source_type, source_type)

    def _resource_region_to_xywh(self, region_value: Any) -> RegionXYWH | None:
        if not isinstance(region_value, dict):
            return None
        try:
            x = int(round(float(region_value.get("x", 0))))
            y = int(round(float(region_value.get("y", 0))))
            w = int(round(float(region_value.get("w", 0))))
            h = int(round(float(region_value.get("h", 0))))
        except Exception:
            return None
        if w <= 0 or h <= 0:
            return None
        return (x, y, w, h)

    def _apply_capture_source_crop(
        self,
        result: CaptureResult,
        region: RegionXYWH,
        region_space: str,
        *,
        window_info: WindowInfo | None,
        original_region_space: str | None = None,
    ) -> CaptureResult:
        if result.pixmap is None or result.pixmap.isNull():
            result.warnings.append("capture_source 已设置裁剪区域，但当前截图没有可裁剪图像。")
            return result
        x, y, w, h = region
        local_x = int(x)
        local_y = int(y)
        space = (region_space or "auto").strip() or "auto"
        original_space = (original_region_space or region_space or "auto").strip() or "auto"

        if space == "screen":
            # Bound-window captures are already client-local.  Convert screen
            # coordinates into client/capture coordinates when possible.
            if result.client_rect is not None:
                local_x = int(x) - int(result.client_rect.left)
                local_y = int(y) - int(result.client_rect.top)
            elif result.region is not None:
                local_x = int(x) - int(result.region[0])
                local_y = int(y) - int(result.region[1])
            else:
                local_x = int(x)
                local_y = int(y)
        elif space in {"window", "window_client", "capture"}:
            local_x = int(x)
            local_y = int(y)
        elif space == "auto":
            # Should normally be resolved before calling this function. Keep a
            # defensive fallback so older call sites remain safe.
            if result.client_rect is not None or result.coordinate_space == "window_client":
                space = "window"
                local_x = int(x)
                local_y = int(y)
            else:
                space = "screen"
                if result.region is not None:
                    local_x = int(x) - int(result.region[0])
                    local_y = int(y) - int(result.region[1])
                else:
                    local_x = int(x)
                    local_y = int(y)
            result.fallback_chain.append(f"capture_source defensive region_space=auto -> {space}")
        else:
            result.warnings.append(f"未知 region_space={space!r}，按截图内坐标处理。")

        crop_rect = QRect(local_x, local_y, int(w), int(h))
        image_rect = QRect(0, 0, result.pixmap.width(), result.pixmap.height())
        clipped = crop_rect.intersected(image_rect)
        if clipped.isEmpty():
            result.ok = False
            result.error = (
                f"capture_source 裁剪区域不在截图范围内："
                f"region_space={region_space} region=x={x} y={y} w={w} h={h} "
                f"local=x={local_x} y={local_y} w={w} h={h} "
                f"image={result.pixmap.width()}x{result.pixmap.height()}"
            )
            result.fallback_chain.append("capture_source crop failed: region outside image")
            return result
        if clipped != crop_rect:
            result.warnings.append(
                "capture_source 裁剪区域超出截图边界，已按可见范围截取。"
            )
        cropped = result.pixmap.copy(clipped)
        result.pixmap = cropped
        result.width = int(cropped.width())
        result.height = int(cropped.height())
        result.region = region
        result.coordinate_space = f"capture_source_crop/{space}"
        result.fallback_chain.append(
            f"capture_source crop region_space={original_space} effective={space} source=({x},{y},{w},{h}) local=({clipped.x()},{clipped.y()},{clipped.width()},{clipped.height()})"
        )
        return result


QtCaptureResult = CaptureResult
QtScreenCaptureService = CaptureService
