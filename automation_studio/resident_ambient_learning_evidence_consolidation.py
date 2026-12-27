from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

"""LS4 ambient-learning transition and recurrence evidence consolidation.

LS4 consumes only durable LS2 ambient observation evidence.  Ambient observations
are not rewritten into Human Demonstration Episodes and no input/causal claim is
introduced.  Consecutive observations may form a read-only visual-transition
record only while they belong to the same autonomous-ambient learning session and
same exact foreground-window identity.  Recurrence is proposed only when the same
bounded transition-support signature appears in at least three *independent*
ambient learning sessions for the same application scope.

The result remains proposal/evidence only.  It is not semantic state, causal
attribution, Capability truth, Registry truth, or execution authority.
"""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import threading
import time
import uuid
from typing import Any, Mapping

from PIL import Image, ImageChops

from automation_studio.learning_session_provenance import (
    LEARNING_MODE_AUTONOMOUS_AMBIENT,
    LEARNING_PURPOSE_PRODUCT,
)
from automation_studio.resident_grounding_review_ingress import normalize_grounding_review_provenance
from automation_studio.resident_learning_orchestration import (
    AMBIENT_LEARNING_OBSERVATION_CONTRACT,
    AMBIENT_LEARNING_OBSERVATION_SCHEMA,
)


RESIDENT_AMBIENT_LEARNING_CONSOLIDATION_SCHEMA = "resident_ambient_learning_evidence_consolidation_v0_1"
RESIDENT_AMBIENT_LEARNING_CONSOLIDATION_CONTRACT = (
    "resident_owned_ls4_readonly_ambient_observation_transition_and_exact_signature_recurrence_consolidation_"
    "over_durable_ls2_samples_same_session_exact_foreground_pairing_cross_session_same_application_scope_"
    "minimum_three_independent_ambient_sessions_no_human_demonstration_synthesis_no_input_causality_semantic_"
    "grounding_capability_registry_blueprint_runtime_capture_runner_model_or_input_authority_v0_1"
)
AMBIENT_TRANSITION_SCHEMA = "ambient_learning_visual_transition_evidence_v0_1"
AMBIENT_STABLE_PATTERN_SCHEMA = "ambient_learning_stable_recurrence_pattern_candidate_v0_1"
STATE_SCHEMA = "resident_ambient_learning_evidence_consolidation_state_v0_1"

DEFAULT_POLL_INTERVAL_MS = 500
MIN_POLL_INTERVAL_MS = 100
GRID_COLUMNS = 16
GRID_ROWS = 16
MIN_STABLE_INDEPENDENT_SESSIONS = 3
MAX_OBSERVATIONS = 8192
MAX_TRANSITIONS = 8192
MAX_STABLE_PATTERNS = 2048
MAX_RECENT_RESIDUALS = 128


class ResidentAmbientLearningEvidenceConsolidationError(RuntimeError):
    pass


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _sha256(payload: Any) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


@observe_background_work('resident_ambient_learning_evidence_consolidation._atomic_write_json', counter='filesystem_write_calls')
def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    temp.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, path)


@observe_background_work('resident_ambient_learning_evidence_consolidation._read_json', counter='filesystem_read_calls')
def _read_json(path: Path, *, code: str) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ResidentAmbientLearningEvidenceConsolidationError(code) from exc
    if not isinstance(payload, Mapping):
        raise ResidentAmbientLearningEvidenceConsolidationError(code)
    return dict(payload)


def _normalize_executable(value: Any) -> str:
    return str(value or "").strip().replace("/", "\\").casefold()


def _artifact_path(root: Path, relative: str) -> Path:
    base = root.expanduser().resolve(strict=False)
    candidate = (base / str(relative or "")).resolve(strict=False)
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_ARTIFACT_PATH_ESCAPE") from exc
    return candidate


def _changed_pixel_count(mask: Image.Image) -> int:
    histogram = mask.histogram()
    return int(sum(histogram[1:]))


def _support_tiles(mask: Image.Image, *, width: int, height: int) -> tuple[int, int, list[dict[str, Any]]]:
    columns = min(GRID_COLUMNS, max(1, width))
    rows = min(GRID_ROWS, max(1, height))
    result: list[dict[str, Any]] = []
    for row in range(rows):
        top = (row * height) // rows
        bottom = ((row + 1) * height) // rows
        for column in range(columns):
            left = (column * width) // columns
            right = ((column + 1) * width) // columns
            if right <= left or bottom <= top:
                continue
            changed = _changed_pixel_count(mask.crop((left, top, right, bottom)))
            if changed <= 0:
                continue
            pixels = (right - left) * (bottom - top)
            result.append({
                "column": column,
                "row": row,
                "changed_pixel_count": changed,
                "tile_pixel_count": pixels,
                "changed_pixel_ratio": round(changed / pixels, 9),
            })
    return columns, rows, result


