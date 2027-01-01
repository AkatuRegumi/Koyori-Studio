from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

import pytest

from automation_studio.external_integration_host import (
    create_default_bounded_external_integration_host,
)
from automation_studio.formal_resource_authoring import (
    descriptor_for_resource_type,
)
from automation_studio.external_bounded_input import (
    INPUT_EXECUTION_POLICY_RESOURCE_TYPE,
    INPUT_EXECUTION_POLICY_SCHEMA,
    InputExecutionPolicy,
)
from automation_studio.input_backend_registry import (
    InputBackendDescriptor,
    create_input_backend_descriptor_registry,
    default_input_backend_descriptor_registry,
)
from automation_studio.io_transport_resources import (
    OUTPUT_TRANSPORT_RESOURCE_TYPE,
    OutputTransportResource,
    preflight_output_transport,
)
from automation_studio.output_transport_authoring import OutputTransportAuthoringCatalog
from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease
from automation_studio.services.input_service import (
    BoundForegroundPyAutoGuiInputBackend,
    BoundForegroundSendInputScanCodeBackend,
    BoundForegroundSendInputScanCodePyAutoGuiInputBackend,
    InputBackend,
    InputRequest,
    InputResult,
    InputService,
)
from automation_studio.supervised_desktop_io import (
    SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE,
    SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
    SUPERVISED_DESKTOP_REAL_MODE,
    SupervisedDesktopIOAuthorization,
    SupervisedDesktopIOPolicy,
    SupervisedDesktopInputRuntime,
    materialize_supervised_desktop_io_product,
)


ROOT = Path(__file__).resolve().parents[1]


def _policy(
    *,
    window_binding_id: str = "",
    actions: tuple[str, ...] = ("key_press", "key_down", "key_up"),
) -> SupervisedDesktopIOPolicy:
    return SupervisedDesktopIOPolicy.from_dict(
        {
            "schema": SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
            "policy_id": "policy:authority-unification",
            "mode": SUPERVISED_DESKTOP_REAL_MODE,
            "capture_scope": "virtual_desktop",
            "window_binding_id": window_binding_id,
            "monitor_index": 0,
            "allowed_actions": list(actions),
            "allowed_coordinate_spaces": ["screen"],
            "max_actions": 10,
            "max_total_duration_ms": 10_000,
            "max_actions_per_second": 10,
            "max_action_burst": 2,
            "max_target_age_ms": 1_500,
            "require_fresh_action_target": True,
            "require_operator_presence": False,
            "require_emergency_stop": False,
            "allow_human_takeover": True,
        }
    )


def _window(hwnd: int = 4242, *, process_id: int = 77) -> Any:
    return SimpleNamespace(
        hwnd=hwnd,
        title="Authority Unification Target",
        class_name="",
        process_id=process_id,
        rect=None,
        client_rect=None,
        dpi=96,
    )


def _node(action: str = "key_press", *, key: str = "right") -> Any:
    return SimpleNamespace(
        id=f"authority_{action}",
        op=action,
        spec=f"input.{action}",
        params={
            "key": key,
            "duration": 0.0,
            "coordinate_space": "screen",
        },
    )


