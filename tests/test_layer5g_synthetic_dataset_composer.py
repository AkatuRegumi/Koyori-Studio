from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw
import pytest

from automation_studio.asset_dataset_importer import AssetImportProfile, TrainingAssetLibraryStore
from automation_studio.layer5g_synthetic_dataset_composer_gate import run_gate
from automation_studio.synthetic_dataset_composer import (
    SyntheticCompositionProfile,
    SyntheticDatasetComposer,
    SyntheticDatasetComposerError,
    synthetic_composer_authority_facts,
)
from automation_studio.training_dataset_project import (
    AnnotationProjectStore, BoundingBox, SplitConfig, TrainingDatasetProjectError,
)
from automation_studio.training_runner import TrainingDatasetSnapshotBuilder


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _project(tmp_path: Path) -> tuple[Path, str, str]:
    root = tmp_path / "project"
    store = AnnotationProjectStore(root)
    store.create(project_id="synthetic.test", display_name="Synthetic Test", classes=["target"])
    for index, color in enumerate(((30, 40, 60), (70, 30, 30))):
        background = Image.new("RGB", (320, 180), color)
        result = store.import_detached_frame(
            _png(background),
            suffix=".png",
            source_kind="fixture_background",
            source_name=f"bg{index}.png",
            expected_revision=store.load().revision,
        )
        if index == 0:
            first = result.frame.frame_id
        else:
            second = result.frame.frame_id
    store.review_target_free_backgrounds(
        {frame.frame_id: frame.content_sha256 for frame in result.project.frames}, ["target"],
        inspected=True, expected_revision=result.project.revision,
        expected_project_hash=result.project.project_hash,
    )
    source = tmp_path / "sprite.png"
    sprite = Image.new("RGBA", (50, 40), (0, 0, 0, 0))
    ImageDraw.Draw(sprite).rectangle((5, 4, 44, 35), fill=(255, 0, 0, 255))
    sprite.save(source)
    TrainingAssetLibraryStore(root).import_asset(source, profile=AssetImportProfile(mode="alpha"), expected_revision=0)
    return root, first, second


def test_synthetic_composer_is_deterministic_atomic_and_idempotent(tmp_path: Path) -> None:
    root, first, second = _project(tmp_path)
    store = AnnotationProjectStore(root)
    asset = TrainingAssetLibraryStore(root).load().assets[0]
    composer = SyntheticDatasetComposer(root)
    profile = SyntheticCompositionProfile(sample_count=6, seed=11, min_objects_per_frame=1, max_objects_per_frame=1)
    before = store.load()
    result = composer.compose(
        background_frame_ids=[first, second],
        asset_class_map={asset.asset_id: 0},
        profile=profile,
        expected_project_revision=before.revision,
    )
    assert result.commit.committed is True
    assert result.project.revision == before.revision + 1
    synthetic_frames = [item for item in result.project.frames if item.source_kind == "synthetic_composite"]
    assert len(synthetic_frames) == 6
    assert len([item for item in result.project.annotations if item.source == "asset_synthetic"]) == 6

    rerun = composer.compose(
        background_frame_ids=[first, second],
        asset_class_map={asset.asset_id: 0},
        profile=profile,
        expected_project_revision=result.project.revision,
    )
    assert rerun.commit.committed is False
    assert rerun.project.revision == result.project.revision
    assert rerun.recipe_id == result.recipe_id


