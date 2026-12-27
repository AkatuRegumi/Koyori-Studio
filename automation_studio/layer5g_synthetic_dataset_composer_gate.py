from __future__ import annotations

"""Layer 5G zero-to-synthetic deterministic product gate."""

import argparse
import io
import json
from pathlib import Path
import shutil

from PIL import Image, ImageDraw

from .asset_dataset_importer import AssetImportProfile, TrainingAssetLibraryStore, AssetDatasetImporterError
from .synthetic_dataset_composer import (
    SyntheticCompositionProfile,
    SyntheticDatasetComposer,
    SyntheticDatasetComposerError,
    synthetic_composer_authority_facts,
)
from .training_dataset_project import AnnotationProjectStore

REPORT_SCHEMA = "layer5g_synthetic_dataset_composer_gate_report_v0_1"
REPORT_CONTRACT = (
    "zero_to_synthetic_annotation_project_background_import_asset_extraction_deterministic_composition_"
    "exact_truth_yolo_export_relocatable_fail_closed_data_only_v0_1"
)


def _png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=False)
    return buffer.getvalue()


def _make_fixtures(root: Path) -> tuple[Path, bytes, bytes]:
    fixture_root = root / "fixtures"
    fixture_root.mkdir(parents=True, exist_ok=True)

    sprite_path = fixture_root / "target_sprite.png"
    sprite = Image.new("RGBA", (72, 56), (0, 0, 0, 0))
    draw = ImageDraw.Draw(sprite)
    draw.rounded_rectangle((8, 6, 63, 49), radius=7, fill=(240, 60, 80, 255))
    draw.rectangle((24, 0, 47, 55), fill=(70, 220, 120, 255))
    sprite.save(sprite_path)

    backgrounds: list[bytes] = []
    for index, base in enumerate(((24, 42, 68), (70, 38, 30))):
        image = Image.new("RGB", (480, 270), base)
        bg_draw = ImageDraw.Draw(image)
        for x in range(0, 480, 48):
            bg_draw.line((x, 0, x, 269), fill=(base[0] + 12, base[1] + 12, base[2] + 12), width=1)
        bg_draw.text((12, 12), f"background-{index}", fill=(230, 230, 230))
        backgrounds.append(_png_bytes(image))
    return sprite_path, backgrounds[0], backgrounds[1]


