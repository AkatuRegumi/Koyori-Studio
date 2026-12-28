from __future__ import annotations

import sys
import types
from typing import Any

import pytest

import automation_studio.services.input_service as input_mod
from automation_studio.input_backend_registry import BROAD_DESKTOP_ACTIONS
from automation_studio.nodes.builtin import default_registry
from automation_studio.io_transport_resources import (
    OutputTransportResource,
    preflight_output_transport,
)
from automation_studio.services.input_service import InputRequest, InputService


class _FakePyAutoGui(types.ModuleType):
    def __init__(self) -> None:
        super().__init__("pyautogui")
        self.PAUSE = 0.1
        self.FAILSAFE = False
        self.clicks: list[tuple[int, int, int, float, str]] = []
        self.pointer_events: list[tuple[object, ...]] = []
        self.pointer_position = (0, 0)

    def position(self):
        return types.SimpleNamespace(
            x=int(self.pointer_position[0]),
            y=int(self.pointer_position[1]),
        )

    def moveTo(self, x: int, y: int, duration: float = 0.0) -> None:
        self.pointer_events.append(("move", int(x), int(y), float(duration)))

    def mouseDown(self, *, button: str = "left") -> None:
        self.pointer_events.append(("down", str(button)))

    def mouseUp(self, *, button: str = "left") -> None:
        self.pointer_events.append(("up", str(button)))

    def click(
        self,
        x: int,
        y: int,
        *,
        clicks: int = 1,
        interval: float = 0.0,
        button: str = "left",
    ) -> None:
        self.clicks.append((int(x), int(y), int(clicks), float(interval), str(button)))


def _verify(
    hwnd: int,
    *,
    metadata: dict[str, Any],
    phase: str,
) -> tuple[bool, str]:
    activation = metadata.setdefault(
        "foreground_activation",
        {
            "method": "current_foreground_verify_only",
            "activation_attempted": False,
            "activation_api_called": False,
            "activation_apis_called": [],
            "checks": [],
        },
    )
    activation["checks"].append(
        {
            "phase": phase,
            "expected_hwnd": int(hwnd),
            "observed_hwnd": int(hwnd),
            "ok": True,
        }
    )
    activation["ok"] = True
    return True, ""


def _preissue(
    hwnd: int,
    *,
    metadata: dict[str, Any],
) -> tuple[bool, str]:
    metadata["foreground_preissue_check"] = {
        "expected_hwnd": int(hwnd),
        "observed_hwnd": int(hwnd),
        "ok": True,
    }
    return True, ""


