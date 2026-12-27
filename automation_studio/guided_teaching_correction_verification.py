from __future__ import annotations

"""GT4 Human Correction -> fresh re-observation verification.

GT4 deliberately reuses the existing GT2 visual-perception probe rather than
creating another observation/capture/cognition path.  The human-confirmed bbox
from the durable GT3 inspection bundle is materialized only as a bounded visual
reference exemplar.  GT2 then performs exactly one fresh Resident visual
observation through its existing D1 CognitiveState / D2 Deliberation path and
existing generic ``rgb_patch_template`` observer.

A correction becomes *verified evidence* only when that fresh GT2 probe is
screen-grounded.  Recognition without grounding, absence, or probe failure is
not positive verification and never becomes a GT1 verification reference.
No model/strategy/capability promotion or execution authority is added here.
"""

from hashlib import sha256
import json
import math
from pathlib import Path
import tempfile
import threading
import time
from typing import Any, Callable, Mapping

from PIL import Image

from automation_studio.guided_teaching_failure_inspection import (
    GUIDED_TEACHING_CORRECTION_EVIDENCE_CONTRACT,
    GUIDED_TEACHING_CORRECTION_EVIDENCE_SCHEMA,
    GuidedTeachingFailureInspectionBridgeService,
)
from automation_studio.guided_teaching_visual_perception_probe import (
    PROBE_GROUNDED,
    GuidedTeachingVisualPerceptionProbeService,
)
from automation_studio.teaching_session import (
    STATE_ACTIVE,
    STATE_AWAITING_CORRECTION,
    STATE_VERIFYING,
    TeachingSessionService,
)
from automation_studio.training_dataset_project import AnnotationProjectStore


GUIDED_TEACHING_CORRECTION_VERIFICATION_SCHEMA = "guided_teaching_correction_verification_v0_1"
GUIDED_TEACHING_CORRECTION_VERIFICATION_CONTRACT = (
    "exact_gt3_human_confirmed_bbox_to_bounded_reference_exemplar_then_exactly_one_fresh_gt2_reobserve_"
    "through_existing_resident_observation_evidence_d1_d2_and_generic_template_observer_positive_verification_"
    "requires_fresh_screen_grounding_failed_or_inconclusive_probe_never_counts_as_verification_no_second_capture_"
    "no_model_provider_no_blueprint_no_runtimeplan_no_runner_no_input_no_shell_no_mcp_no_learning_promotion_v0_1"
)

VERIFICATION_VERIFIED = "VERIFIED"
VERIFICATION_NOT_VERIFIED = "NOT_VERIFIED"
MAX_REFERENCE_PIXELS = 4096 * 4096

NowMs = Callable[[], int]


class GuidedTeachingCorrectionVerificationError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _stable_ref(kind: str, payload: Any) -> str:
    digest = sha256(_canonical_json(payload).encode("utf-8")).hexdigest()
    return f"{kind}:sha256:{digest}"


def _text(value: Any, *, code: str, max_chars: int = 2048) -> str:
    result = str(value or "").strip()
    if not result or len(result) > max_chars or any(ord(ch) < 32 for ch in result):
        raise GuidedTeachingCorrectionVerificationError(code)
    return result


def _session_snapshot(teaching: TeachingSessionService, session_id: str, expected_revision: int | None) -> dict[str, Any]:
    snapshot = teaching.snapshot(session_id=session_id)
    if not bool(snapshot.get("found", False)):
        raise GuidedTeachingCorrectionVerificationError("GT4_TEACHING_SESSION_NOT_FOUND")
    session = dict(snapshot.get("session") or {})
    if bool(session.get("terminal", False)):
        raise GuidedTeachingCorrectionVerificationError("GT4_TEACHING_SESSION_TERMINAL")
    if expected_revision is not None:
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise GuidedTeachingCorrectionVerificationError("GT4_EXPECTED_SESSION_REVISION_INVALID")
        observed = int(session.get("session_revision", -1))
        if observed != expected_revision:
            raise GuidedTeachingCorrectionVerificationError(
                f"GT4_SESSION_REVISION_CONFLICT:expected={expected_revision}:observed={observed}"
            )
    return session


def _correction_registered(session: Mapping[str, Any], correction_ref: str) -> bool:
    for raw in list(session.get("human_corrections", []) or []):
        if not isinstance(raw, Mapping):
            continue
        if correction_ref in [str(item) for item in list(raw.get("evidence_refs", []) or [])]:
            return True
    return False


