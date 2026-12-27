from __future__ import annotations

from automation_studio.background_work_diagnostics import background_work, observe_background_work

"""LS2 Resident learning orchestration over the accepted LS1 provenance gate.

This service is deliberately an *orchestrator*, not a new observation or execution
backend.  Manual supervised learning reuses the already-materialized HD2 recording
service.  Autonomous ambient learning reuses the Resident visual-context service's
existing atomically paired fresh SceneState + detached visual evidence path and
persists only detached evidence copies.

No RuntimePlan, Runner, Controller, input dispatch, capture producer, shell, model,
or semantic truth authority is introduced here.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import threading
import time
import uuid
from typing import Any, Callable, Mapping

from automation_studio.learning_session_provenance import (
    LEARNING_MODE_AUTONOMOUS_AMBIENT,
    LEARNING_MODE_MANUAL_SUPERVISED,
    LEARNING_STATE_ACTIVE,
)


RESIDENT_LEARNING_ORCHESTRATION_SCHEMA = "resident_learning_orchestration_v0_1"
RESIDENT_LEARNING_ORCHESTRATION_CONTRACT = (
    "resident_owned_ls2_orchestration_over_ls1_manual_or_ambient_eligibility_manual_reuses_existing_hd2_"
    "recording_and_existing_resident_visual_evidence_path_ambient_reuses_existing_atomic_scene_visual_"
    "observation_path_exact_foreground_and_learning_provenance_bound_no_second_capture_no_second_input_"
    "observer_no_runtimeplan_runner_controller_input_dispatch_model_or_semantic_truth_authority_v0_1"
)
AMBIENT_LEARNING_OBSERVATION_SCHEMA = "ambient_learning_observation_evidence_v0_1"
AMBIENT_LEARNING_OBSERVATION_CONTRACT = (
    "durable_detached_ambient_learning_observation_over_existing_resident_atomic_scene_visual_evidence_"
    "ls1_provenance_and_exact_foreground_bound_no_human_demonstration_claim_no_raw_input_semantic_truth_"
    "capability_registry_blueprint_runtime_capture_or_input_authority_v0_1"
)

DEFAULT_ORCHESTRATION_POLL_INTERVAL_MS = 200
MIN_ORCHESTRATION_POLL_INTERVAL_MS = 50
DEFAULT_AMBIENT_SAMPLE_INTERVAL_MS = 2_000
MIN_AMBIENT_SAMPLE_INTERVAL_MS = 500
DEFAULT_MANUAL_SCENE_SAMPLE_INTERVAL_MS = 1_000
MAX_RECENT_RECEIPTS = 64
MAX_AMBIENT_ARTIFACT_BYTES = 64 * 1024 * 1024

NowMs = Callable[[], int]
AmbientEvidenceProvider = Callable[[], Mapping[str, Any]]
ForegroundProvider = Callable[[], Mapping[str, Any]]


class ResidentLearningOrchestrationError(RuntimeError):
    pass


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    ).encode("utf-8")


def _sha256_payload(payload: Any) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    temp.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, path)


def _foreground_current(payload: Mapping[str, Any]) -> dict[str, Any]:
    current = payload.get("current") if isinstance(payload, Mapping) else None
    if isinstance(current, Mapping):
        return dict(current)
    if any(key in payload for key in ("hwnd", "process_id", "process_executable")):
        return dict(payload)
    return {}


def _artifact_hash_text(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text[7:] if text.startswith("sha256:") else text


@dataclass(frozen=True, slots=True)
class AmbientLearningObservationReceipt:
    evidence_id: str
    evidence_hash: str
    recorded_at_ms: int
    source_episode_session_id: str
    source_learning_correlation_ref: str
    source_foreground_hwnd: int
    source_foreground_process_id: int
    source_foreground_process_executable: str
    durable_artifact_count: int
    semantic_review_eligible: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "ambient_learning_observation_receipt_v0_1",
            "evidence_id": self.evidence_id,
            "evidence_hash": self.evidence_hash,
            "recorded_at_ms": int(self.recorded_at_ms),
            "source_learning_session_id": self.source_episode_session_id,
            "source_learning_correlation_ref": self.source_learning_correlation_ref,
            "source_foreground_hwnd": int(self.source_foreground_hwnd),
            "source_foreground_process_id": int(self.source_foreground_process_id),
            "source_foreground_process_executable": self.source_foreground_process_executable,
            "durable_artifact_count": int(self.durable_artifact_count),
            "semantic_review_eligible": bool(self.semantic_review_eligible),
            "human_demonstration_claimed": False,
            "semantic_truth_authority": False,
            "capability_promotion_authority": False,
            "capture_authority": False,
            "input_authority": False,
        }


class AmbientLearningObservationRepository:
    """Durable detached ambient evidence; never owns Capture or observation."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.samples_root = self.root / "samples"
        self.artifacts_root = self.root / "artifacts"
        self.samples_root.mkdir(parents=True, exist_ok=True)
        self.artifacts_root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def _durable_artifact(self, artifact: Mapping[str, Any]) -> dict[str, Any]:
        source = Path(str(artifact.get("path", "") or "")).expanduser().resolve(strict=False)
        if not source.is_file():
            raise ResidentLearningOrchestrationError("LS2_AMBIENT_VISUAL_ARTIFACT_MISSING")
        size = int(source.stat().st_size)
        if size <= 0 or size > MAX_AMBIENT_ARTIFACT_BYTES:
            raise ResidentLearningOrchestrationError("LS2_AMBIENT_VISUAL_ARTIFACT_SIZE_INVALID")
        expected = _artifact_hash_text(artifact.get("sha256"))
        actual = _file_sha256(source)
        if expected and expected != actual:
            raise ResidentLearningOrchestrationError("LS2_AMBIENT_VISUAL_ARTIFACT_HASH_MISMATCH")
        digest = expected or actual
        suffix = ".png" if str(artifact.get("mime_type", "") or "").lower() == "image/png" else ".bin"
        destination = self.artifacts_root / f"{digest}{suffix}"
        if destination.exists():
            if _file_sha256(destination) != digest:
                raise ResidentLearningOrchestrationError("LS2_AMBIENT_CONTENT_ADDRESSED_COLLISION")
        else:
            temp = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
            shutil.copyfile(source, temp)
            if _file_sha256(temp) != digest:
                temp.unlink(missing_ok=True)
                raise ResidentLearningOrchestrationError("LS2_AMBIENT_VISUAL_COPY_HASH_MISMATCH")
            os.replace(temp, destination)
        return {
            "artifact_sha256": f"sha256:{digest}",
            "artifact_relative_path": str(destination.relative_to(self.root)).replace("\\", "/"),
            "mime_type": str(artifact.get("mime_type", "") or ""),
            "width": int(artifact.get("width", 0) or 0),
            "height": int(artifact.get("height", 0) or 0),
            "byte_size": size,
            "role": str(artifact.get("role", "") or "visual"),
            "source_frame_manifest": deepcopy(dict(artifact.get("source_frame_manifest", {}) or {})),
            "source_region_screen": deepcopy(dict(artifact.get("source_region_screen", {}) or {})),
            "source_region_frame": deepcopy(dict(artifact.get("source_region_frame", {}) or {})),
            "durable_copy": True,
            "source_ephemeral_artifact_not_adopted": True,
        }

    def append(
        self,
        *,
        learning_provenance: Mapping[str, Any],
        eligibility: Mapping[str, Any],
        foreground: Mapping[str, Any],
        paired_evidence: Mapping[str, Any],
        recorded_at_ms: int,
    ) -> AmbientLearningObservationReceipt:
        evidence = dict(paired_evidence)
        if evidence.get("ok") is not True:
            raise ResidentLearningOrchestrationError(
                f"LS2_AMBIENT_PAIRED_EVIDENCE_UNAVAILABLE:{evidence.get('reason', '')}"
            )
        if evidence.get("single_detached_source_frame") is not True:
            raise ResidentLearningOrchestrationError("LS2_AMBIENT_SINGLE_DETACHED_SOURCE_FRAME_REQUIRED")
        if evidence.get("second_capture_producer") is not False:
            raise ResidentLearningOrchestrationError("LS2_AMBIENT_SECOND_CAPTURE_PRODUCER_FORBIDDEN")
        if evidence.get("execution_authority") is not False or evidence.get("input_authority") is not False:
            raise ResidentLearningOrchestrationError("LS2_AMBIENT_PROVIDER_AUTHORITY_INVALID")
        scene = evidence.get("scene_state")
        if not isinstance(scene, Mapping) or dict(scene).get("fresh") is not True:
            raise ResidentLearningOrchestrationError("LS2_AMBIENT_FRESH_SCENE_REQUIRED")
        source_artifacts = [
            dict(item)
            for item in list(evidence.get("artifacts", []) or [])
            if isinstance(item, Mapping)
        ]
        if not source_artifacts:
            raise ResidentLearningOrchestrationError("LS2_AMBIENT_VISUAL_ARTIFACT_REQUIRED")
        with self._lock:
            durable_artifacts = [self._durable_artifact(item) for item in source_artifacts]
            session_id = str(learning_provenance.get("session_id", "") or "")
            correlation_ref = str(learning_provenance.get("correlation_ref", "") or "")
            evidence_body = {
                "schema": AMBIENT_LEARNING_OBSERVATION_SCHEMA,
                "contract": AMBIENT_LEARNING_OBSERVATION_CONTRACT,
                "recorded_at_ms": int(recorded_at_ms),
                "learning_session_provenance": deepcopy(dict(learning_provenance)),
                "eligibility_at_capture": deepcopy(dict(eligibility)),
                "foreground_identity": {
                    "hwnd": int(foreground.get("hwnd", 0) or 0),
                    "process_id": int(foreground.get("process_id", 0) or 0),
                    "process_executable": str(foreground.get("process_executable", "") or ""),
                    "title_used_as_identity": False,
                },
                "scene_state": deepcopy(dict(scene)),
                "visual_artifacts": durable_artifacts,
                "source_single_detached_frame": True,
                "human_demonstration_claimed": False,
                "raw_human_input_required": False,
                "ambient_observation_only": True,
                "semantic_review_eligible": bool(learning_provenance.get("semantic_review_eligible", False)),
                "semantic_grounding_performed": False,
                "semantic_truth_authority": False,
                "capability_candidate_formed": False,
                "registry_mutated": False,
                "blueprint_materialized": False,
                "runtime_plan_constructed": False,
                "runner_invoked": False,
                "capture_authority": False,
                "second_capture_producer": False,
                "input_observation_authority": False,
                "input_dispatch_authority": False,
            }
            evidence_hash = _sha256_payload(evidence_body)
            evidence_id = f"ambient.learning.observation.{evidence_hash[7:31]}"
            payload = dict(evidence_body)
            payload["evidence_id"] = evidence_id
            payload["evidence_hash"] = evidence_hash
            sample_path = self.samples_root / f"{evidence_hash[7:]}.json"
            if not sample_path.exists():
                _atomic_write_json(sample_path, payload)
            return AmbientLearningObservationReceipt(
                evidence_id=evidence_id,
                evidence_hash=evidence_hash,
                recorded_at_ms=int(recorded_at_ms),
                source_episode_session_id=session_id,
                source_learning_correlation_ref=correlation_ref,
                source_foreground_hwnd=int(foreground.get("hwnd", 0) or 0),
                source_foreground_process_id=int(foreground.get("process_id", 0) or 0),
                source_foreground_process_executable=str(foreground.get("process_executable", "") or ""),
                durable_artifact_count=len(durable_artifacts),
                semantic_review_eligible=bool(learning_provenance.get("semantic_review_eligible", False)),
            )

    @observe_background_work('resident_learning_orchestration.AmbientLearningObservationRepository.diagnostics', counter='filesystem_scan_calls')
    def diagnostics(self) -> dict[str, Any]:
        with self._lock:
            return {
                "schema": "ambient_learning_observation_repository_v0_1",
                "root": str(self.root),
                "sample_count": sum(1 for _ in self.samples_root.glob("*.json")),
                "artifact_count": sum(1 for _ in self.artifacts_root.iterdir() if _.is_file()),
                "durable_detached_evidence": True,
                "raw_capture_state_persisted": False,
                "framelease_persisted": False,
                "runtime_plan_persisted": False,
                "runner_persisted": False,
                "input_ownership_persisted": False,
            }


