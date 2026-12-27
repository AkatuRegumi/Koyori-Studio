from __future__ import annotations

import json
from pathlib import Path

import pytest

from automation_studio.atomic_input_product import (
    AtomicInputProductError,
    build_atomic_input_authorization_for_plan,
    materialize_atomic_input_product,
)
from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_compiled_blueprint_product,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_APPROVED_REAL_INPUT,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.product_window_target_binding import (
    ProductWindowTargetError,
    ResolvedRuntimeWindowLease,
)
from automation_studio.io_transport_resources import OutputTransportResource
from automation_studio.runtime_plan.models import RuntimeNode, RuntimePlan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.services.input_service import InputBackend, InputResult, InputService


TEST_ATOMIC_BACKEND_ID = "bound_foreground_pyautogui"


def _compiled_test_output_transport() -> dict:
    return OutputTransportResource(
        transport_id="transport:test-atomic",
        backend_id=TEST_ATOMIC_BACKEND_ID,
        settings={
            "foreground_activation_mode": "if_needed",
            "foreground_settle_ms": 50,
            "post_action_pause_ms": 0,
        },
    ).to_compiled_dict()


def _atomic_plan(*, extra_nodes: list[RuntimeNode] | None = None, real_input: bool = True) -> RuntimePlan:
    nodes = [
        RuntimeNode(
            id="key_press",
            op="key_press",
            spec="input.key_press",
            params={
                "key": "o",
                "duration": 0.0,
                "compiled_output_transport": _compiled_test_output_transport(),
            },
        )
    ]
    nodes.extend(list(extra_nodes or []))
    return RuntimePlan(
        project_name="atomic input product hotfix",
        entry_node="key_press",
        nodes=nodes,
        settings={"real_input": bool(real_input), "dry_run": not bool(real_input)},
    )


def _lease() -> ResolvedRuntimeWindowLease:
    return ResolvedRuntimeWindowLease(
        lease_id="window.lease:test-atomic",
        profile_id="window.target:test-atomic",
        profile_content_hash="sha256:test-atomic",
        binding_generation=7,
        window_generation=11,
        resolved_at_ms=1000,
        resolved_hwnd=4242,
        process_id=9001,
        current_title="",
        window_class="AtomicInputProductFixture",
        process_executable=r"C:\\fixture\\atomic.exe",
        client_rect={"left": 10, "top": 20, "right": 650, "bottom": 500},
        window_rect={"left": 10, "top": 20, "right": 650, "bottom": 500},
        dpi=96,
    )


class _WindowService:
    def is_window_minimized(self, hwnd: int) -> bool:
        assert int(hwnd) == 4242
        return False


class _RecordingInputService(InputService):
    def __init__(self) -> None:
        super().__init__()
        self.requests = []
        orig_backends = dict(self._backends)
        self._backends = {"dry_run": self._backends["dry_run"]}
        owner = self
        for backend_id, orig in orig_backends.items():
            if backend_id == "dry_run":
                continue
            class _Backend(InputBackend):
                name = backend_id
                def execute(self, request):
                    return owner._deliver(request)
            backend = _Backend()
            if hasattr(orig, "preflight_transport_settings"):
                backend.preflight_transport_settings = orig.preflight_transport_settings
            self.register_backend(backend)

    def _deliver(self, request):
        self.requests.append(request)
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
            foreground_activated=True,
            safety_confirmed=True,
            real_input_enabled=True,
            metadata=dict(request.metadata or {}),
        )


def _validator_for(lease: ResolvedRuntimeWindowLease):
    def _validate(candidate: ResolvedRuntimeWindowLease):
        assert candidate is lease
        return lease.to_window_info()

    return _validate


