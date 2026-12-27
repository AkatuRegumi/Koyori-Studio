from __future__ import annotations

"""Layer 5F gate: local assets -> mask/bbox/sprite library, data-only."""

import argparse
import json
from pathlib import Path
import shutil
from typing import Any

from PIL import Image, ImageDraw

from .asset_dataset_importer import (
    AssetDatasetImporterError,
    AssetImportProfile,
    TrainingAssetLibraryStore,
    asset_importer_authority_facts,
)
from .training_dataset_project import AnnotationProjectStore, SplitConfig

REPORT_SCHEMA = "layer5f_asset_importer_gate_v0_1"
REPORT_CONTRACT = (
    "local_asset_alpha_chroma_key_sprite_sheet_mask_bbox_relocatable_hash_pinned_"
    "data_only_no_runner_no_runtimeplan_no_input_no_capture_no_model_promotion_v0_1"
)


def _write_fixtures(root: Path) -> dict[str, Path]:
    fixtures = root / "fixtures"
    fixtures.mkdir(parents=True, exist_ok=True)

    alpha = Image.new("RGBA", (96, 72), (0, 0, 0, 0))
    draw = ImageDraw.Draw(alpha)
    draw.rectangle((20, 15, 69, 54), fill=(220, 60, 80, 255))
    draw.rectangle((30, 25, 59, 44), fill=(80, 210, 120, 255))
    alpha_path = fixtures / "alpha_sprite.png"
    alpha.save(alpha_path)

    chroma = Image.new("RGB", (90, 70), (0, 0, 0))
    draw = ImageDraw.Draw(chroma)
    draw.rectangle((12, 18, 65, 52), fill=(240, 180, 40))
    draw.rectangle((20, 24, 57, 45), fill=(30, 90, 220))
    chroma_path = fixtures / "black_bg.bmp"
    chroma.save(chroma_path)

    sheet = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    draw = ImageDraw.Draw(sheet)
    draw.rectangle((8, 10, 45, 46), fill=(255, 100, 70, 255))
    draw.ellipse((70, 8, 112, 50), fill=(70, 230, 120, 255))
    draw.polygon([(15, 88), (45, 68), (54, 114)], fill=(80, 120, 255, 255))
    # r2c2 intentionally empty so skip_empty has a deterministic assertion.
    sheet_path = fixtures / "sheet.png"
    sheet.save(sheet_path)
    return {"alpha": alpha_path, "chroma": chroma_path, "sheet": sheet_path}


