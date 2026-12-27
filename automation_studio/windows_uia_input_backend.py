from __future__ import annotations

"""Windows UI Automation OutputTransport backend.

DA3 adds one explicit targeted_os / exact_window provider that resolves the UIA
control under an already-authoritative ActionTarget point and invokes that
control through UI Automation's InvokePattern.  It never moves the physical
cursor, never calls SetForegroundWindow/SetFocus, and never falls back to a
foreground backend.

The core package intentionally remains standard-library-only, so this module
uses a deliberately tiny ctypes COM client rather than adding a process-wide
third-party UIA dependency.  Only the methods needed by the DA3 candidate are
implemented; unsupported controls/actions fail closed.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable
import ctypes
import sys
import time
import uuid

from automation_studio.output_dispatch_lifecycle import (
    DISPATCH_PHASE_ISSUED,
    transition_output_dispatch_lifecycle,
)
from automation_studio.services.input_service import (
    InputBackend,
    InputRequest,
    InputResult,
    _run_dispatch_final_admission,
    _targeted_client_point,
    _window_payload_from_metadata,
)


WINDOWS_UI_AUTOMATION_BACKEND = "windows_ui_automation"
WINDOWS_UI_AUTOMATION_SCHEMA = "windows_ui_automation_dispatch_v0_1"
WINDOWS_UI_AUTOMATION_CONTRACT = (
    "exact_hwnd_nonforeground_uia_invoke_pattern_at_authoritative_target_point_"
    "with_point_root_and_process_scope_v0_1"
)
UIA_INVOKE_PATTERN_ID = 10000
UIA_BUTTON_CONTROL_TYPE_ID = 50000

_CLSID_CUIAUTOMATION = "ff48dba4-60ef-4201-aa87-54103eef594e"
_IID_IUIAUTOMATION = "30cbe57d-d9d0-452a-ab13-7ac5ac4825ee"
_CLSCTX_INPROC_SERVER = 0x1
_COINIT_MULTITHREADED = 0x0
_RPC_E_CHANGED_MODE = -2147417850  # 0x80010106
_GA_ROOT = 2


class WindowsUIAutomationError(RuntimeError):
    pass


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_text(cls, text: str) -> "_GUID":
        value = uuid.UUID(str(text))
        raw = value.bytes_le
        data4 = (ctypes.c_ubyte * 8)(*raw[8:16])
        return cls(
            int.from_bytes(raw[0:4], "little"),
            int.from_bytes(raw[4:6], "little"),
            int.from_bytes(raw[6:8], "little"),
            data4,
        )


@dataclass(frozen=True)
class _UIAInvokeResult:
    root_hwnd: int
    screen_x: int
    screen_y: int
    root_process_id: int
    element_process_id: int
    element_control_type: int
    invoke_pattern_id: int = UIA_INVOKE_PATTERN_ID

    def to_dict(self) -> dict[str, Any]:
        return {
            "root_hwnd": self.root_hwnd,
            "screen_point": {"x": self.screen_x, "y": self.screen_y},
            "root_process_id": self.root_process_id,
            "element_process_id": self.element_process_id,
            "element_control_type": self.element_control_type,
            "invoke_pattern_id": self.invoke_pattern_id,
            "process_scope_verified": self.root_process_id > 0
            and self.root_process_id == self.element_process_id,
            "invoked": True,
        }


def _signed_hresult(value: int) -> int:
    return int(ctypes.c_long(int(value)).value)


def _check_hresult(value: int, operation: str) -> None:
    signed = _signed_hresult(value)
    if signed < 0:
        raise WindowsUIAutomationError(f"{operation} failed HRESULT=0x{int(value) & 0xFFFFFFFF:08X}")


def _com_vtable_entry(pointer: ctypes.c_void_p, index: int) -> int:
    if not pointer or not int(pointer.value or 0):
        raise WindowsUIAutomationError("null COM interface pointer")
    vtable = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    address = int(vtable[int(index)] or 0)
    if not address:
        raise WindowsUIAutomationError(f"null COM vtable entry index={index}")
    return address


def _com_call(pointer: ctypes.c_void_p, index: int, *args: Any, argtypes: tuple[Any, ...] = ()) -> int:
    calltype = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
    fn = calltype(ctypes.c_long, ctypes.c_void_p, *argtypes)(_com_vtable_entry(pointer, index))
    return int(fn(pointer, *args))


def _com_release(pointer: ctypes.c_void_p | None) -> None:
    if pointer is None or not int(getattr(pointer, "value", 0) or 0):
        return
    try:
        calltype = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
        fn = calltype(ctypes.c_ulong, ctypes.c_void_p)(_com_vtable_entry(pointer, 2))
        fn(pointer)
    except Exception:
        # Release is cleanup-only. The primary UIA call already carries the
        # authoritative outcome; cleanup failures must not fabricate success.
        pass


class _WindowsUIAutomationClient:
    """Minimal IUIAutomation COM client used by the DA3 provider.

    Method indexes follow the published IUIAutomation/IUIAutomationElement
    vtable order.  We use only ElementFromHandle, ElementFromPoint,
    Get_CurrentProcessId, Get_CurrentControlType and GetCurrentPattern/Invoke.
    """

    def __init__(self) -> None:
        self._ole32: Any | None = None
        self._automation = ctypes.c_void_p()
        self._co_uninitialize = False

    def __enter__(self) -> "_WindowsUIAutomationClient":
        if sys.platform != "win32":
            raise WindowsUIAutomationError("windows_ui_automation is available only on Windows")
        ole32 = ctypes.OleDLL("ole32", use_last_error=True)
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoUninitialize.argtypes = []
        ole32.CoUninitialize.restype = None
        ole32.CoCreateInstance.argtypes = [
            ctypes.POINTER(_GUID),
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        ole32.CoCreateInstance.restype = ctypes.c_long
        self._ole32 = ole32

        init_hr = int(ole32.CoInitializeEx(None, _COINIT_MULTITHREADED))
        signed_init = _signed_hresult(init_hr)
        if signed_init in (0, 1):  # S_OK / S_FALSE
            self._co_uninitialize = True
        elif signed_init != _RPC_E_CHANGED_MODE:
            _check_hresult(init_hr, "CoInitializeEx")

        clsid = _GUID.from_text(_CLSID_CUIAUTOMATION)
        iid = _GUID.from_text(_IID_IUIAUTOMATION)
        hr = int(
            ole32.CoCreateInstance(
                ctypes.byref(clsid),
                None,
                _CLSCTX_INPROC_SERVER,
                ctypes.byref(iid),
                ctypes.byref(self._automation),
            )
        )
        _check_hresult(hr, "CoCreateInstance(CUIAutomation)")
        if not int(self._automation.value or 0):
            raise WindowsUIAutomationError("CUIAutomation returned null IUIAutomation")
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        _com_release(self._automation)
        self._automation = ctypes.c_void_p()
        if self._co_uninitialize and self._ole32 is not None:
            self._ole32.CoUninitialize()
        self._ole32 = None
        self._co_uninitialize = False

    @staticmethod
    def _element_process_id(element: ctypes.c_void_p) -> int:
        value = ctypes.c_int32(0)
        # IUnknown(0..2), SetFocus=3, GetRuntimeId=4, FindFirst=5,
        # FindAll=6, FindFirstBuildCache=7, FindAllBuildCache=8,
        # BuildUpdatedCache=9, property methods 10..13, pattern methods 14..17,
        # cached parent/children 18..19, CurrentProcessId=20.
        hr = _com_call(
            element,
            20,
            ctypes.byref(value),
            argtypes=(ctypes.POINTER(ctypes.c_int32),),
        )
        _check_hresult(hr, "IUIAutomationElement::get_CurrentProcessId")
        return int(value.value)

    @staticmethod
    def _element_control_type(element: ctypes.c_void_p) -> int:
        value = ctypes.c_int32(0)
        hr = _com_call(
            element,
            21,
            ctypes.byref(value),
            argtypes=(ctypes.POINTER(ctypes.c_int32),),
        )
        _check_hresult(hr, "IUIAutomationElement::get_CurrentControlType")
        return int(value.value)

    def invoke_at_screen_point(self, *, root_hwnd: int, screen_x: int, screen_y: int) -> dict[str, Any]:
        if not int(self._automation.value or 0):
            raise WindowsUIAutomationError("UI Automation client is not initialized")
        from ctypes import wintypes

        root = ctypes.c_void_p()
        target = ctypes.c_void_p()
        pattern = ctypes.c_void_p()
        try:
            # IUIAutomation::ElementFromHandle is vtable index 6 after IUnknown.
            hr = _com_call(
                self._automation,
                6,
                wintypes.HWND(int(root_hwnd)),
                ctypes.byref(root),
                argtypes=(wintypes.HWND, ctypes.POINTER(ctypes.c_void_p)),
            )
            _check_hresult(hr, "IUIAutomation::ElementFromHandle")
            if not int(root.value or 0):
                raise WindowsUIAutomationError("ElementFromHandle returned null root element")

            point = wintypes.POINT(int(screen_x), int(screen_y))
            # IUIAutomation::ElementFromPoint is vtable index 7.
            hr = _com_call(
                self._automation,
                7,
                point,
                ctypes.byref(target),
                argtypes=(wintypes.POINT, ctypes.POINTER(ctypes.c_void_p)),
            )
            _check_hresult(hr, "IUIAutomation::ElementFromPoint")
            if not int(target.value or 0):
                raise WindowsUIAutomationError("ElementFromPoint returned null target element")

            root_pid = self._element_process_id(root)
            target_pid = self._element_process_id(target)
            if root_pid <= 0 or target_pid <= 0 or root_pid != target_pid:
                raise WindowsUIAutomationError(
                    f"UIA target escaped exact-window process scope: root_pid={root_pid} target_pid={target_pid}"
                )
            control_type = self._element_control_type(target)

            # IUIAutomationElement::GetCurrentPattern is vtable index 16.
            hr = _com_call(
                target,
                16,
                ctypes.c_int32(UIA_INVOKE_PATTERN_ID),
                ctypes.byref(pattern),
                argtypes=(ctypes.c_int32, ctypes.POINTER(ctypes.c_void_p)),
            )
            _check_hresult(hr, "IUIAutomationElement::GetCurrentPattern(Invoke)")
            if not int(pattern.value or 0):
                raise WindowsUIAutomationError("UIA target does not expose InvokePattern")

            # IUIAutomationInvokePattern has IUnknown then Invoke at index 3.
            hr = _com_call(pattern, 3, argtypes=())
            _check_hresult(hr, "IUIAutomationInvokePattern::Invoke")
            return _UIAInvokeResult(
                root_hwnd=int(root_hwnd),
                screen_x=int(screen_x),
                screen_y=int(screen_y),
                root_process_id=root_pid,
                element_process_id=target_pid,
                element_control_type=control_type,
            ).to_dict()
        finally:
            _com_release(pattern)
            _com_release(target)
            _com_release(root)


class WindowsUIAutomationInputBackend(InputBackend):
    name = WINDOWS_UI_AUTOMATION_BACKEND
    description = (
        "Exact-window Windows UI Automation background provider. DA3 maps an authoritative "
        "mouse_click ActionTarget to UIA InvokePattern without moving the physical cursor or foregrounding the target."
    )
    dry_run = False
    background = True
    cursor_seized = False
    requires_admin = False
    supports_mouse = True
    supports_keyboard = False
    supports_drag = False
    supports_scroll = False
    supports_text = False
    supports_hotkey = False
    supports_window_handle = True
    requires_foreground = False
    risk_level = "targeted_os_real_input"
    actuation_authority_class = "targeted_os"
    actuation_ownership_domain = "exact_window"
    actuation_target_scope = "exact_window"
    supported_actions = ("mouse_click",)

    def __init__(
        self,
        *,
        uia_client_factory: Callable[[], Any] | None = None,
        user32: Any | None = None,
    ) -> None:
        self._uia_client_factory = uia_client_factory or _WindowsUIAutomationClient
        self._user32 = user32

    def _load_user32(self) -> Any:
        if self._user32 is not None:
            return self._user32
        if sys.platform != "win32":
            raise WindowsUIAutomationError("windows_ui_automation is available only on Windows")
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.IsWindow.argtypes = [wintypes.HWND]
        user32.IsWindow.restype = wintypes.BOOL
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.WindowFromPoint.argtypes = [wintypes.POINT]
        user32.WindowFromPoint.restype = wintypes.HWND
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND
        return user32

    @staticmethod
    def _foreground_hwnd(user32: Any) -> int:
        getter = getattr(user32, "GetForegroundWindow", None)
        if not callable(getter):
            return 0
        try:
            return int(getter() or 0)
        except Exception:
            return 0

    @staticmethod
    def _cursor_position(user32: Any) -> dict[str, int] | None:
        getter = getattr(user32, "GetCursorPos", None)
        if not callable(getter):
            return None
        from ctypes import wintypes

        point = wintypes.POINT()
        try:
            if not getter(ctypes.byref(point)):
                return None
            return {"x": int(point.x), "y": int(point.y)}
        except Exception:
            return None

    @staticmethod
    def _is_window(user32: Any, hwnd: int) -> bool:
        checker = getattr(user32, "IsWindow", None)
        if not callable(checker):
            return int(hwnd or 0) > 0
        try:
            return bool(checker(int(hwnd)))
        except Exception:
            return False

    @staticmethod
    def _point_root_hwnd(user32: Any, screen_x: int, screen_y: int) -> int:
        """Return the top-level HWND physically owning a screen point.

        UIA ElementFromPoint is global.  Process-ID equality alone is not an
        exact-window authority check because one process may own multiple
        top-level windows.  DA3 therefore independently proves that the screen
        point still resolves through Win32 to the already-bound root HWND
        before UIA is allowed to invoke the semantic element.
        """
        window_from_point = getattr(user32, "WindowFromPoint", None)
        get_ancestor = getattr(user32, "GetAncestor", None)
        if not callable(window_from_point) or not callable(get_ancestor):
            return 0
        try:
            from ctypes import wintypes
            leaf = int(window_from_point(wintypes.POINT(int(screen_x), int(screen_y))) or 0)
            if leaf <= 0:
                return 0
            return int(get_ancestor(leaf, _GA_ROOT) or 0)
        except Exception:
            return 0

    def execute(self, request: InputRequest) -> InputResult:
        started = time.perf_counter()
        metadata = dict(request.metadata or {})
        request.metadata = metadata
        root_hwnd = int(request.hwnd or 0)
        requested_xy = (
            {"x": int(request.x), "y": int(request.y)}
            if request.x is not None and request.y is not None
            else None
        )
        dispatch_meta: dict[str, Any] = {
            "schema_version": WINDOWS_UI_AUTOMATION_SCHEMA,
            "contract": WINDOWS_UI_AUTOMATION_CONTRACT,
            "backend_id": self.name,
            "root_hwnd": root_hwnd,
            "action": str(request.action or ""),
            "authority_class": self.actuation_authority_class,
            "ownership_domain": self.actuation_ownership_domain,
            "target_scope": self.actuation_target_scope,
            "background": True,
            "cursor_seized": False,
            "foreground_activation": False,
            "physical_hid": False,
            "fallback": False,
            "invoke_pattern_only": True,
        }
        metadata["windows_ui_automation"] = dispatch_meta
        warnings = [
            "Windows UI Automation invokes the semantic control under the authoritative target point; unsupported/non-UIA controls fail closed."
        ]

        if root_hwnd <= 0:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                hwnd=request.hwnd,
                window_title=request.window_title,
                dry_run=False,
                background=True,
                cursor_seized=False,
                warnings=warnings,
                error="WINDOWS_UIA_EXACT_HWND_REQUIRED",
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )
        if str(request.action or "") not in self.supported_actions:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                hwnd=root_hwnd,
                window_title=request.window_title,
                dry_run=False,
                background=True,
                cursor_seized=False,
                warnings=warnings,
                error=f"WINDOWS_UIA_ACTION_UNSUPPORTED:{request.action}",
                fallback_chain=["windows_ui_automation failed closed; no fallback"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )

        try:
            user32 = self._load_user32()
        except Exception as exc:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                hwnd=root_hwnd,
                window_title=request.window_title,
                dry_run=False,
                background=True,
                cursor_seized=False,
                warnings=warnings,
                error=f"WINDOWS_UIA_UNAVAILABLE:{type(exc).__name__}:{exc}",
                fallback_chain=["windows_ui_automation unavailable; no fallback"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )
        if not self._is_window(user32, root_hwnd):
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                hwnd=root_hwnd,
                window_title=request.window_title,
                dry_run=False,
                background=True,
                cursor_seized=False,
                warnings=warnings,
                error="WINDOWS_UIA_PINNED_WINDOW_DESTROYED",
                fallback_chain=["windows_ui_automation exact-window target unavailable"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )

        cx, cy, transform, transform_warnings, transform_error = _targeted_client_point(
            x=request.x,
            y=request.y,
            coordinate_space=request.coordinate_space,
            metadata=metadata,
        )
        warnings.extend(transform_warnings)
        dispatch_meta["coordinate_transform"] = transform
        if transform_error or cx is None or cy is None:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                requested_xy=requested_xy,
                hwnd=root_hwnd,
                window_title=request.window_title,
                dry_run=False,
                background=True,
                cursor_seized=False,
                warnings=warnings,
                error=f"WINDOWS_UIA_TARGET_UNRESOLVED:{transform_error}",
                fallback_chain=["windows_ui_automation failed closed; no fallback"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )

        window = _window_payload_from_metadata(metadata)
        client_rect = window.get("client_rect") if isinstance(window, dict) else None
        if not isinstance(client_rect, dict):
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                requested_xy=requested_xy,
                resolved_xy={"x": int(cx), "y": int(cy)},
                hwnd=root_hwnd,
                window_title=request.window_title,
                dry_run=False,
                background=True,
                cursor_seized=False,
                warnings=warnings,
                error="WINDOWS_UIA_BOUND_CLIENT_RECT_REQUIRED",
                fallback_chain=["windows_ui_automation failed closed; no fallback"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )
        left = int(client_rect.get("left", 0) or 0)
        top = int(client_rect.get("top", 0) or 0)
        right = int(client_rect.get("right", left) or left)
        bottom = int(client_rect.get("bottom", top) or top)
        width = max(0, right - left)
        height = max(0, bottom - top)
        if int(cx) < 0 or int(cy) < 0 or int(cx) >= width or int(cy) >= height:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                requested_xy=requested_xy,
                resolved_xy={"x": int(cx), "y": int(cy)},
                hwnd=root_hwnd,
                window_title=request.window_title,
                dry_run=False,
                background=True,
                cursor_seized=False,
                warnings=warnings,
                error="WINDOWS_UIA_TARGET_OUTSIDE_BOUND_CLIENT_RECT",
                fallback_chain=["windows_ui_automation refused point outside exact-window client rect"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )
        screen_x = left + int(cx)
        screen_y = top + int(cy)
        dispatch_meta["screen_point"] = {"x": screen_x, "y": screen_y}
        point_root_hwnd = self._point_root_hwnd(user32, screen_x, screen_y)
        dispatch_meta["screen_point_root_hwnd"] = int(point_root_hwnd)
        dispatch_meta["exact_window_point_scope_verified"] = int(point_root_hwnd) == root_hwnd
        if int(point_root_hwnd) != root_hwnd:
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                requested_xy=requested_xy,
                resolved_xy={"x": int(cx), "y": int(cy)},
                button=request.button,
                hwnd=root_hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                background=True,
                dry_run=False,
                warnings=warnings,
                error=(
                    "WINDOWS_UIA_POINT_ESCAPED_EXACT_WINDOW:"
                    f"expected_root={root_hwnd}:actual_root={int(point_root_hwnd)}"
                ),
                fallback_chain=["windows_ui_automation exact-window point scope failed; no fallback"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )

        foreground_before = self._foreground_hwnd(user32)
        cursor_before = self._cursor_position(user32)
        dispatch_meta["foreground_hwnd_before"] = foreground_before
        dispatch_meta["cursor_before"] = cursor_before

        rejection = _run_dispatch_final_admission(request, metadata)
        if rejection is not None:
            reason = str(rejection.get("reason", "final admission rejected") or "final admission rejected")
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                requested_xy=requested_xy,
                resolved_xy={"x": int(cx), "y": int(cy)},
                button=request.button,
                hwnd=root_hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                background=True,
                dry_run=False,
                warnings=[*warnings, "OutputTransport final admission rejected the UIA invoke before issue."],
                error=f"OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:{reason}",
                fallback_chain=["exact pre-issue final admission cancelled dispatch"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )

        try:
            client_context = self._uia_client_factory()
            if hasattr(client_context, "__enter__"):
                with client_context as client:
                    uia_result = client.invoke_at_screen_point(
                        root_hwnd=root_hwnd,
                        screen_x=screen_x,
                        screen_y=screen_y,
                    )
            else:
                uia_result = client_context.invoke_at_screen_point(
                    root_hwnd=root_hwnd,
                    screen_x=screen_x,
                    screen_y=screen_y,
                )
            if not isinstance(uia_result, dict):
                raise WindowsUIAutomationError(
                    f"UIA client returned unsupported result: {type(uia_result).__name__}"
                )
            dispatch_meta["uia_result"] = dict(uia_result)
            if not bool(uia_result.get("invoked", False)):
                raise WindowsUIAutomationError("UIA client did not attest InvokePattern completion")
            if not bool(uia_result.get("process_scope_verified", False)):
                raise WindowsUIAutomationError("UIA client did not attest bound-window process scope")
            transition_output_dispatch_lifecycle(
                metadata,
                DISPATCH_PHASE_ISSUED,
                transport_id=str(metadata.get("output_transport_id", self.name) or self.name),
                action=request.action,
                detail="windows UI Automation InvokePattern returned successfully",
            )
            metadata["input_applied_at_monotonic"] = time.monotonic()
            metadata["input_applied_anchor_contract"] = "windows_uia_invoke_return_v0_1"
        except Exception as exc:
            foreground_after = self._foreground_hwnd(user32)
            cursor_after = self._cursor_position(user32)
            dispatch_meta["foreground_hwnd_after"] = foreground_after
            dispatch_meta["cursor_after"] = cursor_after
            dispatch_meta["target_foreground_not_stolen"] = foreground_after != root_hwnd
            dispatch_meta["cursor_stationary_observation"] = cursor_after == cursor_before
            return InputResult(
                ok=False,
                action=request.action,
                backend=self.name,
                target_mode=request.target_mode or "explicit",
                coordinate_space=request.coordinate_space,
                requested_xy=requested_xy,
                resolved_xy={"x": int(cx), "y": int(cy)},
                button=request.button,
                hwnd=root_hwnd,
                window_title=request.window_title,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                cursor_seized=False,
                background=True,
                dry_run=False,
                warnings=warnings,
                error=f"WINDOWS_UIA_DISPATCH_FAILED:{type(exc).__name__}:{exc}",
                fallback_chain=["windows_ui_automation failed closed; no fallback"],
                timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                metadata=metadata,
            )

        foreground_after = self._foreground_hwnd(user32)
        cursor_after = self._cursor_position(user32)
        dispatch_meta["foreground_hwnd_after"] = foreground_after
        dispatch_meta["cursor_after"] = cursor_after
        dispatch_meta["target_foreground_not_stolen"] = foreground_after != root_hwnd
        dispatch_meta["cursor_stationary_observation"] = cursor_after == cursor_before
        dispatch_meta["ok"] = True
        if foreground_after == root_hwnd:
            warnings.append(
                "target became foreground during UIA invocation; provider itself never requests foreground activation."
            )
        if cursor_before is not None and cursor_after is not None and cursor_after != cursor_before:
            warnings.append(
                "system cursor moved concurrently; windows_ui_automation never requests physical cursor movement."
            )
        return InputResult(
            ok=True,
            action=request.action,
            backend=self.name,
            target_mode=request.target_mode or "explicit",
            coordinate_space=request.coordinate_space,
            requested_xy=requested_xy,
            resolved_xy={"x": int(cx), "y": int(cy)},
            button=request.button,
            hwnd=root_hwnd,
            window_title=request.window_title,
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
            requires_admin=False,
            cursor_seized=False,
            background=True,
            dry_run=False,
            warnings=warnings,
            fallback_chain=["windows_ui_automation exact-window InvokePattern acknowledged"],
            timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            target_space_before=str(request.coordinate_space or "screen"),
            target_space_after="window_client",
            resolved_window=window,
            metadata=metadata,
        )


__all__ = [
    "WINDOWS_UI_AUTOMATION_BACKEND",
    "WINDOWS_UI_AUTOMATION_SCHEMA",
    "WINDOWS_UI_AUTOMATION_CONTRACT",
    "UIA_INVOKE_PATTERN_ID",
    "UIA_BUTTON_CONTROL_TYPE_ID",
    "WindowsUIAutomationError",
    "WindowsUIAutomationInputBackend",
]
