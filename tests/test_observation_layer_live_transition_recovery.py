from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import threading
import time

import pytest

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.capture_backend_v2_runtime import (
    CaptureBackendV2Config,
    CaptureBackendV2Session,
)
from automation_studio.explicit_wgc_window_capture_product_v4244 import (
    V4244_TOY_WINDOW_TITLE,
    _FakeCaptureControl,
    _FakeWgcFrame,
    _FakeWindowService,
)
from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetEntry,
    KoyoriProjectAssetIndexStore,
    KoyoriProjectAssetLocator,
    KoyoriProjectStableIdentity,
    OWNERSHIP_INTERNAL,
)
from automation_studio.koyori_project_manifest import create_koyori_project_manifest
from automation_studio.project_observation_layer_stack import (
    inspect_project_observation_layer_stack,
    upsert_project_meter_observation_layer,
)
from automation_studio.runtime_plan.capture_contract import CaptureProviderTransientIdle
from automation_studio.wgc_window_capture import (
    ExplicitWgcCaptureProfile,
    WgcWindowCaptureProvider,
)


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples" / "reactive_approved_yolo_runtime_layer6a.blueprint_v2.json"


def _sha(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _legacy_meter_project(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "project"
    manifest = create_koyori_project_manifest(
        root,
        display_name="Observation Layer Legacy Meter Compatibility",
        project_id_factory=lambda: "kproj_" + "7" * 32,
    )
    store = KoyoriProjectAssetIndexStore(manifest)
    store.create()

    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    profile = next(
        item
        for item in payload["resources"]
        if item["resource_type"] == "observer_profile"
    )
    profile["value"].setdefault("observers", []).append(
        {
            "observer_id": "meter_target_meter_empty_coverage",
            "observer_type": "rgb_region_coverage",
            "enabled": True,
            "params": {
                "target_rgb": [16, 16, 16],
                "tolerance": 8,
                "sample_region": {
                    "x": 10,
                    "y": 20,
                    "width": 100,
                    "height": 12,
                },
            },
            "output": {
                "kind": "scalar_measurement",
                "scene_path": "measurements.target_meter_empty_coverage",
                "measurement_unit": "ratio",
            },
        }
    )

    base = root / "Observation" / "legacy_meter_base.blueprint_v2.json"
    base.parent.mkdir(parents=True, exist_ok=True)
    base.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    store.add_asset(
        KoyoriProjectAssetEntry(
            asset_id="asset.saved_blueprint.legacy_meter_base",
            asset_kind="saved_blueprint",
            ownership=OWNERSHIP_INTERNAL,
            stable_identity=KoyoriProjectStableIdentity(
                identity_type="blueprint_project_uid",
                identity={"project_uid": "legacy-meter-base"},
            ),
            locator=KoyoriProjectAssetLocator(
                ownership=OWNERSHIP_INTERNAL,
                relative_path="Observation/legacy_meter_base.blueprint_v2.json",
            ),
            fingerprint={"sha256": _sha(base)},
            authority="saved_blueprint_v2",
            display_name="Legacy Meter Base",
            tags=("observation",),
        ),
        expected_revision=0,
    )
    return manifest.manifest_path, base


def test_layer_meter_shadows_matching_legacy_embedded_meter_without_mutating_base(
    tmp_path: Path,
) -> None:
    manifest, base = _legacy_meter_project(tmp_path)
    before = base.read_bytes()

    authored = upsert_project_meter_observation_layer(
        manifest,
        base_observation_path=base,
        measurement_key="target_meter_empty_coverage",
        target_rgb=[48, 48, 48],
        tolerance=18,
        sample_region={"x": 110, "y": 44, "width": 360, "height": 20},
    )
    compiled = compile_saved_blueprint_product(
        base,
        observation_layer_paths=authored["observation_layer_paths"],
    )

    assert base.read_bytes() == before
    scene = compiled.plan.node_map()["scene_source"]
    observers = list(dict(scene.params["perception_profile"])["observers"])
    meters = [
        item
        for item in observers
        if item["observer_id"] == "meter_target_meter_empty_coverage"
    ]
    assert len(meters) == 1
    assert meters[0]["observer_type"] == "rgb_region_coverage"
    assert meters[0]["params"]["target_rgb"] == [48, 48, 48]
    assert meters[0]["params"]["tolerance"] == 18
    assert meters[0]["params"]["sample_region"] == {
        "x": 110,
        "y": 44,
        "width": 360,
        "height": 20,
    }
    composition = dict(compiled.plan.meta["observation_layer_composition"])
    assert composition["base_observer_shadowed_count"] == 1
    assert composition["base_observer_shadowed_ids"] == [
        "meter_target_meter_empty_coverage"
    ]
    assert composition["base_blueprint_mutated"] is False
    assert composition["model_authority_mutated"] is False


class _OneFrameWindowsCaptureModule:
    def __init__(self, rgb: bytes, width: int, height: int) -> None:
        self.rgb = bytes(rgb)
        self.width = int(width)
        self.height = int(height)
        outer = self

        class WindowsCapture:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = dict(kwargs)
                self.handlers: dict[str, object] = {}

            def event(self, function):
                self.handlers[function.__name__] = function
                return function

            def start_free_threaded(self) -> _FakeCaptureControl:
                control = _FakeCaptureControl()

                def emit() -> None:
                    callback_control = SimpleNamespace(stop=lambda: None)
                    self.handlers["on_frame_arrived"](
                        _FakeWgcFrame(outer.rgb, outer.width, outer.height),
                        callback_control,
                    )
                    while not control.finished:
                        time.sleep(0.001)

                threading.Thread(target=emit, daemon=True).start()
                return control

        self.WindowsCapture = WindowsCapture


def _one_frame_wgc_provider() -> WgcWindowCaptureProvider:
    width, height = 64, 36
    rgb = bytes((12, 34, 56)) * (width * height)
    return WgcWindowCaptureProvider(
        V4244_TOY_WINDOW_TITLE,
        profile=ExplicitWgcCaptureProfile(
            enabled=True,
            allow_real_capture=True,
            allow_fallback=False,
            first_frame_timeout_ms=250,
            max_frame_wait_ms=10,
        ),
        window_service=_FakeWindowService(
            V4244_TOY_WINDOW_TITLE,
            width=width,
            height=height,
        ),
        windows_capture_module=_OneFrameWindowsCaptureModule(
            rgb,
            width,
            height,
        ),
    )


def test_cpu_wgc_post_first_frame_timeout_is_typed_transient_idle() -> None:
    provider = _one_frame_wgc_provider()
    first = provider.capture_frame(frame_id=1)
    assert first.width == 64
    assert first.height == 36

    with pytest.raises(CaptureProviderTransientIdle) as raised:
        provider.capture_frame(frame_id=2)

    assert raised.value.reason == "capture_provider_no_new_frame"
    assert raised.value.provider_id == "wgc_window"
    assert raised.value.wait_timeout_ms == pytest.approx(10.0)
    provider.close("focused_transient_idle_test")


def test_cpu_wgc_transient_idle_stays_on_canonical_capture_session_without_killing_it() -> None:
    provider = _one_frame_wgc_provider()
    session = CaptureBackendV2Session(
        CaptureBackendV2Config(
            backend_id="wgc_window",
            max_age_ms=5000.0,
            coordinate_space="window_client",
            provider_mode="injected",
            allow_real_capture=True,
            allow_synthetic_fallback=False,
        ),
        capture_provider=provider.capture_frame,
    )
    session.start()

    first = session.capture_once()
    idle = session.capture_once()

    assert first.ok is True
    assert first.event == "frame_published"
    assert idle.ok is True
    assert idle.event == "capture_idle"
    assert idle.reason == "capture_provider_no_new_frame"
    assert session.status == "running"
    assert session.summary()["generation_transition_count"] == 0

    session.stop()
    provider.close("focused_transient_idle_session_test")


def test_project_meter_layer_projects_persistent_canvas_region_overlay(tmp_path: Path) -> None:
    manifest, base = _legacy_meter_project(tmp_path)
    authored = upsert_project_meter_observation_layer(
        manifest,
        base_observation_path=base,
        measurement_key="target_meter_empty_coverage",
        target_rgb=[48, 48, 48],
        tolerance=18,
        sample_region={"x": 110, "y": 44, "width": 360, "height": 20},
    )
    stack = inspect_project_observation_layer_stack(
        manifest,
        base_observation_path=base,
    )

    assert authored["layer_revision"] == 1
    assert stack["authoring_overlays"] == [
        {
            "overlay_kind": "meter_region",
            "layer_key": "meter.target_meter_empty_coverage",
            "layer_revision": 1,
            "observer_id": "meter_target_meter_empty_coverage",
            "observer_type": "rgb_region_coverage",
            "coordinate_space": "window_client",
            "coordinate_rect": [110, 44, 360, 20],
            "enabled": True,
            "label": "Meter · target_meter_empty_coverage · r1",
        }
    ]


def test_live_canvas_has_separate_persistent_layer_overlay_plane() -> None:
    canvas_source = (
        ROOT / "automation_studio" / "ui_qt" / "authoritative_live_canvas.py"
    ).read_text(encoding="utf-8")
    assert "def set_authoring_layer_overlays" in canvas_source
    assert "self._authoring_layer_overlays" in canvas_source
    assert "project_observation_layer_geometry_is_ui_only" in canvas_source

    workbench_source = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")
    assert "def _refresh_project_layer_overlays" in workbench_source
    assert "live_canvas.set_authoring_layer_overlays(overlays)" in workbench_source
    assert "_refresh_project_layer_overlays(base_path)" in workbench_source
    assert "_refresh_project_layer_overlays(path)" in workbench_source
