from __future__ import annotations

"""Layer 5G data-only synthetic dataset composer.

This module combines immutable project background frames with relocatable assets
from the Layer 5F TrainingAssetLibrary. It produces deterministic detached image
payloads plus exact annotation facts, then hands those facts to the single
AnnotationProjectStore durable commit boundary. It has no Runner, RuntimePlan,
input, live capture, model inference, or model-promotion authority.
"""

from dataclasses import dataclass, field
from copy import deepcopy
import hashlib
import io
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from PIL import Image, ImageOps

from .asset_dataset_importer import SPRITE_BLEND_MODES, TrainingAssetLibraryStore, TrainingAssetRecord
from .training_dataset_project import (
    AnnotationProject,
    AnnotationProjectStore,
    BoundingBox,
    GeneratedAnnotationSpec,
    GeneratedFrameSpec,
    GeneratedFrameCommitResult,
    TrainingDatasetProjectError,
    ANNOTATED_BACKGROUND_REVIEW_KEY,
    TARGET_FREE_BACKGROUND_REVIEW_KEY,
    annotated_background_review_matches,
    background_annotation_sets,
    SOURCE_PARTITION_KEY,frame_source_media_ids,source_partitioned_splits,
)

SYNTHETIC_COMPOSER_SCHEMA = "synthetic_dataset_composer_profile_v0_1"
SYNTHETIC_RENDERER = "straight_alpha_v1"
TARGET_FREE_BACKGROUND = "target_free"
ANNOTATED_BACKGROUND = "annotated"
SYNTHETIC_COMPOSER_CONTRACT = (
    "annotation_project_background_plus_hash_pinned_asset_library_deterministic_composition_"
    "exact_asset_synthetic_bbox_truth_single_atomic_project_commit_data_only_no_runner_no_runtimeplan_"
    "no_input_no_capture_no_model_inference_no_model_promotion_v0_1"
)


class SyntheticDatasetComposerError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


