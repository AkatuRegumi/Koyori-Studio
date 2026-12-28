from __future__ import annotations

import ctypes
import sys
from types import SimpleNamespace
from typing import Any

import pytest

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product  # noqa: F401
from automation_studio.io_transport_resources import (
    IOTransportContractError,
    OutputTransportResource,
)
from automation_studio.services.input_service import InputRequest, InputResult, InputService
from automation_studio.supervised_desktop_io import (
    SupervisedDesktopIOPolicy,
    SupervisedDesktopInputRuntime,
)

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "output_transport_low_latency_profile",
    "serial": True,
    "parallel_safe": False,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


class _User32:
    def __init__(self, *, before: int, target: int) -> None:
        self.foreground = int(before)
        self.target = int(target)
        self.show_calls: list[tuple[int, int]] = []
        self.set_calls: list[int] = []

    def GetForegroundWindow(self) -> int:
        return self.foreground

    def ShowWindow(self, hwnd: int, mode: int) -> int:
        self.show_calls.append((int(hwnd), int(mode)))
        return 1

    def SetForegroundWindow(self, hwnd: int) -> int:
        self.set_calls.append(int(hwnd))
        self.foreground = int(hwnd)
        return 1


class _PyAutoGui:
    def __init__(self) -> None:
        self.PAUSE = 0.1
        self.FAILSAFE = False
        self.click_calls: list[dict[str, Any]] = []

    def moveTo(self, x: int, y: int) -> None:
        self.position = (x, y)

    def click(self, x: int, y: int, **kwargs: Any) -> None:
        self.click_calls.append({"x": x, "y": y, "pause": self.PAUSE, **kwargs})


class _RecordingInputService:
    def __init__(self) -> None:
        self.requests: list[Any] = []

    def backend_spec(self, backend_id: str):
        return InputService().backend_spec(backend_id)

    def execute(self, request: Any) -> InputResult:
        self.requests.append(request)
        return InputResult(
            ok=True,
            action=str(request.action),
            backend=str(request.backend),
            dry_run=True,
            safety_confirmed=True,
            real_input_enabled=False,
        )


def _transport(**settings: Any) -> OutputTransportResource:
    item = OutputTransportResource(
        transport_id="output:test",
        backend_id="bound_foreground_pyautogui",
        settings=dict(settings),
    )
    item.validate()
    return item


def test_output_transport_accepts_bounded_low_latency_timing_settings() -> None:
    item = _transport(
        foreground_activation_mode="if_needed",
        foreground_settle_ms=12,
        post_action_pause_ms=0,
    )
    assert item.to_compiled_dict()["settings"] == {
        "foreground_activation_mode": "if_needed",
        "foreground_settle_ms": 12,
        "post_action_pause_ms": 0,
    }


@pytest.mark.parametrize(
    "settings",
    [
        {"foreground_activation_mode": "sometimes"},
        {"foreground_settle_ms": -1},
        {"foreground_settle_ms": 1001},
        {"post_action_pause_ms": -0.1},
        {"post_action_pause_ms": True},
        {"post_action_pause_ms": "fast"},
    ],
)
def test_output_transport_rejects_invalid_timing_settings(settings: dict[str, Any]) -> None:
    with pytest.raises(IOTransportContractError):
        _transport(**settings)


