from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

from dataclasses import dataclass
import platform
from typing import Iterable


@dataclass(frozen=True)
class RectInfo:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    def to_tuple(self) -> tuple[int, int, int, int]:
        return (self.left, self.top, self.right, self.bottom)

    def to_xywh(self) -> tuple[int, int, int, int]:
        return (self.left, self.top, self.width, self.height)

    def summary(self) -> str:
        return f"({self.left}, {self.top}) - ({self.right}, {self.bottom})  {self.width}x{self.height}"


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    rect: RectInfo
    client_rect: RectInfo | None = None
    class_name: str = ""
    extended_frame_rect: RectInfo | None = None
    dpi: int = 96
    process_id: int = 0
    process_executable: str = ""

    @property
    def dpi_scale(self) -> float:
        return max(1, int(self.dpi or 96)) / 96.0

    @property
    def hwnd_hex(self) -> str:
        return f"0x{self.hwnd:X}"

    def display_label(self) -> str:
        title = self.title.strip() or "<no title>"
        class_part = f" / {self.class_name}" if self.class_name else ""
        return f"{title}{class_part}  [{self.hwnd_hex}]"

    def summary_lines(self) -> list[str]:
        lines = [
            f"标题      : {self.title or '<no title>'}",
            f"HWND      : {self.hwnd_hex}",
        ]
        if self.class_name:
            lines.append(f"类名      : {self.class_name}")
        if self.process_id:
            lines.append(f"PID       : {self.process_id}")
        if self.process_executable:
            lines.append(f"进程      : {self.process_executable}")
        lines.append(f"窗口矩形  : {self.rect.summary()}")
        if self.client_rect:
            lines.append(f"客户区矩形: {self.client_rect.summary()}")
        else:
            lines.append("客户区矩形: <unavailable>")
        if self.extended_frame_rect:
            lines.append(f"可见框矩形: {self.extended_frame_rect.summary()}")
        lines.append(f"窗口 DPI  : {int(self.dpi or 96)} ({self.dpi_scale:.3f}x)")
        return lines