class _RecordingInputService:
    """Deterministic no-OS-input service preserving canonical descriptor truth."""

    def __init__(self, backend_id: str, *, fail: bool = False) -> None:
        self.backend_id = backend_id
        self.fail = bool(fail)
        self.requests: list[InputRequest] = []
        descriptor = default_input_backend_descriptor_registry().require(backend_id)
        self._spec = descriptor.to_spec()

    def backend_spec(self, backend_id: str) -> dict[str, Any] | None:
        if str(backend_id or "") != self.backend_id:
            return None
        return dict(self._spec)

    def available_backends(self) -> list[dict[str, Any]]:
        return [dict(self._spec)]

    def preflight_backend_transport_settings(
        self,
        backend_id: str,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if str(backend_id or "") != self.backend_id:
            raise ValueError(f"unknown backend: {backend_id}")
        return {"settings": dict(settings or {}), "deterministic": True}

    def execute(self, request: InputRequest) -> InputResult:
        self.requests.append(request)
        spec = self.backend_spec(request.backend)
        if spec is None:
            return InputResult(
                ok=False,
                action=request.action,
                backend=request.backend,
                target_mode=request.target_mode,
                coordinate_space=request.coordinate_space,
                error="DETERMINISTIC_BACKEND_NOT_REGISTERED",
                metadata=dict(request.metadata or {}),
            )
        return InputResult(
            ok=not self.fail,
            action=request.action,
            backend=request.backend,
            target_mode=request.target_mode,
            coordinate_space=request.coordinate_space,
            key=request.key,
            button=request.button,
            hwnd=request.hwnd,
            window_title=request.window_title,
            dry_run=False,
            background=bool(spec.get("background", False)),
            cursor_seized=bool(spec.get("cursor_seized", False)),
            requires_admin=bool(spec.get("requires_admin", False)),
            requires_foreground=bool(spec.get("requires_foreground", False)),
            foreground_activated=bool(
                spec.get("requires_foreground_activation", False)
            ),
            safety_confirmed=True,
            real_input_enabled=True,
            output_backend_v1=True,
            error="" if not self.fail else "DETERMINISTIC_BACKEND_ISSUE_FAILED",
            metadata=dict(request.metadata or {}),
        )


def _runtime(
    backend_id: str,
    *,
    fail: bool = False,
) -> tuple[SupervisedDesktopInputRuntime, _RecordingInputService]:
    service = _RecordingInputService(backend_id, fail=fail)
    exact_window = (
        default_input_backend_descriptor_registry()
        .require(backend_id)
        .actuation_target_scope
        == "exact_window"
    )
    runtime = SupervisedDesktopInputRuntime(
        resource_id="policy:authority-unification",
        policy=_policy(window_binding_id="window:test" if exact_window else ""),
        authorization=None,
        run_id=f"run:{backend_id}",
        real_input=True,
        input_service=service,
        backend_id=backend_id,
        owner=f"supervised_desktop_io:run:{backend_id}:policy",
        now_ms=lambda: 10_000,
        output_transport_id=f"transport:{backend_id}",
        output_transport={
            "transport_id": f"transport:{backend_id}",
            "backend_id": backend_id,
            "fallback_policy": "none",
            "settings": {},
        },
        resolved_window=_window() if exact_window else None,
    )
    return runtime, service


def test_one_registry_projects_same_backend_identity_set_everywhere() -> None:
    service = InputService()
    registry_ids = default_input_backend_descriptor_registry().ids()
    service_ids = tuple(
        sorted(str(item["backend_id"]) for item in service.available_backends())
    )

    catalog = OutputTransportAuthoringCatalog()
    authoring_ids = catalog.backend_ids()

    formal = descriptor_for_resource_type(OUTPUT_TRANSPORT_RESOURCE_TYPE)
    assert formal is not None
    backend_field = next(item for item in formal.fields if item.path == "backend_id")

    assert service_ids == registry_ids
    assert authoring_ids == registry_ids
    assert tuple(backend_field.options) == registry_ids


def test_registering_descriptor_projects_to_runtime_authoring_and_formal_ui_without_second_list() -> None:
    registry = create_input_backend_descriptor_registry()
    registry.register(
        InputBackendDescriptor(
            backend_id="registry_probe",
            label="Registry Probe",
            description="Test-only descriptor projection probe.",
            supported_actions=("key_press",),
            managed_transport_settings=("probe_ms",),
            dry_run=True,
            supports_keyboard=True,
            actuation_authority_class="dry_run",
            actuation_ownership_domain="none",
            actuation_target_scope="none",
            risk_level="safe",
        )
    )

    class RegistryProbeBackend(InputBackend):
        name = "registry_probe"

        def execute(self, request: InputRequest) -> InputResult:
            raise AssertionError("registry projection test must not dispatch input")

    service = InputService(descriptor_registry=registry)
    service.register_backend(RegistryProbeBackend())

    host = create_default_bounded_external_integration_host()
    catalog = OutputTransportAuthoringCatalog(
        input_service=service,
        external_integration_host=host,
    )
    projected = catalog.backend("registry_probe")
    assert projected is not None
    assert projected.label == "Registry Probe"
    assert projected.managed_settings == ("probe_ms",)
    assert projected.supported_actions == ("key_press",)

    formal = descriptor_for_resource_type(
        OUTPUT_TRANSPORT_RESOURCE_TYPE,
        input_backend_registry=registry,
    )
    assert formal is not None
    backend_field = next(item for item in formal.fields if item.path == "backend_id")
    assert "registry_probe" in backend_field.options


def test_input_execution_policy_modern_authoring_has_no_backend_semantics() -> None:
    descriptor = descriptor_for_resource_type(INPUT_EXECUTION_POLICY_RESOURCE_TYPE)
    assert descriptor is not None
    field_paths = {item.path for item in descriptor.fields}
    assert "backend" not in field_paths
    assert "mode" not in field_paths
    assert "require_foreground_activation" not in field_paths
    assert "backend" not in descriptor.default_value
    assert "mode" not in descriptor.default_value
    assert "require_foreground_activation" not in descriptor.default_value

    policy = InputExecutionPolicy.from_dict(
        {
            "schema": INPUT_EXECUTION_POLICY_SCHEMA,
            "policy_id": "policy:backend-neutral",
            "window_binding_id": "",
            "target_role": "primary",
            "allowed_actions": ["interact"],
            "max_dispatches": 4,
            "max_total_duration_ms": 2_000,
            "max_press_ms": 120,
        }
    )
    assert policy.backend == ""
    assert policy.mode == ""


def test_supervised_policy_has_no_backend_authority_and_rejects_reintroduction() -> None:
    policy = _policy()
    assert "backend" not in policy.to_dict()

    invalid = policy.to_dict()
    invalid["backend"] = "foreground_pyautogui"
    with pytest.raises(ValueError, match="OutputTransport"):
        SupervisedDesktopIOPolicy.from_dict(invalid)


@pytest.mark.parametrize(
    "field",
    (
        "max_actions",
        "max_total_duration_ms",
        "max_actions_per_second",
        "max_action_burst",
        "max_target_age_ms",
    ),
)
def test_supervised_policy_from_dict_rejects_explicit_zero_and_bool_budgets(field: str) -> None:
    zero_payload = _policy().to_dict()
    zero_payload[field] = 0
    with pytest.raises(ValueError, match=field):
        SupervisedDesktopIOPolicy.from_dict(zero_payload)

    bool_payload = _policy().to_dict()
    bool_payload[field] = False
    with pytest.raises(ValueError, match=field):
        SupervisedDesktopIOPolicy.from_dict(bool_payload)


def test_materialization_requires_explicit_output_transport_and_adopts_its_backend() -> None:
    backend_id = "foreground_pyautogui"
    transport = OutputTransportResource(
        transport_id="transport:materialize",
        backend_id=backend_id,
        settings={},
    )
    policy = _policy(actions=("key_press",))
    policy_resource = SimpleNamespace(
        id="policy:authority-unification",
        resource_type=SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE,
        value=policy.to_dict(),
    )
    node = SimpleNamespace(
        id="press",
        op="key_press",
        spec="input.key_press",
        enabled=True,
        params={"compiled_output_transport": transport.to_compiled_dict()},
        input_bindings={
            "supervised_desktop_io_policy": SimpleNamespace(
                resource_id=policy_resource.id
            )
        },
    )
    plan = SimpleNamespace(nodes=[node], resources=[policy_resource], settings={})

    runtime = materialize_supervised_desktop_io_product(
        plan,
        run_id="run:materialize",
        real_requested=False,
        input_service=_RecordingInputService(backend_id),
        now_ms=lambda: 10_000,
    )
    assert runtime is not None
    assert runtime.backend_id == backend_id
    assert runtime.output_transport_id == "transport:materialize"
    assert "backend" not in runtime.policy.to_dict()

    node.params = {}
    with pytest.raises(Exception, match="OUTPUT_TRANSPORT_REQUIRED"):
        materialize_supervised_desktop_io_product(
            plan,
            run_id="run:materialize:missing",
            real_requested=False,
            input_service=_RecordingInputService(backend_id),
            now_ms=lambda: 10_000,
        )


@pytest.mark.parametrize(
    "backend_id",
    (
        "current_foreground_pynput",
        "current_foreground_pyautogui",
        "current_foreground_sendinput_scancode",
    ),
)
def test_current_foreground_backends_combine_with_backendless_supervised_policy(
    backend_id: str,
) -> None:
    runtime, service = _runtime(backend_id)

    result = runtime.execute(_node("key_press"), None)

    assert result.ok is True
    assert result.detail == "supervised_desktop_io_dispatch_succeeded"
    assert len(service.requests) == 1
    assert service.requests[0].backend == backend_id
    assert runtime.policy.to_dict().get("backend") is None
    assert runtime.ownership.clean is True


def test_desktop_actuation_binding_uses_runtime_output_transport_authority() -> None:
    # Import smoke catches stale imports from retired backend constants before
    # the canonical product host reaches Runner materialization.
    from automation_studio import desktop_actuation_product as desktop

    supervised_runtime, supervised_service = _runtime("foreground_pyautogui")
    supervised_binding = desktop._binding_for_supervised(
        supervised_runtime,
        supervised_service,
    )
    assert supervised_binding.backend_id == "foreground_pyautogui"
    assert supervised_binding.output_transport_id == "transport:foreground_pyautogui"
    assert "backend" not in supervised_runtime.policy.to_dict()

    atomic_service = _RecordingInputService("current_foreground_pynput")
    atomic_binding = desktop._binding_for_atomic(
        SimpleNamespace(
            backend_id="current_foreground_pynput",
            output_transport_id="transport:atomic-current-foreground-pynput",
        ),
        atomic_service,
    )
    assert atomic_binding.backend_id == "current_foreground_pynput"
    assert atomic_binding.output_transport_id == "transport:atomic-current-foreground-pynput"

    generic_service = _RecordingInputService("foreground_pyautogui")
    generic_binding = desktop._binding_for_generic(
        SimpleNamespace(
            output_transport={"backend_id": "foreground_pyautogui"},
            output_transport_id="transport:generic-foreground-pyautogui",
            real_input=True,
            policy_resource_id="policy:generic",
        ),
        generic_service,
    )
    assert generic_binding.backend_id == "foreground_pyautogui"
    assert generic_binding.output_transport_id == "transport:generic-foreground-pyautogui"


@pytest.mark.parametrize(("backend_id", "action"), [
    ("current_foreground_pynput", "key_press"),
    ("bound_foreground_sendinput_scancode", "mouse_move_relative"),
    ("current_foreground_sendinput_scancode", "mouse_move_relative"),
])
def test_supervised_exact_window_transport_consumes_product_window_target_authority(backend_id, action) -> None:
    transport = OutputTransportResource(
        transport_id="transport:product-window-target",
        backend_id=backend_id,
        settings={},
    )
    policy = _policy(actions=(action,))
    policy_resource = SimpleNamespace(
        id="policy:authority-unification",
        resource_type=SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE,
        value=policy.to_dict(),
    )
    node = SimpleNamespace(
        id="press",
        op=action,
        spec=f"input.{action}",
        enabled=True,
        params={
            **({"key": "right", "duration": 0.0} if action == "key_press" else {"dx": 120, "dy": -40}),
            "compiled_output_transport": transport.to_compiled_dict(),
        },
        input_bindings={
            "supervised_desktop_io_policy": SimpleNamespace(
                resource_id=policy_resource.id
            )
        },
    )
    plan = SimpleNamespace(
        nodes=[node],
        resources=[policy_resource],
        settings={"real_input": True, "supervised_broad_desktop": True},
    )
    lease = ResolvedRuntimeWindowLease(
        lease_id="lease:authority-unification",
        profile_id="window.target:authority-unification",
        profile_content_hash="sha256:test",
        binding_generation=4,
        window_generation=9,
        resolved_at_ms=9_000,
        resolved_hwnd=4242,
        process_id=77,
        current_title="Authority Unification Target",
        window_class="",
        process_executable="game.exe",
        client_rect={"left": 0, "top": 0, "right": 1280, "bottom": 720},
        window_rect={"left": 0, "top": 0, "right": 1280, "bottom": 720},
        dpi=96,
    )
    provider_calls: list[str] = []
    validator_calls: list[str] = []

    def provider(role: str) -> ResolvedRuntimeWindowLease:
        provider_calls.append(role)
        return lease

    def validator(candidate: ResolvedRuntimeWindowLease) -> Any:
        validator_calls.append(candidate.lease_id)
        return _window(candidate.resolved_hwnd, process_id=candidate.process_id)

    authorization = SupervisedDesktopIOAuthorization(
        authorization_id="auth:authority-unification",
        policy_id=policy.policy_id,
        run_id="run:product-window-target",
        operator_confirmed=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        allowed_actions=policy.allowed_actions,
        max_actions=policy.max_actions,
        issued_at_ms=9_000,
        expires_at_ms=20_000,
        max_total_duration_ms=policy.max_total_duration_ms,
        max_actions_per_second=policy.max_actions_per_second,
        max_action_burst=policy.max_action_burst,
    )
    service = _RecordingInputService(backend_id)

    runtime = materialize_supervised_desktop_io_product(
        plan,
        run_id="run:product-window-target",
        real_requested=True,
        input_service=service,
        authorization=authorization,
        now_ms=lambda: 10_000,
        window_target_lease_provider=provider,
        window_target_lease_validator=validator,
    )
    assert runtime is not None
    assert provider_calls == ["primary"]
    assert runtime.product_window_target_lease is lease
    assert runtime.product_window_target_role == "primary"
    assert runtime.window_binding is None

    dispatch = _node(action)
    if action == "mouse_move_relative":
        dispatch.params = {"target_mode": "relative_motion",
                           "__output_metadata": {"dx": 120, "dy": -40, "steps": 4, "step_interval_ms": 8}}
    result = runtime.execute(dispatch, None)
    assert result.ok is True, result
    assert len(service.requests) == 1
    assert service.requests[0].hwnd == 4242
    assert service.requests[0].backend == backend_id
    assert service.requests[0].metadata["require_exact_foreground_hwnd"] == 4242
    assert service.requests[0].metadata["product_window_target_lease_id"] == lease.lease_id
    assert validator_calls == [lease.lease_id, lease.lease_id]
    if action == "mouse_move_relative":
        request, = service.requests
        assert request.metadata["dx"] == 120 and request.metadata["dy"] == -40
        assert callable(request.interrupt_requested)
        assert request.dispatch_final_admission(10.0)["admitted"]
        assert len(validator_calls) == 3
    assert runtime.ownership.clean is True


def test_mixed_exact_window_backend_projects_truthful_capabilities() -> None:
    backend_id = "bound_foreground_sendinput_scancode_pyautogui"
    spec = InputService().backend_spec(backend_id)
    assert spec is not None
    assert spec["actuation_target_scope"] == "exact_window"
    assert spec["foreground_policy"] == "activate_exact"
    assert spec["supports_keyboard"] is True
    assert spec["supports_mouse"] is True
    assert spec["supports_hotkey"] is False
    assert spec["supports_text"] is False
    assert set(spec["supported_actions"]) == {
        "mouse_move_relative",
        "mouse_move",
        "mouse_click",
        "mouse_double_click",
        "mouse_down",
        "mouse_up",
        "mouse_press",
        "mouse_drag",
        "mouse_scroll",
        "key_press",
        "key_down",
        "key_up",
    }


def test_mixed_exact_window_backend_transport_settings_preflight_is_supported() -> None:
    service = InputService()
    result = service.preflight_backend_transport_settings(
        "bound_foreground_sendinput_scancode_pyautogui",
        {
            "foreground_activation_mode": "if_needed",
            "foreground_settle_ms": 50,
            "post_action_pause_ms": 0,
        },
    )
    assert result["transport"] == "bound_foreground_sendinput_scancode_pyautogui"
    assert result["keyboard_lane"] == "win32_sendinput_scancode"
    assert result["pointer_lane"] == "bound_foreground_pyautogui"
    assert result["foreground_activation_mode"] == "if_needed"
    assert result["foreground_settle_ms"] == 50.0
    assert result["post_action_pause_ms"] == 0.0
    assert result["automatic_fallback"] is False
    assert result["pointer_preflight"]["transport"] == "foreground_pyautogui"


def test_mixed_exact_window_backend_rejects_invalid_activation_mode() -> None:
    service = InputService()
    with pytest.raises(ValueError, match="FOREGROUND_ACTIVATION_MODE_INVALID"):
        service.preflight_backend_transport_settings(
            "bound_foreground_sendinput_scancode_pyautogui",
            {"foreground_activation_mode": "not-a-mode"},
        )


def test_mixed_exact_window_backend_routes_action_family_without_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str]] = []

    def fake_keyboard(self: Any, request: InputRequest) -> InputResult:
        calls.append(("keyboard", request.action))
        return InputResult(
            ok=True,
            action=request.action,
            backend="bound_foreground_sendinput_scancode",
            metadata=dict(request.metadata or {}),
        )

    def fake_pointer(self: Any, request: InputRequest) -> InputResult:
        calls.append(("pointer", request.action))
        return InputResult(
            ok=True,
            action=request.action,
            backend="bound_foreground_pyautogui",
            metadata=dict(request.metadata or {}),
        )

    monkeypatch.setattr(BoundForegroundSendInputScanCodeBackend, "execute", fake_keyboard)
    monkeypatch.setattr(BoundForegroundPyAutoGuiInputBackend, "execute", fake_pointer)

    backend = BoundForegroundSendInputScanCodePyAutoGuiInputBackend()

    key_result = backend.execute(
        InputRequest(action="key_down", key="right", backend=backend.name)
    )
    mouse_result = backend.execute(
        InputRequest(action="mouse_click", x=10, y=20, backend=backend.name)
    )

    assert calls == [("keyboard", "key_down"), ("pointer", "mouse_click")]
    assert key_result.backend == backend.name
    assert mouse_result.backend == backend.name
    assert key_result.metadata["hybrid_input_backend"]["lane"] == "win32_sendinput_scancode"
    assert mouse_result.metadata["hybrid_input_backend"]["lane"] == "bound_foreground_pyautogui"
    assert key_result.metadata["hybrid_input_backend"]["automatic_fallback"] is False
    assert mouse_result.metadata["hybrid_input_backend"]["automatic_fallback"] is False


