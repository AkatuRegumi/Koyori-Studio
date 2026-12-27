from __future__ import annotations

import ast
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.capture_backend_product import materialize_capture_backend_product
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_APPROVED_REAL_INPUT,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.external_bounded_input import (
    EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_CONTRACT,
    ExternalBoundedInputAuthorization,
    InputExecutionPolicy,
)
from automation_studio.external_bounded_input_v4250 import DeterministicRealInputService
from automation_studio.generic_input_product import (
    GenericInputProductError,
    materialize_generic_input_product,
)
from automation_studio.product_window_target_binding import ProductWindowTargetAuthority
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.semantic_action_product_path_v4224 import SimulatedSemanticActionWorld
from automation_studio.services.window_service import RectInfo, WindowInfo
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository

ROOT = Path(__file__).resolve().parents[1]
P10_PROJECT = ROOT / "examples" / "authorable_verified_action_p10_v4315.blueprint_v2.json"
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
        raise AssertionError("product target consumers must not foreground-fallback")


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
            data=bytes([11, 23, 41]) * (self.width * self.height),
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


def _window(hwnd: int = 303, *, pid: int = 3003) -> WindowInfo:
    return WindowInfo(
        hwnd=int(hwnd),
        title="WB3 Game A",
        rect=RectInfo(100, 100, 436, 319),
        client_rect=RectInfo(108, 131, 428, 311),
        class_name="WB3GameWindow",
        dpi=144,
        process_id=int(pid),
        process_executable=r"C:\Games\WB3GameA.exe",
    )


def _authority(tmp_path: Path, service: _MutableWindowService, target: WindowInfo) -> ProductWindowTargetAuthority:
    authority = ProductWindowTargetAuthority(
        window_service=service,
        repository=WindowTargetProfileRepository(tmp_path / "profiles.json"),
        now_ms=lambda: 10_000,
    )
    snapshot = authority.bind_selected_window(target, profile_id="wb3-game-a", display_name="WB3 Game A")
    assert snapshot.status == "BOUND_RESOLVED"
    return authority


def _target_role_input_payload() -> dict[str, Any]:
    payload = json.loads(P10_PROJECT.read_text(encoding="utf-8"))
    payload["name"] = "WB3 Product-owned Primary Window Target Input"
    payload["resources"].append(
        {
            "id": "input_policy",
            "resource_type": "input_execution_policy",
            "name": "WB3 one-dispatch product target input",
            "value": {
                "schema": "input_execution_policy_resource_v0_1",
                "policy_id": "wb3_primary_one_dispatch",
                "mode": "bounded_foreground_real",
                "backend": "bound_foreground_pyautogui",
                "window_binding_id": "",
                "target_role": "primary",
                "allowed_actions": ["open_menu"],
                "max_dispatches": 1,
                "max_total_duration_ms": 5000,
                "max_press_ms": 120,
                "require_foreground_activation": True,
                "resource_revision": "rev-0001",
            },
            "note": "binding identifies target; policy owns constraints only",
        }
    )
    output_transport = next(
        item for item in payload["resources"]
        if item["resource_type"] == "output_transport"
    )
    output_transport["name"] = "WB3 bounded foreground output"
    output_transport["value"].update(
        {
            "transport_id": "output_transport:wb3_bound_foreground",
            "backend_id": "bound_foreground_pyautogui",
            "enabled": True,
            "fallback_policy": "none",
            "settings": {},
            "resource_revision": "rev-0001",
        }
    )
    payload["nodes"].append(
        {
            "id": "input_policy",
            "spec": "resource.input_execution_policy",
            "title": "Input policy",
            "position": {"x": 20, "y": 220},
            "params": {"resource_id": "input_policy"},
            "enabled": True,
            "note": "",
            "ui": {},
        }
    )
    payload["edges"].append(
        {
            "id": "edge_input_policy_verified",
            "src_node": "input_policy",
            "src_port": "input_execution_policy",
            "dst_node": "verified",
            "dst_port": "input_execution_policy",
            "kind": "resource",
            "enabled": True,
        }
    )
    return payload


