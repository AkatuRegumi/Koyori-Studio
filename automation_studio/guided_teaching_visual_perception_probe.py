from __future__ import annotations

"""GT2 reference-image -> visual-perception probe for Guided Teaching.

The service is a bounded, process-local application seam.  It uses an existing
Resident fresh visual-evidence provider, the existing generic
``rgb_patch_template`` Observer, D1 CognitiveState, and the D2 cooperative
DeliberationScheduler.  It never captures independently, invokes a model,
creates a RuntimePlan, calls Runner/Input/Shell/MCP, mutates a Blueprint, or
promotes learning truth.

GT2 makes one semantic boundary explicit: *recognition is not grounding*.
A template match is only ``GROUNDED`` when the fresh Resident visual artifact
also provides a valid screen-space region whose identity has already been
paired with the fresh SceneState by ResidentVisualContextService.
"""

from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import time
import threading
import uuid
from typing import Any, Callable, Mapping, Sequence

from automation_studio.cognitive_state import (
    CognitiveBelief,
    CognitiveConfidenceSummary,
    CognitiveOpenQuestion,
    CognitiveState,
    CognitiveStateStore,
    create_cognitive_state,
    evolve_cognitive_state,
)
from automation_studio.deliberation_operation_scheduler import (
    DeliberationBudget,
    DeliberationScheduler,
    DeliberationSchedulerError,
    create_deliberation_operation,
)
from automation_studio.framebus_latest_only import FrameSnapshot
from automation_studio.teaching_session import ATTEMPT_OBSERVATION, TeachingSessionService
from automation_studio.unified_perception import (
    DeclarativeObserverProfile,
    ObserverOutputProfile,
    ObserverRuntimeRegistry,
    RGB_PATCH_TEMPLATE_OBSERVER,
)


GUIDED_TEACHING_VISUAL_PROBE_SCHEMA = "guided_teaching_visual_perception_probe_v0_1"
GUIDED_TEACHING_VISUAL_PROBE_CONTRACT = (
    "reference_image_evidence_plus_exactly_one_existing_resident_fresh_visual_observation_"
    "through_d1_cognitive_state_d2_bounded_deliberation_and_existing_generic_rgb_patch_template_observer_"
    "recognition_explicitly_distinct_from_screen_grounding_reference_and_attempt_refs_only_"
    "no_second_capture_no_framelease_escape_no_model_provider_no_blueprint_no_runtimeplan_no_runner_"
    "no_input_no_shell_no_mcp_plugin_no_learning_promotion_authority_v0_1"
)

PROBE_GROUNDED = "GROUNDED"
PROBE_RECOGNIZED_NOT_GROUNDED = "RECOGNIZED_NOT_GROUNDED"
PROBE_NOT_RECOGNIZED = "NOT_RECOGNIZED"
PROBE_FAILED = "PROBE_FAILED"
PROBE_OUTCOMES = frozenset(
    {PROBE_GROUNDED, PROBE_RECOGNIZED_NOT_GROUNDED, PROBE_NOT_RECOGNIZED, PROBE_FAILED}
)

ARTIFACT_ROLES = frozenset({"desktop_full", "foreground_window"})
DEFAULT_MINIMUM_SIMILARITY = 0.98
MIN_MINIMUM_SIMILARITY = 0.50
MAX_REFERENCE_FILE_BYTES = 16 * 1024 * 1024
MAX_REFERENCE_DIMENSION = 4096
MAX_TEMPLATE_DIMENSION = 64
MAX_SCENE_ARTIFACT_BYTES = 32 * 1024 * 1024

FreshVisualEvidenceProvider = Callable[[], Mapping[str, Any]]
NowMs = Callable[[], int]


class GuidedTeachingVisualProbeError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _typed_hash_ref(kind: str, payload: Any) -> str:
    digest = sha256(_canonical_json(payload).encode("utf-8")).hexdigest()
    return f"{kind}:sha256:{digest}"


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _require_identifier(value: Any, *, code: str) -> str:
    text = _stable_text(value)
    if not text or len(text) > 512 or any(ord(ch) < 32 for ch in text):
        raise GuidedTeachingVisualProbeError(code)
    return text


