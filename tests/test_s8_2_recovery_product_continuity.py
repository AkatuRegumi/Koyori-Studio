from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import threading

import pytest

from automation_studio.body_proprioception import project_body_proprioception
from automation_studio.product_window_target_binding import (
    ProductWindowTargetAuthority,
    ProductWindowTargetError,
    WINDOW_TARGET_LEASE_STALE,
    WINDOW_TARGET_UNAVAILABLE,
)
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_environment_context import (
    OBSERVATION_MODE_ON_DEMAND,
    OBSERVATION_RUNTIME_CONTINUITY_UNAVAILABLE,
    ResidentEnvironmentContext,
)
from automation_studio.resident_product_process import ResidentProductProcess
from automation_studio.resident_system_continuity import (
    EVENT_INTERACTIVE_RESTORED,
    EVENT_INTERACTIVE_UNAVAILABLE,
    EVENT_SUSPEND_RESUME,
    ResidentSystemContinuityEvent,
    ResidentSystemContinuityProbe,
)
from automation_studio.services.window_service import RectInfo, WindowInfo
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository


REGRESSION_META = {
    "tiers": ("focused", "s8_2"),
    "area": "recovery_product_continuity",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


class _WindowService:
    def __init__(self, window: WindowInfo | None) -> None:
        self.window = window

    def list_windows(self, *, include_noise: bool = False, exclude_hwnds=None):
        return [self.window] if self.window is not None else []

    def window_info(self, hwnd: int):
        if self.window is None:
            return None
        return self.window if int(self.window.hwnd) == int(hwnd) else None


class _ObservationRuntime:
    def __init__(self, generation: int) -> None:
        self.generation = generation
        self.closed = False
        self.close_reasons: list[str] = []

    def scene_state_provider(self):
        return {
            "schema": "scene_state_v0_1",
            "frame_id": self.generation,
            "entities": [],
            "facts": {"runtime_generation": self.generation},
        }

    def close(self, reason: str = "") -> None:
        self.closed = True
        self.close_reasons.append(str(reason))

    def summary(self):
        return {"closed": self.closed, "generation": self.generation}


class _Snapshot:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def to_dict(self):
        return dict(self.payload)


class _Handoff:
    def __init__(self) -> None:
        self.releases: list[tuple[str, bool]] = []
        self.resume_count = 0

    def release_resident(self, *, reason: str, suspend: bool):
        self.releases.append((reason, bool(suspend)))

    def resume_resident_projection(self):
        self.resume_count += 1


class _ContinuityOwner:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def invalidate_runtime_continuity(self, **kwargs):
        self.calls.append(dict(kwargs))
        return _Snapshot({"ok": True, **kwargs})


class _FakeProcessHost:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def invalidate_runtime_continuity(self, **kwargs):
        self.calls.append(dict(kwargs))
        return {"ok": True, **kwargs}


class _SingleEventProbe:
    def __init__(self, event: ResidentSystemContinuityEvent) -> None:
        self.event = event
        self.used = False

    def poll(self):
        if self.used:
            return None
        self.used = True
        return self.event

    def snapshot(self):
        return {"used": self.used}


def _window(hwnd: int, pid: int) -> WindowInfo:
    return WindowInfo(
        hwnd=hwnd,
        title="Koyori S8.2 Target",
        rect=RectInfo(0, 0, 640, 480),
        client_rect=RectInfo(0, 0, 640, 480),
        class_name="S82Window",
        process_id=pid,
        process_executable=r"C:\\Games\\s82.exe",
    )


def test_system_continuity_probe_detects_lock_unlock_and_sleep_without_scheduler() -> None:
    interactive = [True]
    sleep_bias = [100.0]
    now = [10_000]
    probe = ResidentSystemContinuityProbe(
        now_ms=lambda: now[0],
        interactive_probe=lambda: interactive[0],
        sleep_bias_probe=lambda: sleep_bias[0],
        sleep_jump_threshold_ms=500.0,
    )

    assert probe.poll() is None

    interactive[0] = False
    now[0] += 100
    locked = probe.poll()
    assert locked is not None
    assert locked.event_kind == EVENT_INTERACTIVE_UNAVAILABLE
    assert locked.interactive_desktop_available is False

    interactive[0] = True
    now[0] += 100
    unlocked = probe.poll()
    assert unlocked is not None
    assert unlocked.event_kind == EVENT_INTERACTIVE_RESTORED
    assert unlocked.interactive_desktop_available is True

    sleep_bias[0] += 5_000.0
    now[0] += 100
    resumed = probe.poll()
    assert resumed is not None
    assert resumed.event_kind == EVENT_SUSPEND_RESUME
    assert resumed.sleep_bias_delta_ms >= 5_000.0

    snapshot = probe.snapshot()
    assert snapshot["background_thread_present"] is False
    assert snapshot["hidden_scheduler_present"] is False
    assert snapshot["execution_authority"] is False
    assert snapshot["runner_authority"] is False


def test_window_target_old_lease_is_rejected_across_lock_and_requires_fresh_resolution(
    tmp_path: Path,
) -> None:
    service = _WindowService(_window(1001, 2001))
    authority = ProductWindowTargetAuthority(
        window_service=service,
        repository=WindowTargetProfileRepository(tmp_path / "window_targets.json"),
        now_ms=lambda: 20_000,
    )
    authority.bind_selected_window(
        service.window,
        profile_id="window.target.s82",
        display_name="S8.2",
    )
    old = authority.resolve_role_lease("primary")

    locked = authority.invalidate_runtime_continuity(
        reason="INTERACTIVE_DESKTOP_UNAVAILABLE",
        block_resolution=True,
    )
    assert locked.runtime_resolution_blocked is True
    assert locked.runtime_lease == {}

    with pytest.raises(ProductWindowTargetError) as stale:
        authority.validate_runtime_lease(old)
    assert stale.value.code == WINDOW_TARGET_LEASE_STALE

    with pytest.raises(ProductWindowTargetError) as blocked:
        authority.resolve_role_lease("primary")
    assert blocked.value.code == WINDOW_TARGET_UNAVAILABLE

    service.window = _window(1002, 2002)
    restored = authority.restore_runtime_continuity(reason="INTERACTIVE_DESKTOP_RESTORED")
    assert restored.runtime_resolution_blocked is False
    assert restored.runtime_lease == {}

    fresh = authority.resolve_role_lease("primary")
    assert fresh.runtime_identity() == (1002, 2002)
    assert fresh.lease_id != old.lease_id
    assert fresh.window_generation > old.window_generation
    with pytest.raises(ProductWindowTargetError):
        authority.validate_runtime_lease(old)


def test_environment_continuity_break_discards_scene_and_rematerializes_new_session(
    tmp_path: Path,
) -> None:
    source = tmp_path / "observation.blueprint_v2.json"
    source.write_text("{}", encoding="utf-8")
    runtimes: list[_ObservationRuntime] = []

    def factory(_path: Path, _session_id: str):
        runtime = _ObservationRuntime(len(runtimes) + 1)
        runtimes.append(runtime)
        return runtime

    context = ResidentEnvironmentContext(
        session_factory=factory,
        now_ms=lambda: 30_000,
    )
    context.configure(
        mode=OBSERVATION_MODE_ON_DEMAND,
        source_blueprint_path=source,
    )
    first = context.observe_once()
    assert first.ok is True
    assert first.scene_state["facts"]["runtime_generation"] == 1
    assert runtimes[0].closed is True

    invalidated = context.invalidate_runtime_continuity(
        reason="INTERACTIVE_DESKTOP_UNAVAILABLE",
        continuity_available=False,
    )
    assert invalidated.runtime_continuity_available is False
    assert invalidated.last_observation == {}

    blocked = context.observe_fresh_once()
    assert blocked.ok is False
    assert blocked.reason == OBSERVATION_RUNTIME_CONTINUITY_UNAVAILABLE
    assert len(runtimes) == 1

    restored = context.restore_runtime_continuity(
        reason="INTERACTIVE_DESKTOP_RESTORED",
    )
    assert restored.runtime_continuity_available is True
    second = context.observe_fresh_once()
    assert second.ok is True
    assert second.scene_state["facts"]["runtime_generation"] == 2
    assert len(runtimes) == 2
    assert runtimes[0] is not runtimes[1]


def test_host_continuity_break_uses_existing_cancel_and_existing_body_owners() -> None:
    host = object.__new__(ResidentApplicationHost)
    host._lock = threading.RLock()
    host._now_ms = lambda: 40_000
    host._continuity_generation = 0
    host._last_continuity_break_reason = ""
    host._last_continuity_break_at_ms = 0
    host._continuity_interactive_available = True
    host._active_run_id = "run.s82.active"
    host._authoritative_visual_handoff = _Handoff()
    host._environment_context = _ContinuityOwner()
    host._window_target_authority = _ContinuityOwner()
    commands: list[tuple[str, str, str]] = []
    host.command = lambda run_id, command, reason="": (
        commands.append((run_id, command, reason))
        or SimpleNamespace(accepted=True, reason="accepted")
    )

    receipt = host.invalidate_runtime_continuity(
        reason="SYSTEM_SUSPEND_RESUME",
        interactive_available=True,
    )

    assert commands
    assert commands[0][0] == "run.s82.active"
    assert commands[0][1] == "cancel"
    assert receipt["cancel_requested"] is True
    assert receipt["cancel_accepted"] is True
    assert host._environment_context.calls[0]["continuity_available"] is True
    assert host._window_target_authority.calls[0]["block_resolution"] is False
    assert receipt["old_run_resumed"] is False
    assert receipt["old_runtime_plan_restored"] is False
    assert receipt["old_input_ownership_restored"] is False
    assert receipt["old_framelease_restored"] is False
    assert receipt["old_window_lease_reused"] is False
    assert receipt["old_scene_state_reused"] is False
    assert receipt["old_authorization_reused"] is False
    assert receipt["fresh_execution_authorization_required"] is True


def test_product_process_consumes_continuity_event_only_through_existing_host_owner() -> None:
    event = ResidentSystemContinuityEvent(
        generation=1,
        event_kind=EVENT_INTERACTIVE_UNAVAILABLE,
        occurred_at_ms=50_000,
        interactive_desktop_available=False,
        sleep_bias_delta_ms=0.0,
    )
    process = object.__new__(ResidentProductProcess)
    process._system_continuity_probe = _SingleEventProbe(event)
    process._host = _FakeProcessHost()
    process._last_system_continuity_invalidation = {}

    result = process._poll_system_continuity_once()
    assert result["event_kind"] == EVENT_INTERACTIVE_UNAVAILABLE
    assert len(process._host.calls) == 1
    assert process._host.calls[0]["interactive_available"] is False
    assert process._last_system_continuity_invalidation["product_invalidation"]["ok"] is True
    assert process._poll_system_continuity_once() == {}


def test_body_projection_marks_ephemeral_body_unavailable_during_locked_continuity() -> None:
    host = {
        "host_epoch": "epoch.s82",
        "state": "IDLE",
        "active_run_id": "",
        "continuity_generation": 7,
        "last_continuity_break_reason": "INTERACTIVE_DESKTOP_UNAVAILABLE",
        "last_continuity_break_at_ms": 60_000,
        "interactive_available": False,
    }
    target = {
        "status": "BOUND_TARGET_UNAVAILABLE",
        "active_profile_id": "window.target.s82",
        "binding_generation": 4,
        "window_generation": 9,
        "runtime_lease": {},
        "reason": "runtime continuity unavailable",
    }
    environment = {
        "source_blueprint_path": "x.blueprint_v2.json",
        "configured_mode": "LOW_FREQUENCY",
        "effective_mode": "DISABLED",
        "observation_generation": 11,
        "active_task": False,
        "closed": False,
        "last_observation": {},
        "configured_source_identity": {},
        "last_observation_source_identity": {},
        "last_observation_lineage": {},
    }
    input_state = {
        "active_run_ids": [],
        "quarantined": False,
        "actuation": {
            "bindings": [{"transport_id": "fake"}],
            "authorizations": [],
            "ownership": [],
            "logical_clean": True,
            "release_uncertain": False,
        },
        "cleanup_receipt": {},
    }
    permission = {"profiles": [], "profile_count": 0, "state_revision": 3}
    device = {
        "fresh": True,
        "state": "HEALTHY",
        "health_generation": 2,
        "sampled_at_ms": 60_000,
        "age_ms": 0,
        "reason_codes": [],
        "risk_coverage": {},
        "cooldown": {},
        "components": [],
    }

    projected = project_body_proprioception(
        host=host,
        target=target,
        environment=environment,
        input_state=input_state,
        permission=permission,
        device=device,
        now_ms=60_000,
        monotonic_ms=1_000.0,
        coherent=True,
    )
    assert projected["continuity_generation"] == 7
    assert projected["runtime_continuity_available"] is False
    for key in ("window_target", "observation", "output_transport", "input"):
        assert projected["capabilities"][key]["currently_valid"] is False
        assert projected["capabilities"][key]["unavailable_reason"] == "SYSTEM_CONTINUITY_UNAVAILABLE"
    assert projected["capabilities"]["input"]["authorized"] is False
    assert projected["capabilities"]["output_transport"]["authorized"] is False


def test_s8_2_source_keeps_os_probe_passive_and_recovery_on_existing_spine() -> None:
    root = Path(__file__).resolve().parents[1]
    probe = (root / "automation_studio" / "resident_system_continuity.py").read_text(encoding="utf-8")
    process = (root / "automation_studio" / "resident_product_process.py").read_text(encoding="utf-8")
    wake = (root / "automation_studio" / "resident_temporal_wake_reentry.py").read_text(encoding="utf-8")
    host = (root / "automation_studio" / "resident_application_host.py").read_text(encoding="utf-8")

    target_invalidate = host.index("self._window_target_authority.invalidate_runtime_continuity(")
    environment_invalidate = host.index("self._environment_context.invalidate_runtime_continuity(")
    assert target_invalidate < environment_invalidate

    assert "background_thread_present" in probe
    assert "hidden_scheduler_present" in probe
    assert "self._poll_system_continuity_once()" in process
    assert "reconcile_startup_recovery()" in process
    assert "runtime_plan_restored" in wake
    assert "authorization_restored" in wake
    assert "Runner(" not in probe
    assert "RuntimePlan(" not in probe