def _write_atomic_blueprint(path: Path) -> Path:
    payload = {
        "schema": "blueprint_v2",
        "schema_version": 1,
        "name": "Normal user-saved atomic keypress",
        "entry_node": "key_press",
        "settings": {"real_input": False, "dry_run": True},
        "nodes": [
            {
                "id": "key_press",
                "spec": "input.key_press",
                "title": "Key press",
                "position": {"x": 0, "y": 0},
                "params": {"key": "o", "duration": 0.0},
                "enabled": True,
                "note": "",
                "ui": {},
            },
            {
                "id": "output_transport_node",
                "spec": "resource.output_transport",
                "title": "Atomic OutputTransport",
                "position": {"x": 0, "y": 180},
                "params": {"resource_id": "atomic_output_transport"},
                "enabled": True,
                "note": "",
                "ui": {},
            },
        ],
        "edges": [
            {
                "id": "r_output_key_press",
                "kind": "resource",
                "src_node": "output_transport_node",
                "src_port": "output_transport",
                "dst_node": "key_press",
                "dst_port": "output_transport",
                "enabled": True,
                "label": "",
                "note": "",
            }
        ],
        "resources": [
            {
                "id": "atomic_output_transport",
                "resource_type": "output_transport",
                "name": "Atomic Explicit OutputTransport",
                "value": {
                    "schema": "output_transport_resource_v0_1",
                    "transport_id": "transport:test-atomic-saved",
                    "backend_id": TEST_ATOMIC_BACKEND_ID,
                    "enabled": True,
                    "fallback_policy": "none",
                    "settings": {
                        "foreground_activation_mode": "if_needed",
                        "foreground_settle_ms": 50,
                        "post_action_pause_ms": 0,
                    },
                    "resource_revision": "rev-0001",
                },
                "note": "Test fixture: explicit OutputTransport is the sole backend authority.",
            }
        ],
        "meta": {},
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def test_real_input_atomic_node_without_product_executor_fails_closed_in_unique_runner() -> None:
    result = run_minimal_runtime_plan(_atomic_plan())

    assert result.ok is False
    assert result.input_results["key_press"]["ok"] is False
    assert result.input_results["key_press"]["dry_run"] is False
    assert result.input_results["key_press"]["real_input_enabled"] is False
    assert "REAL_INPUT_EXECUTOR_REQUIRED" in result.input_results["key_press"]["error"]
    assert result.input_results["key_press"]["metadata"]["real_input_executor_required"] is True


def test_run_scoped_atomic_authorization_is_exact_single_keypress_only() -> None:
    auth = build_atomic_input_authorization_for_plan(
        _atomic_plan(),
        run_id="canonical-run-1",
        operator_confirmed=True,
        now_ms=1000,
        real_input_requested=True,
    )
    assert auth is not None
    assert auth.run_id == "canonical-run-1"
    assert auth.node_id == "key_press"
    assert auth.key == "o"
    assert auth.target_role == "primary"
    assert auth.max_dispatches == 1

    assert build_atomic_input_authorization_for_plan(
        _atomic_plan(), run_id="no-confirm", operator_confirmed=False, now_ms=1000, real_input_requested=True
    ) is None
    assert build_atomic_input_authorization_for_plan(
        _atomic_plan(extra_nodes=[RuntimeNode(id="mouse", op="mouse_click", spec="input.mouse_click")]),
        run_id="two-physical",
        operator_confirmed=True,
        now_ms=1000,
        real_input_requested=True,
    ) is None
    assert build_atomic_input_authorization_for_plan(
        RuntimePlan(
            project_name="non atomic",
            entry_node="mouse",
            nodes=[RuntimeNode(id="mouse", op="mouse_click", spec="input.mouse_click")],
            settings={"real_input": True},
        ),
        run_id="mouse-only",
        operator_confirmed=True,
        now_ms=1000,
        real_input_requested=True,
    ) is None


def test_atomic_product_dispatches_exact_product_window_lease_with_input_ownership() -> None:
    plan = _atomic_plan()
    auth = build_atomic_input_authorization_for_plan(
        plan,
        run_id="canonical-run-2",
        operator_confirmed=True,
        now_ms=1000,
        real_input_requested=True,
    )
    lease = _lease()
    input_service = _RecordingInputService()
    runtime = materialize_atomic_input_product(
        plan,
        input_service=input_service,
        atomic_input_authorization=auth,
        input_window_service=_WindowService(),
        window_target_lease_provider=lambda role: lease if role == "primary" else None,
        window_target_lease_validator=_validator_for(lease),
        now_ms=lambda: 1001,
    )
    assert runtime is not None

    result = runtime.execute(plan.nodes[0], plan)
    assert result.ok is True
    assert len(input_service.requests) == 1
    request = input_service.requests[0]
    assert request.action == "key_press"
    assert request.backend == TEST_ATOMIC_BACKEND_ID
    assert request.key == "o"
    assert request.hwnd == lease.resolved_hwnd
    assert request.metadata["real_input_confirmed"] is True
    assert request.metadata["require_foreground_activation"] is True
    assert request.metadata["require_exact_foreground_hwnd"] == lease.resolved_hwnd
    assert request.metadata["output_transport_settings"] == {
        "foreground_activation_mode": "if_needed",
        "foreground_settle_ms": 50,
        "post_action_pause_ms": 0,
    }
    assert request.metadata["product_window_target_profile_id"] == lease.profile_id
    assert request.metadata["product_window_target_lease_id"] == lease.lease_id
    assert request.metadata["product_binding_generation"] == lease.binding_generation
    assert request.metadata["product_window_generation"] == lease.window_generation
    assert request.metadata["bound_window"]["process_id"] == lease.process_id
    assert runtime.input_clean is True
    assert runtime.summary()["binding_grants_permission"] is False


def test_atomic_summary_retains_complete_last_input_result_for_terminal_diagnostics() -> None:
    class _DiagnosticInputService(_RecordingInputService):
        def execute(self, request):
            self.requests.append(request)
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
                foreground_activated=True,
                safety_confirmed=True,
                real_input_enabled=True,
                metadata={
                    **dict(request.metadata or {}),
                    "foreground_activation": {
                        "hwnd": request.hwnd,
                        "foreground_hwnd_before": 999,
                        "foreground_hwnd_after": request.hwnd,
                        "set_foreground_returned": False,
                        "attach_thread_input_used": True,
                        "detach_complete": True,
                        "ok": True,
                    },
                },
            )

    plan = _atomic_plan()
    auth = build_atomic_input_authorization_for_plan(
        plan,
        run_id="canonical-run-diagnostics",
        operator_confirmed=True,
        now_ms=1000,
        real_input_requested=True,
    )
    lease = _lease()
    runtime = materialize_atomic_input_product(
        plan,
        input_service=_DiagnosticInputService(),
        atomic_input_authorization=auth,
        input_window_service=_WindowService(),
        window_target_lease_provider=lambda role: lease,
        window_target_lease_validator=_validator_for(lease),
        now_ms=lambda: 1001,
    )
    assert runtime is not None
    assert runtime.execute(plan.nodes[0], plan).ok is True

    summary = runtime.summary()
    assert summary["last_receipt"]["ok"] is True
    last_input = summary["last_input_result"]
    assert last_input["backend"] == TEST_ATOMIC_BACKEND_ID
    activation = last_input["metadata"]["foreground_activation"]
    assert activation["foreground_hwnd_before"] == 999
    assert activation["foreground_hwnd_after"] == lease.resolved_hwnd
    assert activation["set_foreground_returned"] is False
    assert activation["attach_thread_input_used"] is True
    assert activation["detach_complete"] is True


