from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import BlueprintValidationError
from automation_studio.controller_product import (
    AUTHORABLE_CONTINUOUS_MOVE_TO_SPEC,
    SupervisedSemanticPulseDriver,
)
from automation_studio.game_control_profile import (
    ControlBinding,
    GameControlProfile,
    SemanticControlAction,
)
from automation_studio.io_transport_resource_foundation_v4319 import P1C_PROJECT
from automation_studio.io_transport_resources import (
    IOTransportContractError,
    OutputTransportResource,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.services.input_service import InputResult
from automation_studio.supervised_desktop_io import (
    SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE,
    SUPERVISED_DESKTOP_REAL_MODE,
    SupervisedDesktopIOAuthorization,
    SupervisedDesktopIOError,
    SupervisedDesktopIOPolicy,
    inspect_bound_supervised_policy,
    materialize_supervised_desktop_io_product,
)


ROOT = Path(__file__).resolve().parents[1]


def _transport(transport_id: str, backend_id: str) -> OutputTransportResource:
    return OutputTransportResource(
        transport_id=transport_id,
        backend_id=backend_id,
        settings={},
    )


def _backend_spec(
    backend_id: str,
    *,
    keyboard: bool,
    mouse: bool,
) -> dict[str, Any]:
    actions: list[str] = []
    if keyboard:
        actions.extend(["key_press", "key_down", "key_up"])
    if mouse:
        actions.extend(["mouse_move", "mouse_click", "mouse_down", "mouse_up"])
    return {
        "backend_id": backend_id,
        "supported_actions": actions,
        "dry_run": False,
        "background": False,
        "cursor_seized": bool(mouse),
        "supports_keyboard": keyboard,
        "supports_mouse": mouse,
        "supports_drag": False,
        "supports_scroll": False,
        "supports_text": False,
        "supports_hotkey": False,
        "supports_window_handle": False,
        "requires_foreground": False,
        "foreground_policy": "none",
        "requires_foreground_activation": False,
        "actuation_authority_class": "foreground_physical",
        "actuation_ownership_domain": "physical_hid",
        "actuation_target_scope": "foreground_desktop",
        "risk_level": "test_real_input",
    }


class _RecordingInputService:
    def __init__(self, specs: dict[str, dict[str, Any]]) -> None:
        self.specs = {key: dict(value) for key, value in specs.items()}
        self.requests: list[Any] = []

    def backend_spec(self, backend_id: str) -> dict[str, Any] | None:
        value = self.specs.get(str(backend_id or ""))
        return None if value is None else dict(value)

    def preflight_backend_transport_settings(
        self,
        backend_id: str,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if backend_id not in self.specs:
            raise ValueError(f"unknown backend: {backend_id}")
        return {}

    def execute(self, request: Any) -> InputResult:
        self.requests.append(request)
        spec = self.specs[request.backend]
        return InputResult(
            ok=True,
            action=request.action,
            backend=request.backend,
            target_mode=request.target_mode,
            coordinate_space=request.coordinate_space,
            button=request.button if request.action.startswith("mouse_") else "",
            key=request.key if request.action.startswith("key_") else "",
            hwnd=request.hwnd,
            window_title=request.window_title,
            cursor_seized=bool(spec.get("cursor_seized", False)),
            background=bool(spec.get("background", False)),
            dry_run=False,
            requires_foreground=bool(spec.get("requires_foreground", False)),
            foreground_activated=bool(
                spec.get("requires_foreground_activation", False)
            ),
            safety_confirmed=True,
            real_input_enabled=True,
            metadata=dict(request.metadata or {}),
        )


def _policy(actions: tuple[str, ...]) -> SupervisedDesktopIOPolicy:
    return SupervisedDesktopIOPolicy(
        policy_id="policy.per_consumer_output_transport",
        mode=SUPERVISED_DESKTOP_REAL_MODE,
        capture_scope="virtual_desktop",
        allowed_actions=actions,
        allowed_coordinate_spaces=("screen",),
        max_actions=32,
        max_total_duration_ms=2000,
        max_actions_per_second=64,
        max_action_burst=32,
        require_fresh_action_target=False,
    )


def _authorization(
    policy: SupervisedDesktopIOPolicy,
    *,
    run_id: str,
) -> SupervisedDesktopIOAuthorization:
    return SupervisedDesktopIOAuthorization(
        authorization_id=f"auth:{run_id}",
        policy_id=policy.policy_id,
        run_id=run_id,
        operator_confirmed=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        allowed_actions=policy.allowed_actions,
        max_actions=policy.max_actions,
        issued_at_ms=9000,
        expires_at_ms=20000,
        max_total_duration_ms=policy.max_total_duration_ms,
        max_actions_per_second=policy.max_actions_per_second,
        max_action_burst=policy.max_action_burst,
    )


def _policy_resource(policy: SupervisedDesktopIOPolicy) -> Any:
    return SimpleNamespace(
        id="policy_resource",
        resource_type=SUPERVISED_DESKTOP_IO_POLICY_RESOURCE_TYPE,
        value=policy.to_dict(),
    )


def _node(
    node_id: str,
    op: str,
    transport: OutputTransportResource | None,
    policy_resource: Any,
    *,
    spec: str | None = None,
    key: str = "",
) -> Any:
    params: dict[str, Any] = {"coordinate_space": "screen"}
    if key:
        params["key"] = key
    if transport is not None:
        params["compiled_output_transport"] = transport.to_compiled_dict()
    return SimpleNamespace(
        id=node_id,
        op=op,
        spec=spec or f"input.{op}",
        enabled=True,
        params=params,
        input_bindings={
            "supervised_desktop_io_policy": SimpleNamespace(
                resource_id=policy_resource.id
            )
        },
    )


def _materialize(
    nodes: list[Any],
    policy: SupervisedDesktopIOPolicy,
    service: _RecordingInputService,
    *,
    run_id: str = "run.per_consumer",
):
    resource = _policy_resource(policy)
    for node in nodes:
        node.input_bindings["supervised_desktop_io_policy"] = SimpleNamespace(
            resource_id=resource.id
        )
    plan = SimpleNamespace(
        nodes=nodes,
        resources=[resource],
        settings={"supervised_broad_desktop": True},
    )
    runtime = materialize_supervised_desktop_io_product(
        plan,
        run_id=run_id,
        real_requested=True,
        input_service=service,
        authorization=_authorization(policy, run_id=run_id),
        now_ms=lambda: 10000,
    )
    assert runtime is not None
    return plan, runtime


def test_dnf_adventure_sample_materializes_one_policy_for_all_skill_nodes() -> None:
    path = ROOT / "examples/dnf_universal_adventure_runner.blueprint_v2.json"
    plan = compile_blueprint_v2_to_runtime_plan(load_blueprint_v2(path), default_registry(), source_path=path)
    policy, _ = inspect_bound_supervised_policy(plan)
    backend = "bound_foreground_sendinput_scancode_pyautogui"
    service = _RecordingInputService({
        backend: dict(_backend_spec(backend, keyboard=True, mouse=True),
                      actuation_target_scope="exact_window", supports_window_handle=True),
    })
    lease = ResolvedRuntimeWindowLease(
        lease_id="dnf.fixture.lease", profile_id="dnf.fixture.target", profile_content_hash="sha256:fixture",
        binding_generation=1, window_generation=1, resolved_at_ms=10000, resolved_hwnd=4242,
        process_id=1001, current_title="Fixture", window_class="Fixture", process_executable="fixture.exe",
    )
    run_id = "run.dnf.fixture"
    runtime = materialize_supervised_desktop_io_product(
        plan, run_id=run_id, real_requested=True, input_service=service,
        window_target_lease_provider=lambda _: lease,
        window_target_lease_validator=lambda item: SimpleNamespace(hwnd=item.resolved_hwnd),
        authorization=_authorization(policy, run_id=run_id), now_ms=lambda: 10000,
    )
    assert runtime is not None
    runtime.close()
    assert not service.requests


def test_standard_compiler_preserves_two_distinct_per_node_output_transports() -> None:
    project = copy.deepcopy(load_blueprint_v2(ROOT / P1C_PROJECT))
    original_resource = next(
        item for item in project.resources if item.id == "output_transport_p1c"
    )
    original_node = next(item for item in project.nodes if item.id == "output_transport")
    click_edge = next(
        item
        for item in project.edges
        if item.id == "r_output_transport_mouse_click"
    )

    alt_resource = copy.deepcopy(original_resource)
    alt_resource.id = "output_transport_p1c_alt"
    alt_resource.name = "P1C alternate explicit foreground output"
    alt_resource.value = dict(alt_resource.value)
    alt_resource.value["transport_id"] = "output_transport:p1c_foreground_alt"
    alt_resource.value["backend_id"] = "foreground_pyautogui"
    project.resources.append(alt_resource)

    alt_node = copy.deepcopy(original_node)
    alt_node.id = "output_transport_alt"
    alt_node.params = dict(alt_node.params)
    alt_node.params["resource_id"] = alt_resource.id
    project.nodes.append(alt_node)

    click_edge.src_node = alt_node.id

    plan = compile_blueprint_v2_to_runtime_plan(
        project,
        default_registry(),
        source_path=ROOT / P1C_PROJECT,
    )
    assert (
        plan.node_map()["mouse_move"].params["output_transport_id"]
        == "output_transport:p1c_foreground"
    )
    assert (
        plan.node_map()["mouse_click"].params["output_transport_id"]
        == "output_transport:p1c_foreground_alt"
    )


def test_same_node_still_rejects_two_output_transport_resource_edges() -> None:
    project = copy.deepcopy(load_blueprint_v2(ROOT / P1C_PROJECT))
    original_resource = next(
        item for item in project.resources if item.id == "output_transport_p1c"
    )
    original_node = next(item for item in project.nodes if item.id == "output_transport")
    source_edge = next(
        item
        for item in project.edges
        if item.id == "r_output_transport_mouse_move"
    )

    alt_resource = copy.deepcopy(original_resource)
    alt_resource.id = "output_transport_p1c_alt"
    alt_resource.value = dict(alt_resource.value)
    alt_resource.value["transport_id"] = "output_transport:p1c_foreground_alt"
    project.resources.append(alt_resource)

    alt_node = copy.deepcopy(original_node)
    alt_node.id = "output_transport_alt"
    alt_node.params = dict(alt_node.params)
    alt_node.params["resource_id"] = alt_resource.id
    project.nodes.append(alt_node)

    duplicate = copy.deepcopy(source_edge)
    duplicate.id = "r_output_transport_mouse_move_duplicate"
    duplicate.src_node = alt_node.id
    project.edges.append(duplicate)

    with pytest.raises(BlueprintValidationError, match="TRANSPORT_BINDING_AMBIGUOUS"):
        compile_blueprint_v2_to_runtime_plan(
            project,
            default_registry(),
            source_path=ROOT / P1C_PROJECT,
        )


def test_materializer_preflights_and_dispatches_each_consumer_through_its_own_transport() -> None:
    transport_a = _transport("transport.keyboard", "backend.keyboard")
    transport_b = _transport("transport.mouse", "backend.mouse")
    policy = _policy(("key_press", "mouse_click"))
    resource = _policy_resource(policy)
    key_node = _node("press_a", "key_press", transport_a, resource, key="a")
    mouse_node = _node("click_b", "mouse_click", transport_b, resource)
    service = _RecordingInputService(
        {
            "backend.keyboard": _backend_spec(
                "backend.keyboard", keyboard=True, mouse=False
            ),
            "backend.mouse": _backend_spec(
                "backend.mouse", keyboard=False, mouse=True
            ),
        }
    )

    plan, runtime = _materialize([key_node, mouse_node], policy, service)

    first = runtime.execute(key_node, plan)
    second = runtime.execute(mouse_node, plan)

    assert first.ok is True
    assert second.ok is True
    assert [request.backend for request in service.requests] == [
        "backend.keyboard",
        "backend.mouse",
    ]
    assert [
        request.metadata["output_transport_id"] for request in service.requests
    ] == ["transport.keyboard", "transport.mouse"]
    summary = runtime.summary()
    assert summary["output_transport_count"] == 2
    assert summary["per_consumer_output_transport_routing"] is True
    assert summary["automatic_backend_selection"] is False
    assert summary["silent_fallback"] is False


def test_materializer_rejects_supervised_consumer_without_explicit_output_transport() -> None:
    transport_a = _transport("transport.a", "backend.a")
    policy = _policy(("key_press",))
    resource = _policy_resource(policy)
    bound = _node("bound", "key_press", transport_a, resource, key="a")
    missing = _node("missing", "key_press", None, resource, key="b")
    service = _RecordingInputService(
        {"backend.a": _backend_spec("backend.a", keyboard=True, mouse=False)}
    )

    with pytest.raises(SupervisedDesktopIOError) as captured:
        _materialize([bound, missing], policy, service)

    assert captured.value.code == "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_REQUIRED"
    assert "missing" in captured.value.detail


def test_stateful_key_up_cannot_switch_transport_and_terminal_cleanup_uses_original_transport() -> None:
    transport_a = _transport("transport.a", "backend.a")
    transport_b = _transport("transport.b", "backend.b")
    policy = _policy(("key_down", "key_up"))
    resource = _policy_resource(policy)
    down_a = _node("down_a", "key_down", transport_a, resource, key="right")
    up_b = _node("up_b", "key_up", transport_b, resource, key="right")
    service = _RecordingInputService(
        {
            "backend.a": _backend_spec("backend.a", keyboard=True, mouse=False),
            "backend.b": _backend_spec("backend.b", keyboard=True, mouse=False),
        }
    )
    plan, runtime = _materialize([down_a, up_b], policy, service)

    down = runtime.execute(down_a, plan)
    mismatch = runtime.execute(up_b, plan)

    assert down.ok is True
    assert mismatch.ok is False
    assert "SUPERVISED_DESKTOP_IO_STATEFUL_TRANSPORT_MISMATCH" in mismatch.detail
    assert [(item.action, item.backend) for item in service.requests] == [
        ("key_down", "backend.a")
    ]

    runtime.close("test_terminal_cleanup")

    assert [(item.action, item.backend) for item in service.requests] == [
        ("key_down", "backend.a"),
        ("key_up", "backend.a"),
    ]
    assert runtime.terminal_input_release_confirmed is True
    assert runtime.summary()["input_clean"] is True


def test_supervised_controller_synthetic_input_preserves_owning_nodes_compiled_transport() -> None:
    transport_a = _transport("transport.a", "backend.a")
    transport_b = _transport("transport.b", "backend.b")
    policy = _policy(("key_press", "key_down", "key_up"))
    resource = _policy_resource(policy)
    controller_node = _node(
        "controller_b",
        "controller_task",
        transport_b,
        resource,
        spec=AUTHORABLE_CONTINUOUS_MOVE_TO_SPEC,
    )
    service = _RecordingInputService(
        {
            "backend.a": _backend_spec("backend.a", keyboard=True, mouse=False),
            "backend.b": _backend_spec("backend.b", keyboard=True, mouse=False),
        }
    )
    plan, runtime = _materialize([controller_node], policy, service)

    profile = GameControlProfile(
        profile_id="profile.controller.transport_b",
        bindings=(
            ControlBinding(
                semantic_action=SemanticControlAction.MOVE_RIGHT,
                device_type="keyboard",
                binding="right",
                action_mode="press",
                release_policy="after_press",
            ),
        ),
    )
    driver = SupervisedSemanticPulseDriver(
        profile=profile,
        supervised_runtime=runtime,
        plan=plan,
        owner="controller:test",
        sleep_fn=lambda _seconds: None,
        compiled_output_transport=transport_b.to_compiled_dict(),
    )

    assert driver.pulse(SemanticControlAction.MOVE_RIGHT, 10) is True
    assert [(item.action, item.backend) for item in service.requests] == [
        ("key_press", "backend.b")
    ]
    assert service.requests[0].metadata["output_transport_id"] == "transport.b"
