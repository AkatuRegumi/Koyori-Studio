from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw
import pytest

from automation_studio.asset_dataset_importer import (
    AssetDatasetImporterError,
    AssetImportProfile,
    TrainingAssetLibraryStore,
    asset_importer_authority_facts,
)
from automation_studio.layer5f_asset_importer_gate import run_gate
from automation_studio.training_dataset_project import AnnotationProjectStore


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    AnnotationProjectStore(root).create(project_id="asset.test", display_name="Asset Test", classes=["target"])
    return root


def test_alpha_asset_import_extracts_bbox_and_is_relocatable(tmp_path: Path) -> None:
    root = _project(tmp_path)
    source = tmp_path / "sprite.png"
    image = Image.new("RGBA", (64, 48), (0, 0, 0, 0))
    ImageDraw.Draw(image).rectangle((10, 8, 29, 27), fill=(255, 0, 0, 255))
    image.save(source)

    store = TrainingAssetLibraryStore(root)
    result = store.import_asset(source, profile=AssetImportProfile(mode="alpha"), expected_revision=0)
    asset = result.imported_assets[0]
    assert asset.source_region.x == 10
    assert asset.source_region.y == 8
    assert asset.source_region.width == 20
    assert asset.source_region.height == 20
    assert (root / asset.sprite_relative_path).is_file()
    assert (root / asset.mask_relative_path).is_file()
    assert str(tmp_path.resolve()) not in (root / "asset_library" / "asset_library.json").read_text(encoding="utf-8")


@pytest.mark.parametrize(("erode_px", "dilate_px", "label_bounds"), [
    (1, 0, (2, 2, 5, 5)),
    (0, 2, (0, 0, 7, 7)),
])
def test_alpha_threshold_and_morphology_only_change_annotation_mask(
    tmp_path: Path, erode_px: int, dilate_px: int, label_bounds: tuple[int, ...],
) -> None:
    root = _project(tmp_path)
    source = tmp_path / "translucent.png"
    image = Image.new("RGBA", (7, 7), (20, 140, 230, 32))
    ImageDraw.Draw(image).rectangle((1, 1, 5, 5), fill=(80, 175, 240, 160))
    image.putpixel((0, 0), (255, 10, 20, 0))
    image.save(source)
    store = TrainingAssetLibraryStore(root)
    profile = AssetImportProfile(alpha_threshold=100, erode_px=erode_px, dilate_px=dilate_px, blend_mode="screen")
    asset = store.import_asset(source, profile=profile).imported_assets[0]

    with Image.open(root / asset.sprite_relative_path) as sprite, Image.open(root / asset.mask_relative_path) as mask:
        assert sprite.tobytes() == image.tobytes()
        assert set(mask.getdata()) <= {0, 255}
        assert mask.getbbox() == label_bounds
    assert store.load().assets[0].extraction_profile.blend_mode == "screen"
    assert store.import_asset(source, profile=profile).deduplicated_asset_ids == (asset.asset_id,)


def test_chroma_key_is_explicit_and_alpha_mode_fails_without_alpha(tmp_path: Path) -> None:
    root = _project(tmp_path)
    source = tmp_path / "black.bmp"
    image = Image.new("RGB", (50, 40), (0, 0, 0))
    ImageDraw.Draw(image).rectangle((5, 6, 24, 25), fill=(0, 200, 100))
    image.save(source)
    store = TrainingAssetLibraryStore(root)

    with pytest.raises(AssetDatasetImporterError) as error:
        store.import_asset(source, profile=AssetImportProfile(mode="alpha"), expected_revision=0)
    assert error.value.code == "ASSET_ALPHA_CHANNEL_REQUIRED"

    result = store.import_asset(
        source,
        profile=AssetImportProfile(mode="chroma_key", key_color_rgb=(0, 0, 0), color_tolerance=5),
        expected_revision=0,
    )
    assert result.imported_assets[0].source_region.width == 20


