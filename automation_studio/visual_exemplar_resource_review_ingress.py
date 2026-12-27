from __future__ import annotations

"""Source-neutral reviewed visual-exemplar resource ingress.

This consumer-owned ingress accepts one exact, already-reviewed visual target
provenance envelope, re-validates the referenced AnnotationProject frame and
confirmed bbox, materializes a deterministic bounded PNG crop, and records one
durable ``pending`` exemplar-resource review item.

It does *not* mutate a Saved Blueprint, promote a formal resource, bind an
observer, start training, write Strategy Memory / Learned Capability truth, or
perform RuntimePlan / Runner / Input / Shell / MCP work.
"""

from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import os
import tempfile
import threading
from typing import Any, Mapping

from PIL import Image

from automation_studio.identity_memory_repository import (
    IdentityMemoryAuthorityRepository,
    IdentityMemoryRepositoryError,
    state_hash,
)
from automation_studio.training_dataset_project import (
    AnnotationProjectStore,
    TrainingDatasetProjectError,
)


VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_SCHEMA = "visual_exemplar_resource_review_ingress_v0_1"
VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_STATE_SCHEMA = "visual_exemplar_resource_review_ingress_state_v0_1"
VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_CONTRACT = (
    "source_neutral_exact_human_confirmed_visual_bbox_to_deterministic_pending_visual_exemplar_resource_review_"
    "artifact_with_durable_restart_safe_provenance_no_blueprint_resource_promotion_observer_binding_training_"
    "strategy_capability_runtimeplan_runner_input_shell_mcp_or_automatic_promotion_v0_1"
)

SOURCE_KIND_GUIDED_TEACHING = "guided_teaching_verified_feedback"
REVIEW_STATUS_PENDING = "pending"
MAX_ITEMS = 4096
MAX_FRAME_PIXELS = 4096 * 4096
MAX_PROVENANCE_JSON_BYTES = 128 * 1024


class VisualExemplarResourceReviewIngressError(ValueError):
    pass


def _text(value: Any, *, code: str, max_chars: int = 2048) -> str:
    result = str(value or "").strip()
    if not result or len(result) > max_chars or any(ord(ch) < 32 for ch in result):
        raise VisualExemplarResourceReviewIngressError(code)
    return result


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    )