def _validate_sample(sample: Mapping[str, Any], *, repository_root: Path) -> dict[str, Any]:
    data = deepcopy(dict(sample))
    if data.get("schema") != AMBIENT_LEARNING_OBSERVATION_SCHEMA or data.get("contract") != AMBIENT_LEARNING_OBSERVATION_CONTRACT:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_SOURCE_CONTRACT_INVALID")
    expected_hash = str(data.get("evidence_hash", "") or "")
    if not expected_hash.startswith("sha256:") or len(expected_hash) != 71:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_SOURCE_HASH_INVALID")
    hash_payload = deepcopy(data)
    hash_payload.pop("evidence_id", None)
    hash_payload.pop("evidence_hash", None)
    if _sha256(hash_payload) != expected_hash:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_SOURCE_HASH_MISMATCH")
    if data.get("human_demonstration_claimed") is not False or data.get("ambient_observation_only") is not True:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_SOURCE_KIND_INVALID")
    if data.get("capture_authority") is not False or data.get("second_capture_producer") is not False:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_CAPTURE_AUTHORITY_INVALID")
    if data.get("input_observation_authority") is not False or data.get("input_dispatch_authority") is not False:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_INPUT_AUTHORITY_INVALID")
    if data.get("runtime_plan_constructed") is not False or data.get("runner_invoked") is not False:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_RUNTIME_AUTHORITY_INVALID")
    provenance = data.get("learning_session_provenance")
    if not isinstance(provenance, Mapping):
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_PROVENANCE_REQUIRED")
    normalized = normalize_grounding_review_provenance(provenance)
    if normalized["learning_origin"] != LEARNING_MODE_AUTONOMOUS_AMBIENT:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AUTONOMOUS_AMBIENT_PROVENANCE_REQUIRED")
    if str(data.get("learning_session_provenance", {}).get("session_id", "")) != str(normalized["session_id"]):
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_SESSION_ID_MISMATCH")
    foreground = data.get("foreground_identity")
    if not isinstance(foreground, Mapping):
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_FOREGROUND_REQUIRED")
    if foreground.get("title_used_as_identity") is not False:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_TITLE_IDENTITY_FORBIDDEN")
    scene = data.get("scene_state")
    if not isinstance(scene, Mapping) or scene.get("fresh") is not True:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_FRESH_SCENE_REQUIRED")
    artifacts = [dict(item) for item in list(data.get("visual_artifacts", []) or []) if isinstance(item, Mapping)]
    if not artifacts:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_VISUAL_ARTIFACT_REQUIRED")
    for artifact in artifacts:
        if artifact.get("durable_copy") is not True or artifact.get("source_ephemeral_artifact_not_adopted") is not True:
            raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_DURABLE_ARTIFACT_REQUIRED")
        path = _artifact_path(repository_root, str(artifact.get("artifact_relative_path", "")))
        if not path.is_file():
            raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_ARTIFACT_MISSING")
        if _file_sha256(path) != str(artifact.get("artifact_sha256", "")):
            raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_ARTIFACT_HASH_MISMATCH")
    return data


def _select_visual_artifact(sample: Mapping[str, Any]) -> dict[str, Any]:
    artifacts = [dict(item) for item in list(sample.get("visual_artifacts", []) or []) if isinstance(item, Mapping)]
    foreground = [item for item in artifacts if str(item.get("role", "")) == "foreground_window"]
    selected = foreground or artifacts
    selected.sort(key=lambda item: (str(item.get("role", "")), str(item.get("artifact_sha256", ""))))
    return selected[0]


def _load_image(root: Path, artifact: Mapping[str, Any]) -> Image.Image:
    path = _artifact_path(root, str(artifact.get("artifact_relative_path", "")))
    try:
        with Image.open(path) as image:
            if str(image.format or "").upper() != "PNG":
                raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_ARTIFACT_NOT_PNG")
            rgb = image.convert("RGB").copy()
    except ResidentAmbientLearningEvidenceConsolidationError:
        raise
    except Exception as exc:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_ARTIFACT_DECODE_FAILED") from exc
    expected = (int(artifact.get("width", 0) or 0), int(artifact.get("height", 0) or 0))
    if expected != rgb.size:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_ARTIFACT_GEOMETRY_MISMATCH")
    return rgb