def test_bound_foreground_skips_reactivation_when_exact_hwnd_is_already_foreground(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = 1234
    user32 = _User32(before=target, target=target)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    sleeps: list[float] = []
    monkeypatch.setattr("automation_studio.services.input_service.time.sleep", sleeps.append)

    metadata = {
        "output_transport_settings": {
            "foreground_activation_mode": "if_needed",
            "foreground_settle_ms": 50,
        }
    }
    backend = InputService()._backends["bound_foreground_pyautogui"]
    ok, error = backend._activate_window(target, metadata)  # type: ignore[attr-defined]

    assert ok is True and error == ""
    assert user32.show_calls == []
    assert user32.set_calls == []
    assert sleeps == []
    activation = metadata["foreground_activation"]
    assert activation["activation_attempted"] is False
    assert activation["activation_skipped_already_foreground"] is True
    assert activation["applied_settle_ms"] == 0.0


@pytest.mark.parametrize("minimized", [True, False])
def test_bound_foreground_activates_and_uses_authored_settle_only_when_needed(
    monkeypatch: pytest.MonkeyPatch, minimized: bool,
) -> None:
    target = 4321
    user32 = _User32(before=999, target=target)
    user32.IsIconic = lambda hwnd: hwnd == target and minimized
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    sleeps: list[float] = []
    monkeypatch.setattr("automation_studio.services.input_service.time.sleep", sleeps.append)

    metadata = {
        "output_transport_settings": {
            "foreground_activation_mode": "if_needed",
            "foreground_settle_ms": 12,
        }
    }
    backend = InputService()._backends["bound_foreground_pyautogui"]
    ok, error = backend._activate_window(target, metadata)  # type: ignore[attr-defined]

    assert ok is True and error == ""
    assert user32.show_calls == ([(target, 9)] if minimized else [])
    assert user32.set_calls == [target]
    assert sleeps == [0.012]
    activation = metadata["foreground_activation"]
    assert activation["activation_attempted"] is True
    assert activation["applied_settle_ms"] == 12.0


def test_low_latency_pause_is_applied_for_dispatch_and_restored_afterward(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = 777
    user32 = _User32(before=target, target=target)
    fake = _PyAutoGui()
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    monkeypatch.setitem(sys.modules, "pyautogui", fake)

    result = InputService().execute(
        InputRequest(
            action="mouse_click",
            backend="bound_foreground_pyautogui",
            x=100,
            y=200,
            hwnd=target,
            coordinate_space="screen",
            metadata={
                "real_input_confirmed": True,
                "require_foreground_activation": True,
                "output_transport_id": "output:test",
                "output_transport_settings": {
                    "foreground_activation_mode": "if_needed",
                    "foreground_settle_ms": 50,
                    "post_action_pause_ms": 0,
                },
                "bound_window": {"hwnd": target, "title": "Target"},
            },
        )
    )

    assert result.ok is True
    assert result.foreground_activated is True
    assert result.safety_confirmed is True
    assert fake.FAILSAFE is True
    assert len(fake.click_calls) == 1
    assert fake.click_calls[0]["pause"] == 0.0
    assert fake.PAUSE == 0.1
    timing = result.metadata["output_transport_timing"]
    assert timing["post_action_pause_override_applied"] is True
    assert timing["post_action_pause_effective_ms"] == 0.0
    assert timing["post_action_pause_restored"] is True
    assert result.activation_result["activation_skipped_already_foreground"] is True


def test_missing_pause_setting_preserves_existing_pyautogui_behavior(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = 888
    user32 = _User32(before=target, target=target)
    fake = _PyAutoGui()
    fake.PAUSE = 0.075
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    monkeypatch.setitem(sys.modules, "pyautogui", fake)

    result = InputService().execute(
        InputRequest(
            action="mouse_click",
            backend="bound_foreground_pyautogui",
            x=10,
            y=20,
            hwnd=target,
            coordinate_space="screen",
            metadata={
                "real_input_confirmed": True,
                "require_foreground_activation": True,
                "bound_window": {"hwnd": target, "title": "Target"},
            },
        )
    )

    assert result.ok is True
    assert fake.click_calls[0]["pause"] == 0.075
    assert fake.PAUSE == 0.075
    assert result.metadata["output_transport_timing"]["post_action_pause_override_applied"] is False


def test_supervised_runtime_propagates_compiled_output_transport_settings() -> None:
    policy = SupervisedDesktopIOPolicy.from_dict(
        {
            "schema": "supervised_desktop_io_policy_resource_v0_1",
            "policy_id": "transport-settings-propagation",
            "mode": "supervised_broad_desktop_real",
            "capture_scope": "virtual_desktop",
            "allowed_actions": ["mouse_click"],
            "allowed_coordinate_spaces": ["screen"],
            "max_actions": 5,
            "max_total_duration_ms": 10_000,
            "max_actions_per_second": 10,
            "max_action_burst": 2,
            "max_target_age_ms": 1500,
            "require_fresh_action_target": False,
            "require_operator_presence": True,
            "require_emergency_stop": True,
            "allow_human_takeover": True,
        }
    )
    service = _RecordingInputService()
    settings = {
        "foreground_activation_mode": "if_needed",
        "foreground_settle_ms": 50,
        "post_action_pause_ms": 0,
    }
    runtime = SupervisedDesktopInputRuntime(
        resource_id="policy",
        policy=policy,
        authorization=None,
        run_id="transport-settings-propagation",
        real_input=False,
        input_service=service,
        backend_id="bound_foreground_pyautogui",
        owner="owner",
        now_ms=lambda: 1000,
        output_transport_id="output:test",
        output_transport={"backend_id": "bound_foreground_pyautogui", "settings": settings},
    )
    node = SimpleNamespace(
        op="mouse_click",
        params={"x": 10, "y": 20, "button": "left", "coordinate_space": "screen"},
    )

    receipt = runtime.execute(node, None)
    runtime.close()

    assert receipt.ok is True
    assert len(service.requests) == 1
    request = service.requests[0]
    assert request.metadata["output_transport_id"] == "output:test"
    assert request.metadata["output_transport_settings"] == settings


def test_low_latency_stress_blueprint_compiles_through_standard_product_path() -> None:
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "examples" / "control_observatory_spatial_stress_60s_wgc_low_latency_output_v4332_hotfix9.blueprint_v2.json"
    compiled = compile_saved_blueprint_product(path)
    assert compiled.plan.meta["compiler"] == "blueprint_v2_to_runtime_plan"
    assert compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    click = next(node for node in compiled.plan.nodes if node.id == "mouse_click")
    transport = click.params["compiled_output_transport"]
    assert transport["backend_id"] == "bound_foreground_pyautogui"
    assert transport["settings"] == {
        "foreground_activation_mode": "if_needed",
        "foreground_settle_ms": 50,
        "post_action_pause_ms": 0,
    }


def test_core_low_latency_output_path_contains_no_benchmark_identity_branch() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    for relative in (
        "automation_studio/services/input_service.py",
        "automation_studio/supervised_desktop_io.py",
        "automation_studio/io_transport_resources.py",
    ):
        text = (root / relative).read_text(encoding="utf-8")
        for forbidden in (
            "spatial_stress",
            "mouse_reaction",
            "control_observatory",
            "benchmark_policy",
        ):
            assert forbidden not in text
