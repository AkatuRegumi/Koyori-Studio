from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.gameplay_canvas_authoring_actions import (
    commit_frozen_region_meter_layer_authoring,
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
from automation_studio.resident_environment_context import (
    OBSERVATION_MODE_ON_DEMAND,
    ResidentEnvironmentContext,
)
from automation_studio.semantic_observation_product_contract import (
    inspect_semantic_observation_blueprint,
)


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples" / "reactive_approved_yolo_runtime_layer6a.blueprint_v2.json"


def _sha(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _project(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "project"
    manifest = create_koyori_project_manifest(
        root,
        display_name="OL2 Canvas Meter Layers",
        project_id_factory=lambda: "kproj_" + "2" * 32,
    )
    store = KoyoriProjectAssetIndexStore(manifest)
    store.create()

    base = root / "Observation" / "base.blueprint_v2.json"
    base.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(FIXTURE, base)
    store.add_asset(
        KoyoriProjectAssetEntry(
            asset_id="asset.saved_blueprint.ol2_base",
            asset_kind="saved_blueprint",
            ownership=OWNERSHIP_INTERNAL,
            stable_identity=KoyoriProjectStableIdentity(
                identity_type="blueprint_project_uid",
                identity={"project_uid": "ol2-base-observation"},
            ),
            locator=KoyoriProjectAssetLocator(
                ownership=OWNERSHIP_INTERNAL,
                relative_path="Observation/base.blueprint_v2.json",
            ),
            fingerprint={"sha256": _sha(base)},
            authority="saved_blueprint_v2",
            display_name="OL2 Base Observation",
            tags=("observation",),
        ),
        expected_revision=0,
    )
    return manifest.manifest_path, base


def _projection(
    *,
    frame_id: str = "ol2-frame-20",
    authority_epoch: int = 8,
    publication_sequence: int = 20,
) -> dict:
    return {
        "authority_epoch": authority_epoch,
        "publication_sequence": publication_sequence,
        "frame": {
            "frame_id": frame_id,
            "backend_generation": 2,
            "source_generation": 4,
            "device_generation": 5,
            "window_generation": 6,
            "materialization_id": "mat-ol2",
            "coordinate_space": "window_client",
            "capture_region": [100, 200, 16, 16],
            "content_size": [16, 16],
            "pixel_format": "RGB",
        },
    }


def _identity(projection: dict) -> dict:
    frame = projection["frame"]
    return {
        "authority_epoch": projection["authority_epoch"],
        "publication_sequence": projection["publication_sequence"],
        "frame_id": frame["frame_id"],
        "coordinate_space": frame["coordinate_space"],
        "capture_region": list(frame["capture_region"]),
        "content_size": list(frame["content_size"]),
        "backend_generation": frame["backend_generation"],
        "source_generation": frame["source_generation"],
        "device_generation": frame["device_generation"],
        "window_generation": frame["window_generation"],
        "materialization_id": frame["materialization_id"],
    }


def _interaction(projection: dict) -> dict:
    return {
        "kind": "region",
        "ok": True,
        "reason": "COORDINATE_OK",
        "frame_local_rect": [2, 3, 8, 2],
        "coordinate_rect": [102, 203, 8, 2],
        "normalized_rect": [],
        "geometry_identity": _identity(projection),
        "authoring_committed": False,
        "input_dispatched": False,
    }


def test_ol2_project_meter_upsert_keeps_base_stable_and_revises_one_layer(
    tmp_path: Path,
) -> None:
    manifest, base = _project(tmp_path)
    base_before = base.read_bytes()
    base_sha_before = _sha(base)

    first = upsert_project_meter_observation_layer(
        manifest,
        base_observation_path=base,
        measurement_key="target_meter_empty_coverage",
        target_rgb=[32, 32, 32],
        tolerance=12,
        sample_region={"x": 100, "y": 40, "width": 320, "height": 18},
    )
    assert first["created"] is True
    assert first["layer_revision"] == 1
    assert first["layer_key"] == "meter.target_meter_empty_coverage"
    first_asset_id = first["layer_asset_id"]
    first_path = first["layer_path"]

    second = upsert_project_meter_observation_layer(
        manifest,
        base_observation_path=base,
        measurement_key="target_meter_empty_coverage",
        target_rgb=[48, 48, 48],
        tolerance=18,
        sample_region={"x": 110, "y": 44, "width": 360, "height": 20},
    )
    assert second["created"] is False
    assert second["layer_revision"] == 2
    assert second["layer_asset_id"] == first_asset_id
    assert second["layer_path"] == first_path

    stack = inspect_project_observation_layer_stack(
        manifest,
        base_observation_path=base,
    )
    assert stack["layer_count"] == 1
    assert stack["layers"][0]["layer_revision"] == 2
    assert base.read_bytes() == base_before
    assert _sha(base) == base_sha_before == second["base_observation_sha256"]
    assert second["base_blueprint_mutated"] is False
    assert second["base_observation_cloned"] is False
    assert second["runtime_model_admission_mutated"] is False

    compiled = compile_saved_blueprint_product(
        base,
        observation_layer_paths=stack["layer_paths"],
    )
    scene = compiled.plan.node_map()["scene_source"]
    profile = dict(scene.params["perception_profile"])
    meters = [
        item
        for item in profile["observers"]
        if item["observer_id"] == "meter_target_meter_empty_coverage"
    ]
    assert len(meters) == 1
    assert meters[0]["params"]["target_rgb"] == [48, 48, 48]
    assert meters[0]["params"]["tolerance"] == 18
    assert meters[0]["params"]["sample_region"] == {
        "x": 110,
        "y": 44,
        "width": 360,
        "height": 20,
    }


def test_ol2_semantic_preflight_and_resident_configuration_see_layer_stack(
    tmp_path: Path,
) -> None:
    manifest, base = _project(tmp_path)
    first = upsert_project_meter_observation_layer(
        manifest,
        base_observation_path=base,
        measurement_key="target_meter_empty_coverage",
        target_rgb=[32, 32, 32],
        tolerance=12,
        sample_region={"x": 1, "y": 2, "width": 8, "height": 2},
    )
    layer_paths = list(first["observation_layer_paths"])

    contract = inspect_semantic_observation_blueprint(
        base,
        observation_layer_paths=layer_paths,
    ).to_dict()
    assert (
        "measurements.target_meter_empty_coverage"
        in contract["declared_semantic_scene_paths"]
    )
    assert contract["blueprint_sha256"] == _sha(base)

    context = ResidentEnvironmentContext(
        session_factory=lambda path, session_id: None,
    )
    first_snapshot = context.configure(
        mode=OBSERVATION_MODE_ON_DEMAND,
        source_blueprint_path=base,
        observation_layer_paths=layer_paths,
    )
    first_identity = dict(first_snapshot.configured_source_identity)
    assert list(first_snapshot.observation_layer_paths) == layer_paths
    assert first_identity["sha256"] == _sha(base)
    assert first_identity["observation_layer_stack_sha256"]

    configured_contract = context.configured_semantic_observation_contract()
    assert configured_contract["ok"] is True
    assert (
        "measurements.target_meter_empty_coverage"
        in configured_contract["declared_semantic_scene_paths"]
    )

    second = upsert_project_meter_observation_layer(
        manifest,
        base_observation_path=base,
        measurement_key="target_meter_empty_coverage",
        target_rgb=[32, 32, 32],
        tolerance=24,
        sample_region={"x": 1, "y": 2, "width": 10, "height": 2},
    )
    assert second["layer_path"] == layer_paths[0]
    second_snapshot = context.configure(
        mode=OBSERVATION_MODE_ON_DEMAND,
        source_blueprint_path=base,
        observation_layer_paths=second["observation_layer_paths"],
    )
    second_identity = dict(second_snapshot.configured_source_identity)

    assert second_identity["sha256"] == first_identity["sha256"]
    assert (
        second_identity["observation_layer_stack_sha256"]
        != first_identity["observation_layer_stack_sha256"]
    )
    assert (
        second_snapshot.last_invalidation_reason
        == "observation_source_revision_changed_same_path"
    )
    context.close()


class _CanvasController:
    def __init__(self, manifest: Path, base: Path, projection: dict) -> None:
        self.koyori_project_manifest_path = manifest
        self.base = base
        self.projection = projection
        self.layer_calls: list[dict] = []
        self.legacy_meter_calls: list[dict] = []

    def authoritative_visual_snapshot(self):
        return {"latest_projection": self.projection}

    def author_gameplay_meter_observation_layer(self, **kwargs):
        self.layer_calls.append(dict(kwargs))
        return upsert_project_meter_observation_layer(
            self.koyori_project_manifest_path,
            base_observation_path=self.base,
            measurement_key=kwargs["measurement_key"],
            target_rgb=kwargs["target_rgb"],
            tolerance=kwargs["tolerance"],
            sample_region=kwargs["sample_region"],
        )

    def author_gameplay_meter_observation_profile(self, **kwargs):
        self.legacy_meter_calls.append(dict(kwargs))
        raise AssertionError("OL2 Project Canvas path must not call legacy meter authoring")


def test_ol2_freeze_first_canvas_meter_delegates_once_to_project_layer_product(
    tmp_path: Path,
) -> None:
    manifest, base = _project(tmp_path)
    frozen = _projection()
    controller = _CanvasController(
        manifest,
        base,
        _projection(frame_id="ol2-frame-21", publication_sequence=21),
    )

    result = commit_frozen_region_meter_layer_authoring(
        controller,
        view_state="FROZEN",
        automatic_freeze=False,
        interaction=_interaction(frozen),
        frozen_visual_projection=frozen,
        human_confirmed=True,
        provider_id="wgc_window",
        measurement_key="target_meter_empty_coverage",
        target_rgb=[32, 32, 32],
        tolerance=12,
        source_blueprint_path=str(base),
    )

    assert len(controller.layer_calls) == 1
    assert controller.legacy_meter_calls == []
    call = controller.layer_calls[0]
    assert call["sample_region"] == {"x": 2, "y": 3, "width": 8, "height": 2}
    assert result["kind"] == "meter_layer"
    assert result["delegated_product_mutation_count"] == 1
    assert result["project_layer_product_delegated"] is True
    assert result["product_result"]["layer_revision"] == 1
    assert base.is_file()


def test_ol2_gameplay_canvas_project_path_keeps_base_and_admission_identity() -> None:
    source = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")

    assert "commit_frozen_region_meter_layer_authoring" in source
    assert "保存数值条图层并应用" in source
    assert "基础观察配置、模型和加载权限保持不变" in source

    start = source.index("def _complete_canvas_meter_layer_authoring")
    end = source.index("def _report_canvas_authoring_error", start)
    completion = source[start:end]
    assert "observation_layer_paths=layer_paths" in completion
    assert "adopt_observation_blueprint(" not in completion
    assert "submit_runtime_model_admission(" not in completion
    assert "author_gameplay_meter_observation_profile" not in completion
    assert "observation_path.setText(base_path)" in completion

    author_start = source.index("def author_meter_from_frozen_region")
    author_end = source.index("def author_template_from_frozen_region", author_start)
    author = source[author_start:author_end]
    assert "if koyori_project_manifest_path is not None:" in author
    assert "commit_frozen_region_meter_layer_authoring(" in author
    assert "commit_frozen_region_meter_authoring(" in author

    configure_start = source.index("def configure_observation()")
    configure_end = source.index("def start_trial()", configure_start)
    configure = source[configure_start:configure_end]
    assert "_project_observation_layer_stack_for(path)" in configure
    assert "observation_layer_paths=list(" in configure


def test_ol2_resident_layer_path_is_precompile_only_and_never_second_runtime() -> None:
    resident = (
        ROOT / "automation_studio" / "resident_environment_context.py"
    ).read_text(encoding="utf-8")
    assert "compose_observation_authoring_layers(" in resident
    assert "compile_blueprint_v2_to_runtime_plan(" in resident
    assert "materialize_read_only_perception_product(" in resident
    assert "RuntimePlanRunner" not in resident
    assert "run_saved_blueprint_product" not in resident
    assert "InputService" not in resident

    shell = (
        ROOT / "automation_studio" / "koyori_desktop_shell_controller.py"
    ).read_text(encoding="utf-8")
    assert "def author_gameplay_meter_observation_layer" in shell
    assert "upsert_project_meter_observation_layer(" in shell
    assert "def configure_observation(" in shell
    assert '"observation_layer_paths"' in shell
