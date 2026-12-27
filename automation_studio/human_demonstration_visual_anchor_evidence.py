from __future__ import annotations

"""HD5 durable visual-anchor evidence for supervised human demonstrations.

This module does not capture frames by itself.  It accepts already-detached,
frame-identity-proven visual artifacts from the existing Resident visual
context path, stages one bounded artifact per fresh SceneState anchor, and then
commits an immutable per-Episode sidecar after the HD1 Episode is committed.

Visual pixels are evidence only.  They are not semantic state, causal effects,
capability truth, or execution authority.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
from typing import Any, Mapping

from automation_studio.human_demonstration_episode_evidence import (
    default_human_demonstration_root,
    validate_human_demonstration_episode,
)
from automation_studio.identity_memory_repository import (
    IdentityMemoryAuthorityRepository,
    deep_freeze,
    sha256_payload,
    stable_text,
    state_hash,
    validate_identifier,
)


HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA = "human_demonstration_visual_anchor_evidence_v0_1"
HUMAN_DEMONSTRATION_VISUAL_ANCHOR_CONTRACT = (
    "episode_sidecar_exact_scene_anchor_to_durable_detached_visual_artifact_provenance_"
    "existing_resident_capture_only_no_second_capture_no_semantics_no_induction_no_runtime_or_input_authority_v0_1"
)
HUMAN_DEMONSTRATION_VISUAL_STATE_SCHEMA = "human_demonstration_visual_anchor_state_v0_1"
HUMAN_DEMONSTRATION_VISUAL_STATE_CONTRACT = (
    "append_only_immutable_human_demonstration_visual_anchor_sidecars_atomic_cas_content_addressed_artifacts_v0_1"
)
HUMAN_DEMONSTRATION_VISUAL_FILENAME = "human_demonstration_visual_anchor_evidence_v1.json"
HUMAN_DEMONSTRATION_VISUAL_ARTIFACT_DIR = "visual_anchor_artifacts"
HUMAN_DEMONSTRATION_VISUAL_STAGING_DIR = ".visual_anchor_staging"

MAX_VISUAL_ANCHORS = 2048
MAX_VISUAL_ARTIFACT_BYTES = 32 * 1024 * 1024
MAX_VISUAL_RECORDS = 10_000


class HumanDemonstrationVisualAnchorError(RuntimeError):
    pass


def _sha256_prefixed(value: Any) -> str:
    text = stable_text(value).lower()
    if text.startswith("sha256:"):
        hex_value = text[7:]
    else:
        hex_value = text
    if len(hex_value) != 64:
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_SHA256_INVALID")
    try:
        int(hex_value, 16)
    except ValueError as exc:
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_SHA256_INVALID") from exc
    return f"sha256:{hex_value}"


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _identity_value(scene: Mapping[str, Any], scene_manifest: Mapping[str, Any], key: str) -> Any:
    if key in {"frame_id", "coordinate_space"}:
        value = scene.get(key)
        if value not in (None, "", 0):
            return value
    return scene_manifest.get(key)


def validate_scene_visual_identity(scene_state: Mapping[str, Any], source_frame_manifest: Mapping[str, Any]) -> tuple[str, ...]:
    scene = _mapping(scene_state)
    perception = _mapping(scene.get("perception"))
    scene_manifest = _mapping(perception.get("frame_manifest"))
    artifact_manifest = _mapping(source_frame_manifest)
    comparable: list[str] = []
    for key in (
        "frame_id",
        "materialization_id",
        "source_generation",
        "backend_generation",
        "device_generation",
        "window_generation",
        "coordinate_space",
    ):
        left = _identity_value(scene, scene_manifest, key)
        right = artifact_manifest.get(key)
        if left in (None, "", 0) or right in (None, "", 0):
            continue
        comparable.append(key)
        if str(left) != str(right):
            raise HumanDemonstrationVisualAnchorError(f"HD5_SCENE_VISUAL_IDENTITY_MISMATCH:{key}")
    if not comparable:
        raise HumanDemonstrationVisualAnchorError("HD5_SCENE_VISUAL_IDENTITY_UNPROVEN")
    return tuple(comparable)


def _preferred_artifact(observation: Mapping[str, Any]) -> dict[str, Any]:
    artifacts = [dict(item) for item in list(observation.get("artifacts", []) or []) if isinstance(item, Mapping)]
    if not artifacts:
        visual = _mapping(observation.get("visual"))
        artifacts = [dict(item) for item in list(visual.get("artifacts", []) or []) if isinstance(item, Mapping)]
    if not artifacts:
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_ARTIFACT_REQUIRED")
    for role in ("foreground_window", "desktop_full"):
        for artifact in artifacts:
            if stable_text(artifact.get("role")) == role:
                return artifact
    return artifacts[0]


def _normalize_staged_anchor(item: Mapping[str, Any]) -> dict[str, Any]:
    data = dict(item)
    required = {
        "anchor_sequence", "offset_ms", "phase", "scene_state_id", "scene_state_hash",
        "artifact_sha256", "artifact_byte_size", "artifact_width", "artifact_height",
        "artifact_mime_type", "artifact_role", "source_artifact_id", "source_frame_manifest",
        "source_region_screen", "source_region_frame", "identity_fields_compared", "staged_path",
    }
    if not required.issubset(data):
        raise HumanDemonstrationVisualAnchorError("HD5_STAGED_ANCHOR_FIELDS_MISSING")
    seq = data["anchor_sequence"]
    offset = data["offset_ms"]
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        raise HumanDemonstrationVisualAnchorError("HD5_ANCHOR_SEQUENCE_INVALID")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise HumanDemonstrationVisualAnchorError("HD5_ANCHOR_OFFSET_INVALID")
    data["scene_state_id"] = validate_identifier(data["scene_state_id"], code="HD5_SCENE_STATE_ID_INVALID")
    data["scene_state_hash"] = _sha256_prefixed(data["scene_state_hash"])
    data["artifact_sha256"] = _sha256_prefixed(data["artifact_sha256"])
    for key in ("artifact_byte_size", "artifact_width", "artifact_height"):
        value = data[key]
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise HumanDemonstrationVisualAnchorError(f"HD5_{key.upper()}_INVALID")
    if data["artifact_byte_size"] > MAX_VISUAL_ARTIFACT_BYTES:
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_ARTIFACT_TOO_LARGE")
    if stable_text(data["artifact_mime_type"]).lower() != "image/png":
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_ARTIFACT_MIME_UNSUPPORTED")
    fields = list(data["identity_fields_compared"] or [])
    if not fields or any(not stable_text(item) for item in fields):
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_IDENTITY_FIELDS_REQUIRED")
    data["identity_fields_compared"] = list(dict.fromkeys(stable_text(item) for item in fields))
    data["source_frame_manifest"] = _mapping(data["source_frame_manifest"])
    data["source_region_screen"] = _mapping(data["source_region_screen"])
    data["source_region_frame"] = _mapping(data["source_region_frame"])
    return data


def _record_semantic_payload(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema": HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_VISUAL_ANCHOR_CONTRACT,
        "source_episode_id": stable_text(record.get("source_episode_id")),
        "source_episode_content_hash": stable_text(record.get("source_episode_content_hash")),
        "anchor_evidence": deepcopy(list(record.get("anchor_evidence", []) or [])),
    }


def compute_visual_anchor_record_hash(record: Mapping[str, Any]) -> str:
    return sha256_payload(_record_semantic_payload(record))


def validate_visual_anchor_record(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_RECORD_OBJECT_REQUIRED")
    data = dict(payload)
    allowed = {
        "schema", "contract", "source_episode_id", "source_episode_content_hash", "anchor_evidence",
        "recorded_at_ms", "content_hash", "visual_pixels_are_semantic_state", "causal_attribution_claimed",
        "capability_candidate_formed", "capability_induction_performed", "registry_mutated",
        "blueprint_materialized", "runtime_plan_constructed", "runner_invoked", "capture_owned",
        "second_capture_producer", "input_observed", "input_dispatched",
    }
    if set(data) - allowed:
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_RECORD_ADDITIONAL_FIELD")
    if stable_text(data.get("schema")) != HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA:
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_RECORD_SCHEMA_UNSUPPORTED")
    if stable_text(data.get("contract")) != HUMAN_DEMONSTRATION_VISUAL_ANCHOR_CONTRACT:
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_RECORD_CONTRACT_UNSUPPORTED")
    data["source_episode_id"] = validate_identifier(data.get("source_episode_id"), code="HD5_SOURCE_EPISODE_ID_INVALID")
    data["source_episode_content_hash"] = _sha256_prefixed(data.get("source_episode_content_hash"))
    anchors = data.get("anchor_evidence")
    if not isinstance(anchors, list) or not anchors or len(anchors) > MAX_VISUAL_ANCHORS:
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_ANCHOR_EVIDENCE_INVALID")
    normalized: list[dict[str, Any]] = []
    for item in anchors:
        if not isinstance(item, Mapping):
            raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_ANCHOR_OBJECT_REQUIRED")
        anchor = dict(item)
        allowed_anchor = {
            "anchor_sequence", "offset_ms", "phase", "scene_state_id", "scene_state_hash",
            "artifact_sha256", "artifact_relative_path", "artifact_byte_size", "artifact_width",
            "artifact_height", "artifact_mime_type", "artifact_role", "source_artifact_id",
            "source_frame_manifest", "source_region_screen", "source_region_frame",
            "identity_fields_compared", "scene_visual_identity_proven",
        }
        if set(anchor) - allowed_anchor:
            raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_ANCHOR_ADDITIONAL_FIELD")
        seq = anchor.get("anchor_sequence")
        offset = anchor.get("offset_ms")
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
            raise HumanDemonstrationVisualAnchorError("HD5_ANCHOR_SEQUENCE_INVALID")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise HumanDemonstrationVisualAnchorError("HD5_ANCHOR_OFFSET_INVALID")
        anchor["scene_state_id"] = validate_identifier(anchor.get("scene_state_id"), code="HD5_SCENE_STATE_ID_INVALID")
        anchor["scene_state_hash"] = _sha256_prefixed(anchor.get("scene_state_hash"))
        anchor["artifact_sha256"] = _sha256_prefixed(anchor.get("artifact_sha256"))
        rel = stable_text(anchor.get("artifact_relative_path"))
        if not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
            raise HumanDemonstrationVisualAnchorError("HD5_ARTIFACT_RELATIVE_PATH_INVALID")
        anchor["artifact_relative_path"] = rel.replace("\\", "/")
        for key in ("artifact_byte_size", "artifact_width", "artifact_height"):
            value = anchor.get(key)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise HumanDemonstrationVisualAnchorError(f"HD5_{key.upper()}_INVALID")
        if stable_text(anchor.get("artifact_mime_type")).lower() != "image/png":
            raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_ARTIFACT_MIME_UNSUPPORTED")
        if anchor.get("scene_visual_identity_proven") is not True:
            raise HumanDemonstrationVisualAnchorError("HD5_SCENE_VISUAL_IDENTITY_REQUIRED")
        fields = list(anchor.get("identity_fields_compared", []) or [])
        if not fields:
            raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_IDENTITY_FIELDS_REQUIRED")
        anchor["identity_fields_compared"] = list(dict.fromkeys(stable_text(item) for item in fields))
        anchor["source_frame_manifest"] = _mapping(anchor.get("source_frame_manifest"))
        anchor["source_region_screen"] = _mapping(anchor.get("source_region_screen"))
        anchor["source_region_frame"] = _mapping(anchor.get("source_region_frame"))
        normalized.append(anchor)
    if [item["anchor_sequence"] for item in normalized] != list(range(len(normalized))):
        raise HumanDemonstrationVisualAnchorError("HD5_ANCHOR_SEQUENCE_NOT_CONTIGUOUS")
    if any(normalized[i]["offset_ms"] > normalized[i + 1]["offset_ms"] for i in range(len(normalized) - 1)):
        raise HumanDemonstrationVisualAnchorError("HD5_ANCHOR_OFFSETS_NOT_MONOTONIC")
    data["anchor_evidence"] = normalized
    recorded_at_ms = data.get("recorded_at_ms")
    if isinstance(recorded_at_ms, bool) or not isinstance(recorded_at_ms, int) or recorded_at_ms < 0:
        raise HumanDemonstrationVisualAnchorError("HD5_RECORDED_AT_INVALID")
    for key in (
        "visual_pixels_are_semantic_state", "causal_attribution_claimed", "capability_candidate_formed",
        "capability_induction_performed", "registry_mutated", "blueprint_materialized",
        "runtime_plan_constructed", "runner_invoked", "capture_owned", "second_capture_producer",
        "input_observed", "input_dispatched",
    ):
        if data.get(key) is not False:
            raise HumanDemonstrationVisualAnchorError(f"HD5_AUTHORITY_FENCE_INVALID:{key}")
    expected = _sha256_prefixed(data.get("content_hash"))
    if expected != compute_visual_anchor_record_hash(data):
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_RECORD_CONTENT_HASH_MISMATCH")
    data["content_hash"] = expected
    return deepcopy(data)


def _empty_state() -> dict[str, Any]:
    state = {
        "schema": HUMAN_DEMONSTRATION_VISUAL_STATE_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_VISUAL_STATE_CONTRACT,
        "revision": 0,
        "records": [],
    }
    state["state_hash"] = state_hash(state)
    return state


def validate_visual_anchor_state(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_STATE_OBJECT_REQUIRED")
    data = dict(payload)
    if set(data) - {"schema", "contract", "revision", "records", "state_hash"}:
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_STATE_ADDITIONAL_FIELD")
    if stable_text(data.get("schema")) != HUMAN_DEMONSTRATION_VISUAL_STATE_SCHEMA:
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_STATE_SCHEMA_UNSUPPORTED")
    if stable_text(data.get("contract")) != HUMAN_DEMONSTRATION_VISUAL_STATE_CONTRACT:
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_STATE_CONTRACT_UNSUPPORTED")
    revision = data.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_STATE_REVISION_INVALID")
    records = data.get("records")
    if not isinstance(records, list):
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_STATE_RECORDS_INVALID")
    normalized = [validate_visual_anchor_record(item) for item in records]
    episode_ids = [item["source_episode_id"] for item in normalized]
    if len(episode_ids) != len(set(episode_ids)):
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_STATE_DUPLICATE_EPISODE")
    data["records"] = normalized
    if stable_text(data.get("state_hash")) != state_hash(data):
        raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_STATE_HASH_MISMATCH")
    return deepcopy(data)


@dataclass(frozen=True, slots=True)
class HumanDemonstrationVisualAnchorSnapshot:
    repository_revision: int
    records: tuple[Mapping[str, Any], ...]
    state_hash: str


class HumanDemonstrationVisualAnchorEvidenceStore:
    """Durable CAS sidecar store; it never captures pixels itself."""

    def __init__(self, root: str | Path | None = None, *, max_records: int = MAX_VISUAL_RECORDS) -> None:
        self.root = Path(root).expanduser().resolve(strict=False) if root is not None else default_human_demonstration_root()
        self.root.mkdir(parents=True, exist_ok=True)
        self.artifact_root = self.root / HUMAN_DEMONSTRATION_VISUAL_ARTIFACT_DIR
        self.staging_root = self.root / HUMAN_DEMONSTRATION_VISUAL_STAGING_DIR
        self.artifact_root.mkdir(parents=True, exist_ok=True)
        self.staging_root.mkdir(parents=True, exist_ok=True)
        self.max_records = int(max_records)
        self.repository = IdentityMemoryAuthorityRepository(
            root=self.root,
            authority_kind="human_demonstration_visual_anchor_evidence",
            filename=HUMAN_DEMONSTRATION_VISUAL_FILENAME,
            state_schema=HUMAN_DEMONSTRATION_VISUAL_STATE_SCHEMA,
            state_contract=HUMAN_DEMONSTRATION_VISUAL_STATE_CONTRACT,
            empty_state_factory=_empty_state,
            state_validator=validate_visual_anchor_state,
        )

    @staticmethod
    def _safe_session_name(session_id: str) -> str:
        text = validate_identifier(session_id, code="HD5_SESSION_ID_INVALID")
        return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in text)[:160]

    def begin_staging(self, session_id: str) -> Path:
        path = self.staging_root / self._safe_session_name(session_id)
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
        path.mkdir(parents=True, exist_ok=False)
        return path

    def abort_staging(self, session_id: str) -> None:
        path = self.staging_root / self._safe_session_name(session_id)
        shutil.rmtree(path, ignore_errors=True)

    def stage_observation(
        self,
        *,
        session_id: str,
        anchor_sequence: int,
        offset_ms: int,
        phase: str,
        scene_anchor: Mapping[str, Any],
        paired_observation: Mapping[str, Any],
    ) -> dict[str, Any]:
        observation = dict(paired_observation)
        if observation.get("ok") is not True:
            raise HumanDemonstrationVisualAnchorError(f"HD5_PAIRED_VISUAL_UNAVAILABLE:{observation.get('reason', '')}")
        if observation.get("single_detached_source_frame") is not True:
            raise HumanDemonstrationVisualAnchorError("HD5_SINGLE_DETACHED_SOURCE_FRAME_REQUIRED")
        if observation.get("second_capture_producer") is not False:
            raise HumanDemonstrationVisualAnchorError("HD5_SECOND_CAPTURE_PRODUCER_FORBIDDEN")
        if observation.get("execution_authority") is not False or observation.get("input_authority") is not False:
            raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_PROVIDER_AUTHORITY_INVALID")

        scene_state = _mapping(scene_anchor.get("scene_state"))
        artifact = _preferred_artifact(observation)
        source_manifest = _mapping(artifact.get("source_frame_manifest"))
        identity_fields = validate_scene_visual_identity(scene_state, source_manifest)
        source_path = Path(stable_text(artifact.get("path"))).expanduser().resolve(strict=False)
        if not source_path.exists() or not source_path.is_file():
            raise HumanDemonstrationVisualAnchorError("HD5_SOURCE_VISUAL_ARTIFACT_MISSING")
        byte_size = source_path.stat().st_size
        if byte_size <= 0 or byte_size > MAX_VISUAL_ARTIFACT_BYTES:
            raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_ARTIFACT_SIZE_INVALID")
        expected_hash = _sha256_prefixed(artifact.get("sha256"))
        actual_hash = _file_sha256(source_path)
        if expected_hash != actual_hash:
            raise HumanDemonstrationVisualAnchorError("HD5_SOURCE_VISUAL_ARTIFACT_HASH_MISMATCH")
        width = int(artifact.get("width", 0) or 0)
        height = int(artifact.get("height", 0) or 0)
        if width <= 0 or height <= 0:
            raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_ARTIFACT_GEOMETRY_INVALID")
        if stable_text(artifact.get("mime_type")).lower() != "image/png":
            raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_ARTIFACT_MIME_UNSUPPORTED")

        stage_dir = self.staging_root / self._safe_session_name(session_id)
        if not stage_dir.exists():
            raise HumanDemonstrationVisualAnchorError("HD5_STAGING_SESSION_MISSING")
        stage_path = stage_dir / f"{int(anchor_sequence):04d}.{expected_hash[7:]}.png"
        tmp = stage_path.with_suffix(stage_path.suffix + ".tmp")
        shutil.copyfile(source_path, tmp)
        os.replace(tmp, stage_path)
        if _file_sha256(stage_path) != expected_hash:
            raise HumanDemonstrationVisualAnchorError("HD5_STAGED_VISUAL_ARTIFACT_HASH_MISMATCH")
        return _normalize_staged_anchor({
            "anchor_sequence": int(anchor_sequence),
            "offset_ms": int(offset_ms),
            "phase": stable_text(phase),
            "scene_state_id": stable_text(scene_anchor.get("scene_state_id")),
            "scene_state_hash": stable_text(scene_anchor.get("scene_state_hash")),
            "artifact_sha256": expected_hash,
            "artifact_byte_size": int(byte_size),
            "artifact_width": width,
            "artifact_height": height,
            "artifact_mime_type": "image/png",
            "artifact_role": stable_text(artifact.get("role")) or "visual",
            "source_artifact_id": stable_text(artifact.get("artifact_id")),
            "source_frame_manifest": source_manifest,
            "source_region_screen": _mapping(artifact.get("source_region_screen")),
            "source_region_frame": _mapping(artifact.get("source_region_frame")),
            "identity_fields_compared": list(identity_fields),
            "staged_path": str(stage_path),
        })

    def finalize_staged_artifacts(self, *, session_id: str, staged: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
        finalized: list[dict[str, Any]] = []
        for raw in staged:
            item = _normalize_staged_anchor(raw)
            stage_path = Path(item["staged_path"])
            expected = item["artifact_sha256"]
            if not stage_path.exists() or _file_sha256(stage_path) != expected:
                raise HumanDemonstrationVisualAnchorError("HD5_STAGED_VISUAL_ARTIFACT_UNAVAILABLE")
            final_path = self.artifact_root / f"{expected[7:]}.png"
            if final_path.exists():
                if _file_sha256(final_path) != expected:
                    raise HumanDemonstrationVisualAnchorError("HD5_CONTENT_ADDRESSED_ARTIFACT_COLLISION")
                stage_path.unlink(missing_ok=True)
            else:
                os.replace(stage_path, final_path)
            result = {key: value for key, value in item.items() if key != "staged_path"}
            result["artifact_relative_path"] = str(final_path.relative_to(self.root)).replace("\\", "/")
            result["scene_visual_identity_proven"] = True
            finalized.append(result)
        self.abort_staging(session_id)
        return finalized

    def append_episode_mapping(
        self,
        *,
        episode: Mapping[str, Any],
        anchor_evidence: list[Mapping[str, Any]],
        recorded_at_ms: int,
    ) -> dict[str, Any]:
        normalized_episode = validate_human_demonstration_episode(episode)
        anchors = [dict(item) for item in anchor_evidence]
        scene_anchors = list(normalized_episode["scene_anchors"])
        if len(anchors) != len(scene_anchors):
            raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_ANCHOR_COUNT_MISMATCH")
        for index, (visual, scene) in enumerate(zip(anchors, scene_anchors)):
            if int(visual.get("anchor_sequence", -1)) != index:
                raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_ANCHOR_SEQUENCE_MISMATCH")
            if int(visual.get("offset_ms", -1)) != int(scene["offset_ms"]):
                raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_ANCHOR_OFFSET_MISMATCH")
            if stable_text(visual.get("phase")) != stable_text(scene["phase"]):
                raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_ANCHOR_PHASE_MISMATCH")
            if stable_text(visual.get("scene_state_id")) != stable_text(scene["scene_state_id"]):
                raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_SCENE_ID_MISMATCH")
            if _sha256_prefixed(visual.get("scene_state_hash")) != _sha256_prefixed(scene["scene_state_hash"]):
                raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_SCENE_HASH_MISMATCH")
            artifact_path = self.root / stable_text(visual.get("artifact_relative_path"))
            if not artifact_path.exists() or _file_sha256(artifact_path) != _sha256_prefixed(visual.get("artifact_sha256")):
                raise HumanDemonstrationVisualAnchorError("HD5_DURABLE_VISUAL_ARTIFACT_INVALID")

        record = {
            "schema": HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_VISUAL_ANCHOR_CONTRACT,
            "source_episode_id": normalized_episode["episode_id"],
            "source_episode_content_hash": normalized_episode["content_hash"],
            "anchor_evidence": anchors,
            "recorded_at_ms": int(recorded_at_ms),
            "visual_pixels_are_semantic_state": False,
            "causal_attribution_claimed": False,
            "capability_candidate_formed": False,
            "capability_induction_performed": False,
            "registry_mutated": False,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_owned": False,
            "second_capture_producer": False,
            "input_observed": False,
            "input_dispatched": False,
        }
        record["content_hash"] = compute_visual_anchor_record_hash(record)
        normalized_record = validate_visual_anchor_record(record)
        state = self.repository.load()
        if len(state["records"]) >= self.max_records:
            raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_REPOSITORY_FULL")
        if any(item["source_episode_id"] == normalized_record["source_episode_id"] for item in state["records"]):
            raise HumanDemonstrationVisualAnchorError("HD5_VISUAL_EPISODE_ALREADY_MAPPED")
        next_state = deepcopy(state)
        observed_revision = int(state["revision"])
        next_state["revision"] = observed_revision + 1
        next_state["records"].append(normalized_record)
        next_state["state_hash"] = state_hash(next_state)
        committed = self.repository.compare_and_swap_write(next_state, expected_revision=observed_revision)
        return {
            "schema": "human_demonstration_visual_anchor_append_result_v0_1",
            "ok": True,
            "committed": True,
            "source_episode_id": normalized_record["source_episode_id"],
            "source_episode_content_hash": normalized_record["source_episode_content_hash"],
            "anchor_evidence_count": len(anchors),
            "distinct_artifact_hash_count": len({item["artifact_sha256"] for item in anchors}),
            "repository_revision": int(committed["revision"]),
            "record": normalized_record,
            "visual_pixels_are_semantic_state": False,
            "causal_attribution_claimed": False,
            "capability_induction_performed": False,
            "runtime_execution_performed": False,
            "input_dispatched": False,
        }

    def snapshot(self) -> HumanDemonstrationVisualAnchorSnapshot:
        state = self.repository.load()
        return HumanDemonstrationVisualAnchorSnapshot(
            repository_revision=int(state["revision"]),
            records=tuple(deep_freeze(item) for item in state["records"]),
            state_hash=stable_text(state["state_hash"]),
        )

    def diagnostics(self) -> dict[str, Any]:
        snapshot = self.snapshot()
        return {
            "schema": "human_demonstration_visual_anchor_store_diagnostics_v0_1",
            "contract": HUMAN_DEMONSTRATION_VISUAL_ANCHOR_CONTRACT,
            "root": str(self.root),
            "record_count": len(snapshot.records),
            "repository_revision": snapshot.repository_revision,
            "artifact_root": str(self.artifact_root),
            "content_addressed": True,
            "durable": True,
            "second_capture_producer": False,
            "capture_authority": False,
            "semantic_state_authority": False,
            "capability_induction_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_dispatch_authority": False,
        }


__all__ = [
    "HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA",
    "HUMAN_DEMONSTRATION_VISUAL_ANCHOR_CONTRACT",
    "HUMAN_DEMONSTRATION_VISUAL_STATE_SCHEMA",
    "HUMAN_DEMONSTRATION_VISUAL_STATE_CONTRACT",
    "HUMAN_DEMONSTRATION_VISUAL_FILENAME",
    "HUMAN_DEMONSTRATION_VISUAL_ARTIFACT_DIR",
    "HumanDemonstrationVisualAnchorError",
    "HumanDemonstrationVisualAnchorEvidenceStore",
    "HumanDemonstrationVisualAnchorSnapshot",
    "compute_visual_anchor_record_hash",
    "validate_scene_visual_identity",
    "validate_visual_anchor_record",
    "validate_visual_anchor_state",
]