def _same_exact_foreground(before: Mapping[str, Any], after: Mapping[str, Any]) -> bool:
    left = dict(before.get("foreground_identity", {}) or {})
    right = dict(after.get("foreground_identity", {}) or {})
    return (
        int(left.get("hwnd", 0) or 0) > 0
        and int(left.get("hwnd", 0) or 0) == int(right.get("hwnd", 0) or 0)
        and int(left.get("process_id", 0) or 0) == int(right.get("process_id", 0) or 0)
        and _normalize_executable(left.get("process_executable")) == _normalize_executable(right.get("process_executable"))
    )


def project_ambient_observation_transition(
    before: Mapping[str, Any], after: Mapping[str, Any], *, repository_root: str | Path
) -> dict[str, Any]:
    root = Path(repository_root).expanduser().resolve(strict=False)
    left = _validate_sample(before, repository_root=root)
    right = _validate_sample(after, repository_root=root)
    left_provenance = dict(left["learning_session_provenance"])
    right_provenance = dict(right["learning_session_provenance"])
    if str(left_provenance.get("session_id", "")) != str(right_provenance.get("session_id", "")):
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_TRANSITION_SAME_SESSION_REQUIRED")
    if not _same_exact_foreground(left, right):
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_TRANSITION_EXACT_FOREGROUND_CONTINUITY_REQUIRED")
    left_artifact = _select_visual_artifact(left)
    right_artifact = _select_visual_artifact(right)
    if str(left_artifact.get("role", "")) != str(right_artifact.get("role", "")):
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_TRANSITION_ARTIFACT_ROLE_MISMATCH")
    before_image = _load_image(root, left_artifact)
    after_image = _load_image(root, right_artifact)
    same_geometry = before_image.size == after_image.size
    artifact_hash_changed = str(left_artifact["artifact_sha256"]) != str(right_artifact["artifact_sha256"])
    if same_geometry:
        difference = ImageChops.difference(before_image, after_image)
        changed_mask = difference.convert("L").point(lambda value: 255 if value else 0)
        changed_count = _changed_pixel_count(changed_mask)
        compared = int(before_image.width * before_image.height)
        bbox = changed_mask.getbbox()
        columns, rows, tiles = _support_tiles(changed_mask, width=before_image.width, height=before_image.height)
        changed_ratio = round(changed_count / compared, 9) if compared else 0.0
        changed_bbox = None if bbox is None else {"left": bbox[0], "top": bbox[1], "right": bbox[2], "bottom": bbox[3]}
    else:
        changed_count = 0
        compared = 0
        columns = rows = 0
        tiles = []
        changed_ratio = 0.0
        changed_bbox = None
    visual_change = bool((not same_geometry) or changed_count > 0 or artifact_hash_changed)
    support_shape = {
        "support_kind": "ambient_visual_transition_only",
        "artifact_role": str(left_artifact.get("role", "")),
        "comparison_geometry_equal": same_geometry,
        "before_size": [before_image.width, before_image.height],
        "after_size": [after_image.width, after_image.height],
        "support_grid_columns": columns,
        "support_grid_rows": rows,
        "changed_tile_coordinates": [[int(item["column"]), int(item["row"])] for item in tiles],
        "visual_change_observed": visual_change,
    }
    signature_hash = _sha256(support_shape)
    identity = {
        "before_evidence_hash": str(left["evidence_hash"]),
        "after_evidence_hash": str(right["evidence_hash"]),
        "source_learning_session_id": str(left_provenance["session_id"]),
        "transition_support_signature_hash": signature_hash,
    }
    result = {
        "schema": AMBIENT_TRANSITION_SCHEMA,
        "contract": RESIDENT_AMBIENT_LEARNING_CONSOLIDATION_CONTRACT,
        "transition_evidence_id": f"ls4.ambient.transition.{_sha256(identity)[7:31]}",
        "source_learning_session_id": str(left_provenance["session_id"]),
        "source_learning_provenance_hash": str(left_provenance.get("provenance_hash", "")),
        "source_before_evidence_id": str(left["evidence_id"]),
        "source_before_evidence_hash": str(left["evidence_hash"]),
        "source_after_evidence_id": str(right["evidence_id"]),
        "source_after_evidence_hash": str(right["evidence_hash"]),
        "source_before_recorded_at_ms": int(left.get("recorded_at_ms", 0) or 0),
        "source_after_recorded_at_ms": int(right.get("recorded_at_ms", 0) or 0),
        "application_scope": _normalize_executable(left["foreground_identity"].get("process_executable")),
        "exact_foreground_continuity_proven": True,
        "foreground_hwnd_used_for_within_session_continuity_only": True,
        "foreground_hwnd_used_as_cross_session_identity": False,
        "support_shape": support_shape,
        "transition_support_signature_hash": signature_hash,
        "artifact_hash_changed": artifact_hash_changed,
        "visual_change_observed": visual_change,
        "changed_pixel_count": changed_count,
        "compared_pixel_count": compared,
        "changed_pixel_ratio": changed_ratio,
        "changed_bbox": changed_bbox,
        "changed_support_tiles": tiles,
        "changed_support_tile_count": len(tiles),
        "human_demonstration_claimed": False,
        "human_input_causal_attribution_claimed": False,
        "semantic_state_inferred": False,
        "semantic_effect_inferred": False,
        "capability_candidate_formed": False,
        "registry_mutated": False,
        "blueprint_materialized": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "input_observed": False,
        "input_dispatched": False,
    }
    result["transition_hash"] = _sha256(result)
    return result