def _load_reference_exemplar(
    inspection_snapshot: Mapping[str, Any],
    *,
    expected_project_revision: int | None,
) -> tuple[dict[str, Any], bytes, str]:
    manifest = dict(inspection_snapshot.get("manifest") or {})
    correction = inspection_snapshot.get("human_correction_evidence")
    if not isinstance(correction, Mapping):
        raise GuidedTeachingCorrectionVerificationError("GT4_HUMAN_CORRECTION_EVIDENCE_REQUIRED")
    correction = dict(correction)
    if str(correction.get("schema", "")) != GUIDED_TEACHING_CORRECTION_EVIDENCE_SCHEMA:
        raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_SCHEMA_UNSUPPORTED")
    if str(correction.get("contract", "")) != GUIDED_TEACHING_CORRECTION_EVIDENCE_CONTRACT:
        raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_CONTRACT_UNSUPPORTED")
    if correction.get("human_confirmed") is not True or correction.get("requires_reobserve_verification") is not True:
        raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_NOT_ELIGIBLE_FOR_REOBSERVE")

    project_root = Path(_text(manifest.get("project_root"), code="GT4_PROJECT_ROOT_REQUIRED")).expanduser().resolve(strict=False)
    store = AnnotationProjectStore(project_root)
    project = store.load(verify_frame_files=True)
    if expected_project_revision is not None:
        if isinstance(expected_project_revision, bool) or not isinstance(expected_project_revision, int) or expected_project_revision < 0:
            raise GuidedTeachingCorrectionVerificationError("GT4_EXPECTED_PROJECT_REVISION_INVALID")
        if project.revision != expected_project_revision:
            raise GuidedTeachingCorrectionVerificationError(
                f"GT4_PROJECT_REVISION_CONFLICT:expected={expected_project_revision}:observed={project.revision}"
            )
    if project.revision != int(correction.get("project_revision", -1)):
        raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_PROJECT_REVISION_STALE")
    if project.project_hash != str(correction.get("project_hash", "") or ""):
        raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_PROJECT_HASH_MISMATCH")

    frame_id = _text(correction.get("frame_id"), code="GT4_CORRECTION_FRAME_ID_REQUIRED")
    frame = next((item for item in project.frames if item.frame_id == frame_id), None)
    if frame is None:
        raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_FRAME_MISSING")
    if frame.content_sha256 != str(correction.get("frame_content_sha256", "") or ""):
        raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_FRAME_HASH_MISMATCH")

    annotation_payload = correction.get("annotation")
    if not isinstance(annotation_payload, Mapping):
        raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_ANNOTATION_REQUIRED")
    annotation_id = _text(annotation_payload.get("annotation_id"), code="GT4_CORRECTION_ANNOTATION_ID_REQUIRED")
    annotation = next((item for item in project.annotations if item.annotation_id == annotation_id), None)
    if annotation is None:
        raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_ANNOTATION_MISSING")
    if annotation.review_status != "confirmed" or annotation.source not in {"manual_keyframe", "review_corrected"}:
        raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_ANNOTATION_NOT_CONFIRMED")
    if annotation.bbox.to_dict() != dict(annotation_payload.get("bbox") or {}):
        raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_ANNOTATION_CHANGED")

    image_path = (project_root / frame.relative_path).resolve(strict=False)
    try:
        image_path.relative_to(project_root)
    except ValueError as exc:
        raise GuidedTeachingCorrectionVerificationError("GT4_FRAME_PATH_ESCAPE") from exc
    try:
        raw = image_path.read_bytes()
    except OSError as exc:
        raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_FRAME_UNAVAILABLE") from exc
    actual_hash = "sha256:" + sha256(raw).hexdigest()
    if actual_hash != frame.content_sha256:
        raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_FRAME_CONTENT_CHANGED")

    with Image.open(image_path) as source:
        rgb = source.convert("RGB")
        if rgb.width * rgb.height > MAX_REFERENCE_PIXELS:
            raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_FRAME_DIMENSIONS_EXCESSIVE")
        bbox = annotation.bbox
        left = max(0, int(math.floor(bbox.x)))
        top = max(0, int(math.floor(bbox.y)))
        right = min(rgb.width, int(math.ceil(bbox.x + bbox.width)))
        bottom = min(rgb.height, int(math.ceil(bbox.y + bbox.height)))
        if right <= left or bottom <= top:
            raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_BBOX_INVALID")
        crop = rgb.crop((left, top, right, bottom))
        with tempfile.NamedTemporaryFile(prefix="koyori_gt4_corrected_reference_", suffix=".png", delete=False) as handle:
            temp_path = Path(handle.name)
        try:
            crop.save(temp_path, format="PNG")
            crop_bytes = temp_path.read_bytes()
        finally:
            temp_path.unlink(missing_ok=True)

    exemplar = {
        "correction_evidence_ref": _text(correction.get("correction_evidence_ref"), code="GT4_CORRECTION_REF_REQUIRED"),
        "project_id": project.project_id,
        "project_revision": project.revision,
        "project_hash": project.project_hash,
        "frame_id": frame.frame_id,
        "frame_content_sha256": frame.content_sha256,
        "annotation_id": annotation.annotation_id,
        "bbox": annotation.bbox.to_dict(),
        "reference_width": right - left,
        "reference_height": bottom - top,
        "reference_sha256": "sha256:" + sha256(crop_bytes).hexdigest(),
        "artifact_role": str(manifest.get("source_artifact_role", "") or "desktop_full"),
    }
    return correction, crop_bytes, _canonical_json(exemplar)