def target_free_review_matches(review, frame, project, class_ids):
    """Content/class-bound human statement, not a prediction from empty labels/masks."""
    ids_by_name = project.class_ids_by_name()
    return (isinstance(review,Mapping) and review.get("human_inspected") is True and review.get("target_free") is True
        and review.get("content_sha256")==frame.content_sha256
        and isinstance(review.get("class_names"),list) and all(isinstance(n,str) for n in review["class_names"])
        and set(class_ids).issubset(ids_by_name[name] for name in review["class_names"] if name in ids_by_name))


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_value(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _unit_interval(key: str, counter: int) -> float:
    digest = hashlib.sha256(f"{key}:{counter}".encode("utf-8")).digest()
    integer = int.from_bytes(digest[:8], "big")
    return integer / float((1 << 64) - 1)


class _StableRng:
    def __init__(self, key: str) -> None:
        self.key = key
        self.counter = 0

    def unit(self) -> float:
        value = _unit_interval(self.key, self.counter)
        self.counter += 1
        return value

    def integer(self, low: int, high: int) -> int:
        if high < low:
            raise ValueError("high < low")
        span = high - low + 1
        return low + min(span - 1, int(self.unit() * span))

    def choice(self, values: Sequence[Any]) -> Any:
        if not values:
            raise ValueError("empty choice")
        return values[self.integer(0, len(values) - 1)]

    def uniform(self, low: float, high: float) -> float:
        return low + (high - low) * self.unit()


@dataclass(frozen=True)
class SyntheticCompositionProfile:
    sample_count: int = 16
    seed: int = 20260810
    min_objects_per_frame: int = 1
    max_objects_per_frame: int = 2
    min_scale: float = 0.70
    max_scale: float = 1.30
    horizontal_flip_probability: float = 0.50
    max_pairwise_iou: float = 0.25
    max_placement_attempts: int = 32
    placement_mode: str = "full_frame"
    anchor_x_min_ratio: float = 0.05
    anchor_x_max_ratio: float = 0.95
    anchor_y_min_ratio: float = 0.55
    anchor_y_max_ratio: float = 0.90
    require_annotation_free_backgrounds: bool = True
    extras: dict[str, Any] = field(default_factory=dict)
    schema: str = SYNTHETIC_COMPOSER_SCHEMA
    blend_mode: str | None = None
    background_mode: str = TARGET_FREE_BACKGROUND

    def __post_init__(self) -> None:
        if isinstance(self.sample_count, bool) or not isinstance(self.sample_count, int) or not 1 <= self.sample_count <= 100_000:
            raise SyntheticDatasetComposerError("SYNTHETIC_SAMPLE_COUNT_INVALID")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise SyntheticDatasetComposerError("SYNTHETIC_SEED_INVALID")
        if (
            isinstance(self.min_objects_per_frame, bool)
            or isinstance(self.max_objects_per_frame, bool)
            or not isinstance(self.min_objects_per_frame, int)
            or not isinstance(self.max_objects_per_frame, int)
            or self.min_objects_per_frame < 1
            or self.max_objects_per_frame < self.min_objects_per_frame
            or self.max_objects_per_frame > 32
        ):
            raise SyntheticDatasetComposerError("SYNTHETIC_OBJECT_COUNT_INVALID")
        for name, value, minimum, maximum in (
            ("min_scale", self.min_scale, 0.05, 8.0),
            ("max_scale", self.max_scale, 0.05, 8.0),
            ("horizontal_flip_probability", self.horizontal_flip_probability, 0.0, 1.0),
            ("max_pairwise_iou", self.max_pairwise_iou, 0.0, 1.0),
        ):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or not minimum <= float(value) <= maximum:
                raise SyntheticDatasetComposerError("SYNTHETIC_PROFILE_INVALID", name)
        if self.max_scale < self.min_scale:
            raise SyntheticDatasetComposerError("SYNTHETIC_SCALE_RANGE_INVALID")
        if isinstance(self.max_placement_attempts, bool) or not isinstance(self.max_placement_attempts, int) or not 1 <= self.max_placement_attempts <= 10_000:
            raise SyntheticDatasetComposerError("SYNTHETIC_PLACEMENT_ATTEMPTS_INVALID")
        if self.placement_mode not in {"full_frame", "grounded_band"}:
            raise SyntheticDatasetComposerError(
                "SYNTHETIC_PLACEMENT_MODE_INVALID",
                self.placement_mode,
            )
        for name, value in (
            ("anchor_x_min_ratio", self.anchor_x_min_ratio),
            ("anchor_x_max_ratio", self.anchor_x_max_ratio),
            ("anchor_y_min_ratio", self.anchor_y_min_ratio),
            ("anchor_y_max_ratio", self.anchor_y_max_ratio),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                or not 0.0 <= float(value) <= 1.0
            ):
                raise SyntheticDatasetComposerError(
                    "SYNTHETIC_PLACEMENT_RATIO_INVALID",
                    name,
                )
        if self.anchor_x_max_ratio < self.anchor_x_min_ratio:
            raise SyntheticDatasetComposerError("SYNTHETIC_PLACEMENT_X_RANGE_INVALID")
        if self.anchor_y_max_ratio < self.anchor_y_min_ratio:
            raise SyntheticDatasetComposerError("SYNTHETIC_PLACEMENT_Y_RANGE_INVALID")
        if not isinstance(self.require_annotation_free_backgrounds, bool):
            raise SyntheticDatasetComposerError(
                "SYNTHETIC_BACKGROUND_TRUTH_POLICY_INVALID"
            )
        if self.blend_mode is not None and self.blend_mode not in SPRITE_BLEND_MODES:
            raise SyntheticDatasetComposerError("SYNTHETIC_BLEND_MODE_INVALID", self.blend_mode)
        if self.background_mode not in (TARGET_FREE_BACKGROUND, ANNOTATED_BACKGROUND):
            raise SyntheticDatasetComposerError("SYNTHETIC_BACKGROUND_MODE_INVALID", self.background_mode)

    def to_dict(self) -> dict[str, Any]:
        payload = deepcopy(dict(self.extras))
        payload.pop("blend_mode", None)
        payload.pop("background_mode", None)
        payload.update(
            {
                "schema": self.schema,
                "sample_count": self.sample_count,
                "seed": self.seed,
                "min_objects_per_frame": self.min_objects_per_frame,
                "max_objects_per_frame": self.max_objects_per_frame,
                "min_scale": float(self.min_scale),
                "max_scale": float(self.max_scale),
                "horizontal_flip_probability": float(self.horizontal_flip_probability),
                "max_pairwise_iou": float(self.max_pairwise_iou),
                "max_placement_attempts": self.max_placement_attempts,
                "placement_mode": self.placement_mode,
                "anchor_x_min_ratio": float(self.anchor_x_min_ratio),
                "anchor_x_max_ratio": float(self.anchor_x_max_ratio),
                "anchor_y_min_ratio": float(self.anchor_y_min_ratio),
                "anchor_y_max_ratio": float(self.anchor_y_max_ratio),
                "require_annotation_free_backgrounds": self.require_annotation_free_backgrounds,
                **({"blend_mode": self.blend_mode} if self.blend_mode is not None else {}),
                **({"background_mode": self.background_mode} if self.background_mode != TARGET_FREE_BACKGROUND else {}),
            }
        )
        return payload


@dataclass(frozen=True)
class SyntheticComposeResult:
    project: AnnotationProject
    commit: GeneratedFrameCommitResult
    recipe_id: str
    generated_frame_ids: tuple[str, ...]
    generated_annotation_ids: tuple[str, ...]
    profile_hash: str


@dataclass(frozen=True)
class SyntheticRemoveResult:
    project: AnnotationProject
    recipe_id: str
    removed_frame_ids: tuple[str, ...]
    removed_annotation_ids: tuple[str, ...]
    orphaned_files: tuple[str, ...]


def _bbox_intersection(a: BoundingBox, b: BoundingBox) -> float:
    ax1, ay1 = a.x + a.width, a.y + a.height
    bx1, by1 = b.x + b.width, b.y + b.height
    ix0, iy0 = max(a.x, b.x), max(a.y, b.y)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    iw, ih = max(0.0, ix1 - ix0), max(0.0, iy1 - iy0)
    return iw * ih


def _bbox_iou(a: BoundingBox, b: BoundingBox) -> float:
    inter = _bbox_intersection(a, b)
    union = a.width * a.height + b.width * b.height - inter
    return 0.0 if union <= 0 else inter / union


def _load_rgba(path: Path) -> Image.Image:
    try:
        with Image.open(path) as image:
            return image.convert("RGBA")
    except Exception as exc:
        raise SyntheticDatasetComposerError("SYNTHETIC_IMAGE_DECODE_FAILED", str(path)) from exc


def _load_rgb(path: Path | io.BytesIO) -> Image.Image:
    try:
        with Image.open(path) as image:
            return image.convert("RGB")
    except Exception as exc:
        raise SyntheticDatasetComposerError("SYNTHETIC_BACKGROUND_DECODE_FAILED", str(path)) from exc


def _blend_sprite(canvas: Image.Image, sprite: Image.Image, x: int, y: int, mode: str) -> None:
    if mode == "normal":
        canvas.alpha_composite(sprite, (x, y))
        return

    # Canvas is opaque. PNG RGB is straight, so apply coverage exactly once.
    source = np.asarray(sprite, dtype=np.float32)
    background = np.asarray(canvas.crop((x, y, x + sprite.width, y + sprite.height)), dtype=np.float32)[:, :, :3]
    contribution = source[:, :, :3] * (source[:, :, 3:4] / 255.0)
    if mode == "screen":
        contribution *= 1.0 - background / 255.0
    pixels = np.rint(np.clip(background + contribution, 0, 255)).astype(np.uint8)
    canvas.paste(Image.fromarray(pixels), (x, y))


def _record_by_id(records: Sequence[Any], identity: str, attr: str, code: str) -> Any:
    result = next((item for item in records if str(getattr(item, attr)) == identity), None)
    if result is None:
        raise SyntheticDatasetComposerError(code, identity)
    return result


class SyntheticDatasetComposer:
    def __init__(self, project_root: str | Path) -> None:
        self.project_root = Path(project_root).expanduser().resolve(strict=False)
        self.annotation_store = AnnotationProjectStore(self.project_root)
        self.asset_store = TrainingAssetLibraryStore(self.project_root)

    @staticmethod
    def _validate_reviewed_asset_mapping(project,assets,mapping):
        ids_by_name = project.class_ids_by_name()
        for asset in assets:
            proof=asset.extras.get("reviewed_mask_provenance")
            if proof is None:continue
            review=proof.get("review",{})
            if review.get("decision")!="QUALIFIED" or review.get("human_inspected") is not True:
                raise SyntheticDatasetComposerError("SYNTHETIC_REVIEWED_ASSET_NOT_QUALIFIED",asset.asset_id)
            if ids_by_name.get(review.get("semantic_class_name")) != mapping[asset.asset_id]:
                raise SyntheticDatasetComposerError("SYNTHETIC_REVIEWED_ASSET_CLASS_MISMATCH",asset.asset_id)

    def validate_asset_inputs(self,asset_class_map):
        """Asset-only preflight, not approval of any background or recipe."""
        project=self.annotation_store.load(verify_frame_files=True);library=self.asset_store.load()
        if not asset_class_map:raise SyntheticDatasetComposerError("SYNTHETIC_ASSET_REQUIRED")
        if any(type(v) is not int or v not in {c.class_id for c in project.classes} for v in asset_class_map.values()):
            raise SyntheticDatasetComposerError("SYNTHETIC_CLASS_MAPPING_INVALID")
        assets=tuple(_record_by_id(library.assets,k,"asset_id","SYNTHETIC_ASSET_NOT_FOUND") for k in asset_class_map)
        self._validate_reviewed_asset_mapping(project,assets,asset_class_map)
        return {"asset_ids":[a.asset_id for a in assets],"library_hash":library.library_hash,
            "project_hash":project.project_hash,"background_validation":"NOT_PERFORMED","recipe_admitted":False}

    def remove_recipe(
        self,
        recipe_id: str,
        *,
        expected_project_revision: int | None = None,
    ) -> SyntheticRemoveResult:
        resolved_recipe = str(recipe_id or "").strip()
        if not resolved_recipe:
            raise SyntheticDatasetComposerError("SYNTHETIC_RECIPE_ID_REQUIRED")
        project = self.annotation_store.load(verify_frame_files=True)
        if expected_project_revision is not None and project.revision != expected_project_revision:
            raise SyntheticDatasetComposerError(
                "SYNTHETIC_PROJECT_REVISION_CONFLICT",
                f"expected={expected_project_revision};actual={project.revision}",
            )

        frames = []
        frame_ids: list[str] = []
        for frame in project.frames:
            if frame.source_kind != "synthetic_composite":
                continue
            recipe = frame.extras.get("synthetic_recipe", {})
            if not isinstance(recipe, Mapping):
                continue
            if str(recipe.get("recipe_id", "") or "") == resolved_recipe:
                frames.append(frame)
                frame_ids.append(frame.frame_id)
        if not frame_ids:
            raise SyntheticDatasetComposerError(
                "SYNTHETIC_RECIPE_NOT_FOUND",
                resolved_recipe,
            )

        selected_frame_ids = set(frame_ids)
        unexpected = [
            item.annotation_id
            for item in project.annotations
            if item.frame_id in selected_frame_ids
            and str(item.extras.get("synthetic_recipe_id", "") or "")
            not in ("", resolved_recipe)
        ]
        if unexpected:
            raise SyntheticDatasetComposerError(
                "SYNTHETIC_RECIPE_FRAME_SHARED_WITH_OTHER_PROVENANCE",
                ",".join(unexpected[:20]),
            )

        removal = self.annotation_store.remove_generated_frames(
            frame_ids,
            expected_revision=project.revision,
            required_source_kind="synthetic_composite",
        )
        return SyntheticRemoveResult(
            project=removal.project,
            recipe_id=resolved_recipe,
            removed_frame_ids=tuple(item.frame_id for item in removal.removed_frames),
            removed_annotation_ids=tuple(
                item.annotation_id for item in removal.removed_annotations
            ),
            orphaned_files=removal.orphaned_files,
        )

    def compose(
        self,
        *,
        background_frame_ids: Sequence[str],
        asset_class_map: Mapping[str, int],
        profile: SyntheticCompositionProfile,
        expected_project_revision: int | None = None,
    ) -> SyntheticComposeResult:
        project = self.annotation_store.load(verify_frame_files=True)
        library = self.asset_store.load()
        if expected_project_revision is not None and project.revision != expected_project_revision:
            raise SyntheticDatasetComposerError(
                "SYNTHETIC_PROJECT_REVISION_CONFLICT",
                f"expected={expected_project_revision};actual={project.revision}",
            )
        background_ids = tuple(dict.fromkeys(str(item or "").strip() for item in background_frame_ids if str(item or "").strip()))
        if not background_ids:
            raise SyntheticDatasetComposerError("SYNTHETIC_BACKGROUND_REQUIRED")
        normalized_map = {str(k or "").strip(): int(v) for k, v in asset_class_map.items() if str(k or "").strip()}
        if not normalized_map:
            raise SyntheticDatasetComposerError("SYNTHETIC_ASSET_REQUIRED")
        class_ids = {item.class_id for item in project.classes}
        if any(class_id not in class_ids for class_id in normalized_map.values()):
            raise SyntheticDatasetComposerError("SYNTHETIC_CLASS_MAPPING_INVALID")

        backgrounds = tuple(
            _record_by_id(
                project.frames,
                frame_id,
                "frame_id",
                "SYNTHETIC_BACKGROUND_NOT_FOUND",
            )
            for frame_id in background_ids
        )
        augment = profile.background_mode == ANNOTATED_BACKGROUND
        if not augment and profile.require_annotation_free_backgrounds:
            annotated_frame_ids = {
                str(item.frame_id)
                for item in project.annotations
            }
            contaminated = [
                frame.frame_id
                for frame in backgrounds
                if str(frame.frame_id) in annotated_frame_ids
            ]
            if contaminated:
                raise SyntheticDatasetComposerError(
                    "SYNTHETIC_BACKGROUND_HAS_ANNOTATIONS",
                    ",".join(str(item) for item in contaminated[:20]),
                )
        assets: tuple[TrainingAssetRecord, ...] = tuple(
            _record_by_id(library.assets, asset_id, "asset_id", "SYNTHETIC_ASSET_NOT_FOUND") for asset_id in normalized_map
        )
        self._validate_reviewed_asset_mapping(project,assets,normalized_map)
        reviewed=[a for a in assets if "reviewed_mask_provenance" in a.extras]
        plan=project.split.extras.get(SOURCE_PARTITION_KEY)
        if plan is not None:
            source_partitioned_splits(project)
            keys=set().union(*(frame_source_media_ids(project,f) for f in backgrounds))
            keys.update(a.extras['reviewed_mask_provenance']['source']['video_sha256'] for a in reviewed)
            if any(plan['sources'].get(key)!='train' for key in keys):
                raise SyntheticDatasetComposerError('SYNTHETIC_SOURCE_NOT_TRAIN', '验证来源不可作为 Sprite 或背景参与合成；未划分来源须先导入真实审核帧明确划分')
        mapped_classes = set(normalized_map.values())
        background_set = {frame.frame_id for frame in backgrounds}
        if not augment and any(a.frame_id in background_set and a.class_id in mapped_classes for a in project.annotations):
            raise SyntheticDatasetComposerError("SYNTHETIC_BACKGROUND_TARGET_ANNOTATED")
        background_reviews = {}
        original_annotations = {}
        if augment:
            labels = background_annotation_sets(project)
            reviews = project.extras.get(ANNOTATED_BACKGROUND_REVIEW_KEY, {})
            for frame in backgrounds:
                check = reviews.get(frame.frame_id, {})
                annotations = labels.get(frame.frame_id, ())
                if not annotated_background_review_matches(check, frame, project, annotations):
                    raise SyntheticDatasetComposerError("SYNTHETIC_ANNOTATED_BACKGROUND_REVIEW_REQUIRED", frame.frame_id)
                background_reviews[frame.frame_id] = deepcopy(check)
                original_annotations[frame.frame_id] = annotations
        else:
            evidence = profile.extras.get(TARGET_FREE_BACKGROUND_REVIEW_KEY, {})
            persisted = project.extras.get(TARGET_FREE_BACKGROUND_REVIEW_KEY, {})
            for frame in backgrounds:
                check = persisted.get(frame.frame_id, evidence.get(frame.frame_id, {}))
                if not target_free_review_matches(check, frame, project, mapped_classes):
                    raise SyntheticDatasetComposerError("SYNTHETIC_TARGET_FREE_BACKGROUND_REVIEW_REQUIRED", frame.frame_id)
                background_reviews[frame.frame_id] = deepcopy(check)
        if any(a.extras["reviewed_mask_provenance"]["review"]["visibility"] == "PARTIAL" for a in reviewed):
            if profile.extras.get("allow_partial_reviewed_assets") is not True:
                raise SyntheticDatasetComposerError("SYNTHETIC_PARTIAL_ASSET_EXPLICIT_SELECTION_REQUIRED")
        asset_facts = [
            {
                "asset_id": item.asset_id,
                "class_id": normalized_map[item.asset_id],
                "sprite_sha256": item.extras.get("sprite_sha256", ""),
                "mask_sha256": item.extras.get("mask_sha256", ""),
            }
            for item in assets
        ]
        background_facts = []
        for frame in backgrounds:
            facts = {"frame_id": frame.frame_id, "content_sha256": frame.content_sha256,
                     "width": frame.width, "height": frame.height}
            if augment:
                facts["annotated_review"] = background_reviews[frame.frame_id]
                facts["annotations"] = [item.to_dict() for item in original_annotations[frame.frame_id]]
            else:
                facts["target_free_review"] = background_reviews[frame.frame_id]
            background_facts.append(facts)
        profile_hash = _sha256_value(profile.to_dict())
        recipe_identity = {
            "schema": "synthetic_recipe_identity_v0_1",
            "renderer": SYNTHETIC_RENDERER,
            "project_id": project.project_id,
            "asset_library_hash": library.library_hash,
            "backgrounds": background_facts,
            "assets": asset_facts,
            "profile": profile.to_dict(),
        }
        recipe_id = "synthetic.recipe." + _sha256_value(recipe_identity).split(":", 1)[1][:32]

        prepared: list[GeneratedFrameSpec] = []
        rendered_samples = {}
        max_iou = profile.max_pairwise_iou + 1e-12
        for sample_index in range(profile.sample_count):
            rng = _StableRng(f"{recipe_id}:{sample_index}")
            background = rng.choice(backgrounds)
            background_path = self.project_root / background.relative_path
            canvas = _load_rgb(background_path).convert("RGBA")
            width, height = canvas.size
            object_count = rng.integer(profile.min_objects_per_frame, profile.max_objects_per_frame)
            originals = original_annotations.get(background.frame_id, ())
            boxes = [item.bbox for item in originals]
            annotations: list[GeneratedAnnotationSpec] = []
            object_recipe: list[dict[str, Any]] = []

            for object_index in range(object_count):
                asset = rng.choice(assets)
                sprite = _load_rgba(self.project_root / asset.sprite_relative_path)
                try:
                    with Image.open(self.project_root / asset.mask_relative_path) as mask_image:
                        mask = mask_image.convert("L")
                except Exception as exc:
                    raise SyntheticDatasetComposerError("SYNTHETIC_MASK_DECODE_FAILED", asset.asset_id) from exc
                scale = rng.uniform(float(profile.min_scale), float(profile.max_scale))
                fit_scale = min(width / max(1, sprite.width), height / max(1, sprite.height)) * 0.95
                actual_scale = min(scale, fit_scale)
                if actual_scale < 0.05:
                    raise SyntheticDatasetComposerError("SYNTHETIC_ASSET_TOO_LARGE", asset.asset_id)
                out_w = max(1, int(round(sprite.width * actual_scale)))
                out_h = max(1, int(round(sprite.height * actual_scale)))
                sprite = sprite.resize((out_w, out_h), Image.Resampling.LANCZOS)
                mask = mask.resize((out_w, out_h), Image.Resampling.NEAREST)
                flipped = rng.unit() < float(profile.horizontal_flip_probability)
                if flipped:
                    sprite = ImageOps.mirror(sprite)
                    mask = ImageOps.mirror(mask)
                local_mask_bbox = mask.getbbox()
                if local_mask_bbox is None:
                    raise SyntheticDatasetComposerError("SYNTHETIC_TRANSFORMED_MASK_EMPTY", asset.asset_id)
                local_x0, local_y0, local_x1, local_y1 = local_mask_bbox
                render_bounds = sprite.getbbox() if originals else None

                chosen: BoundingBox | None = None
                for _attempt in range(profile.max_placement_attempts):
                    max_x = max(0, width - out_w)
                    max_y = max(0, height - out_h)
                    if profile.placement_mode == "grounded_band":
                        center_x = rng.uniform(
                            float(profile.anchor_x_min_ratio) * width,
                            float(profile.anchor_x_max_ratio) * width,
                        )
                        bottom_y = rng.uniform(
                            float(profile.anchor_y_min_ratio) * height,
                            float(profile.anchor_y_max_ratio) * height,
                        )
                        local_center_x = (float(local_x0) + float(local_x1)) / 2.0
                        desired_x = int(round(center_x - local_center_x))
                        desired_y = int(round(bottom_y - float(local_y1)))
                        x = min(max(0, desired_x), max_x)
                        y = min(max(0, desired_y), max_y)
                    else:
                        x = rng.integer(0, max_x) if max_x else 0
                        y = rng.integer(0, max_y) if max_y else 0
                    candidate = BoundingBox(
                        float(x + local_x0),
                        float(y + local_y0),
                        float(local_x1 - local_x0),
                        float(local_y1 - local_y0),
                    )
                    if any(_bbox_iou(candidate, prior) > max_iou for prior in boxes):
                        continue
                    if render_bounds is not None:
                        rx0, ry0, rx1, ry1 = render_bounds
                        visible = BoundingBox(float(x + rx0), float(y + ry0), float(rx1 - rx0), float(ry1 - ry0))
                        # Small native objects can be covered even with a low IoU.
                        if any(_bbox_intersection(visible, item.bbox) > max_iou * item.bbox.width * item.bbox.height
                               for item in originals):
                            continue
                    chosen = candidate
                    break
                if chosen is None:
                    # Bounded graceful reduction: stop adding extra objects to this
                    # sample rather than spinning forever or forcing heavy overlap.
                    if annotations:
                        break
                    raise SyntheticDatasetComposerError("SYNTHETIC_PLACEMENT_EXHAUSTED", f"sample={sample_index}")

                paste_x = int(chosen.x) - local_x0
                paste_y = int(chosen.y) - local_y0
                blend_mode = profile.blend_mode or asset.extraction_profile.blend_mode
                _blend_sprite(canvas, sprite, paste_x, paste_y, blend_mode)
                boxes.append(chosen)
                annotation_identity = {
                    "recipe_id": recipe_id,
                    "sample_index": sample_index,
                    "object_index": object_index,
                    "asset_id": asset.asset_id,
                    "class_id": normalized_map[asset.asset_id],
                    "bbox": chosen.to_dict(),
                }
                annotation_id = "annotation.synthetic." + _sha256_value(annotation_identity).split(":", 1)[1][:28]
                annotations.append(
                    GeneratedAnnotationSpec(
                        class_id=normalized_map[asset.asset_id],
                        bbox=chosen,
                        source="asset_synthetic",
                        review_status="confirmed",
                        annotation_id=annotation_id,
                        extras={
                            **({"source_asset_visibility":asset.extras["reviewed_mask_provenance"]["review"]["visibility"]}
                                if "reviewed_mask_provenance" in asset.extras else {}),
                            "synthetic_recipe_id": recipe_id,
                            "synthetic_sample_index": sample_index,
                            "synthetic_object_index": object_index,
                            "asset_id": asset.asset_id,
                            "asset_library_hash": library.library_hash,
                            "background_frame_id": background.frame_id,
                            "scale": actual_scale,
                            "horizontal_flip": flipped,
                        },
                    )
                )
                object_recipe.append(
                    {
                        **({"reviewed_source": deepcopy(asset.extras["reviewed_mask_provenance"])}
                            if "reviewed_mask_provenance" in asset.extras else {}),
                        **({"sprite_sha256": asset.extras["sprite_sha256"], "mask_sha256": asset.extras["mask_sha256"]}
                           if augment or "reviewed_mask_provenance" in asset.extras else {}),
                        "asset_id": asset.asset_id,
                        "class_id": normalized_map[asset.asset_id],
                        "bbox": chosen.to_dict(),
                        "scale": actual_scale,
                        "horizontal_flip": flipped,
                        "blend_mode": blend_mode,
                    }
                )

            output = io.BytesIO()
            canvas.convert("RGB").save(output, format="PNG", optimize=False)
            payload = output.getvalue()
            fingerprint = hashlib.sha256(payload).digest()
            sample_sources = (background.frame_id, object_recipe)
            if fingerprint in rendered_samples:
                if rendered_samples[fingerprint] != sample_sources:
                    raise SyntheticDatasetComposerError("SYNTHETIC_RENDER_SOURCE_CONFLICT", background.frame_id)
                continue
            rendered_samples[fingerprint] = sample_sources

            for original in originals:
                identity = [recipe_id, sample_index, original.annotation_id]
                annotations.append(GeneratedAnnotationSpec(
                    class_id=original.class_id, bbox=original.bbox, source="background_inherited",
                    annotation_id="annotation.inherited." + _sha256_value(identity).split(":", 1)[1][:28],
                    extras={"synthetic_recipe_id": recipe_id, "synthetic_sample_index": sample_index,
                            "background_frame_id": background.frame_id,
                            "background_annotation_id": original.annotation_id},
                ))
            sample_recipe = {
                "schema": "synthetic_composition_recipe_v0_1",
                "renderer": SYNTHETIC_RENDERER,
                "recipe_id": recipe_id,
                "sample_index": sample_index,
                "profile_hash": profile_hash,
                "asset_library_hash": library.library_hash,
                "background_frame_id": background.frame_id,
                "background_sha256": background.content_sha256,
                "background_review": background_reviews[background.frame_id],
                "objects": object_recipe,
            }
            if augment:
                sample_recipe["background_mode"] = ANNOTATED_BACKGROUND
                sample_recipe["background_annotations"] = [item.to_dict() for item in originals]
            prepared.append(
                GeneratedFrameSpec(
                    payload=payload,
                    suffix=".png",
                    source_kind="synthetic_composite",
                    source_name=f"{recipe_id}#{sample_index:06d}",
                    extras={"synthetic_recipe": sample_recipe},
                    annotations=tuple(annotations),
                )
            )

        commit = self.annotation_store.commit_generated_frames(
            tuple(prepared), expected_revision=project.revision, expected_project_hash=project.project_hash,
        )
        generated_ids = tuple(dict.fromkeys(frame.frame_id for frame in commit.frames))
        generated_annotation_ids = tuple(dict.fromkeys(item.annotation_id for item in commit.annotations))
        return SyntheticComposeResult(
            project=commit.project,
            commit=commit,
            recipe_id=recipe_id,
            generated_frame_ids=generated_ids,
            generated_annotation_ids=generated_annotation_ids,
            profile_hash=profile_hash,
        )


def synthetic_composer_authority_facts() -> dict[str, Any]:
    return {
        "data_only": True,
        "background_source": "annotation_project_immutable_frames",
        "explicit_background_frame_selection_supported": True,
        "annotation_free_backgrounds_required_by_default": True,
        "unlabeled_target_background_poisoning_guard": True,
        "asset_source": "training_asset_library_hash_pinned_files",
        "annotation_truth_source": "explicit_deterministic_composition_recipe",
        "generic_grounded_band_placement": True,
        "full_frame_placement_still_available": True,
        "explicit_recipe_batch_removal": True,
        "recipe_batch_removal_preserves_reference_safety": True,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "capture_session_authority": False,
        "model_inference_authority": False,
        "model_promotion_authority": False,
    }
