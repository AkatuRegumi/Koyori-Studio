from __future__ import annotations

"""GT3 failure-inspection -> Training Workbench correction bridge.

GT3 does not create a teaching-specific editor, capture path, model path, or
runtime.  It freezes the *exact detached visual artifact already used by GT2*
into the existing Layer 5A AnnotationProject format, projects the GT2 observer /
grounding diagnostics into a bounded inspection manifest + HardSample metadata,
and lets the existing Replay Review Workbench perform ordinary manual bbox
correction.

A human correction is emitted as typed, provenance-bearing evidence.  The
correction is not model/capability/strategy truth and has no promotion or
execution authority.  When the bridge is hosted by Resident, the same evidence
reference can be recorded on the active GT1 TeachingSession; GT4 may later
re-observe and verify it.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Any, Callable, Mapping, Sequence

from automation_studio.guided_teaching_visual_perception_probe import (
    GUIDED_TEACHING_VISUAL_PROBE_CONTRACT,
    GUIDED_TEACHING_VISUAL_PROBE_SCHEMA,
    PROBE_FAILED,
    PROBE_GROUNDED,
    PROBE_NOT_RECOGNIZED,
    PROBE_RECOGNIZED_NOT_GROUNDED,
)
from automation_studio.teaching_session import (
    STATE_ACTIVE,
    STATE_AWAITING_CORRECTION,
    STATE_DIAGNOSING,
    TeachingSessionError,
    TeachingSessionService,
)
from automation_studio.training_dataset_project import (
    AnnotationProjectStore,
    SplitConfig,
    TrainingDatasetProjectError,
)


GUIDED_TEACHING_FAILURE_INSPECTION_SCHEMA = "guided_teaching_failure_inspection_v0_1"
GUIDED_TEACHING_FAILURE_INSPECTION_CONTRACT = (
    "exact_gt2_failed_detached_visual_artifact_to_existing_layer5a_annotation_project_and_layer5b_replay_review_"
    "workbench_with_observer_confidence_candidate_and_grounding_gate_diagnostics_human_bbox_correction_to_typed_"
    "provenance_evidence_only_no_recapture_no_model_inference_no_runtimeplan_no_runner_no_input_no_shell_no_mcp_"
    "no_blueprint_mutation_no_model_strategy_or_capability_promotion_v0_1"
)
GUIDED_TEACHING_CORRECTION_EVIDENCE_SCHEMA = "guided_teaching_human_correction_evidence_v0_1"
GUIDED_TEACHING_CORRECTION_EVIDENCE_CONTRACT = (
    "human_confirmed_single_visual_target_bbox_from_exact_gt3_failure_inspection_annotation_project_revision_"
    "provenance_evidence_only_requires_gt4_reobserve_verify_before_any_learning_candidate_v0_1"
)

INSPECTION_MANIFEST_FILENAME = "guided_teaching_failure_inspection.json"
CORRECTION_EVIDENCE_FILENAME = "guided_teaching_human_correction_evidence.json"
PROJECT_DIRNAME = "annotation_project"
SUPPORTED_INSPECTION_OUTCOMES = frozenset(
    {PROBE_NOT_RECOGNIZED, PROBE_RECOGNIZED_NOT_GROUNDED, PROBE_FAILED}
)
MAX_SOURCE_ARTIFACT_BYTES = 32 * 1024 * 1024
MAX_EVIDENCE_REFS = 64

NowMs = Callable[[], int]


class GuidedTeachingFailureInspectionError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_bytes(payload: bytes) -> str:
    return "sha256:" + sha256(payload).hexdigest()


def _semantic_hash(payload: Mapping[str, Any], *, exclude: Sequence[str] = ()) -> str:
    excluded = set(exclude)
    canonical = {str(key): deepcopy(value) for key, value in payload.items() if str(key) not in excluded}
    return _sha256_bytes(_canonical_json(canonical).encode("utf-8"))


def _stable_id(prefix: str, payload: Any) -> str:
    digest = sha256(_canonical_json(payload).encode("utf-8")).hexdigest()
    return f"{prefix}.{digest[:24]}"


def _text(value: Any, *, code: str, allow_empty: bool = False, max_chars: int = 2048) -> str:
    result = str(value or "").strip()
    if not result and allow_empty:
        return ""
    if not result or len(result) > max_chars or any(ord(ch) < 32 for ch in result):
        raise GuidedTeachingFailureInspectionError(code)
    return result


def _refs(values: Any) -> tuple[str, ...]:
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes, bytearray)):
        raise GuidedTeachingFailureInspectionError("GT3_EVIDENCE_REFS_INVALID")
    if len(values) > MAX_EVIDENCE_REFS:
        raise GuidedTeachingFailureInspectionError("GT3_EVIDENCE_REFS_LIMIT")
    result: list[str] = []
    for raw in values:
        ref = _text(raw, code="GT3_EVIDENCE_REF_INVALID")
        if ref not in result:
            result.append(ref)
    return tuple(result)


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        temp_path = None
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _load_json(path: Path, *, code: str) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GuidedTeachingFailureInspectionError(code) from exc
    if not isinstance(raw, Mapping):
        raise GuidedTeachingFailureInspectionError(code)
    return dict(raw)


def _bounded_path(root: Path, bundle_id: str) -> Path:
    identifier = _text(bundle_id, code="GT3_BUNDLE_ID_INVALID", max_chars=256)
    candidate = (root / identifier).resolve(strict=False)
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise GuidedTeachingFailureInspectionError("GT3_BUNDLE_PATH_ESCAPE") from exc
    return candidate


def _probe_result_ref(probe_result: Mapping[str, Any]) -> str:
    direct = str(probe_result.get("probe_result_ref", "") or "").strip()
    if direct:
        return _text(direct, code="GT3_PROBE_RESULT_REF_INVALID")
    refs = _refs(probe_result.get("evidence_refs", []))
    if not refs:
        raise GuidedTeachingFailureInspectionError("GT3_PROBE_RESULT_REF_MISSING")
    return refs[-1]


def _validate_probe_result(probe_result: Mapping[str, Any]) -> tuple[str, str, tuple[str, ...]]:
    if not isinstance(probe_result, Mapping):
        raise GuidedTeachingFailureInspectionError("GT3_PROBE_RESULT_OBJECT_REQUIRED")
    if str(probe_result.get("schema", "")) != GUIDED_TEACHING_VISUAL_PROBE_SCHEMA:
        raise GuidedTeachingFailureInspectionError("GT3_PROBE_SCHEMA_UNSUPPORTED")
    if str(probe_result.get("contract", "")) != GUIDED_TEACHING_VISUAL_PROBE_CONTRACT:
        raise GuidedTeachingFailureInspectionError("GT3_PROBE_CONTRACT_UNSUPPORTED")
    outcome = _text(probe_result.get("outcome"), code="GT3_PROBE_OUTCOME_REQUIRED")
    if outcome == PROBE_GROUNDED:
        raise GuidedTeachingFailureInspectionError("GT3_PROBE_ALREADY_GROUNDED")
    if outcome not in SUPPORTED_INSPECTION_OUTCOMES:
        raise GuidedTeachingFailureInspectionError("GT3_PROBE_OUTCOME_UNSUPPORTED")
    return outcome, _probe_result_ref(probe_result), _refs(probe_result.get("evidence_refs", []))


def _diagnosis_for_probe(probe_result: Mapping[str, Any]) -> tuple[str, str, str]:
    outcome = str(probe_result.get("outcome", "") or "")
    reason = str(probe_result.get("reason", "") or "GT3_VISUAL_PROBE_FAILURE")
    if outcome == PROBE_NOT_RECOGNIZED:
        return (
            "observation_miss",
            reason,
            "The exact GT2 observer result did not recognize the reference target in the fresh visual artifact.",
        )
    if outcome == PROBE_RECOGNIZED_NOT_GROUNDED:
        return (
            "grounding_mismatch",
            reason,
            "The reference target was recognized, but GT2 could not prove the screen-space grounding required for action.",
        )
    return (
        "observation_miss",
        reason,
        "GT2 could not produce an inspectable successful visual recognition/grounding result.",
    )


def _session_snapshot(teaching: TeachingSessionService, session_id: str, expected_revision: int | None) -> dict[str, Any]:
    snapshot = teaching.snapshot(session_id=session_id)
    if not bool(snapshot.get("found", False)):
        raise GuidedTeachingFailureInspectionError("GT3_TEACHING_SESSION_NOT_FOUND")
    session = dict(snapshot.get("session") or {})
    if bool(session.get("terminal", False)):
        raise GuidedTeachingFailureInspectionError("GT3_TEACHING_SESSION_TERMINAL")
    if expected_revision is not None:
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise GuidedTeachingFailureInspectionError("GT3_EXPECTED_SESSION_REVISION_INVALID")
        observed = int(session.get("session_revision", -1))
        if observed != expected_revision:
            raise GuidedTeachingFailureInspectionError(
                f"GT3_SESSION_REVISION_CONFLICT:expected={expected_revision}:observed={observed}"
            )
    return session


def _attempt_ref(session: Mapping[str, Any], probe_result_ref: str) -> str:
    for raw in reversed(list(session.get("attempts", []) or [])):
        if not isinstance(raw, Mapping):
            continue
        if str(raw.get("result_ref", "") or "") == probe_result_ref:
            return _text(raw.get("attempt_id"), code="GT3_ATTEMPT_ID_INVALID")
    raise GuidedTeachingFailureInspectionError("GT3_PROBE_ATTEMPT_NOT_FOUND")


def _inspectable_source(probe_result: Mapping[str, Any]) -> dict[str, Any] | None:
    raw = probe_result.get("inspection_source")
    if not isinstance(raw, Mapping):
        return None
    artifact_path = str(raw.get("artifact_path", "") or "").strip()
    artifact_sha256 = str(raw.get("artifact_sha256", "") or "").strip().lower()
    if not artifact_path or not artifact_sha256:
        return None
    return dict(raw)


def _read_verified_artifact(source: Mapping[str, Any]) -> tuple[Path, bytes, str]:
    path = Path(_text(source.get("artifact_path"), code="GT3_SOURCE_ARTIFACT_PATH_REQUIRED")).expanduser().resolve(strict=False)
    try:
        stat = path.stat()
        payload = path.read_bytes()
    except OSError as exc:
        raise GuidedTeachingFailureInspectionError("GT3_SOURCE_ARTIFACT_UNAVAILABLE") from exc
    if not path.is_file() or stat.st_size <= 0 or stat.st_size > MAX_SOURCE_ARTIFACT_BYTES:
        raise GuidedTeachingFailureInspectionError("GT3_SOURCE_ARTIFACT_SIZE_INVALID")
    expected = _text(source.get("artifact_sha256"), code="GT3_SOURCE_ARTIFACT_HASH_REQUIRED").lower()
    if not expected.startswith("sha256:"):
        expected = "sha256:" + expected
    actual = _sha256_bytes(payload)
    if actual != expected:
        raise GuidedTeachingFailureInspectionError("GT3_SOURCE_ARTIFACT_HASH_MISMATCH")
    suffix = str(source.get("artifact_suffix", "") or path.suffix or ".png").strip().lower()
    if not suffix.startswith("."):
        suffix = "." + suffix
    return path, payload, suffix


def _manifest_hash(payload: Mapping[str, Any]) -> str:
    return _semantic_hash(payload, exclude=("bundle_hash", "created_at_ms"))


def _load_bundle_manifest(bundle_root: Path) -> dict[str, Any]:
    manifest = _load_json(bundle_root / INSPECTION_MANIFEST_FILENAME, code="GT3_INSPECTION_MANIFEST_UNAVAILABLE")
    if str(manifest.get("schema", "")) != GUIDED_TEACHING_FAILURE_INSPECTION_SCHEMA:
        raise GuidedTeachingFailureInspectionError("GT3_INSPECTION_SCHEMA_UNSUPPORTED")
    if str(manifest.get("contract", "")) != GUIDED_TEACHING_FAILURE_INSPECTION_CONTRACT:
        raise GuidedTeachingFailureInspectionError("GT3_INSPECTION_CONTRACT_UNSUPPORTED")
    observed_hash = str(manifest.get("bundle_hash", "") or "")
    if observed_hash != _manifest_hash(manifest):
        raise GuidedTeachingFailureInspectionError("GT3_INSPECTION_MANIFEST_HASH_MISMATCH")
    return manifest


def create_human_correction_evidence(
    bundle_root: str | Path,
    *,
    expected_project_revision: int | None = None,
    now_ms: NowMs | None = None,
) -> dict[str, Any]:
    """Freeze one unambiguous human bbox correction as typed evidence.

    This helper is intentionally independent from Resident/TeachingSession so the
    existing standalone Replay Review Workbench can write correction evidence
    without becoming a Resident execution/control client.  The hosted bridge may
    subsequently record the evidence reference on the process-local GT1 session.
    """

    root = Path(bundle_root).expanduser().resolve(strict=False)
    manifest = _load_bundle_manifest(root)
    project_root = (root / PROJECT_DIRNAME).resolve(strict=False)
    store = AnnotationProjectStore(project_root)
    project = store.load(verify_frame_files=True)
    if expected_project_revision is not None:
        if isinstance(expected_project_revision, bool) or not isinstance(expected_project_revision, int) or expected_project_revision < 0:
            raise GuidedTeachingFailureInspectionError("GT3_EXPECTED_PROJECT_REVISION_INVALID")
        if project.revision != expected_project_revision:
            raise GuidedTeachingFailureInspectionError(
                f"GT3_PROJECT_REVISION_CONFLICT:expected={expected_project_revision}:observed={project.revision}"
            )
    source_frame_id = _text(manifest.get("frame_id"), code="GT3_INSPECTION_FRAME_ID_INVALID")
    candidates = [
        item
        for item in project.annotations
        if item.frame_id == source_frame_id
        and item.review_status == "confirmed"
        and item.source in {"manual_keyframe", "review_corrected"}
    ]
    if not candidates:
        raise GuidedTeachingFailureInspectionError("GT3_HUMAN_CORRECTION_REQUIRED")
    if len(candidates) != 1:
        raise GuidedTeachingFailureInspectionError("GT3_HUMAN_CORRECTION_AMBIGUOUS")
    annotation = candidates[0]
    frame = next((item for item in project.frames if item.frame_id == source_frame_id), None)
    if frame is None:
        raise GuidedTeachingFailureInspectionError("GT3_INSPECTION_FRAME_MISSING")
    class_name = next((item.name for item in project.classes if item.class_id == annotation.class_id), "")
    if not class_name:
        raise GuidedTeachingFailureInspectionError("GT3_CORRECTION_CLASS_UNRESOLVED")

    evidence_payload = {
        "schema": GUIDED_TEACHING_CORRECTION_EVIDENCE_SCHEMA,
        "contract": GUIDED_TEACHING_CORRECTION_EVIDENCE_CONTRACT,
        "bundle_id": manifest["bundle_id"],
        "session_id": manifest["session_id"],
        "source_attempt_ref": manifest["source_attempt_ref"],
        "probe_result_ref": manifest["probe_result_ref"],
        "source_evidence_refs": list(manifest.get("evidence_refs", [])),
        "project_id": project.project_id,
        "project_revision": project.revision,
        "project_hash": project.project_hash,
        "frame_id": frame.frame_id,
        "frame_content_sha256": frame.content_sha256,
        "correction_kind": "visual_target_bbox",
        "annotation": {
            "annotation_id": annotation.annotation_id,
            "class_id": annotation.class_id,
            "class_name": class_name,
            "bbox": annotation.bbox.to_dict(),
            "source": annotation.source,
            "review_status": annotation.review_status,
        },
        "human_confirmed": True,
        "requires_reobserve_verification": True,
        "semantic_truth_promotion_authority": False,
        "model_promotion_authority": False,
        "strategy_memory_mutation_authority": False,
        "learned_capability_promotion_authority": False,
        "execution_authority": False,
        "created_at_ms": int((now_ms or (lambda: int(time.time() * 1000)))()),
    }
    evidence_payload["correction_evidence_ref"] = _stable_id(
        "teaching-correction-evidence",
        {key: value for key, value in evidence_payload.items() if key != "created_at_ms"},
    )
    evidence_payload["content_hash"] = _semantic_hash(
        evidence_payload,
        exclude=("content_hash", "created_at_ms"),
    )

    path = root / CORRECTION_EVIDENCE_FILENAME
    if path.is_file():
        existing = _load_json(path, code="GT3_CORRECTION_EVIDENCE_UNREADABLE")
        existing_cmp = {k: v for k, v in existing.items() if k != "created_at_ms"}
        new_cmp = {k: v for k, v in evidence_payload.items() if k != "created_at_ms"}
        if existing_cmp != new_cmp:
            raise GuidedTeachingFailureInspectionError("GT3_CORRECTION_EVIDENCE_CONFLICT")
        return existing
    _atomic_write_json(path, evidence_payload)
    return evidence_payload


@dataclass(frozen=True, slots=True)
class _PreparedInspection:
    bundle_root: Path
    manifest: dict[str, Any]


class GuidedTeachingFailureInspectionBridgeService:
    """Bounded GT3 bridge to existing AnnotationProject / Replay Review Workbench."""

    durable_inspection_bundle = True
    execution_authority = False
    capture_authority = False
    recapture_authority = False
    model_provider_invocation_authority = False
    model_inference_authority = False
    blueprint_mutation_authority = False
    runtime_plan_authority = False
    runner_authority = False
    input_authority = False
    shell_authority = False
    mcp_plugin_execution_authority = False
    model_promotion_authority = False
    strategy_memory_mutation_authority = False
    learning_promotion_authority = False

    def __init__(
        self,
        *,
        teaching_session_service: TeachingSessionService,
        bundle_root: str | Path,
        now_ms: NowMs | None = None,
    ) -> None:
        self._teaching = teaching_session_service
        self._root = Path(bundle_root).expanduser().resolve(strict=False)
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._lock = threading.RLock()

    def status(self) -> dict[str, Any]:
        return {
            "schema": GUIDED_TEACHING_FAILURE_INSPECTION_SCHEMA,
            "contract": GUIDED_TEACHING_FAILURE_INSPECTION_CONTRACT,
            "available": True,
            "bundle_root": str(self._root),
            "uses_existing_annotation_project": True,
            "uses_existing_replay_review_workbench": True,
            "human_correction_is_learning_truth": False,
            "requires_gt4_reobserve_verification": True,
            "registered_correction_bundle_resolution_read_only": True,
            "durable_correction_bundle_resolution_read_only": True,
            "execution_authority": False,
            "capture_authority": False,
            "recapture_authority": False,
            "model_provider_invocation_authority": False,
            "model_inference_authority": False,
            "blueprint_mutation_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
            "mcp_plugin_execution_authority": False,
            "model_promotion_authority": False,
            "strategy_memory_mutation_authority": False,
            "learning_promotion_authority": False,
        }

    def _prepare_bundle(
        self,
        *,
        session_id: str,
        probe_result: Mapping[str, Any],
        session: Mapping[str, Any],
        attempt_ref: str,
        probe_ref: str,
        evidence_refs: tuple[str, ...],
    ) -> _PreparedInspection | None:
        source = _inspectable_source(probe_result)
        if source is None:
            return None
        source_path, payload, suffix = _read_verified_artifact(source)
        source_hash = _sha256_bytes(payload)
        bundle_id = _stable_id(
            "teaching-inspection",
            {
                "session_id": session_id,
                "probe_result_ref": probe_ref,
                "artifact_sha256": source_hash,
            },
        )
        bundle_root = _bounded_path(self._root, bundle_id)
        manifest_path = bundle_root / INSPECTION_MANIFEST_FILENAME
        if manifest_path.is_file():
            manifest = _load_bundle_manifest(bundle_root)
            if manifest.get("session_id") != session_id or manifest.get("probe_result_ref") != probe_ref:
                raise GuidedTeachingFailureInspectionError("GT3_BUNDLE_IDENTITY_CONFLICT")
            return _PreparedInspection(bundle_root=bundle_root, manifest=manifest)

        bundle_root.mkdir(parents=True, exist_ok=False)
        project_root = bundle_root / PROJECT_DIRNAME
        store = AnnotationProjectStore(project_root)
        project = store.create(
            project_id="guided_teaching_failure." + sha256(bundle_id.encode("utf-8")).hexdigest()[:20],
            display_name="Guided Teaching Failure Inspection",
            classes=["target"],
            split=SplitConfig(seed=bundle_id, train=1.0, val=0.0, test=0.0),
            extras={
                "guided_teaching_failure_inspection": True,
                "bundle_id": bundle_id,
                "session_id": session_id,
                "probe_result_ref": probe_ref,
                "source_attempt_ref": attempt_ref,
            },
        )
        imported = store.import_detached_frame(
            payload,
            suffix=suffix,
            source_kind="guided_teaching_failure_evidence",
            source_name=source_path.name,
            extras={
                "source_artifact_id": str(source.get("artifact_id", "") or ""),
                "source_artifact_role": str(source.get("artifact_role", "") or ""),
                "source_frame_manifest": deepcopy(dict(source.get("source_frame_manifest", {}) or {})),
                "probe_result_ref": probe_ref,
                "exact_failed_frame": True,
            },
            expected_revision=project.revision,
        )
        project = imported.project
        frame = imported.frame
        diagnostic = {
            "probe_outcome": str(probe_result.get("outcome", "") or ""),
            "probe_reason": str(probe_result.get("reason", "") or ""),
            "reference": deepcopy(dict(probe_result.get("reference", {}) or {})),
            "scene": deepcopy(dict(probe_result.get("scene", {}) or {})),
            "recognition": deepcopy(dict(probe_result.get("recognition", {}) or {})),
            "grounding": deepcopy(dict(probe_result.get("grounding", {}) or {})),
            "observer": deepcopy(dict(source.get("observer", {}) or {})),
            "candidate_regions": deepcopy(list(source.get("candidate_regions", []) or [])),
            "evidence_refs": list(evidence_refs),
        }
        sample = store.add_hard_sample(
            frame_id=frame.frame_id,
            reason="guided_teaching_probe_failure",
            review_status="pending",
            failure_reason=str(probe_result.get("reason", "") or "GT3_VISUAL_PROBE_FAILURE"),
            metadata=diagnostic,
            expected_revision=project.revision,
        )
        project = store.load(verify_frame_files=True)
        manifest: dict[str, Any] = {
            "schema": GUIDED_TEACHING_FAILURE_INSPECTION_SCHEMA,
            "contract": GUIDED_TEACHING_FAILURE_INSPECTION_CONTRACT,
            "bundle_id": bundle_id,
            "session_id": session_id,
            "session_goal_ref": str(session.get("goal_ref", "") or ""),
            "source_attempt_ref": attempt_ref,
            "probe_result_ref": probe_ref,
            "evidence_refs": list(evidence_refs),
            "probe_outcome": str(probe_result.get("outcome", "") or ""),
            "probe_reason": str(probe_result.get("reason", "") or ""),
            "frame_id": frame.frame_id,
            "frame_content_sha256": frame.content_sha256,
            "source_artifact_id": str(source.get("artifact_id", "") or ""),
            "source_artifact_role": str(source.get("artifact_role", "") or ""),
            "source_artifact_sha256": source_hash,
            "source_frame_manifest": deepcopy(dict(source.get("source_frame_manifest", {}) or {})),
            "project_root": str(project_root.resolve(strict=False)),
            "project_id": project.project_id,
            "project_revision_at_prepare": project.revision,
            "project_hash_at_prepare": project.project_hash,
            "hard_sample_id": sample.hard_sample_id,
            "diagnostic": diagnostic,
            "workbench_module": "automation_studio.ui_qt.guided_teaching_failure_inspection",
            "candidate_is_annotation_truth": False,
            "correction_is_learning_truth": False,
            "requires_gt4_reobserve_verification": True,
            "created_at_ms": int(self._now_ms()),
        }
        manifest["bundle_hash"] = _manifest_hash(manifest)
        _atomic_write_json(manifest_path, manifest)
        return _PreparedInspection(bundle_root=bundle_root, manifest=manifest)

    def _record_diagnosis_and_state(
        self,
        *,
        session_id: str,
        session: Mapping[str, Any],
        attempt_ref: str,
        probe_result: Mapping[str, Any],
        evidence_refs: tuple[str, ...],
        bundle_ref: str = "",
        awaiting_correction: bool,
    ) -> dict[str, Any]:
        failure_kind, reason_code, summary = _diagnosis_for_probe(probe_result)
        current = dict(session)
        existing = [item for item in list(current.get("diagnoses", []) or []) if isinstance(item, Mapping)]
        diagnosis = next((item for item in existing if str(item.get("attempt_ref", "")) == attempt_ref), None)
        if diagnosis is None:
            if str(current.get("state", "")) != STATE_DIAGNOSING:
                current = self._teaching.transition(
                    session_id=session_id,
                    to_state=STATE_DIAGNOSING,
                    reason_code="GT3_FAILURE_INSPECTION_DIAGNOSIS",
                    expected_revision=int(current["session_revision"]),
                )
            diag_refs = tuple((*evidence_refs, bundle_ref)) if bundle_ref else evidence_refs
            current = self._teaching.record_diagnosis(
                session_id=session_id,
                attempt_ref=attempt_ref,
                failure_kind=failure_kind,
                reason_code=reason_code,
                evidence_refs=diag_refs,
                summary=summary,
                expected_revision=int(current["session_revision"]),
            )
        if awaiting_correction and str(current.get("state", "")) != STATE_AWAITING_CORRECTION:
            current = self._teaching.transition(
                session_id=session_id,
                to_state=STATE_AWAITING_CORRECTION,
                reason_code="GT3_EXACT_FAILURE_BUNDLE_READY_FOR_HUMAN_CORRECTION",
                expected_revision=int(current["session_revision"]),
            )
        elif not awaiting_correction and str(current.get("state", "")) == STATE_DIAGNOSING:
            current = self._teaching.transition(
                session_id=session_id,
                to_state=STATE_ACTIVE,
                reason_code="GT3_FAILURE_NOT_CORRECTABLE_IN_WORKBENCH_WITHOUT_SOURCE_FRAME",
                expected_revision=int(current["session_revision"]),
            )
        return current

    def prepare(
        self,
        *,
        session_id: str,
        probe_result: Mapping[str, Any],
        expected_session_revision: int | None = None,
    ) -> dict[str, Any]:
        session_id = _text(session_id, code="GT3_TEACHING_SESSION_ID_REQUIRED", max_chars=512)
        outcome, probe_ref, evidence_refs = _validate_probe_result(probe_result)
        with self._lock:
            session = _session_snapshot(self._teaching, session_id, expected_session_revision)
            attempt_ref = _attempt_ref(session, probe_ref)
            prepared = self._prepare_bundle(
                session_id=session_id,
                probe_result=probe_result,
                session=session,
                attempt_ref=attempt_ref,
                probe_ref=probe_ref,
                evidence_refs=evidence_refs,
            )
            if prepared is None:
                teaching = self._record_diagnosis_and_state(
                    session_id=session_id,
                    session=session,
                    attempt_ref=attempt_ref,
                    probe_result=probe_result,
                    evidence_refs=evidence_refs,
                    awaiting_correction=False,
                )
                return {
                    "schema": GUIDED_TEACHING_FAILURE_INSPECTION_SCHEMA,
                    "contract": GUIDED_TEACHING_FAILURE_INSPECTION_CONTRACT,
                    "ok": False,
                    "outcome": outcome,
                    "reason": "GT3_INSPECTABLE_SOURCE_FRAME_UNAVAILABLE",
                    "correction_available": False,
                    "probe_result_ref": probe_ref,
                    "teaching_session": teaching,
                    **{key: value for key, value in self.status().items() if key.endswith("authority")},
                }
            bundle_ref = f"teaching-inspection-bundle:{prepared.manifest['bundle_hash']}"
            teaching = self._record_diagnosis_and_state(
                session_id=session_id,
                session=session,
                attempt_ref=attempt_ref,
                probe_result=probe_result,
                evidence_refs=evidence_refs,
                bundle_ref=bundle_ref,
                awaiting_correction=True,
            )
            return {
                "schema": GUIDED_TEACHING_FAILURE_INSPECTION_SCHEMA,
                "contract": GUIDED_TEACHING_FAILURE_INSPECTION_CONTRACT,
                "ok": True,
                "outcome": outcome,
                "reason": "GT3_FAILURE_INSPECTION_READY",
                "correction_available": True,
                "bundle_id": prepared.manifest["bundle_id"],
                "bundle_ref": bundle_ref,
                "bundle_root": str(prepared.bundle_root),
                "project_root": prepared.manifest["project_root"],
                "project_revision": prepared.manifest["project_revision_at_prepare"],
                "frame_id": prepared.manifest["frame_id"],
                "probe_result_ref": probe_ref,
                "diagnostic": deepcopy(prepared.manifest["diagnostic"]),
                "workbench": {
                    "module": prepared.manifest["workbench_module"],
                    "bundle_root": str(prepared.bundle_root),
                    "auto_launch": False,
                    "shell_authority_required": False,
                },
                "teaching_session": teaching,
                **{key: value for key, value in self.status().items() if key.endswith("authority")},
            }

    def snapshot(self, *, bundle_id: str) -> dict[str, Any]:
        with self._lock:
            bundle_root = _bounded_path(self._root, bundle_id)
            manifest = _load_bundle_manifest(bundle_root)
            project = AnnotationProjectStore(bundle_root / PROJECT_DIRNAME).load(verify_frame_files=True)
            correction_path = bundle_root / CORRECTION_EVIDENCE_FILENAME
            correction = _load_json(correction_path, code="GT3_CORRECTION_EVIDENCE_UNREADABLE") if correction_path.is_file() else None
            return {
                "schema": GUIDED_TEACHING_FAILURE_INSPECTION_SCHEMA,
                "contract": GUIDED_TEACHING_FAILURE_INSPECTION_CONTRACT,
                "found": True,
                "manifest": manifest,
                "project": {
                    "project_id": project.project_id,
                    "revision": project.revision,
                    "project_hash": project.project_hash,
                    "frame_count": len(project.frames),
                    "annotation_count": len(project.annotations),
                    "hard_sample_count": len(project.hard_samples),
                },
                "human_correction_evidence": correction,
                "execution_authority": False,
            }


    def resolve_durable_correction_bundle(
        self,
        *,
        session_id: str,
        correction_evidence_ref: str,
    ) -> dict[str, Any]:
        """Resolve one durable GT3 correction bundle without live-session state.

        GT6 may finalize the TeachingSession after verified feedback is committed.
        Downstream reviewed consumers therefore need a read-only provenance lookup
        that is bound directly to the immutable correction evidence reference, not
        to a still-active process-local session lifecycle.  This scan never mutates
        the AnnotationProject or TeachingSession.
        """

        session_id = _text(session_id, code="GT3_TEACHING_SESSION_ID_REQUIRED", max_chars=512)
        correction_ref = _text(
            correction_evidence_ref,
            code="GT3_CORRECTION_EVIDENCE_REF_INVALID",
            max_chars=2048,
        )
        if not self._root.is_dir():
            raise GuidedTeachingFailureInspectionError("GT3_DURABLE_CORRECTION_BUNDLE_NOT_FOUND")

        matches: list[dict[str, Any]] = []
        inspected = 0
        for candidate in sorted(self._root.iterdir(), key=lambda item: item.name):
            if not candidate.is_dir():
                continue
            inspected += 1
            if inspected > 2048:
                raise GuidedTeachingFailureInspectionError("GT3_DURABLE_CORRECTION_BUNDLE_SCAN_LIMIT")
            manifest_path = candidate / INSPECTION_MANIFEST_FILENAME
            correction_path = candidate / CORRECTION_EVIDENCE_FILENAME
            if not manifest_path.is_file() or not correction_path.is_file():
                continue
            try:
                manifest = _load_bundle_manifest(candidate)
                correction = _load_json(correction_path, code="GT3_CORRECTION_EVIDENCE_UNREADABLE")
            except GuidedTeachingFailureInspectionError:
                continue
            if str(manifest.get("session_id", "") or "") != session_id:
                continue
            if str(correction.get("session_id", "") or "") != session_id:
                continue
            if str(correction.get("correction_evidence_ref", "") or "") != correction_ref:
                continue
            if str(correction.get("bundle_id", "") or "") != str(manifest.get("bundle_id", "") or ""):
                continue
            annotation = correction.get("annotation") if isinstance(correction.get("annotation"), Mapping) else {}
            matches.append({
                "bundle_id": str(manifest.get("bundle_id", "") or ""),
                "bundle_ref": f"teaching-inspection-bundle:{str(manifest.get('bundle_hash', '') or '')}",
                "correction_evidence_ref": correction_ref,
                "project_root": str(manifest.get("project_root", "") or ""),
                "project_revision": int(correction.get("project_revision", 0) or 0),
                "project_hash": str(correction.get("project_hash", "") or ""),
                "frame_id": str(correction.get("frame_id", "") or ""),
                "annotation_id": str(annotation.get("annotation_id", "") or ""),
            })

        if not matches:
            raise GuidedTeachingFailureInspectionError("GT3_DURABLE_CORRECTION_BUNDLE_NOT_FOUND")
        if len(matches) != 1:
            raise GuidedTeachingFailureInspectionError("GT3_DURABLE_CORRECTION_BUNDLE_AMBIGUOUS")
        return {
            "schema": GUIDED_TEACHING_FAILURE_INSPECTION_SCHEMA,
            "contract": GUIDED_TEACHING_FAILURE_INSPECTION_CONTRACT,
            "found": True,
            "session_id": session_id,
            "read_only": True,
            "execution_authority": False,
            **matches[0],
        }

    def resolve_registered_correction_bundle(
        self,
        *,
        session_id: str,
        expected_session_revision: int | None = None,
    ) -> dict[str, Any]:
        """Resolve the exact GT3 bundle referenced by the latest registered human correction.

        This is a read-only provenance query for GTP5.  It does not choose among
        unrelated bundles, mutate AnnotationProject state, launch the workbench,
        re-observe the scene, or grant execution authority.  The TeachingSession
        correction evidence refs remain the authority for which bundle is current.
        """

        session = _session_snapshot(self._teaching, session_id, expected_session_revision)
        corrections = [item for item in list(session.get("human_corrections", []) or []) if isinstance(item, Mapping)]
        if not corrections:
            raise GuidedTeachingFailureInspectionError("GT3_REGISTERED_HUMAN_CORRECTION_REQUIRED")
        latest = corrections[-1]
        evidence_refs = [str(item or "").strip() for item in list(latest.get("evidence_refs", []) or [])]
        correction_refs = [item for item in evidence_refs if item.startswith("teaching-correction-evidence.")]
        bundle_refs = [item for item in evidence_refs if item.startswith("teaching-inspection-bundle:")]
        if len(correction_refs) != 1 or len(bundle_refs) != 1:
            raise GuidedTeachingFailureInspectionError("GT3_REGISTERED_CORRECTION_PROVENANCE_AMBIGUOUS")
        correction_ref = correction_refs[0]
        bundle_ref = bundle_refs[0]
        if not self._root.is_dir():
            raise GuidedTeachingFailureInspectionError("GT3_REGISTERED_CORRECTION_BUNDLE_NOT_FOUND")

        matches: list[dict[str, Any]] = []
        inspected = 0
        for candidate in sorted(self._root.iterdir(), key=lambda item: item.name):
            if not candidate.is_dir():
                continue
            inspected += 1
            if inspected > 2048:
                raise GuidedTeachingFailureInspectionError("GT3_REGISTERED_CORRECTION_BUNDLE_SCAN_LIMIT")
            manifest_path = candidate / INSPECTION_MANIFEST_FILENAME
            correction_path = candidate / CORRECTION_EVIDENCE_FILENAME
            if not manifest_path.is_file() or not correction_path.is_file():
                continue
            try:
                manifest = _load_json(manifest_path, code="GT3_BUNDLE_MANIFEST_UNREADABLE")
                correction = _load_json(correction_path, code="GT3_CORRECTION_EVIDENCE_UNREADABLE")
            except GuidedTeachingFailureInspectionError:
                continue
            if str(manifest.get("session_id", "") or "") != str(session.get("session_id", "") or ""):
                continue
            if str(correction.get("correction_evidence_ref", "") or "") != correction_ref:
                continue
            if f"teaching-inspection-bundle:{str(manifest.get('bundle_hash', '') or '')}" != bundle_ref:
                continue
            if str(correction.get("bundle_id", "") or "") != str(manifest.get("bundle_id", "") or ""):
                continue
            matches.append({
                "bundle_id": str(manifest.get("bundle_id", "") or ""),
                "bundle_ref": bundle_ref,
                "correction_evidence_ref": correction_ref,
                "project_revision": int(correction.get("project_revision", 0) or 0),
                "project_hash": str(correction.get("project_hash", "") or ""),
                "frame_id": str(correction.get("frame_id", "") or ""),
                "annotation_id": str((correction.get("annotation") or {}).get("annotation_id", "") or "") if isinstance(correction.get("annotation"), Mapping) else "",
            })

        if not matches:
            raise GuidedTeachingFailureInspectionError("GT3_REGISTERED_CORRECTION_BUNDLE_NOT_FOUND")
        if len(matches) != 1:
            raise GuidedTeachingFailureInspectionError("GT3_REGISTERED_CORRECTION_BUNDLE_AMBIGUOUS")
        return {
            "schema": GUIDED_TEACHING_FAILURE_INSPECTION_SCHEMA,
            "contract": GUIDED_TEACHING_FAILURE_INSPECTION_CONTRACT,
            "found": True,
            "session_id": str(session.get("session_id", "") or ""),
            "read_only": True,
            "execution_authority": False,
            **matches[0],
        }

    def commit_human_correction(
        self,
        *,
        bundle_id: str,
        expected_project_revision: int | None = None,
        expected_session_revision: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            bundle_root = _bounded_path(self._root, bundle_id)
            manifest = _load_bundle_manifest(bundle_root)
            session_id = _text(manifest.get("session_id"), code="GT3_TEACHING_SESSION_ID_REQUIRED")
            session = _session_snapshot(self._teaching, session_id, expected_session_revision)
            correction = create_human_correction_evidence(
                bundle_root,
                expected_project_revision=expected_project_revision,
                now_ms=self._now_ms,
            )
            correction_ref = _text(
                correction.get("correction_evidence_ref"),
                code="GT3_CORRECTION_EVIDENCE_REF_INVALID",
            )
            existing = [item for item in list(session.get("human_corrections", []) or []) if isinstance(item, Mapping)]
            already = next(
                (
                    item
                    for item in existing
                    if correction_ref in list(item.get("evidence_refs", []) or [])
                ),
                None,
            )
            current = session
            if already is None:
                if str(current.get("state", "")) != STATE_AWAITING_CORRECTION:
                    raise GuidedTeachingFailureInspectionError("GT3_CORRECTION_SESSION_STATE_INVALID")
                current = self._teaching.record_human_correction(
                    session_id=session_id,
                    correction_kind="visual_target_bbox",
                    subject_ref=str(manifest["probe_result_ref"]),
                    evidence_refs=(
                        correction_ref,
                        f"teaching-inspection-bundle:{manifest['bundle_hash']}",
                    ),
                    summary="Human confirmed the target bbox in the exact failed GT2 frame; GT4 re-observation verification is still required.",
                    expected_revision=int(current["session_revision"]),
                )
                current = self._teaching.transition(
                    session_id=session_id,
                    to_state=STATE_ACTIVE,
                    reason_code="GT3_HUMAN_CORRECTION_EVIDENCE_CAPTURED_AWAITING_GT4_VERIFICATION",
                    expected_revision=int(current["session_revision"]),
                )
            return {
                "schema": GUIDED_TEACHING_CORRECTION_EVIDENCE_SCHEMA,
                "contract": GUIDED_TEACHING_CORRECTION_EVIDENCE_CONTRACT,
                "ok": True,
                "bundle_id": bundle_id,
                "correction_evidence": correction,
                "teaching_session": current,
                "requires_gt4_reobserve_verification": True,
                "learning_promotion_authority": False,
                "execution_authority": False,
            }


__all__ = [
    "GUIDED_TEACHING_FAILURE_INSPECTION_SCHEMA",
    "GUIDED_TEACHING_FAILURE_INSPECTION_CONTRACT",
    "GUIDED_TEACHING_CORRECTION_EVIDENCE_SCHEMA",
    "GUIDED_TEACHING_CORRECTION_EVIDENCE_CONTRACT",
    "INSPECTION_MANIFEST_FILENAME",
    "CORRECTION_EVIDENCE_FILENAME",
    "PROJECT_DIRNAME",
    "GuidedTeachingFailureInspectionError",
    "GuidedTeachingFailureInspectionBridgeService",
    "create_human_correction_evidence",
]