@pytest.mark.parametrize("scale", [1, 2])
def test_glow_composite_uses_straight_alpha_once_and_labels_only_the_mask(tmp_path: Path, scale: int) -> None:
    root, background_id, _ = _project(tmp_path)
    glow = Image.new("RGBA", (5, 5), (200, 80, 40, 64))
    ImageDraw.Draw(glow).rectangle((1, 1, 3, 3), fill=(200, 80, 40, 128))
    glow.putpixel((0, 0), (255, 0, 0, 0))
    source = tmp_path / "glow.png"
    glow.save(source)
    asset = TrainingAssetLibraryStore(root).import_asset(
        source, profile=AssetImportProfile(alpha_threshold=100, blend_mode="screen"),
    ).imported_assets[0]
    composer = SyntheticDatasetComposer(root)
    expected_sprite = glow.resize((5 * scale, 5 * scale), Image.Resampling.LANCZOS)
    recipes = set()
    for override, mode in ((None, "screen"), ("normal", "normal"), ("additive", "additive")):
        result = composer.compose(
            background_frame_ids=[background_id], asset_class_map={asset.asset_id: 0},
            profile=SyntheticCompositionProfile(
                sample_count=1, min_objects_per_frame=1, max_objects_per_frame=1,
                min_scale=scale, max_scale=scale, horizontal_flip_probability=0, blend_mode=override,
            ),
        )
        recipes.add(result.recipe_id)
        frame = result.commit.frames[0]
        assert frame.extras["synthetic_recipe"]["objects"][0]["blend_mode"] == mode
        bbox = result.commit.annotations[0].bbox
        assert (bbox.width, bbox.height) == (3 * scale, 3 * scale)
        left, top = int(bbox.x) - scale, int(bbox.y) - scale
        with Image.open(root / frame.relative_path) as canvas:
            # Test both a labeled core and the soft render-only fringe.
            for dx, dy in ((2 * scale, 2 * scale), (0, 2 * scale), (0, 0)):
                *rgb, alpha = expected_sprite.getpixel((dx, dy))
                coverage = alpha / 255
                background = (30, 40, 60)
                if mode == "normal":
                    expected = tuple(round(b * (1 - coverage) + s * coverage) for b, s in zip(background, rgb))
                elif mode == "screen":
                    expected = tuple(round(b + s * coverage * (1 - b / 255)) for b, s in zip(background, rgb))
                else:
                    expected = tuple(min(255, round(b + s * coverage)) for b, s in zip(background, rgb))
                assert canvas.getpixel((left + dx, top + dy)) == expected
    assert len(recipes) == 3


def test_generic_png_requires_current_target_free_background_review(tmp_path: Path) -> None:
    root, _, _ = _project(tmp_path)
    store = AnnotationProjectStore(root)
    asset = TrainingAssetLibraryStore(root).load().assets[0]
    unreviewed = store.import_detached_frame(
        _png(Image.new("RGB", (320, 180), (22, 27, 31))), suffix=".png",
        source_kind="user_background_candidate", source_name="unreviewed.png",
    )
    composer = SyntheticDatasetComposer(root)
    kwargs = dict(background_frame_ids=[unreviewed.frame.frame_id], asset_class_map={asset.asset_id: 0},
                  profile=SyntheticCompositionProfile(sample_count=1))
    with pytest.raises(SyntheticDatasetComposerError, match="BACKGROUND_REVIEW_REQUIRED"):
        composer.compose(**kwargs)
    assert store.load() == unreviewed.project
    approved = store.review_target_free_backgrounds(
        {unreviewed.frame.frame_id: unreviewed.frame.content_sha256}, ["target"],
        inspected=True, expected_revision=unreviewed.project.revision,
        expected_project_hash=unreviewed.project.project_hash,
    )
    result = composer.compose(**kwargs)
    store.review_target_free_backgrounds(
        {unreviewed.frame.frame_id: unreviewed.frame.content_sha256}, ["target"],
        inspected=False, target_free=False, expected_revision=result.project.revision,
        expected_project_hash=result.project.project_hash,
    )
    with pytest.raises(SyntheticDatasetComposerError, match="BACKGROUND_REVIEW_REQUIRED"):
        composer.compose(**kwargs)
    assert approved.revision < result.project.revision