class WindowService:
    """Small cross-platform wrapper around native window enumeration.

    V4.12.0 only needs a UI-facing foundation. On Windows it enumerates visible
    titled windows through user32. On other platforms it returns an empty list
    instead of failing, so CLI smoke tests and non-Windows development remain
    stable.
    """

    def __init__(self) -> None:
        self.platform_name = platform.system().lower()

    @property
    def is_windows(self) -> bool:
        return self.platform_name == "windows"

    def list_windows(
        self,
        *,
        exclude_hwnds: Iterable[int] | None = None,
        include_noise: bool = False,
    ) -> list[WindowInfo]:
        """Return visible desktop windows that are useful for binding.

        By default this filters out shell/desktop windows, overlays, tool
        windows, cloaked windows and tiny helper windows. Use
        include_noise=True for troubleshooting when a special target is hidden
        by the default bindable-window filter; this diagnostic mode also retains
        visible untitled top-level windows so they can be explicitly selected.
        """
        if not self.is_windows:
            return []
        return self._list_windows_win32(
            exclude_hwnds=set(exclude_hwnds or []),
            include_noise=include_noise,
        )

    def foreground_window(self) -> WindowInfo | None:
        if not self.is_windows:
            return None
        try:
            import ctypes

            hwnd = int(ctypes.windll.user32.GetForegroundWindow())
        except Exception:
            return None
        if not hwnd:
            return None
        return self.window_info(hwnd)

    def window_info(self, hwnd: int) -> WindowInfo | None:
        if not self.is_windows or not hwnd:
            return None
        return self._window_info_win32(int(hwnd))

    def window_at_physical_point(self, x: int, y: int) -> int:
        """Get the top-level window that would receive a pointer at this pixel."""
        if not self.is_windows:
            return 0
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        window_from_point = user32.WindowFromPhysicalPoint
        window_from_point.argtypes = (wintypes.POINT,)
        window_from_point.restype = wintypes.HWND
        get_ancestor = user32.GetAncestor
        get_ancestor.argtypes = (wintypes.HWND, wintypes.UINT)
        get_ancestor.restype = wintypes.HWND
        hwnd = window_from_point(wintypes.POINT(x, y))
        return int(get_ancestor(hwnd, 2) or 0)  # GA_ROOT

    def is_window_minimized(self, hwnd: int) -> bool:
        """Return whether a live Win32 target is currently minimized.

        CaptureSource uses this as a lifecycle fact only; it does not wait for
        restore or silently rebind another HWND in the same product run.
        """
        if not self.is_windows or not hwnd:
            return False
        try:
            import ctypes

            return bool(ctypes.windll.user32.IsIconic(int(hwnd)))
        except Exception:
            return False

    def capture_target_health(self, hwnd: int) -> dict[str, int | bool]:
        """Return the minimal live facts required by CaptureSource.

        This deliberately avoids the heavyweight ``window_info`` path, which
        also resolves title, class, DWM bounds, DPI and process identity.  A
        capture cycle only needs to fail closed when the exact HWND is gone,
        minimized or has no usable client area.  The result is read-only and
        never rebinds or restores a window.
        """
        if not self.is_windows or not hwnd:
            return {"supported": False, "exists": False, "minimized": False, "client_width": 0, "client_height": 0}
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            exists = bool(user32.IsWindow(int(hwnd)))
            minimized = bool(user32.IsIconic(int(hwnd))) if exists else False
            width = height = 0
            if exists:
                client = wintypes.RECT()
                if bool(user32.GetClientRect(int(hwnd), ctypes.byref(client))):
                    width = max(0, int(client.right) - int(client.left))
                    height = max(0, int(client.bottom) - int(client.top))
            return {
                "supported": True,
                "exists": exists,
                "minimized": minimized,
                "client_width": width,
                "client_height": height,
            }
        except Exception:
            return {"supported": False, "exists": False, "minimized": False, "client_width": 0, "client_height": 0}

    @observe_background_work('services.window_service.WindowService._list_windows_win32', counter='window_enumeration_calls')
    def _list_windows_win32(self, *, exclude_hwnds: set[int], include_noise: bool = False) -> list[WindowInfo]:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        windows: list[WindowInfo] = []

        EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd: int, lparam: int) -> bool:
            hwnd_int = int(hwnd)
            if hwnd_int in exclude_hwnds:
                return True
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                info = self._window_info_win32(hwnd_int)
                if not self._enumerated_window_candidate_allowed(
                    hwnd_int,
                    info,
                    include_noise=include_noise,
                ):
                    return True
                windows.append(info)
            except Exception:
                return True
            return True

        user32.EnumWindows(EnumWindowsProc(callback), 0)
        windows.sort(key=lambda item: ((item.title or "").casefold(), (item.class_name or "").casefold(), int(item.hwnd)))
        return windows

    def _enumerated_window_candidate_allowed(
        self,
        hwnd: int,
        info: WindowInfo | None,
        *,
        include_noise: bool,
    ) -> bool:
        """Apply bind-dialog filtering without making a title a hard identity requirement.

        ``include_noise=True`` is the explicit troubleshooting/product-selection
        surface.  It therefore keeps visible, usable *untitled* top-level windows
        as well as titled tool/special windows.  The normal list remains
        conservative and still requires a title plus the existing bindable-window
        heuristics.  This keeps HWND merely an ephemeral selection handle; durable
        identity is still formed later by ProductWindowTargetAuthority from stable
        title/class/executable criteria and ambiguity remains fail-closed.
        """

        if info is None or int(getattr(info, "hwnd", 0) or 0) != int(hwnd):
            return False
        rect = getattr(info, "rect", None)
        if rect is None or int(getattr(rect, "width", 0)) <= 0 or int(getattr(rect, "height", 0)) <= 0:
            return False
        if include_noise:
            return True
        if not str(getattr(info, "title", "") or "").strip():
            return False
        return bool(self._is_bindable_window_win32(int(hwnd), info))


    def _is_bindable_window_win32(self, hwnd: int, info: WindowInfo) -> bool:
        """Heuristic filter for windows that are reasonable automation targets.

        EnumWindows returns many implementation details: desktop shell windows,
        game overlays, tool windows, tooltip/saved-bits helpers and hidden UWP
        surfaces. These are technically HWNDs, but they are usually bad binding
        targets and make the dialog noisy. Keep this conservative and expose
        include_noise=True for troubleshooting special cases.
        """
        import ctypes

        user32 = ctypes.windll.user32

        title = (info.title or "").strip()
        title_lower = title.casefold()
        class_name = (info.class_name or "").strip()
        class_lower = class_name.casefold()

        if not title:
            return False

        if title_lower in {"program manager"}:
            return False

        excluded_exact_classes = {
            "progman",
            "workerw",
            "shell_traywnd",
            "shell_secondarytraywnd",
            "dv2controlhost",
            "msctfime ui",
            "ime",
            "sysshadow",
            "tooltips_class32",
        }
        if class_lower in excluded_exact_classes:
            return False

        excluded_class_fragments = (
            "cef-osc-widget",      # NVIDIA overlay widgets
            "toolsavebits",        # Qt saved-bits helper surfaces
            "dropdown",            # Combo/list popup helpers
            "popuphost",           # UWP/XAML popups
            "applicationframeinputsinkwindow",
        )
        if any(fragment in class_lower for fragment in excluded_class_fragments):
            return False

        excluded_title_fragments = (
            "nvidia geforce overlay",
        )
        if any(fragment in title_lower for fragment in excluded_title_fragments):
            return False

        # Avoid tiny helper windows. Real automation targets should expose a
        # usable client area.
        if info.rect.width < 160 or info.rect.height < 120:
            return False
        if info.client_rect is None:
            return False
        if info.client_rect.width < 80 or info.client_rect.height < 60:
            return False

        try:
            if bool(user32.IsIconic(hwnd)):
                return False
        except Exception:
            pass

        # Exclude cloaked windows such as hidden UWP surfaces. DWM may be
        # unavailable in some contexts; failing open keeps compatibility.
        try:
            dwmapi = ctypes.windll.dwmapi
            cloaked = ctypes.c_int(0)
            DWMWA_CLOAKED = 14
            if dwmapi.DwmGetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(DWMWA_CLOAKED),
                ctypes.byref(cloaked),
                ctypes.sizeof(cloaked),
            ) == 0 and cloaked.value:
                return False
        except Exception:
            pass

        try:
            GWL_EXSTYLE = -20
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_APPWINDOW = 0x00040000
            GW_OWNER = 4
            get_long_ptr = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
            ex_style = int(get_long_ptr(ctypes.c_void_p(hwnd), GWL_EXSTYLE))
            if ex_style & WS_EX_TOOLWINDOW:
                return False
            owner = int(user32.GetWindow(ctypes.c_void_p(hwnd), GW_OWNER))
            if owner and not (ex_style & WS_EX_APPWINDOW):
                return False
        except Exception:
            pass

        return True

    def _window_info_win32(self, hwnd: int) -> WindowInfo | None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32

        try:
            title_length = user32.GetWindowTextLengthW(hwnd)
            title_buffer = ctypes.create_unicode_buffer(max(1, title_length + 1))
            user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))
            title = title_buffer.value

            class_buffer = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, class_buffer, len(class_buffer))
            class_name = class_buffer.value

            rect_raw = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect_raw)):
                return None
            rect = RectInfo(int(rect_raw.left), int(rect_raw.top), int(rect_raw.right), int(rect_raw.bottom))

            client_rect = self._client_rect_win32(hwnd)
            extended_frame_rect = self._extended_frame_rect_win32(hwnd)
            dpi = self._dpi_for_window_win32(hwnd)
            process_id, process_executable = self._process_identity_win32(hwnd)
            return WindowInfo(
                hwnd=int(hwnd),
                title=title,
                rect=rect,
                client_rect=client_rect,
                class_name=class_name,
                extended_frame_rect=extended_frame_rect,
                dpi=dpi,
                process_id=process_id,
                process_executable=process_executable,
            )
        except Exception:
            return None


    def _process_identity_win32(self, hwnd: int) -> tuple[int, str]:
        """Return PID and executable path for one live HWND when available.

        This is read-only window identity used by WindowBinding and Desktop
        Operator resolution. Failure is represented as ``(0, "")`` and never
        changes whether the window itself is enumerable.
        """
        import ctypes
        from ctypes import wintypes

        try:
            pid = wintypes.DWORD(0)
            ctypes.windll.user32.GetWindowThreadProcessId(
                ctypes.c_void_p(int(hwnd)), ctypes.byref(pid)
            )
            process_id = int(pid.value or 0)
            if not process_id:
                return 0, ""
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, process_id
            )
            if not handle:
                return process_id, ""
            try:
                size = wintypes.DWORD(32768)
                buffer = ctypes.create_unicode_buffer(size.value)
                getter = getattr(ctypes.windll.kernel32, "QueryFullProcessImageNameW", None)
                if getter is None or not getter(handle, 0, buffer, ctypes.byref(size)):
                    return process_id, ""
                return process_id, buffer.value
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            return 0, ""


    def _extended_frame_rect_win32(self, hwnd: int) -> RectInfo | None:
        """Return DWM visible frame bounds in physical screen coordinates.

        GetWindowRect may include invisible resize borders. Windows Graphics
        Capture commonly exposes the DWM-visible capture-item surface instead,
        so this rectangle is the correct live mapping anchor when available.
        """
        import ctypes
        from ctypes import wintypes

        try:
            dwmapi = ctypes.windll.dwmapi
            rect_raw = wintypes.RECT()
            DWMWA_EXTENDED_FRAME_BOUNDS = 9
            result = dwmapi.DwmGetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(DWMWA_EXTENDED_FRAME_BOUNDS),
                ctypes.byref(rect_raw),
                ctypes.sizeof(rect_raw),
            )
            if result != 0:
                return None
            rect = RectInfo(int(rect_raw.left), int(rect_raw.top), int(rect_raw.right), int(rect_raw.bottom))
            return rect if rect.width > 0 and rect.height > 0 else None
        except Exception:
            return None

    def _dpi_for_window_win32(self, hwnd: int) -> int:
        import ctypes

        try:
            getter = getattr(ctypes.windll.user32, "GetDpiForWindow", None)
            if getter is not None:
                value = int(getter(ctypes.c_void_p(hwnd)))
                if value > 0:
                    return value
        except Exception:
            pass
        return 96

    def _client_rect_win32(self, hwnd: int) -> RectInfo | None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        try:
            client = wintypes.RECT()
            if not user32.GetClientRect(hwnd, ctypes.byref(client)):
                return None

            top_left = wintypes.POINT(int(client.left), int(client.top))
            bottom_right = wintypes.POINT(int(client.right), int(client.bottom))
            if not user32.ClientToScreen(hwnd, ctypes.byref(top_left)):
                return None
            if not user32.ClientToScreen(hwnd, ctypes.byref(bottom_right)):
                return None
            return RectInfo(int(top_left.x), int(top_left.y), int(bottom_right.x), int(bottom_right.y))
        except Exception:
            return None