def test_folder_of_independent_frames_imports_atomically_and_recursively(tmp_path: Path) -> None:
    root = _project(tmp_path)
    source_root = tmp_path / "monster_frames"
    nested = source_root / "walk"
    nested.mkdir(parents=True)

    frame_a = Image.new("RGBA", (40, 32), (0, 0, 0, 0))
    ImageDraw.Draw(frame_a).rectangle((5, 6, 24, 25), fill=(255, 0, 0, 255))
    frame_a.save(source_root / "idle.png")

    frame_b = Image.new("RGBA", (48, 36), (0, 0, 0, 0))
    ImageDraw.Draw(frame_b).ellipse((8, 4, 39, 31), fill=(0, 255, 0, 255))
    frame_b.save(nested / "walk_01.png")

    Image.new("RGBA", (24, 24), (0, 0, 0, 0)).save(nested / "empty.png")
    (source_root / "readme.txt").write_text("ignored", encoding="utf-8")

    store = TrainingAssetLibraryStore(root)
    result = store.import_asset_folder(
        source_root,
        profile=AssetImportProfile(mode="alpha"),
        recursive=True,
        skip_empty=True,
        expected_revision=0,
    )

    assert result.candidate_count == 3
    assert len(result.imported_assets) == 2
    assert result.skipped_sources == ("walk/empty.png",)
    assert result.library.revision == 1
    assert {item.source_name for item in result.imported_assets} == {
        "idle.png",
        "walk/walk_01.png",
    }
    library_text = (root / "asset_library" / "asset_library.json").read_text(
        encoding="utf-8"
    )
    assert str(source_root.resolve()) not in library_text

    repeated = store.import_asset_folder(
        source_root,
        profile=AssetImportProfile(mode="alpha"),
        recursive=True,
        skip_empty=True,
        expected_revision=result.library.revision,
    )
    assert repeated.library.revision == result.library.revision
    assert len(repeated.imported_assets) == 0
    assert len(repeated.deduplicated_asset_ids) == 2
    assert repeated.skipped_sources == ("walk/empty.png",)