def test_synthetic_composer_generates_dense_same_class_multi_instance_truth(
    tmp_path: Path,
) -> None:
    root, first, second = _project(tmp_path)
    store = AnnotationProjectStore(root)
    asset = TrainingAssetLibraryStore(root).load().assets[0]
    composer = SyntheticDatasetComposer(root)
    before = store.load()

    result = composer.compose(
        background_frame_ids=[first, second],
        asset_class_map={asset.asset_id: 0},
        profile=SyntheticCompositionProfile(
            sample_count=2,
            seed=73,
            min_objects_per_frame=6,
            max_objects_per_frame=6,
            min_scale=0.40,
            max_scale=0.40,
            max_pairwise_iou=0.10,
            max_placement_attempts=256,
        ),
        expected_project_revision=before.revision,
    )

    generated = set(result.generated_frame_ids)
    annotations = [
        item
        for item in result.project.annotations
        if item.frame_id in generated and item.source == "asset_synthetic"
    ]
    assert len(generated) == 2
    assert len(annotations) == 12
    per_frame = {
        frame_id: sum(1 for item in annotations if item.frame_id == frame_id)
        for frame_id in generated
    }
    assert set(per_frame.values()) == {6}


def test_grounded_band_placement_keeps_bbox_bottoms_in_configured_band(
    tmp_path: Path,
) -> None:
    root, first, second = _project(tmp_path)
    store = AnnotationProjectStore(root)
    asset = TrainingAssetLibraryStore(root).load().assets[0]
    composer = SyntheticDatasetComposer(root)
    result = composer.compose(
        background_frame_ids=[first, second],
        asset_class_map={asset.asset_id: 0},
        profile=SyntheticCompositionProfile(
            sample_count=6,
            seed=123,
            min_objects_per_frame=1,
            max_objects_per_frame=1,
            min_scale=0.80,
            max_scale=0.80,
            placement_mode="grounded_band",
            anchor_x_min_ratio=0.10,
            anchor_x_max_ratio=0.90,
            anchor_y_min_ratio=0.60,
            anchor_y_max_ratio=0.80,
        ),
        expected_project_revision=store.load().revision,
    )

    generated = set(result.generated_frame_ids)
    annotations = [
        item
        for item in result.project.annotations
        if item.frame_id in generated and item.source == "asset_synthetic"
    ]
    assert len(annotations) == 6
    frames = {item.frame_id: item for item in result.project.frames}
    for annotation in annotations:
        frame = frames[annotation.frame_id]
        bottom_ratio = (annotation.bbox.y + annotation.bbox.height) / frame.height
        assert 0.60 - 1e-9 <= bottom_ratio <= 0.80 + 1e-9


def test_synthetic_composer_rejects_annotated_background_by_default(
    tmp_path: Path,
) -> None:
    root, first, _second = _project(tmp_path)
    store = AnnotationProjectStore(root)
    store.add_annotation(
        frame_id=first,
        class_id=0,
        bbox=BoundingBox(10.0, 10.0, 30.0, 40.0),
        source="manual_keyframe",
        review_status="confirmed",
        expected_revision=store.load().revision,
    )
    asset = TrainingAssetLibraryStore(root).load().assets[0]
    composer = SyntheticDatasetComposer(root)

    with pytest.raises(SyntheticDatasetComposerError) as error:
        composer.compose(
            background_frame_ids=[first],
            asset_class_map={asset.asset_id: 0},
            profile=SyntheticCompositionProfile(sample_count=1),
            expected_project_revision=store.load().revision,
        )
    assert error.value.code == "SYNTHETIC_BACKGROUND_HAS_ANNOTATIONS"