def validate_ambient_transition(payload: Mapping[str, Any]) -> dict[str, Any]:
    data = deepcopy(dict(payload))
    if data.get("schema") != AMBIENT_TRANSITION_SCHEMA or data.get("contract") != RESIDENT_AMBIENT_LEARNING_CONSOLIDATION_CONTRACT:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_TRANSITION_CONTRACT_INVALID")
    expected = str(data.get("transition_hash", ""))
    body = deepcopy(data)
    body.pop("transition_hash", None)
    if _sha256(body) != expected:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_TRANSITION_HASH_MISMATCH")
    if data.get("exact_foreground_continuity_proven") is not True:
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_TRANSITION_FOREGROUND_CONTINUITY_REQUIRED")
    for field in (
        "human_demonstration_claimed", "human_input_causal_attribution_claimed", "semantic_state_inferred",
        "semantic_effect_inferred", "capability_candidate_formed", "registry_mutated", "blueprint_materialized",
        "runtime_plan_constructed", "runner_invoked", "capture_owned", "input_observed", "input_dispatched",
    ):
        if data.get(field) is not False:
            raise ResidentAmbientLearningEvidenceConsolidationError(f"LS4_TRANSITION_AUTHORITY_FENCE_INVALID:{field}")
    if str(data.get("transition_support_signature_hash", "")) != _sha256(data.get("support_shape", {})):
        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_TRANSITION_SIGNATURE_MISMATCH")
    return data