def test_stale_product_window_lease_rejects_before_physical_dispatch() -> None:
    plan = _atomic_plan()
    auth = build_atomic_input_authorization_for_plan(
        plan,
        run_id="canonical-run-stale",
        operator_confirmed=True,
        now_ms=1000,
        real_input_requested=True,
    )
    lease = _lease()
    input_service = _RecordingInputService()
    validations = {"count": 0}

    def _validator(candidate: ResolvedRuntimeWindowLease):
        validations["count"] += 1
        if validations["count"] >= 2:
            raise ProductWindowTargetError("WINDOW_TARGET_LEASE_STALE", "generation advanced")
        return candidate.to_window_info()

    runtime = materialize_atomic_input_product(
        plan,
        input_service=input_service,
        atomic_input_authorization=auth,
        input_window_service=_WindowService(),
        window_target_lease_provider=lambda role: lease,
        window_target_lease_validator=_validator,
        now_ms=lambda: 1001,
    )
    assert runtime is not None

    result = runtime.execute(plan.nodes[0], plan)
    assert result.ok is False
    assert "TARGET_LEASE_INVALID" in result.detail
    assert input_service.requests == []
    assert runtime.input_clean is True


def test_atomic_product_is_opt_in_and_does_not_preempt_other_real_input_products() -> None:
    plan = _atomic_plan()
    assert materialize_atomic_input_product(
        plan,
        atomic_input_authorization=None,
        input_window_service=_WindowService(),
        window_target_lease_provider=lambda role: _lease(),
        window_target_lease_validator=_validator_for(_lease()),
    ) is None

    auth = build_atomic_input_authorization_for_plan(
        plan,
        run_id="canonical-run-missing-target",
        operator_confirmed=True,
        now_ms=1000,
        real_input_requested=True,
    )
    with pytest.raises(AtomicInputProductError, match="PRODUCT_TARGET_AUTHORITY_REQUIRED"):
        materialize_atomic_input_product(
            plan,
            atomic_input_authorization=auth,
            input_window_service=_WindowService(),
            now_ms=lambda: 1001,
        )