def _bounded_similarity(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GuidedTeachingVisualProbeError("GT2_MINIMUM_SIMILARITY_INVALID")
    result = float(value)
    if result < MIN_MINIMUM_SIMILARITY or result > 1.0:
        raise GuidedTeachingVisualProbeError("GT2_MINIMUM_SIMILARITY_OUT_OF_RANGE")
    return result


def _load_rgb_image(path: Path, *, max_bytes: int, reference: bool) -> tuple[int, int, bytes]:
    try:
        stat = path.stat()
    except OSError as exc:
        raise GuidedTeachingVisualProbeError("GT2_REFERENCE_IMAGE_UNAVAILABLE" if reference else "GT2_SCENE_ARTIFACT_UNAVAILABLE") from exc
    if not path.is_file() or stat.st_size <= 0 or stat.st_size > max_bytes:
        raise GuidedTeachingVisualProbeError("GT2_REFERENCE_IMAGE_SIZE_INVALID" if reference else "GT2_SCENE_ARTIFACT_SIZE_INVALID")
    try:
        from PIL import Image  # type: ignore

        with Image.open(path) as image:
            width, height = map(int, image.size)
            if width <= 0 or height <= 0:
                raise GuidedTeachingVisualProbeError("GT2_IMAGE_DIMENSIONS_INVALID")
            if reference and (width > MAX_REFERENCE_DIMENSION or height > MAX_REFERENCE_DIMENSION):
                raise GuidedTeachingVisualProbeError("GT2_REFERENCE_IMAGE_DIMENSIONS_EXCEEDED")
            rgb_image = image.convert("RGB")
            payload = rgb_image.tobytes()
    except GuidedTeachingVisualProbeError:
        raise
    except Exception as exc:
        raise GuidedTeachingVisualProbeError("GT2_REFERENCE_IMAGE_DECODE_FAILED" if reference else "GT2_SCENE_ARTIFACT_DECODE_FAILED") from exc
    if len(payload) != width * height * 3:
        raise GuidedTeachingVisualProbeError("GT2_IMAGE_RGB_SIZE_MISMATCH")
    return width, height, payload


def _reference_template(path: Path) -> dict[str, Any]:
    width, height, rgb = _load_rgb_image(path, max_bytes=MAX_REFERENCE_FILE_BYTES, reference=True)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise GuidedTeachingVisualProbeError("GT2_REFERENCE_IMAGE_UNAVAILABLE") from exc
    source_sha256 = sha256(raw).hexdigest()
    crop_w = min(width, MAX_TEMPLATE_DIMENSION)
    crop_h = min(height, MAX_TEMPLATE_DIMENSION)
    left = max(0, (width - crop_w) // 2)
    top = max(0, (height - crop_h) // 2)
    rows: list[list[list[int]]] = []
    for y in range(top, top + crop_h):
        row: list[list[int]] = []
        for x in range(left, left + crop_w):
            index = (y * width + x) * 3
            row.append([rgb[index], rgb[index + 1], rgb[index + 2]])
        rows.append(row)
    template_bytes = bytes(channel for row in rows for pixel in row for channel in pixel)
    template_sha256 = sha256(template_bytes).hexdigest()
    evidence_payload = {
        "source_sha256": source_sha256,
        "source_width": width,
        "source_height": height,
        "template_sha256": template_sha256,
        "template_crop": {"x": left, "y": top, "width": crop_w, "height": crop_h},
    }
    return {
        "reference_evidence_ref": _typed_hash_ref("teaching-reference-image", evidence_payload),
        "source_sha256": source_sha256,
        "source_width": width,
        "source_height": height,
        "template_sha256": template_sha256,
        "template_crop": evidence_payload["template_crop"],
        "template_rgb": rows,
        "file_name": path.name[:255],
    }


def _scene_evidence_ref(scene_state: Mapping[str, Any], artifact: Mapping[str, Any]) -> str:
    perception = scene_state.get("perception") if isinstance(scene_state.get("perception"), Mapping) else {}
    manifest = perception.get("frame_manifest") if isinstance(perception, Mapping) and isinstance(perception.get("frame_manifest"), Mapping) else {}
    artifact_manifest = artifact.get("source_frame_manifest") if isinstance(artifact.get("source_frame_manifest"), Mapping) else {}
    payload = {
        "scene_frame_id": scene_state.get("frame_id", manifest.get("frame_id", "")),
        "scene_materialization_id": manifest.get("materialization_id", ""),
        "artifact_id": artifact.get("artifact_id", ""),
        "artifact_sha256": artifact.get("sha256", ""),
        "artifact_role": artifact.get("role", ""),
        "artifact_frame_id": artifact_manifest.get("frame_id", ""),
        "artifact_materialization_id": artifact_manifest.get("materialization_id", ""),
        "source_generation": artifact_manifest.get("source_generation", ""),
        "backend_generation": artifact_manifest.get("backend_generation", ""),
        "device_generation": artifact_manifest.get("device_generation", ""),
        "window_generation": artifact_manifest.get("window_generation", ""),
    }
    return _typed_hash_ref("resident-visual-scene", payload)


def _valid_screen_region(value: Any) -> dict[str, int] | None:
    if not isinstance(value, Mapping):
        return None
    try:
        left = int(value.get("left", 0))
        top = int(value.get("top", 0))
        width = int(value.get("width", 0) or 0)
        height = int(value.get("height", 0) or 0)
        if width <= 0 and value.get("right") is not None:
            width = int(value.get("right")) - left
        if height <= 0 and value.get("bottom") is not None:
            height = int(value.get("bottom")) - top
    except (TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    return {"left": left, "top": top, "width": width, "height": height, "right": left + width, "bottom": top + height}


def _artifact_frame(artifact: Mapping[str, Any]) -> FrameSnapshot:
    artifact_path = Path(_require_identifier(artifact.get("path"), code="GT2_SCENE_ARTIFACT_PATH_REQUIRED"))
    width, height, rgb = _load_rgb_image(artifact_path, max_bytes=MAX_SCENE_ARTIFACT_BYTES, reference=False)
    expected_hash = _stable_text(artifact.get("sha256"))
    if expected_hash:
        try:
            actual_hash = sha256(artifact_path.read_bytes()).hexdigest()
        except OSError as exc:
            raise GuidedTeachingVisualProbeError("GT2_SCENE_ARTIFACT_UNAVAILABLE") from exc
        if actual_hash.lower() != expected_hash.removeprefix("sha256:").lower():
            raise GuidedTeachingVisualProbeError("GT2_SCENE_ARTIFACT_HASH_MISMATCH")
    manifest = artifact.get("source_frame_manifest") if isinstance(artifact.get("source_frame_manifest"), Mapping) else {}
    try:
        frame_id = int(manifest.get("frame_id"))
    except (TypeError, ValueError):
        raise GuidedTeachingVisualProbeError("GT2_SCENE_FRAME_ID_REQUIRED")
    if frame_id < 0:
        raise GuidedTeachingVisualProbeError("GT2_SCENE_FRAME_ID_INVALID")
    return FrameSnapshot(
        frame_id=frame_id,
        captured_at_monotonic=time.monotonic(),
        backend_id=_stable_text(manifest.get("backend_id")) or "resident_visual_artifact",
        backend_generation=max(1, int(manifest.get("backend_generation", 1) or 1)),
        coordinate_space=_stable_text(manifest.get("coordinate_space")) or "screen",
        capture_region=(0, 0, width, height),
        content_size=(width, height),
        pixel_format="RGB",
        payload=rgb,
        source_generation=max(1, int(manifest.get("source_generation", 1) or 1)),
        device_generation=max(1, int(manifest.get("device_generation", 1) or 1)),
        window_generation=max(0, int(manifest.get("window_generation", 0) or 0)),
        materialization_id=_stable_text(manifest.get("materialization_id")),
    )


def _scheduler_projection(snapshot: Any) -> dict[str, Any]:
    payload = asdict(snapshot)
    payload["receipts"] = [asdict(item) for item in snapshot.receipts]
    payload["active_operation"] = asdict(snapshot.active_operation) if snapshot.active_operation is not None else None
    payload["budget"] = snapshot.budget.to_dict()
    return payload


class GuidedTeachingVisualPerceptionProbeService:
    """One bounded GT2 probe; no independent capture or execution authority."""

    durable = False
    execution_authority = False
    capture_authority = False
    second_capture_producer = False
    framelease_escape = False
    model_provider_invocation_authority = False
    blueprint_mutation_authority = False
    runtime_plan_authority = False
    runner_authority = False
    input_authority = False
    shell_authority = False
    mcp_plugin_execution_authority = False
    learning_promotion_authority = False

    def __init__(
        self,
        *,
        teaching_session_service: TeachingSessionService,
        fresh_visual_evidence_provider: FreshVisualEvidenceProvider,
        observer_registry: ObserverRuntimeRegistry | None = None,
        now_ms: NowMs | None = None,
        monotonic_ms: Callable[[], int] | None = None,
    ) -> None:
        self._teaching = teaching_session_service
        self._fresh_visual_evidence_provider = fresh_visual_evidence_provider
        self._observers = observer_registry or ObserverRuntimeRegistry()
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._monotonic_ms = monotonic_ms or (lambda: int(time.monotonic() * 1000))
        self._probe_lock = threading.Lock()

    def status(self) -> dict[str, Any]:
        return {
            "schema": GUIDED_TEACHING_VISUAL_PROBE_SCHEMA,
            "contract": GUIDED_TEACHING_VISUAL_PROBE_CONTRACT,
            "available": True,
            "process_local": True,
            "durable": False,
            "observation_requests_per_probe": 1,
            "generic_observer_type": RGB_PATCH_TEMPLATE_OBSERVER,
            "recognition_is_grounding": False,
            "capture_authority": False,
            "second_capture_producer": False,
            "framelease_escaped": False,
            "model_provider_invocation_authority": False,
            "blueprint_mutation_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
            "mcp_plugin_execution_authority": False,
            "learning_promotion_authority": False,
        }

    def _session(self, session_id: str, expected_revision: int | None) -> dict[str, Any]:
        snapshot = self._teaching.snapshot(session_id=session_id)
        if not bool(snapshot.get("found", False)):
            raise GuidedTeachingVisualProbeError("GT2_TEACHING_SESSION_NOT_FOUND")
        session = dict(snapshot.get("session") or {})
        if bool(session.get("terminal", False)) or session.get("state") in {"COMPLETED", "CANCELLED"}:
            raise GuidedTeachingVisualProbeError("GT2_TEACHING_SESSION_TERMINAL")
        if expected_revision is not None:
            if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
                raise GuidedTeachingVisualProbeError("GT2_EXPECTED_SESSION_REVISION_INVALID")
            if int(session.get("session_revision", -1)) != expected_revision:
                raise GuidedTeachingVisualProbeError(
                    f"GT2_SESSION_REVISION_CONFLICT:expected={expected_revision}:observed={session.get('session_revision')}"
                )
        return session

    @staticmethod
    def _begin_operation(
        store: CognitiveStateStore,
        scheduler: DeliberationScheduler,
        *,
        operation_kind: str,
        subject_ref: str,
        evidence_refs: Sequence[str],
    ) -> tuple[CognitiveState, Any, str]:
        state = store.snapshot()
        if state is None:
            raise GuidedTeachingVisualProbeError("GT2_COGNITIVE_STATE_MISSING")
        operation = create_deliberation_operation(
            operation_kind=operation_kind,
            state=state,
            subject_ref=subject_ref,
            evidence_refs=evidence_refs,
        )
        admission = scheduler.begin_operation(operation, state=state)
        if not admission.admitted:
            raise GuidedTeachingVisualProbeError(f"GT2_DELIBERATION_NOT_ADMITTED:{admission.reason_code}")
        return state, operation, admission.reason_code

    @staticmethod
    def _complete_and_advance(
        store: CognitiveStateStore,
        scheduler: DeliberationScheduler,
        *,
        state: CognitiveState,
        operation: Any,
        admission_reason: str,
        result_refs: Sequence[str],
        outcome: str,
        reason_code: str,
        next_evidence_refs: Sequence[str] | None = None,
        beliefs: Sequence[CognitiveBelief] | None = None,
        open_questions: Sequence[CognitiveOpenQuestion] | None = None,
        confidence_summary: CognitiveConfidenceSummary | None = None,
        now_ms: int,
    ) -> tuple[CognitiveState, dict[str, Any]]:
        receipt = scheduler.complete_operation(
            operation_id=operation.operation_id,
            outcome=outcome,
            reason_code=reason_code,
            result_refs=result_refs,
        )
        evolved = evolve_cognitive_state(
            state,
            cycle_id=operation.cycle_id,
            evidence_refs=tuple(next_evidence_refs) if next_evidence_refs is not None else state.evidence_refs,
            beliefs=tuple(beliefs) if beliefs is not None else state.beliefs,
            open_questions=tuple(open_questions) if open_questions is not None else state.open_questions,
            confidence_summary=confidence_summary or state.confidence_summary,
            budget=scheduler.budget_snapshot(),
            now_ms=now_ms,
        )
        committed = store.compare_and_swap(evolved, expected_revision=state.state_revision)
        return committed, {"operation": operation.to_dict(), "admission_reason": admission_reason, "receipt": asdict(receipt)}

    def _record_teaching_attempt(
        self,
        *,
        session_id: str,
        reference_evidence_ref: str,
        result_ref: str,
        evidence_refs: Sequence[str],
        probe_outcome: str,
        expected_revision: int | None,
    ) -> dict[str, Any]:
        session = self._teaching.append_reference_evidence(
            session_id=session_id,
            evidence_refs=(reference_evidence_ref,),
            expected_revision=expected_revision,
        )
        attempt_outcome = {
            PROBE_GROUNDED: "SUCCEEDED",
            PROBE_RECOGNIZED_NOT_GROUNDED: "INCONCLUSIVE",
            PROBE_NOT_RECOGNIZED: "FAILED",
            PROBE_FAILED: "FAILED",
        }[probe_outcome]
        return self._teaching.record_attempt(
            session_id=session_id,
            attempt_kind=ATTEMPT_OBSERVATION,
            outcome=attempt_outcome,
            subject_ref=reference_evidence_ref,
            result_ref=result_ref,
            evidence_refs=tuple(evidence_refs),
            reason_code={
                PROBE_GROUNDED: "GT2_REFERENCE_TARGET_GROUNDED",
                PROBE_RECOGNIZED_NOT_GROUNDED: "GT2_REFERENCE_TARGET_RECOGNIZED_GROUNDING_UNPROVEN",
                PROBE_NOT_RECOGNIZED: "GT2_REFERENCE_TARGET_NOT_RECOGNIZED",
                PROBE_FAILED: "GT2_VISUAL_PROBE_FAILED",
            }[probe_outcome],
            expected_revision=int(session.get("session_revision", 0)),
        )

    def probe(
        self,
        *,
        session_id: str,
        reference_image_path: str | Path,
        minimum_similarity: float = DEFAULT_MINIMUM_SIMILARITY,
        artifact_role: str = "desktop_full",
        expected_session_revision: int | None = None,
    ) -> dict[str, Any]:
        if not self._probe_lock.acquire(blocking=False):
            raise GuidedTeachingVisualProbeError("GT2_PROBE_ALREADY_ACTIVE")
        try:
            return self._probe_impl(
                session_id=session_id,
                reference_image_path=reference_image_path,
                minimum_similarity=minimum_similarity,
                artifact_role=artifact_role,
                expected_session_revision=expected_session_revision,
            )
        finally:
            self._probe_lock.release()

    def _probe_impl(
        self,
        *,
        session_id: str,
        reference_image_path: str | Path,
        minimum_similarity: float = DEFAULT_MINIMUM_SIMILARITY,
        artifact_role: str = "desktop_full",
        expected_session_revision: int | None = None,
    ) -> dict[str, Any]:
        session_id = _require_identifier(session_id, code="GT2_TEACHING_SESSION_ID_REQUIRED")
        role = _stable_text(artifact_role) or "desktop_full"
        if role not in ARTIFACT_ROLES:
            raise GuidedTeachingVisualProbeError("GT2_ARTIFACT_ROLE_UNSUPPORTED")
        similarity = _bounded_similarity(minimum_similarity)
        session = self._session(session_id, expected_session_revision)
        reference_path = Path(reference_image_path).expanduser().resolve(strict=False)
        reference = _reference_template(reference_path)
        reference_ref = str(reference["reference_evidence_ref"])
        goal_ref = _require_identifier(session.get("goal_ref"), code="GT2_SESSION_GOAL_REF_REQUIRED")
        now = int(self._now_ms())
        if now <= 0:
            raise GuidedTeachingVisualProbeError("GT2_CLOCK_INVALID")

        question = CognitiveOpenQuestion(
            question_id=f"question.{uuid.uuid4().hex}",
            question="Is the reference target present and screen-grounded in the current fresh scene?",
            reason_code="GT2_REFERENCE_IMAGE_VISUAL_PROBE",
            required_evidence_kinds=("fresh_scene_state", "fresh_visual_artifact", "generic_template_observer"),
        )
        initial = create_cognitive_state(
            goal_ref=goal_ref,
            root_request_id=session_id,
            evidence_refs=(reference_ref,),
            open_questions=(question,),
            confidence_summary=CognitiveConfidenceSummary(
                overall_confidence=0.0,
                evidence_coverage=0.25,
                uncertainty_count=0,
                contradiction_count=0,
            ),
            now_ms=now,
        )
        store = CognitiveStateStore()
        store.initialize(initial)
        scheduler = DeliberationScheduler(
            initial_state=initial,
            budget=DeliberationBudget(max_cycles=3, wall_clock_ms=15_000, max_observation_requests=1),
            monotonic_ms=self._monotonic_ms,
        )
        operation_trace: list[dict[str, Any]] = []

        op_state, operation, admission_reason = self._begin_operation(
            store,
            scheduler,
            operation_kind="ASSESS_STATE",
            subject_ref=reference_ref,
            evidence_refs=(reference_ref,),
        )
        state, trace = self._complete_and_advance(
            store,
            scheduler,
            state=op_state,
            operation=operation,
            admission_reason=admission_reason,
            result_refs=(reference_ref,),
            outcome="SUCCEEDED",
            reason_code="GT2_REFERENCE_EVIDENCE_ASSESSED",
            now_ms=now,
        )
        operation_trace.append(trace)

        # D2 admits the one REQUEST_OBSERVATION operation before the existing
        # Resident visual-evidence provider is called.  The scheduler itself
        # still invokes nothing; it only owns the bounded cognitive budget.
        observation_state, observation_operation, observation_admission = self._begin_operation(
            store,
            scheduler,
            operation_kind="REQUEST_OBSERVATION",
            subject_ref=reference_ref,
            evidence_refs=(reference_ref,),
        )
        observation = self._fresh_visual_evidence_provider()
        if not isinstance(observation, Mapping) or not bool(observation.get("ok", False)):
            failure_ref = _typed_hash_ref(
                "teaching-visual-probe-failure",
                {"session_id": session_id, "reference_ref": reference_ref, "reason": _stable_text(observation.get("reason") if isinstance(observation, Mapping) else "provider_invalid")},
            )
            state, trace = self._complete_and_advance(
                store,
                scheduler,
                state=observation_state,
                operation=observation_operation,
                admission_reason=observation_admission,
                result_refs=(failure_ref,),
                outcome="FAILED",
                reason_code="GT2_FRESH_VISUAL_EVIDENCE_UNAVAILABLE",
                next_evidence_refs=(reference_ref, failure_ref),
                now_ms=now,
            )
            operation_trace.append(trace)
            terminal = scheduler.finish(reason_code="INSUFFICIENT_EVIDENCE")
            teaching = self._record_teaching_attempt(
                session_id=session_id,
                reference_evidence_ref=reference_ref,
                result_ref=failure_ref,
                evidence_refs=(reference_ref, failure_ref),
                probe_outcome=PROBE_FAILED,
                expected_revision=expected_session_revision,
            )
            return {
                "schema": GUIDED_TEACHING_VISUAL_PROBE_SCHEMA,
                "contract": GUIDED_TEACHING_VISUAL_PROBE_CONTRACT,
                "ok": False,
                "outcome": PROBE_FAILED,
                "reason": "GT2_FRESH_VISUAL_EVIDENCE_UNAVAILABLE",
                "recognition": {"recognized": False, "confidence": 0.0},
                "grounding": {"grounded": False, "reason": "fresh_visual_evidence_unavailable"},
                "reference": {key: value for key, value in reference.items() if key != "template_rgb"},
                "evidence_refs": [reference_ref, failure_ref],
                "cognitive_state": state.projection(),
                "deliberation": _scheduler_projection(terminal),
                "operation_trace": operation_trace,
                "teaching_session": teaching,
                "observation_request_count": 1,
                "recognition_is_grounding": False,
                **{key: value for key, value in self.status().items() if key.endswith("authority") or key in {"second_capture_producer", "framelease_escaped"}},
            }

        scene = observation.get("scene_state") if isinstance(observation.get("scene_state"), Mapping) else {}
        artifacts = [dict(item) for item in list(observation.get("artifacts", []) or []) if isinstance(item, Mapping)]
        selected = next((item for item in artifacts if _stable_text(item.get("role")) == role), None)
        if selected is None:
            failure_ref = _typed_hash_ref(
                "teaching-visual-probe-failure",
                {"session_id": session_id, "reference_ref": reference_ref, "reason": "artifact_role_unavailable", "role": role},
            )
            state, trace = self._complete_and_advance(
                store,
                scheduler,
                state=observation_state,
                operation=observation_operation,
                admission_reason=observation_admission,
                result_refs=(failure_ref,),
                outcome="FAILED",
                reason_code="GT2_REQUESTED_VISUAL_ARTIFACT_ROLE_UNAVAILABLE",
                next_evidence_refs=(reference_ref, failure_ref),
                now_ms=now,
            )
            operation_trace.append(trace)
            terminal = scheduler.finish(reason_code="INSUFFICIENT_EVIDENCE")
            teaching = self._record_teaching_attempt(
                session_id=session_id,
                reference_evidence_ref=reference_ref,
                result_ref=failure_ref,
                evidence_refs=(reference_ref, failure_ref),
                probe_outcome=PROBE_FAILED,
                expected_revision=expected_session_revision,
            )
            return {
                "schema": GUIDED_TEACHING_VISUAL_PROBE_SCHEMA,
                "contract": GUIDED_TEACHING_VISUAL_PROBE_CONTRACT,
                "ok": False,
                "outcome": PROBE_FAILED,
                "reason": "GT2_REQUESTED_VISUAL_ARTIFACT_ROLE_UNAVAILABLE",
                "recognition": {"recognized": False, "confidence": 0.0},
                "grounding": {"grounded": False, "reason": "requested_artifact_role_unavailable"},
                "reference": {key: value for key, value in reference.items() if key != "template_rgb"},
                "evidence_refs": [reference_ref, failure_ref],
                "cognitive_state": state.projection(),
                "deliberation": _scheduler_projection(terminal),
                "operation_trace": operation_trace,
                "teaching_session": teaching,
                "observation_request_count": 1,
                "recognition_is_grounding": False,
                **{key: value for key, value in self.status().items() if key.endswith("authority") or key in {"second_capture_producer", "framelease_escaped"}},
            }

        scene_ref = _scene_evidence_ref(scene, selected)
        state, trace = self._complete_and_advance(
            store,
            scheduler,
            state=observation_state,
            operation=observation_operation,
            admission_reason=observation_admission,
            result_refs=(scene_ref,),
            outcome="SUCCEEDED",
            reason_code="GT2_FRESH_RESIDENT_VISUAL_EVIDENCE_RECEIVED",
            next_evidence_refs=(reference_ref, scene_ref),
            now_ms=now,
        )
        operation_trace.append(trace)

        verify_state, verify_operation, verify_admission = self._begin_operation(
            store,
            scheduler,
            operation_kind="VERIFY_BELIEF",
            subject_ref=reference_ref,
            evidence_refs=(reference_ref, scene_ref),
        )
        frame = _artifact_frame(selected)
        profile = DeclarativeObserverProfile(
            observer_id="guided_teaching.reference_patch_probe",
            observer_type=RGB_PATCH_TEMPLATE_OBSERVER,
            params={
                "template_rgb": reference["template_rgb"],
                "minimum_similarity": similarity,
                "anchor_tolerance": 24,
                "search_region": None,
            },
            output=ObserverOutputProfile(kind="entity_position", entity_role="target", entity_id="guided_teaching_reference_target"),
            enabled=True,
        )
        # Re-validate through the existing profile parser so GT2 cannot smuggle a
        # private observer parameter shape around the generic registry contract.
        profile = DeclarativeObserverProfile.from_dict(
            {
                "observer_id": profile.observer_id,
                "observer_type": profile.observer_type,
                "params": profile.params,
                "output": {
                    "kind": profile.output.kind,
                    "entity_role": profile.output.entity_role,
                    "entity_id": profile.output.entity_id,
                },
                "enabled": True,
            }
        )
        observer_result = self._observers.observe(frame, profile)
        recognized = bool(observer_result.matched)
        region = _valid_screen_region(selected.get("source_region_screen"))
        grounded = bool(recognized and region is not None and observer_result.bbox is not None)

        local_box = None
        screen_box = None
        if observer_result.bbox is not None:
            x, y, box_w, box_h = map(int, observer_result.bbox)
            local_box = {"x": x, "y": y, "width": box_w, "height": box_h}
            if region is not None:
                screen_box = {
                    "x": region["left"] + x,
                    "y": region["top"] + y,
                    "width": box_w,
                    "height": box_h,
                }
        observer_payload = {
            "observer_type": RGB_PATCH_TEMPLATE_OBSERVER,
            "artifact_id": _stable_text(selected.get("artifact_id")),
            "artifact_role": role,
            "scene_evidence_ref": scene_ref,
            "matched": recognized,
            "confidence": float(observer_result.confidence),
            "reason": observer_result.reason,
            "local_box": local_box,
            "screen_box": screen_box,
        }
        observer_ref = _typed_hash_ref("teaching-observer-evidence", observer_payload)
        source_artifact_path = Path(_require_identifier(selected.get("path"), code="GT2_SCENE_ARTIFACT_PATH_REQUIRED")).expanduser().resolve(strict=False)
        source_artifact_sha256 = _stable_text(selected.get("sha256"))
        if source_artifact_sha256 and not source_artifact_sha256.startswith("sha256:"):
            source_artifact_sha256 = "sha256:" + source_artifact_sha256
        inspection_source = {
            "artifact_id": _stable_text(selected.get("artifact_id")),
            "artifact_role": role,
            "artifact_path": str(source_artifact_path),
            "artifact_suffix": source_artifact_path.suffix.lower() or ".png",
            "artifact_sha256": source_artifact_sha256,
            "source_frame_manifest": dict(selected.get("source_frame_manifest") or {}),
            "source_region_screen": region or {},
            "observer": observer_payload,
            "candidate_regions": ([local_box] if local_box is not None else []),
            "raw_pixel_payload_included": False,
            "recapture_required": False,
        }
        if grounded:
            probe_outcome = PROBE_GROUNDED
            grounding_reason = "fresh_scene_artifact_identity_and_screen_region_proven"
        elif recognized:
            probe_outcome = PROBE_RECOGNIZED_NOT_GROUNDED
            grounding_reason = "screen_region_unproven"
        else:
            probe_outcome = PROBE_NOT_RECOGNIZED
            grounding_reason = "reference_template_not_recognized"
        result_payload = {
            "reference_evidence_ref": reference_ref,
            "scene_evidence_ref": scene_ref,
            "observer_evidence_ref": observer_ref,
            "outcome": probe_outcome,
            "recognized": recognized,
            "grounded": grounded,
            "confidence": round(float(observer_result.confidence), 9),
            "screen_box": screen_box,
        }
        result_ref = _typed_hash_ref("teaching-visual-probe-result", result_payload)
        belief = CognitiveBelief(
            belief_id=f"belief.{uuid.uuid4().hex}",
            proposition="The reference target is present and screen-grounded in the current fresh scene.",
            confidence=float(observer_result.confidence) if grounded else (0.5 if recognized else 0.0),
            supporting_evidence_refs=(reference_ref, scene_ref, observer_ref) if grounded else (),
            conflicting_evidence_refs=() if grounded else (observer_ref,),
            freshness="FRESH",
            source_kind="guided_teaching_visual_probe",
            source_ref=result_ref,
        )
        state, trace = self._complete_and_advance(
            store,
            scheduler,
            state=verify_state,
            operation=verify_operation,
            admission_reason=verify_admission,
            result_refs=(observer_ref, result_ref),
            outcome="SUCCEEDED",
            reason_code=(
                "GT2_REFERENCE_TARGET_GROUNDED"
                if grounded
                else "GT2_REFERENCE_TARGET_RECOGNITION_CHECK_COMPLETED"
            ),
            next_evidence_refs=(reference_ref, scene_ref, observer_ref, result_ref),
            beliefs=(belief,),
            open_questions=(),
            confidence_summary=CognitiveConfidenceSummary(
                overall_confidence=float(belief.confidence),
                evidence_coverage=1.0 if grounded else 0.75,
                uncertainty_count=0,
                contradiction_count=0,
            ),
            now_ms=now,
        )
        operation_trace.append(trace)
        terminal = scheduler.finish(reason_code="COMPLETED")
        teaching = self._record_teaching_attempt(
            session_id=session_id,
            reference_evidence_ref=reference_ref,
            result_ref=result_ref,
            evidence_refs=(reference_ref, scene_ref, observer_ref, result_ref),
            probe_outcome=probe_outcome,
            expected_revision=expected_session_revision,
        )

        return {
            "schema": GUIDED_TEACHING_VISUAL_PROBE_SCHEMA,
            "contract": GUIDED_TEACHING_VISUAL_PROBE_CONTRACT,
            "ok": True,
            "outcome": probe_outcome,
            "reason": {
                PROBE_GROUNDED: "GT2_REFERENCE_TARGET_GROUNDED",
                PROBE_RECOGNIZED_NOT_GROUNDED: "GT2_REFERENCE_TARGET_RECOGNIZED_GROUNDING_UNPROVEN",
                PROBE_NOT_RECOGNIZED: "GT2_REFERENCE_TARGET_NOT_RECOGNIZED",
            }[probe_outcome],
            "reference": {key: value for key, value in reference.items() if key != "template_rgb"},
            "scene": {
                "scene_evidence_ref": scene_ref,
                "artifact_id": _stable_text(selected.get("artifact_id")),
                "artifact_role": role,
                "frame_id": frame.frame_id,
                "coordinate_space": frame.coordinate_space,
                "source_region_screen": region or {},
            },
            "recognition": {
                "recognized": recognized,
                "confidence": float(observer_result.confidence),
                "observer_type": RGB_PATCH_TEMPLATE_OBSERVER,
                "observer_reason": observer_result.reason,
                "local_box": local_box,
            },
            "grounding": {
                "grounded": grounded,
                "reason": grounding_reason,
                "screen_box": screen_box,
            },
            "evidence_refs": [reference_ref, scene_ref, observer_ref, result_ref],
            "probe_result_ref": result_ref,
            "inspection_source": inspection_source,
            "cognitive_state": state.projection(),
            "deliberation": _scheduler_projection(terminal),
            "operation_trace": operation_trace,
            "teaching_session": teaching,
            "observation_request_count": 1,
            "recognition_is_grounding": False,
            **{key: value for key, value in self.status().items() if key.endswith("authority") or key in {"second_capture_producer", "framelease_escaped"}},
        }


__all__ = [
    "GUIDED_TEACHING_VISUAL_PROBE_SCHEMA",
    "GUIDED_TEACHING_VISUAL_PROBE_CONTRACT",
    "PROBE_GROUNDED",
    "PROBE_RECOGNIZED_NOT_GROUNDED",
    "PROBE_NOT_RECOGNIZED",
    "PROBE_FAILED",
    "GuidedTeachingVisualProbeError",
    "GuidedTeachingVisualPerceptionProbeService",
]