def test_live_real_template_probe_materializes_real_headless_executor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from automation_studio.blueprint_runtime_product import (
        CompiledBlueprintProduct,
        RuntimeServiceBundle,
        _materialize_live_template_probe_executor,
    )
    from automation_studio.runtime_plan.headless_screen_capture import (
        ScreenMssHeadlessCaptureProvider,
    )
    from automation_studio.runtime_plan.models import RuntimeNode, RuntimePlan

    template = tmp_path / "probe.png"
    template.write_bytes(b"template-exists-for-adapter")
    plan = RuntimePlan(
        project_name="live-template-probe",
        entry_node="match",
        nodes=[
            RuntimeNode(
                id="match",
                op="template_match",
                params={
                    "path": str(template),
                    "threshold": 0.85,
                    "coordinate_space": "screen",
                },
            )
        ],
        edges=[],
        settings={"real_input": True},
    )
    compiled = CompiledBlueprintProduct(
        source_path=tmp_path / "probe.blueprint_v2.json",
        project=SimpleNamespace(),
        plan=plan,
    )
    monkeypatch.setattr(
        ScreenMssHeadlessCaptureProvider,
        "is_available",
        lambda self: True,
    )

    effective, diagnostics = _materialize_live_template_probe_executor(
        compiled,
        RuntimeServiceBundle(),
    )

    assert callable(effective.probe_executor)
    assert diagnostics["materialized"] is True
    assert diagnostics["request_ready_nodes"] == ["match"]
    assert diagnostics["mock_fallback"] is False
    assert diagnostics["real_capture_required"] is True