class ResidentLearningOrchestrationService:
    """Consumes LS1 eligibility and coordinates existing Resident evidence paths."""

    def __init__(
        self,
        *,
        learning_session_service: Any,
        human_demonstration_recording: Any,
        ambient_evidence_provider: AmbientEvidenceProvider,
        foreground_provider: ForegroundProvider,
        ambient_repository: AmbientLearningObservationRepository,
        now_ms: NowMs | None = None,
        poll_interval_ms: int = DEFAULT_ORCHESTRATION_POLL_INTERVAL_MS,
        ambient_sample_interval_ms: int = DEFAULT_AMBIENT_SAMPLE_INTERVAL_MS,
        manual_scene_sample_interval_ms: int = DEFAULT_MANUAL_SCENE_SAMPLE_INTERVAL_MS,
        evidence_projection_sink: Any | None = None,
    ) -> None:
        self._learning = learning_session_service
        self._recording = human_demonstration_recording
        self._ambient_provider = ambient_evidence_provider
        self._foreground_provider = foreground_provider
        self._ambient_repository = ambient_repository
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._poll_interval_ms = max(MIN_ORCHESTRATION_POLL_INTERVAL_MS, int(poll_interval_ms))
        self._ambient_sample_interval_ms = max(MIN_AMBIENT_SAMPLE_INTERVAL_MS, int(ambient_sample_interval_ms))
        self._manual_scene_sample_interval_ms = max(100, int(manual_scene_sample_interval_ms))
        self._evidence_projection_sink = evidence_projection_sink
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._reconcile_lock = threading.RLock()
        self._unsubscribe_learning_wake: Callable[[], None] | None = None
        self._thread: threading.Thread | None = None
        self._manual_recording_owned = False
        self._manual_recording_session_id = ""
        self._manual_episode_id = ""
        self._manual_start_count = 0
        self._manual_terminal_stop_in_progress = False
        self._manual_last_result: dict[str, Any] = {}
        self._last_ambient_sample_at_ms = 0
        self._ambient_sample_count = 0
        self._recent_ambient_receipts: list[dict[str, Any]] = []
        self._last_mode = ""
        self._last_state = "STOPPED"
        self._last_reason = ""
        self._last_error = ""
        self._last_reconciled_at_ms = 0
        self._projection_notification_count = 0
        self._projection_notification_error_count = 0
        self._projection_notification_last_error = ""


    def set_evidence_projection_sink(self, sink: Any | None) -> None:
        with self._lock:
            self._evidence_projection_sink = sink

    def _notify_manual_projection_sink(self, recording_result: Mapping[str, Any]) -> None:
        sink = self._evidence_projection_sink
        if sink is None:
            return
        try:
            sink.enqueue_manual_recording_result(recording_result)
            with self._lock:
                self._projection_notification_count += 1
                self._projection_notification_last_error = ""
        except Exception as exc:
            with self._lock:
                self._projection_notification_error_count += 1
                self._projection_notification_last_error = f"{type(exc).__name__}:{exc}"

    def _notify_ambient_projection_sink(self, receipt: Mapping[str, Any], provenance: Mapping[str, Any]) -> None:
        sink = self._evidence_projection_sink
        if sink is None:
            return
        try:
            sink.enqueue_ambient_observation_receipt(receipt, learning_provenance=provenance)
            with self._lock:
                self._projection_notification_count += 1
                self._projection_notification_last_error = ""
        except Exception as exc:
            with self._lock:
                self._projection_notification_error_count += 1
                self._projection_notification_last_error = f"{type(exc).__name__}:{exc}"

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._wake.clear()
            subscribe = getattr(self._learning, '_subscribe_orchestration_wake', None)
            if callable(subscribe) and self._unsubscribe_learning_wake is None:
                self._unsubscribe_learning_wake = subscribe(self.poke)
            self._thread = threading.Thread(
                target=self._loop,
                name="koyori-resident-learning-orchestrator",
                daemon=True,
            )
            self._thread.start()
        self.poke()

    def poke(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            # Clear before evaluating current state, so a concurrent arm/stop
            # cannot be lost between the state read and Event.wait().
            self._wake.clear()
            if self._stop.is_set():
                return
            try:
                with self._reconcile_lock:
                    self._reconcile(project_status=False)
            except Exception as exc:
                with self._lock:
                    self._last_error = f"{type(exc).__name__}:{exc}"
            armed = getattr(self._learning, '_orchestration_armed', None)
            event_driven_idle = self._unsubscribe_learning_wake is not None and callable(armed) and not armed()
            self._wake.wait(None if event_driven_idle else self._poll_interval_ms / 1000.0)

    def _recording_control_status(self) -> dict[str, Any]:
        """Read the recording owner's live control facts, not its repositories."""
        reader = getattr(self._recording, '_orchestration_status', None)
        if not callable(reader):
            return self._recording_status()  # Existing injected adapters.
        value = reader()
        return dict(value) if isinstance(value, Mapping) else {}

    @observe_background_work('resident_learning_orchestration.recording_status')
    def _recording_status(self) -> dict[str, Any]:
        try:
            value = self._recording.status()
        except Exception as exc:
            return {"active": False, "last_error": f"{type(exc).__name__}:{exc}"}
        return dict(value) if isinstance(value, Mapping) else {}

    def _start_manual_recording(self, status: Mapping[str, Any]) -> None:
        provenance = dict(status.get("provenance", {}) or {})
        target = dict(provenance.get("target_window_identity", {}) or {})
        hwnd = int(target.get("hwnd", 0) or 0)
        if hwnd <= 0:
            raise ResidentLearningOrchestrationError("LS2_MANUAL_TARGET_IDENTITY_REQUIRED")
        existing = self._recording_control_status()
        if bool(existing.get("active", False)):
            with self._lock:
                if not self._manual_recording_owned:
                    self._last_reason = "MANUAL_RECORDING_CONFLICT_EXISTING_NON_ORCHESTRATED_RECORDING"
            return
        now = int(self._now_ms())
        with self._lock:
            ordinal = self._manual_start_count + 1
        learning_session_id = str(provenance.get("session_id", "") or "learning.manual")
        safe_session = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in learning_session_id)[:96]
        recording_session_id = f"learning.orchestrated.manual.{safe_session}.{now}.{ordinal}"
        episode_id = f"learning.manual.episode.{safe_session}.{now}.{ordinal}"
        binding_ref = str(target.get("window_binding_ref", "") or "")
        if not binding_ref:
            binding_ref = f"learning-window:{int(target.get('process_id', 0) or 0)}:{hwnd}"
        result = self._recording.begin(
            episode_id=episode_id,
            session_id=recording_session_id,
            environment_ref="resident.learning.manual",
            window_binding_ref=binding_ref,
            target_hwnd=hwnd,
            correlation_refs=[f"learning-orchestration:{learning_session_id}"],
            artifact_hashes=[],
            scene_sample_interval_ms=self._manual_scene_sample_interval_ms,
            record_visual_evidence=True,
            suppress_manual_completion_control_suffix=True,
        )
        with self._lock:
            self._manual_recording_owned = True
            self._manual_recording_session_id = recording_session_id
            self._manual_episode_id = episode_id
            self._manual_start_count = ordinal
            self._manual_last_result = deepcopy(dict(result or {}))
            self._last_reason = "MANUAL_EXISTING_HD2_RECORDING_STARTED"
            self._last_error = ""

    def _ambient_foreground(self, eligibility: Mapping[str, Any]) -> dict[str, Any]:
        try:
            raw = self._foreground_provider()
        except Exception:
            raw = {}
        current = _foreground_current(dict(raw) if isinstance(raw, Mapping) else {})
        if not current:
            current = {
                "hwnd": int(eligibility.get("foreground_hwnd", 0) or 0),
                "process_id": int(eligibility.get("foreground_process_id", 0) or 0),
                "process_executable": str(eligibility.get("foreground_process_executable", "") or ""),
            }
        return current

    def _sample_ambient(self, status: Mapping[str, Any]) -> None:
        now = int(self._now_ms())
        with self._lock:
            if self._last_ambient_sample_at_ms and now - self._last_ambient_sample_at_ms < self._ambient_sample_interval_ms:
                self._last_reason = "AMBIENT_ACTIVE_WAITING_SAMPLE_INTERVAL"
                return
        provenance = dict(status.get("provenance", {}) or {})
        eligibility = dict(status.get("eligibility", {}) or {})
        foreground = self._ambient_foreground(eligibility)
        if int(foreground.get("hwnd", 0) or 0) <= 0:
            raise ResidentLearningOrchestrationError("LS2_AMBIENT_FOREGROUND_IDENTITY_REQUIRED")
        evidence = self._ambient_provider()
        receipt = self._ambient_repository.append(
            learning_provenance=provenance,
            eligibility=eligibility,
            foreground=foreground,
            paired_evidence=evidence,
            recorded_at_ms=now,
        )
        payload = receipt.to_dict()
        self._notify_ambient_projection_sink(payload, provenance)
        with self._lock:
            self._last_ambient_sample_at_ms = now
            self._ambient_sample_count += 1
            self._recent_ambient_receipts.append(payload)
            self._recent_ambient_receipts = self._recent_ambient_receipts[-MAX_RECENT_RECEIPTS:]
            self._last_reason = "AMBIENT_EXISTING_RESIDENT_VISUAL_EVIDENCE_SAMPLED"
            self._last_error = ""

    def reconcile_once(self) -> dict[str, Any]:
        # Preserve the public full-result contract. The background loop has no
        # consumer for that display projection and never constructs it.
        with self._reconcile_lock:
            return self._reconcile(project_status=True)

    @observe_background_work('resident_learning_orchestration.ResidentLearningOrchestrationService.reconcile_once', counter='')
    def _reconcile(self, *, project_status: bool) -> dict[str, Any]:
        with background_work.span('resident_learning_orchestration.learning_refresh'):
            status = self._learning.status(refresh=True)
        if not isinstance(status, Mapping):
            raise ResidentLearningOrchestrationError("LS2_LEARNING_STATUS_INVALID")
        data = dict(status)
        now = int(self._now_ms())
        armed = bool(data.get("armed", False))
        mode = str(data.get("mode", "") or "")
        state = str(data.get("state", "") or "")
        eligibility = dict(data.get("eligibility", {}) or {})
        allowed = bool(eligibility.get("evidence_acceptance_allowed", False))
        with self._lock:
            self._last_mode = mode
            self._last_state = state or "STOPPED"
            self._last_reconciled_at_ms = now

        if not armed:
            with self._lock:
                owned = self._manual_recording_owned
            if owned:
                # LS1 may also be stopped outside the local-control handler.
                # Never retain our recorder or capture an out-of-scope after.
                self.prepare_learning_stop(reason='learning_session_stopped_externally')
            with self._lock:
                self._manual_terminal_stop_in_progress = False
                self._last_reason = "LEARNING_SESSION_NOT_ARMED"
            return self.status(refresh_learning=False) if project_status else {}

        if mode == LEARNING_MODE_MANUAL_SUPERVISED:
            with self._lock:
                terminal_stop_in_progress = bool(self._manual_terminal_stop_in_progress)
            if terminal_stop_in_progress:
                with self._lock:
                    self._last_reason = "MANUAL_TERMINAL_STOP_IN_PROGRESS"
                return self.status(refresh_learning=False) if project_status else {}
            if allowed and state == LEARNING_STATE_ACTIVE:
                with self._lock:
                    owned = bool(self._manual_recording_owned)
                if owned and not bool(self._recording_control_status().get("active", False)):
                    with self._lock:
                        self._manual_recording_owned = False
                        self._manual_recording_session_id = ""
                        self._manual_episode_id = ""
                        self._last_reason = "MANUAL_OWNED_RECORDING_ENDED_EXTERNALLY_RESTARTING"
                    owned = False
                if not owned:
                    self._start_manual_recording(data)
                else:
                    with self._lock:
                        self._last_reason = "MANUAL_EXISTING_HD2_RECORDING_ACTIVE"
            else:
                with self._lock:
                    self._last_reason = "MANUAL_RECORDING_HELD_PAUSED_BY_LS1_GATE" if self._manual_recording_owned else "MANUAL_WAITING_FOR_EXACT_TARGET_FOREGROUND"
            return self.status(refresh_learning=False) if project_status else {}

        if mode == LEARNING_MODE_AUTONOMOUS_AMBIENT:
            if allowed and state == LEARNING_STATE_ACTIVE:
                self._sample_ambient(data)
            else:
                with self._lock:
                    self._last_reason = "AMBIENT_SAMPLING_PAUSED_BY_LS1_GATE"
            return self.status(refresh_learning=False) if project_status else {}

        with self._lock:
            self._last_reason = "LEARNING_MODE_UNSUPPORTED_BY_ORCHESTRATOR"
        return self.status(refresh_learning=False) if project_status else {}

    def prepare_learning_stop(self, *, reason: str = "explicit_stop", timeout_s: float = 2.0) -> dict[str, Any]:
        with self._reconcile_lock:
            return self._prepare_learning_stop(reason=reason, timeout_s=timeout_s)

    def _prepare_learning_stop(self, *, reason: str, timeout_s: float) -> dict[str, Any]:
        """Finalize/abort only the HD2 recording this orchestrator itself started.

        If the exact manual target is no longer eligible, HD2's normal ``end``
        would acquire an out-of-scope final SceneState.  LS2 therefore fails safe
        by aborting that *owned* recording rather than contaminating a committed
        human-demonstration episode with another foreground application.
        """

        with self._lock:
            self._manual_terminal_stop_in_progress = True
        learning_status = self._learning.status(refresh=True)
        eligibility = dict(learning_status.get("eligibility", {}) or {}) if isinstance(learning_status, Mapping) else {}
        active_allowed = bool(eligibility.get("evidence_acceptance_allowed", False))
        result: dict[str, Any] = {
            "schema": RESIDENT_LEARNING_ORCHESTRATION_SCHEMA,
            "manual_recording_owned": False,
            "manual_recording_terminal_action": "none",
            "manual_recording_result": {},
            "reason": str(reason or "explicit_stop"),
        }
        with self._lock:
            owned = bool(self._manual_recording_owned)
        if owned:
            result["manual_recording_owned"] = True
            recording_status = self._recording_control_status()
            if bool(recording_status.get("active", False)):
                if active_allowed:
                    try:
                        ended = self._recording.end(timeout_s=timeout_s)
                        result["manual_recording_terminal_action"] = "committed"
                        result["manual_recording_result"] = deepcopy(dict(ended or {}))
                    except Exception as exc:
                        aborted = self._recording.abort(
                            reason=f"ls2_end_failed:{type(exc).__name__}:{exc}",
                            timeout_s=timeout_s,
                        )
                        result["manual_recording_terminal_action"] = "aborted_after_end_failure"
                        result["manual_recording_result"] = deepcopy(dict(aborted or {}))
                else:
                    aborted = self._recording.abort(
                        reason="ls2_learning_stopped_while_manual_target_not_eligible",
                        timeout_s=timeout_s,
                    )
                    result["manual_recording_terminal_action"] = "aborted_out_of_scope_final_boundary_forbidden"
                    result["manual_recording_result"] = deepcopy(dict(aborted or {}))
            with self._lock:
                self._manual_recording_owned = False
                self._manual_recording_session_id = ""
                self._manual_episode_id = ""
                self._manual_last_result = deepcopy(result["manual_recording_result"])
            if result["manual_recording_terminal_action"] == "committed":
                self._notify_manual_projection_sink(result["manual_recording_result"])
        return result

    @observe_background_work('resident_learning_orchestration.status_projection')
    def status(self, *, refresh_learning: bool = False) -> dict[str, Any]:
        with background_work.span('resident_learning_orchestration.learning_readback'):
            learning = self._learning.status(refresh=refresh_learning)
        recording = self._recording_status()
        with self._lock:
            recent = deepcopy(self._recent_ambient_receipts)
            payload = {
                "schema": RESIDENT_LEARNING_ORCHESTRATION_SCHEMA,
                "contract": RESIDENT_LEARNING_ORCHESTRATION_CONTRACT,
                "running": bool(self._thread is not None and self._thread.is_alive()),
                "last_mode": self._last_mode,
                "last_state": self._last_state,
                "last_reason": self._last_reason,
                "last_error": self._last_error,
                "last_reconciled_at_ms": int(self._last_reconciled_at_ms),
                "manual_recording_owned": bool(self._manual_recording_owned),
                "manual_recording_session_id": self._manual_recording_session_id,
                "manual_episode_id": self._manual_episode_id,
                "manual_recording_start_count": int(self._manual_start_count),
                "manual_terminal_stop_in_progress": bool(self._manual_terminal_stop_in_progress),
                "manual_existing_hd2_recording_reused": True,
                "manual_alt_tab_pause_is_ls1_evidence_gate": True,
                "manual_out_of_scope_stop_commits_foreign_scene": False,
                "ambient_sample_count": int(self._ambient_sample_count),
                "ambient_sample_interval_ms": int(self._ambient_sample_interval_ms),
                "ambient_existing_resident_atomic_scene_visual_path_reused": True,
                "ambient_human_demonstration_claimed": False,
                "recent_ambient_receipts": recent,
                "learning_evidence_projection_sink_attached": self._evidence_projection_sink is not None,
                "projection_notification_count": int(self._projection_notification_count),
                "projection_notification_error_count": int(self._projection_notification_error_count),
                "projection_notification_last_error": self._projection_notification_last_error,
                "learning_session": deepcopy(dict(learning or {})) if isinstance(learning, Mapping) else {},
                "human_demonstration_recording": recording,
                "ambient_repository": self._ambient_repository.diagnostics(),
                "automatic_application_launch": False,
                "second_capture_producer": False,
                "second_input_observer": False,
                "input_dispatch_authority": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "controller_authority": False,
                "model_invoked": False,
                "semantic_truth_authority": False,
                "capability_promotion_authority": False,
            }
        return payload

    def close(self, *, timeout_s: float = 1.0) -> dict[str, Any]:
        self._stop.set()
        self._wake.set()
        unsubscribe = self._unsubscribe_learning_wake
        self._unsubscribe_learning_wake = None
        if unsubscribe is not None:
            unsubscribe()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(max(0.0, float(timeout_s)))
        with self._lock:
            self._thread = None
        terminal = self.prepare_learning_stop(reason="resident_learning_orchestrator_close", timeout_s=max(0.05, float(timeout_s)))
        return {
            "schema": RESIDENT_LEARNING_ORCHESTRATION_SCHEMA,
            "ok": True,
            "closed": True,
            "manual_terminal": terminal,
            "second_capture_producer": False,
            "input_dispatch_authority": False,
        }


__all__ = [
    "RESIDENT_LEARNING_ORCHESTRATION_SCHEMA",
    "RESIDENT_LEARNING_ORCHESTRATION_CONTRACT",
    "AMBIENT_LEARNING_OBSERVATION_SCHEMA",
    "AMBIENT_LEARNING_OBSERVATION_CONTRACT",
    "AmbientLearningObservationRepository",
    "AmbientLearningObservationReceipt",
    "ResidentLearningOrchestrationError",
    "ResidentLearningOrchestrationService",
]
