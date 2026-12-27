from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any

import pytest

from automation_studio.product_window_target_binding import (
    BINDING_MODE_STRICT,
    STATUS_BOUND_RESOLVED,
    STATUS_BOUND_TARGET_AMBIGUOUS,
    STATUS_BOUND_TARGET_UNAVAILABLE,
    STATUS_UNBOUND,
    WINDOW_TARGET_PROFILE_VOLATILE_FIELD_FORBIDDEN,
    ProductWindowTargetAuthority,
    ProductWindowTargetError,
    WindowTargetProfile,
)
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_environment_context import (
    OBSERVATION_MODE_DISABLED,
    OBSERVATION_MODE_LOW_FREQUENCY,
    ResidentEnvironmentContext,
)
from automation_studio.services.window_service import RectInfo, WindowInfo
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository


ROOT = Path(__file__).resolve().parents[1]


class _MutableWindowService:
    def __init__(self, windows: list[WindowInfo] | None = None) -> None:
        self.windows = list(windows or [])
        self.foreground: WindowInfo | None = None
        self.foreground_calls = 0
        self.list_calls = 0

    def list_windows(self, *, exclude_hwnds=None, include_noise: bool = False) -> list[WindowInfo]:
        self.list_calls += 1
        excluded = {int(value) for value in (exclude_hwnds or [])}
        return [item for item in self.windows if int(item.hwnd) not in excluded]

    def foreground_window(self) -> WindowInfo | None:
        self.foreground_calls += 1
        return self.foreground


class _ObservationRuntime:
    def __init__(self, session_id: str, source_label: str) -> None:
        self.session_id = session_id
        self.source_label = source_label
        self.closed = False
        self.count = 0

    @property
    def scene_state_provider(self):
        def _provider() -> dict[str, Any]:
            if self.closed:
                raise RuntimeError("capture after close")
            self.count += 1
            return {
                "ok": True,
                "scene_state": {
                    "source_label": self.source_label,
                    "sequence": self.count,
                    "fresh": True,
                },
            }

        return _provider

    def materialization_fact(self, *, resident_low_frequency: bool = False) -> dict[str, Any]:
        return {
            "capture_activity": {
                "source_id": self.source_label,
                "resident_low_frequency": bool(resident_low_frequency),
            },
            "binding": {},
            "capture_transport": {},
            "capture_source": {},
        }

    def close(self, reason: str = "") -> None:
        self.closed = True

    def summary(self) -> dict[str, Any]:
        return {"closed": self.closed, "active_lease_count": 0, "source_label": self.source_label}


class _ObservationFactory:
    def __call__(self, path: Path, session_id: str) -> _ObservationRuntime:
        return _ObservationRuntime(session_id, path.name)


def _window(
    hwnd: int,
    *,
    title: str = "Game A",
    class_name: str = "GameAWindow",
    executable: str = r"C:\\Games\\GameA.exe",
    pid: int = 1000,
) -> WindowInfo:
    rect = RectInfo(100, 100, 900, 700)
    client = RectInfo(110, 130, 890, 690)
    return WindowInfo(
        hwnd=int(hwnd),
        title=title,
        rect=rect,
        client_rect=client,
        class_name=class_name,
        dpi=144,
        process_id=int(pid),
        process_executable=executable,
    )