class ResidentAmbientLearningEvidenceConsolidationService:
    def __init__(
        self,
        root: str | Path,
        *,
        ambient_observation_repository_root: str | Path,
        now_ms: Any | None = None,
        poll_interval_ms: int = DEFAULT_POLL_INTERVAL_MS,
        grounding_review_bridge: Any | None = None,
    ) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.observation_repository_root = Path(ambient_observation_repository_root).expanduser().resolve(strict=False)
        self.transitions_dir = self.root / "transitions"
        self.patterns_dir = self.root / "stable_patterns"
        self.state_path = self.root / "ambient_learning_consolidation_state_v1.json"
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._poll_interval_ms = max(MIN_POLL_INTERVAL_MS, int(poll_interval_ms))
        self._grounding_review_bridge = grounding_review_bridge
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self.root.mkdir(parents=True, exist_ok=True)
        self.transitions_dir.mkdir(parents=True, exist_ok=True)
        self.patterns_dir.mkdir(parents=True, exist_ok=True)
        if not self.state_path.exists():
            self._write_state({
                "schema": STATE_SCHEMA,
                "contract": RESIDENT_AMBIENT_LEARNING_CONSOLIDATION_CONTRACT,
                "revision": 0,
                "observations": [],
                "transitions": [],
                "stable_patterns": [],
                "recent_residuals": [],
                "last_error": "",
            })
        else:
            self._load_state()

    def _load_state(self) -> dict[str, Any]:
        state = _read_json(self.state_path, code="LS4_STATE_READ_FAILED")
        if state.get("schema") != STATE_SCHEMA or state.get("contract") != RESIDENT_AMBIENT_LEARNING_CONSOLIDATION_CONTRACT:
            raise ResidentAmbientLearningEvidenceConsolidationError("LS4_STATE_CONTRACT_INVALID")
        for key in ("observations", "transitions", "stable_patterns", "recent_residuals"):
            if not isinstance(state.get(key), list):
                raise ResidentAmbientLearningEvidenceConsolidationError(f"LS4_STATE_COLLECTION_INVALID:{key}")
        return state

    def _write_state(self, state: Mapping[str, Any]) -> None:
        _atomic_write_json(self.state_path, state)

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._wake.clear()
            self._thread = threading.Thread(target=self._loop, name="koyori-ambient-learning-consolidator", daemon=True)
            self._thread.start()
        self.poke()

    def poke(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(self._poll_interval_ms / 1000.0)
            self._wake.clear()
            if self._stop.is_set():
                return
            try:
                self.process_pending_once()
            except Exception as exc:
                with self._lock:
                    state = self._load_state()
                    state["revision"] = int(state["revision"]) + 1
                    state["last_error"] = f"{type(exc).__name__}:{exc}"
                    self._write_state(state)

    def close(self, *, timeout_s: float = 0.5) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(max(0.0, float(timeout_s)))
        self._thread = None

    def _sample_path(self, evidence_hash: str) -> Path:
        digest = str(evidence_hash).removeprefix("sha256:")
        return self.observation_repository_root / "samples" / f"{digest}.json"

    def _load_observation(self, entry: Mapping[str, Any]) -> dict[str, Any]:
        sample = _read_json(Path(str(entry["sample_path"])), code="LS4_AMBIENT_SOURCE_READ_FAILED")
        validated = _validate_sample(sample, repository_root=self.observation_repository_root)
        if str(validated["evidence_hash"]) != str(entry["evidence_hash"]):
            raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AMBIENT_STATE_SOURCE_HASH_MISMATCH")
        return validated

    def enqueue_ambient_observation_receipt(
        self, receipt: Mapping[str, Any], *, learning_provenance: Mapping[str, Any]
    ) -> dict[str, Any]:
        normalized = normalize_grounding_review_provenance(learning_provenance)
        if normalized["learning_origin"] != LEARNING_MODE_AUTONOMOUS_AMBIENT:
            raise ResidentAmbientLearningEvidenceConsolidationError("LS4_AUTONOMOUS_AMBIENT_PROVENANCE_REQUIRED")
        item = deepcopy(dict(receipt))
        if item.get("human_demonstration_claimed") is not False:
            raise ResidentAmbientLearningEvidenceConsolidationError("LS4_HUMAN_DEMONSTRATION_CLAIM_FORBIDDEN")
        evidence_hash = str(item.get("evidence_hash", ""))
        if not evidence_hash.startswith("sha256:") or len(evidence_hash) != 71:
            raise ResidentAmbientLearningEvidenceConsolidationError("LS4_RECEIPT_EVIDENCE_HASH_INVALID")
        sample_path = self._sample_path(evidence_hash)
        sample = _validate_sample(_read_json(sample_path, code="LS4_AMBIENT_SOURCE_MISSING"), repository_root=self.observation_repository_root)
        if str(sample["evidence_hash"]) != evidence_hash:
            raise ResidentAmbientLearningEvidenceConsolidationError("LS4_RECEIPT_SAMPLE_HASH_MISMATCH")
        if str(sample["learning_session_provenance"].get("provenance_hash", "")) != str(learning_provenance.get("provenance_hash", "")):
            raise ResidentAmbientLearningEvidenceConsolidationError("LS4_RECEIPT_PROVENANCE_HASH_MISMATCH")
        foreground = dict(sample["foreground_identity"])
        entry = {
            "evidence_id": str(sample["evidence_id"]),
            "evidence_hash": evidence_hash,
            "sample_path": str(sample_path),
            "recorded_at_ms": int(sample.get("recorded_at_ms", 0) or 0),
            "learning_session_id": str(normalized["session_id"]),
            "learning_provenance_hash": str(learning_provenance.get("provenance_hash", "")),
            "purpose": str(normalized["purpose"]),
            "semantic_review_eligible": bool(normalized["semantic_review_eligible"]),
            "foreground_hwnd": int(foreground.get("hwnd", 0) or 0),
            "foreground_process_id": int(foreground.get("process_id", 0) or 0),
            "application_scope": _normalize_executable(foreground.get("process_executable")),
            "processed_as_after_observation": False,
        }
        with self._lock:
            state = self._load_state()
            existing = next((value for value in state["observations"] if value.get("evidence_hash") == evidence_hash), None)
            if existing is not None:
                return deepcopy(existing)
            if len(state["observations"]) >= MAX_OBSERVATIONS:
                raise ResidentAmbientLearningEvidenceConsolidationError("LS4_OBSERVATION_LIMIT_EXCEEDED")
            state["observations"].append(entry)
            state["revision"] = int(state["revision"]) + 1
            state["last_error"] = ""
            self._write_state(state)
        self.poke()
        return deepcopy(entry)

    def _persist_transition(self, transition: Mapping[str, Any]) -> Path:
        validated = validate_ambient_transition(transition)
        path = self.transitions_dir / f"{str(validated['transition_hash']).removeprefix('sha256:')}.json"
        if not path.exists():
            _atomic_write_json(path, validated)
        return path

    def _stable_pattern_payload(self, *, signature: str, application_scope: str, transitions: list[dict[str, Any]]) -> dict[str, Any]:
        by_session: dict[str, list[dict[str, Any]]] = {}
        for transition in transitions:
            by_session.setdefault(str(transition["source_learning_session_id"]), []).append(transition)
        session_ids = sorted(by_session)
        member_options = []
        for session_id in session_ids:
            options = sorted(
                [
                    {
                        "transition_evidence_id": str(item["transition_evidence_id"]),
                        "transition_hash": str(item["transition_hash"]),
                        "source_before_evidence_hash": str(item["source_before_evidence_hash"]),
                        "source_after_evidence_hash": str(item["source_after_evidence_hash"]),
                    }
                    for item in by_session[session_id]
                ],
                key=lambda value: value["transition_hash"],
            )
            member_options.append({
                "source_learning_session_id": session_id,
                "transition_options": options,
                "transition_option_count": len(options),
                "within_session_transition_identity_ambiguous": len(options) > 1,
            })
        provenance_by_session: dict[str, str] = {}
        for transition in transitions:
            session_id = str(transition["source_learning_session_id"])
            provenance_hash = str(transition.get("source_learning_provenance_hash", "") or "")
            existing = provenance_by_session.setdefault(session_id, provenance_hash)
            if existing != provenance_hash:
                raise ResidentAmbientLearningEvidenceConsolidationError("LS4_STABLE_PATTERN_SESSION_PROVENANCE_MISMATCH")
        identity = {
            "transition_support_signature_hash": signature,
            "application_scope": application_scope,
        }
        payload = {
            "schema": AMBIENT_STABLE_PATTERN_SCHEMA,
            "contract": RESIDENT_AMBIENT_LEARNING_CONSOLIDATION_CONTRACT,
            "stable_pattern_candidate_id": f"ls4.ambient.pattern.{_sha256(identity)[7:31]}",
            "transition_support_signature_hash": signature,
            "application_scope": application_scope,
            "distinct_learning_session_count": len(session_ids),
            "source_learning_session_ids": session_ids,
            "source_learning_provenance_hashes": [provenance_by_session[session_id] for session_id in session_ids],
            "learning_origin": LEARNING_MODE_AUTONOMOUS_AMBIENT,
            "purpose": LEARNING_PURPOSE_PRODUCT,
            "semantic_review_eligible": True,
            "session_member_options": member_options,
            "total_transition_option_count": sum(item["transition_option_count"] for item in member_options),
            "within_session_transition_identity_ambiguous": any(item["within_session_transition_identity_ambiguous"] for item in member_options),
            "minimum_three_independent_sessions_proven": len(session_ids) >= MIN_STABLE_INDEPENDENT_SESSIONS,
            "human_demonstration_claimed": False,
            "ambient_recurrence_evidence_only": True,
            "transition_support_signature_is_semantic_identity": False,
            "causal_attribution_claimed": False,
            "semantic_grounding_performed": False,
            "semantic_label_inferred": False,
            "semantic_effect_inferred": False,
            "capability_candidate_formed": False,
            "grounding_review_submitted": False,
            "grounding_review_bridge_available": self._grounding_review_bridge is not None,
            "registry_mutated": False,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_owned": False,
            "input_observed": False,
            "input_dispatched": False,
        }
        payload["pattern_hash"] = _sha256(payload)
        return payload

    @observe_background_work('resident_ambient_learning_evidence_consolidation.ResidentAmbientLearningEvidenceConsolidationService.process_pending_once', counter='')
    def process_pending_once(self) -> dict[str, Any]:
        made_transitions = 0
        made_patterns = 0
        updated_patterns = 0
        residuals = 0
        with self._lock:
            state = self._load_state()
            observations = sorted(
                list(state["observations"]),
                key=lambda item: (str(item.get("learning_session_id", "")), str(item.get("application_scope", "")), int(item.get("recorded_at_ms", 0)), str(item.get("evidence_hash", ""))),
            )
            existing_pairs = {
                (str(item.get("before_evidence_hash", "")), str(item.get("after_evidence_hash", "")))
                for item in state["transitions"]
            }
        groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for entry in observations:
            groups.setdefault((str(entry["learning_session_id"]), str(entry["application_scope"])), []).append(entry)
        new_transition_entries: list[dict[str, Any]] = []
        new_residuals: list[dict[str, Any]] = []
        for (_session, _scope), items in sorted(groups.items()):
            items.sort(key=lambda value: (int(value["recorded_at_ms"]), str(value["evidence_hash"])))
            for before_entry, after_entry in zip(items, items[1:]):
                pair = (str(before_entry["evidence_hash"]), str(after_entry["evidence_hash"]))
                if pair in existing_pairs:
                    continue
                before = self._load_observation(before_entry)
                after = self._load_observation(after_entry)
                if not _same_exact_foreground(before, after):
                    new_residuals.append({
                        "reason": "EXACT_FOREGROUND_CONTINUITY_NOT_PROVEN",
                        "before_evidence_hash": pair[0],
                        "after_evidence_hash": pair[1],
                        "learning_session_id": str(before_entry["learning_session_id"]),
                        "application_scope": str(before_entry["application_scope"]),
                    })
                    residuals += 1
                    continue
                transition = project_ambient_observation_transition(before, after, repository_root=self.observation_repository_root)
                path = self._persist_transition(transition)
                new_transition_entries.append({
                    "transition_evidence_id": str(transition["transition_evidence_id"]),
                    "transition_hash": str(transition["transition_hash"]),
                    "transition_path": str(path),
                    "before_evidence_hash": pair[0],
                    "after_evidence_hash": pair[1],
                    "learning_session_id": str(transition["source_learning_session_id"]),
                    "application_scope": str(transition["application_scope"]),
                    "transition_support_signature_hash": str(transition["transition_support_signature_hash"]),
                    "visual_change_observed": bool(transition["visual_change_observed"]),
                    "semantic_review_eligible": bool(before_entry.get("semantic_review_eligible") and after_entry.get("semantic_review_eligible")),
                    "source_learning_provenance_hash": str(before_entry.get("learning_provenance_hash", "") or ""),
                })
                existing_pairs.add(pair)
                made_transitions += 1
        with self._lock:
            state = self._load_state()
            if new_transition_entries:
                if len(state["transitions"]) + len(new_transition_entries) > MAX_TRANSITIONS:
                    raise ResidentAmbientLearningEvidenceConsolidationError("LS4_TRANSITION_LIMIT_EXCEEDED")
                state["transitions"].extend(new_transition_entries)
            if new_residuals:
                residual_list = list(state.get("recent_residuals", []) or []) + new_residuals
                state["recent_residuals"] = residual_list[-MAX_RECENT_RESIDUALS:]
            if new_transition_entries or new_residuals:
                state["revision"] = int(state["revision"]) + 1
                state["last_error"] = ""
                self._write_state(state)
            transition_entries = list(state["transitions"])

        groups_by_signature: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for entry in transition_entries:
            if entry.get("visual_change_observed") is not True or entry.get("semantic_review_eligible") is not True:
                continue
            groups_by_signature.setdefault(
                (str(entry["application_scope"]), str(entry["transition_support_signature_hash"])), []
            ).append(entry)

        pattern_updates: list[dict[str, Any]] = []
        for (scope, signature), entries in sorted(groups_by_signature.items()):
            session_ids = {str(item["learning_session_id"]) for item in entries}
            if len(session_ids) < MIN_STABLE_INDEPENDENT_SESSIONS:
                continue
            transitions = [
                validate_ambient_transition(_read_json(Path(str(item["transition_path"])), code="LS4_TRANSITION_READ_FAILED"))
                for item in entries
            ]
            pattern = self._stable_pattern_payload(signature=signature, application_scope=scope, transitions=transitions)
            path = self.patterns_dir / f"{str(pattern['pattern_hash']).removeprefix('sha256:')}.json"
            if not path.exists():
                _atomic_write_json(path, pattern)
            summary = {
                "stable_pattern_candidate_id": str(pattern["stable_pattern_candidate_id"]),
                "pattern_hash": str(pattern["pattern_hash"]),
                "pattern_path": str(path),
                "transition_support_signature_hash": signature,
                "application_scope": scope,
                "distinct_learning_session_count": int(pattern["distinct_learning_session_count"]),
                "total_transition_option_count": int(pattern["total_transition_option_count"]),
                "within_session_transition_identity_ambiguous": bool(pattern["within_session_transition_identity_ambiguous"]),
                "grounding_review_submitted": False,
                "grounding_review_request_id": "",
            }
            bridge = self._grounding_review_bridge
            if bridge is not None:
                review_request = bridge.enqueue_stable_pattern(pattern)
                summary["grounding_review_submitted"] = True
                summary["grounding_review_request_id"] = str(review_request.get("request_id", "") or "")
            pattern_updates.append(summary)

        with self._lock:
            state = self._load_state()
            for summary in pattern_updates:
                existing_index = next((i for i, item in enumerate(state["stable_patterns"]) if item.get("stable_pattern_candidate_id") == summary["stable_pattern_candidate_id"]), None)
                if existing_index is None:
                    if len(state["stable_patterns"]) >= MAX_STABLE_PATTERNS:
                        raise ResidentAmbientLearningEvidenceConsolidationError("LS4_STABLE_PATTERN_LIMIT_EXCEEDED")
                    state["stable_patterns"].append(summary)
                    made_patterns += 1
                elif str(state["stable_patterns"][existing_index].get("pattern_hash", "")) != str(summary["pattern_hash"]):
                    state["stable_patterns"][existing_index] = summary
                    updated_patterns += 1
            if made_transitions or made_patterns or updated_patterns or residuals:
                state["revision"] = int(state["revision"]) + 1
                state["last_error"] = ""
                self._write_state(state)
        return {
            "materialized_transition_count": made_transitions,
            "materialized_stable_pattern_count": made_patterns,
            "updated_stable_pattern_count": updated_patterns,
            "continuity_residual_count": residuals,
            "status": self.status(),
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            state = self._load_state()
            product_observations = sum(str(item.get("purpose", "")) == LEARNING_PURPOSE_PRODUCT for item in state["observations"])
            change_transitions = sum(item.get("visual_change_observed") is True for item in state["transitions"])
            return {
                "schema": RESIDENT_AMBIENT_LEARNING_CONSOLIDATION_SCHEMA,
                "contract": RESIDENT_AMBIENT_LEARNING_CONSOLIDATION_CONTRACT,
                "running": bool(self._thread is not None and self._thread.is_alive()),
                "observation_count": len(state["observations"]),
                "product_observation_count": int(product_observations),
                "transition_count": len(state["transitions"]),
                "visual_change_transition_count": int(change_transitions),
                "stable_pattern_count": len(state["stable_patterns"]),
                "stable_patterns": deepcopy(list(state["stable_patterns"])),
                "recent_continuity_residuals": deepcopy(list(state.get("recent_residuals", []) or [])),
                "last_error": str(state.get("last_error", "") or ""),
                "minimum_independent_sessions_for_stable_pattern": MIN_STABLE_INDEPENDENT_SESSIONS,
                "ambient_observation_only": True,
                "human_demonstration_synthesized": False,
                "cross_session_hwnd_identity_used": False,
                "support_signature_is_semantic_identity": False,
                "causal_attribution_claimed": False,
                "semantic_grounding_performed": False,
                "grounding_review_bridge_available": self._grounding_review_bridge is not None,
                "grounding_review_submitted_pattern_count": sum(bool(item.get("grounding_review_submitted")) for item in state["stable_patterns"]),
                "capability_candidate_formed": False,
                "registry_authority": False,
                "blueprint_authority": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "capture_authority": False,
                "input_observation_authority": False,
                "input_dispatch_authority": False,
                "model_authority": False,
                "semantic_truth_authority": False,
            }


__all__ = [
    "AMBIENT_STABLE_PATTERN_SCHEMA",
    "AMBIENT_TRANSITION_SCHEMA",
    "RESIDENT_AMBIENT_LEARNING_CONSOLIDATION_CONTRACT",
    "RESIDENT_AMBIENT_LEARNING_CONSOLIDATION_SCHEMA",
    "ResidentAmbientLearningEvidenceConsolidationError",
    "ResidentAmbientLearningEvidenceConsolidationService",
    "project_ambient_observation_transition",
    "validate_ambient_transition",
]