def test_live_real_template_probe_allows_partial_readiness_without_mock_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from automation_studio.blueprint_runtime_product import (
        CompiledBlueprintProduct,
        RuntimeServiceBundle,
        _materialize_live_template_probe_executor,
    )
    from automation_studio.runtime_plan.headless_screen_capture import (
        ScreenMssHeadlessCaptureProvider,
    )
    from automation_studio.runtime_plan.models import RuntimeNode, RuntimePlan

    ready_template = tmp_path / "ready.png"
    ready_template.write_bytes(b"template-exists-for-adapter")
    missing_template = tmp_path / "missing.png"
    ready_node = RuntimeNode(
        id="ready",
        op="template_match",
        params={
            "path": str(ready_template),
            "threshold": 0.85,
            "coordinate_space": "screen",
        },
    )
    blocked_node = RuntimeNode(
        id="blocked",
        op="wait_template_match",
        params={
            "path": str(missing_template),
            "threshold": 0.85,
            "coordinate_space": "screen",
            "timeout": 0.1,
            "interval": 0.05,
        },
    )
    plan = RuntimePlan(
        project_name="live-template-partial-readiness",
        entry_node="ready",
        nodes=[ready_node, blocked_node],
        edges=[],
        settings={"real_input": True},
    )
    compiled = CompiledBlueprintProduct(
        source_path=tmp_path / "partial.blueprint_v2.json",
        project=SimpleNamespace(),
        plan=plan,
    )
    monkeypatch.setattr(
        ScreenMssHeadlessCaptureProvider,
        "is_available",
        lambda self: True,
    )

    effective, diagnostics = _materialize_live_template_probe_executor(
        compiled,
        RuntimeServiceBundle(),
    )

    assert callable(effective.probe_executor)
    assert diagnostics["materialized"] is True
    assert diagnostics["request_ready_nodes"] == ["ready"]
    assert diagnostics["blocked_nodes"] == ["blocked"]
    assert diagnostics["blocked_nodes_fail_closed_at_execution"] is True
    assert diagnostics["mock_fallback"] is False

    blocked_result = effective.probe_executor(blocked_node, plan)
    assert blocked_result.ok is False
    assert blocked_result.matched is False
    assert "HEADLESS_TEMPLATE_REQUEST_NOT_READY" in blocked_result.detail
    assert "template_file" in blocked_result.detail