def test_unreferenced_asset_removal_is_single_revision_and_deletes_sidecars(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    source_a = tmp_path / "bad_background.png"
    source_b = tmp_path / "target.png"
    Image.new("RGBA", (30, 30), (255, 0, 0, 255)).save(source_a)
    Image.new("RGBA", (20, 20), (0, 255, 0, 255)).save(source_b)

    store = TrainingAssetLibraryStore(root)
    first = store.import_asset(
        source_a,
        profile=AssetImportProfile(mode="alpha"),
        expected_revision=0,
    )
    second = store.import_asset(
        source_b,
        profile=AssetImportProfile(mode="alpha"),
        expected_revision=first.library.revision,
    )
    bad = first.imported_assets[0]
    keep = second.imported_assets[0]
    bad_sprite = root / bad.sprite_relative_path
    bad_mask = root / bad.mask_relative_path
    assert bad_sprite.is_file() and bad_mask.is_file()

    removed = store.remove_assets(
        [bad.asset_id],
        expected_revision=second.library.revision,
    )

    assert removed.library.revision == second.library.revision + 1
    assert [item.asset_id for item in removed.removed_assets] == [bad.asset_id]
    assert removed.orphaned_files == ()
    assert not bad_sprite.exists()
    assert not bad_mask.exists()
    assert [item.asset_id for item in removed.library.assets] == [keep.asset_id]


def test_asset_removal_fails_closed_when_synthetic_provenance_references_asset(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    source = tmp_path / "target.png"
    Image.new("RGBA", (20, 20), (255, 0, 0, 255)).save(source)
    store = TrainingAssetLibraryStore(root)
    imported = store.import_asset(
        source,
        profile=AssetImportProfile(mode="alpha"),
        expected_revision=0,
    )
    asset = imported.imported_assets[0]

    annotation_store = AnnotationProjectStore(root)
    frame_image = Image.new("RGB", (100, 80), (20, 20, 20))
    from io import BytesIO
    payload = BytesIO()
    frame_image.save(payload, format="PNG")
    frame = annotation_store.import_detached_frame(
        payload.getvalue(),
        suffix=".png",
        source_kind="synthetic_composite",
        source_name="synthetic.png",
        expected_revision=annotation_store.load().revision,
    )
    annotation_store.add_annotation(
        frame_id=frame.frame.frame_id,
        class_id=0,
        bbox={"x": 10, "y": 10, "width": 20, "height": 30},
        source="asset_synthetic",
        review_status="confirmed",
        extras={"asset_id": asset.asset_id},
        expected_revision=annotation_store.load().revision,
    )

    with pytest.raises(AssetDatasetImporterError) as error:
        store.remove_assets(
            [asset.asset_id],
            expected_revision=imported.library.revision,
        )
    assert error.value.code == "ASSET_REMOVE_REFERENCED_BY_ANNOTATION_PROJECT"
    assert (root / asset.sprite_relative_path).is_file()
    assert (root / asset.mask_relative_path).is_file()


def test_sprite_sheet_split_skips_empty_cells_and_is_single_revision(tmp_path: Path) -> None:
    root = _project(tmp_path)
    source = tmp_path / "sheet.png"
    image = Image.new("RGBA", (80, 80), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((2, 2, 20, 20), fill=(255, 0, 0, 255))
    draw.rectangle((42, 2, 60, 20), fill=(0, 255, 0, 255))
    image.save(source)
    store = TrainingAssetLibraryStore(root)
    result = store.import_sprite_sheet(
        source,
        rows=2,
        columns=2,
        profile=AssetImportProfile(mode="alpha"),
        expected_revision=0,
    )
    assert len(result.imported_assets) == 2
    assert result.library.revision == 1


def test_asset_import_is_sidecar_only_and_authority_is_data_only(tmp_path: Path) -> None:
    root = _project(tmp_path)
    source = tmp_path / "sprite.png"
    Image.new("RGBA", (20, 20), (255, 0, 0, 255)).save(source)
    annotation_store = AnnotationProjectStore(root)
    before = annotation_store.load()
    TrainingAssetLibraryStore(root).import_asset(source, profile=AssetImportProfile(mode="alpha"), expected_revision=0)
    after = annotation_store.load()
    assert after.revision == before.revision
    assert not after.frames and not after.annotations
    facts = asset_importer_authority_facts()
    assert facts["data_only"] is True
    assert facts["folder_batch_import"] is True
    assert facts["folder_batch_single_library_revision"] is True
    assert facts["explicit_unreferenced_asset_removal"] is True
    assert facts["referenced_asset_removal_fails_closed"] is True
    assert facts["archive_unpacking"] is False
    assert facts["runner_authority"] is False
    assert facts["input_authority"] is False
    assert facts["capture_session_authority"] is False
    assert facts["model_promotion_authority"] is False


def test_asset_library_revision_and_corruption_fail_closed(tmp_path: Path) -> None:
    root = _project(tmp_path)
    source = tmp_path / "sprite.png"
    Image.new("RGBA", (20, 20), (255, 0, 0, 255)).save(source)
    store = TrainingAssetLibraryStore(root)
    result = store.import_asset(source, profile=AssetImportProfile(mode="alpha"), expected_revision=0)
    with pytest.raises(AssetDatasetImporterError) as error:
        store.import_asset(source, profile=AssetImportProfile(mode="alpha"), expected_revision=0)
    assert error.value.code == "ASSET_LIBRARY_REVISION_CONFLICT"

    asset = result.imported_assets[0]
    (root / asset.sprite_relative_path).write_bytes(b"bad")
    with pytest.raises(AssetDatasetImporterError) as error:
        store.load()
    assert error.value.code == "ASSET_FILE_HASH_MISMATCH"


def test_layer5f_product_gate(tmp_path: Path) -> None:
    report = run_gate(tmp_path / "gate")
    assert report["ok"] is True
    assert all(report["checks"].values())