def _wait_until(predicate, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition not reached before timeout")


def test_wb1_profile_rejects_volatile_runtime_identity_and_store_never_persists_binding(tmp_path: Path) -> None:
    with pytest.raises(ProductWindowTargetError) as exc:
        WindowTargetProfile.from_dict(
            {
                "profile_id": "game-a",
                "title_identity": {"mode": "exact", "value": "Game A"},
                "application_identity": {"process_executable": "GameA.exe"},
                "hwnd": 12345,
            }
        )
    assert exc.value.code == WINDOW_TARGET_PROFILE_VOLATILE_FIELD_FORBIDDEN

    path = tmp_path / "window-targets" / "profiles.json"
    service = _MutableWindowService([_window(101)])
    authority = ProductWindowTargetAuthority(
        window_service=service,
        repository=WindowTargetProfileRepository(path),
        now_ms=lambda: 123456,
    )
    bound = authority.bind_selected_window(_window(101), profile_id="game-a", display_name="Game A")
    assert bound.status == STATUS_BOUND_RESOLVED
    assert bound.runtime_lease["runtime_hwnd"] == 101

    persisted = json.loads(path.read_text(encoding="utf-8"))
    assert persisted["revision"] == 1
    assert len(persisted["profiles"]) == 1
    profile_payload = persisted["profiles"][0]
    assert profile_payload["profile_id"] == "game-a"
    serialized_profile = json.dumps(profile_payload, ensure_ascii=False).casefold()
    for forbidden in ("hwnd", '"pid"', "process_id", "client_rect", "window_rect", "dpi", "binding_generation", "window_generation"):
        assert forbidden not in serialized_profile

    restarted = ProductWindowTargetAuthority(
        window_service=service,
        repository=WindowTargetProfileRepository(path),
    )
    restart_snapshot = restarted.snapshot()
    assert restart_snapshot.status == STATUS_UNBOUND
    assert restart_snapshot.active_profile_id == ""
    assert restart_snapshot.runtime_lease == {}
    assert restarted.list_profiles()[0]["profile_id"] == "game-a"


def test_wb1_strict_binding_ignores_foreground_and_reidentifies_after_relaunch(tmp_path: Path) -> None:
    first_a = _window(101, pid=1001)
    browser_b = _window(
        202,
        title="Browser B",
        class_name="BrowserWindow",
        executable=r"C:\\Browser\\browser.exe",
        pid=2002,
    )
    service = _MutableWindowService([first_a, browser_b])
    service.foreground = browser_b
    authority = ProductWindowTargetAuthority(
        window_service=service,
        repository=WindowTargetProfileRepository(tmp_path / "profiles.json"),
        now_ms=lambda: 1000 + service.list_calls,
    )

    first = authority.bind_selected_window(first_a, profile_id="game-a")
    assert first.status == STATUS_BOUND_RESOLVED
    assert first.binding_mode == BINDING_MODE_STRICT
    assert first.runtime_lease["runtime_hwnd"] == 101
    first_binding_generation = first.binding_generation
    first_window_generation = first.window_generation

    # Alt+Tab / foreground change is deliberately irrelevant to strict product binding.
    service.foreground = browser_b
    same = authority.resolve_active(reason="foreground_changed_elsewhere")
    assert same.status == STATUS_BOUND_RESOLVED
    assert same.runtime_lease["runtime_hwnd"] == 101
    assert same.binding_generation == first_binding_generation
    assert same.window_generation == first_window_generation
    assert service.foreground_calls == 0

    # Closing A invalidates the runtime lease and does not fall back to B.
    service.windows = [browser_b]
    unavailable = authority.resolve_active(reason="target_closed")
    assert unavailable.status == STATUS_BOUND_TARGET_UNAVAILABLE
    assert unavailable.runtime_lease == {}
    assert unavailable.active_profile_id == "game-a"
    assert unavailable.binding_generation == first_binding_generation
    assert unavailable.window_generation > first_window_generation

    # Relaunching the same durable application identity may resolve a new HWND.
    second_a = _window(303, pid=3003)
    service.windows = [browser_b, second_a]
    rebound = authority.resolve_active(reason="target_reopened")
    assert rebound.status == STATUS_BOUND_RESOLVED
    assert rebound.runtime_lease["runtime_hwnd"] == 303
    assert rebound.runtime_lease["runtime_pid"] == 3003
    assert rebound.binding_generation == first_binding_generation
    assert rebound.window_generation > unavailable.window_generation
    assert rebound.active_profile["profile_id"] == "game-a"
    assert service.foreground_calls == 0


def test_wb1_duplicate_durable_matches_fail_closed_without_guessing(tmp_path: Path) -> None:
    first = _window(101, pid=1001)
    second = _window(102, pid=1002)
    service = _MutableWindowService([first])
    authority = ProductWindowTargetAuthority(
        window_service=service,
        repository=WindowTargetProfileRepository(tmp_path / "profiles.json"),
    )
    resolved = authority.bind_selected_window(first, profile_id="game-a")
    assert resolved.status == STATUS_BOUND_RESOLVED

    service.windows = [first, second]
    ambiguous = authority.resolve_active(reason="second_matching_instance_appeared")
    assert ambiguous.status == STATUS_BOUND_TARGET_AMBIGUOUS
    assert ambiguous.matched_window_count == 2
    assert ambiguous.runtime_lease == {}
    assert ambiguous.active_profile_id == "game-a"
    assert "fail closed" in ambiguous.reason
    assert service.foreground_calls == 0


def test_wb1_resident_host_projects_binding_authority_without_execution_authority(tmp_path: Path) -> None:
    service = _MutableWindowService([_window(101)])
    authority = ProductWindowTargetAuthority(
        window_service=service,
        repository=WindowTargetProfileRepository(tmp_path / "profiles.json"),
    )
    host = ResidentApplicationHost(
        window_target_authority=authority,
        journal_path=None,
        unresolved_work_path=tmp_path / "unresolved.json",
    )
    try:
        payload = host.bind_window_target_window(_window(101), profile_id="game-a")
        assert payload["status"] == STATUS_BOUND_RESOLVED
        assert payload["runner_authority"] is False
        assert payload["runtime_plan_authority"] is False
        assert payload["capture_authority"] is False
        assert payload["input_authority"] is False
        assert payload["learning_authority"] is False
        assert payload["foreground_fallback_enabled"] is False
        assert payload["automatic_guessing_enabled"] is False
        assert payload["automatic_reidentification_enabled"] is True

        health = host.health().to_dict()
        assert health["window_target_binding_enabled"] is True
        assert health["window_target_binding"]["active_profile_id"] == "game-a"
        assert health["window_target_binding"]["runtime_lease"]["runtime_hwnd"] == 101
        assert health["host_direct_input_enabled"] is False
        assert health["host_runtime_plan_generation_enabled"] is False
    finally:
        host.shutdown(timeout=1.0)


def test_wb1_source_reconfiguration_invalidates_cached_scene_and_capture_truth(tmp_path: Path) -> None:
    source_a = tmp_path / "source_a.blueprint_v2.json"
    source_b = tmp_path / "source_b.blueprint_v2.json"
    source_a.write_text("{}", encoding="utf-8")
    source_b.write_text("{}", encoding="utf-8")
    context = ResidentEnvironmentContext(
        session_factory=_ObservationFactory(),
        minimum_low_frequency_interval_ms=10,
    )
    try:
        context.configure(
            mode=OBSERVATION_MODE_LOW_FREQUENCY,
            source_blueprint_path=source_a,
            low_frequency_interval_ms=10,
        )
        _wait_until(lambda: bool(context.snapshot().last_observation))
        _wait_until(lambda: bool(context.snapshot().last_capture_activity))
        before = context.snapshot()
        assert before.last_observation["source_label"] == source_a.name
        assert before.last_capture_activity

        after = context.configure(
            mode=OBSERVATION_MODE_DISABLED,
            source_blueprint_path=source_b,
        )
        assert after.source_blueprint_path == str(source_b.resolve())
        assert after.last_observation == {}
        assert after.current_capture_activity == {}
        assert after.last_capture_activity == {}
        assert after.last_invalidation_reason == "observation_source_identity_changed"
        assert after.observation_generation > before.observation_generation
    finally:
        context.close()


def test_wb1_architecture_guard_new_authority_has_no_execution_capture_input_or_learning_imports() -> None:
    source = (ROOT / "automation_studio" / "product_window_target_binding.py").read_text(encoding="utf-8")
    repository = (ROOT / "automation_studio" / "window_target_profile_repository.py").read_text(encoding="utf-8")
    lowered = (source + "\n" + repository).casefold()
    forbidden_imports = (
        "runtime_plan.runner",
        "canonical_product_run_service",
        "canonical_application_run_service",
        "capture_backend_product",
        "generic_input_product",
        "input_service",
        "inputownership",
        "human_demonstration",
        "learned_capability",
        "deterministic_desktop_operator",
    )
    for token in forbidden_imports:
        assert f"import {token}" not in lowered
        assert f"from automation_studio.{token}" not in lowered
