from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Callable

from automation_studio.services.input_service import (
    BoundForegroundPyAutoGuiInputBackend,
    CurrentForegroundPyAutoGuiInputBackend,
    InputRequest,
    InputResult,
    PyAutoGuiInputBackend,
)
from automation_studio.supervised_desktop_io import (
    SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
    SUPERVISED_DESKTOP_REAL_MODE,
    SupervisedDesktopIOPolicy,
    SupervisedDesktopInputRuntime,
)


def _policy(
    backend: str,
    *,
    window_binding_id: str = "",
    allowed_actions: tuple[str, ...] = ("key_press", "key_down", "key_up"),
) -> SupervisedDesktopIOPolicy:
    return SupervisedDesktopIOPolicy.from_dict(
        {
            "schema": SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
            "policy_id": f"foreground-contract:{backend}",
            "mode": SUPERVISED_DESKTOP_REAL_MODE,
            "capture_scope": "virtual_desktop",
            "allowed_actions": list(allowed_actions),
            "allowed_coordinate_spaces": ["screen"],
            "window_binding_id": window_binding_id,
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


def _node(action: str = "key_press", *, key: str = "right") -> Any:
    return SimpleNamespace(
        id=f"test_{action}",
        op=action,
        spec=f"input.{action}",
        params={
            "key": key,
            "duration": 0.0,
            "coordinate_space": "screen",
        },
    )


def _window(hwnd: int = 4242) -> Any:
    return SimpleNamespace(
        hwnd=hwnd,
        title="Generic target",
        class_name="",
        rect=None,
        client_rect=None,
        dpi=96,
    )


class _ContractInputService:
    def __init__(
        self,
        *,
        spec: dict[str, Any],
        result_factory: Callable[[InputRequest], InputResult],
    ) -> None:
        self._spec = dict(spec)
        self._result_factory = result_factory
        self.requests: list[InputRequest] = []

    def backend_spec(self, backend_id: str) -> dict[str, Any] | None:
        if str(backend_id or "") != str(self._spec.get("backend_id", "") or ""):
            return None
        return dict(self._spec)

    def execute(self, request: InputRequest) -> InputResult:
        self.requests.append(request)
        return self._result_factory(request)


def _success_result(
    request: InputRequest,
    *,
    foreground_activated: bool,
) -> InputResult:
    return InputResult(
        ok=True,
        action=request.action,
        backend=request.backend,
        target_mode=request.target_mode,
        coordinate_space=request.coordinate_space,
        key=request.key,
        hwnd=request.hwnd,
        window_title=request.window_title,
        dry_run=False,
        background=False,
        cursor_seized=True,
        requires_foreground=True,
        foreground_activated=foreground_activated,
        safety_confirmed=True,
        real_input_enabled=True,
        output_backend_v1=True,
        metadata=dict(request.metadata or {}),
    )


def _failed_result(request: InputRequest) -> InputResult:
    return InputResult(
        ok=False,
        action=request.action,
        backend=request.backend,
        target_mode=request.target_mode,
        coordinate_space=request.coordinate_space,
        key=request.key,
        hwnd=request.hwnd,
        dry_run=False,
        requires_foreground=True,
        foreground_activated=False,
        safety_confirmed=True,
        real_input_enabled=True,
        error="GENERIC_BACKEND_ISSUE_FAILED",
        metadata=dict(request.metadata or {}),
    )


def _runtime(
    *,
    backend: str,
    service: _ContractInputService,
    window_binding_id: str = "",
    resolved_window: Any | None = None,
    allowed_actions: tuple[str, ...] = ("key_press", "key_down", "key_up"),
) -> SupervisedDesktopInputRuntime:
    return SupervisedDesktopInputRuntime(
        resource_id="policy",
        policy=_policy(
            backend,
            window_binding_id=window_binding_id,
            allowed_actions=allowed_actions,
        ),
        authorization=None,
        run_id=f"run:{backend}",
        real_input=True,
        input_service=service,
        backend_id=backend,
        owner=f"supervised_desktop_io:run:{backend}:policy",
        now_ms=lambda: 10_000,
        output_transport_id=f"transport:{backend}",
        output_transport={
            "transport_id": f"transport:{backend}",
            "backend_id": backend,
            "fallback_policy": "none",
            "settings": {},
        },
        resolved_window=resolved_window,
    )


def test_supervised_policy_no_longer_contains_backend_authority() -> None:
    policy = _policy("foreground_pyautogui")
    payload = policy.to_dict()
    assert "backend" not in payload

    invalid = dict(payload)
    invalid["backend"] = "foreground_pyautogui"
    try:
        SupervisedDesktopIOPolicy.from_dict(invalid)
    except ValueError as exc:
        assert "OutputTransport" in str(exc)
    else:
        raise AssertionError("SupervisedDesktopIOPolicy.backend must be rejected")


def test_backend_contract_separates_current_foreground_from_activation() -> None:
    current = PyAutoGuiInputBackend().spec()
    bound = BoundForegroundPyAutoGuiInputBackend().spec()

    assert current["requires_foreground"] is True
    assert current["foreground_policy"] == "current_foreground"
    assert current["requires_foreground_activation"] is False

    assert bound["requires_foreground"] is True
    assert bound["foreground_policy"] == "activate_exact"
    assert bound["requires_foreground_activation"] is True
    assert bound["actuation_target_scope"] == "exact_window"


def test_foreground_pyautogui_success_does_not_require_activation_attestation() -> None:
    spec = PyAutoGuiInputBackend().spec()
    service = _ContractInputService(
        spec=spec,
        result_factory=lambda request: _success_result(
            request,
            foreground_activated=False,
        ),
    )
    runtime = _runtime(backend="foreground_pyautogui", service=service)

    result = runtime.execute(_node(), None)

    assert result.ok is True
    assert result.detail == "supervised_desktop_io_dispatch_succeeded"
    assert len(service.requests) == 1
    metadata = dict(service.requests[0].metadata or {})
    assert metadata["requires_foreground"] is True
    assert metadata["foreground_policy"] == "current_foreground"
    assert metadata["require_foreground_activation"] is False
    assert runtime.ownership.clean is True


def test_bound_foreground_pyautogui_keeps_exact_window_activation_attestation() -> None:
    spec = BoundForegroundPyAutoGuiInputBackend().spec()

    rejected_service = _ContractInputService(
        spec=spec,
        result_factory=lambda request: _success_result(
            request,
            foreground_activated=False,
        ),
    )
    rejected_runtime = _runtime(
        backend="bound_foreground_pyautogui",
        service=rejected_service,
        window_binding_id="window:generic",
        resolved_window=_window(),
    )
    rejected = rejected_runtime.execute(_node(), None)

    assert rejected.ok is False
    assert rejected.detail == "SUPERVISED_DESKTOP_IO_DISPATCH_FAILED"
    rejected_metadata = dict(rejected_service.requests[0].metadata or {})
    assert rejected_metadata["foreground_policy"] == "activate_exact"
    assert rejected_metadata["require_foreground_activation"] is True
    assert rejected_service.requests[0].hwnd == 4242
    assert rejected_runtime.ownership.clean is True

    accepted_service = _ContractInputService(
        spec=spec,
        result_factory=lambda request: _success_result(
            request,
            foreground_activated=True,
        ),
    )
    accepted_runtime = _runtime(
        backend="bound_foreground_pyautogui",
        service=accepted_service,
        window_binding_id="window:generic",
        resolved_window=_window(),
    )
    accepted = accepted_runtime.execute(_node(), None)

    assert accepted.ok is True
    assert accepted_service.requests[0].hwnd == 4242
    assert accepted_runtime.ownership.clean is True


def test_real_backend_failure_remains_fail_closed() -> None:
    service = _ContractInputService(
        spec=PyAutoGuiInputBackend().spec(),
        result_factory=_failed_result,
    )
    runtime = _runtime(backend="foreground_pyautogui", service=service)

    result = runtime.execute(_node(), None)

    assert result.ok is False
    assert result.detail == "GENERIC_BACKEND_ISSUE_FAILED"
    assert runtime.ownership.clean is True
    assert runtime.action_count == 1


def test_foreground_terminal_release_uses_same_non_activation_contract_and_cleans_ownership() -> None:
    service = _ContractInputService(
        spec=PyAutoGuiInputBackend().spec(),
        result_factory=lambda request: _success_result(
            request,
            foreground_activated=False,
        ),
    )
    runtime = _runtime(backend="foreground_pyautogui", service=service)

    pressed = runtime.execute(_node("key_down", key="right"), None)
    assert pressed.ok is True
    assert runtime.ownership.clean is False
    assert runtime.ownership.held_keys == {"right"}

    runtime.close("test_terminal_cleanup")

    assert [request.action for request in service.requests] == ["key_down", "key_up"]
    release_metadata = dict(service.requests[-1].metadata or {})
    assert release_metadata["require_foreground_activation"] is False
    assert runtime.ownership.clean is True
    assert runtime.terminal_input_release_confirmed is True
    assert runtime.terminal_reason == "TERMINAL_RELEASED"


def test_bound_terminal_release_preserves_activation_gate_and_exact_hwnd() -> None:
    service = _ContractInputService(
        spec=BoundForegroundPyAutoGuiInputBackend().spec(),
        result_factory=lambda request: _success_result(
            request,
            foreground_activated=True,
        ),
    )
    runtime = _runtime(
        backend="bound_foreground_pyautogui",
        service=service,
        window_binding_id="window:generic",
        resolved_window=_window(),
    )

    pressed = runtime.execute(_node("key_down", key="right"), None)
    assert pressed.ok is True
    assert runtime.ownership.clean is False

    runtime.close("test_bound_terminal_cleanup")

    assert [request.action for request in service.requests] == ["key_down", "key_up"]
    assert all(request.hwnd == 4242 for request in service.requests)
    release_metadata = dict(service.requests[-1].metadata or {})
    assert release_metadata["require_foreground_activation"] is True
    assert runtime.ownership.clean is True
    assert runtime.terminal_input_release_confirmed is True



def _current_pointer_click_node() -> Any:
    return SimpleNamespace(
        id="test_current_pointer_click",
        op="mouse_click",
        spec="input.mouse_click",
        params={
            "target_mode": "current_pointer",
            "x": None,
            "y": None,
            "button": "left",
            "duration": 0.05,
            "coordinate_space": "screen",
        },
    )


def test_supervised_current_pointer_click_does_not_require_visual_action_target_on_exact_window_backend() -> None:
    spec = CurrentForegroundPyAutoGuiInputBackend().spec()
    service = _ContractInputService(
        spec=spec,
        result_factory=lambda request: _success_result(
            request,
            foreground_activated=True,
        ),
    )
    runtime = _runtime(
        backend="current_foreground_pyautogui",
        service=service,
        resolved_window=_window(),
        allowed_actions=("mouse_click",),
    )

    result = runtime.execute(_current_pointer_click_node(), None)

    assert result.ok is True
    assert len(service.requests) == 1
    request = service.requests[0]
    assert request.target_mode == "current_pointer"
    assert request.x is None and request.y is None
    assert request.coordinate_space == "screen"
    assert request.metadata["current_pointer_mode"] is True
    assert request.metadata["current_pointer_requires_exact_bound_window"] is True
    assert "action_target" not in request.metadata


def test_supervised_current_pointer_click_rejects_non_exact_window_backend_before_dispatch() -> None:
    spec = PyAutoGuiInputBackend().spec()
    service = _ContractInputService(
        spec=spec,
        result_factory=lambda request: (_ for _ in ()).throw(
            AssertionError("non-exact backend must be rejected before dispatch")
        ),
    )
    runtime = _runtime(
        backend="foreground_pyautogui",
        service=service,
        allowed_actions=("mouse_click",),
    )

    result = runtime.execute(_current_pointer_click_node(), None)

    assert result.ok is False
    assert result.detail == "SUPERVISED_DESKTOP_IO_CURRENT_POINTER_EXACT_WINDOW_REQUIRED"
    assert service.requests == []