def test_current_foreground_pyautogui_truthfully_supports_entire_dnf_action_family(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = InputService()
    spec = service.backend_spec("current_foreground_pyautogui")
    assert spec is not None
    assert spec["actuation_target_scope"] == "exact_window"
    assert spec["foreground_policy"] == "verify_only"
    assert spec["requires_foreground_activation"] is False
    assert spec["supports_mouse"] is True
    assert spec["supports_keyboard"] is True
    assert spec["supports_drag"] is True
    assert spec["supports_scroll"] is True
    assert spec["supports_text"] is True
    assert spec["supports_hotkey"] is True
    assert set(spec["supported_actions"]) == set(BROAD_DESKTOP_ACTIONS) | {"mouse_move_relative"}

    transport = OutputTransportResource(
        transport_id="output_transport",
        backend_id="current_foreground_pyautogui",
        settings={"post_action_pause_ms": 0},
    )
    preflight = preflight_output_transport(
        transport,
        input_service=service,
        actions=(
            "mouse_click",
            "key_press",
            "key_down",
            "key_up",
            "hotkey",
            "type_text",
        ),
        real_requested=True,
        window_binding_present=True,
    )
    assert preflight["backend_id"] == "current_foreground_pyautogui"
    assert preflight["transport_settings_preflight"]["activation_api_called"] is False
    assert preflight["transport_settings_preflight"]["mouse_click_hold_ms"] == 50.0
    assert preflight["transport_settings_preflight"]["broad_desktop_actions"] is True


def test_current_foreground_pyautogui_mouse_click_is_verify_only_and_never_activates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakePyAutoGui()
    sleeps: list[float] = []
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    monkeypatch.setattr(input_mod.time, "sleep", lambda seconds: sleeps.append(float(seconds)))
    monkeypatch.setattr(input_mod, "_current_foreground_verify_only_check", _verify)
    monkeypatch.setattr(input_mod, "_exact_foreground_preissue_check", _preissue)
    monkeypatch.setattr(input_mod, "_run_dispatch_final_admission", lambda *_a, **_k: None)
    monkeypatch.setattr(
        input_mod,
        "_activate_foreground_window_bounded",
        lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError("verify-only backend must not call activation API")
        ),
    )
    monkeypatch.setattr(
        input_mod,
        "resolve_bound_window_target_to_screen",
        lambda **_kwargs: (
            677,
            694,
            "screen",
            {
                "schema_version": "bound_window_target_transform_v1",
                "target_space_before": "screen",
                "target_space_after": "screen",
                "window": {"hwnd": 0x1234, "title": "DNF"},
            },
            [],
            "",
        ),
    )

    result = InputService().execute(
        InputRequest(
            action="mouse_click",
            backend="current_foreground_pyautogui",
            x=677,
            y=694,
            button="left",
            hwnd=0x1234,
            coordinate_space="screen",
            metadata={
                "real_input_confirmed": True,
                "output_transport_id": "output_transport",
                "output_transport_settings": {"post_action_pause_ms": 0},
                "bound_window": {
                    "hwnd": 0x1234,
                    "title": "DNF",
                    "process_id": 0,
                },
            },
        )
    )

    assert result.ok is True
    assert result.backend == "current_foreground_pyautogui"
    assert fake.clicks == []
    assert fake.pointer_events == [
        ("move", 677, 694, 0.0),
        ("down", "left"),
        ("up", "left"),
    ]
    assert sleeps == [0.05]
    assert result.metadata["mouse_click_timing"] == {
        "schema_version": "pyautogui_mouse_click_timing_v0_1",
        "click_count": 1,
        "interval_ms": 0.0,
        "hold_ms": 50.0,
        "hold_source": "backend_default",
        "pre_click_dwell_ms": 0.0,
        "mode": "held_down_up_pulse",
        "release_attempted": True,
        "release_completed": True,
    }
    assert result.metadata["current_foreground_verify_only"]["activation_api_called"] is False
    activation = result.metadata["foreground_activation"]
    assert activation["activation_attempted"] is False
    assert activation["activation_api_called"] is False
    assert activation["checks"][0]["phase"] == "before_final_admission"
    assert result.metadata["foreground_preissue_check"]["ok"] is True
    assert result.metadata["output_dispatch_lifecycle"]["phase"] == "COMPLETED"

def test_current_foreground_pyautogui_stateful_mouse_coordinates_and_terminal_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakePyAutoGui()
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    monkeypatch.setattr(input_mod, "_current_foreground_verify_only_check", _verify)
    monkeypatch.setattr(input_mod, "_exact_foreground_preissue_check", _preissue)
    monkeypatch.setattr(input_mod, "_run_dispatch_final_admission", lambda *_a, **_k: None)

    common_metadata = {
        "real_input_confirmed": True,
        "output_transport_id": "output_transport",
        "output_transport_settings": {
            "post_action_pause_ms": 0,
            "mouse_click_hold_ms": 50,
        },
        "bound_window": {
            "hwnd": 0x1234,
            "title": "Coordinate Target",
            "process_id": 0,
            "client_rect": {
                "left": 100,
                "top": 200,
                "right": 900,
                "bottom": 800,
            },
        },
    }
    service = InputService()

    down = service.execute(
        InputRequest(
            action="mouse_down",
            backend="current_foreground_pyautogui",
            x=17,
            y=23,
            button="left",
            hwnd=0x1234,
            coordinate_space="window_client",
            metadata=dict(common_metadata),
        )
    )
    up_at_target = service.execute(
        InputRequest(
            action="mouse_up",
            backend="current_foreground_pyautogui",
            x=17,
            y=23,
            button="left",
            hwnd=0x1234,
            coordinate_space="window_client",
            metadata=dict(common_metadata),
        )
    )
    down_for_cleanup = service.execute(
        InputRequest(
            action="mouse_down",
            backend="current_foreground_pyautogui",
            x=17,
            y=23,
            button="left",
            hwnd=0x1234,
            coordinate_space="window_client",
            metadata=dict(common_metadata),
        )
    )
    release = service.execute(
        InputRequest(
            action="mouse_up",
            backend="current_foreground_pyautogui",
            x=None,
            y=None,
            button="left",
            hwnd=0x1234,
            coordinate_space="screen",
            metadata={
                **common_metadata,
                "supervised_desktop_io_terminal_release": True,
            },
        )
    )

    assert down.ok is True
    assert down.requested_xy == {"x": 17, "y": 23}
    assert down.resolved_xy == {"x": 117, "y": 223}
    assert down.target_space_before == "window_client"
    assert down.target_space_after == "screen"
    assert down.metadata["window_target_transform"]["mode"] == "window_client_to_screen"

    assert up_at_target.ok is True
    assert up_at_target.requested_xy == {"x": 17, "y": 23}
    assert up_at_target.resolved_xy == {"x": 117, "y": 223}
    assert up_at_target.metadata["window_target_transform"]["mode"] == "window_client_to_screen"
    assert down_for_cleanup.ok is True

    assert release.ok is True
    assert release.requested_xy is None
    assert release.resolved_xy is None
    assert release.metadata["window_target_transform"]["mode"] == "mouse_up_release_current_pointer"
    assert fake.pointer_events == [
        ("move", 117, 223, 0.0),
        ("down", "left"),
        ("move", 117, 223, 0.0),
        ("up", "left"),
        ("move", 117, 223, 0.0),
        ("down", "left"),
        ("up", "left"),
    ]