def run_gate(root: Path) -> dict[str, Any]:
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)

    project_root = root / "asset_project"
    annotation_store = AnnotationProjectStore(project_root)
    project = annotation_store.create(
        project_id="layer5f.demo",
        display_name="Layer 5F Asset Importer Demo",
        classes=["target", "danger"],
        split=SplitConfig(seed="layer5f-fixed", train=0.8, val=0.1, test=0.1),
    )
    annotation_before = annotation_store.load()
    fixtures = _write_fixtures(root)
    store = TrainingAssetLibraryStore(project_root)

    alpha_profile = AssetImportProfile(mode="alpha", alpha_threshold=1, min_component_area=4)
    alpha_result = store.import_asset(fixtures["alpha"], profile=alpha_profile, expected_revision=0)
    alpha_asset = alpha_result.imported_assets[0]

    chroma_profile = AssetImportProfile(
        mode="chroma_key",
        key_color_rgb=(0, 0, 0),
        color_tolerance=8,
        min_component_area=4,
    )
    chroma_result = store.import_asset(
        fixtures["chroma"], profile=chroma_profile, expected_revision=alpha_result.library.revision
    )
    chroma_asset = chroma_result.imported_assets[0]

    sheet_result = store.import_sprite_sheet(
        fixtures["sheet"],
        rows=2,
        columns=2,
        profile=alpha_profile,
        skip_empty=True,
        expected_revision=chroma_result.library.revision,
    )

    checks: dict[str, bool] = {}
    details: dict[str, Any] = {}

    library = store.load()
    checks["alpha_asset_imported"] = alpha_asset.extraction_profile.mode == "alpha"
    checks["alpha_bbox_auto_extracted"] = (
        int(alpha_asset.source_region.x) == 20
        and int(alpha_asset.source_region.y) == 15
        and int(alpha_asset.source_region.width) == 50
        and int(alpha_asset.source_region.height) == 40
    )
    checks["chroma_key_asset_imported"] = chroma_asset.extraction_profile.mode == "chroma_key"
    checks["chroma_bbox_auto_extracted"] = (
        int(chroma_asset.source_region.x) == 12
        and int(chroma_asset.source_region.y) == 18
        and int(chroma_asset.source_region.width) == 54
        and int(chroma_asset.source_region.height) == 35
    )
    checks["sprite_sheet_simple_split"] = len(sheet_result.imported_assets) == 3
    checks["empty_sprite_cell_skipped"] = all("#r2c2" not in item.source_name for item in sheet_result.imported_assets)
    checks["mask_and_sprite_files_persisted"] = all(
        (project_root / item.sprite_relative_path).is_file() and (project_root / item.mask_relative_path).is_file()
        for item in library.assets
    )
    checks["asset_library_hash_present"] = library.library_hash.startswith("sha256:")
    checks["source_absolute_paths_not_persisted"] = str(fixtures["alpha"].parent.resolve()) not in (project_root / "asset_library" / "asset_library.json").read_text(encoding="utf-8")
    checks["asset_import_does_not_mutate_annotation_truth"] = (
        annotation_store.load().revision == annotation_before.revision
        and not annotation_store.load().frames
        and not annotation_store.load().annotations
    )

    duplicate = store.import_asset(fixtures["alpha"], profile=alpha_profile, expected_revision=library.revision)
    checks["content_and_profile_deduplicate"] = (
        not duplicate.imported_assets
        and duplicate.deduplicated_asset_ids == (alpha_asset.asset_id,)
        and duplicate.library.revision == library.revision
    )

    relocated = root / "relocated_project"
    shutil.copytree(project_root, relocated)
    relocated_library = TrainingAssetLibraryStore(relocated).load()
    checks["relocated_asset_library_reopens"] = (
        relocated_library.library_hash == library.library_hash
        and len(relocated_library.assets) == len(library.assets)
    )

    stale_failed = False
    try:
        store.import_asset(fixtures["chroma"], profile=chroma_profile, expected_revision=0)
    except AssetDatasetImporterError as exc:
        stale_failed = exc.code == "ASSET_LIBRARY_REVISION_CONFLICT"
    checks["stale_revision_fails_closed"] = stale_failed

    corrupt_target = relocated / relocated_library.assets[0].mask_relative_path
    corrupt_target.write_bytes(b"corrupt")
    corruption_failed = False
    try:
        TrainingAssetLibraryStore(relocated).load()
    except AssetDatasetImporterError as exc:
        corruption_failed = exc.code == "ASSET_FILE_HASH_MISMATCH"
    checks["asset_file_corruption_fails_closed"] = corruption_failed

    no_alpha_path = fixtures["chroma"]
    alpha_required_failed = False
    try:
        store.import_asset(no_alpha_path, profile=alpha_profile, expected_revision=library.revision)
    except AssetDatasetImporterError as exc:
        alpha_required_failed = exc.code == "ASSET_ALPHA_CHANNEL_REQUIRED"
    checks["alpha_mode_without_alpha_fails_closed"] = alpha_required_failed

    authority = asset_importer_authority_facts()
    checks["user_selected_local_files_only"] = authority["user_selected_local_files_only"] is True
    checks["folder_batch_import_available"] = authority["folder_batch_import"] is True
    checks["folder_batch_single_library_revision"] = authority["folder_batch_single_library_revision"] is True
    checks["explicit_unreferenced_asset_removal"] = authority["explicit_unreferenced_asset_removal"] is True
    checks["referenced_asset_removal_fails_closed"] = authority["referenced_asset_removal_fails_closed"] is True
    checks["no_archive_unpacking"] = authority["archive_unpacking"] is False
    checks["no_encrypted_asset_unpacking"] = authority["encrypted_asset_unpacking"] is False
    checks["no_drm_bypass"] = authority["drm_bypass"] is False
    checks["no_runner_authority"] = authority["runner_authority"] is False
    checks["no_runtime_plan_authority"] = authority["runtime_plan_authority"] is False
    checks["no_input_authority"] = authority["input_authority"] is False
    checks["no_capture_session_authority"] = authority["capture_session_authority"] is False
    checks["no_model_inference_authority"] = authority["model_inference_authority"] is False
    checks["no_model_promotion_authority"] = authority["model_promotion_authority"] is False

    details.update(
        {
            "project_root": str(project_root),
            "asset_library_path": str(project_root / "asset_library" / "asset_library.json"),
            "asset_count": len(library.assets),
            "library_revision": library.revision,
            "library_hash": library.library_hash,
            "alpha_asset_id": alpha_asset.asset_id,
            "chroma_asset_id": chroma_asset.asset_id,
            "sprite_sheet_asset_ids": [item.asset_id for item in sheet_result.imported_assets],
            "authority": authority,
        }
    )
    ok = all(checks.values())
    return {"schema": REPORT_SCHEMA, "contract": REPORT_CONTRACT, "ok": ok, "checks": checks, "details": details}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Automation Studio Layer 5F Asset Importer Gate")
    parser.add_argument("--root", default="runs/latest/layer5f_asset_importer")
    parser.add_argument("--json", default="")
    args = parser.parse_args(argv)
    report = run_gate(Path(args.root).resolve(strict=False))
    print("Automation Studio / Koyori Layer 5F Asset Importer Gate")
    print("=" * 62)
    print(f"Contract: {report['contract']}")
    print(f"OK: {report['ok']}")
    print("\nChecks:")
    for name, passed in report["checks"].items():
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    output = Path(args.json).resolve(strict=False) if args.json else Path(args.root).resolve(strict=False) / "layer5f_asset_importer_gate.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"\nJSON: {output}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