def _write_target_role_input_project(tmp_path: Path) -> Path:
    path = tmp_path / "wb3_primary_input.blueprint_v2.json"
    path.write_text(json.dumps(_target_role_input_payload(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _target_role_capture_payload() -> dict[str, Any]:
    payload = json.loads(LEGACY_CAPTURE_PROJECT.read_text(encoding="utf-8"))
    payload["resources"] = [item for item in payload["resources"] if item.get("resource_type") != "window_binding"]
    capture = next(item for item in payload["resources"] if item["resource_type"] == "capture_source")
    capture["value"].pop("window_binding_id", None)
    capture["value"]["target_role"] = "primary"
    return payload


def _write_target_role_capture_project(tmp_path: Path) -> Path:
    path = tmp_path / "wb3_primary_capture.blueprint_v2.json"
    path.write_text(json.dumps(_target_role_capture_payload(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _authorization(policy: InputExecutionPolicy, *, now_ms: int = 10_000) -> ExternalBoundedInputAuthorization:
    return ExternalBoundedInputAuthorization(
        authorization_id="wb3-auth",
        policy_id=policy.policy_id,
        window_binding_id="",
        target_role="primary",
        operator_confirmed=True,
        allowed_actions=tuple(policy.allowed_actions),
        max_dispatches=policy.max_dispatches,
        issued_at_ms=now_ms - 10,
        expires_at_ms=now_ms + 5000,
    )


def _real_plan(project_path: Path):
    compiled = compile_saved_blueprint_product(project_path)
    return compiled, replace(compiled.plan, settings=dict(compiled.plan.settings or {}) | {"real_input": True, "dry_run": False})


def test_wb3_saved_input_policy_can_require_product_target_role_without_window_binding(tmp_path: Path) -> None:
    project_path = _write_target_role_input_project(tmp_path)
    compiled = compile_saved_blueprint_product(project_path)
    verified = compiled.plan.node_map()["verified"]
    assert "input_execution_policy" in verified.input_bindings
    assert "window_binding" not in verified.input_bindings
    assert not any(item.resource_type == "window_binding" for item in compiled.project.resources)

    policy_resource = next(item for item in compiled.plan.resources if item.resource_type == "input_execution_policy")
    policy = InputExecutionPolicy.from_dict(policy_resource.value)
    assert policy.target_role == "primary"
    assert policy.window_binding_id == ""

    invalid = deepcopy(_target_role_input_payload())
    raw = next(item for item in invalid["resources"] if item["resource_type"] == "input_execution_policy")["value"]
    raw["window_binding_id"] = "legacy-and-product-cannot-coexist"
    invalid["resources"].append({
        "id": "legacy-and-product-cannot-coexist",
        "resource_type": "window_binding",
        "name": "Ambiguous legacy selector",
        "value": {
            "schema": "window_binding_resource_v0_1",
            "binding_id": "legacy-and-product-cannot-coexist",
            "title_match": {"mode": "exact", "value": "WB3 Game A"},
            "window_class": "",
            "process_executable": "",
            "selected_window_role": "primary",
            "ambiguity_policy": "fail_closed",
            "resource_revision": "rev-0001",
        },
        "note": "validation fixture only",
    })
    with pytest.raises(Exception) as exc:
        path = tmp_path / "wb3_ambiguous_selector.blueprint_v2.json"
        path.write_text(json.dumps(invalid), encoding="utf-8")
        compile_saved_blueprint_product(path)
    assert "target_role 与兼容 window_binding_id 不能同时存在" in str(exc.value)


def test_wb3_generic_input_consumes_product_owned_lease_without_independent_window_resolution(tmp_path: Path) -> None:
    project_path = _write_target_role_input_project(tmp_path)
    compiled, plan = _real_plan(project_path)
    policy = InputExecutionPolicy.from_dict(
        next(item for item in plan.resources if item.resource_type == "input_execution_policy").value
    )
    target = _window()
    service = _MutableWindowService([target])
    authority = _authority(tmp_path, service, target)
    world = SimulatedSemanticActionWorld(mode="open_menu")
    inputs = DeterministicRealInputService(world)

    with patch(
        "automation_studio.generic_input_product.resolve_window_target",
        side_effect=AssertionError("product target path must not independently resolve WindowBinding"),
    ):
        runtime = materialize_generic_input_product(
            plan,
            scene_state_provider=world.provider,
            input_service=inputs,
            input_window_service=service,
            external_input_authorization=_authorization(policy),
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
            now_ms=lambda: 10_000,
            sleep_fn=lambda _seconds: None,
        )
    assert runtime is not None
    summary = runtime.summary()
    lease = summary["product_window_target_lease"]
    assert summary["materialization_contract"] == EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_CONTRACT
    assert summary["target_role"] == "primary"
    assert summary["window_binding_resource_id"] == ""
    assert summary["product_window_target_authority_consumed"] is True
    assert lease["profile_id"] == "wb3-game-a"
    assert lease["lease_id"] == authority.current_lease().lease_id

    assert runtime.driver.pulse("open_menu", 60) is True
    assert len(inputs.requests) == 1
    metadata = dict(inputs.requests[0]["metadata"])
    assert metadata["product_window_target_role"] == "primary"
    assert metadata["product_window_target_lease_id"] == lease["lease_id"]
    assert metadata["product_binding_generation"] == lease["binding_generation"]
    assert metadata["product_window_generation"] == lease["window_generation"]
    assert inputs.requests[0]["hwnd"] == target.hwnd
    assert service.foreground_calls == 0


def test_wb3_input_revalidates_same_immutable_lease_before_dispatch_and_fails_closed_when_stale(tmp_path: Path) -> None:
    project_path = _write_target_role_input_project(tmp_path)
    _, plan = _real_plan(project_path)
    policy = InputExecutionPolicy.from_dict(
        next(item for item in plan.resources if item.resource_type == "input_execution_policy").value
    )
    target = _window()
    service = _MutableWindowService([target])
    authority = _authority(tmp_path, service, target)
    world = SimulatedSemanticActionWorld(mode="open_menu")
    inputs = DeterministicRealInputService(world)
    runtime = materialize_generic_input_product(
        plan,
        scene_state_provider=world.provider,
        input_service=inputs,
        input_window_service=service,
        external_input_authorization=_authorization(policy),
        window_target_lease_provider=authority.resolve_role_lease,
        window_target_lease_validator=authority.validate_runtime_lease,
        now_ms=lambda: 10_000,
        sleep_fn=lambda _seconds: None,
    )
    assert runtime is not None
    old_lease_id = runtime.product_window_target_lease["lease_id"]

    authority.unbind(reason="wb3_binding_changed_before_dispatch")
    assert runtime.driver.pulse("open_menu", 60) is False
    assert inputs.requests == []
    receipt = runtime.driver.receipts[-1]
    assert receipt["product_window_target_lease_id"] == old_lease_id
    assert "EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_LEASE_INVALID" in receipt["reason"]
    assert runtime.driver.dispatch_count == 0
    assert runtime.driver.input_clean is True


def test_wb3_capture_and_input_materializers_receive_the_same_product_owned_lease_identity(tmp_path: Path) -> None:
    input_path = _write_target_role_input_project(tmp_path)
    capture_path = _write_target_role_capture_project(tmp_path)
    _, input_plan = _real_plan(input_path)
    capture_compiled = compile_saved_blueprint_product(capture_path)
    policy = InputExecutionPolicy.from_dict(
        next(item for item in input_plan.resources if item.resource_type == "input_execution_policy").value
    )
    target = _window()
    service = _MutableWindowService([target])
    authority = _authority(tmp_path, service, target)
    world = SimulatedSemanticActionWorld(mode="open_menu")
    inputs = DeterministicRealInputService(world)

    input_runtime = materialize_generic_input_product(
        input_plan,
        scene_state_provider=world.provider,
        input_service=inputs,
        input_window_service=service,
        external_input_authorization=_authorization(policy),
        window_target_lease_provider=authority.resolve_role_lease,
        window_target_lease_validator=authority.validate_runtime_lease,
        now_ms=lambda: 10_000,
        sleep_fn=lambda _seconds: None,
    )
    assert input_runtime is not None

    raw = _StaticProvider()
    with patch("automation_studio.capture_backend_product.create_explicit_mss_provider", return_value=raw):
        capture_runtime = materialize_capture_backend_product(
            capture_compiled.plan,
            run_id="wb3-capture-input-shared-lease",
            window_service=service,
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
        )
        assert capture_runtime is not None
        capture_fact = capture_runtime.materialization_fact()
        capture_runtime.close("wb3_test_done")

    input_lease = input_runtime.summary()["product_window_target_lease"]
    capture_lease = capture_fact["product_window_target_lease"]
    assert input_lease["lease_id"] == capture_lease["lease_id"] == authority.current_lease().lease_id
    assert input_lease["profile_id"] == capture_lease["profile_id"] == "wb3-game-a"
    assert input_lease["binding_generation"] == capture_lease["binding_generation"]
    assert input_lease["window_generation"] == capture_lease["window_generation"]


def test_wb3_normal_canonical_product_run_uses_product_target_lease_and_keeps_input_authorization_separate(tmp_path: Path) -> None:
    project_path = _write_target_role_input_project(tmp_path)
    compiled = compile_saved_blueprint_product(project_path)
    policy = InputExecutionPolicy.from_dict(
        next(item for item in compiled.plan.resources if item.resource_type == "input_execution_policy").value
    )
    target = _window()
    service = _MutableWindowService([target])
    authority = _authority(tmp_path, service, target)
    world = SimulatedSemanticActionWorld(mode="open_menu")
    inputs = DeterministicRealInputService(world)

    # Binding alone is identity, never permission.
    with pytest.raises(GenericInputProductError) as exc:
        _, real_plan = _real_plan(project_path)
        materialize_generic_input_product(
            real_plan,
            scene_state_provider=world.provider,
            input_service=inputs,
            input_window_service=service,
            external_input_authorization=None,
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
            now_ms=lambda: 10_000,
        )
    assert "EXTERNAL_BOUNDED_INPUT_AUTHORIZATION_REQUIRED" in str(exc.value)
    assert inputs.requests == []

    run = run_saved_blueprint_product(
        project_path,
        services=RuntimeServiceBundle(
            scene_state_provider=world.provider,
            input_service=inputs,
            input_window_service=service,
            external_input_authorization=_authorization(policy),
            input_now_ms=lambda: 10_000,
            input_sleep_fn=lambda _seconds: None,
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
        ),
        execution_settings={"real_input": True, "dry_run": False},
        max_steps=50,
        skip_wait=True,
    )
    assert run.result.ok, run.result.error
    assert run.result.visited == ["start", "verified", "done"]
    generic = dict(run.service_diagnostics["generic_input_product"])
    assert generic["product_window_target_authority_consumed"] is True
    assert generic["product_window_target_lease"]["lease_id"] == authority.current_lease().lease_id
    assert generic["external_bounded_input"]["input_clean"] is True
    assert len(inputs.requests) == 1



def test_wb3_canonical_application_authorization_tracks_target_role_without_becoming_binding_authority(tmp_path: Path) -> None:
    project_path = _write_target_role_input_project(tmp_path)
    request = CanonicalApplicationRunRequest(
        project_path=project_path,
        execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT,
        operator_confirmed_real_input=True,
    )
    services = CanonicalApplicationRunService._build_application_services(request)
    auth = services.external_input_authorization
    assert isinstance(auth, ExternalBoundedInputAuthorization)
    assert auth.target_role == "primary"
    assert auth.window_binding_id == ""
    assert auth.operator_confirmed is True
    assert services.input_window_service is services.capture_window_service
    # This authorization mirrors the saved bounded policy. It carries no HWND, PID,
    # profile identity or lease generation and therefore cannot replace binding truth.
    assert not any(key in auth.to_dict() for key in ("hwnd", "pid", "profile_id", "lease_id", "binding_generation"))

def test_wb3_legacy_window_binding_input_compatibility_remains_available() -> None:
    # The historical P1A product remains a supported compatibility path during WB3.
    compiled = compile_saved_blueprint_product(ROOT / "examples" / "p1a_bound_target_browser_scroll_v4316.blueprint_v2.json")
    policy = InputExecutionPolicy.from_dict(
        next(item for item in compiled.plan.resources if item.resource_type == "input_execution_policy").value
    )
    assert policy.window_binding_id == "window_binding:p1a_browser_target"
    assert policy.target_role == ""
    assert "window_binding" in compiled.plan.node_map()["verified"].input_bindings


def test_wb3_source_keeps_one_window_target_authority_and_existing_inputownership_boundary() -> None:
    paths = [
        ROOT / "automation_studio" / "generic_input_product.py",
        ROOT / "automation_studio" / "external_bounded_input.py",
        ROOT / "automation_studio" / "blueprint_runtime_product.py",
        ROOT / "automation_studio" / "product_window_target_binding.py",
    ]
    trees = [ast.parse(path.read_text(encoding="utf-8"), filename=str(path)) for path in paths]
    classes = {node.name for tree in trees for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}
    assert classes.isdisjoint({"RuntimeSession", "InputWindowBindingService", "InputBindingAuthority", "WindowTargetRunner"})

    generic_source = (ROOT / "automation_studio" / "generic_input_product.py").read_text(encoding="utf-8")
    external_source = (ROOT / "automation_studio" / "external_bounded_input.py").read_text(encoding="utf-8")
    assert "ProductWindowTargetAuthority(" not in generic_source
    assert "ProductWindowTargetAuthority(" not in external_source
    assert ".foreground_window(" not in generic_source
    assert ".foreground_window(" not in external_source
    assert "InputOwnership()" in external_source
    assert "external_input_authorization" in generic_source
    assert "window_target_lease_validator" in generic_source