def test_annotated_augmentation_keeps_labels_recipe_and_partition_family(tmp_path: Path) -> None:
    root = tmp_path / "dataset"
    store = AnnotationProjectStore(root)
    store.create(project_id="augmentation", display_name="Augmentation", classes=["native", "target"],
                 split=SplitConfig(train=0.9, val=0.1, test=0.0))
    backgrounds = []
    for color in [(27, 44, 67), (63, 88, 106)]:
        image = Image.new("RGB", (180, 120), color)
        ImageDraw.Draw(image).rectangle((5, 8, 24, 19), fill="yellow")
        ImageDraw.Draw(image).rectangle((6, 30, 15, 47), fill="green")
        frame = store.import_detached_frame(_png(image), suffix=".png").frame
        backgrounds.append(frame)
        store.add_annotation(frame_id=frame.frame_id, class_id=0, bbox=BoundingBox(5, 8, 20, 12))
        store.add_annotation(frame_id=frame.frame_id, class_id=1, bbox=BoundingBox(6, 30, 10, 18))
        store.add_annotation(frame_id=frame.frame_id, class_id=0, bbox=BoundingBox(8, 5, 10, 10),
                             review_status="rejected")
    before = store.load()
    before_pixels = {frame.frame_id: (root / frame.relative_path).read_bytes() for frame in backgrounds}
    store.review_annotated_backgrounds(
        {frame.frame_id: frame.content_sha256 for frame in backgrounds}, inspected=True,
        expected_revision=before.revision, expected_project_hash=before.project_hash,
    )
    sprite_path = tmp_path / "augmentation.png"
    Image.new("RGBA", (15, 13), (245, 0, 20, 255)).save(sprite_path)
    asset = TrainingAssetLibraryStore(root).import_asset(sprite_path, profile=AssetImportProfile()).imported_assets[0]
    profile = SyntheticCompositionProfile(
        sample_count=2, min_objects_per_frame=1, max_objects_per_frame=1, min_scale=1, max_scale=1,
        horizontal_flip_probability=0, max_pairwise_iou=0, background_mode="annotated",
    )
    composer = SyntheticDatasetComposer(root)
    results = []
    for bg in backgrounds:
        args = dict(background_frame_ids=[bg.frame_id], asset_class_map={asset.asset_id: 1}, profile=profile)
        result = composer.compose(**args)
        results.append(result)
        assert not composer.compose(**args).commit.committed
        originals = {a.annotation_id: a for a in before.annotations
                     if a.frame_id == bg.frame_id and a.review_status == "confirmed"}
        for frame in result.commit.frames:
            recipe = frame.extras["synthetic_recipe"]
            assert recipe["background_review"]["source_project_hash"] == before.project_hash
            assert recipe["background_mode"] == "annotated"
            assert {a["annotation_id"]: a for a in recipe["background_annotations"]} == {
                identifier: a.to_dict() for identifier, a in originals.items()}
            assert recipe["objects"][0]["asset_id"] == asset.asset_id
            assert recipe["objects"][0]["sprite_sha256"] == asset.extras["sprite_sha256"]
            labels = [a for a in result.commit.annotations if a.frame_id == frame.frame_id]
            assert len(labels) == 3
            inherited = {a.extras["background_annotation_id"]: a for a in labels if a.source == "background_inherited"}
            assert set(inherited) == set(originals)
            for identifier, item in inherited.items():
                assert (item.class_id, item.bbox) == (originals[identifier].class_id, originals[identifier].bbox)
            from automation_studio.synthetic_dataset_composer import _bbox_iou
            added = next(a for a in labels if a.source == "asset_synthetic")
            assert all(_bbox_iou(added.bbox, a.bbox) == 0 for a in inherited.values())

    export = tmp_path / "export"
    exported = store.export_yolo_detect(export)
    assert exported.split_counts["train"] > 0 and exported.split_counts["val"] > 0
    assert all(before.split.split_for(frame.content_sha256) == "train" for frame in backgrounds)
    snapshot = tmp_path / "snapshot"
    frozen = TrainingDatasetSnapshotBuilder(root).build(snapshot)
    assert frozen.split_counts["val"] > 0 and frozen.split_counts["train"] > 0
    for output in (export, snapshot):
        for bg, result in zip(backgrounds, results):
            original_path, = (output / "labels").glob(f"*/{bg.frame_id}.txt")
            for frame_id in result.generated_frame_ids:
                label, = (output / "labels").glob(f"*/{frame_id}.txt")
                assert label.parent == original_path.parent
                assert set(original_path.read_text().splitlines()) < set(label.read_text().splitlines())

    for result in results:
        removal = composer.remove_recipe(result.recipe_id)
        assert set(removal.removed_frame_ids) == set(result.generated_frame_ids)
    final = store.load()
    assert final.frames == before.frames and final.annotations == before.annotations
    assert {frame.frame_id: (root / frame.relative_path).read_bytes() for frame in backgrounds} == before_pixels


