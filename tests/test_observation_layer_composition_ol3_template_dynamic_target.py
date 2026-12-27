from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.gameplay_canvas_authoring_actions import (
    commit_frozen_region_patch_template_layer_authoring,
)
from automation_studio.gameplay_io_profiles import GameplayIOProfileService
from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetEntry,
    KoyoriProjectAssetIndexStore,
    KoyoriProjectAssetLocator,
    KoyoriProjectStableIdentity,
    OWNERSHIP_INTERNAL,
)
from automation_studio.koyori_project_manifest import create_koyori_project_manifest
from automation_studio.nodes.builtin import default_registry
from automation_studio.project_observation_layer_stack import (
    inspect_project_observation_layer_stack,
    upsert_project_patch_template_observation_layer,
)
from automation_studio.semantic_observation_product_contract import (
    inspect_semantic_observation_blueprint,
    project_semantic_predicate_preview,
)


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples" / "reactive_approved_yolo_runtime_layer6a.blueprint_v2.json"
CAPTURE_FIXTURE = ROOT / "examples" / "koyori_primary_window_wgc_context.blueprint_v2.json"


def _sha(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _project(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "project"
    manifest = create_koyori_project_manifest(
        root,
        display_name="OL3 Template Dynamic Target",
        project_id_factory=lambda: "kproj_" + "3" * 32,
    )
    store = KoyoriProjectAssetIndexStore(manifest)
    store.create()

    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    capture_payload = json.loads(CAPTURE_FIXTURE.read_text(encoding="utf-8"))
    payload["resources"] = [
        item
        for item in list(payload.get("resources", []) or [])
        if item.get("resource_type") not in {"model_resource", "capture_source"}
    ]
    observer = next(
        item
        for item in payload["resources"]
        if item.get("resource_type") == "observer_profile"
    )
    value = dict(observer["value"])
    value["model_binding"] = {}
    value["capture_backend"] = {}
    value["scope"] = {}
    value["observers"] = [
        {
            "observer_id": "base_meter",
            "observer_type": "rgb_region_coverage",
            "enabled": True,
            "params": {
                "target_rgb": [0, 0, 0],
                "tolerance": 0,
                "sample_region": {"x": 0, "y": 0, "width": 2, "height": 2},
            },
            "output": {
                "kind": "scalar_measurement",
                "scene_path": "measurements.base",
                "measurement_unit": "ratio",
            },
        }
    ]
    observer["value"] = value
    scene = next(
        item
        for item in list(payload.get("nodes", []) or [])
        if item.get("spec") == "orchestrator.scene_state_source"
    )
    scene_params = dict(scene.get("params", {}) or {})
    scene_params["capture_source_id"] = ""
    scene_params["observer_profile_id"] = ""
    scene["params"] = scene_params

    # Gameplay I/O adoption intentionally requires the modern explicit
    # CaptureSource + CaptureTransport + ObserverProfile resource-edge shape.
    # The historical reactive fixture uses scene params for these bindings, so
    # the OL3 focused fixture upgrades only its authoring representation instead
    # of weakening the production adoption contract.
    capture_resources = [
        dict(item)
        for item in list(capture_payload.get("resources", []) or [])
        if item.get("resource_type") in {"capture_source", "capture_transport"}
    ]
    payload.setdefault("resources", []).extend(capture_resources)
    capture_nodes = [
        dict(item)
        for item in list(capture_payload.get("nodes", []) or [])
        if item.get("spec") in {"resource.capture_source", "resource.capture_transport"}
    ]
    payload.setdefault("nodes", []).extend(capture_nodes)
    payload.setdefault("nodes", []).append(
        {
            "id": "ol3_observer_profile_resource",
            "spec": "resource.observer_profile",
            "title": "OL3 Base ObserverProfile",
            "position": {"x": 80.0, "y": 280.0},
            "params": {"resource_id": observer["id"]},
            "enabled": True,
            "note": "",
            "ui": {},
        }
    )
    payload.setdefault("edges", []).extend(
        [
            {
                **dict(item),
                "dst_node": "scene_source",
            }
            for item in list(capture_payload.get("edges", []) or [])
            if item.get("kind") == "resource"
            and item.get("dst_port") in {"capture_source", "capture_transport"}
        ]
    )
    payload["edges"].append(
        {
            "id": "r_ol3_observer_profile",
            "kind": "resource",
            "src_node": "ol3_observer_profile_resource",
            "src_port": "observer_profile",
            "dst_node": "scene_source",
            "dst_port": "observer_profile",
            "enabled": True,
            "label": "",
            "note": "",
        }
    )

    base = root / "Observation" / "base.blueprint_v2.json"
    base.parent.mkdir(parents=True, exist_ok=True)
    base.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    store.add_asset(
        KoyoriProjectAssetEntry(
            asset_id="asset.saved_blueprint.ol3_base",
            asset_kind="saved_blueprint",
            ownership=OWNERSHIP_INTERNAL,
            stable_identity=KoyoriProjectStableIdentity(
                identity_type="blueprint_project_uid",
                identity={"project_uid": "ol3-base-observation"},
            ),
            locator=KoyoriProjectAssetLocator(
                ownership=OWNERSHIP_INTERNAL,
                relative_path="Observation/base.blueprint_v2.json",
            ),
            fingerprint={"sha256": _sha(base)},
            authority="saved_blueprint_v2",
            display_name="OL3 Base Observation",
            tags=("observation",),
        ),
        expected_revision=0,
    )
    return manifest.manifest_path, base


def _projection(
    *,
    frame_id: str = "ol3-frame-30",
    authority_epoch: int = 9,
    publication_sequence: int = 30,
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
            "materialization_id": "mat-ol3",
            "coordinate_space": "window_client",
            "capture_region": [100, 200, 8, 8],
            "content_size": [8, 8],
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
        "frame_local_rect": [1, 1, 2, 2],
        "coordinate_rect": [101, 201, 2, 2],
        "normalized_rect": [],
        "geometry_identity": _identity(projection),
        "authoring_committed": False,
        "input_dispatched": False,
    }


def _rgb_frame() -> bytes:
    pixels = []
    for y in range(8):
        for x in range(8):
            pixels.extend((x * 10, y * 10, (x + y) * 8))
    return bytes(pixels)


def test_ol3_project_template_upsert_revises_one_layer_and_keeps_base_stable(
    tmp_path: Path,
) -> None:
    manifest, base = _project(tmp_path)
    before = base.read_bytes()
    base_sha = _sha(base)
    first = upsert_project_patch_template_observation_layer(
        manifest,
        base_observation_path=base,
        template_key="merchant",
        template_rgb=[[[1, 2, 3], [4, 5, 6]], [[7, 8, 9], [10, 11, 12]]],
        minimum_similarity=0.95,
        anchor_tolerance=20,
        entity_role="target",
    )
    second = upsert_project_patch_template_observation_layer(
        manifest,
        base_observation_path=base,
        template_key="merchant",
        template_rgb=[[[11, 12, 13], [14, 15, 16]], [[17, 18, 19], [20, 21, 22]]],
        minimum_similarity=0.97,
        anchor_tolerance=24,
        entity_role="target",
    )

    assert first["created"] is True
    assert first["layer_revision"] == 1
    assert first["layer_key"] == "template.merchant"
    assert second["created"] is False
    assert second["layer_revision"] == 2
    assert second["layer_asset_id"] == first["layer_asset_id"]
    assert second["layer_path"] == first["layer_path"]
    assert base.read_bytes() == before
    assert second["base_observation_sha256"] == base_sha
    assert second["base_blueprint_mutated"] is False
    assert second["base_observation_cloned"] is False
    assert second["runtime_model_admission_mutated"] is False

    stack = inspect_project_observation_layer_stack(
        manifest,
        base_observation_path=base,
    )
    compiled = compile_saved_blueprint_product(
        base,
        observation_layer_paths=stack["layer_paths"],
    )
    scene = compiled.plan.node_map()["scene_source"]
    profile = dict(scene.params["perception_profile"])
    templates = [
        item
        for item in profile["observers"]
        if item["observer_id"] == "template_merchant"
    ]
    assert len(templates) == 1
    assert templates[0]["observer_type"] == "rgb_patch_template"
    assert templates[0]["params"]["minimum_similarity"] == 0.97
    assert templates[0]["output"]["kind"] == "entity_position"
    assert templates[0]["output"]["entity_role"] == "target"
    assert templates[0]["output"]["entity_id"] == "merchant"


def test_ol3_template_layer_exposes_existing_observer_match_as_authoring_fact(
    tmp_path: Path,
) -> None:
    manifest, base = _project(tmp_path)
    template = upsert_project_patch_template_observation_layer(
        manifest,
        base_observation_path=base,
        template_key="merchant",
        template_rgb=[[[1, 2, 3], [4, 5, 6]], [[7, 8, 9], [10, 11, 12]]],
        minimum_similarity=0.95,
        anchor_tolerance=20,
        entity_role="target",
    )

    contract = inspect_semantic_observation_blueprint(
        base,
        observation_layer_paths=template["observation_layer_paths"],
    ).to_dict()
    presence_path = "observations.template_merchant.matched"
    assert presence_path in contract["declared_semantic_scene_paths"]

    present = project_semantic_predicate_preview(
        {
            "fresh": True,
            "frame_id": "template-present",
            "observations": {"template_merchant": {"matched": True}},
        },
        {"scene_path": presence_path, "operator": "truthy", "expected": None},
        role="precondition",
    )
    absent = project_semantic_predicate_preview(
        {
            "fresh": True,
            "frame_id": "template-absent",
            "observations": {"template_merchant": {"matched": False}},
        },
        {"scene_path": presence_path, "operator": "falsy", "expected": None},
        role="effect",
    )

    assert present["status"] == "SATISFIED"
    assert present["actual"] is True
    assert absent["status"] == "SATISFIED"
    assert absent["actual"] is False
    assert present["verification_authority"] is False
    assert absent["verification_authority"] is False


class _CanvasController:
    def __init__(self, manifest: Path, base: Path, projection: dict) -> None:
        self.manifest = manifest
        self.base = base
        self.projection = projection
        self.layer_calls: list[dict] = []
        self.legacy_calls: list[dict] = []

    def authoritative_visual_snapshot(self):
        return {"latest_projection": self.projection}

    def author_gameplay_patch_template_observation_layer(self, **kwargs):
        self.layer_calls.append(dict(kwargs))
        return upsert_project_patch_template_observation_layer(
            self.manifest,
            base_observation_path=self.base,
            template_key=kwargs["template_key"],
            template_rgb=kwargs["template_rgb"],
            minimum_similarity=kwargs["minimum_similarity"],
            anchor_tolerance=kwargs["anchor_tolerance"],
            search_region=kwargs.get("search_region"),
        )

    def author_gameplay_patch_template_observation_profile(self, **kwargs):
        self.legacy_calls.append(dict(kwargs))
        raise AssertionError("OL3 Project Canvas path must not call legacy Template authoring")


def test_ol3_freeze_first_canvas_template_delegates_once_to_project_layer(
    tmp_path: Path,
) -> None:
    manifest, base = _project(tmp_path)
    frozen = _projection()
    controller = _CanvasController(
        manifest,
        base,
        _projection(frame_id="ol3-frame-31", publication_sequence=31),
    )
    result = commit_frozen_region_patch_template_layer_authoring(
        controller,
        view_state="FROZEN",
        automatic_freeze=False,
        interaction=_interaction(frozen),
        frozen_visual_projection=frozen,
        frame_buffer=_rgb_frame(),
        frame_width=8,
        frame_height=8,
        frame_stride=24,
        pixel_format="RGB",
        human_confirmed=True,
        provider_id="wgc_window",
        template_key="merchant",
        minimum_similarity=0.98,
        anchor_tolerance=24,
        source_blueprint_path=str(base),
    )

    assert len(controller.layer_calls) == 1
    assert controller.legacy_calls == []
    assert result["kind"] == "patch_template_layer"
    assert result["delegated_product_mutation_count"] == 1
    assert result["project_layer_product_delegated"] is True
    assert result["raw_template_pixels_returned"] is False
    assert "template_rgb" not in result["request"]
    assert result["request"]["template_size"] == [2, 2]
    assert result["product_result"]["layer_revision"] == 1
    assert base.is_file()


def test_ol3_dynamic_target_materializes_from_base_plus_template_layer(
    tmp_path: Path,
) -> None:
    manifest, base = _project(tmp_path)
    before = base.read_bytes()
    template = upsert_project_patch_template_observation_layer(
        manifest,
        base_observation_path=base,
        template_key="merchant",
        template_rgb=[[[1, 2, 3], [4, 5, 6]], [[7, 8, 9], [10, 11, 12]]],
        entity_role="target",
    )
    service = GameplayIOProfileService(
        project_root=tmp_path / "generated",
        node_registry=default_registry(),
        template_root=ROOT,
    )
    result = service.author_dynamic_scene_entity_target(
        source_blueprint_path=base,
        entity_id="merchant",
        entity_role="target",
        source_observer_ids=["template_merchant"],
        observation_layer_paths=template["observation_layer_paths"],
    )

    assert result["ok"] is True
    assert result["matching_observer_ids"] == ["template_merchant"]
    assert result["observation_layer_composition"]["active"] is True
    assert result["observation_layer_composition"]["layer_count"] == 1
    assert result["base_blueprint_mutated"] is False
    assert result["runtime_model_admission_mutated"] is False
    assert result["static_bbox_authored"] is False
    assert result["static_point_authored"] is False
    assert result["input_node_added"] is False
    assert base.read_bytes() == before

    authored = load_blueprint_v2(result["blueprint_path"])
    authored_meta = dict(authored.meta or {})
    assert authored_meta["gameplay_dynamic_target_composed_observation"] is True
    assert (
        authored_meta["gameplay_dynamic_target_observation_layers"][0]["layer_id"]
        == "observation_layer:template.merchant"
    )
    assert any(
        node.spec == "target.from_structured_geometry"
        for node in authored.nodes
    )


def test_ol3_project_canvas_and_dynamic_target_keep_legacy_only_as_compatibility() -> None:
    workbench = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")
    assert "commit_frozen_region_patch_template_layer_authoring" in workbench
    assert "保存模板图层并应用" in workbench

    template_start = workbench.index("def author_template_from_frozen_region")
    template_end = workbench.index(
        "def author_dynamic_target_from_frozen_detection", template_start
    )
    template_section = workbench[template_start:template_end]
    assert "if koyori_project_manifest_path is not None:" in template_section
    assert "commit_frozen_region_patch_template_layer_authoring(" in template_section
    assert "commit_frozen_region_patch_template_authoring(" in template_section

    complete_start = workbench.index("def _complete_canvas_template_layer_authoring")
    complete_end = workbench.index("def _report_canvas_authoring_error", complete_start)
    completion = workbench[complete_start:complete_end]
    assert "observation_layer_paths=layer_paths" in completion
    assert "adopt_observation_blueprint(" not in completion
    assert "submit_runtime_model_admission(" not in completion
    assert "observation_path.setText(base_path)" in completion

    shell = (
        ROOT / "automation_studio" / "koyori_desktop_shell_controller.py"
    ).read_text(encoding="utf-8")
    dynamic_start = shell.index("def author_gameplay_dynamic_scene_entity_target")
    dynamic_end = shell.index("def add_gameplay_detection_hard_sample", dynamic_start)
    dynamic_section = shell[dynamic_start:dynamic_end]
    assert "inspect_project_observation_layer_stack(" in dynamic_section
    assert 'payload["observation_layer_paths"]' in dynamic_section

    profile = (
        ROOT / "automation_studio" / "gameplay_io_profiles.py"
    ).read_text(encoding="utf-8")
    target_start = profile.index("def author_dynamic_scene_entity_target")
    target_end = profile.index("def inspect_observation_blueprint", target_start)
    target_section = profile[target_start:target_end]
    assert "compose_observation_authoring_layers(" in target_section
    assert "gameplay_dynamic_target_composed_observation" in target_section
    assert "save_blueprint_v2(authored, out)" in target_section
    assert "submit_runtime_model_admission" not in target_section
