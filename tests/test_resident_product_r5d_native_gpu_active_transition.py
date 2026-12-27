from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
import threading
import time

from automation_studio.blueprint_runtime_product import (
    CANONICAL_TERMINAL_CLEANUP_DIAGNOSTIC_KEY,
    compile_saved_blueprint_product,
)
from automation_studio.capture_activity_profile import (
    CAPTURE_PROFILE_ACTIVE_DESKTOP,
    CAPTURE_PROFILE_ACTIVE_WINDOW,
    CAPTURE_PROFILE_CRUISE,
    CAPTURE_PROFILE_OTHER,
    classify_capture_activity,
)
from automation_studio.capture_backend_product import materialize_capture_backend_product
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.canonical_product_run_service_v4254 import V4254_MINIMAL_PROJECT
from automation_studio.io_transport_resources import (
    CaptureTransportResource,
    IOTransportContractError,
    TRANSPORT_SILENT_FALLBACK_FORBIDDEN,
)
from automation_studio.native_dxgi_gpu_surface import NATIVE_DXGI_GPU_PROVIDER_ID
from automation_studio.native_gpu_observer_g5 import (
    DeterministicG5WindowService,
    DeterministicNativeDxgiGpuObserverHostTransport,
    G5_DXGI_BLUEPRINT,
    G5_WGC_BLUEPRINT,
    _dxgi_registry,
    _wgc_registry,
)
from automation_studio.native_wgc_gpu_color_observer_g3 import (
    DeterministicNativeWgcGpuColorHostTransport,
)
from automation_studio.native_wgc_gpu_surface import NATIVE_WGC_GPU_PROVIDER_ID
from automation_studio.product_run_viewmodel import ProductRunViewProjector
from automation_studio.resident_application_host import (
    HOST_STATE_QUARANTINED,
    ResidentApplicationHost,
)
from automation_studio.resident_environment_context import (
    OBSERVATION_MODE_ACTIVE_TASK,
    OBSERVATION_MODE_LOW_FREQUENCY,
    ResidentEnvironmentContext,
)
from automation_studio.resident_hud_presenter import present_resident_state
from automation_studio.resident_local_control import _jsonable
from automation_studio.resident_state_projection import project_resident_state

ROOT = Path(__file__).resolve().parents[1]
MINIMAL_PROJECT = ROOT / V4254_MINIMAL_PROJECT