def test_live_real_unsupported_classic_probe_fails_closed_instead_of_mocking(
    tmp_path: Path,
) -> None:
    from automation_studio.blueprint_runtime_product import (
        CompiledBlueprintProduct,
        RuntimeServiceBundle,
        _materialize_live_template_probe_executor,
    )
    from automation_studio.runtime_plan.models import RuntimeNode, RuntimePlan

    plan = RuntimePlan(
        project_name="live-color-probe",
        entry_node="color",
        nodes=[RuntimeNode(id="color", op="color_match", params={})],
        edges=[],
        settings={"real_input": True},
    )
    compiled = CompiledBlueprintProduct(
        source_path=tmp_path / "color.blueprint_v2.json",
        project=SimpleNamespace(),
        plan=plan,
    )

    with pytest.raises(ValueError, match="CANONICAL_LIVE_VISION_PROBE_UNSUPPORTED"):
        _materialize_live_template_probe_executor(
            compiled,
            RuntimeServiceBundle(),
        )


def test_qt_capture_source_selectors_project_capture_service_registry() -> None:
    from automation_studio.ui_qt.capture_service import CaptureService

    service = CaptureService()
    projected = service.source_type_ids(include_node=False)
    assert {"auto", "auto_fast", "screen"}.issubset(set(projected))
    assert set(service.backend_ids()).issubset(set(projected))
    assert "node" not in projected
    assert service.source_type_ids(include_node=True)[-1] == "node"

    source = (
        ROOT / "automation_studio" / "ui_qt" / "panels" / "details_panel.py"
    ).read_text(encoding="utf-8")
    assert "CAPTURE_SOURCE_TYPE_ORDER" not in source
    assert "REGION_PREVIEW_SOURCE_ORDER" not in source
    assert "TEMPLATE_MATCH_SOURCE_ORDER" not in source
    assert "COLOR_MATCH_SOURCE_ORDER" not in source
    assert "self._capture_source_choices(include_node=False)" in source


def test_key_capture_dialog_intercepts_navigation_keys_before_dialog_focus_navigation() -> None:
    source = (
        ROOT / "automation_studio" / "ui_qt" / "widgets" / "key_capture.py"
    ).read_text(encoding="utf-8")
    assert 'int(Qt.Key_Right): "right"' in source
    assert 'int(Qt.Key_Left): "left"' in source
    assert "self.cancel_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)" in source
    assert "self.cancel_button.setAutoDefault(False)" in source
    assert "app.installEventFilter(self)" in source
    assert "app.removeEventFilter(self)" in source
    assert "event.type() == QEvent.Type.KeyPress" in source
    assert "return self._capture_key_event(event)" in source


def test_backend_issue_failure_remains_fail_closed_and_ownership_cleans() -> None:
    runtime, service = _runtime("foreground_pyautogui", fail=True)

    result = runtime.execute(_node("key_press"), None)

    assert result.ok is False
    assert result.detail == "DETERMINISTIC_BACKEND_ISSUE_FAILED"
    assert len(service.requests) == 1
    assert runtime.ownership.clean is True


@pytest.mark.parametrize(
    "backend_id",
    (
        "current_foreground_pynput",
        "current_foreground_sendinput_scancode",
        "bound_foreground_pyautogui",
        "bound_foreground_sendinput_scancode_pyautogui",
        "targeted_win32_message",
        "windows_ui_automation",
    ),
)
def test_exact_window_backends_fail_closed_without_exact_target(backend_id: str) -> None:
    service = _RecordingInputService(backend_id)
    transport = OutputTransportResource(
        transport_id=f"transport:{backend_id}",
        backend_id=backend_id,
        settings={},
    )

    with pytest.raises(Exception, match="requires one exact bound window target"):
        preflight_output_transport(
            transport,
            input_service=service,
            actions=("key_press",)
            if service.backend_spec(backend_id).get("supports_keyboard")
            else ("mouse_click",),
            real_requested=True,
            window_binding_present=False,
        )


@pytest.mark.parametrize(
    "backend_id",
    (
        "current_foreground_pynput",
        "bound_foreground_pynput",
    ),
)
def test_keyboard_only_backends_truthfully_reject_mouse_actions(
    backend_id: str,
) -> None:
    service = _RecordingInputService(backend_id)
    transport = OutputTransportResource(
        transport_id=f"transport:{backend_id}",
        backend_id=backend_id,
        settings={},
    )
    with pytest.raises(Exception, match="does not support actions"):
        preflight_output_transport(
            transport,
            input_service=service,
            actions=("mouse_click",),
            real_requested=True,
            window_binding_present=True,
        )


@pytest.mark.parametrize("backend", ["current_foreground_sendinput_scancode", "bound_foreground_sendinput_scancode"])
def test_exact_window_native_key_press_without_optional_packages(monkeypatch, backend):
    import ctypes
    import sys
    from automation_studio.services import input_service as native

    if sys.platform != "win32":
        pytest.skip("Win32 SendInput packet layout")
    packets = []

    def send(count, ptr, size):
        packet = ptr._obj
        assert count == 1 and size == ctypes.sizeof(packet)
        packets.append((packet.type, packet.ki.wScan, packet.ki.dwFlags))
        return 1

    def exact(hwnd, **kwargs):
        assert hwnd == 7123
        return True, ""

    monkeypatch.setattr(native, "_activate_foreground_window_bounded", exact)
    monkeypatch.setattr(native, "_current_foreground_verify_only_check", exact)
    monkeypatch.setattr(native, "_exact_foreground_preissue_check", exact)
    monkeypatch.setattr(native, "_validated_target_process_id_for_integrity_check", lambda r: (0, {}))
    api = SimpleNamespace(MapVirtualKeyW=lambda vk, mode: 0x11 if vk == ord("W") else 0, SendInput=send)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=api, kernel32=SimpleNamespace()))
    monkeypatch.setitem(sys.modules, "pyautogui", None)
    monkeypatch.setitem(sys.modules, "pynput", None)
    result = InputService().execute(InputRequest(
        action="key_press", key="w", duration=0., backend=backend, hwnd=7123,
        dispatch_final_admission=lambda now: {"admitted": True, "ok": True},
    ))
    assert result.ok, result.error
    assert packets == [(1, 0x11, 0x8), (1, 0x11, 0xA)]
    assert result.metadata["key_press_release"]["up_confirmed"]


