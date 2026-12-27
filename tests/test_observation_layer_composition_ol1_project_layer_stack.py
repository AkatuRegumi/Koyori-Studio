from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetEntry,
    KoyoriProjectAssetIndexStore,
    KoyoriProjectAssetLocator,
    KoyoriProjectStableIdentity,
    OWNERSHIP_INTERNAL,
)
from automation_studio.koyori_project_manifest import (
    create_koyori_project_manifest,
    load_koyori_project_manifest,
)
from automation_studio.project_observation_layer_stack import (
    OBSERVATION_LAYER_ASSET_KIND,
    ProjectObservationLayerStackError,
    delete_project_observation_layer,
    inspect_project_observation_layer_stack,
    project_observation_layer_stack_authority_facts,
    set_project_observation_layer_enabled,
    upsert_project_observation_layer,
)


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples" / "reactive_approved_yolo_runtime_layer6a.blueprint_v2.json"
PROFILE_ID = "observer_profile:layer6a_yolo_target"


def _sha(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _project(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "project"
    manifest = create_koyori_project_manifest(
        root,
        display_name="OL1 Project Layer Stack",
        project_id_factory=lambda: "kproj_" + "1" * 32,
    )
    store = KoyoriProjectAssetIndexStore(manifest)
    store.create()

    base = root / "Observation" / "base.blueprint_v2.json"
    base.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(FIXTURE, base)
    entry = KoyoriProjectAssetEntry(
        asset_id="asset.saved_blueprint.base_observation",
        asset_kind="saved_blueprint",
        ownership=OWNERSHIP_INTERNAL,
        stable_identity=KoyoriProjectStableIdentity(
            identity_type="blueprint_project_uid",
            identity={"project_uid": "ol1-base-observation"},
        ),
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_INTERNAL,
            relative_path="Observation/base.blueprint_v2.json",
        ),
        fingerprint={"sha256": _sha(base)},
        authority="saved_blueprint_v2",
        display_name="OL1 Base Observation",
        tags=("observation",),
    )
    store.add_asset(entry, expected_revision=0)
    return manifest.manifest_path, base


def _meter_observer(*, tolerance: int, width: int = 320) -> dict:
    return {
        "observer_id": "meter_target_empty",
        "observer_type": "rgb_region_coverage",
        "enabled": True,
        "params": {
            "target_rgb": [32, 32, 32],
            "tolerance": tolerance,
            "sample_region": {
                "x": 100,
                "y": 40,
                "width": width,
                "height": 18,
            },
        },
        "output": {
            "kind": "scalar_measurement",
            "scene_path": "measurements.target_meter_empty_coverage",
            "measurement_unit": "ratio",
        },
    }


def _template_observer() -> dict:
    return {
        "observer_id": "template_merchant",
        "observer_type": "rgb_patch_template",
        "enabled": True,
        "params": {
            "template_rgb": [
                [[10, 20, 30], [11, 21, 31]],
                [[12, 22, 32], [13, 23, 33]],
            ],
            "minimum_similarity": 0.98,
            "anchor_tolerance": 24,
            "search_region": None,
        },
        "output": {
            "kind": "entity_position",
            "entity_role": "target",
            "entity_id": "merchant",
        },
    }


def test_ol1_same_key_updates_same_project_layer_asset_and_revision_without_base_clone(
    tmp_path: Path,
) -> None:
    manifest, base = _project(tmp_path)
    base_bytes = base.read_bytes()

    first = upsert_project_observation_layer(
        manifest,
        base_observation_path=base,
        layer_key="meter.target_meter_empty_coverage",
        target_observer_profile_id=PROFILE_ID,
        coordinate_space="window_client",
        observers=[_meter_observer(tolerance=12)],
        expected_layer_revision=0,
        display_name="Target meter empty coverage",
    )
    assert first.created is True
    assert first.layer_revision == 1

    first_path = Path(first.layer_path)
    first_asset_id = first.layer_asset_id
    first_bytes = first_path.read_bytes()

    second = upsert_project_observation_layer(
        manifest,
        base_observation_path=base,
        layer_key="meter.target_meter_empty_coverage",
        target_observer_profile_id=PROFILE_ID,
        coordinate_space="window_client",
        observers=[_meter_observer(tolerance=18, width=360)],
        expected_layer_revision=1,
        display_name="Target meter empty coverage",
    )
    assert second.created is False
    assert second.layer_revision == 2
    assert second.layer_asset_id == first_asset_id
    assert Path(second.layer_path) == first_path
    assert first_path.read_bytes() != first_bytes
    assert base.read_bytes() == base_bytes

    stack = inspect_project_observation_layer_stack(
        manifest,
        base_observation_path=base,
    )
    assert stack["layer_count"] == 1
    assert len(stack["layer_paths"]) == 1
    assert stack["layers"][0]["layer_key"] == "meter.target_meter_empty_coverage"
    assert stack["layers"][0]["layer_revision"] == 2

    project_manifest = load_koyori_project_manifest(manifest)
    indexed = KoyoriProjectAssetIndexStore(project_manifest).load().index
    layer_assets = [
        item for item in indexed.assets
        if item.asset_kind == OBSERVATION_LAYER_ASSET_KIND
    ]
    assert len(layer_assets) == 1
    assert str(dict(layer_assets[0].fingerprint)["sha256"]).startswith("sha256:")
    relations = [
        item for item in indexed.relationships
        if dict(item.metadata).get("purpose") == "observation_layer_stack"
    ]
    assert len(relations) == 1

    compiled = compile_saved_blueprint_product(
        base,
        observation_layer_paths=stack["layer_paths"],
    )
    scene = compiled.plan.node_map()["scene_source"]
    profile = dict(scene.params["perception_profile"])
    meter = next(
        item for item in profile["observers"]
        if item["observer_id"] == "meter_target_empty"
    )
    assert meter["params"]["tolerance"] == 18
    assert meter["params"]["sample_region"]["width"] == 360
    assert [
        item["observer_id"] for item in profile["observers"]
    ].count("meter_target_empty") == 1


def test_ol1_revision_conflict_fails_closed_without_overwriting_layer(tmp_path: Path) -> None:
    manifest, base = _project(tmp_path)
    first = upsert_project_observation_layer(
        manifest,
        base_observation_path=base,
        layer_key="meter.target_meter_empty_coverage",
        target_observer_profile_id=PROFILE_ID,
        coordinate_space="window_client",
        observers=[_meter_observer(tolerance=12)],
        expected_layer_revision=0,
    )
    path = Path(first.layer_path)
    before = path.read_bytes()

    with pytest.raises(
        ProjectObservationLayerStackError,
        match="PROJECT_OBSERVATION_LAYER_REVISION_CONFLICT",
    ):
        upsert_project_observation_layer(
            manifest,
            base_observation_path=base,
            layer_key="meter.target_meter_empty_coverage",
            target_observer_profile_id=PROFILE_ID,
            coordinate_space="window_client",
            observers=[_meter_observer(tolerance=99)],
            expected_layer_revision=0,
        )

    assert path.read_bytes() == before
    stack = inspect_project_observation_layer_stack(
        manifest,
        base_observation_path=base,
    )
    assert stack["layers"][0]["layer_revision"] == 1


def test_ol1_multiple_keys_form_deterministic_portable_project_layer_stack(
    tmp_path: Path,
) -> None:
    manifest, base = _project(tmp_path)
    upsert_project_observation_layer(
        manifest,
        base_observation_path=base,
        layer_key="template.merchant",
        target_observer_profile_id=PROFILE_ID,
        coordinate_space="window_client",
        observers=[_template_observer()],
        expected_layer_revision=0,
    )
    upsert_project_observation_layer(
        manifest,
        base_observation_path=base,
        layer_key="meter.target_meter_empty_coverage",
        target_observer_profile_id=PROFILE_ID,
        coordinate_space="window_client",
        observers=[_meter_observer(tolerance=12)],
        expected_layer_revision=0,
    )

    stack = inspect_project_observation_layer_stack(
        manifest,
        base_observation_path=base,
    )
    assert [item["layer_key"] for item in stack["layers"]] == [
        "meter.target_meter_empty_coverage",
        "template.merchant",
    ]
    assert stack["layer_count"] == 2

    original_root = Path(manifest).parent
    moved_root = tmp_path / "moved" / "project"
    moved_root.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(original_root), moved_root)

    moved_manifest = moved_root / Path(manifest).name
    moved_base = moved_root / "Observation" / "base.blueprint_v2.json"
    moved_stack = inspect_project_observation_layer_stack(
        moved_manifest,
        base_observation_path=moved_base,
    )
    assert moved_stack["layer_count"] == 2
    assert all(Path(path).is_file() for path in moved_stack["layer_paths"])