def test_primitive_mouse_nodes_expose_explicit_coordinate_space_authoring() -> None:
    registry = default_registry()
    for spec_id in (
        "input.mouse_move",
        "input.mouse_click",
        "input.mouse_down",
        "input.mouse_up",
    ):
        spec = registry.get(spec_id)
        params = {item.name: item for item in spec.params}
        coordinate = params["coordinate_space"]
        assert coordinate.default == "screen"
        assert "window_client" in (coordinate.choices or [])
        assert "region" in (coordinate.choices or [])
        assert "capture" in (coordinate.choices or [])

def test_click_target_exposes_per_action_hold_and_pre_click_dwell() -> None:
    spec = default_registry().get("input.click_target")
    params = {item.name: item for item in spec.params}

    assert params["duration"].default == 0.0
    assert params["hold_ms"].default == 50
    assert params["hold_ms"].min_value == 0
    assert params["hold_ms"].max_value == 1000


def test_current_foreground_pyautogui_action_hold_overrides_transport_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakePyAutoGui()
    sleeps: list[float] = []
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    monkeypatch.setattr(input_mod.time, "sleep", lambda seconds: sleeps.append(float(seconds)))
    monkeypatch.setattr(input_mod, "_current_foreground_verify_only_check", _verify)
    monkeypatch.setattr(input_mod, "_exact_foreground_preissue_check", _preissue)
    monkeypatch.setattr(input_mod, "_run_dispatch_final_admission", lambda *_a, **_k: None)
    monkeypatch.setattr(
        input_mod,
        "resolve_bound_window_target_to_screen",
        lambda **_kwargs: (
            320,
            240,
            "screen",
            {
                "schema_version": "bound_window_target_transform_v1",
                "target_space_before": "screen",
                "target_space_after": "screen",
                "window": {"hwnd": 0x1234, "title": "Target"},
            },
            [],
            "",
        ),
    )

    result = InputService().execute(
        InputRequest(
            action="mouse_click",
            backend="current_foreground_pyautogui",
            x=320,
            y=240,
            button="left",
            duration=0.02,
            hwnd=0x1234,
            coordinate_space="screen",
            metadata={
                "real_input_confirmed": True,
                "output_transport_id": "output_transport",
                "output_transport_settings": {
                    "post_action_pause_ms": 0,
                    "mouse_click_hold_ms": 50,
                },
                "hold_ms": 90,
                "bound_window": {
                    "hwnd": 0x1234,
                    "title": "Target",
                    "process_id": 0,
                },
            },
        )
    )

    assert result.ok is True
    assert fake.pointer_events == [
        ("move", 320, 240, 0.0),
        ("down", "left"),
        ("up", "left"),
    ]
    assert sleeps == [0.02, 0.09]
    timing = result.metadata["mouse_click_timing"]
    assert timing["hold_ms"] == 90.0
    assert timing["hold_source"] == "action_metadata"
    assert timing["pre_click_dwell_ms"] == 20.0