@pytest.fixture
def win32_pointer(monkeypatch):
    import builtins
    import ctypes
    import sys
    from automation_studio.services import input_service as native

    if sys.platform != "win32":
        pytest.skip("Win32 SendInput packet layout")
    seen_import = builtins.__import__

    def without_optional(name, *args, **kwargs):
        if name.split(".")[0] in {"pyautogui", "pynput"}:
            pytest.fail("native pointer attempted optional import " + name)
        return seen_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_optional)
    state = SimpleNamespace(
        position=(-400, -100), packets=[], focus=True, activations=[], fail_flag=None,
        rect={"left": -1600, "top": -900, "right": 0, "bottom": 0},
    )
    metrics = {76: -1920, 77: -1080, 78: 4480, 79: 2520}

    def send(count, ptr, size):
        event = ptr[0] if isinstance(ptr, ctypes.Array) else ptr._obj
        assert count == 1 and event.type == 0 and size == ctypes.sizeof(event)
        mi = event.mi
        state.packets.append((mi.dwFlags, mi.dx, mi.dy, ctypes.c_int32(mi.mouseData).value))
        if mi.dwFlags == state.fail_flag:
            return 0
        if mi.dwFlags == 0xC001:
            state.position = (metrics[76] + mi.dx * metrics[78] // 65536,
                              metrics[77] + mi.dy * metrics[79] // 65536)
        return 1

    def position(ptr):
        ptr._obj.x, ptr._obj.y = state.position
        return True

    def exact(hwnd, **kwargs):
        assert hwnd == 4242
        return state.focus, "lost focus"

    def activate(hwnd, **kwargs):
        state.activations.append(hwnd)
        return exact(hwnd)

    api = SimpleNamespace(SendInput=send, GetPhysicalCursorPos=position, GetSystemMetrics=metrics.__getitem__)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=api))
    monkeypatch.setattr(ctypes, "WinDLL", lambda *args, **kwargs: api)
    monkeypatch.setattr(native, "_activate_foreground_window_bounded", activate)
    monkeypatch.setattr(native, "_current_foreground_verify_only_check", exact)
    monkeypatch.setattr(native, "_exact_foreground_preissue_check", exact)
    monkeypatch.setattr(native, "_validated_target_process_id_for_integrity_check", lambda r: (0, {}))
    return state


def _native_request(state, action, backend="current_foreground_sendinput_scancode", **kwargs):
    metadata = {"bound_window": {"hwnd": 4242, "client_rect": state.rect},
                "real_input_confirmed": True, **kwargs.pop("metadata", {})}
    return InputRequest(
        action=action, backend=backend, hwnd=4242, coordinate_space=kwargs.pop("coordinate_space", "window_client"),
        x=kwargs.pop("x", 111), y=kwargs.pop("y", 222), metadata=metadata,
        dispatch_final_admission=kwargs.pop("admission", lambda now: {"ok": True, "admitted": True}), **kwargs,
    )