def run_gate(root: Path) -> dict[str, object]:
    root = root.resolve(strict=False)
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    checks: dict[str, bool] = {}
    details: dict[str, object] = {}

    project_root = root / "project"
    annotation_store = AnnotationProjectStore(project_root)
    project = annotation_store.create(
        project_id="layer5g.zero_to_synthetic",
        display_name="Layer 5G Zero-to-Synthetic Demo",
        classes=["target"],
    )
    checks["annotation_project_created_from_zero"] = project.revision == 0

    sprite_path, bg_a, bg_b = _make_fixtures(root)
    imported_a = annotation_store.import_detached_frame(
        bg_a,
        suffix=".png",
        source_kind="synthetic_background_fixture",
        source_name="background_a.png",
        expected_revision=0,
    )
    imported_b = annotation_store.import_detached_frame(
        bg_b,
        suffix=".png",
        source_kind="synthetic_background_fixture",
        source_name="background_b.png",
        expected_revision=imported_a.project.revision,
    )
    checks["background_frames_imported"] = imported_a.imported and imported_b.imported
    background_ids = (imported_a.frame.frame_id, imported_b.frame.frame_id)
    # The known target-free fixture backgrounds above contain only a grid and text.
    background_review = annotation_store.review_target_free_backgrounds(
        {item.frame.frame_id: item.frame.content_sha256 for item in (imported_a, imported_b)},
        ["target"], inspected=True, expected_revision=imported_b.project.revision,
        expected_project_hash=imported_b.project.project_hash,
    )

    asset_store = TrainingAssetLibraryStore(project_root)
    asset_result = asset_store.import_asset(
        sprite_path,
        profile=AssetImportProfile(mode="alpha", alpha_threshold=1),
        expected_revision=0,
    )
    asset = asset_result.imported_assets[0]
    checks["asset_library_imported_from_zero"] = len(asset_result.library.assets) == 1
    checks["asset_library_does_not_mutate_annotation_truth"] = annotation_store.load().revision == background_review.revision

    composer = SyntheticDatasetComposer(project_root)
    profile = SyntheticCompositionProfile(
        sample_count=12,
        seed=20260810,
        min_objects_per_frame=1,
        max_objects_per_frame=2,
        min_scale=0.75,
        max_scale=1.35,
        horizontal_flip_probability=0.5,
        max_pairwise_iou=0.15,
    )
    base_revision = annotation_store.load().revision
    result = composer.compose(
        background_frame_ids=background_ids,
        asset_class_map={asset.asset_id: 0},
        profile=profile,
        expected_project_revision=base_revision,
    )
    after = annotation_store.load()
    synthetic_frames = [item for item in after.frames if item.source_kind == "synthetic_composite"]
    synthetic_annotations = [item for item in after.annotations if item.source == "asset_synthetic"]
    checks["synthetic_samples_generated"] = len(synthetic_frames) == profile.sample_count
    checks["synthetic_truth_generated"] = len(synthetic_annotations) >= profile.sample_count
    checks["synthetic_batch_single_revision_commit"] = after.revision == base_revision + 1
    checks["background_frames_preserved"] = all(any(frame.frame_id == bg for frame in after.frames) for bg in background_ids)
    checks["background_frames_not_annotated"] = all(
        not any(annotation.frame_id == bg for annotation in after.annotations) for bg in background_ids
    )
    checks["exact_truth_provenance_present"] = all(
        annotation.extras.get("synthetic_recipe_id") == result.recipe_id
        and annotation.extras.get("asset_id") == asset.asset_id
        for annotation in synthetic_annotations
    )
    checks["composition_recipe_persisted_on_frames"] = all(
        isinstance(frame.extras.get("synthetic_recipe"), dict)
        and frame.extras["synthetic_recipe"].get("recipe_id") == result.recipe_id
        for frame in synthetic_frames
    )

    rerun = composer.compose(
        background_frame_ids=background_ids,
        asset_class_map={asset.asset_id: 0},
        profile=profile,
        expected_project_revision=after.revision,
    )
    checks["deterministic_rerun_is_idempotent"] = (
        rerun.recipe_id == result.recipe_id
        and rerun.commit.committed is False
        and rerun.project.revision == after.revision
        and set(rerun.generated_frame_ids) == set(result.generated_frame_ids)
    )

    export_dir = root / "yolo_dataset"
    receipt = annotation_store.export_yolo_detect(export_dir)
    checks["yolo_export_completed"] = receipt.ok and receipt.annotation_count >= profile.sample_count
    label_files = list((export_dir / "labels").rglob("*.txt"))
    checks["synthetic_yolo_labels_present"] = any(path.read_text(encoding="utf-8").strip() for path in label_files)

    stale_failed = False
    try:
        composer.compose(
            background_frame_ids=background_ids,
            asset_class_map={asset.asset_id: 0},
            profile=SyntheticCompositionProfile(sample_count=1, seed=9),
            expected_project_revision=base_revision,
        )
    except SyntheticDatasetComposerError as exc:
        stale_failed = exc.code == "SYNTHETIC_PROJECT_REVISION_CONFLICT"
    checks["stale_project_revision_fails_closed"] = stale_failed

    relocated = root / "relocated_project"
    shutil.copytree(project_root, relocated)
    relocated_project = AnnotationProjectStore(relocated).load()
    relocated_library = TrainingAssetLibraryStore(relocated).load()
    checks["combined_project_relocates"] = (
        relocated_project.project_hash == after.project_hash
        and relocated_library.library_hash == asset_result.library.library_hash
        and len([item for item in relocated_project.frames if item.source_kind == "synthetic_composite"]) == profile.sample_count
    )

    corrupted_asset = relocated / relocated_library.assets[0].sprite_relative_path
    corrupted_asset.write_bytes(b"corrupt")
    asset_corruption_failed = False
    try:
        TrainingAssetLibraryStore(relocated).load()
    except AssetDatasetImporterError as exc:
        asset_corruption_failed = exc.code == "ASSET_FILE_HASH_MISMATCH"
    checks["asset_corruption_fails_closed"] = asset_corruption_failed

    authority = synthetic_composer_authority_facts()
    checks["data_only"] = authority["data_only"] is True
    checks["explicit_background_frame_selection_supported"] = (
        authority["explicit_background_frame_selection_supported"] is True
    )
    checks["annotation_free_backgrounds_required_by_default"] = (
        authority["annotation_free_backgrounds_required_by_default"] is True
    )
    checks["unlabeled_target_background_poisoning_guard"] = (
        authority["unlabeled_target_background_poisoning_guard"] is True
    )
    checks["explicit_recipe_batch_removal"] = authority["explicit_recipe_batch_removal"] is True
    checks["recipe_batch_removal_preserves_reference_safety"] = (
        authority["recipe_batch_removal_preserves_reference_safety"] is True
    )
    checks["no_runner_authority"] = authority["runner_authority"] is False
    checks["no_runtime_plan_authority"] = authority["runtime_plan_authority"] is False
    checks["no_input_authority"] = authority["input_authority"] is False
    checks["no_capture_session_authority"] = authority["capture_session_authority"] is False
    checks["no_model_inference_authority"] = authority["model_inference_authority"] is False
    checks["no_model_promotion_authority"] = authority["model_promotion_authority"] is False

    details.update(
        {
            "project_root": str(project_root),
            "asset_library": str(project_root / "asset_library" / "asset_library.json"),
            "recipe_id": result.recipe_id,
            "profile_hash": result.profile_hash,
            "background_frame_ids": list(background_ids),
            "asset_id": asset.asset_id,
            "synthetic_frame_count": len(synthetic_frames),
            "synthetic_annotation_count": len(synthetic_annotations),
            "project_revision": after.revision,
            "project_hash": after.project_hash,
            "yolo_export": receipt.to_dict(),
            "authority": authority,
        }
    )
    ok = all(checks.values())
    return {"schema": REPORT_SCHEMA, "contract": REPORT_CONTRACT, "ok": ok, "checks": checks, "details": details}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Automation Studio Layer 5G Synthetic Dataset Composer Gate")
    parser.add_argument("--root", default="runs/latest/layer5g_synthetic_dataset_composer")
    parser.add_argument("--json", default="")
    args = parser.parse_args(argv)
    report = run_gate(Path(args.root))
    print("Automation Studio / Koyori Layer 5G Synthetic Dataset Composer Gate")
    print("=" * 72)
    print(f"Contract: {report['contract']}")
    print(f"OK: {report['ok']}")
    print("\nChecks:")
    for name, passed in report["checks"].items():
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    output = Path(args.json).resolve(strict=False) if args.json else Path(args.root).resolve(strict=False) / "layer5g_synthetic_dataset_composer_gate.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"\nJSON: {output}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
