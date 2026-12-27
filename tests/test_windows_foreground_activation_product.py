from __future__ import annotations

import ctypes
from types import SimpleNamespace
from typing import Any

import pytest

from automation_studio.services.input_service import InputRequest, InputService

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "windows_foreground_activation_product",
    "serial": True,
    "parallel_safe": False,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


class _Kernel32:
    def __init__(self, current_tid: int = 10) -> None:
        self.current_tid = int(current_tid)

    def GetCurrentThreadId(self) -> int:
        return self.current_tid


class _AttachedActivationUser32:
    def __init__(self, *, before: int, target: int, always_fail: bool = False, minimized: bool = False) -> None:
        self.foreground = int(before)
        self.target = int(target)
        self.always_fail = bool(always_fail)
        self.minimized = minimized
        self.show_calls: list[tuple[int, int]] = []
        self.bring_calls: list[int] = []
        self.set_calls: list[int] = []
        self.attach_calls: list[tuple[int, int, bool]] = []
        self.attached_pairs: set[tuple[int, int]] = set()
        self.allow_calls: list[int] = []
        self.thread_ids = {
            int(before): 20,
            int(target): 30,
        }

    def GetForegroundWindow(self) -> int:
        return self.foreground

    def AllowSetForegroundWindow(self, pid: int) -> int:
        self.allow_calls.append(int(pid))
        return 0

    def ShowWindow(self, hwnd: int, mode: int) -> int:
        self.show_calls.append((int(hwnd), int(mode)))
        self.minimized = False
        return 1

    def IsIconic(self, hwnd: int) -> bool:
        return self.minimized and hwnd == self.target

    def BringWindowToTop(self, hwnd: int) -> int:
        self.bring_calls.append(int(hwnd))
        return 1

    def GetWindowThreadProcessId(self, hwnd: int, _pid_ptr: Any) -> int:
        return int(self.thread_ids.get(int(hwnd), 0))

    def AttachThreadInput(self, source_tid: int, target_tid: int, attach: bool) -> int:
        row = (int(source_tid), int(target_tid), bool(attach))
        self.attach_calls.append(row)
        pair = (int(source_tid), int(target_tid))
        if attach:
            self.attached_pairs.add(pair)
        else:
            self.attached_pairs.discard(pair)
        return 1

    def SetForegroundWindow(self, hwnd: int) -> int:
        self.set_calls.append(int(hwnd))
        if self.always_fail:
            return 0
        # Model the Windows restriction that rejects the first direct call but
        # allows the same exact HWND after thread-input queues are attached.
        if self.attached_pairs:
            self.foreground = int(hwnd)
            return 1
        return 0


def _backend() -> Any:
    return InputService()._backends["bound_foreground_pyautogui"]


@pytest.mark.parametrize("minimized", [False, True])
def test_bounded_activation_uses_attach_thread_input_only_after_direct_attempt_fails(
    monkeypatch: pytest.MonkeyPatch, minimized: bool,
) -> None:
    target = 4242
    user32 = _AttachedActivationUser32(before=1111, target=target, minimized=minimized)
    kernel32 = _Kernel32(current_tid=10)
    monkeypatch.setattr(
        ctypes,
        "windll",
        SimpleNamespace(user32=user32, kernel32=kernel32),
        raising=False,
    )
    sleeps: list[float] = []

    def settle(seconds: float) -> None:
        assert not user32.attached_pairs
        sleeps.append(seconds)

    monkeypatch.setattr("automation_studio.services.input_service.time.sleep", settle)

    metadata = {
        "output_transport_settings": {
            "foreground_activation_mode": "if_needed",
            "foreground_settle_ms": 10,
        }
    }
    ok, error = _backend()._activate_window(target, metadata)  # type: ignore[attr-defined]

    assert ok is True and error == ""
    assert user32.show_calls == ([(target, 9)] if minimized else [])
    assert user32.bring_calls == [target, target]
    assert user32.set_calls == [target, target]
    assert sleeps == [0.01, 0.01]
    assert user32.attached_pairs == set()
    activation = metadata["foreground_activation"]
    assert activation["foreground_hwnd_before"] == 1111
    assert activation["foreground_hwnd_after"] == target
    assert activation["successful_attempt"] == 2
    assert activation["attach_thread_input_used"] is True
    assert activation["detach_complete"] is True
    assert activation["attempts"][0]["phase"] == "direct"
    assert activation["attempts"][0]["ok"] is False
    assert activation["attempts"][1]["phase"] == "attached_retry"
    assert activation["attempts"][1]["ok"] is True
    assert any(row[2] is True for row in user32.attach_calls)
    assert any(row[2] is False for row in user32.attach_calls)


def test_bounded_activation_failure_detaches_every_queue_and_fails_closed_before_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = 5252
    user32 = _AttachedActivationUser32(before=1212, target=target, always_fail=True)
    kernel32 = _Kernel32(current_tid=10)
    monkeypatch.setattr(
        ctypes,
        "windll",
        SimpleNamespace(user32=user32, kernel32=kernel32),
        raising=False,
    )
    monkeypatch.setattr("automation_studio.services.input_service.time.sleep", lambda _delay: None)

    result = _backend().execute(
        InputRequest(
            action="key_press",
            backend="bound_foreground_pyautogui",
            key="o",
            hwnd=target,
            metadata={
                "require_foreground_activation": True,
                "real_input_confirmed": True,
                "bound_window": {"hwnd": target, "title": "Target"},
                "output_transport_settings": {
                    "foreground_activation_mode": "if_needed",
                    "foreground_settle_ms": 1,
                },
            },
            safety_confirmed=True,
            real_input_enabled=True,
            requires_foreground=True,
        )
    )

    assert result.ok is False
    assert result.foreground_activated is False
    assert result.error.startswith("foreground_activation_required:")
    assert result.metadata["foreground_activation"]["ok"] is False
    assert result.metadata["foreground_activation"]["detach_complete"] is True
    assert len(result.metadata["foreground_activation"]["attempts"]) == 3
    assert user32.attached_pairs == set()
    assert "output_dispatch_lifecycle" not in result.metadata or (
        result.metadata["output_dispatch_lifecycle"].get("phase") != "ISSUED"
    )