def test_normal_saved_single_keypress_uses_standard_compiler_unique_runner_and_atomic_product(tmp_path: Path) -> None:
    path = _write_atomic_blueprint(tmp_path / "scene_a_open_panel.blueprint_v2.json")
    compiled = compile_saved_blueprint_product(path)
    request = CanonicalApplicationRunRequest(
        project_path=path,
        execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT,
        operator_confirmed_real_input=True,
    )
    base = RuntimeServiceBundle()
    admitted = CanonicalApplicationRunService._apply_run_scoped_atomic_authorization(
        request,
        compiled=compiled,
        run_id="canonical-normal-user-blueprint",
        services=base,
    )
    assert admitted.atomic_input_authorization is not None

    lease = _lease()
    input_service = _RecordingInputService()
    services = RuntimeServiceBundle(
        input_service=input_service,
        input_window_service=_WindowService(),
        atomic_input_authorization=admitted.atomic_input_authorization,
        window_target_lease_provider=lambda role: lease,
        window_target_lease_validator=_validator_for(lease),
        input_now_ms=lambda: int(admitted.atomic_input_authorization.issued_at_ms) + 1,
    )
    product_run = run_compiled_blueprint_product(
        compiled,
        services=services,
        execution_settings={"real_input": True, "dry_run": False},
    )

    assert product_run.compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert product_run.result.ok is True
    assert product_run.result.visited == ["key_press"]
    assert product_run.result.input_results["key_press"]["dry_run"] is False
    assert product_run.result.input_results["key_press"]["backend"] == TEST_ATOMIC_BACKEND_ID
    assert len(input_service.requests) == 1
    atomic_diag = product_run.service_diagnostics["atomic_input_product"]
    assert atomic_diag["unique_runner"] is True
    assert atomic_diag["second_runner"] is False
    assert atomic_diag["product_window_target_lease"]["lease_id"] == lease.lease_id


def test_canonical_application_run_executes_normal_atomic_keypress_through_product_executor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write_atomic_blueprint(tmp_path / "canonical_atomic.blueprint_v2.json")
    lease = _lease()
    input_service = _RecordingInputService()

    monkeypatch.setattr(
        CanonicalApplicationRunService,
        "_build_application_services",
        staticmethod(
            lambda _request: RuntimeServiceBundle(
                input_service=input_service,
                input_window_service=_WindowService(),
            )
        ),
    )
    service = CanonicalApplicationRunService(
        window_target_lease_provider=lambda role: lease if role == "primary" else None,
        window_target_lease_validator=_validator_for(lease),
    )
    outcome = service.run(
        CanonicalApplicationRunRequest(
            project_path=path,
            execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT,
            operator_confirmed_real_input=True,
            requested_run_id="canonical-atomic-integration",
            skip_wait=True,
            max_steps=16,
        )
    )

    assert outcome.receipt.ok is True, outcome.receipt.error
    assert outcome.result is not None
    assert outcome.result.ok is True
    assert len(input_service.requests) == 1
    request = input_service.requests[0]
    assert request.action == "key_press"
    assert request.key == "o"
    assert request.backend == TEST_ATOMIC_BACKEND_ID
    assert request.hwnd == lease.resolved_hwnd
    assert request.metadata["product_window_target_lease_id"] == lease.lease_id
    assert service.active_run_ids() == ()
    cleanup = outcome.service_diagnostics["canonical_terminal_cleanup"]
    assert cleanup["cleanup_complete"] is True
    assert cleanup["terminal_input_release_confirmed"] is True


def test_atomic_input_hotfix_has_no_graduation_or_second_runner_authority() -> None:
    root = Path(__file__).resolve().parents[1]
    atomic_source = (root / "automation_studio" / "atomic_input_product.py").read_text(encoding="utf-8")
    runtime_source = (root / "automation_studio" / "blueprint_runtime_product.py").read_text(encoding="utf-8")
    runner_source = (root / "automation_studio" / "runtime_plan" / "runner.py").read_text(encoding="utf-8")

    for forbidden in (
        "Koyori Human Demonstration Graduation Target",
        "scene_a_open_panel",
        "learned.capability.open_panel",
        "HD12B",
    ):
        assert forbidden not in atomic_source
    assert "ATOMIC_INPUT_BACKEND" not in atomic_source
    assert "class AtomicInputProductRuntime" in atomic_source
    assert "class AtomicInputRunner" not in atomic_source
    assert "run_minimal_runtime_plan(" not in atomic_source
    assert "materialize_desktop_actuation_product" in runtime_source
    assert "input_executor=actuation_runtime.input_executor" in runtime_source
    assert "REAL_INPUT_EXECUTOR_REQUIRED" in runner_source