def test_mouse_click_authoring_exposes_current_pointer_target_mode() -> None:
    spec = default_registry().get("input.mouse_click")
    params = {item.name: item for item in spec.params}

    assert params["target_mode"].default == "explicit"
    assert params["target_mode"].choices == [
        "explicit",
        "connected_action_target",
        "current_pointer",
    ]
    assert params["duration"].default == 0.0
    assert params["hold_ms"].default == 50
    assert params["hold_ms"].min_value == 0
    assert params["hold_ms"].max_value == 1000


def test_current_foreground_pyautogui_current_pointer_click_keeps_pointer_and_records_issue_time_xy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakePyAutoGui()
    fake.pointer_position = (480, 330)
    sleeps: list[float] = []
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    monkeypatch.setattr(input_mod.time, "sleep", lambda seconds: sleeps.append(float(seconds)))
    monkeypatch.setattr(input_mod, "_current_foreground_verify_only_check", _verify)
    monkeypatch.setattr(input_mod, "_exact_foreground_preissue_check", _preissue)
    monkeypatch.setattr(input_mod, "_run_dispatch_final_admission", lambda *_a, **_k: None)
    monkeypatch.setattr(
        input_mod,
        "resolve_bound_window_target_to_screen",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("current_pointer must not resolve authored coordinates")
        ),
    )

    result = InputService().execute(
        InputRequest(
            action="mouse_click",
            backend="current_foreground_pyautogui",
            x=None,
            y=None,
            button="left",
            duration=0.08,
            target_mode="current_pointer",
            coordinate_space="screen",
            hwnd=0x1234,
            metadata={
                "real_input_confirmed": True,
                "output_transport_id": "output_transport",
                "output_transport_settings": {
                    "post_action_pause_ms": 0,
                    "mouse_click_hold_ms": 50,
                },
                "bound_window": {
                    "hwnd": 0x1234,
                    "title": "Pointer Target",
                    "process_id": 0,
                    "client_rect": {
                        "left": 100,
                        "top": 200,
                        "right": 900,
                        "bottom": 700,
                    },
                },
            },
        )
    )

    assert result.ok is True
    assert result.target_mode == "current_pointer"
    assert result.requested_xy is None
    assert result.resolved_xy == {"x": 480, "y": 330}
    assert result.cursor_seized is False
    assert fake.pointer_events == [
        ("down", "left"),
        ("up", "left"),
    ]
    assert sleeps == [0.08, 0.05]
    guard = result.metadata["current_pointer_click_guard"]
    assert guard["inside_bound_window"] is True
    assert guard["pointer"] == {"x": 480, "y": 330}
    assert guard["pointer_move_requested"] is False
    assert result.metadata["mouse_click_timing"]["pointer_target_mode"] == "current_pointer"
    assert result.metadata["mouse_click_timing"]["pointer_move_requested"] is False


def test_current_foreground_pyautogui_current_pointer_click_fails_closed_outside_bound_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakePyAutoGui()
    fake.pointer_position = (50, 50)
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    monkeypatch.setattr(input_mod, "_current_foreground_verify_only_check", _verify)
    monkeypatch.setattr(input_mod, "_exact_foreground_preissue_check", _preissue)
    monkeypatch.setattr(input_mod, "_run_dispatch_final_admission", lambda *_a, **_k: None)

    result = InputService().execute(
        InputRequest(
            action="mouse_click",
            backend="current_foreground_pyautogui",
            target_mode="current_pointer",
            coordinate_space="screen",
            hwnd=0x1234,
            metadata={
                "real_input_confirmed": True,
                "output_transport_id": "output_transport",
                "output_transport_settings": {"post_action_pause_ms": 0},
                "bound_window": {
                    "hwnd": 0x1234,
                    "title": "Pointer Target",
                    "process_id": 0,
                    "client_rect": {
                        "left": 100,
                        "top": 200,
                        "right": 900,
                        "bottom": 700,
                    },
                },
            },
        )
    )

    assert result.ok is False
    assert result.error == "PYAUTOGUI_CURRENT_POINTER_OUTSIDE_BOUND_WINDOW"
    assert result.requested_xy is None
    assert result.resolved_xy == {"x": 50, "y": 50}
    assert result.cursor_seized is False
    assert fake.pointer_events == []
    assert result.metadata["current_pointer_click_guard"]["inside_bound_window"] is False
    assert result.metadata["output_dispatch_lifecycle"]["phase"] == "CANCELLED_BEFORE_ISSUE"