def test_annotation_review_freshness_and_native_occlusion_gate(tmp_path: Path) -> None:
    root, first, _ = _project(tmp_path)
    store = AnnotationProjectStore(root)
    asset = TrainingAssetLibraryStore(root).load().assets[0]
    composer = SyntheticDatasetComposer(root)
    annotation = store.add_annotation(frame_id=first, class_id=0, bbox=BoundingBox(155, 77, 10, 9),
                                      review_status="needs_review")
    kwargs = dict(background_frame_ids=[first], asset_class_map={asset.asset_id: 0},
                  profile=SyntheticCompositionProfile(
                      sample_count=1, min_scale=1, max_scale=1, background_mode="annotated",
                      placement_mode="grounded_band", anchor_x_min_ratio=0.5, anchor_x_max_ratio=0.5,
                      anchor_y_min_ratio=0.5, anchor_y_max_ratio=0.5,
                  ))

    def approve():
        current = store.load()
        frame = next(f for f in current.frames if f.frame_id == first)
        return store.review_annotated_backgrounds(
            {first: frame.content_sha256}, inspected=True, expected_revision=current.revision,
            expected_project_hash=current.project_hash,
        )

    with pytest.raises(TrainingDatasetProjectError, match="CONFIRMED_LABELS_REQUIRED"):
        approve()
    store.update_annotation(annotation.annotation_id, review_status="confirmed")
    # A prior target-free review cannot authorize this mode.
    with pytest.raises(SyntheticDatasetComposerError, match="ANNOTATED_BACKGROUND_REVIEW_REQUIRED"):
        composer.compose(**kwargs)
    approved = approve()
    assert approve() == approved
    with pytest.raises(SyntheticDatasetComposerError, match="PLACEMENT_EXHAUSTED"):
        composer.compose(**kwargs)
    assert store.load() == approved
    store.update_annotation(annotation.annotation_id, bbox=BoundingBox(5, 5, 10, 9))
    with pytest.raises(SyntheticDatasetComposerError, match="ANNOTATED_BACKGROUND_REVIEW_REQUIRED"):
        composer.compose(**kwargs)
    approve()
    assert composer.compose(**kwargs).commit.committed


def test_identical_render_cannot_attach_generated_labels_to_original(tmp_path: Path) -> None:
    root, first, _ = _project(tmp_path)
    store = AnnotationProjectStore(root)
    store.add_annotation(frame_id=first, class_id=0, bbox=BoundingBox(4, 5, 12, 13))
    project = store.load()
    frame = next(item for item in project.frames if item.frame_id == first)
    approved = store.review_annotated_backgrounds(
        {first: frame.content_sha256}, inspected=True, expected_revision=project.revision,
        expected_project_hash=project.project_hash,
    )
    sprite = tmp_path / "same-color.png"
    Image.new("RGBA", (10, 10), (30, 40, 60, 255)).save(sprite)
    asset = TrainingAssetLibraryStore(root).import_asset(sprite, profile=AssetImportProfile()).imported_assets[0]
    with pytest.raises(TrainingDatasetProjectError, match="GENERATED_FRAME_SOURCE_CONFLICT"):
        SyntheticDatasetComposer(root).compose(
            background_frame_ids=[first], asset_class_map={asset.asset_id: 0},
            profile=SyntheticCompositionProfile(sample_count=1, min_objects_per_frame=1,
                max_objects_per_frame=1, min_scale=1, max_scale=1, background_mode="annotated"),
        )
    assert store.load() == approved