def test_ol1_layer_enable_disable_reuses_same_asset_and_revision_contract(
    tmp_path: Path,
) -> None:
    manifest, base = _project(tmp_path)
    base_bytes = base.read_bytes()
    created = upsert_project_observation_layer(
        manifest,
        base_observation_path=base,
        layer_key="meter.target_meter_empty_coverage",
        target_observer_profile_id=PROFILE_ID,
        coordinate_space="window_client",
        observers=[_meter_observer(tolerance=12)],
        expected_layer_revision=0,
        display_name="Target meter empty coverage",
    )
    path = Path(created.layer_path)

    disabled = set_project_observation_layer_enabled(
        manifest,
        base_observation_path=base,
        layer_key="meter.target_meter_empty_coverage",
        expected_layer_revision=1,
        enabled=False,
    )
    assert disabled["changed"] is True
    assert disabled["layer_revision"] == 2
    assert disabled["enabled"] is False
    assert disabled["stack"]["layer_paths"] == []
    assert disabled["stack"]["layers"][0]["enabled"] is False
    assert disabled["stack"]["layers"][0]["layer_revision"] == 2
    assert disabled["stack"]["layers"][0]["layer_asset_id"] == created.layer_asset_id
    assert Path(disabled["stack"]["layers"][0]["path"]) == path
    assert base.read_bytes() == base_bytes

    noop = set_project_observation_layer_enabled(
        manifest,
        base_observation_path=base,
        layer_key="meter.target_meter_empty_coverage",
        expected_layer_revision=2,
        enabled=False,
    )
    assert noop["changed"] is False
    assert noop["layer_revision"] == 2

    enabled = set_project_observation_layer_enabled(
        manifest,
        base_observation_path=base,
        layer_key="meter.target_meter_empty_coverage",
        expected_layer_revision=2,
        enabled=True,
    )
    assert enabled["changed"] is True
    assert enabled["layer_revision"] == 3
    assert enabled["enabled"] is True
    assert enabled["stack"]["layer_paths"] == [path.as_posix()]
    assert base.read_bytes() == base_bytes

    with pytest.raises(
        ProjectObservationLayerStackError,
        match="PROJECT_OBSERVATION_LAYER_REVISION_CONFLICT",
    ):
        set_project_observation_layer_enabled(
            manifest,
            base_observation_path=base,
            layer_key="meter.target_meter_empty_coverage",
            expected_layer_revision=2,
            enabled=False,
        )