def _wait_until(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition not reached before timeout")


class _CruiseRuntime:
    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.closed = False
        self.count = 0

    @property
    def scene_state_provider(self):
        def _provider():
            if self.closed:
                raise RuntimeError("closed")
            self.count += 1
            return {"scene_state": {"fresh": True, "count": self.count}}

        return _provider

    def materialization_fact(self, *, resident_low_frequency: bool = False):
        activity = classify_capture_activity(
            binding={"provider_id": "mss_virtual_desktop", "coordinate_space": "screen"},
            transport={"provider_id": "mss_virtual_desktop", "transport_id": "cruise", "fallback_policy": "none"},
            source={"source_id": "cruise.desktop", "source_kind": "virtual_desktop", "coordinate_space": "screen"},
            resident_low_frequency=resident_low_frequency,
            runtime_materialized=True,
        )
        return {
            "binding": {"provider_id": "mss_virtual_desktop", "coordinate_space": "screen"},
            "capture_transport": {"provider_id": "mss_virtual_desktop", "transport_id": "cruise", "fallback_policy": "none"},
            "capture_source": {"source_id": "cruise.desktop", "source_kind": "virtual_desktop", "coordinate_space": "screen"},
            "capture_activity": activity.to_dict(),
        }

    def close(self, _reason: str = "") -> None:
        self.closed = True

    def summary(self):
        return {"closed": self.closed, "active_lease_count": 0}


class _CruiseFactory:
    def __init__(self) -> None:
        self.created: list[_CruiseRuntime] = []
        self.lock = threading.Lock()

    def __call__(self, _path: Path, session_id: str) -> _CruiseRuntime:
        runtime = _CruiseRuntime(session_id)
        with self.lock:
            self.created.append(runtime)
        return runtime


def _native_materialization(path: str, *, window: bool):
    compiled = compile_saved_blueprint_product(ROOT / path)
    if window:
        transport = DeterministicNativeWgcGpuColorHostTransport()
        runtime = materialize_capture_backend_product(
            compiled.plan,
            run_id="r5d-wgc-materialization",
            window_service=DeterministicG5WindowService(),
            capture_provider_registry=_wgc_registry(transport),
        )
    else:
        transport = DeterministicNativeDxgiGpuObserverHostTransport()
        runtime = materialize_capture_backend_product(
            compiled.plan,
            run_id="r5d-dxgi-materialization",
            capture_provider_registry=_dxgi_registry(transport),
        )
    assert runtime is not None
    return runtime


def test_r5d_typed_capture_profiles_classify_existing_facts_without_selecting_backends() -> None:
    cruise = classify_capture_activity(
        binding={"provider_id": "mss_virtual_desktop", "coordinate_space": "screen"},
        transport={"provider_id": "mss_virtual_desktop", "fallback_policy": "none"},
        source={"source_kind": "virtual_desktop", "coordinate_space": "screen"},
        resident_low_frequency=True,
        runtime_materialized=True,
    )
    window = classify_capture_activity(
        binding={"provider_id": NATIVE_WGC_GPU_PROVIDER_ID, "coordinate_space": "window_client"},
        transport={"provider_id": NATIVE_WGC_GPU_PROVIDER_ID, "fallback_policy": "none"},
        source={"source_kind": "window_client", "coordinate_space": "window_client"},
        runtime_materialized=True,
    )
    desktop = classify_capture_activity(
        binding={"provider_id": NATIVE_DXGI_GPU_PROVIDER_ID, "coordinate_space": "screen"},
        transport={"provider_id": NATIVE_DXGI_GPU_PROVIDER_ID, "fallback_policy": "none"},
        source={"source_kind": "virtual_desktop", "coordinate_space": "screen"},
        runtime_materialized=True,
    )
    python_wgc = classify_capture_activity(
        binding={"provider_id": "wgc_window", "coordinate_space": "window_client"},
        transport={"provider_id": "wgc_window", "fallback_policy": "none"},
        source={"source_kind": "window_client"},
        runtime_materialized=True,
    )

    assert cruise.profile == CAPTURE_PROFILE_CRUISE
    assert window.profile == CAPTURE_PROFILE_ACTIVE_WINDOW
    assert desktop.profile == CAPTURE_PROFILE_ACTIVE_DESKTOP
    assert python_wgc.profile == CAPTURE_PROFILE_OTHER
    assert window.to_dict()["provider_selection_authority"] is False
    assert desktop.to_dict()["input_authority"] is False


def test_r5d_transport_contract_still_forbids_hidden_fallback() -> None:
    try:
        CaptureTransportResource(
            transport_id="bad",
            provider_id=NATIVE_WGC_GPU_PROVIDER_ID,
            fallback_policy="automatic",
        ).validate()
    except IOTransportContractError as exc:
        assert exc.code == TRANSPORT_SILENT_FALLBACK_FORBIDDEN
    else:
        raise AssertionError("hidden capture fallback was unexpectedly admitted")


def test_r5d_saved_blueprint_standard_compiler_materializes_native_window_and_desktop_profiles() -> None:
    wgc = _native_materialization(G5_WGC_BLUEPRINT, window=True)
    dxgi = _native_materialization(G5_DXGI_BLUEPRINT, window=False)
    try:
        wgc_fact = wgc.materialization_fact()
        dxgi_fact = dxgi.materialization_fact()
        assert wgc_fact["capture_activity"]["profile"] == CAPTURE_PROFILE_ACTIVE_WINDOW
        assert wgc_fact["capture_activity"]["provider_id"] == NATIVE_WGC_GPU_PROVIDER_ID
        assert wgc_fact["capture_activity"]["source_kind"] == "window_client"
        assert wgc_fact["fallback"] is False

        assert dxgi_fact["capture_activity"]["profile"] == CAPTURE_PROFILE_ACTIVE_DESKTOP
        assert dxgi_fact["capture_activity"]["provider_id"] == NATIVE_DXGI_GPU_PROVIDER_ID
        assert dxgi_fact["capture_activity"]["source_kind"] == "virtual_desktop"
        assert dxgi_fact["fallback"] is False
    finally:
        wgc.close("r5d_test_complete")
        dxgi.close("r5d_test_complete")
    assert int(wgc.summary()["perception"]["active_lease_count"]) == 0
    assert int(dxgi.summary()["perception"]["active_lease_count"]) == 0


def test_r5d_product_view_and_hud_project_materialized_active_backend_as_read_only_fact() -> None:
    runtime = _native_materialization(G5_WGC_BLUEPRINT, window=True)
    try:
        projector = ProductRunViewProjector(
            run_id="r5d-active-window-projection",
            source_blueprint_path=str(ROOT / G5_WGC_BLUEPRINT),
        )
        assert projector.record_capture_materialized(runtime.materialization_fact()) is True
        run_payload = _jsonable(projector.snapshot())
        projected = project_resident_state(
            host_health={
                "host_id": "host.r5d",
                "host_epoch": "epoch.r5d",
                "process_id": 123,
                "state": "RUNNING",
                "active_run_id": "r5d-active-window-projection",
                "canonical_safety": {"state": "SAFE", "quarantined": False},
                "resident_observation": {
                    "configured_mode": "LOW_FREQUENCY",
                    "effective_mode": "ACTIVE_TASK",
                    "observation_thread_alive": False,
                    "observation_count": 1,
                },
            },
            inbox_health={"processing_request": False, "request_queue_enabled": False},
            active_run=run_payload,
            now_ms=100,
        )
        payload = projected.to_dict()
        assert payload["capture_profile"] == CAPTURE_PROFILE_ACTIVE_WINDOW
        assert payload["capture_backend_id"] == NATIVE_WGC_GPU_PROVIDER_ID
        assert payload["capture_source_kind"] == "window_client"
        assert payload["capture_runtime_materialized"] is True
        hud = present_resident_state(payload)
        assert "ACTIVE_WINDOW" in hud.detail
        assert NATIVE_WGC_GPU_PROVIDER_ID in hud.detail
    finally:
        runtime.close("r5d_projection_complete")


def test_r5d_cruise_exposes_real_low_frequency_capture_fact_and_yields_before_active_task() -> None:
    factory = _CruiseFactory()
    context = ResidentEnvironmentContext(
        session_factory=factory,
        minimum_low_frequency_interval_ms=10,
    )
    context.configure(
        mode=OBSERVATION_MODE_LOW_FREQUENCY,
        source_blueprint_path=MINIMAL_PROJECT,
        low_frequency_interval_ms=10,
    )
    _wait_until(lambda: context.snapshot().observation_count >= 1)
    before = context.snapshot()
    assert before.current_capture_activity["profile"] == CAPTURE_PROFILE_CRUISE
    assert before.current_capture_activity["provider_id"] == "mss_virtual_desktop"
    assert before.observation_thread_alive is True

    during = context.enter_active_task()
    assert during.effective_mode == OBSERVATION_MODE_ACTIVE_TASK
    assert during.observation_thread_alive is False
    assert during.active_observation_session_id == ""
    assert during.current_capture_activity == {}
    assert factory.created[0].closed is True
    context.close()


def test_r5d_unsafe_terminal_keeps_resident_cruise_yielded_until_canonical_safety_is_restored() -> None:
    factory = _CruiseFactory()
    context = ResidentEnvironmentContext(
        session_factory=factory,
        minimum_low_frequency_interval_ms=10,
    )
    service = CanonicalApplicationRunService()

    def _unsafe_execute(ticket, **_kwargs):
        service.abort_reservation(ticket, reason="r5d_test_terminal")
        return SimpleNamespace(
            service_diagnostics={
                CANONICAL_TERMINAL_CLEANUP_DIAGNOSTIC_KEY: {
                    "cleanup_complete": False,
                    "terminal_input_release_confirmed": False,
                }
            },
            receipt=SimpleNamespace(terminal_reason="r5d_test_terminal"),
        )

    service.execute = _unsafe_execute  # type: ignore[method-assign]
    host = ResidentApplicationHost(application_service=service, environment_context=context)
    host.configure_environment_observation(
        mode=OBSERVATION_MODE_LOW_FREQUENCY,
        source_blueprint_path=MINIMAL_PROJECT,
        low_frequency_interval_ms=10,
    )
    _wait_until(lambda: host.environment_snapshot().observation_count >= 1)
    assert len(factory.created) == 1

    submitted = host.submit(
        CanonicalApplicationRunRequest(
            project_path=MINIMAL_PROJECT,
            execution_mode="dry_run",
            requested_run_id="r5d-unsafe-terminal",
            skip_wait=True,
            max_steps=32,
            source_surface="r5d_test",
        )
    )
    assert submitted.accepted is True
    _wait_until(lambda: host.health().state == HOST_STATE_QUARANTINED)
    after = host.environment_snapshot()
    assert after.effective_mode == OBSERVATION_MODE_ACTIVE_TASK
    assert after.observation_thread_alive is False
    assert after.active_observation_session_id == ""
    assert len(factory.created) == 1, "quarantined terminal must not restart a second capture producer"
    host.shutdown()


def test_r5d_architecture_guard_keeps_resident_host_and_unique_runner_backend_neutral() -> None:
    runner = (ROOT / "automation_studio" / "runtime_plan" / "runner.py").read_text(encoding="utf-8")
    host = (ROOT / "automation_studio" / "resident_application_host.py").read_text(encoding="utf-8")
    profile = (ROOT / "automation_studio" / "capture_activity_profile.py").read_text(encoding="utf-8")

    assert NATIVE_WGC_GPU_PROVIDER_ID not in runner
    assert NATIVE_DXGI_GPU_PROVIDER_ID not in runner
    assert "CaptureBackendProductRuntime" not in host
    assert "NativeWgcGpuSurfaceProvider" not in host
    assert "NativeDxgiGpuSurfaceProvider" not in host
    assert "capture_frame(" not in host
    assert "SendInput" not in host
    assert "provider_factory" not in profile
    assert "CaptureProviderRegistry" not in profile


def test_r5d_windows_gate_materializes_only_a_normal_saved_blueprint_hold_fixture(tmp_path: Path) -> None:
    from automation_studio.resident_native_gpu_active_transition_r5d import _write_hold_blueprint

    path = _write_hold_blueprint(
        ROOT / G5_WGC_BLUEPRINT,
        tmp_path / "r5d_hold.blueprint_v2.json",
        hold_seconds=0.01,
    )
    compiled = compile_saved_blueprint_product(path)
    assert compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan"
    assert any(node.id == "r5d_hold" for node in compiled.plan.nodes)
    runner = (ROOT / "automation_studio" / "runtime_plan" / "runner.py").read_text(encoding="utf-8")
    assert "r5d_hold" not in runner
    assert "ACTIVE_WINDOW" not in runner
    assert "ACTIVE_DESKTOP" not in runner


def test_r5d_keep_open_gate_builds_both_native_hosts_and_calls_real_resident_gate() -> None:
    bat = (ROOT / "scripts" / "run_r5d_resident_native_gpu_active_transition_keep_open.bat").read_text(
        encoding="utf-8"
    )
    assert "build_native_wgc_gpu_surface_host_keep_open.bat" in bat
    assert "build_native_dxgi_gpu_surface_host_keep_open.bat" in bat
    assert "test_resident_product_r5d_native_gpu_active_transition.py" in bat
    assert "automation_studio.resident_native_gpu_active_transition_r5d" in bat
    assert "--real-live --check --print" in bat


def test_r5d_dxgi_build_launcher_prefers_safe_direct_msvc_and_scrubs_cmake_instance_state() -> None:
    launcher = (ROOT / "scripts" / "build_native_dxgi_gpu_surface_host_keep_open.bat").read_text(
        encoding="utf-8"
    )
    assert 'set "SAFE_VS=C:\\VSBuildTools2022"' in launcher
    assert 'goto :build_msvc' in launcher
    assert 'call "!VCVARS64!"' in launcher
    assert 'cl.exe /nologo /std:c++20' in launcher
    assert 'set "CMAKE_GENERATOR_INSTANCE="' in launcher
    assert 'if exist "!BUILD!" rmdir /s /q "!BUILD!"' in launcher
    assert '-G "Visual Studio 17 2022" -A x64' in launcher
