from __future__ import annotations

import ast
from copy import deepcopy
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
from automation_studio.blueprint_v2.models import BlueprintV2Project
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.capture_backend_product import (
    CAPTURE_SOURCE_PRODUCT_TARGET_LEASE_INVALID,
    CAPTURE_SOURCE_PRODUCT_TARGET_REQUIRED,
    materialize_capture_backend_product,
)
from automation_studio.capture_source_registry import (
    CAPTURE_SOURCE_SCHEMA_INVALID,
    CaptureSourceContractError,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.product_window_target_binding import ProductWindowTargetAuthority
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.resident_environment_context import (
    OBSERVATION_MODE_ON_DEMAND,
    ResidentEnvironmentContext,
)
from automation_studio.services.window_service import RectInfo, WindowInfo
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository

ROOT = Path(__file__).resolve().parents[1]
LEGACY_PROJECT = ROOT / "examples" / "reactive_capture_source_window_binding_mss_v4246.blueprint_v2.json"


class _StaticProvider:
    def __init__(self, provider_id: str, *, width: int, height: int) -> None:
        self.provider_id = provider_id
        self.width = int(width)
        self.height = int(height)
        self.closed = False
        self.capture_count = 0
        self.window_generation = 1
        self.backend_generation = 1

    def capture_frame(self, *, frame_id: int, region: Any = None) -> FrameSnapshot:
        if region not in (None, (), []):
            raise AssertionError("backend received unexpected runtime ROI override")
        self.capture_count += 1
        return FrameSnapshot(
            width=self.width,
            height=self.height,
            pixel_format="RGB",
            data=bytes([17, 29, 43]) * (self.width * self.height),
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
            "capture_count": self.capture_count,
            "closed": self.closed,
            "window_generation": self.window_generation,
            "backend_generation": self.backend_generation,
            "outstanding_frame_leases": 0,
        }


class _MutableWindowService:
    def __init__(self, windows: list[WindowInfo]) -> None:
        self.windows = list(windows)
        self.foreground: WindowInfo | None = None
        self.foreground_calls = 0

    def list_windows(self, *, exclude_hwnds=None, include_noise: bool = False) -> list[WindowInfo]:
        del include_noise
        excluded = {int(value) for value in (exclude_hwnds or [])}
        return [item for item in self.windows if int(item.hwnd) not in excluded]

    def window_info(self, hwnd: int) -> WindowInfo | None:
        return next((item for item in self.windows if int(item.hwnd) == int(hwnd)), None)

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

    def is_window_minimized(self, hwnd: int) -> bool:
        del hwnd
        return False

    def foreground_window(self) -> WindowInfo | None:
        self.foreground_calls += 1
        return self.foreground


def _window(
    hwnd: int,
    *,
    title: str = "Game A",
    class_name: str = "GameAWindow",
    executable: str = r"C:\\Games\\GameA.exe",
    pid: int = 1000,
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


def _target_role_payload() -> dict[str, Any]:
    payload = json.loads(LEGACY_PROJECT.read_text(encoding="utf-8"))
    payload["name"] = "WB2 Product-owned Primary Window Target Capture"
    payload["resources"] = [
        item for item in payload["resources"] if item.get("resource_type") != "window_binding"
    ]
    capture = next(item for item in payload["resources"] if item["resource_type"] == "capture_source")
    capture["id"] = "capture_source:product_primary_window_client"
    capture["name"] = "WB2 Product Primary Window Client CaptureSource"
    capture["value"].pop("window_binding_id", None)
    capture["value"]["source_id"] = "capture_source:product_primary_window_client"
    capture["value"]["target_role"] = "primary"
    scene = next(item for item in payload["nodes"] if item["id"] == "scene_source")
    scene["params"]["capture_source_id"] = "capture_source:product_primary_window_client"
    return payload


def _write_target_role_project(tmp_path: Path) -> Path:
    path = tmp_path / "wb2_primary_target.blueprint_v2.json"
    path.write_text(json.dumps(_target_role_payload(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _authority(tmp_path: Path, service: _MutableWindowService, target: WindowInfo) -> ProductWindowTargetAuthority:
    authority = ProductWindowTargetAuthority(
        window_service=service,
        repository=WindowTargetProfileRepository(tmp_path / "profiles.json"),
        now_ms=lambda: 123_456,
    )
    snapshot = authority.bind_selected_window(target, profile_id="game-a", display_name="Game A")
    assert snapshot.runtime_lease["runtime_hwnd"] == int(target.hwnd)
    return authority


def test_wb2_saved_blueprint_declares_target_role_not_concrete_window_identity(tmp_path: Path) -> None:
    project_path = _write_target_role_project(tmp_path)
    compiled = compile_saved_blueprint_product(project_path)
    node = compiled.plan.node_map()["scene_source"]
    source = dict(node.params["compiled_capture_source"])
    assert source["source_kind"] == "window_client"
    assert source["coordinate_space"] == "window_client"
    assert source["target_role"] == "primary"
    assert source["window_binding_id"] == ""
    assert node.params["compiled_window_binding"] == {}
    assert not any(item.resource_type == "window_binding" for item in compiled.project.resources)

    malformed = deepcopy(_target_role_payload())
    capture = next(item for item in malformed["resources"] if item["resource_type"] == "capture_source")
    capture["value"]["window_binding_id"] = "window_binding:also_present"
    validation = validate_blueprint_v2(BlueprintV2Project.from_dict(malformed), default_registry())
    assert not validation.ok
    assert any(CAPTURE_SOURCE_SCHEMA_INVALID in str(item) for item in validation.errors)


def test_wb2_capture_materializer_requires_product_authority_and_never_foreground_falls_back(tmp_path: Path) -> None:
    project_path = _write_target_role_project(tmp_path)
    compiled = compile_saved_blueprint_product(project_path)
    game = _window(101, pid=1001)
    browser = _window(202, title="Browser B", class_name="Browser", executable=r"C:\\Browser\\browser.exe", pid=2002)
    service = _MutableWindowService([game, browser])
    service.foreground = browser

    with pytest.raises(CaptureSourceContractError) as exc:
        materialize_capture_backend_product(compiled.plan, run_id="wb2-missing-authority", window_service=service)
    assert CAPTURE_SOURCE_PRODUCT_TARGET_REQUIRED in str(exc.value)
    assert service.foreground_calls == 0

    authority = _authority(tmp_path, service, game)
    raw = _StaticProvider("mss_window_client", width=320, height=180)
    with patch("automation_studio.capture_backend_product.create_explicit_mss_provider", return_value=raw):
        runtime = materialize_capture_backend_product(
            compiled.plan,
            run_id="wb2-capture",
            window_service=service,
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
        )
        assert runtime is not None
        fact = runtime.materialization_fact()
        frame = runtime.provider.capture_frame(frame_id=1)
        summary = runtime.summary()
        runtime.close("wb2_test_done")

    lease = fact["product_window_target_lease"]
    assert fact["product_window_target_role"] == "primary"
    assert fact["product_window_target_authority_consumed"] is True
    assert lease["profile_id"] == "game-a"
    assert lease["runtime_hwnd"] == 101
    assert summary["provider"]["runtime_resolved_hwnd"] == 101
    assert summary["provider"]["window_target_role"] == "primary"
    assert frame.metadata["product_window_target_profile_id"] == "game-a"
    assert frame.metadata["product_window_target_lease_id"] == lease["lease_id"]
    assert frame.metadata["product_binding_generation"] == lease["binding_generation"]
    assert frame.metadata["product_window_generation"] == lease["window_generation"]
    assert service.foreground_calls == 0


def test_wb2_capture_consumer_rejects_old_lease_after_binding_generation_changes(tmp_path: Path) -> None:
    project_path = _write_target_role_project(tmp_path)
    compiled = compile_saved_blueprint_product(project_path)
    game = _window(101, pid=1001)
    service = _MutableWindowService([game])
    authority = _authority(tmp_path, service, game)
    raw = _StaticProvider("mss_window_client", width=320, height=180)

    with patch("automation_studio.capture_backend_product.create_explicit_mss_provider", return_value=raw):
        runtime = materialize_capture_backend_product(
            compiled.plan,
            run_id="wb2-stale",
            window_service=service,
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
        )
        assert runtime is not None
        runtime.provider.capture_frame(frame_id=1)
        authority.unbind(reason="test_binding_changed")
        with pytest.raises(CaptureSourceContractError) as exc:
            runtime.provider.capture_frame(frame_id=2)
        runtime.close("wb2_stale_done")
    assert CAPTURE_SOURCE_PRODUCT_TARGET_LEASE_INVALID in str(exc.value)


def test_wb2_resident_and_canonical_shared_perception_consume_same_product_owned_lease(tmp_path: Path) -> None:
    project_path = _write_target_role_project(tmp_path)
    game = _window(101, pid=1001)
    service = _MutableWindowService([game])
    authority = _authority(tmp_path, service, game)

    with patch(
        "automation_studio.capture_backend_product.create_explicit_mss_provider",
        side_effect=lambda *a, **k: _StaticProvider("mss_window_client", width=320, height=180),
    ):
        resident = ResidentEnvironmentContext(
            capture_window_service=service,
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
        )
        resident.configure(mode=OBSERVATION_MODE_ON_DEMAND, source_blueprint_path=project_path)
        observed = resident.observe_once()
        assert observed.ok, observed.to_dict()
        resident_lease = dict(observed.session_summary["product_window_target_lease"])
        resident.close()

        run = run_saved_blueprint_product(
            project_path,
            services=RuntimeServiceBundle(
                capture_window_service=service,
                window_target_lease_provider=authority.resolve_role_lease,
                window_target_lease_validator=authority.validate_runtime_lease,
            ),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=5000,
            run_timeout_ms=30000,
            skip_wait=True,
        )
    assert run.result.ok, run.result.error
    canonical = dict(run.service_diagnostics["capture_backend_product"])
    canonical_lease = dict(canonical["product_window_target_lease"])
    assert resident_lease["profile_id"] == canonical_lease["profile_id"] == "game-a"
    assert resident_lease["lease_id"] == canonical_lease["lease_id"]
    assert resident_lease["binding_generation"] == canonical_lease["binding_generation"]
    assert resident_lease["window_generation"] == canonical_lease["window_generation"]
    assert canonical["product_window_target_authority_consumed"] is True


def test_wb2_source_has_no_second_runner_input_authority_or_foreground_fallback() -> None:
    paths = [
        ROOT / "automation_studio" / "product_window_target_binding.py",
        ROOT / "automation_studio" / "capture_source_registry.py",
        ROOT / "automation_studio" / "capture_backend_product.py",
        ROOT / "automation_studio" / "read_only_perception_product.py",
        ROOT / "automation_studio" / "blueprint_runtime_product.py",
        ROOT / "automation_studio" / "resident_environment_context.py",
    ]
    trees = [ast.parse(path.read_text(encoding="utf-8"), filename=str(path)) for path in paths]
    classes = {node.name for tree in trees for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}
    assert classes.isdisjoint({"RuntimeSession", "WindowTargetRunner", "WindowBindingRunner", "CaptureRunner"})
    capture_source = (ROOT / "automation_studio" / "capture_backend_product.py").read_text(encoding="utf-8")
    assert ".foreground_window(" not in capture_source
