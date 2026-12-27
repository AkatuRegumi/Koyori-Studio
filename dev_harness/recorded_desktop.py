"""Recorded Windows surfaces shared by developer qualification scenarios."""
from dataclasses import replace
from io import BytesIO
import sys
from types import SimpleNamespace

import numpy as np
from PIL import Image

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_LIVE_AUTO, CanonicalApplicationRunRequest, CanonicalApplicationRunService,
)
from automation_studio.player1_physical_activity import Player1PhysicalActivityService
from automation_studio.runtime_adapters import OCRBackendRegistry, OCRBackendStatus
from automation_studio.runtime_plan.headless_screen_capture import ScreenMssHeadlessCaptureProvider
from automation_studio.runtime_plan.ocr_runtime import OCRBackendResult
from automation_studio.services.window_service import RectInfo, WindowInfo


class RecordedActivityBackend:
    supported = True

    def __init__(self, *, ready: bool = True) -> None:
        self.ready = ready
        self.physical = None
        self.injected = None
        self.closed = False

    def start(self, physical_callback, injected_callback) -> bool:
        self.physical = physical_callback
        self.injected = injected_callback
        return bool(self.ready)

    def emit_physical(self, kind: str) -> None:
        assert self.physical is not None
        self.physical(kind)

    def emit_injected(self, kind: str) -> None:
        assert self.injected is not None
        self.injected(kind)

    def close(self, *, timeout_s: float = 1.0) -> None:
        self.closed = True

    def diagnostics(self) -> dict:
        return {
            "backend": "fake_low_level_hooks",
            "supported": True,
            "ready": bool(self.ready),
            "keyboard_hook_installed": bool(self.ready),
            "mouse_hook_installed": bool(self.ready),
            "hook_thread_alive": bool(self.ready and not self.closed),
            "last_error": "" if self.ready else "FAKE_HOOK_NOT_READY",
            "noninjected_only_for_player1": True,
        }


class Desktop:
    def __init__(self, monkeypatch):
        self.screen = ScreenMssHeadlessCaptureProvider()
        self.monitors = [self.rect(-1920, 3840), self.rect(0, 1920), self.rect(-1920, 1920)]
        self.grabs = []
        self.events = []
        self.activity = RecordedActivityBackend()
        self.takeover = ""
        self.fail_release = False
        self.dpi = 144
        self.pointer = None
        self.marker_shift = 0
        self.options = []
        self.screen._mss_module = SimpleNamespace(mss=lambda: self)
        monkeypatch.setattr(self.screen, "_monitor_identity", self.monitor_identity)
        monkeypatch.setitem(sys.modules, "pyautogui", SimpleNamespace(
            FAILSAFE=True, PAUSE=0.0, failSafeCheck=lambda: None, moveTo=self.move_to,
            click=lambda x, y, **kwargs: self.events.append(("click", x, y, kwargs["clicks"])),
            scroll=lambda amount: self.events.append(("scroll", self.pointer, amount)),
            mouseDown=self.mouse_down,
            mouseUp=lambda button, **_: self.events.append(("up", button)),
            keyDown=lambda key: self.events.append(("key_down", key)),
            keyUp=lambda key: self.events.append(("key_up", key)),
            hotkey=lambda *keys: self.events.append(("chord", keys)),
        ))
        monkeypatch.setattr("automation_studio.services.input_service._send_windows_unicode_units",
                            lambda units: self.events.append(("text", units[0])) or len(units) * 2)
        monkeypatch.setattr("automation_studio.services.input_service._send_windows_mouse_buttons",
                            self.send_mouse_buttons)
        monkeypatch.setattr("automation_studio.services.input_service._move_windows_physical_pointer",
                            self.move_to)
        monkeypatch.setattr("automation_studio.services.input_service._move_windows_sendinput_pointer",
                            self.sendinput_move_to)

    def sendinput_move_to(self, x, y, *, relative, check):
        check()
        self.move_to(x, y)
        return x, y

    @staticmethod
    def rect(left, width):
        return {"left": left, "top": 0, "width": width, "height": 1080}

    def monitor_identity(self, bounds):
        return {"device": "left" if bounds[0] < 0 else "primary", "handle": 2 if bounds[0] < 0 else 1,
                "dpi": [self.dpi, self.dpi] if bounds[0] < 0 else [96, 96]}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def grab(self, monitor):
        self.grabs.append(dict(monitor))
        pixels = np.zeros((monitor["height"], monitor["width"], 4), dtype=np.uint8)
        x = -100 - monitor["left"] + self.marker_shift
        pixels[30:40, x:x + 10] = (10, 10, 245, 255)
        pixels[50:60, x - 50:x - 40] = (10, 245, 10, 255)
        return SimpleNamespace(width=monitor["width"], height=monitor["height"], bgra=pixels.tobytes())

    def move_to(self, x, y, **_kwargs):
        self.pointer = (x, y)
        self.events.append(("move", x, y))
        self.activity.emit_injected("mouse")

    def mouse_down(self, button, **_kwargs):
        self.events.append(("down", button))
        if self.takeover:
            self.activity.emit_physical(self.takeover)
        else:
            self.activity.emit_injected("mouse")

    def send_mouse_buttons(self, button, phases, _metadata):
        for phase in phases:
            if phase == 0:
                self.mouse_down(button)
            else:
                self.events.append(("up_rejected" if self.fail_release else "up", button))
                if self.fail_release:
                    raise OSError("fixture SendInput did not accept mouse up")
                if button == "right":
                    self.marker_shift = 6

    def foreground_window(self):
        return SimpleNamespace(rect=RectInfo(-1910, 5, -5, 900))

    def host(self):
        def factory(**kwargs):
            self.options.append(kwargs)
            return Player1PhysicalActivityService(backend=self.activity, quiet_period_ms=0, **kwargs)
        return CanonicalApplicationRunService(player1_physical_activity_factory=factory)

    def run(self, host, path, *, scope=None):
        return host.run(CanonicalApplicationRunRequest(
            path, execution_scope=scope, execution_mode=APPLICATION_MODE_LIVE_AUTO,
            operator_confirmed_real_input=True, player1_activity_takeover_enabled=False,
        ), services=RuntimeServiceBundle(mss_capture_provider=self.screen, input_window_service=self))