def test_ol1_layer_delete_removes_exact_asset_relationship_and_payload_only(
    tmp_path: Path,
) -> None:
    manifest, base = _project(tmp_path)
    base_bytes = base.read_bytes()
    created = upsert_project_observation_layer(
        manifest,
        base_observation_path=base,
        layer_key="meter.target_meter_empty_coverage",
        target_observer_profile_id=PROFILE_ID,
        coordinate_space="window_client",
        observers=[_meter_observer(tolerance=12)],
        expected_layer_revision=0,
    )
    layer_path = Path(created.layer_path)
    assert layer_path.is_file()

    deleted = delete_project_observation_layer(
        manifest,
        base_observation_path=base,
        layer_key="meter.target_meter_empty_coverage",
        expected_layer_revision=1,
    )
    assert deleted["deleted"] is True
    assert deleted["deleted_layer_revision"] == 1
    assert deleted["stack"]["layer_count"] == 0
    assert deleted["stack"]["layer_paths"] == []
    assert not layer_path.exists()
    assert base.read_bytes() == base_bytes

    project_manifest = load_koyori_project_manifest(manifest)
    indexed = KoyoriProjectAssetIndexStore(project_manifest).load().index
    assert not any(
        item.asset_id == created.layer_asset_id
        for item in indexed.assets
    )
    assert not any(
        item.source_asset_id == created.layer_asset_id
        or item.target_asset_id == created.layer_asset_id
        for item in indexed.relationships
    )

    with pytest.raises(
        ProjectObservationLayerStackError,
        match="PROJECT_OBSERVATION_LAYER_NOT_FOUND",
    ):
        delete_project_observation_layer(
            manifest,
            base_observation_path=base,
            layer_key="meter.target_meter_empty_coverage",
            expected_layer_revision=1,
        )