class GuidedTeachingCorrectionVerificationService:
    """Bounded GT4 verifier built on the already-existing GT2 observation path."""

    durable = False
    execution_authority = False
    capture_authority = False
    second_capture_producer = False
    model_provider_invocation_authority = False
    blueprint_mutation_authority = False
    runtime_plan_authority = False
    runner_authority = False
    input_authority = False
    shell_authority = False
    mcp_plugin_execution_authority = False
    model_promotion_authority = False
    strategy_memory_mutation_authority = False
    learned_capability_promotion_authority = False
    learning_promotion_authority = False

    def __init__(
        self,
        *,
        teaching_session_service: TeachingSessionService,
        visual_probe_service: GuidedTeachingVisualPerceptionProbeService,
        failure_inspection_service: GuidedTeachingFailureInspectionBridgeService,
        now_ms: NowMs | None = None,
    ) -> None:
        self._teaching = teaching_session_service
        self._probe = visual_probe_service
        self._inspection = failure_inspection_service
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._lock = threading.Lock()

    def status(self) -> dict[str, Any]:
        return {
            "schema": GUIDED_TEACHING_CORRECTION_VERIFICATION_SCHEMA,
            "contract": GUIDED_TEACHING_CORRECTION_VERIFICATION_CONTRACT,
            "available": True,
            "process_local": True,
            "reuses_gt2_visual_probe": True,
            "fresh_observation_requests_per_verification": 1,
            "positive_verification_requires_grounding": True,
            "failed_probe_counts_as_verification": False,
            "execution_authority": False,
            "capture_authority": False,
            "second_capture_producer": False,
            "model_provider_invocation_authority": False,
            "blueprint_mutation_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
            "mcp_plugin_execution_authority": False,
            "model_promotion_authority": False,
            "strategy_memory_mutation_authority": False,
            "learned_capability_promotion_authority": False,
            "learning_promotion_authority": False,
        }

    def verify(
        self,
        *,
        bundle_id: str,
        minimum_similarity: float = 0.98,
        expected_session_revision: int | None = None,
        expected_project_revision: int | None = None,
    ) -> dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            raise GuidedTeachingCorrectionVerificationError("GT4_VERIFICATION_ALREADY_ACTIVE")
        try:
            inspection = self._inspection.snapshot(bundle_id=bundle_id)
            manifest = dict(inspection.get("manifest") or {})
            correction, crop_bytes, exemplar_json = _load_reference_exemplar(
                inspection,
                expected_project_revision=expected_project_revision,
            )
            exemplar = json.loads(exemplar_json)
            session_id = _text(manifest.get("session_id"), code="GT4_SESSION_ID_REQUIRED")
            if str(correction.get("session_id", "") or "") != session_id:
                raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_SESSION_MISMATCH")
            correction_ref = _text(correction.get("correction_evidence_ref"), code="GT4_CORRECTION_REF_REQUIRED")
            session = _session_snapshot(self._teaching, session_id, expected_session_revision)
            if not _correction_registered(session, correction_ref):
                raise GuidedTeachingCorrectionVerificationError("GT4_CORRECTION_NOT_REGISTERED_ON_TEACHING_SESSION")
            if str(session.get("state", "")) not in {STATE_ACTIVE, STATE_VERIFYING}:
                raise GuidedTeachingCorrectionVerificationError("GT4_TEACHING_SESSION_STATE_INVALID")
            if str(session.get("state", "")) == STATE_ACTIVE:
                session = self._teaching.transition(
                    session_id=session_id,
                    to_state=STATE_VERIFYING,
                    reason_code="GT4_HUMAN_CORRECTION_REOBSERVE_VERIFICATION_STARTED",
                    expected_revision=int(session["session_revision"]),
                )

            with tempfile.TemporaryDirectory(prefix="koyori_gt4_verify_") as directory:
                reference_path = Path(directory) / "human_corrected_reference.png"
                reference_path.write_bytes(crop_bytes)
                probe_result = self._probe.probe(
                    session_id=session_id,
                    reference_image_path=reference_path,
                    minimum_similarity=minimum_similarity,
                    artifact_role=str(exemplar.get("artifact_role") or "desktop_full"),
                    expected_session_revision=int(session["session_revision"]),
                )

            verified = str(probe_result.get("outcome", "")) == PROBE_GROUNDED and bool(
                (probe_result.get("grounding") or {}).get("grounded", False)
            )
            verification_payload = {
                "schema": GUIDED_TEACHING_CORRECTION_VERIFICATION_SCHEMA,
                "contract": GUIDED_TEACHING_CORRECTION_VERIFICATION_CONTRACT,
                "bundle_id": str(bundle_id),
                "session_id": session_id,
                "correction_evidence_ref": correction_ref,
                "source_probe_result_ref": str(manifest.get("probe_result_ref", "") or ""),
                "corrected_reference": exemplar,
                "reobserve_probe_result_ref": str(probe_result.get("probe_result_ref", "") or ""),
                "reobserve_evidence_refs": list(probe_result.get("evidence_refs", []) or []),
                "fresh_scene": dict(probe_result.get("scene") or {}),
                "recognition": dict(probe_result.get("recognition") or {}),
                "grounding": dict(probe_result.get("grounding") or {}),
                "outcome": VERIFICATION_VERIFIED if verified else VERIFICATION_NOT_VERIFIED,
                "verified": verified,
                "reason": (
                    "GT4_HUMAN_CORRECTION_FRESH_REOBSERVATION_GROUNDED"
                    if verified
                    else "GT4_HUMAN_CORRECTION_FRESH_REOBSERVATION_NOT_VERIFIED"
                ),
                "fresh_observation_request_count": int(probe_result.get("observation_request_count", 0) or 0),
                "positive_verification_requires_grounding": True,
                "recognition_alone_is_verification": False,
                "execution_authority": False,
                "capture_authority": False,
                "model_provider_invocation_authority": False,
                "blueprint_mutation_authority": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "input_authority": False,
                "shell_authority": False,
                "mcp_plugin_execution_authority": False,
                "model_promotion_authority": False,
                "strategy_memory_mutation_authority": False,
                "learned_capability_promotion_authority": False,
                "learning_promotion_authority": False,
                "created_at_ms": int(self._now_ms()),
            }
            verification_ref = _stable_ref(
                "teaching-correction-verification",
                {key: value for key, value in verification_payload.items() if key != "created_at_ms"},
            )
            verification_payload["verification_ref"] = verification_ref

            current = dict(probe_result.get("teaching_session") or {})
            if verified:
                current = self._teaching.record_verification_reference(
                    session_id=session_id,
                    verification_ref=verification_ref,
                    expected_revision=int(current["session_revision"]),
                )
                current = self._teaching.transition(
                    session_id=session_id,
                    to_state=STATE_ACTIVE,
                    reason_code="GT4_HUMAN_CORRECTION_REOBSERVE_VERIFIED",
                    expected_revision=int(current["session_revision"]),
                )
            else:
                current = self._teaching.transition(
                    session_id=session_id,
                    to_state=STATE_AWAITING_CORRECTION,
                    reason_code="GT4_HUMAN_CORRECTION_REOBSERVE_NOT_VERIFIED",
                    expected_revision=int(current["session_revision"]),
                )

            return {
                **verification_payload,
                "ok": verified,
                "probe_result": probe_result,
                "teaching_session": current,
                **{key: value for key, value in self.status().items() if key.endswith("authority") or key == "second_capture_producer"},
            }
        finally:
            self._lock.release()


__all__ = [
    "GUIDED_TEACHING_CORRECTION_VERIFICATION_SCHEMA",
    "GUIDED_TEACHING_CORRECTION_VERIFICATION_CONTRACT",
    "VERIFICATION_VERIFIED",
    "VERIFICATION_NOT_VERIFIED",
    "GuidedTeachingCorrectionVerificationError",
    "GuidedTeachingCorrectionVerificationService",
]
