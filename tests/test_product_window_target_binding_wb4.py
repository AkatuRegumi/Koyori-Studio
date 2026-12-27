from __future__ import annotations

import ast
import json
from pathlib import Path
import threading
import time
from typing import Any
from unittest.mock import patch

import pytest

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.product_window_target_binding import (
    ProductWindowTargetAuthority,
    ResolvedRuntimeWindowLease,
    STATUS_BOUND_RESOLVED,
    STATUS_BOUND_TARGET_UNAVAILABLE,
)
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_environment_context import (
    OBSERVATION_MODE_LOW_FREQUENCY,
    OBSERVATION_MODE_ON_DEMAND,
    ResidentEnvironmentContext,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.scene_state_postcondition_verification import read_scene_path
from automation_studio.semantic_observation_product_contract import (
    inspect_semantic_observation_facts,
    refresh_semantic_observation_projection,
)
from automation_studio.services.window_service import RectInfo, WindowInfo
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository

ROOT = Path(__file__).resolve().parents[1]
LEGACY_CAPTURE_PROJECT = ROOT / "examples" / "reactive_capture_source_window_binding_mss_v4246.blueprint_v2.json"


class _MutableWindowService:
    def __init__(self, windows: list[WindowInfo]) -> None:
        self.windows = list(windows)
        self.foreground_calls = 0

    def list_windows(self, *, exclude_hwnds=None, include_noise: bool = False) -> list[WindowInfo]:
        del include_noise
        excluded = {int(value) for value in (exclude_hwnds or [])}
        return [item for item in self.windows if int(item.hwnd) not in excluded]

    def window_info(self, hwnd: int) -> WindowInfo | None:
        return next((item for item in self.windows if int(item.hwnd) == int(hwnd)), None)

    def is_window_minimized(self, hwnd: int) -> bool:
        del hwnd
        return False

    def capture_target_health(self, hwnd: int) -> dict[str, int | bool]:
        info = self.window_info(hwnd)
        client = getattr(info, "client_rect", None) if info is not None else None
        return {
            "supported": True,
            "exists": info is not None,
            "minimized": False,
            "client_width": int(getattr(client, "width", 0) or 0),
            "client_height": int(getattr(client, "height", 0) or 0),
        }

    def foreground_window(self) -> WindowInfo | None:
        self.foreground_calls += 1
        raise AssertionError("WB4 product target truth must not foreground-fallback")


class _StaticProvider:
    def __init__(self, *, width: int = 320, height: int = 180) -> None:
        self.provider_id = "mss_window_client"
        self.width = int(width)
        self.height = int(height)
        self.closed = False
        self.window_generation = 1
        self.backend_generation = 1

    def capture_frame(self, *, frame_id: int, region: Any = None) -> FrameSnapshot:
        if region not in (None, (), []):
            raise AssertionError("unexpected backend ROI")
        return FrameSnapshot(
            width=self.width,
            height=self.height,
            pixel_format="RGB",
            data=bytes([19, 31, 47]) * (self.width * self.height),
            bytes_per_line=self.width * 3,
            frame_id=int(frame_id),
            timestamp="2026-09-01T00:00:00.000+00:00",
            source=self.provider_id,
            provider_id=self.provider_id,
            coordinate_space="window_client",
            region=(0, 0, self.width, self.height),
            metadata={
                "real_capture": True,
                "readonly_capture": True,
                "fallback_used": False,
                "window_generation": self.window_generation,
                "backend_generation": self.backend_generation,
                "device_generation": 1,
                "no_input": True,
            },
        )

    def close(self, reason: str = "closed") -> None:
        del reason
        self.closed = True

    def summary(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "real_capture": True,
            "readonly_capture": True,
            "fallback_used": False,
            "real_input": False,
            "closed": self.closed,
            "window_generation": self.window_generation,
            "backend_generation": self.backend_generation,
            "outstanding_frame_leases": 0,
        }


class _EvidenceObservationRuntime:
    def __init__(self, label: str, session_id: str) -> None:
        self.label = label
        self.session_id = session_id
        self.closed = False

    @property
    def scene_state_provider(self):
        def _provider() -> dict[str, Any]:
            return {
                "ok": True,
                "scene_state": {
                    "fresh": True,
                    "source_label": self.label,
                    "evidence_ids": [f"evidence:{self.label}"],
                    "action_targets": [
                        {
                            "target_id": f"target:{self.label}",
                            "coordinate_space": "window_client",
                            "x": 42,
                            "y": 24,
                        }
                    ],
                },
            }
        return _provider

    def materialization_fact(self, **_kwargs: Any) -> dict[str, Any]:
        return {
            "capture_activity": {
                "activity_class": "TEST_ONLY_READONLY_CAPTURE",
                "runtime_materialized": True,
            },
            "product_window_target_authority_consumed": False,
        }

    def close(self, reason: str = "") -> None:
        del reason
        self.closed = True

    def summary(self) -> dict[str, Any]:
        return {"closed": self.closed, "active_lease_count": 0}


class _EvidenceObservationFactory:
    def __call__(self, path: Path, session_id: str) -> _EvidenceObservationRuntime:
        return _EvidenceObservationRuntime(path.name, session_id)




def _wait_until(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition not reached before timeout")


def _window(
    hwnd: int,
    *,
    title: str = "WB4 Game A",
    class_name: str = "WB4GameWindow",
    executable: str = r"C:\Games\WB4GameA.exe",
    pid: int = 4004,
) -> WindowInfo:
    return WindowInfo(
        hwnd=int(hwnd),
        title=title,
        rect=RectInfo(100, 100, 436, 319),
        client_rect=RectInfo(108, 131, 428, 311),
        class_name=class_name,
        dpi=144,
        process_id=int(pid),
        process_executable=executable,
    )


def _authority(tmp_path: Path, service: _MutableWindowService, target: WindowInfo) -> ProductWindowTargetAuthority:
    authority = ProductWindowTargetAuthority(
        window_service=service,
        repository=WindowTargetProfileRepository(tmp_path / "profiles.json"),
        now_ms=lambda: 20_000,
    )
    snapshot = authority.bind_selected_window(target, profile_id="wb4-game-a", display_name="WB4 Game A")
    assert snapshot.status == STATUS_BOUND_RESOLVED
    return authority


def _target_role_payload() -> dict[str, Any]:
    payload = json.loads(LEGACY_CAPTURE_PROJECT.read_text(encoding="utf-8"))
    payload["name"] = "WB4 Product Target Lineage Capture"
    payload["resources"] = [
        item for item in payload["resources"] if item.get("resource_type") != "window_binding"
    ]
    capture = next(item for item in payload["resources"] if item["resource_type"] == "capture_source")
    capture["id"] = "capture_source:wb4_primary_window"
    capture["value"].pop("window_binding_id", None)
    capture["value"]["source_id"] = "capture_source:wb4_primary_window"
    capture["value"]["target_role"] = "primary"
    scene = next(item for item in payload["nodes"] if item["id"] == "scene_source")
    scene["params"]["capture_source_id"] = "capture_source:wb4_primary_window"
    return payload


def _write_target_role_project(tmp_path: Path) -> Path:
    path = tmp_path / "wb4_primary_target.blueprint_v2.json"
    path.write_text(json.dumps(_target_role_payload(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def test_wb4_resident_snapshot_records_exact_product_binding_and_frame_lineage(tmp_path: Path) -> None:
    project_path = _write_target_role_project(tmp_path)
    target = _window(401, pid=4401)
    service = _MutableWindowService([target])
    authority = _authority(tmp_path, service, target)

    with patch(
        "automation_studio.capture_backend_product.create_explicit_mss_provider",
        return_value=_StaticProvider(),
    ):
        context = ResidentEnvironmentContext(
            capture_window_service=service,
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
            window_target_snapshot_provider=authority.snapshot,
        )
        try:
            context.configure(mode=OBSERVATION_MODE_ON_DEMAND, source_blueprint_path=project_path)
            observed = context.observe_once()
            assert observed.ok, observed.to_dict()
            snapshot = context.snapshot()
        finally:
            context.close()

    active = authority.snapshot().to_dict()
    active_lease = dict(active["runtime_lease"])
    assert snapshot.window_target_lineage["active_profile_id"] == "wb4-game-a"
    assert snapshot.window_target_lineage["binding_generation"] == active["binding_generation"]
    assert snapshot.window_target_lineage["window_generation"] == active["window_generation"]
    assert snapshot.window_target_lineage["runtime_lease_id"] == active_lease["lease_id"]

    lineage = dict(snapshot.last_observation_lineage)
    assert lineage["source_blueprint_path"] == str(project_path.resolve())
    assert lineage["product_window_target_authority_consumed"] is True
    assert lineage["product_window_target_role"] == "primary"
    assert lineage["product_window_target_profile_id"] == "wb4-game-a"
    assert lineage["product_window_target_lease_id"] == active_lease["lease_id"]
    assert lineage["product_binding_generation"] == active["binding_generation"]
    assert lineage["product_window_generation"] == active["window_generation"]
    assert lineage["runtime_hwnd"] == 401
    frame = dict(lineage["frame"])
    assert frame["frame_id"] > 0
    assert frame["source_generation"] > 0
    assert frame["backend_generation"] > 0
    assert frame["window_generation"] == active["window_generation"]
    assert frame["product_window_target_lease_id"] == active_lease["lease_id"]
    assert frame["product_binding_generation"] == active["binding_generation"]
    assert frame["product_window_generation"] == active["window_generation"]
    assert service.foreground_calls == 0


def test_wb4_host_binding_change_clears_cached_scene_evidence_action_targets_and_capture_diagnostics(tmp_path: Path) -> None:
    source = tmp_path / "semantic_source.blueprint_v2.json"
    source.write_text("{}", encoding="utf-8")
    game_a = _window(401, pid=4401)
    game_b = _window(
        402,
        title="WB4 Game B",
        class_name="WB4GameBWindow",
        executable=r"C:\Games\WB4GameB.exe",
        pid=4402,
    )
    service = _MutableWindowService([game_a, game_b])
    authority = _authority(tmp_path, service, game_a)
    context = ResidentEnvironmentContext(
        session_factory=_EvidenceObservationFactory(),
        window_target_snapshot_provider=authority.snapshot,
    )
    host = ResidentApplicationHost(
        window_target_authority=authority,
        environment_context=context,
        journal_path=None,
        unresolved_work_path=tmp_path / "unresolved.json",
    )
    try:
        host.configure_environment_observation(
            mode=OBSERVATION_MODE_ON_DEMAND,
            source_blueprint_path=source,
        )
        observed = host.observe_environment_once()
        assert observed.ok
        before = host.environment_snapshot()
        assert before.last_observation["evidence_ids"]
        assert before.last_observation["action_targets"]
        assert before.last_observation_lineage

        rebound = host.bind_window_target_window(
            game_b,
            profile_id="wb4-game-b",
            display_name="WB4 Game B",
        )
        assert rebound["status"] == STATUS_BOUND_RESOLVED
        after = host.environment_snapshot()
        assert after.last_observation == {}
        assert after.current_capture_activity == {}
        assert after.last_capture_activity == {}
        assert after.last_observation_lineage == {}
        assert after.last_invalidation_reason == "window_target_binding_generation_changed"
        assert after.window_target_lineage["active_profile_id"] == "wb4-game-b"
        assert after.window_target_lineage["binding_generation"] == rebound["binding_generation"]
        assert after.window_target_lineage["window_generation"] == rebound["window_generation"]
    finally:
        host.shutdown(timeout=1.0)


def test_wb4_external_target_loss_and_recreation_advance_lineage_and_invalidate_old_truth_even_without_host_notification(tmp_path: Path) -> None:
    source = tmp_path / "semantic_source.blueprint_v2.json"
    source.write_text("{}", encoding="utf-8")
    old_window = _window(401, pid=4401)
    service = _MutableWindowService([old_window])
    authority = _authority(tmp_path, service, old_window)
    context = ResidentEnvironmentContext(
        session_factory=_EvidenceObservationFactory(),
        window_target_snapshot_provider=authority.snapshot,
    )
    try:
        context.configure(mode=OBSERVATION_MODE_ON_DEMAND, source_blueprint_path=source)
        assert context.observe_once().ok
        before = context.snapshot()
        assert before.last_observation
        old_binding_generation = int(before.window_target_lineage["binding_generation"])
        old_window_generation = int(before.window_target_lineage["window_generation"])

        service.windows = []
        unavailable = authority.resolve_active(reason="wb4_target_closed")
        assert unavailable.status == STATUS_BOUND_TARGET_UNAVAILABLE
        lost = context.snapshot()
        assert lost.last_observation == {}
        assert lost.last_observation_lineage == {}
        assert lost.last_invalidation_reason == "window_target_generation_changed"
        assert lost.window_target_lineage["binding_generation"] == old_binding_generation
        assert lost.window_target_lineage["window_generation"] > old_window_generation
        unavailable_generation = int(lost.window_target_lineage["window_generation"])

        replacement = _window(777, pid=4777)
        service.windows = [replacement]
        resolved = authority.resolve_active(reason="wb4_target_reopened")
        assert resolved.status == STATUS_BOUND_RESOLVED
        reopened = context.snapshot()
        assert reopened.last_observation == {}
        assert reopened.last_observation_lineage == {}
        assert reopened.window_target_lineage["binding_generation"] == old_binding_generation
        assert reopened.window_target_lineage["window_generation"] > unavailable_generation
        assert reopened.window_target_lineage["runtime_hwnd"] == 777
        assert reopened.window_target_lineage["runtime_pid"] == 4777
    finally:
        context.close()



def test_wb4_low_frequency_real_product_session_cannot_republish_old_target_truth_after_target_loss(tmp_path: Path) -> None:
    project_path = _write_target_role_project(tmp_path)
    target = _window(401, pid=4401)
    service = _MutableWindowService([target])
    authority = _authority(tmp_path, service, target)

    with patch(
        "automation_studio.capture_backend_product.create_explicit_mss_provider",
        side_effect=lambda *args, **kwargs: _StaticProvider(),
    ):
        context = ResidentEnvironmentContext(
            capture_window_service=service,
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
            window_target_snapshot_provider=authority.snapshot,
            minimum_low_frequency_interval_ms=10,
        )
        try:
            context.configure(
                mode=OBSERVATION_MODE_LOW_FREQUENCY,
                source_blueprint_path=project_path,
                low_frequency_interval_ms=10,
            )
            _wait_until(lambda: bool(context.snapshot().last_observation))
            before = context.snapshot()
            assert before.last_observation_lineage["product_window_target_profile_id"] == "wb4-game-a"

            service.windows = []
            unavailable = authority.resolve_active(reason="wb4_low_frequency_target_closed")
            assert unavailable.status == STATUS_BOUND_TARGET_UNAVAILABLE
            invalidated = context.snapshot()
            assert invalidated.last_observation == {}
            assert invalidated.last_observation_lineage == {}
            assert invalidated.current_capture_activity == {}
            assert invalidated.last_capture_activity == {}

            _wait_until(lambda: not context.snapshot().observation_thread_alive)
            terminal = context.snapshot()
            assert terminal.last_observation == {}
            assert terminal.last_observation_lineage == {}
            assert "OBSERVATION_CYCLE_FAILED" in terminal.last_error
            assert "CAPTURE_SOURCE_PRODUCT_TARGET_LEASE_INVALID" in terminal.last_error
        finally:
            context.close()

@pytest.mark.parametrize("mode,transition", [
    (OBSERVATION_MODE_ON_DEMAND, "rebind"),
    (OBSERVATION_MODE_ON_DEMAND, "unbind"),
    (OBSERVATION_MODE_ON_DEMAND, "recreate"),
    (OBSERVATION_MODE_ON_DEMAND, "context_reset"),
    (OBSERVATION_MODE_LOW_FREQUENCY, "rebind"),
    (OBSERVATION_MODE_LOW_FREQUENCY, "unbind"),
    (OBSERVATION_MODE_LOW_FREQUENCY, "recreate"),
])
@pytest.mark.parametrize("operation", ["observe_fresh_once", "observe_fresh_with_detached_visual_frame", "detach_visual_frame"])
def test_resident_rejects_inflight_old_generation_and_recovers_through_formal_materialization(
    tmp_path: Path, mode: str, operation: str, transition: str,
) -> None:
    project_path = _write_target_role_project(tmp_path)
    target = _window(401, pid=4401)
    service = _MutableWindowService([target])
    authority = _authority(tmp_path, service, target)
    providers: list[_StaticProvider] = []
    transition_pending = False
    published: list[dict[str, Any]] = []

    class ChangingProvider(_StaticProvider):
        def capture_frame(self, **kwargs: Any) -> FrameSnapshot:
            nonlocal transition_pending
            frame = super().capture_frame(**kwargs)
            if transition_pending:
                transition_pending = False
                if transition == "unbind":
                    authority.unbind()
                elif transition == "recreate":
                    service.windows = [_window(777, pid=4777)]
                    authority.resolve_active(reason="external_window_recreated")
                elif transition == "context_reset":
                    context.notify_window_target_binding_changed()
                else:
                    authority.bind_selected_window(target, profile_id="wb4-game-a")
                # Cover both a notified invalidation and a rebind with no UI poll.
                if transition != "rebind":
                    assert context.snapshot().last_observation == {}
            return frame

    def create_provider(*_args: Any, **_kwargs: Any) -> ChangingProvider:
        provider = ChangingProvider()
        providers.append(provider)
        return provider

    with patch("automation_studio.capture_backend_product.create_explicit_mss_provider", side_effect=create_provider):
        context = ResidentEnvironmentContext(
            capture_window_service=service,
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
            window_target_snapshot_provider=authority.snapshot,
            visual_projection_observer=lambda scene, _session: published.append(dict(scene)),
        )
        try:
            context.configure(mode=mode, source_blueprint_path=project_path, low_frequency_interval_ms=60_000)
            if mode == OBSERVATION_MODE_LOW_FREQUENCY:
                _wait_until(lambda: bool(context.snapshot().last_observation))
                # Ensure the initial publication is complete before the adversarial cycle.
                with context._session_cycle_lock:
                    pass
            else:
                assert context.observe_fresh_once().ok
            old = context.snapshot().last_observation_lineage
            publication_count = len(published)
            transition_pending = True
            result = getattr(context, operation)()
            observation = result[0] if isinstance(result, tuple) else result
            assert not observation.ok, "an old target lease must not return fresh usable truth"
            if isinstance(result, tuple):
                assert not result[1].ok
                assert result[1].payload == b""
            assert context.snapshot().last_observation == {}
            assert context.snapshot().last_observation_lineage == {}
            assert len(published) == publication_count

            replacement = service.windows[0]
            if transition == "unbind":
                authority.bind_selected_window(replacement, profile_id="wb4-game-a")
            context.notify_window_target_binding_changed()
            if mode == OBSERVATION_MODE_LOW_FREQUENCY:
                _wait_until(lambda: bool(context.snapshot().last_observation))
            fresh = context.observe_fresh_once()
            assert fresh.ok
            new = context.snapshot().last_observation_lineage
            if transition != "context_reset":
                assert new["product_window_target_lease_id"] != old["product_window_target_lease_id"]
            assert new["frame"]["materialization_id"] != old["frame"]["materialization_id"]
            assert new["observation_context_generation"] > old["observation_context_generation"]
            assert new["product_binding_generation"] == authority.snapshot().binding_generation
            assert new["product_window_generation"] == authority.snapshot().window_generation
            assert new["frame"]["product_window_target_lease_id"] == new["product_window_target_lease_id"]
            assert service.foreground_calls == 0
        finally:
            context.close()
    assert providers and all(provider.closed for provider in providers)


@pytest.mark.parametrize("legacy_keys", [False, True])
def test_product_window_lease_round_trip_preserves_exact_generation_and_runtime_identity(
    tmp_path: Path, legacy_keys: bool,
) -> None:
    target = _window(401, pid=4401)
    authority = _authority(tmp_path, _MutableWindowService([target]), target)
    original = authority.resolve_role_lease("primary")
    payload = original.to_dict()
    if legacy_keys:
        payload["resolved_hwnd"] = payload.pop("runtime_hwnd")
        payload["process_id"] = payload.pop("runtime_pid")
    restored = ResolvedRuntimeWindowLease.from_dict(payload)
    assert restored == original
    assert authority.validate_runtime_lease(restored).hwnd == target.hwnd


def test_resident_accepts_new_backend_generation_without_relabeling_old_frame(tmp_path: Path) -> None:
    source = _write_target_role_project(tmp_path)
    target = _window(401, pid=4401)
    windows = _MutableWindowService([target])
    authority = _authority(tmp_path, windows, target)
    provider = _StaticProvider()
    with patch("automation_studio.capture_backend_product.create_explicit_mss_provider", return_value=provider):
        context = ResidentEnvironmentContext(
            capture_window_service=windows,
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
            window_target_snapshot_provider=authority.snapshot,
        )
        try:
            context.configure(mode=OBSERVATION_MODE_LOW_FREQUENCY, source_blueprint_path=source, low_frequency_interval_ms=60_000)
            _wait_until(lambda: bool(context.snapshot().last_observation))
            old = context.snapshot().last_observation_lineage
            provider.backend_generation += 1
            assert context.observe_fresh_once().ok
            new = context.snapshot().last_observation_lineage
            assert new["frame"]["backend_generation"] == old["frame"]["backend_generation"] + 1
            assert new["frame"]["source_generation"] == old["frame"]["source_generation"] + 1
            assert new["product_window_target_lease_id"] == old["product_window_target_lease_id"]
            assert old["frame"]["backend_generation"] == 1
        finally:
            context.close()
    assert provider.closed


@pytest.mark.parametrize("scene_path", ["ui.panel.open", "facts.alert.active"])
def test_generation_change_withholds_old_semantic_true_blocks_skill_submission_and_accepts_new_truth(
    tmp_path: Path, scene_path: str,
) -> None:
    from test_v4_500_0_verified_gameplay_skill_binding import _services, _postcondition, CAPABILITY_ID
    from automation_studio.verified_gameplay_skill_binding import VerifiedGameplaySkillBindingError

    payload = _target_role_payload()
    scene_node = next(node for node in payload["nodes"] if node["id"] == "scene_source")
    scene_node["params"]["perception_profile"]["observation_mode"] = "observer_scene"
    scene_node["params"]["evidence_resolution_profile"]["required_coordinate_space"] = "window_client"
    scene_node["params"]["evidence_fusion_profile"] = {
        "schema_version": "evidence_fusion_profile_v0_1", "profile_id": "semantic_no_fusion", "enabled": False,
    }
    scene_node["params"]["perception_profile"]["observers"] = [{
        "observer_id": "semantic_presence", "observer_type": "rgb_color_region", "enabled": True,
        "params": {"target_rgb": [19, 31, 47], "tolerance": 0, "min_pixels": 60},
        "output": {"kind": "presence_flag", "scene_path": scene_path, "present_value": True},
    }]
    source = tmp_path / "semantic.blueprint_v2.json"
    source.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    target = _window(401, pid=4401)
    windows = _MutableWindowService([target])
    authority = _authority(tmp_path, windows, target)
    pending = False
    providers: list[_StaticProvider] = []

    class RebindingProvider(_StaticProvider):
        def capture_frame(self, **kwargs: Any) -> FrameSnapshot:
            nonlocal pending
            frame = super().capture_frame(**kwargs)
            if pending:
                pending = False
                authority.bind_selected_window(target, profile_id="wb4-game-a")
            return frame

    def create_provider(*_args: Any, **_kwargs: Any) -> RebindingProvider:
        provider = RebindingProvider()
        providers.append(provider)
        return provider

    with patch("automation_studio.capture_backend_product.create_explicit_mss_provider", side_effect=create_provider):
        context = ResidentEnvironmentContext(
            capture_window_service=windows,
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
            window_target_snapshot_provider=authority.snapshot,
        )
        try:
            context.configure(mode=OBSERVATION_MODE_ON_DEMAND, source_blueprint_path=source)
            before = context.observe_fresh_once()
            assert before.ok and read_scene_path(before.scene_state, scene_path) == (True, True)
            projection = inspect_semantic_observation_facts(source, environment=context.snapshot().to_dict())
            row = next(row for row in projection["rows"] if row["scene_path"] == scene_path)
            assert row["authoring_value_available"] and row["authoring_value"] is True

            skill, body_ref, inbox, host, library, verifier_calls = _services(tmp_path)
            host.observe_environment_fresh_once = context.observe_fresh_once
            pending = True
            with pytest.raises(VerifiedGameplaySkillBindingError, match="PRE_ACTION_SCENE_UNAVAILABLE"):
                skill.verify(
                    body_action_ref=body_ref, backend_id="targeted_win32_message",
                    capability_id=CAPABILITY_ID, display_name="Generic semantic skill",
                    description="Generation admission", goal_intent="bounded_action",
                    expected_postcondition=_postcondition(),
                    required_scene_preconditions=[{"scene_path": scene_path, "operator": "eq", "expected": True}],
                    operator_confirmed_real_input=True,
                )
            assert inbox.requests == [] and verifier_calls == []
            assert library.load().state["revision"] == 0
            unavailable = refresh_semantic_observation_projection(projection, context.snapshot().to_dict())
            row = next(row for row in unavailable["rows"] if row["scene_path"] == scene_path)
            assert not row["authoring_value_available"]
            assert unavailable["source_status"] == "NO_OBSERVATION"
            after = context.observe_fresh_once()
            assert after.ok and read_scene_path(after.scene_state, scene_path) == (True, True)
            recovered = refresh_semantic_observation_projection(projection, context.snapshot().to_dict())
            row = next(row for row in recovered["rows"] if row["scene_path"] == scene_path)
            assert row["authoring_value_available"] and row["authoring_value"] is True
            old_frame = before.scene_state["perception"]["frame_manifest"]
            new_frame = after.scene_state["perception"]["frame_manifest"]
            assert old_frame["materialization_id"] != new_frame["materialization_id"]
            assert old_frame["window_generation"] != new_frame["window_generation"]
        finally:
            context.close()
    assert providers and all(provider.closed for provider in providers)


def test_wb4_source_and_target_generation_invalidation_is_backend_truth_not_shell_hiding() -> None:
    path = ROOT / "automation_studio" / "resident_environment_context.py"
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    methods = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert "_invalidate_cached_observation_truth_locked" in methods
    assert "_sync_window_target_lineage" in methods
    assert "notify_window_target_binding_changed" in methods
    assert "window_target_lineage" in source
    assert "last_observation_lineage" in source
    assert "koyori_desktop_shell" not in source.casefold()
    assert "RuntimeSession" not in source
    assert "WindowTargetRunner" not in source


def test_wb4_wb3_stale_input_lease_guard_remains_the_action_target_dispatch_barrier() -> None:
    source = (ROOT / "automation_studio" / "generic_input_product.py").read_text(encoding="utf-8")
    bounded = (ROOT / "automation_studio" / "external_bounded_input.py").read_text(encoding="utf-8")
    combined = source + "\n" + bounded
    assert "window_target_lease_validator" in combined
    assert "EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_LEASE_INVALID" in combined
    assert "product_binding_generation" in combined
    assert "product_window_generation" in combined
    # WB4 does not add a second action-target/binding executor.  The existing
    # WB3 dispatch boundary is where stale target coordinates are prevented from
    # causing input after binding/window generation changes.
    assert "ActionTargetRunner" not in combined
    assert "WindowBindingRunner" not in combined