def test_ol1_management_projection_exposes_kind_enabled_counts_and_no_fake_ordering(
    tmp_path: Path,
) -> None:
    manifest, base = _project(tmp_path)
    upsert_project_observation_layer(
        manifest,
        base_observation_path=base,
        layer_key="template.merchant",
        target_observer_profile_id=PROFILE_ID,
        coordinate_space="window_client",
        observers=[_template_observer()],
        expected_layer_revision=0,
        display_name="Merchant template",
    )
    upsert_project_observation_layer(
        manifest,
        base_observation_path=base,
        layer_key="meter.target_meter_empty_coverage",
        target_observer_profile_id=PROFILE_ID,
        coordinate_space="window_client",
        observers=[_meter_observer(tolerance=12)],
        expected_layer_revision=0,
        display_name="Target meter",
    )
    set_project_observation_layer_enabled(
        manifest,
        base_observation_path=base,
        layer_key="template.merchant",
        expected_layer_revision=1,
        enabled=False,
    )

    stack = inspect_project_observation_layer_stack(
        manifest,
        base_observation_path=base,
    )
    assert stack["enabled_layer_count"] == 1
    assert stack["disabled_layer_count"] == 1
    assert stack["ordering"] == "layer_key_ascending"
    assert stack["manual_reordering_supported"] is False

    meter, template = stack["layers"]
    assert meter["layer_kind"] == "meter"
    assert meter["display_name"] == "Target meter"
    assert meter["observer_types"] == ["rgb_region_coverage"]
    assert template["layer_kind"] == "template"
    assert template["display_name"] == "Merchant template"
    assert template["observer_types"] == ["rgb_patch_template"]
    assert template["enabled"] is False


def test_ol1_template_fixture_matches_existing_gameplay_template_role_contract() -> None:
    observer = _template_observer()
    assert observer["output"]["kind"] == "entity_position"
    assert observer["output"]["entity_role"] == "target"


def test_ol1_project_layer_stack_has_no_runtime_or_model_authority() -> None:
    assert project_observation_layer_stack_authority_facts() == {
        "project_layer_payload_authority": True,
        "exact_keyed_upsert_authority": True,
        "layer_revision_authority": True,
        "layer_enable_disable_authority": True,
        "layer_delete_authority": True,
        "pjf2_index_metadata_mutation": True,
        "base_blueprint_mutation_authority": False,
        "base_observation_clone_authority": False,
        "model_binding_authority": False,
        "model_approval_authority": False,
        "runtime_model_admission_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "capture_authority": False,
        "input_authority": False,
    }