class CrossAppDesktop(Desktop):
    def __init__(self, monkeypatch, *, left=False):
        super().__init__(monkeypatch)
        self.monitors = [
            {"left": x, "top": 0, "width": width, "height": 480}
            for x, width in [(-2560, 5120), (0, 2560), (-2560, 2560)]
        ]
        shift = -2560 if left else 0
        self.windows = {
            101: replace(self.make_window(101, 100 + shift, "ApplicationFrameHost.exe", 144 if left else 96),
                         title="计算器", class_name="ApplicationFrameWindow"),
            202: self.make_window(202, 850 + shift, "Notepad.exe", 144 if left else 96),
        }
        self.foreground = None
        self.minimized = set()
        self.close_notepad = False
        self.minimize_notepad = False
        self.restore_notepad = False
        self.refuse_notepad_activation = False
        self.takeover_at_activation = False
        self.takeover_during_notepad_drag = False
        self.blur_after_observation = False
        self.pointer_occluded = False
        self.fail_key_up = False
        self.calc = ""
        self.note = ""
        autogui = sys.modules["pyautogui"]
        autogui.press = self.press
        autogui.keyUp = self.key_up
        monkeypatch.setattr("automation_studio.services.input_service._windows_sendinput_scancode_event",
                            self.scancode_key)
        monkeypatch.setattr("automation_studio.services.input_service._activate_foreground_window_bounded", self.activate)
        monkeypatch.setattr("automation_studio.services.input_service._send_windows_unicode_units", self.type_units)

    @staticmethod
    def make_window(hwnd, x, exe, dpi):
        return WindowInfo(hwnd, exe, RectInfo(x, 35, x + 400, 340),
                          RectInfo(x + 5, 50, x + 395, 330), "fixtureWindow",
                          dpi=dpi, process_id=hwnd + 1000, process_executable=exe)

    def list_windows(self, *, include_noise=False):
        if self.restore_notepad:
            self.minimized.discard(202)
            self.restore_notepad = False
        return list(self.windows.values())

    def window_info(self, hwnd):
        if hwnd == 202 and self.minimize_notepad:
            self.minimize_notepad = False
            self.minimized.add(hwnd)
        if hwnd == 202 and self.close_notepad:
            self.close_notepad = False
            original = self.windows.pop(hwnd)
            self.windows[203] = replace(original, hwnd=203, process_id=1203)
            return None
        return self.windows.get(hwnd)

    def is_window_minimized(self, hwnd):
        if hwnd in self.minimized:
            self.restore_notepad = True
            return True
        return False

    def foreground_window(self):
        return self.windows.get(self.foreground)

    def window_at_physical_point(self, _x, _y):
        return 303 if self.pointer_occluded else self.foreground

    def activate(self, hwnd, **_kwargs):
        self.events.append(("activate", hwnd))
        if hwnd == 202 and self.refuse_notepad_activation:
            self.refuse_notepad_activation = False
            return True, ""  # The adapter still has to observe the actual foreground HWND.
        self.foreground = hwnd
        if hwnd != 101 and self.takeover_at_activation:
            self.activity.emit_physical("keyboard")
        if hwnd != 101 and self.takeover_during_notepad_drag:
            self.takeover = "mouse"
        return True, ""

    def grab(self, monitor):
        self.events.append(("capture", self.foreground))
        self.grabs.append(dict(monitor))
        pixels = np.zeros((monitor["height"], monitor["width"], 4), dtype=np.uint8)
        for hwnd, window in self.windows.items():
            left, top, width, height = window.client_rect.to_xywh()
            x = left - monitor["left"]
            if 0 <= x < monitor["width"]:
                pixels[top:top + height, x:x + width] = (
                    int(bool(self.calc if hwnd == 101 else self.note)), 0, 101 if hwnd == 101 else 202, 255,
                )
        return SimpleNamespace(width=monitor["width"], height=monitor["height"], bgra=pixels.tobytes())

    def press(self, key):
        self.events.append(("press", self.foreground, key))
        assert self.foreground == 101
        if key == "enter":
            assert self.calc.endswith("6*7")
            self.calc = "42"
        else:
            self.calc += key

    def key_up(self, key):
        self.events.append(("up_key", self.foreground, key))
        if self.fail_key_up:
            raise OSError("fixture key release failed")

    def scancode_key(self, key, *, key_up):
        self.events.append(("scan_up" if key_up else "scan_down", key))
        self.activity.emit_injected("keyboard")
        if key_up and self.fail_key_up:
            raise RuntimeError("fixture scan-code release failed")
        if not key_up and self.foreground == 101 and key in {"*", "multiply", "esc", "enter", "6", "7"}:
            self.press("*" if key == "multiply" else key)
        return {"normalized_key": key, "key_up": key_up, "sent_count": 1}

    def type_units(self, units):
        assert self.foreground in (202, 203)
        value = "".join(map(chr, units))
        self.events.append(("text", self.foreground, value))
        self.note += value
        return len(units) * 2

    def recognize(self, frame, request):
        expected = self.windows[self.foreground]
        assert (frame.origin_x, frame.origin_y, frame.width, frame.height) == expected.client_rect.to_xywh()
        with Image.open(BytesIO(frame.png_bytes)) as image:
            assert image.getpixel((0, 0))[0] == (101 if self.foreground == 101 else 202)
        text = (self.calc or "0") if self.foreground == 101 else self.note
        self.events.append(("ocr", self.foreground, request.node_id, text))
        if self.blur_after_observation and request.node_id == "notepad_before":
            self.foreground = 101
        return OCRBackendResult(ok=True, text=text, confidence=1.0, backend_id="rapidocr")

    def services(self):
        desktop = self

        class OCR:
            backend_id = "rapidocr"

            def probe(self):
                return OCRBackendStatus(self.backend_id, "Recording OCR", True, "fixture")

            def recognize(self, frame, request):
                return desktop.recognize(frame, request)

        return RuntimeServiceBundle(
            mss_capture_provider=self.screen, capture_window_service=self, input_window_service=self,
            ocr_backend_registry=OCRBackendRegistry([OCR()]),
        )

    def run(self, host, path, *, mode=APPLICATION_MODE_LIVE_AUTO):
        return host.run(CanonicalApplicationRunRequest(
            path, execution_mode=mode, operator_confirmed_real_input=mode == APPLICATION_MODE_LIVE_AUTO,
            skip_wait=True,
        ), services=self.services())