def test_retained_product_viewmodel_projects_atomic_input_foreground_diagnostics() -> None:
    from automation_studio.product_run_viewmodel import ProductRunViewProjector

    activation = {
        "hwnd": 4242,
        "foreground_hwnd_before": 1111,
        "foreground_hwnd_after": 4242,
        "set_foreground_returned": False,
        "attach_thread_input_used": True,
        "detach_complete": True,
        "ok": True,
    }
    projector = ProductRunViewProjector(
        run_id="atomic-foreground-viewmodel",
        source_blueprint_path="atomic.blueprint_v2.json",
    )
    projector.record_terminal(
        lifecycle_state="SUCCEEDED",
        terminal_reason="test_complete",
        result_summary={"run_state": "completed"},
        receipt_summary={"phase": "finished", "run_state": "completed"},
        service_diagnostics={
            "atomic_input_product": {
                "real_input": True,
                "input_clean": True,
                "receipt_count": 1,
                "last_input_result": {
                    "ok": True,
                    "backend": "bound_foreground_pyautogui",
                    "foreground_activated": True,
                    "metadata": {"foreground_activation": activation},
                },
            }
        },
    )

    terminal = projector.snapshot()
    assert terminal.input_ownership_summary.status == "completed"
    input_summary = dict(terminal.input_ownership_summary.details)
    assert input_summary["input_clean"] is True
    last_input_result = dict(input_summary["last_input_result"])
    assert last_input_result["backend"] == "bound_foreground_pyautogui"
    retained_metadata = dict(last_input_result["metadata"])
    retained_activation = dict(retained_metadata["foreground_activation"])
    assert retained_activation["foreground_hwnd_before"] == 1111
    assert retained_activation["foreground_hwnd_after"] == 4242
    assert retained_activation["set_foreground_returned"] is False
    assert retained_activation["attach_thread_input_used"] is True
    assert retained_activation["detach_complete"] is True


def test_foreground_stability_barrier_waits_only_after_actual_target_transition(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = 6262
    user32 = _AttachedActivationUser32(before=1111, target=target)
    kernel32 = _Kernel32(current_tid=10)
    monkeypatch.setattr(
        ctypes,
        "windll",
        SimpleNamespace(user32=user32, kernel32=kernel32),
        raising=False,
    )
    sleeps: list[float] = []
    monkeypatch.setattr("automation_studio.services.input_service.time.sleep", sleeps.append)

    metadata = {
        "output_transport_settings": {
            "foreground_activation_mode": "if_needed",
            "foreground_settle_ms": 0,
            "foreground_stable_ms": 75,
            "foreground_stable_poll_ms": 25,
        }
    }
    ok, error = _backend()._activate_window(target, metadata)  # type: ignore[attr-defined]

    assert ok is True and error == ""
    assert sleeps == [0.025, 0.025, 0.025]
    stability = metadata["foreground_stability"]
    assert stability["required_stable_ms"] == 75.0
    assert stability["applied_stable_ms"] == 75.0
    assert stability["ok"] is True
    assert len(stability["observations"]) == 3


def test_already_foreground_target_does_not_pay_per_action_stability_dwell(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = 6363
    user32 = _AttachedActivationUser32(before=target, target=target)
    kernel32 = _Kernel32(current_tid=10)
    monkeypatch.setattr(
        ctypes,
        "windll",
        SimpleNamespace(user32=user32, kernel32=kernel32),
        raising=False,
    )
    sleeps: list[float] = []
    monkeypatch.setattr("automation_studio.services.input_service.time.sleep", sleeps.append)

    metadata = {
        "output_transport_settings": {
            "foreground_activation_mode": "if_needed",
            "foreground_settle_ms": 50,
            "foreground_stable_ms": 200,
            "foreground_stable_poll_ms": 25,
        }
    }
    ok, error = _backend()._activate_window(target, metadata)  # type: ignore[attr-defined]

    assert ok is True and error == ""
    assert sleeps == []
    activation = metadata["foreground_activation"]
    assert activation["activation_skipped_already_foreground"] is True
    stability = metadata["foreground_stability"]
    assert stability["applied_stable_ms"] == 0.0
    assert stability["skipped_reason"] == "target_already_foreground_no_transition"


def test_exact_foreground_preissue_guard_fails_closed_on_focus_drift(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from automation_studio.services import input_service as module

    target = 7272
    user32 = _AttachedActivationUser32(before=target, target=target)
    kernel32 = _Kernel32(current_tid=10)
    monkeypatch.setattr(
        ctypes,
        "windll",
        SimpleNamespace(user32=user32, kernel32=kernel32),
        raising=False,
    )

    metadata: dict[str, Any] = {}
    ok, error = module._exact_foreground_preissue_check(
        target,
        metadata=metadata,
    )
    assert ok is True and error == ""
    assert metadata["foreground_preissue_check"]["observed_hwnd"] == target

    user32.foreground = 8181
    metadata = {}
    ok, error = module._exact_foreground_preissue_check(
        target,
        metadata=metadata,
    )
    assert ok is False
    assert "foreground changed before issue" in error
    assert metadata["foreground_preissue_check"]["observed_hwnd"] == 8181