def test_synthetic_recipe_batch_removal_cleans_frames_and_annotations(
    tmp_path: Path,
) -> None:
    root, first, second = _project(tmp_path)
    store = AnnotationProjectStore(root)
    asset = TrainingAssetLibraryStore(root).load().assets[0]
    composer = SyntheticDatasetComposer(root)
    before = store.load()
    result = composer.compose(
        background_frame_ids=[first, second],
        asset_class_map={asset.asset_id: 0},
        profile=SyntheticCompositionProfile(
            sample_count=4,
            seed=99,
            min_objects_per_frame=2,
            max_objects_per_frame=2,
        ),
        expected_project_revision=before.revision,
    )
    generated_paths = [
        root / frame.relative_path
        for frame in result.project.frames
        if frame.frame_id in set(result.generated_frame_ids)
    ]
    assert all(path.is_file() for path in generated_paths)

    removed = composer.remove_recipe(
        result.recipe_id,
        expected_project_revision=result.project.revision,
    )

    assert len(removed.removed_frame_ids) == 4
    assert len(removed.removed_annotation_ids) == 8
    assert not any(
        frame.frame_id in set(removed.removed_frame_ids)
        for frame in removed.project.frames
    )
    assert not any(
        annotation.annotation_id in set(removed.removed_annotation_ids)
        for annotation in removed.project.annotations
    )
    assert all(not path.exists() for path in generated_paths)


def test_synthetic_recipe_batch_removal_stale_revision_fails_closed(
    tmp_path: Path,
) -> None:
    root, first, _second = _project(tmp_path)
    asset = TrainingAssetLibraryStore(root).load().assets[0]
    composer = SyntheticDatasetComposer(root)
    result = composer.compose(
        background_frame_ids=[first],
        asset_class_map={asset.asset_id: 0},
        profile=SyntheticCompositionProfile(sample_count=1, seed=101),
        expected_project_revision=AnnotationProjectStore(root).load().revision,
    )
    with pytest.raises(SyntheticDatasetComposerError) as error:
        composer.remove_recipe(
            result.recipe_id,
            expected_project_revision=result.project.revision - 1,
        )
    assert error.value.code == "SYNTHETIC_PROJECT_REVISION_CONFLICT"


def test_synthetic_composer_stale_revision_fails_closed(tmp_path: Path) -> None:
    root, first, _second = _project(tmp_path)
    asset = TrainingAssetLibraryStore(root).load().assets[0]
    composer = SyntheticDatasetComposer(root)
    current = AnnotationProjectStore(root).load().revision
    with pytest.raises(SyntheticDatasetComposerError) as error:
        composer.compose(
            background_frame_ids=[first],
            asset_class_map={asset.asset_id: 0},
            profile=SyntheticCompositionProfile(sample_count=1),
            expected_project_revision=current - 1,
        )
    assert error.value.code == "SYNTHETIC_PROJECT_REVISION_CONFLICT"


def test_synthetic_authority_is_data_only() -> None:
    facts = synthetic_composer_authority_facts()
    assert facts["data_only"] is True
    assert facts["explicit_background_frame_selection_supported"] is True
    assert facts["annotation_free_backgrounds_required_by_default"] is True
    assert facts["unlabeled_target_background_poisoning_guard"] is True
    assert facts["generic_grounded_band_placement"] is True
    assert facts["full_frame_placement_still_available"] is True
    assert facts["explicit_recipe_batch_removal"] is True
    assert facts["recipe_batch_removal_preserves_reference_safety"] is True
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["input_authority"] is False
    assert facts["capture_session_authority"] is False
    assert facts["model_inference_authority"] is False
    assert facts["model_promotion_authority"] is False


def test_layer5g_zero_to_synthetic_gate(tmp_path: Path) -> None:
    report = run_gate(tmp_path / "gate")
    assert report["ok"] is True
    assert all(report["checks"].values())