@pytest.mark.parametrize("backend", ["current_foreground_sendinput_scancode", "bound_foreground_sendinput_scancode"])
@pytest.mark.parametrize("action, expected", [
    ("mouse_move", [0xC001]), ("mouse_click", [0xC001, 2, 4]),
    ("mouse_double_click", [0xC001, 2, 4, 2, 4]), ("mouse_down", [0xC001, 2]),
    ("mouse_up", [0xC001, 4]), ("mouse_press", [0xC001, 2, 4]),
    ("mouse_drag", [0xC001, 2, 0xC001, 0xC001, 4]), ("mouse_scroll", [0xC001, 0x800]),
])
def test_native_mouse_exact_window_actions(win32_pointer, backend, action, expected):
    state = win32_pointer
    service = InputService()
    transport = OutputTransportResource(transport_id="pointer", backend_id=backend, settings={})
    preflight_output_transport(transport, input_service=service, actions=(action,), real_requested=True,
                               window_binding_present=True)
    with pytest.raises(ValueError, match="exact bound window"):
        preflight_output_transport(transport, input_service=service, actions=(action,), real_requested=True,
                                   window_binding_present=False)
    result = service.execute(_native_request(state, action, backend, coordinate_space="region", metadata={
        "source_region": {"x": 10, "y": 20, "width": 160, "height": 230, "coordinate_space": "window_client"},
        "to_xy": {"x": 400, "y": 650}, "to_coordinate_space": "window_client",
        "duration_ms": 32, "clicks": -2,
    }))
    assert result.ok, result.error
    assert [p[0] for p in state.packets] == expected
    assert state.activations == ([] if backend.startswith("current_") else [4242])
    assert state.packets[0][1:3] == ((441 * 65536 + 32768) // 4480, (422 * 65536 + 32768) // 2520)
    assert state.position == ((-1200, -250) if action == "mouse_drag" else (-1479, -658))
    assert result.resolved_xy == dict(zip(("x", "y"), state.position))
    if action == "mouse_scroll":
        assert state.packets[-1][3] == -240
    if action in {"mouse_click", "mouse_double_click", "mouse_drag", "mouse_press"}:
        assert result.metadata[action + "_release"] == {"down_accepted": True, "up_confirmed": True}


@pytest.mark.parametrize("inside", [True, False])
def test_native_current_pointer_click_never_moves_or_clicks_outside_the_bound_client(win32_pointer, inside):
    state = win32_pointer
    state.position = (-1, -1) if inside else (0, -1)
    result = InputService().execute(_native_request(
        state, "mouse_click", x=None, y=None, target_mode="current_pointer", button="right",
    ))
    assert result.ok is inside
    assert [packet[0] for packet in state.packets] == ([8, 16] if inside else [])
    assert not state.activations


def test_native_click_rejects_point_outside_roi_even_inside_client(win32_pointer):
    state = win32_pointer
    target = {"source_region": {"x": 20, "y": 20, "width": 100, "height": 100,
                                "coordinate_space": "window_client"}}
    result = InputService().execute(_native_request(
        state, "mouse_click", x=100, y=0, coordinate_space="region", metadata={"action_target": target},
    ))
    assert not result.ok and "OUTSIDE_SOURCE_REGION" in result.error
    assert not state.packets
    assert result.metadata["output_dispatch_lifecycle"]["issued_at_monotonic"] is None


@pytest.mark.parametrize("fault", ["focus", "no_grant", "revoked", "outside", "bad_end", "placement", "mid_focus"])
def test_native_mouse_refuses_unsafe_press(win32_pointer, fault):
    state = win32_pointer
    state.focus = fault != "focus"
    if fault == "placement":
        state.fail_flag = 0xC001

    def admission(now):
        if state.packets and fault == "mid_focus":
            state.focus = False
        return {"ok": True, "admitted": not (state.packets and fault == "revoked")}

    request = _native_request(
        state, "mouse_drag", x=1600 if fault == "outside" else 100,
        metadata={"to_xy": {"x": 50, "y": 900 if fault == "bad_end" else 400}},
        admission=None if fault == "no_grant" else admission,
    )
    result = InputService().execute(request)
    assert not result.ok
    assert [p[0] for p in state.packets] == ([0xC001] if fault in {"placement", "mid_focus", "revoked"} else [])
    assert not state.activations
    if state.packets:
        assert result.metadata["mouse_drag_release"]["down_accepted"] is False


@pytest.mark.parametrize("action", ["mouse_click", "mouse_press", "mouse_drag"])
@pytest.mark.parametrize("release_failure", [False, True])
def test_native_interrupt_releases_or_keeps_ownership(win32_pointer, action, release_failure):
    from dataclasses import replace

    state = win32_pointer
    backend = "current_foreground_sendinput_scancode"
    runtime, _ = _runtime(backend)
    runtime.policy = replace(runtime.policy, allowed_actions=(action,), require_fresh_action_target=False)
    runtime.input_service = InputService()
    runtime.resolved_window.client_rect = SimpleNamespace(**state.rect)
    runtime.human_takeover_requested = lambda: any(p[0] == 2 for p in state.packets)
    if release_failure:
        state.fail_flag = 4
    node = _node(action)
    node.params.update(x=-999, y=-450, __output_metadata={
        "hold_ms": 100, "duration_ms": 100, "to_xy": {"x": -900, "y": -200},
    })
    result = runtime.execute(node, None)
    assert not result.ok
    assert [p[0] for p in state.packets] == [0xC001, 2, 4]
    assert runtime.ownership.clean is not release_failure
    runtime.close("human_takeover")
    assert runtime.terminal_input_release_confirmed is not release_failure
    assert [p[0] for p in state.packets] == [0xC001, 2, 4] + ([4] if release_failure else [])


def test_native_drag_rechecks_both_target_policies_before_moving(win32_pointer):
    from dataclasses import replace
    from tests.test_output_dispatch_final_admission import _target_metadata

    state = win32_pointer
    runtime, _ = _runtime("current_foreground_sendinput_scancode")
    runtime.policy = replace(runtime.policy, allowed_actions=("mouse_drag",), require_fresh_action_target=False)
    runtime.input_service = InputService()
    runtime.resolved_window.client_rect = SimpleNamespace(**state.rect)
    node = _node("mouse_drag")
    node.params.update(x=-1000, y=-400, __output_metadata={
        "to_xy": {"x": -900, "y": -200},
        "to_target": _target_metadata(deadline_ms=1)["action_target"],
    })
    result = runtime.execute(node, None)
    assert not result.ok and not state.packets
    assert runtime.dispatch_final_admission_cancelled_count == 1
    runtime.close("terminal")
    assert runtime.terminal_input_release_confirmed


def test_native_drag_refuses_client_drift_during_hold_and_releases(win32_pointer):
    from dataclasses import replace

    state = win32_pointer
    runtime, _ = _runtime("current_foreground_sendinput_scancode")
    runtime.policy = replace(runtime.policy, allowed_actions=("mouse_drag",), require_fresh_action_target=False)
    runtime.input_service = InputService()
    runtime.resolved_window.client_rect = SimpleNamespace(**state.rect)

    def observe():
        if any(p[0] == 2 for p in state.packets):
            runtime.resolved_window.client_rect.left += 50
        return False

    runtime.human_takeover_requested = observe
    node = _node("mouse_drag")
    node.params.update(x=-1000, y=-400, __output_metadata={"to_xy": {"x": -900, "y": -200}})
    result = runtime.execute(node, None)
    assert not result.ok and "BOUND_CLIENT_CHANGED" in result.detail
    assert [p[0] for p in state.packets] == [0xC001, 2, 4]
    runtime.close("terminal")
    assert runtime.terminal_input_release_confirmed


def test_native_pointer_revocation_precedes_first_packet(win32_pointer):
    calls = []

    def admit(boundary):
        calls.append(boundary)
        return {"admitted": len(calls) == 1, "reason": "revoked"}

    state = win32_pointer
    result = InputService().execute(_native_request(state, "mouse_click", admission=admit))
    assert not result.ok and not state.packets
    assert result.metadata["output_dispatch_lifecycle"]["issued_at_monotonic"] is None
    assert result.metadata["input_not_issued"]


def test_native_stateful_down_terminal_up_does_not_move(win32_pointer):
    from dataclasses import replace

    state = win32_pointer
    runtime, _ = _runtime("bound_foreground_sendinput_scancode")
    runtime.policy = replace(runtime.policy, allowed_actions=("mouse_down",), require_fresh_action_target=False)
    runtime.input_service = InputService()
    runtime.resolved_window.client_rect = SimpleNamespace(**state.rect)
    node = _node("mouse_down")
    node.params.update(x=-1, y=-1, button="right")
    assert runtime.execute(node, None).ok
    assert not runtime.ownership.clean
    runtime.close("terminal")
    assert runtime.terminal_input_release_confirmed and runtime.ownership.clean
    assert [p[0] for p in state.packets] == [0xC001, 8, 16]


def test_native_pointer_capabilities_are_explicit():
    service = InputService()
    uia = service.backend_spec("windows_ui_automation")
    assert "mouse" in uia["capabilities"] and "relative_mouse" not in uia["capabilities"]
    for backend_id in ("bound_foreground_sendinput_scancode", "current_foreground_sendinput_scancode"):
        spec = service.backend_spec(backend_id)
        assert {"relative_mouse", "mouse", "drag", "scroll"} <= set(spec["capabilities"])
        assert set(spec["supported_actions"]) == {
            "mouse_move_relative", "mouse_move", "mouse_click", "mouse_double_click", "mouse_press",
            "mouse_down", "mouse_up", "mouse_drag", "mouse_scroll", "key_press", "key_down", "key_up",
        }
        assert spec["actuation_target_scope"] == "exact_window"
        assert spec["requires_foreground_activation"] == backend_id.startswith("bound_")


@pytest.mark.parametrize("backend_id", [
    "current_foreground_sendinput_scancode", "bound_foreground_sendinput_scancode",
    "bound_foreground_sendinput_scancode_pyautogui", "current_foreground_pyautogui",
    "bound_foreground_pyautogui",
])
@pytest.mark.parametrize("stop", ["", "focus", "cancel", "revoked", "no_admission"])
def test_exact_window_relative_motion(monkeypatch, backend_id, stop):
    import ctypes
    import sys
    from automation_studio.services import input_service as native

    if sys.platform != "win32":
        pytest.skip("Win32 SendInput packet layout")
    packets, activations, checks = [], [], []
    service = InputService()
    spec = service.backend_spec(backend_id)
    assert "relative_mouse" in spec["capabilities"]
    assert spec["actuation_target_scope"] == "exact_window"
    transport = OutputTransportResource(transport_id="camera", backend_id=backend_id, settings={})
    preflight_output_transport(transport, input_service=service, actions=("mouse_move_relative",),
                               real_requested=True, window_binding_present=True)
    with pytest.raises(ValueError, match="exact bound window"):
        preflight_output_transport(transport, input_service=service, actions=("mouse_move_relative",),
                                   real_requested=True, window_binding_present=False)

    def send(count, ptr, size):
        packet = ptr._obj
        assert count == 1 and size == ctypes.sizeof(packet)
        packets.append((packet.type, packet.mi.dx, packet.mi.dy, packet.mi.dwFlags))
        return 1

    def exact(hwnd, **kwargs):
        assert hwnd == 7123
        return (not (packets and stop == "focus"), "lost focus")

    def activate(hwnd, **kwargs):
        activations.append(hwnd)
        return exact(hwnd)

    def admission(now):
        checks.append(len(packets))
        admitted = not (packets and stop == "revoked")
        return {"admitted": admitted, "ok": admitted, "reason": "revoked" if not admitted else ""}

    monkeypatch.setattr(native, "_activate_foreground_window_bounded", activate)
    monkeypatch.setattr(native, "_current_foreground_verify_only_check", exact)
    monkeypatch.setattr(native, "_exact_foreground_preissue_check", exact)
    monkeypatch.setattr(native, "_validated_target_process_id_for_integrity_check", lambda r: (0, {}))
    monkeypatch.setattr(ctypes, "WinDLL", lambda *args, **kw: SimpleNamespace(SendInput=send))
    optional = SimpleNamespace(PAUSE=0, failSafeCheck=lambda: None) if backend_id.endswith("foreground_pyautogui") else None
    monkeypatch.setitem(sys.modules, "pyautogui", optional)
    result = service.execute(InputRequest(
        action="mouse_move_relative", backend=backend_id, hwnd=7123, target_mode="relative_motion",
        metadata={"dx": 123, "dy": -42, "steps": 4, "step_interval_ms": 1},
        dispatch_final_admission=None if stop == "no_admission" else admission,
        interrupt_requested=lambda: bool(packets) and stop == "cancel",
    ))
    assert result.ok == (not stop), result.error
    assert len(packets) == (0 if stop == "no_admission" else 1 if stop else 4)
    assert activations == ([] if stop == "no_admission" or backend_id.startswith("current_") else [7123])
    assert all(p[0] == 0 and p[3] == 1 for p in packets)
    if not stop:
        assert sum(p[1] for p in packets) == 123 and sum(p[2] for p in packets) == -42
        assert checks[-4:] == [0, 1, 2, 3]
        assert result.resolved_xy is None


def test_terminal_release_uses_same_output_transport_backend_and_cleans_ownership() -> None:
    runtime, service = _runtime("foreground_pyautogui")

    pressed = runtime.execute(_node("key_down"), None)
    assert pressed.ok is True
    assert runtime.ownership.held_keys == {"right"}

    runtime.close("authority_unification_terminal")

    assert [item.action for item in service.requests] == ["key_down", "key_up"]
    assert all(item.backend == "foreground_pyautogui" for item in service.requests)
    assert runtime.ownership.clean is True
    assert runtime.terminal_input_release_confirmed is True


def test_source_guard_has_no_second_backend_authority_or_backend_fallback() -> None:
    supervised = (ROOT / "automation_studio" / "supervised_desktop_io.py").read_text(
        encoding="utf-8"
    )
    transports = (ROOT / "automation_studio" / "io_transport_resources.py").read_text(
        encoding="utf-8"
    )
    authoring = (
        ROOT / "automation_studio" / "output_transport_authoring.py"
    ).read_text(encoding="utf-8")
    compiler = (ROOT / "automation_studio" / "runtime_plan" / "compiler.py").read_text(
        encoding="utf-8"
    )
    registry = (ROOT / "automation_studio" / "input_backend_registry.py").read_text(
        encoding="utf-8"
    )
    gameplay = (ROOT / "automation_studio" / "gameplay_io_profiles.py").read_text(
        encoding="utf-8"
    )
    atomic = (ROOT / "automation_studio" / "atomic_input_product.py").read_text(
        encoding="utf-8"
    )
    bounded = (ROOT / "automation_studio" / "external_bounded_input.py").read_text(
        encoding="utf-8"
    )
    generic = (ROOT / "automation_studio" / "generic_input_product.py").read_text(
        encoding="utf-8"
    )
    formal = (ROOT / "automation_studio" / "formal_resource_authoring.py").read_text(
        encoding="utf-8"
    )
    desktop = (ROOT / "automation_studio" / "desktop_actuation_product.py").read_text(
        encoding="utf-8"
    )
    product = (ROOT / "automation_studio" / "blueprint_runtime_product.py").read_text(
        encoding="utf-8"
    )
    details = (
        ROOT / "automation_studio" / "ui_qt" / "panels" / "details_panel.py"
    ).read_text(encoding="utf-8")
    key_capture = (
        ROOT / "automation_studio" / "ui_qt" / "widgets" / "key_capture.py"
    ).read_text(encoding="utf-8")

    assert "SUPPORTED_REAL_BACKENDS" not in supervised
    assert "policy.backend" not in supervised
    assert "window_target_lease_provider" in supervised
    assert "product_window_target_lease" in supervised
    assert "from_legacy_backend" not in transports
    assert "_legacy_output_policy_binding" not in compiler
    assert "_BACKEND_LABELS" not in authoring
    assert "_MANAGED_SETTINGS_BY_BACKEND" not in authoring
    assert "_OUTPUT_DEFAULT_SETTINGS" not in gameplay
    assert "ATOMIC_INPUT_BACKEND" not in atomic
    assert "self.policy.backend" not in bounded
    assert "policy.mode" not in bounded
    assert "replace(policy, backend=" not in generic
    assert "from_legacy_backend" not in generic
    assert '"backend",\n                "兼容后端标记"' not in formal
    assert "ATOMIC_INPUT_BACKEND" not in desktop
    assert "runtime.policy.backend" not in desktop
    assert 'get("backend_id", "dry_run")' not in desktop
    assert "automatic_backend_selection" in registry
    assert "CANONICAL_LIVE_VISION_PROBE_UNSUPPORTED" in product
    assert "CANONICAL_LIVE_TEMPLATE_PROBE_NOT_READY" not in product
    assert "blocked_nodes_fail_closed_at_execution" in product
    assert "mock_fallback" in product
    assert "TEMPLATE_MATCH_SOURCE_ORDER" not in details
    assert "from automation_studio.ui_qt.widgets.key_capture import KeyCaptureWidget" in details
    assert "app.installEventFilter(self)" in key_capture
    assert "self.cancel_button.setAutoDefault(False)" in key_capture
    assert '"silent_fallback": False' in registry
    assert "DNF" not in registry