def _semantic_hash(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _sha256_bytes(payload: bytes) -> str:
    return "sha256:" + sha256(payload).hexdigest()


def _bounded_mapping(value: Mapping[str, Any] | None) -> dict[str, Any]:
    payload = deepcopy(dict(value or {}))
    try:
        raw = _canonical_json(payload).encode("utf-8")
    except Exception as exc:
        raise VisualExemplarResourceReviewIngressError(
            "VISUAL_EXEMPLAR_REVIEW_PROVENANCE_INVALID"
        ) from exc
    if len(raw) > MAX_PROVENANCE_JSON_BYTES:
        raise VisualExemplarResourceReviewIngressError(
            "VISUAL_EXEMPLAR_REVIEW_PROVENANCE_TOO_LARGE"
        )
    return payload


def _item_id(identity: Mapping[str, Any]) -> str:
    return "visual_exemplar.review." + _semantic_hash(identity)[7:39]


def _empty_state() -> dict[str, Any]:
    payload = {
        "schema": VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_STATE_SCHEMA,
        "contract": VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_CONTRACT,
        "revision": 0,
        "items": [],
        "state_hash": "",
    }
    payload["state_hash"] = state_hash(payload)
    return payload


def _validate_item(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_ITEM_OBJECT_REQUIRED")
    item = deepcopy(dict(value))
    if item.get("schema") != VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_SCHEMA:
        raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_ITEM_SCHEMA_UNSUPPORTED")
    if item.get("contract") != VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_CONTRACT:
        raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_ITEM_CONTRACT_UNSUPPORTED")
    for key in (
        "item_id",
        "project_id",
        "project_hash",
        "frame_id",
        "frame_content_sha256",
        "annotation_id",
        "class_name",
        "source_kind",
        "source_ref",
        "artifact_path",
        "artifact_sha256",
        "review_status",
    ):
        _text(item.get(key), code=f"VISUAL_EXEMPLAR_REVIEW_ITEM_{key.upper()}_INVALID")
    if item.get("review_status") != REVIEW_STATUS_PENDING:
        raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_STATUS_INVALID")
    for key in ("project_revision", "width", "height", "created_at_ms"):
        number = item.get(key)
        if isinstance(number, bool) or not isinstance(number, int) or number < 0:
            raise VisualExemplarResourceReviewIngressError(
                f"VISUAL_EXEMPLAR_REVIEW_ITEM_{key.upper()}_INVALID"
            )
    bbox = item.get("bbox")
    if not isinstance(bbox, Mapping):
        raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_ITEM_BBOX_INVALID")
    for key in ("x", "y", "width", "height"):
        try:
            number = float(bbox.get(key))
        except (TypeError, ValueError) as exc:
            raise VisualExemplarResourceReviewIngressError(
                "VISUAL_EXEMPLAR_REVIEW_ITEM_BBOX_INVALID"
            ) from exc
        if not math.isfinite(number):
            raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_ITEM_BBOX_INVALID")
    if float(bbox.get("width", 0.0)) <= 0 or float(bbox.get("height", 0.0)) <= 0:
        raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_ITEM_BBOX_INVALID")
    if not isinstance(item.get("provenance"), Mapping):
        raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_ITEM_PROVENANCE_INVALID")
    for key in (
        "human_confirmed_source_required",
        "pending_resource_review_only",
        "restart_safe",
    ):
        if item.get(key) is not True:
            raise VisualExemplarResourceReviewIngressError(
                f"VISUAL_EXEMPLAR_REVIEW_ITEM_{key.upper()}_REQUIRED"
            )
    for key in (
        "blueprint_mutated",
        "resource_promoted",
        "observer_bound",
        "training_job_started",
        "strategy_memory_mutated",
        "learned_capability_mutated",
        "runtime_plan_authority",
        "runner_authority",
        "input_authority",
        "shell_authority",
        "mcp_plugin_execution_authority",
        "automatic_promotion_performed",
    ):
        if item.get(key) is not False:
            raise VisualExemplarResourceReviewIngressError(
                f"VISUAL_EXEMPLAR_REVIEW_ITEM_{key.upper()}_MUST_BE_FALSE"
            )
    return item


def _validate_state(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_STATE_OBJECT_REQUIRED")
    payload = deepcopy(dict(value))
    if payload.get("schema") != VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_STATE_SCHEMA:
        raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_STATE_SCHEMA_UNSUPPORTED")
    if payload.get("contract") != VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_CONTRACT:
        raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_STATE_CONTRACT_UNSUPPORTED")
    revision = payload.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_STATE_REVISION_INVALID")
    items = payload.get("items")
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_STATE_ITEMS_INVALID")
    payload["items"] = [_validate_item(item) for item in items]
    ids = [item["item_id"] for item in payload["items"]]
    if len(ids) != len(set(ids)):
        raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_STATE_DUPLICATE_ITEM_ID")
    refs = [item["source_ref"] for item in payload["items"]]
    if len(refs) != len(set(refs)):
        raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_STATE_DUPLICATE_SOURCE_REF")
    if str(payload.get("state_hash", "") or "") != state_hash(payload):
        raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_STATE_HASH_MISMATCH")
    return payload


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        temp_path = None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


class VisualExemplarResourceReviewIngressService:
    """Materialize one deterministic pending exemplar review item."""

    def __init__(self, repository_root: str | Path, *, now_ms=None) -> None:
        root = Path(repository_root).expanduser().resolve(strict=False)
        self._artifact_root = root / "artifacts"
        self._now_ms = now_ms or (lambda: 0)
        self._repo = IdentityMemoryAuthorityRepository(
            root=root,
            authority_kind="visual_exemplar_resource_review_ingress",
            filename="review_items.json",
            state_schema=VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_STATE_SCHEMA,
            state_contract=VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_CONTRACT,
            empty_state_factory=_empty_state,
            state_validator=_validate_state,
        )
        self._lock = threading.RLock()

    def status(self) -> dict[str, Any]:
        try:
            state = self._repo.load()
            available = True
            reason = ""
        except Exception as exc:
            state = _empty_state()
            available = False
            reason = f"VISUAL_EXEMPLAR_REVIEW_REPOSITORY_UNAVAILABLE:{type(exc).__name__}"
        return {
            "schema": VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_STATE_SCHEMA,
            "contract": VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_CONTRACT,
            "available": available,
            "reason": reason,
            "source_neutral": True,
            "durable": True,
            "restart_safe": True,
            "repository_revision": int(state.get("revision", 0) or 0),
            "item_count": len(list(state.get("items", []) or [])),
            "pending_visual_exemplar_review_ingress_authority": True,
            "formal_resource_promotion_authority": False,
            "blueprint_mutation_authority": False,
            "observer_binding_authority": False,
            "training_job_authority": False,
            "strategy_memory_mutation_authority": False,
            "learned_capability_mutation_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
            "mcp_plugin_execution_authority": False,
            "automatic_promotion_authority": False,
        }

    def snapshot(self, *, source_ref: str = "") -> dict[str, Any]:
        source_ref = str(source_ref or "").strip()
        state = self._repo.load()
        items = list(state["items"])
        if source_ref:
            items = [item for item in items if item.get("source_ref") == source_ref]
        return {
            **self.status(),
            "read_only": True,
            "items": deepcopy(items),
            "count": len(items),
        }

    def submit(
        self,
        *,
        project_root: str | Path,
        frame_id: str,
        annotation_id: str,
        source_kind: str,
        source_ref: str,
        provenance: Mapping[str, Any] | None = None,
        expected_project_revision: int | None = None,
        expected_project_hash: str = "",
        expected_frame_content_sha256: str = "",
    ) -> dict[str, Any]:
        frame_id = _text(frame_id, code="VISUAL_EXEMPLAR_REVIEW_FRAME_ID_REQUIRED")
        annotation_id = _text(annotation_id, code="VISUAL_EXEMPLAR_REVIEW_ANNOTATION_ID_REQUIRED")
        source_kind = _text(source_kind, code="VISUAL_EXEMPLAR_REVIEW_SOURCE_KIND_REQUIRED")
        source_ref = _text(source_ref, code="VISUAL_EXEMPLAR_REVIEW_SOURCE_REF_REQUIRED")
        provenance_payload = _bounded_mapping(provenance)
        root = Path(project_root).expanduser().resolve(strict=False)
        store = AnnotationProjectStore(root)
        try:
            project = store.load(verify_frame_files=True)
        except TrainingDatasetProjectError as exc:
            raise VisualExemplarResourceReviewIngressError(
                "VISUAL_EXEMPLAR_REVIEW_PROJECT_UNAVAILABLE"
            ) from exc
        if expected_project_revision is not None:
            if (
                isinstance(expected_project_revision, bool)
                or not isinstance(expected_project_revision, int)
                or expected_project_revision < 0
            ):
                raise VisualExemplarResourceReviewIngressError(
                    "VISUAL_EXEMPLAR_REVIEW_EXPECTED_PROJECT_REVISION_INVALID"
                )
            if project.revision != expected_project_revision:
                raise VisualExemplarResourceReviewIngressError(
                    "VISUAL_EXEMPLAR_REVIEW_PROJECT_REVISION_CONFLICT"
                )
        if expected_project_hash and project.project_hash != expected_project_hash:
            raise VisualExemplarResourceReviewIngressError(
                "VISUAL_EXEMPLAR_REVIEW_PROJECT_HASH_CONFLICT"
            )
        frame = next((item for item in project.frames if item.frame_id == frame_id), None)
        if frame is None:
            raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_FRAME_NOT_FOUND")
        if expected_frame_content_sha256 and frame.content_sha256 != expected_frame_content_sha256:
            raise VisualExemplarResourceReviewIngressError(
                "VISUAL_EXEMPLAR_REVIEW_FRAME_HASH_CONFLICT"
            )
        annotation = next(
            (item for item in project.annotations if item.annotation_id == annotation_id and item.frame_id == frame_id),
            None,
        )
        if annotation is None:
            raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_ANNOTATION_NOT_FOUND")
        if annotation.review_status != "confirmed" or annotation.source not in {"manual_keyframe", "review_corrected"}:
            raise VisualExemplarResourceReviewIngressError(
                "VISUAL_EXEMPLAR_REVIEW_CONFIRMED_HUMAN_ANNOTATION_REQUIRED"
            )
        class_name = next((item.name for item in project.classes if item.class_id == annotation.class_id), "")
        class_name = _text(class_name, code="VISUAL_EXEMPLAR_REVIEW_CLASS_NAME_REQUIRED")

        frame_path = (root / frame.relative_path).resolve(strict=False)
        try:
            frame_path.relative_to(root)
        except ValueError as exc:
            raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_FRAME_PATH_ESCAPE") from exc
        try:
            raw = frame_path.read_bytes()
        except OSError as exc:
            raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_FRAME_UNAVAILABLE") from exc
        if _sha256_bytes(raw) != frame.content_sha256:
            raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_FRAME_CONTENT_CHANGED")

        with Image.open(BytesIO(raw)) as image:
            rgb = image.convert("RGB")
            if rgb.width * rgb.height > MAX_FRAME_PIXELS:
                raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_FRAME_DIMENSIONS_EXCESSIVE")
            bbox = annotation.bbox
            left = max(0, int(math.floor(bbox.x)))
            top = max(0, int(math.floor(bbox.y)))
            right = min(rgb.width, int(math.ceil(bbox.x + bbox.width)))
            bottom = min(rgb.height, int(math.ceil(bbox.y + bbox.height)))
            if right <= left or bottom <= top:
                raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_BBOX_INVALID")
            crop = rgb.crop((left, top, right, bottom))
            buffer = BytesIO()
            crop.save(buffer, format="PNG")
            artifact_bytes = buffer.getvalue()
            width, height = crop.size

        identity = {
            "project_id": project.project_id,
            "project_hash": project.project_hash,
            "frame_id": frame.frame_id,
            "frame_content_sha256": frame.content_sha256,
            "annotation_id": annotation.annotation_id,
            "bbox": annotation.bbox.to_dict(),
            "source_kind": source_kind,
            "source_ref": source_ref,
        }
        item_id = _item_id(identity)
        artifact_path = (self._artifact_root / item_id / "reference.png").resolve(strict=False)
        artifact_hash = _sha256_bytes(artifact_bytes)

        with self._lock:
            state = self._repo.load()
            existing = next((item for item in state["items"] if item.get("source_ref") == source_ref), None)
            if existing is not None:
                if existing.get("item_id") != item_id or existing.get("artifact_sha256") != artifact_hash:
                    raise VisualExemplarResourceReviewIngressError(
                        "VISUAL_EXEMPLAR_REVIEW_EXISTING_SOURCE_CONFLICT"
                    )
                if not artifact_path.is_file() or _sha256_bytes(artifact_path.read_bytes()) != artifact_hash:
                    _atomic_write_bytes(artifact_path, artifact_bytes)
                return {
                    **self.status(),
                    "ok": True,
                    "changed": False,
                    "idempotent": True,
                    "review_item": deepcopy(existing),
                    "visual_exemplar_review_queue_mutated": False,
                    "resource_promoted": False,
                    "blueprint_mutated": False,
                    "automatic_promotion_performed": False,
                }
            if len(state["items"]) >= MAX_ITEMS:
                raise VisualExemplarResourceReviewIngressError("VISUAL_EXEMPLAR_REVIEW_ITEM_LIMIT_REACHED")

            _atomic_write_bytes(artifact_path, artifact_bytes)
            item = {
                "schema": VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_SCHEMA,
                "contract": VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_CONTRACT,
                "item_id": item_id,
                "project_id": project.project_id,
                "project_revision": int(project.revision),
                "project_hash": project.project_hash,
                "frame_id": frame.frame_id,
                "frame_content_sha256": frame.content_sha256,
                "annotation_id": annotation.annotation_id,
                "class_name": class_name,
                "bbox": annotation.bbox.to_dict(),
                "width": int(width),
                "height": int(height),
                "source_kind": source_kind,
                "source_ref": source_ref,
                "provenance": provenance_payload,
                "artifact_path": artifact_path.as_posix(),
                "artifact_sha256": artifact_hash,
                "review_status": REVIEW_STATUS_PENDING,
                "created_at_ms": int(self._now_ms()),
                "human_confirmed_source_required": True,
                "pending_resource_review_only": True,
                "restart_safe": True,
                "blueprint_mutated": False,
                "resource_promoted": False,
                "observer_bound": False,
                "training_job_started": False,
                "strategy_memory_mutated": False,
                "learned_capability_mutated": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "input_authority": False,
                "shell_authority": False,
                "mcp_plugin_execution_authority": False,
                "automatic_promotion_performed": False,
            }
            item = _validate_item(item)
            target = deepcopy(state)
            target["revision"] = int(state["revision"]) + 1
            target["items"].append(item)
            target["items"].sort(key=lambda value: str(value.get("item_id", "")))
            target["state_hash"] = ""
            target["state_hash"] = state_hash(target)
            try:
                persisted = self._repo.compare_and_swap_write(
                    target,
                    expected_revision=int(state["revision"]),
                )
            except IdentityMemoryRepositoryError as exc:
                raise VisualExemplarResourceReviewIngressError(
                    "VISUAL_EXEMPLAR_REVIEW_REPOSITORY_CAS_FAILED"
                ) from exc
            return {
                **self.status(),
                "ok": True,
                "changed": True,
                "idempotent": False,
                "repository_revision": int(persisted["revision"]),
                "review_item": deepcopy(item),
                "visual_exemplar_review_queue_mutated": True,
                "resource_promoted": False,
                "blueprint_mutated": False,
                "automatic_promotion_performed": False,
            }


__all__ = [
    "VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_SCHEMA",
    "VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_STATE_SCHEMA",
    "VISUAL_EXEMPLAR_RESOURCE_REVIEW_INGRESS_CONTRACT",
    "SOURCE_KIND_GUIDED_TEACHING",
    "REVIEW_STATUS_PENDING",
    "VisualExemplarResourceReviewIngressError",
    "VisualExemplarResourceReviewIngressService",
]
