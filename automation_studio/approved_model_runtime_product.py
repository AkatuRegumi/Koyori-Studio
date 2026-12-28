from __future__ import annotations

import hashlib
import inspect
import json
import math
import time
import threading
from concurrent.futures import CancelledError, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from automation_studio.blueprint_v2.models import BlueprintV2Project
from automation_studio.model_resource_registry import ModelResourceRegistry
from automation_studio.persistent_yolo_inference import (
    PersistentUltralyticsYOLOSession,
    PersistentYOLOInferenceError,
)
from automation_studio.unified_perception import (
    APPROVED_RGB_LINEAR_MODEL_OBSERVER,
    DeclarativeObserverProfile,
    ObserverInstanceResult,
    ObserverResult,
    ObserverRuntimeRegistry,
    YOLO_DETECT_OBSERVER,
)

APPROVED_MODEL_RUNTIME_CONTRACT = "approved_model_resource_readonly_runtime_admission_v0_1"
APPROVED_RGB_LINEAR_ARTIFACT_KIND = "approved_rgb_linear_classifier_artifact_v0_1"
APPROVED_RGB_LINEAR_MODEL_SCHEMA = "approved_rgb_linear_classifier_model_v0_1"
YOLO_LOCAL_ARTIFACT_KIND = "yolo_local_artifact_v0_1"
APPROVED_YOLO_BACKENDS = ("ultralytics", "onnx_yolo")
APPROVED_YOLO_RUNTIME_CONTRACT = "approved_modelresource_persistent_isolated_yolo_observer_detectionbus_evidence_only_v0_1"
APPROVED_YOLO_STACK_RUNTIME_CONTRACT = (
    "approved_modelresource_multi_binding_persistent_isolated_yolo_observer_stack_"
    "shared_detectionbus_resolved_evidence_scenestate_no_direct_action_v0_1"
)

MODEL_STACK_OBSERVER_EXECUTION_CANONICAL = "canonical"
MODEL_STACK_OBSERVER_EXECUTION_SEQUENTIAL = "sequential"
# Historical MP5 identifier retained as a compatibility spelling for the now-promoted
# bounded multi-model schedule.  Promotion changes the default policy, not the tested
# scheduling implementation or persisted ModelResource/Blueprint contracts.
MODEL_STACK_OBSERVER_EXECUTION_BOUNDED_CONCURRENT_CANDIDATE = "bounded_concurrent_candidate"
SUPPORTED_MODEL_STACK_OBSERVER_EXECUTION_MODES = frozenset({
    MODEL_STACK_OBSERVER_EXECUTION_CANONICAL,
    MODEL_STACK_OBSERVER_EXECUTION_SEQUENTIAL,
    MODEL_STACK_OBSERVER_EXECUTION_BOUNDED_CONCURRENT_CANDIDATE,
})

# Model residency is intentionally independent from observer scheduling. MR2-MR4
# measured increasingly bounded lazy-start variants. MR5 promotes the proven policy:
# single-model stacks stay eager; multi-model stacks keep baseline observers eager and
# defer only context-gated specialized models into the existing non-blocking warm lane.
# The historical candidate spelling remains as a compatibility identifier for the
# promoted implementation; promotion changes the canonical default, not the contract.
MODEL_STACK_RESIDENCY_CANONICAL = "canonical"
MODEL_STACK_RESIDENCY_EAGER = "eager"
MODEL_STACK_RESIDENCY_ACTIVATION_INFORMED_LAZY_START_CANDIDATE = "activation_informed_lazy_start_candidate"
# MR3 candidate: keep observers that cannot be gated by contextual scope resident
# at materialization, while deferring only context-gated specialized observers.
# This is derived from the existing binding-scope activation contract; it is not
# a model selector and does not invent a second source of activation truth.
MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_LAZY_CANDIDATE = "baseline_eager_scoped_lazy_candidate"
# MR4 candidate: preserve the MR3 baseline-eager/scoped-lazy residency split,
# but when an already context-active specialized observer first needs a nonresident
# model, start that physical worker/model in a bounded background warm-start lane
# and return a non-authoritative warming observation for the current cycle.
# The observer joins normal canonical execution only after the existing session is ready.
MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_NONBLOCKING_WARM_CANDIDATE = (
    "baseline_eager_scoped_nonblocking_warm_candidate"
)
SUPPORTED_MODEL_STACK_RESIDENCY_MODES = frozenset({
    MODEL_STACK_RESIDENCY_CANONICAL,
    MODEL_STACK_RESIDENCY_EAGER,
    MODEL_STACK_RESIDENCY_ACTIVATION_INFORMED_LAZY_START_CANDIDATE,
    MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_LAZY_CANDIDATE,
    MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_NONBLOCKING_WARM_CANDIDATE,
})

MODEL_RUNTIME_BINDING_AMBIGUOUS = "MODEL_RUNTIME_BINDING_AMBIGUOUS"
MODEL_RUNTIME_ARTIFACT_DESCRIPTOR_INVALID = "MODEL_RUNTIME_ARTIFACT_DESCRIPTOR_INVALID"
MODEL_RUNTIME_ARTIFACT_PATH_INVALID = "MODEL_RUNTIME_ARTIFACT_PATH_INVALID"
MODEL_RUNTIME_ARTIFACT_NOT_FOUND = "MODEL_RUNTIME_ARTIFACT_NOT_FOUND"
MODEL_RUNTIME_ARTIFACT_HASH_MISMATCH = "MODEL_RUNTIME_ARTIFACT_HASH_MISMATCH"
MODEL_RUNTIME_MODEL_SCHEMA_INVALID = "MODEL_RUNTIME_MODEL_SCHEMA_INVALID"
MODEL_RUNTIME_EXECUTABLE_CONTENT_FORBIDDEN = "MODEL_RUNTIME_EXECUTABLE_CONTENT_FORBIDDEN"
MODEL_RUNTIME_EXTERNAL_SCENE_PROVIDER_FORBIDDEN = "MODEL_RUNTIME_EXTERNAL_SCENE_PROVIDER_FORBIDDEN"
MODEL_RUNTIME_BACKEND_UNSUPPORTED = "MODEL_RUNTIME_BACKEND_UNSUPPORTED"
MODEL_RUNTIME_CLASS_MAP_INVALID = "MODEL_RUNTIME_CLASS_MAP_INVALID"
MODEL_RUNTIME_MULTI_BINDING_UNSUPPORTED = "MODEL_RUNTIME_MULTI_BINDING_UNSUPPORTED"
MODEL_RUNTIME_ADMISSION_REQUIRED = "MODEL_RUNTIME_ADMISSION_REQUIRED"
MODEL_RUNTIME_ADMISSION_BINDING_NOT_READY = "MODEL_RUNTIME_ADMISSION_BINDING_NOT_READY"
MODEL_RUNTIME_ADMISSION_IDENTITY_MISMATCH = "MODEL_RUNTIME_ADMISSION_IDENTITY_MISMATCH"
MODEL_RUNTIME_ADMISSION_LEGACY_BINDING_UNSUPPORTED = "MODEL_RUNTIME_ADMISSION_LEGACY_BINDING_UNSUPPORTED"
MODEL_RUNTIME_YOLO_WORKER_START_FAILED = "MODEL_RUNTIME_YOLO_WORKER_START_FAILED"
MODEL_RUNTIME_CLEANUP_INCOMPLETE = "MODEL_RUNTIME_CLEANUP_INCOMPLETE"
MODEL_STACK_CLEANUP_TIMEOUT_SECONDS = 8.0


class ApprovedModelRuntimeError(RuntimeError):
    def __init__(self, code: str, detail: str) -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(f"{self.code}: {self.detail}")


def _require_yolo_health(model: "LoadedYoloArtifact") -> None:
    from automation_studio.device_health_admission import DeviceHealthAdmissionError, require_device_health_admission
    try:
        require_device_health_admission(workload="model_materialization", device=model.device)
    except DeviceHealthAdmissionError as exc:
        raise ApprovedModelRuntimeError(exc.code, str(exc)) from exc


def _start_persistent_yolo_session(factory: Callable[..., Any], model: "LoadedYoloArtifact") -> Any:
    if model.backend_id == "onnx_yolo":
        from automation_studio.device_health_admission import DeviceHealthAdmissionError
        from automation_studio.runtime_adapters.yolo_backend_registry import OnnxRuntimeYOLOAdapter
        try:
            return OnnxRuntimeYOLOAdapter.open_session(
                model.artifact_path, device=model.device, sha256=model.artifact_sha256,
                class_names=model.class_names,
            )
        except DeviceHealthAdmissionError as exc:
            raise ApprovedModelRuntimeError(exc.code, str(exc)) from exc
        except (ImportError, OSError, ValueError) as exc:
            raise ApprovedModelRuntimeError(MODEL_RUNTIME_YOLO_WORKER_START_FAILED, str(exc)) from exc
    _require_yolo_health(model)
    try:
        return factory(
            model_path=model.artifact_path,
            model_sha256=model.artifact_sha256,
            device=model.device,
            project_root=_product_host_root(),
        )
    except PersistentYOLOInferenceError as exc:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_YOLO_WORKER_START_FAILED,
            str(exc),
        ) from exc


def _mapping(value: Any, *, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_ARTIFACT_DESCRIPTOR_INVALID,
            f"{field_name} must be an object",
        )
    return {str(key): item for key, item in value.items()}


def _find_forbidden_key(value: Any, *, path: str = "model") -> str:
    forbidden = {
        "callable", "python_callable", "module", "module_path", "import_path",
        "entrypoint", "code", "source_code", "eval", "exec", "pickle",
        "authorization_token", "input_backend", "capture_backend", "hwnd", "pid",
    }
    if isinstance(value, Mapping):
        for key, item in value.items():
            key_text = str(key).strip().lower()
            if key_text in forbidden:
                return f"{path}.{key_text}"
            found = _find_forbidden_key(item, path=f"{path}.{key_text}")
            if found:
                return found
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found = _find_forbidden_key(item, path=f"{path}[{index}]")
            if found:
                return found
    return ""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_artifact_path(source_blueprint_path: Path, relative_path: str) -> Path:
    raw = str(relative_path or "").strip()
    candidate = Path(raw)
    if not raw or candidate.is_absolute() or ".." in candidate.parts:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_ARTIFACT_PATH_INVALID,
            "artifact path must be a non-empty project-relative path without traversal",
        )
    project_root = source_blueprint_path.parent.resolve()
    resolved = (project_root / candidate).resolve()
    try:
        resolved.relative_to(project_root)
    except ValueError as exc:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_ARTIFACT_PATH_INVALID,
            "artifact path escaped the saved Blueprint directory",
        ) from exc
    if not resolved.is_file():
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_ARTIFACT_NOT_FOUND,
            f"artifact not found: {candidate.as_posix()}",
        )
    return resolved


@dataclass(frozen=True)
class LoadedRgbLinearModel:
    model_id: str
    weights: tuple[float, float, float]
    bias: float
    threshold: float
    artifact_path: Path
    artifact_sha256: str

    def infer(self, payload: bytes, *, width: int, height: int, pixel_format: str) -> tuple[bool, float, tuple[float, float, float]]:
        if str(pixel_format or "").lower() not in {"rgb", "rgb8", "rgb24"}:
            return False, 0.0, (0.0, 0.0, 0.0)
        pixel_count = int(width) * int(height)
        if pixel_count <= 0 or len(payload) < pixel_count * 3:
            return False, 0.0, (0.0, 0.0, 0.0)
        sums = [0, 0, 0]
        view = memoryview(payload)
        for index in range(0, pixel_count * 3, 3):
            sums[0] += int(view[index])
            sums[1] += int(view[index + 1])
            sums[2] += int(view[index + 2])
        means = tuple(float(value) / float(pixel_count * 255) for value in sums)
        score = sum(weight * channel for weight, channel in zip(self.weights, means)) + self.bias
        return score >= self.threshold, float(score), means


@dataclass
class ApprovedModelRuntime:
    model: LoadedRgbLinearModel
    observer_registry: ObserverRuntimeRegistry
    observer_id: str
    runtime_admissions: tuple[dict[str, Any], ...] = ()
    inference_count: int = 0
    positive_count: int = 0
    closed: bool = False

    def close(self) -> None:
        self.closed = True

    def summary(self) -> dict[str, Any]:
        return {
            "contract": APPROVED_MODEL_RUNTIME_CONTRACT,
            "model_resource_id": self.model.model_id,
            "observer_id": self.observer_id,
            "artifact_path": self.model.artifact_path.name,
            "artifact_sha256": self.model.artifact_sha256,
            "runtime_model_admission_enforced": True,
            "runtime_admissions": [dict(item) for item in self.runtime_admissions],
            "inference_count": self.inference_count,
            "positive_count": self.positive_count,
            "loaded_once_before_runner": True,
            "runtime_registry_frozen": True,
            "model_output_direct_action": False,
            "real_input": False,
            "automatic_model_selection": False,
            "automatic_model_replacement": False,
            "training_workbench_runner_shortcut": False,
            "per_model_capture": False,
            "closed": self.closed,
        }


@dataclass(frozen=True)
class LoadedYoloArtifact:
    model_id: str
    model_role: str
    model_scope: dict[str, Any]
    resource_revision: str
    artifact_path: Path
    artifact_sha256: str
    backend_id: str
    device: str
    class_map: dict[int, int]
    class_names: tuple[str, ...] = ()


@dataclass
class ApprovedYoloModelRuntime:
    model: LoadedYoloArtifact
    session: Any
    observer_registry: ObserverRuntimeRegistry
    observer_id: str
    runtime_admissions: tuple[dict[str, Any], ...] = ()
    inference_count: int = 0
    positive_count: int = 0
    detection_count: int = 0
    last_observer_diagnostics: dict[str, Any] = field(default_factory=dict)
    closed: bool = False
    cleanup_complete: bool = False
    cleanup_failures: list[str] = field(default_factory=list)
    close_lock: Any = field(default_factory=threading.Lock, repr=False)

    def close(self) -> None:
        with self.close_lock:
            self._close_locked()

    def _close_locked(self) -> None:
        if self.closed and self.cleanup_complete:
            return
        self.closed = True
        errors: list[str] = []
        try:
            self.session.close()
        except Exception as exc:
            errors.append(f"session:{type(exc).__name__}:{exc}")
        try:
            session_summary = dict(self.session.summary() or {})
        except Exception as exc:
            session_summary = {}
            errors.append(f"session_summary:{type(exc).__name__}:{exc}")
        if session_summary.get("cleanup_confirmed") is False:
            errors.append(
                "session_cleanup_unconfirmed:"
                + str(session_summary.get("cleanup_error", "") or "unknown")
            )
        self.cleanup_failures = list(dict.fromkeys(errors))
        self.cleanup_complete = not self.cleanup_failures
        if self.cleanup_failures:
            raise ApprovedModelRuntimeError(
                MODEL_RUNTIME_CLEANUP_INCOMPLETE,
                "|".join(self.cleanup_failures),
            )

    def summary(self) -> dict[str, Any]:
        session_summary = dict(self.session.summary() or {})
        return {
            "contract": APPROVED_YOLO_RUNTIME_CONTRACT,
            "base_contract": APPROVED_MODEL_RUNTIME_CONTRACT,
            "model_resource_id": self.model.model_id,
            "model_role": self.model.model_role,
            "model_scope": dict(self.model.model_scope),
            "resource_revision": self.model.resource_revision,
            "observer_id": self.observer_id,
            "artifact_path": self.model.artifact_path.name,
            "artifact_sha256": self.model.artifact_sha256,
            "backend_id": self.model.backend_id,
            "device": self.model.device,
            "class_map": {str(k): int(v) for k, v in sorted(self.model.class_map.items())},
            "runtime_model_admission_enforced": True,
            "runtime_admissions": [dict(item) for item in self.runtime_admissions],
            "inference_count": int(self.inference_count),
            "positive_count": int(self.positive_count),
            "detection_count": int(self.detection_count),
            "observer_diagnostics": dict(self.last_observer_diagnostics),
            "loaded_once_before_runner": session_summary.get("model_load_count") == 1,
            "persistent_isolated_worker": self.model.backend_id == "ultralytics",
            "process_start_count": int(session_summary.get("process_start_count", 0) or 0),
            "model_load_count": int(session_summary.get("model_load_count", 0) or 0),
            "request_count": int(session_summary.get("request_count", 0) or 0),
            "worker_reverified_model_hash": bool(session_summary.get("worker_reverified_model_hash", False)),
            "runtime_registry_frozen": True,
            "model_output_direct_action": False,
            "real_input": False,
            "automatic_model_selection": False,
            "automatic_model_replacement": False,
            "automatic_model_promotion": False,
            "training_workbench_runner_shortcut": False,
            "per_model_capture": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "capture_session_authority": False,
            "model_approval_authority": False,
            "session": session_summary,
            "closed": bool(self.closed),
            "cleanup_complete": bool(self.cleanup_complete),
            "cleanup_failures": list(self.cleanup_failures),
        }


@dataclass
class ApprovedYoloModelStackRuntime:
    models_by_observer: dict[str, LoadedYoloArtifact]
    sessions_by_model_resource: dict[str, Any]
    observer_registry: ObserverRuntimeRegistry
    runtime_admissions: tuple[dict[str, Any], ...] = ()
    observer_execution_mode: str = MODEL_STACK_OBSERVER_EXECUTION_SEQUENTIAL
    observer_execution_requested_mode: str = MODEL_STACK_OBSERVER_EXECUTION_CANONICAL
    residency_mode: str = MODEL_STACK_RESIDENCY_EAGER
    residency_requested_mode: str = MODEL_STACK_RESIDENCY_CANONICAL
    session_factory: Callable[..., Any] | None = field(default=None, repr=False)
    session_start_lock: Any = field(default_factory=threading.Lock, repr=False)
    observer_executor: Any | None = field(default=None, repr=False)
    session_warm_executor: Any | None = field(default=None, repr=False)
    session_warm_futures: dict[str, Any] = field(default_factory=dict, repr=False)
    warm_start_failures: dict[str, str] = field(default_factory=dict, repr=False)
    warm_start_requested_count: int = 0
    warm_start_completed_count: int = 0
    warm_start_failed_count: int = 0
    warming_observation_skip_count: int = 0
    lazy_session_start_count: int = 0
    eager_session_start_count: int = 0
    baseline_eager_model_resource_ids: tuple[str, ...] = ()
    inference_count: int = 0
    positive_count: int = 0
    detection_count: int = 0
    observer_batch_dispatch_count: int = 0
    observer_batch_observer_count: int = 0
    observer_counters: dict[str, dict[str, int]] = field(default_factory=dict)
    observer_diagnostics: dict[str, dict[str, Any]] = field(default_factory=dict)
    closed: bool = False
    cleanup_timeout_seconds: float = MODEL_STACK_CLEANUP_TIMEOUT_SECONDS
    cleanup_complete: bool = False
    cleanup_failures: list[str] = field(default_factory=list)
    cleanup_failure_history: list[str] = field(default_factory=list)
    cleanup_attempt_count: int = 0
    observer_executor_threads_alive: list[str] = field(default_factory=list)
    warm_executor_threads_alive: list[str] = field(default_factory=list)
    warm_cleanup_inflight_model_resource_ids: set[str] = field(default_factory=set, repr=False)
    _observer_cleanup_threads: list[threading.Thread] = field(default_factory=list, repr=False)
    _warm_cleanup_threads: list[threading.Thread] = field(default_factory=list, repr=False)
    close_lock: Any = field(default_factory=threading.Lock, repr=False)
    cleanup_lock: Any = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self) -> None:
        self.cleanup_timeout_seconds = max(0.25, min(float(self.cleanup_timeout_seconds), 30.0))
        if not self.observer_counters:
            self.observer_counters = {
                observer_id: {"inference_count": 0, "positive_count": 0, "detection_count": 0}
                for observer_id in self.models_by_observer
            }

    def _record_cleanup_failure(self, detail: str) -> None:
        value = str(detail or "").strip()
        if not value:
            return
        with self.cleanup_lock:
            if value not in self.cleanup_failures:
                self.cleanup_failures.append(value)
            if value not in self.cleanup_failure_history:
                self.cleanup_failure_history.append(value)

    @staticmethod
    def _session_close_accepts_timeout(session: Any) -> bool:
        close = getattr(session, "close", None)
        if not callable(close):
            return False
        try:
            params = inspect.signature(close).parameters.values()
        except (TypeError, ValueError):
            return False
        return any(
            parameter.kind == inspect.Parameter.VAR_KEYWORD
            or (
                parameter.name == "timeout_seconds"
                and parameter.kind
                in {
                    inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    inspect.Parameter.KEYWORD_ONLY,
                }
            )
            for parameter in params
        )

    def _close_session_for_cleanup(
        self,
        model_id: str,
        session: Any,
        *,
        timeout_seconds: float | None = None,
    ) -> bool:
        close_ok = True
        try:
            close = getattr(session, "close")
            if timeout_seconds is not None and self._session_close_accepts_timeout(session):
                close(timeout_seconds=max(0.05, float(timeout_seconds)))
            else:
                close()
        except Exception as exc:
            close_ok = False
            self._record_cleanup_failure(f"session:{model_id}:{type(exc).__name__}:{exc}")
        try:
            child_summary = dict(session.summary() or {})
        except Exception as exc:
            self._record_cleanup_failure(f"session_summary:{model_id}:{type(exc).__name__}:{exc}")
            return False
        if child_summary.get("cleanup_confirmed") is False:
            close_ok = False
            self._record_cleanup_failure(
                f"session_cleanup_unconfirmed:{model_id}:"
                + str(child_summary.get("cleanup_error", "") or "unknown")
            )
        return close_ok

    def _retain_failed_cleanup_session(self, model_id: str, session: Any) -> None:
        with self.session_start_lock:
            existing = self.sessions_by_model_resource.get(model_id)
            if existing is None:
                self.sessions_by_model_resource[model_id] = session
            elif existing is not session:
                self._record_cleanup_failure(f"cleanup_session_reference_conflict:{model_id}")

    def _on_warm_future_done(self, model_id: str, future: Any) -> None:
        with self.session_start_lock:
            if self.session_warm_futures.get(model_id) is not future or not self.closed:
                return
            self.session_warm_futures.pop(model_id, None)
            self.warm_cleanup_inflight_model_resource_ids.add(model_id)
        session = None
        try:
            if future.cancelled():
                return
            try:
                session = future.result()
            except CancelledError:
                return
            except Exception as exc:
                self._record_cleanup_failure(
                    f"late_warm_future:{model_id}:{type(exc).__name__}:{exc}"
                )
                return
            if not self._close_session_for_cleanup(model_id, session):
                self._retain_failed_cleanup_session(model_id, session)
        finally:
            with self.session_start_lock:
                self.warm_cleanup_inflight_model_resource_ids.discard(model_id)

    def _attach_warm_future_callback(self, model_id: str, future: Any) -> None:
        # Must be called after releasing session_start_lock. Future.add_done_callback
        # may invoke synchronously when the future already completed.
        future.add_done_callback(
            lambda completed, _model_id=model_id: self._on_warm_future_done(_model_id, completed)
        )

    @staticmethod
    def _executor_threads(executor: Any | None) -> list[threading.Thread]:
        return [
            thread
            for thread in list(getattr(executor, "_threads", ()) or ())
            if isinstance(thread, threading.Thread)
        ] if executor is not None else []

    @staticmethod
    def _shutdown_executor_nonblocking(executor: Any | None) -> None:
        if executor is None:
            return
        try:
            executor.shutdown(wait=False, cancel_futures=True)
        except TypeError:
            executor.shutdown(wait=False)

    @staticmethod
    def _join_threads_bounded(threads: list[threading.Thread], deadline: float) -> list[str]:
        for thread in threads:
            remaining = max(0.0, deadline - time.monotonic())
            if remaining <= 0.0:
                break
            thread.join(timeout=remaining)
        return [thread.name for thread in threads if thread.is_alive()]

    def _harvest_warm_futures(self) -> None:
        with self.session_start_lock:
            completed = [
                (model_id, future)
                for model_id, future in list(self.session_warm_futures.items())
                if future.done()
            ]
            for model_id, future in completed:
                if self.session_warm_futures.get(model_id) is future:
                    self.session_warm_futures.pop(model_id, None)

        # Never call Future.result() or session.close() while holding
        # session_start_lock. A done callback may need that same lock.
        for model_id, future in completed:
            if future.cancelled():
                continue
            try:
                session = future.result()
            except CancelledError:
                continue
            except Exception as exc:
                if isinstance(exc, ApprovedModelRuntimeError) and exc.code.startswith("HEALTH_"):
                    # No session was started. Summary/close stay read-safe;
                    # a new request rechecks the live owner before requeuing.
                    continue
                if self.closed:
                    self._record_cleanup_failure(
                        f"late_warm_future:{model_id}:{type(exc).__name__}:{exc}"
                    )
                else:
                    self.warm_start_failed_count += 1
                    self.warm_start_failures[model_id] = f"{type(exc).__name__}: {exc}"
                continue

            with self.session_start_lock:
                closed = bool(self.closed)
                existing = self.sessions_by_model_resource.get(model_id)
                if not closed and existing is None:
                    self.sessions_by_model_resource[model_id] = session
                    self.lazy_session_start_count += 1
                    self.warm_start_completed_count += 1
                    continue

            if closed:
                with self.session_start_lock:
                    self.warm_cleanup_inflight_model_resource_ids.add(model_id)
                try:
                    if not self._close_session_for_cleanup(model_id, session):
                        self._retain_failed_cleanup_session(model_id, session)
                finally:
                    with self.session_start_lock:
                        self.warm_cleanup_inflight_model_resource_ids.discard(model_id)
                continue

            # A concurrently materialized resident session won. Dispose this
            # duplicate without replacing the authoritative resident entry.
            try:
                session.close()
            except Exception as exc:
                self._record_cleanup_failure(
                    f"duplicate_session:{model_id}:{type(exc).__name__}:{exc}"
                )

    def request_nonblocking_session(self, model: LoadedYoloArtifact) -> Any | None:
        self._harvest_warm_futures()
        session = self.sessions_by_model_resource.get(model.model_id)
        if session is not None:
            return session
        failure = self.warm_start_failures.get(model.model_id)
        if failure:
            raise RuntimeError(f"MODEL_STACK_SESSION_WARM_START_FAILED:{model.model_id}:{failure}")
        if self.residency_mode != MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_NONBLOCKING_WARM_CANDIDATE:
            raise RuntimeError(f"MODEL_STACK_NONBLOCKING_WARM_UNAVAILABLE:{model.model_id}")
        factory = self.session_factory
        executor = self.session_warm_executor
        if factory is None or executor is None:
            raise RuntimeError("MODEL_STACK_WARM_START_EXECUTOR_MISSING")
        new_future = None
        with self.session_start_lock:
            session = self.sessions_by_model_resource.get(model.model_id)
            if session is not None:
                return session
            if self.closed:
                raise RuntimeError("MODEL_STACK_RUNTIME_CLOSED")
            failure = self.warm_start_failures.get(model.model_id)
            if failure:
                raise RuntimeError(f"MODEL_STACK_SESSION_WARM_START_FAILED:{model.model_id}:{failure}")
            future = self.session_warm_futures.get(model.model_id)
            if future is None:
                # Reject before queuing; worker entry rechecks the same owner.
                _require_yolo_health(model)
                new_future = executor.submit(
                    _start_persistent_yolo_session, factory, model
                )
                self.session_warm_futures[model.model_id] = new_future
                self.warm_start_requested_count += 1
        if new_future is not None:
            self._attach_warm_future_callback(model.model_id, new_future)
        return None

    def session_is_resident(self, model_id: str) -> bool:
        self._harvest_warm_futures()
        return str(model_id) in self.sessions_by_model_resource

    def ensure_session(self, model: LoadedYoloArtifact) -> Any:
        session = self.sessions_by_model_resource.get(model.model_id)
        if session is not None:
            return session
        if self.residency_mode not in {
            MODEL_STACK_RESIDENCY_ACTIVATION_INFORMED_LAZY_START_CANDIDATE,
            MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_LAZY_CANDIDATE,
        }:
            raise RuntimeError(f"MODEL_STACK_SESSION_NOT_RESIDENT:{model.model_id}")
        factory = self.session_factory
        if factory is None:
            raise RuntimeError("MODEL_STACK_LAZY_SESSION_FACTORY_MISSING")
        with self.session_start_lock:
            session = self.sessions_by_model_resource.get(model.model_id)
            if session is not None:
                return session
            if self.closed:
                raise RuntimeError("MODEL_STACK_RUNTIME_CLOSED")
            session = _start_persistent_yolo_session(factory, model)
            self.sessions_by_model_resource[model.model_id] = session
            self.lazy_session_start_count += 1
            return session

    def close(self) -> None:
        with self.close_lock:
            self._close_locked()

    def _close_locked(self) -> None:
        if self.closed and self.cleanup_complete:
            return
        self.closed = True
        self.cleanup_attempt_count += 1
        with self.cleanup_lock:
            self.cleanup_failures = []
        deadline = time.monotonic() + self.cleanup_timeout_seconds

        executor = self.observer_executor
        self.observer_executor = None
        observer_threads = list(dict.fromkeys([
            *self._observer_cleanup_threads,
            *self._executor_threads(executor),
        ]))
        self._shutdown_executor_nonblocking(executor)

        warm_executor = self.session_warm_executor
        self.session_warm_executor = None
        warm_threads = list(dict.fromkeys([
            *self._warm_cleanup_threads,
            *self._executor_threads(warm_executor),
        ]))
        self._shutdown_executor_nonblocking(warm_executor)

        # Cancel queued warm starts. Running starts cannot be force-cancelled; their
        # done callback owns late-session cleanup and keeps the old worker identity
        # visible until that callback has observed the result.
        with self.session_start_lock:
            warm_rows = list(self.session_warm_futures.items())
        for _model_id, future in warm_rows:
            try:
                future.cancel()
            except Exception as exc:
                self._record_cleanup_failure(
                    f"warm_cancel:{_model_id}:{type(exc).__name__}:{exc}"
                )

        self._harvest_warm_futures()

        # Every already-resident child is attempted even if an earlier close fails.
        resident_rows = list(self.sessions_by_model_resource.items())
        for index, (model_id, session) in enumerate(resident_rows):
            remaining = max(0.0, deadline - time.monotonic())
            remaining_children = max(1, len(resident_rows) - index)
            child_budget = max(0.05, remaining / remaining_children)
            self._close_session_for_cleanup(
                model_id,
                session,
                timeout_seconds=child_budget,
            )

        # Wait within the existing terminal-cleanup budget before declaring a
        # non-blocking warm start unresolved. A running Future owns its late
        # session cleanup through the existing done callback; observing it
        # before the bounded worker join would turn a legitimate in-flight
        # cleanup into a false terminal failure.
        self.observer_executor_threads_alive = self._join_threads_bounded(
            observer_threads, deadline
        )
        self._observer_cleanup_threads = [
            thread for thread in observer_threads if thread.is_alive()
        ]
        for name in self.observer_executor_threads_alive:
            self._record_cleanup_failure(f"observer_executor_thread_alive:{name}")

        self.warm_executor_threads_alive = self._join_threads_bounded(
            warm_threads, deadline
        )
        self._warm_cleanup_threads = [
            thread for thread in warm_threads if thread.is_alive()
        ]
        for name in self.warm_executor_threads_alive:
            self._record_cleanup_failure(f"warm_executor_thread_alive:{name}")

        # Worker completion and Future callbacks execute on the warm executor
        # threads. After the bounded join, harvest once more and only then
        # classify any still-present Future/callback as terminally unresolved.
        self._harvest_warm_futures()
        with self.session_start_lock:
            unresolved_future_ids = sorted(self.session_warm_futures)
            callback_cleanup_ids = sorted(self.warm_cleanup_inflight_model_resource_ids)
        for model_id in unresolved_future_ids:
            self._record_cleanup_failure(f"warm_future_inflight:{model_id}")
        for model_id in callback_cleanup_ids:
            self._record_cleanup_failure(f"warm_cleanup_inflight:{model_id}")

        with self.cleanup_lock:
            failures = list(self.cleanup_failures)
        self.cleanup_complete = not failures
        if failures:
            raise ApprovedModelRuntimeError(
                MODEL_RUNTIME_CLEANUP_INCOMPLETE,
                "|".join(failures),
            )

    def summary(self) -> dict[str, Any]:
        self._harvest_warm_futures()
        session_summaries = {
            model_id: dict(session.summary() or {})
            for model_id, session in sorted(self.sessions_by_model_resource.items())
        }
        configured_model_resource_ids = sorted({model.model_id for model in self.models_by_observer.values()})
        resident_model_resource_ids = sorted(session_summaries)
        nonresident_model_resource_ids = sorted(set(configured_model_resource_ids) - set(resident_model_resource_ids))
        model_rows = []
        for observer_id, model in sorted(self.models_by_observer.items()):
            model_rows.append({
                "observer_id": observer_id,
                "model_resource_id": model.model_id,
                "model_role": model.model_role,
                "model_scope": dict(model.model_scope),
                "resource_revision": model.resource_revision,
                "artifact_path": model.artifact_path.name,
                "artifact_sha256": model.artifact_sha256,
                "backend_id": model.backend_id,
                "device": model.device,
                "class_map": {str(k): int(v) for k, v in sorted(model.class_map.items())},
                **dict(self.observer_counters.get(observer_id, {})),
                "observer_diagnostics": dict(self.observer_diagnostics.get(observer_id, {})),
            })
        summaries = list(session_summaries.values())
        return {
            "contract": APPROVED_YOLO_STACK_RUNTIME_CONTRACT,
            "base_contract": APPROVED_MODEL_RUNTIME_CONTRACT,
            "model_count": len(configured_model_resource_ids),
            "observer_binding_count": len(self.models_by_observer),
            "session_count": len(self.sessions_by_model_resource),
            "observer_ids": sorted(self.models_by_observer),
            # Preserve model_resource_ids as the configured stack identity while
            # exposing physical residency explicitly for lazy-start diagnostics.
            "model_resource_ids": configured_model_resource_ids,
            "configured_model_resource_ids": configured_model_resource_ids,
            "resident_model_resource_ids": resident_model_resource_ids,
            "nonresident_model_resource_ids": nonresident_model_resource_ids,
            "residency_mode": str(self.residency_mode),
            "residency_requested_mode": str(self.residency_requested_mode),
            "residency_canonical_policy": "single_model_eager_multi_model_baseline_eager_scoped_nonblocking_warm",
            "residency_canonical_default": MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_NONBLOCKING_WARM_CANDIDATE,
            "residency_candidate": self.residency_requested_mode in {
                MODEL_STACK_RESIDENCY_ACTIVATION_INFORMED_LAZY_START_CANDIDATE,
                MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_LAZY_CANDIDATE,
                MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_NONBLOCKING_WARM_CANDIDATE,
            },
            "residency_promoted_canonical": (
                self.residency_requested_mode == MODEL_STACK_RESIDENCY_CANONICAL
                and self.residency_mode == MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_NONBLOCKING_WARM_CANDIDATE
            ),
            "activation_informed_lazy_start": self.residency_mode == MODEL_STACK_RESIDENCY_ACTIVATION_INFORMED_LAZY_START_CANDIDATE,
            "baseline_eager_scoped_lazy": self.residency_mode in {
                MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_LAZY_CANDIDATE,
                MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_NONBLOCKING_WARM_CANDIDATE,
            },
            "baseline_eager_scoped_nonblocking_warm": (
                self.residency_mode == MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_NONBLOCKING_WARM_CANDIDATE
            ),
            "baseline_eager_model_resource_ids": list(self.baseline_eager_model_resource_ids),
            "warm_start_requested_count": int(self.warm_start_requested_count),
            "warm_start_completed_count": int(self.warm_start_completed_count),
            "warm_start_failed_count": int(self.warm_start_failed_count),
            "warm_start_inflight_model_resource_ids": sorted(self.session_warm_futures),
            "warm_start_failures": dict(sorted(self.warm_start_failures.items())),
            "warming_observation_skip_count": int(self.warming_observation_skip_count),
            "lazy_session_start_count": int(self.lazy_session_start_count),
            "eager_session_start_count": int(self.eager_session_start_count),
            "eviction_enabled": False,
            "observer_execution_mode": str(self.observer_execution_mode),
            "observer_execution_requested_mode": str(self.observer_execution_requested_mode),
            "observer_execution_canonical_policy": "single_model_sequential_multi_model_bounded_concurrent",
            "observer_execution_canonical_default": MODEL_STACK_OBSERVER_EXECUTION_BOUNDED_CONCURRENT_CANDIDATE,
            "observer_execution_candidate": self.observer_execution_requested_mode == MODEL_STACK_OBSERVER_EXECUTION_BOUNDED_CONCURRENT_CANDIDATE,
            "observer_execution_promoted_canonical": (
                self.observer_execution_requested_mode == MODEL_STACK_OBSERVER_EXECUTION_CANONICAL
                and self.observer_execution_mode == MODEL_STACK_OBSERVER_EXECUTION_BOUNDED_CONCURRENT_CANDIDATE
            ),
            "observer_batch_dispatch_count": int(self.observer_batch_dispatch_count),
            "observer_batch_observer_count": int(self.observer_batch_observer_count),
            "models": model_rows,
            "runtime_model_admission_enforced": True,
            "runtime_admissions": [dict(item) for item in self.runtime_admissions],
            "inference_count": int(self.inference_count),
            "positive_count": int(self.positive_count),
            "detection_count": int(self.detection_count),
            "observer_diagnostics": {
                observer_id: dict(value)
                for observer_id, value in sorted(self.observer_diagnostics.items())
            },
            "process_start_count": sum(int(item.get("process_start_count", 0) or 0) for item in summaries),
            "model_load_count": sum(int(item.get("model_load_count", 0) or 0) for item in summaries),
            "request_count": sum(int(item.get("request_count", 0) or 0) for item in summaries),
            "all_worker_hashes_reverified": all(
                bool(item.get("worker_reverified_model_hash", False)) for item in summaries
            ) if summaries else False,
            "persistent_isolated_worker": all(m.backend_id == "ultralytics" for m in self.models_by_observer.values()),
            "runtime_registry_frozen": True,
            "model_output_direct_action": False,
            "real_input": False,
            "automatic_model_selection": False,
            "automatic_model_replacement": False,
            "automatic_model_promotion": False,
            "training_workbench_runner_shortcut": False,
            "per_model_capture": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "capture_session_authority": False,
            "model_approval_authority": False,
            "sessions": session_summaries,
            "closed": bool(self.closed),
            "cleanup_attempt_count": int(self.cleanup_attempt_count),
            "cleanup_complete": bool(self.cleanup_complete),
            "cleanup_failures": list(self.cleanup_failures),
            "cleanup_failure_history": list(self.cleanup_failure_history),
            "observer_executor_threads_alive": list(self.observer_executor_threads_alive),
            "warm_executor_threads_alive": list(self.warm_executor_threads_alive),
            "warm_cleanup_inflight_model_resource_ids": sorted(
                self.warm_cleanup_inflight_model_resource_ids
            ),
        }


def _normalized_sha256(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text.startswith("sha256:"):
        text = text.split(":", 1)[1]
    if len(text) != 64 or any(ch not in "0123456789abcdef" for ch in text):
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_ARTIFACT_DESCRIPTOR_INVALID,
            "artifact_descriptor.sha256 must be a lowercase SHA-256 hex digest",
        )
    return text


def _load_yolo_artifact(
    project: BlueprintV2Project,
    binding: Mapping[str, Any],
    *,
    source_blueprint_path: Path,
) -> LoadedYoloArtifact:
    model_id = str(binding.get("model_resource_id", "") or "")
    metadata = ModelResourceRegistry.from_project(project).resolve(model_id)
    if metadata.approval_status != "approved":
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_ARTIFACT_DESCRIPTOR_INVALID,
            f"runtime YOLO ModelResource must be approved, got {metadata.approval_status!r}",
        )
    descriptor = _mapping(metadata.artifact_descriptor, field_name="artifact_descriptor")
    if str(descriptor.get("kind", "") or "") != YOLO_LOCAL_ARTIFACT_KIND:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_ARTIFACT_DESCRIPTOR_INVALID,
            f"artifact_descriptor.kind must equal {YOLO_LOCAL_ARTIFACT_KIND!r}",
        )
    allowed = {
        "kind", "path", "sha256", "backend_id", "device", "class_map",
        "dataset_snapshot_id", "dataset_snapshot_hash", "training_job_id",
    }
    backend_id = str(descriptor.get("backend_id", "ultralytics") or "ultralytics").strip().lower()
    if backend_id not in APPROVED_YOLO_BACKENDS:
        raise ApprovedModelRuntimeError(MODEL_RUNTIME_BACKEND_UNSUPPORTED, backend_id)
    device = str(descriptor.get("device", "auto") or "auto")
    class_names = ()
    if backend_id == "onnx_yolo":
        from automation_studio.runtime_adapters.yolo_backend_registry import OnnxRuntimeYOLOAdapter
        allowed.add("class_names")
        if Path(str(descriptor.get("path", ""))).suffix.lower() != ".onnx":
            raise ApprovedModelRuntimeError(MODEL_RUNTIME_ARTIFACT_DESCRIPTOR_INVALID, "ONNX_YOLO_LOCAL_ONNX_REQUIRED")
        device = "cpu" if device == "auto" else device
        if "class_names" in descriptor:
            try:
                class_names = OnnxRuntimeYOLOAdapter.class_names(descriptor["class_names"])
            except ValueError as exc:
                raise ApprovedModelRuntimeError(MODEL_RUNTIME_CLASS_MAP_INVALID, str(exc)) from exc
    extra = sorted(set(descriptor) - allowed)
    if extra:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_ARTIFACT_DESCRIPTOR_INVALID,
            f"artifact_descriptor contains unsupported fields: {extra}",
        )
    expected_hash = _normalized_sha256(descriptor.get("sha256"))
    artifact_path = _safe_artifact_path(source_blueprint_path, str(descriptor.get("path", "") or ""))
    actual_hash = _sha256(artifact_path)
    if actual_hash != expected_hash:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_ARTIFACT_HASH_MISMATCH,
            f"expected {expected_hash}, got {actual_hash}",
        )
    raw_map = descriptor.get("class_map")
    if not isinstance(raw_map, Mapping) or not raw_map:
        raise ApprovedModelRuntimeError(MODEL_RUNTIME_CLASS_MAP_INVALID, "class_map must be a non-empty object")
    class_map: dict[int, int] = {}
    for raw_model, raw_project in raw_map.items():
        try:
            model_class = int(raw_model)
            project_class = int(raw_project)
        except Exception as exc:
            raise ApprovedModelRuntimeError(MODEL_RUNTIME_CLASS_MAP_INVALID, "class_map entries must be integer ids") from exc
        if model_class < 0 or project_class < 0:
            raise ApprovedModelRuntimeError(MODEL_RUNTIME_CLASS_MAP_INVALID, "class_map ids must be >= 0")
        class_map[model_class] = project_class
    return LoadedYoloArtifact(
        model_id=model_id,
        model_role=str(metadata.model_role),
        model_scope=dict(binding.get("scope", metadata.scope) or metadata.scope),
        resource_revision=str(metadata.resource_revision),
        artifact_path=artifact_path,
        artifact_sha256=actual_hash,
        backend_id=backend_id,
        device=device,
        class_map=class_map,
        class_names=class_names,
    )


def _yolo_instance_id(class_id: int, bbox: tuple[int, int, int, int]) -> str:
    digest = hashlib.sha256(f"{int(class_id)}:{bbox!r}".encode("utf-8")).hexdigest()[:16]
    return f"yolo_{int(class_id)}_{digest}"


def _bbox_iou_xywh(left: Mapping[str, Any], right: Mapping[str, Any]) -> float:
    try:
        ax = float(left.get("x", 0) or 0)
        ay = float(left.get("y", 0) or 0)
        aw = max(0.0, float(left.get("width", 0) or 0))
        ah = max(0.0, float(left.get("height", 0) or 0))
        bx = float(right.get("x", 0) or 0)
        by = float(right.get("y", 0) or 0)
        bw = max(0.0, float(right.get("width", 0) or 0))
        bh = max(0.0, float(right.get("height", 0) or 0))
    except (TypeError, ValueError):
        return 0.0
    if aw <= 0.0 or ah <= 0.0 or bw <= 0.0 or bh <= 0.0:
        return 0.0
    left_x2, left_y2 = ax + aw, ay + ah
    right_x2, right_y2 = bx + bw, by + bh
    inter_w = max(0.0, min(left_x2, right_x2) - max(ax, bx))
    inter_h = max(0.0, min(left_y2, right_y2) - max(ay, by))
    intersection = inter_w * inter_h
    if intersection <= 0.0:
        return 0.0
    union = aw * ah + bw * bh - intersection
    return intersection / union if union > 0.0 else 0.0


def _canonical_same_class_duplicate_suppression(
    detections: Any,
    *,
    iou_threshold: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Defensively suppress same-class duplicate boxes after the worker.

    Ultralytics is expected to apply its configured NMS.  SceneState nevertheless
    must not project two highly-overlapping boxes of the same class as distinct
    entities when an upstream checkpoint/head/version returns duplicates.  This
    bounded canonical sanity pass is model-agnostic and uses only the configured
    observer IoU threshold.
    """

    normalized: list[dict[str, Any]] = []
    for index, raw in enumerate(list(detections or [])):
        if not isinstance(raw, Mapping):
            continue
        box_raw = raw.get("box", {})
        if not isinstance(box_raw, Mapping):
            continue
        try:
            class_id = int(raw.get("class_id", -1))
            confidence = max(0.0, min(1.0, float(raw.get("confidence", 0.0) or 0.0)))
            box = {
                "x": max(0, int(box_raw.get("x", 0) or 0)),
                "y": max(0, int(box_raw.get("y", 0) or 0)),
                "width": max(0, int(box_raw.get("width", 0) or 0)),
                "height": max(0, int(box_raw.get("height", 0) or 0)),
            }
        except (TypeError, ValueError):
            continue
        if box["width"] <= 0 or box["height"] <= 0:
            continue
        item = dict(raw)
        item["class_id"] = class_id
        item["confidence"] = confidence
        item["box"] = box
        item["_canonical_source_index"] = index
        normalized.append(item)

    normalized.sort(
        key=lambda item: (
            -float(item.get("confidence", 0.0) or 0.0),
            int(item.get("_canonical_source_index", 0) or 0),
        )
    )
    threshold = max(0.0, min(1.0, float(iou_threshold)))
    kept: list[dict[str, Any]] = []
    suppressed: list[dict[str, Any]] = []
    for candidate in normalized:
        candidate_class = int(candidate.get("class_id", -1))
        candidate_box = dict(candidate.get("box", {}) or {})
        duplicate_of: tuple[dict[str, Any], float] | None = None
        for incumbent in kept:
            if int(incumbent.get("class_id", -1)) != candidate_class:
                continue
            overlap = _bbox_iou_xywh(candidate_box, dict(incumbent.get("box", {}) or {}))
            if overlap > threshold:
                duplicate_of = (incumbent, overlap)
                break
        if duplicate_of is None:
            kept.append(candidate)
            continue
        incumbent, overlap = duplicate_of
        suppressed.append({
            "class_id": candidate_class,
            "iou": float(overlap),
            "iou_threshold": threshold,
            "suppressed_source_index": int(candidate.get("_canonical_source_index", 0) or 0),
            "kept_source_index": int(incumbent.get("_canonical_source_index", 0) or 0),
            "suppressed_confidence": float(candidate.get("confidence", 0.0) or 0.0),
            "kept_confidence": float(incumbent.get("confidence", 0.0) or 0.0),
            "suppressed_box": candidate_box,
            "kept_box": dict(incumbent.get("box", {}) or {}),
        })

    clean_kept: list[dict[str, Any]] = []
    for item in kept:
        cleaned = dict(item)
        cleaned.pop("_canonical_source_index", None)
        clean_kept.append(cleaned)
    return clean_kept, suppressed


def _yolo_detection_diagnostics(
    profile: DeclarativeObserverProfile,
    result: Any,
    *,
    width: int,
    height: int,
) -> dict[str, Any]:
    """Project bounded, read-only diagnostics from the exact canonical inference.

    These facts describe only detections accepted by the worker for the configured
    threshold/class filter.  The persistent worker does not currently expose
    pre-threshold candidates, so this projection says so explicitly instead of
    inventing rejected-candidate counts.
    """

    raw_detections = [
        dict(item)
        for item in list(getattr(result, "detections", []) or [])
        if isinstance(item, Mapping)
    ]
    bounded: list[dict[str, Any]] = []
    for item in raw_detections[:64]:
        box_value = item.get("box", {})
        box = dict(box_value) if isinstance(box_value, Mapping) else {}
        try:
            confidence = max(0.0, min(1.0, float(item.get("confidence", 0.0) or 0.0)))
        except (TypeError, ValueError):
            confidence = 0.0
        try:
            class_id = int(item.get("class_id", -1))
        except (TypeError, ValueError):
            class_id = -1
        bounded.append({
            "label": str(item.get("label", "") or ""),
            "class_id": class_id,
            "confidence": confidence,
            "box": {
                "x": max(0, int(box.get("x", 0) or 0)),
                "y": max(0, int(box.get("y", 0) or 0)),
                "width": max(0, int(box.get("width", 0) or 0)),
                "height": max(0, int(box.get("height", 0) or 0)),
            },
        })

    raw = getattr(result, "raw", {})
    raw = dict(raw) if isinstance(raw, Mapping) else {}
    worker_metadata_value = raw.get("worker_metadata", {})
    worker_metadata = (
        dict(worker_metadata_value)
        if isinstance(worker_metadata_value, Mapping)
        else {}
    )
    timing_value = raw.get("request_timing_ms", {})
    timing = dict(timing_value) if isinstance(timing_value, Mapping) else {}
    threshold = float(profile.params.get("confidence_threshold", 0.25))
    class_filter = [
        int(item) for item in list(profile.params.get("class_filter", []) or [])
    ]
    highest = max(
        (float(item.get("confidence", 0.0) or 0.0) for item in bounded),
        default=0.0,
    )
    return {
        "schema": "approved_yolo_detection_diagnostics_v0_1",
        "observer_id": str(profile.observer_id),
        "confidence_threshold": threshold,
        "iou_threshold": float(profile.params.get("iou_threshold", 0.45)),
        "max_detections": int(profile.params.get("max_detections", 100)),
        "class_filter": class_filter,
        "frame_width": max(0, int(width)),
        "frame_height": max(0, int(height)),
        "accepted_detection_count": len(raw_detections),
        "accepted_detection_details": bounded,
        "accepted_detection_details_truncated": len(raw_detections) > len(bounded),
        "highest_accepted_confidence": highest,
        "worker_detection_count": int(
            worker_metadata.get("detection_count", len(raw_detections)) or 0
        ),
        "model_predict_ms": float(
            worker_metadata.get("model_predict_ms", worker_metadata.get("inference_ms", 0.0))
            or 0.0
        ),
        "worker_postprocess_ms": float(worker_metadata.get("postprocess_ms", 0.0) or 0.0),
        "worker_request_total_ms": float(
            worker_metadata.get("worker_request_total_ms", 0.0) or 0.0
        ),
        "host_roundtrip_ms": float(
            timing.get("host_roundtrip_ms", raw.get("host_roundtrip_ms", 0.0)) or 0.0
        ),
        "pre_threshold_candidates_available": False,
        "below_threshold_rejected_count": None,
        "threshold_probe_requires_new_observer_configuration": True,
        "diagnostics_only": True,
        "input_authority": False,
        "capture_authority": False,
        "model_selection_authority": False,
    }


def _single_model_binding_set(plan: Any) -> tuple[Any, list[dict[str, Any]]] | None:
    matches: list[tuple[Any, list[dict[str, Any]]]] = []
    for node in list(getattr(plan, "nodes", []) or []):
        if not bool(getattr(node, "enabled", True)) or str(getattr(node, "op", "")) != "scene_state_source":
            continue
        params = dict(getattr(node, "params", {}) or {})
        binding = dict(params.get("compiled_model_binding", {}) or {})
        raw_bindings = params.get("compiled_model_bindings", []) or []
        if binding and raw_bindings:
            raise ApprovedModelRuntimeError(
                MODEL_RUNTIME_BINDING_AMBIGUOUS,
                "scene_state_source may carry compiled_model_binding or compiled_model_bindings, not both",
            )
        bindings: list[dict[str, Any]] = []
        if binding:
            bindings = [binding]
        elif raw_bindings:
            if not isinstance(raw_bindings, list):
                raise ApprovedModelRuntimeError(
                    MODEL_RUNTIME_BINDING_AMBIGUOUS,
                    "compiled_model_bindings must be a list",
                )
            bindings = [dict(item) for item in raw_bindings if isinstance(item, Mapping)]
            if len(bindings) != len(raw_bindings):
                raise ApprovedModelRuntimeError(
                    MODEL_RUNTIME_BINDING_AMBIGUOUS,
                    "compiled_model_bindings entries must be objects",
                )
        if bindings:
            matches.append((node, bindings))
    if not matches:
        return None
    if len(matches) != 1:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_BINDING_AMBIGUOUS,
            f"expected exactly one enabled approved model binding, got {len(matches)}",
        )
    return matches[0]


def _require_exact_runtime_model_admissions(
    *,
    source_blueprint_path: Path,
    bindings: list[dict[str, Any]],
) -> tuple[dict[str, Any], ...]:
    """Fail closed unless every compiled runtime model binding is explicitly admitted.

    The standard compiler remains artifact-path-free: it emits only the existing
    sanitized binding identity.  At product-host materialization time we fresh-
    reload the Saved Blueprint through the sealed TW6 readiness projection, join
    the compiled slot/model/revision identity to RM1's durable exact admission
    fact, and require state=admitted before any model artifact is opened or any
    inference worker/session is constructed.
    """

    # Local import avoids a module cycle: RM1 readiness intentionally reuses the
    # artifact-kind constants defined by this module.
    from automation_studio.runtime_model_admission_product import (
        ADMISSION_ADMITTED,
        RuntimeModelAdmissionError,
        inspect_runtime_model_admission_context,
        resolve_runtime_model_admission_fact,
    )

    try:
        context = inspect_runtime_model_admission_context(source_blueprint_path)
    except RuntimeModelAdmissionError as exc:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_ADMISSION_BINDING_NOT_READY,
            f"{exc.code}: {exc.detail}",
        ) from exc

    current_rows = [dict(item) for item in list(context.get("bindings", []) or []) if isinstance(item, Mapping)]
    proofs: list[dict[str, Any]] = []
    seen_slots: set[tuple[str, str]] = set()
    for binding in bindings:
        observer_profile_id = str(binding.get("observer_profile_id", "") or "").strip()
        observer_id = str(binding.get("observer_id", "") or "").strip()
        model_resource_id = str(binding.get("model_resource_id", "") or "").strip()
        resource_revision = str(binding.get("resource_revision", "") or "").strip()
        if not observer_id:
            raise ApprovedModelRuntimeError(
                MODEL_RUNTIME_ADMISSION_LEGACY_BINDING_UNSUPPORTED,
                "runtime model consumption requires an exact observer slot; migrate singular model_binding to model_bindings[] with observer_id",
            )
        slot = (observer_profile_id, observer_id)
        if slot in seen_slots:
            raise ApprovedModelRuntimeError(
                MODEL_RUNTIME_ADMISSION_IDENTITY_MISMATCH,
                f"duplicate compiled runtime model slot {observer_profile_id!r}/{observer_id!r}",
            )
        seen_slots.add(slot)
        matches = [
            row for row in current_rows
            if str(row.get("observer_profile_id", "") or "") == observer_profile_id
            and str(row.get("observer_id", "") or "") == observer_id
            and str(row.get("model_resource_id", "") or "") == model_resource_id
        ]
        if len(matches) != 1:
            raise ApprovedModelRuntimeError(
                MODEL_RUNTIME_ADMISSION_IDENTITY_MISMATCH,
                f"compiled binding {observer_profile_id!r}/{observer_id!r}/{model_resource_id!r} matched {len(matches)} current saved bindings",
            )
        row = matches[0]
        if str(row.get("binding_status", "") or "") != "ready":
            issue_codes = [str(item) for item in list(row.get("binding_issue_codes", []) or [])]
            mapped_runtime_code = MODEL_RUNTIME_ADMISSION_BINDING_NOT_READY
            for readiness_code, runtime_code in (
                ("MODEL_BINDING_DIAG_ARTIFACT_HASH_MISMATCH", MODEL_RUNTIME_ARTIFACT_HASH_MISMATCH),
                ("MODEL_BINDING_DIAG_ARTIFACT_PATH_INVALID", MODEL_RUNTIME_ARTIFACT_PATH_INVALID),
                ("MODEL_BINDING_DIAG_ARTIFACT_MISSING", MODEL_RUNTIME_ARTIFACT_NOT_FOUND),
                ("MODEL_BINDING_DIAG_ARTIFACT_DESCRIPTOR_INVALID", MODEL_RUNTIME_ARTIFACT_DESCRIPTOR_INVALID),
                ("MODEL_BINDING_DIAG_BACKEND_UNSUPPORTED", MODEL_RUNTIME_BACKEND_UNSUPPORTED),
                ("MODEL_BINDING_DIAG_CLASS_MAP_INVALID", MODEL_RUNTIME_CLASS_MAP_INVALID),
            ):
                if readiness_code in issue_codes:
                    mapped_runtime_code = runtime_code
                    break
            codes = ",".join(issue_codes) or "blocked"
            raise ApprovedModelRuntimeError(
                mapped_runtime_code,
                f"{observer_profile_id}/{observer_id}: {codes}",
            )
        if str(row.get("resource_revision", "") or "") != resource_revision:
            raise ApprovedModelRuntimeError(
                MODEL_RUNTIME_ADMISSION_IDENTITY_MISMATCH,
                f"{observer_profile_id}/{observer_id}: compiled resource_revision={resource_revision!r}; current={row.get('resource_revision')!r}",
            )
        if str(row.get("admission_state", "") or "") != ADMISSION_ADMITTED:
            # A stale UI or an unsaved Qt snapshot can show the same model/slot
            # while referring to a different *Saved Blueprint* identity. Expose
            # the actual source and expected fact; never reuse historical facts.
            same_binding_fields = (
                "observer_profile_id", "observer_id", "model_resource_id",
                "resource_revision", "artifact_sha256",
            )
            prior_hashes = sorted({
                str(identity.get("target_blueprint_sha256", "") or "")
                for historical in list(context.get("historical_admissions", []) or [])
                if isinstance(historical, Mapping)
                and str(historical.get("state", "") or "") == ADMISSION_ADMITTED
                for identity in [dict(historical.get("identity", {}) or {})]
                if all(str(identity.get(key, "") or "") == str(row.get(key, "") or "")
                       for key in same_binding_fields)
                and str(identity.get("target_blueprint_sha256", "") or "")
                    != str(context.get("target_blueprint_sha256", "") or "")
            })[:3]
            raise ApprovedModelRuntimeError(
                MODEL_RUNTIME_ADMISSION_REQUIRED,
                f"{observer_profile_id}/{observer_id}/{model_resource_id}: state={row.get('admission_state')!r}; "
                f"source_blueprint_path={source_blueprint_path}; "
                f"target_blueprint_sha256={context.get('target_blueprint_sha256', '')}; "
                f"admission_id={row.get('admission_id', '')}; fact_path={row.get('fact_path', '')}; "
                f"previous_admitted_sha256={prior_hashes!r}. "
                "Save the intended document and explicitly review/admit its exact identity; "
                "unsaved run snapshots do not inherit another file's admission.",
            )
        try:
            fact = resolve_runtime_model_admission_fact(
                source_blueprint_path,
                target_blueprint_sha256=str(context.get("target_blueprint_sha256", "") or ""),
                observer_profile_id=observer_profile_id,
                observer_id=observer_id,
                model_resource_id=model_resource_id,
                resource_revision=resource_revision,
                artifact_sha256=str(row.get("artifact_sha256", "") or ""),
                require_admitted=True,
            )
        except RuntimeModelAdmissionError as exc:
            raise ApprovedModelRuntimeError(
                MODEL_RUNTIME_ADMISSION_REQUIRED,
                f"{exc.code}: {exc.detail}",
            ) from exc
        identity = dict(fact.get("identity", {}) or {})
        proofs.append({
            "admission_id": str(fact.get("admission_id", "") or ""),
            "admission_revision": int(fact.get("admission_revision", 0) or 0),
            "state": str(fact.get("state", "") or ""),
            "target_blueprint_sha256": str(identity.get("target_blueprint_sha256", "") or ""),
            "observer_profile_id": observer_profile_id,
            "observer_id": observer_id,
            "model_resource_id": model_resource_id,
            "resource_revision": resource_revision,
            "artifact_sha256": str(identity.get("artifact_sha256", "") or ""),
            "operator_kind": str(fact.get("operator_kind", "") or ""),
            "automatic_admission": bool(fact.get("automatic_admission", False)),
        })
    return tuple(proofs)


def validate_approved_model_runtime_dependencies(
    runtime: Any,
    *,
    source_blueprint_path: Path,
    artifact_signatures: dict[Path, tuple[int, ...]],
) -> None:
    """Revalidate a resident model against the existing exact admission authority.

    Unchanged artifacts cost only stat calls, not a weight-file hash per frame.
    This is cache invalidation, not a replacement model/admission registry.
    """
    from automation_studio.runtime_model_admission_product import (
        RuntimeModelAdmissionError, resolve_runtime_model_admission_fact,
    )

    if runtime.closed:
        raise ApprovedModelRuntimeError(MODEL_RUNTIME_ADMISSION_REQUIRED, "model runtime is closed")
    models = tuple(runtime.models_by_observer.values()) if isinstance(runtime, ApprovedYoloModelStackRuntime) else (runtime.model,)
    _validate_model_dependency_proofs(runtime.runtime_admissions, models,
        source_blueprint_path=source_blueprint_path, artifact_signatures=artifact_signatures)


def retain_approved_model_dependency_validator(runtime, *, source_blueprint_path, artifact_signatures):
    """Metadata proof only, usable after the owning model worker is closed.

    No runtime is reopened, marked live or returned to an execution registry.
    The same exact admission/artifact checks are used by live observations.
    """
    validate_approved_model_runtime_dependencies(runtime, source_blueprint_path=source_blueprint_path,
        artifact_signatures=artifact_signatures)
    from copy import deepcopy
    proofs = deepcopy(runtime.runtime_admissions)
    models = deepcopy(tuple(runtime.models_by_observer.values()) if isinstance(runtime, ApprovedYoloModelStackRuntime) else (runtime.model,))
    signatures = dict(artifact_signatures)
    return lambda: _validate_model_dependency_proofs(proofs, models,
        source_blueprint_path=source_blueprint_path, artifact_signatures=signatures)


def _validate_model_dependency_proofs(proofs, models, *, source_blueprint_path, artifact_signatures):
    from automation_studio.runtime_model_admission_product import RuntimeModelAdmissionError, resolve_runtime_model_admission_fact
    if proofs:
        # Admission records prove an exact Saved Blueprint, not whatever bytes
        # later occupy that path while an inference is in flight.
        try:
            current_blueprint_sha = _sha256(source_blueprint_path)
        except OSError as exc:
            raise ApprovedModelRuntimeError(MODEL_RUNTIME_ADMISSION_IDENTITY_MISMATCH, "source Blueprint unavailable") from exc
        if any(str(proof["target_blueprint_sha256"]).removeprefix("sha256:") != current_blueprint_sha
                for proof in proofs):
            raise ApprovedModelRuntimeError(MODEL_RUNTIME_ADMISSION_IDENTITY_MISMATCH,
                "source Blueprint changed; rematerialize and re-admit the exact revision")
    for proof in proofs:
        try:
            fact = resolve_runtime_model_admission_fact(
                source_blueprint_path,
                target_blueprint_sha256=proof["target_blueprint_sha256"],
                observer_profile_id=proof["observer_profile_id"],
                observer_id=proof["observer_id"],
                model_resource_id=proof["model_resource_id"],
                resource_revision=proof["resource_revision"],
                artifact_sha256=proof["artifact_sha256"],
                require_admitted=True,
            )
        except RuntimeModelAdmissionError as exc:
            raise ApprovedModelRuntimeError(MODEL_RUNTIME_ADMISSION_REQUIRED, str(exc)) from exc
        if fact["admission_revision"] != proof["admission_revision"]:
            raise ApprovedModelRuntimeError(
                MODEL_RUNTIME_ADMISSION_IDENTITY_MISMATCH,
                "runtime admission revision changed; rematerialize the observation session",
            )
    for model in models:
        path = model.artifact_path
        try:
            before = path.stat()
            if not path.is_file():
                raise FileNotFoundError(str(path))
        except OSError as exc:
            raise ApprovedModelRuntimeError(MODEL_RUNTIME_ARTIFACT_NOT_FOUND, str(path)) from exc
        signature = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        if artifact_signatures.get(path) == signature:
            continue
        try:
            digest = _sha256(path)
            after = path.stat()
        except OSError as exc:
            raise ApprovedModelRuntimeError(MODEL_RUNTIME_ARTIFACT_NOT_FOUND, str(path)) from exc
        after_signature = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        if digest != model.artifact_sha256 or signature != after_signature:
            raise ApprovedModelRuntimeError(MODEL_RUNTIME_ARTIFACT_HASH_MISMATCH, str(path))
        artifact_signatures[path] = signature


def _product_host_root() -> Path:
    """Return the installed Automation Studio root used for isolated workers.

    Saved project paths own model artifacts, but they do not own the product
    `.venv-training` or `training_workers` installation.  Keeping those roots
    separate is required for relocatable project files and canonical runtime
    materialization.
    """

    return Path(__file__).resolve().parents[1]


def _load_model(
    project: BlueprintV2Project,
    binding: Mapping[str, Any],
    *,
    source_blueprint_path: Path,
) -> LoadedRgbLinearModel:
    model_id = str(binding.get("model_resource_id", "") or "")
    metadata = ModelResourceRegistry.from_project(project).resolve(model_id)
    descriptor = _mapping(metadata.artifact_descriptor, field_name="artifact_descriptor")
    if str(descriptor.get("kind", "") or "") != APPROVED_RGB_LINEAR_ARTIFACT_KIND:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_ARTIFACT_DESCRIPTOR_INVALID,
            f"artifact_descriptor.kind must equal {APPROVED_RGB_LINEAR_ARTIFACT_KIND!r}",
        )
    extra = sorted(set(descriptor) - {"kind", "path", "sha256"})
    if extra:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_ARTIFACT_DESCRIPTOR_INVALID,
            f"artifact_descriptor contains unsupported fields: {extra}",
        )
    expected_hash = str(descriptor.get("sha256", "") or "").strip().lower()
    if len(expected_hash) != 64 or any(ch not in "0123456789abcdef" for ch in expected_hash):
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_ARTIFACT_DESCRIPTOR_INVALID,
            "artifact_descriptor.sha256 must be a lowercase SHA-256 hex digest",
        )
    artifact_path = _safe_artifact_path(source_blueprint_path, str(descriptor.get("path", "") or ""))
    actual_hash = _sha256(artifact_path)
    if actual_hash != expected_hash:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_ARTIFACT_HASH_MISMATCH,
            f"expected {expected_hash}, got {actual_hash}",
        )
    try:
        payload = json.loads(artifact_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ApprovedModelRuntimeError(MODEL_RUNTIME_MODEL_SCHEMA_INVALID, str(exc)) from exc
    if not isinstance(payload, Mapping):
        raise ApprovedModelRuntimeError(MODEL_RUNTIME_MODEL_SCHEMA_INVALID, "model artifact must be an object")
    forbidden_path = _find_forbidden_key(payload)
    if forbidden_path:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_EXECUTABLE_CONTENT_FORBIDDEN,
            f"executable/runtime field is forbidden: {forbidden_path}",
        )
    allowed = {"schema", "model_id", "weights", "bias", "threshold"}
    extra_model = sorted(set(str(key) for key in payload) - allowed)
    if extra_model:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_MODEL_SCHEMA_INVALID,
            f"model artifact contains unsupported fields: {extra_model}",
        )
    if str(payload.get("schema", "") or "") != APPROVED_RGB_LINEAR_MODEL_SCHEMA:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_MODEL_SCHEMA_INVALID,
            f"model schema must equal {APPROVED_RGB_LINEAR_MODEL_SCHEMA!r}",
        )
    if str(payload.get("model_id", "") or "") != model_id:
        raise ApprovedModelRuntimeError(MODEL_RUNTIME_MODEL_SCHEMA_INVALID, "model_id does not match ModelResource")
    weights_value = payload.get("weights")
    if not isinstance(weights_value, list) or len(weights_value) != 3:
        raise ApprovedModelRuntimeError(MODEL_RUNTIME_MODEL_SCHEMA_INVALID, "weights must contain exactly three numbers")
    try:
        weights = tuple(float(item) for item in weights_value)
        bias = float(payload.get("bias", 0.0))
        threshold = float(payload.get("threshold", 0.5))
    except (TypeError, ValueError) as exc:
        raise ApprovedModelRuntimeError(MODEL_RUNTIME_MODEL_SCHEMA_INVALID, "weights/bias/threshold must be numeric") from exc
    if not all(math.isfinite(item) and abs(item) <= 32.0 for item in (*weights, bias, threshold)):
        raise ApprovedModelRuntimeError(MODEL_RUNTIME_MODEL_SCHEMA_INVALID, "model coefficients must be finite and bounded")
    return LoadedRgbLinearModel(
        model_id=model_id,
        weights=(weights[0], weights[1], weights[2]),
        bias=bias,
        threshold=threshold,
        artifact_path=artifact_path,
        artifact_sha256=actual_hash,
    )


def materialize_approved_model_runtime(
    project: BlueprintV2Project,
    plan: Any,
    *,
    source_blueprint_path: str | Path,
    external_scene_state_provider_present: bool = False,
    persistent_yolo_session_factory: Callable[..., Any] | None = None,
    ocr_backend_registry: Any | None = None,
    model_stack_observer_execution_mode: str = MODEL_STACK_OBSERVER_EXECUTION_CANONICAL,
    model_stack_residency_mode: str = MODEL_STACK_RESIDENCY_CANONICAL,
) -> ApprovedModelRuntime | ApprovedYoloModelRuntime | ApprovedYoloModelStackRuntime | None:
    match = _single_model_binding_set(plan)
    if match is None:
        return None
    requested_execution_mode = str(model_stack_observer_execution_mode or MODEL_STACK_OBSERVER_EXECUTION_CANONICAL).strip().lower()
    requested_residency_mode = str(model_stack_residency_mode or MODEL_STACK_RESIDENCY_CANONICAL).strip().lower()
    if requested_execution_mode not in SUPPORTED_MODEL_STACK_OBSERVER_EXECUTION_MODES:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_MULTI_BINDING_UNSUPPORTED,
            f"unsupported model stack observer execution mode: {requested_execution_mode!r}",
        )
    if requested_residency_mode not in SUPPORTED_MODEL_STACK_RESIDENCY_MODES:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_MULTI_BINDING_UNSUPPORTED,
            f"unsupported model stack residency mode: {requested_residency_mode!r}",
        )
    # Canonical residency is resolved after the compiled binding cardinality is known.
    # A single binding keeps the long-standing eager behavior; a multi-binding stack
    # uses the MR4-proven baseline-eager/scoped-nonblocking-warm implementation.
    residency_mode = requested_residency_mode

    if external_scene_state_provider_present:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_EXTERNAL_SCENE_PROVIDER_FORBIDDEN,
            "an approved model binding may not be bypassed by an externally injected SceneState provider",
        )
    node, bindings = match
    if requested_residency_mode == MODEL_STACK_RESIDENCY_CANONICAL:
        residency_mode = (
            MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_NONBLOCKING_WARM_CANDIDATE
            if len(bindings) > 1
            else MODEL_STACK_RESIDENCY_EAGER
        )
    else:
        residency_mode = requested_residency_mode
    execution_mode = requested_execution_mode
    if requested_execution_mode == MODEL_STACK_OBSERVER_EXECUTION_CANONICAL:
        execution_mode = (
            MODEL_STACK_OBSERVER_EXECUTION_BOUNDED_CONCURRENT_CANDIDATE
            if len(bindings) > 1
            else MODEL_STACK_OBSERVER_EXECUTION_SEQUENTIAL
        )
    if len(bindings) <= 1 and execution_mode != MODEL_STACK_OBSERVER_EXECUTION_SEQUENTIAL:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_MULTI_BINDING_UNSUPPORTED,
            "non-sequential model-stack observer execution requires multiple approved model bindings",
        )
    if len(bindings) <= 1 and residency_mode != MODEL_STACK_RESIDENCY_EAGER:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_MULTI_BINDING_UNSUPPORTED,
            "activation-informed residency candidates currently require multiple approved model bindings",
        )
    runtime_admissions = _require_exact_runtime_model_admissions(
        source_blueprint_path=Path(source_blueprint_path).resolve(),
        bindings=bindings,
    )
    profile_value = dict(getattr(node, "params", {}).get("perception_profile", {}) or {})
    observers = list(profile_value.get("observers", []) or [])
    rgb_observers = [
        item for item in observers
        if str(item.get("observer_type", "") or "") == APPROVED_RGB_LINEAR_MODEL_OBSERVER
    ]
    yolo_observers = [
        item for item in observers
        if str(item.get("observer_type", "") or "") == YOLO_DETECT_OBSERVER
    ]
    if len(bindings) > 1:
        if rgb_observers:
            raise ApprovedModelRuntimeError(
                MODEL_RUNTIME_MULTI_BINDING_UNSUPPORTED,
                "Layer 6B multi-binding runtime currently supports yolo_detect observers only",
            )
        observer_by_id = {
            str(item.get("observer_id", "") or ""): item
            for item in yolo_observers
        }
        binding_by_observer: dict[str, dict[str, Any]] = {}
        for binding in bindings:
            observer_id = str(binding.get("observer_id", "") or "")
            if not observer_id or observer_id not in observer_by_id:
                raise ApprovedModelRuntimeError(
                    MODEL_RUNTIME_BINDING_AMBIGUOUS,
                    f"multi-model binding references unknown yolo observer_id {observer_id!r}",
                )
            if observer_id in binding_by_observer:
                raise ApprovedModelRuntimeError(
                    MODEL_RUNTIME_BINDING_AMBIGUOUS,
                    f"duplicate multi-model observer binding {observer_id!r}",
                )
            binding_by_observer[observer_id] = binding
        if len(binding_by_observer) != len(yolo_observers):
            raise ApprovedModelRuntimeError(
                MODEL_RUNTIME_BINDING_AMBIGUOUS,
                "every yolo_detect observer must have exactly one compiled model binding",
            )

        models_by_observer = {
            observer_id: _load_yolo_artifact(
                project,
                binding,
                source_blueprint_path=Path(source_blueprint_path).resolve(),
            )
            for observer_id, binding in binding_by_observer.items()
        }
        factory = persistent_yolo_session_factory or PersistentUltralyticsYOLOSession
        sessions_by_model_resource: dict[str, Any] = {}
        eager_session_start_count = 0
        baseline_eager_model_resource_ids: tuple[str, ...] = ()

        eager_models: list[LoadedYoloArtifact] = []
        if residency_mode == MODEL_STACK_RESIDENCY_EAGER:
            eager_models = list(models_by_observer.values())
        elif residency_mode in {
            MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_LAZY_CANDIDATE,
            MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_NONBLOCKING_WARM_CANDIDATE,
        }:
            context_activation = dict(profile_value.get("context_activation", {}) or {})
            activation_mode = str(context_activation.get("mode", "all") or "all")
            raw_scope_keys = context_activation.get("scope_keys", []) or []
            scope_keys = tuple(str(item or "").strip() for item in raw_scope_keys if str(item or "").strip())
            if activation_mode != "binding_scope" or not scope_keys:
                # No contextual gate means every configured observer is baseline-active.
                # Preserve eager behavior rather than guessing a specialized subset.
                eager_models = list(models_by_observer.values())
            else:
                for model in models_by_observer.values():
                    gated = any(
                        key in model.model_scope and model.model_scope.get(key) != "*"
                        for key in scope_keys
                    )
                    if not gated:
                        eager_models.append(model)
            baseline_eager_model_resource_ids = tuple(sorted({model.model_id for model in eager_models}))

        if eager_models:
            try:
                for model in eager_models:
                    if model.model_id in sessions_by_model_resource:
                        continue
                    sessions_by_model_resource[model.model_id] = _start_persistent_yolo_session(factory, model)
                    eager_session_start_count += 1
            except Exception as start_exc:
                cleanup_errors: list[str] = []
                for model_id, session in list(sessions_by_model_resource.items()):
                    try:
                        session.close()
                    except Exception as close_exc:
                        detail = f"{type(close_exc).__name__}:{close_exc}"
                        try:
                            child = dict(session.summary() or {})
                        except Exception as summary_exc:
                            child = {
                                "summary_error": f"{type(summary_exc).__name__}:{summary_exc}"
                            }
                        identity = {
                            key: child.get(key)
                            for key in (
                                "process_pid",
                                "last_process_pid",
                                "process_exit_confirmed",
                                "cleanup_confirmed",
                                "cleanup_error",
                            )
                            if key in child
                        }
                        cleanup_errors.append(
                            f"{model_id}:{detail}:terminal={identity!r}"
                        )
                if cleanup_errors:
                    raise ApprovedModelRuntimeError(
                        MODEL_RUNTIME_CLEANUP_INCOMPLETE,
                        "eager_start_failure_cleanup:" + "|".join(cleanup_errors),
                    ) from start_exc
                raise

        session_warm_executor = None
        if residency_mode == MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_NONBLOCKING_WARM_CANDIDATE:
            deferred_model_count = max(0, len({model.model_id for model in models_by_observer.values()}) - len(sessions_by_model_resource))
            if deferred_model_count > 0:
                session_warm_executor = ThreadPoolExecutor(
                    max_workers=max(1, min(deferred_model_count, 4)),
                    thread_name_prefix="koyori-model-warm",
                )

        base = ObserverRuntimeRegistry(ocr_backend_registry=ocr_backend_registry)
        handlers: dict[str, Callable[[Any, DeclarativeObserverProfile], ObserverResult]] = {
            observer_type: (lambda frame, profile, _base=base: _base.observe(frame, profile))
            for observer_type in base.supported_types
        }
        runtime_holder_stack: dict[str, ApprovedYoloModelStackRuntime] = {}

        def _stack_detect(frame: Any, profile: DeclarativeObserverProfile) -> tuple[LoadedYoloArtifact, Any, int, int, float]:
            runtime = runtime_holder_stack["runtime"]
            model = runtime.models_by_observer.get(profile.observer_id)
            if model is None:
                raise ApprovedModelRuntimeError(
                    MODEL_RUNTIME_BINDING_AMBIGUOUS,
                    f"no approved model runtime binding for observer_id {profile.observer_id!r}",
                )
            try:
                session = runtime.ensure_session(model)
                payload = bytes(frame.payload or b"")
                width, height = [int(value) for value in frame.content_size]
                started = time.perf_counter()
                result = session.detect_rgb(
                    payload,
                    width=width,
                    height=height,
                    frame_id=str(frame.frame_id or ""),
                    pixel_format=str(frame.pixel_format or "rgb24"),
                    confidence_threshold=float(profile.params.get("confidence_threshold", 0.25)),
                    iou_threshold=float(profile.params.get("iou_threshold", 0.45)),
                    max_detections=int(profile.params.get("max_detections", 100)),
                    class_filter=tuple(int(item) for item in profile.params.get("class_filter", [])),
                )
            except CancelledError:
                raise
            except Exception as exc:
                detail=(f"observer_id={profile.observer_id}; model_resource_id={model.model_id}; "
                        f"revision={model.resource_revision}; {type(exc).__name__}:{exc}")
                if isinstance(exc, TimeoutError):
                    raise TimeoutError("MODEL_STACK_INFERENCE_TIMEOUT: "+detail) from exc
                raise ApprovedModelRuntimeError("MODEL_STACK_INFERENCE_FAILED",detail) from exc
            return model, result, width, height, (time.perf_counter() - started) * 1000.0

        def _stack_project_result(
            profile: DeclarativeObserverProfile,
            model: LoadedYoloArtifact,
            result: Any,
            width: int,
            height: int,
        ) -> ObserverResult:
            runtime = runtime_holder_stack["runtime"]
            canonical_detections, duplicate_suppressions = (
                _canonical_same_class_duplicate_suppression(
                    result.detections,
                    iou_threshold=float(profile.params.get("iou_threshold", 0.45)),
                )
            )
            instances: list[ObserverInstanceResult] = []
            for item in canonical_detections:
                try:
                    model_class_id = int(item.get("class_id", -1))
                except Exception:
                    continue
                if model_class_id not in model.class_map:
                    continue
                box = item.get("box", {})
                if not isinstance(box, Mapping):
                    continue
                try:
                    x = max(0, int(box.get("x", 0) or 0))
                    y = max(0, int(box.get("y", 0) or 0))
                    box_w = max(0, int(box.get("width", 0) or 0))
                    box_h = max(0, int(box.get("height", 0) or 0))
                    confidence = max(0.0, min(1.0, float(item.get("confidence", 0.0) or 0.0)))
                except (TypeError, ValueError):
                    continue
                if box_w <= 0 or box_h <= 0:
                    continue
                bbox = (x, y, box_w, box_h)
                project_class_id = int(model.class_map[model_class_id])
                instances.append(
                    ObserverInstanceResult(
                        instance_id=_yolo_instance_id(project_class_id, bbox),
                        point_x=float(x + box_w / 2.0),
                        point_y=float(y + box_h / 2.0),
                        bbox=bbox,
                        match_count=1,
                        confidence=confidence,
                        reason=(
                            f"approved_yolo_stack:model={model.model_id}:model_class={model_class_id}:"
                            f"project_class={project_class_id}:label={str(item.get('label', '') or '')}"
                        ),
                        class_id=project_class_id,
                        model_class_id=model_class_id,
                        class_label=str(item.get("label", "") or ""),
                    )
                )
            runtime.inference_count += 1
            counters = runtime.observer_counters[profile.observer_id]
            counters["inference_count"] += 1
            runtime.detection_count += len(instances)
            counters["detection_count"] += len(instances)
            matched = bool(instances)
            if matched:
                runtime.positive_count += 1
                counters["positive_count"] += 1
            confidence = max((item.confidence for item in instances), default=0.0)
            primary = instances[0] if instances else None
            diagnostics = _yolo_detection_diagnostics(
                profile,
                result,
                width=width,
                height=height,
            )
            diagnostics["canonical_detection_count"] = len(canonical_detections)
            diagnostics["canonical_detection_details"] = [
                {
                    "label": str(item.get("label", "") or ""),
                    "class_id": int(item.get("class_id", -1)),
                    "confidence": float(item.get("confidence", 0.0) or 0.0),
                    "box": dict(item.get("box", {}) or {}),
                }
                for item in canonical_detections[:64]
            ]
            diagnostics["duplicate_suppressed_count"] = len(duplicate_suppressions)
            diagnostics["duplicate_suppressions"] = duplicate_suppressions[:64]
            diagnostics["canonical_nms_iou_threshold"] = float(
                profile.params.get("iou_threshold", 0.45)
            )
            diagnostics["post_worker_duplicate_suppression"] = True
            diagnostics["projected_detection_count"] = len(instances)
            diagnostics["projection_rejected_count"] = max(
                0,
                len(canonical_detections) - len(instances),
            )
            runtime.observer_diagnostics[profile.observer_id] = diagnostics
            return ObserverResult(
                matched=matched,
                observer_id=profile.observer_id,
                observer_type=profile.observer_type,
                output=profile.output,
                point_x=(primary.point_x if primary else None),
                point_y=(primary.point_y if primary else None),
                bbox=(primary.bbox if primary else None),
                match_count=len(instances),
                aggregate_match_count=len(instances),
                confidence=confidence,
                sample_count=width * height,
                reason=(
                    f"approved_yolo_stack_detections:{len(instances)}:model_resource={model.model_id}"
                    if matched else f"approved_yolo_stack_no_detection:model_resource={model.model_id}"
                ),
                instances=tuple(instances),
                component_extraction_complete=True,
                authoritative_absence=(not matched and profile.output.kind == "entity_position"),
                source_metadata={
                    "model_resource_id": model.model_id,
                    "model_role": model.model_role,
                    "model_scope": dict(model.model_scope),
                    "resource_revision": model.resource_revision,
                },
            )

        def stack_yolo_handler(frame: Any, profile: DeclarativeObserverProfile) -> ObserverResult:
            runtime = runtime_holder_stack["runtime"]
            model = runtime.models_by_observer.get(profile.observer_id)
            if model is None:
                raise ApprovedModelRuntimeError(
                    MODEL_RUNTIME_BINDING_AMBIGUOUS,
                    f"no approved model runtime binding for observer_id {profile.observer_id!r}",
                )
            if (
                runtime.residency_mode == MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_NONBLOCKING_WARM_CANDIDATE
                and not runtime.session_is_resident(model.model_id)
            ):
                session = runtime.request_nonblocking_session(model)
                if session is None:
                    runtime.warming_observation_skip_count += 1
                    width, height = [int(value) for value in frame.content_size]
                    return ObserverResult(
                        matched=False,
                        observer_id=profile.observer_id,
                        observer_type=profile.observer_type,
                        output=profile.output,
                        match_count=0,
                        aggregate_match_count=0,
                        confidence=0.0,
                        sample_count=width * height,
                        reason=f"approved_yolo_stack_model_warming_nonblocking:model_resource={model.model_id}",
                        instances=(),
                        component_extraction_complete=False,
                        authoritative_absence=False,
                        authoritative_negative=False,
                        source_metadata={
                            "model_resource_id": model.model_id,
                            "model_role": model.model_role,
                            "model_scope": dict(model.model_scope),
                            "resource_revision": model.resource_revision,
                            "model_warming": True,
                            "physical_session_resident": False,
                        },
                    )
            model, result, width, height, _elapsed_ms = _stack_detect(frame, profile)
            return _stack_project_result(profile, model, result, width, height)

        observer_batch_dispatcher = None
        observer_batch_timed_dispatcher = None
        observer_batch_support_predicate = None
        observer_executor = None
        if execution_mode == MODEL_STACK_OBSERVER_EXECUTION_BOUNDED_CONCURRENT_CANDIDATE:
            max_workers = max(1, min(len({model.model_id for model in models_by_observer.values()}), len(models_by_observer), 4))
            observer_executor = ThreadPoolExecutor(
                max_workers=max_workers,
                thread_name_prefix="koyori-model-observer",
            )

            def _validate_concurrent_profiles(profiles: list[DeclarativeObserverProfile]) -> None:
                if not profiles or any(profile.observer_type != YOLO_DETECT_OBSERVER for profile in profiles):
                    raise ApprovedModelRuntimeError(
                        MODEL_RUNTIME_MULTI_BINDING_UNSUPPORTED,
                        "bounded concurrent model-stack scheduling accepts only admitted yolo_detect observers",
                    )
                if any(profile.observer_id not in models_by_observer for profile in profiles):
                    raise ApprovedModelRuntimeError(
                        MODEL_RUNTIME_BINDING_AMBIGUOUS,
                        "bounded concurrent model-stack scheduling received an unbound observer",
                    )

            def _run_concurrent(frame: Any, profiles: list[DeclarativeObserverProfile]) -> list[tuple[ObserverResult, dict[str, Any]]]:
                _validate_concurrent_profiles(profiles)
                runtime = runtime_holder_stack["runtime"]
                executor = runtime.observer_executor
                if executor is None:
                    raise RuntimeError("MODEL_STACK_CONCURRENT_EXECUTOR_CLOSED")
                futures = [executor.submit(_stack_detect, frame, profile) for profile in profiles]
                detected = [future.result() for future in futures]
                output: list[tuple[ObserverResult, dict[str, Any]]] = []
                for profile, (model, result, width, height, elapsed_ms) in zip(profiles, detected):
                    projected = _stack_project_result(profile, model, result, width, height)
                    output.append((projected, {
                        "observer_preprocess_ms": 0.0,
                        "observer_match_ms": float(elapsed_ms),
                        "observer_total_ms": float(elapsed_ms),
                        "execution_backend": "persistent_yolo_bounded_concurrent_candidate",
                        "observer_schedule_mode": execution_mode,
                    }))
                runtime.observer_batch_dispatch_count += 1
                runtime.observer_batch_observer_count += len(profiles)
                return output

            def concurrent_batch_supports(_frame: Any, profiles: list[DeclarativeObserverProfile]) -> bool:
                runtime = runtime_holder_stack["runtime"]
                if runtime.residency_mode == MODEL_STACK_RESIDENCY_BASELINE_EAGER_SCOPED_NONBLOCKING_WARM_CANDIDATE:
                    runtime._harvest_warm_futures()
                    for profile in profiles:
                        model = models_by_observer.get(profile.observer_id)
                        if model is None or model.model_id not in runtime.sessions_by_model_resource:
                            return False
                return bool(
                    profiles
                    and len(profiles) >= 2
                    and all(
                        profile.observer_type == YOLO_DETECT_OBSERVER
                        and profile.observer_id in models_by_observer
                        for profile in profiles
                    )
                )

            def concurrent_batch_handler(frame: Any, profiles: list[DeclarativeObserverProfile]) -> list[ObserverResult]:
                return [item[0] for item in _run_concurrent(frame, profiles)]

            def concurrent_batch_timed_handler(frame: Any, profiles: list[DeclarativeObserverProfile]) -> list[tuple[ObserverResult, dict[str, Any]]]:
                return _run_concurrent(frame, profiles)

            observer_batch_support_predicate = concurrent_batch_supports
            observer_batch_dispatcher = concurrent_batch_handler
            observer_batch_timed_dispatcher = concurrent_batch_timed_handler

        handlers[YOLO_DETECT_OBSERVER] = stack_yolo_handler
        registry = ObserverRuntimeRegistry(
            handlers,
            observer_batch_dispatcher=observer_batch_dispatcher,
            observer_batch_timed_dispatcher=observer_batch_timed_dispatcher,
            observer_batch_support_predicate=observer_batch_support_predicate,
            ocr_backend_registry=ocr_backend_registry,
        )
        stack_runtime = ApprovedYoloModelStackRuntime(
            models_by_observer=models_by_observer,
            sessions_by_model_resource=sessions_by_model_resource,
            observer_registry=registry,
            runtime_admissions=runtime_admissions,
            observer_execution_mode=execution_mode,
            observer_execution_requested_mode=requested_execution_mode,
            residency_mode=residency_mode,
            residency_requested_mode=requested_residency_mode,
            session_factory=factory,
            observer_executor=observer_executor,
            session_warm_executor=session_warm_executor,
            eager_session_start_count=eager_session_start_count,
            baseline_eager_model_resource_ids=baseline_eager_model_resource_ids,
        )
        runtime_holder_stack["runtime"] = stack_runtime
        return stack_runtime

    binding = bindings[0]
    if len(rgb_observers) + len(yolo_observers) != 1:
        raise ApprovedModelRuntimeError(
            MODEL_RUNTIME_BINDING_AMBIGUOUS,
            "approved model binding requires exactly one supported model-backed observer",
        )

    base = ObserverRuntimeRegistry(ocr_backend_registry=ocr_backend_registry)
    handlers: dict[str, Callable[[Any, DeclarativeObserverProfile], ObserverResult]] = {
        observer_type: (lambda frame, profile, _base=base: _base.observe(frame, profile))
        for observer_type in base.supported_types
    }

    if rgb_observers:
        observer_id = str(rgb_observers[0].get("observer_id", "") or "")
        model = _load_model(project, binding, source_blueprint_path=Path(source_blueprint_path).resolve())
        runtime_holder: dict[str, ApprovedModelRuntime] = {}

        def model_handler(frame: Any, profile: DeclarativeObserverProfile) -> ObserverResult:
            runtime = runtime_holder["runtime"]
            matched, score, means = model.infer(
                bytes(frame.payload or b""),
                width=int(frame.content_size[0]),
                height=int(frame.content_size[1]),
                pixel_format=str(frame.pixel_format or ""),
            )
            runtime.inference_count += 1
            if matched:
                runtime.positive_count += 1
            return ObserverResult(
                matched=matched,
                observer_id=profile.observer_id,
                observer_type=profile.observer_type,
                output=profile.output,
                confidence=max(0.0, min(1.0, score)),
                sample_count=int(frame.content_size[0]) * int(frame.content_size[1]),
                reason=(
                    f"approved_model_positive:mean_rgb={means!r}:score={score:.6f}"
                    if matched
                    else f"approved_model_negative:mean_rgb={means!r}:score={score:.6f}"
                ),
                authoritative_negative=(not matched and profile.output.kind == "presence_flag"),
                negative_confidence=(1.0 if not matched and profile.output.kind == "presence_flag" else 0.0),
            )

        handlers[APPROVED_RGB_LINEAR_MODEL_OBSERVER] = model_handler
        registry = ObserverRuntimeRegistry(handlers, ocr_backend_registry=ocr_backend_registry)
        runtime = ApprovedModelRuntime(
            model=model,
            observer_registry=registry,
            observer_id=observer_id,
            runtime_admissions=runtime_admissions,
        )
        runtime_holder["runtime"] = runtime
        return runtime

    observer_id = str(yolo_observers[0].get("observer_id", "") or "")
    model = _load_yolo_artifact(project, binding, source_blueprint_path=Path(source_blueprint_path).resolve())
    factory = persistent_yolo_session_factory or PersistentUltralyticsYOLOSession
    session = _start_persistent_yolo_session(factory, model)
    runtime_holder_yolo: dict[str, ApprovedYoloModelRuntime] = {}

    def yolo_handler(frame: Any, profile: DeclarativeObserverProfile) -> ObserverResult:
        runtime = runtime_holder_yolo["runtime"]
        payload = bytes(frame.payload or b"")
        width, height = [int(value) for value in frame.content_size]
        result = session.detect_rgb(
            payload,
            width=width,
            height=height,
            frame_id=str(frame.frame_id or ""),
            pixel_format=str(frame.pixel_format or "rgb24"),
            confidence_threshold=float(profile.params.get("confidence_threshold", 0.25)),
            iou_threshold=float(profile.params.get("iou_threshold", 0.45)),
            max_detections=int(profile.params.get("max_detections", 100)),
            class_filter=tuple(int(item) for item in profile.params.get("class_filter", [])),
        )
        runtime.inference_count += 1
        canonical_detections, duplicate_suppressions = (
            _canonical_same_class_duplicate_suppression(
                result.detections,
                iou_threshold=float(profile.params.get("iou_threshold", 0.45)),
            )
        )
        instances: list[ObserverInstanceResult] = []
        for item in canonical_detections:
            try:
                model_class_id = int(item.get("class_id", -1))
            except Exception:
                continue
            if model_class_id not in model.class_map:
                continue
            box = item.get("box", {})
            if not isinstance(box, Mapping):
                continue
            try:
                x = max(0, int(box.get("x", 0) or 0))
                y = max(0, int(box.get("y", 0) or 0))
                box_w = max(0, int(box.get("width", 0) or 0))
                box_h = max(0, int(box.get("height", 0) or 0))
                confidence = max(0.0, min(1.0, float(item.get("confidence", 0.0) or 0.0)))
            except (TypeError, ValueError):
                continue
            if box_w <= 0 or box_h <= 0:
                continue
            bbox = (x, y, box_w, box_h)
            project_class_id = int(model.class_map[model_class_id])
            instances.append(
                ObserverInstanceResult(
                    instance_id=_yolo_instance_id(project_class_id, bbox),
                    point_x=float(x + box_w / 2.0),
                    point_y=float(y + box_h / 2.0),
                    bbox=bbox,
                    match_count=1,
                    confidence=confidence,
                    reason=(
                        f"approved_yolo:model_class={model_class_id}:project_class={project_class_id}:"
                        f"label={str(item.get('label', '') or '')}"
                    ),
                    class_id=project_class_id,
                    model_class_id=model_class_id,
                    class_label=str(item.get("label", "") or ""),
                )
            )
        runtime.detection_count += len(instances)
        matched = bool(instances)
        if matched:
            runtime.positive_count += 1
        confidence = max((item.confidence for item in instances), default=0.0)
        primary = instances[0] if instances else None
        diagnostics = _yolo_detection_diagnostics(
            profile,
            result,
            width=width,
            height=height,
        )
        diagnostics["canonical_detection_count"] = len(canonical_detections)
        diagnostics["canonical_detection_details"] = [
            {
                "label": str(item.get("label", "") or ""),
                "class_id": int(item.get("class_id", -1)),
                "confidence": float(item.get("confidence", 0.0) or 0.0),
                "box": dict(item.get("box", {}) or {}),
            }
            for item in canonical_detections[:64]
        ]
        diagnostics["duplicate_suppressed_count"] = len(duplicate_suppressions)
        diagnostics["duplicate_suppressions"] = duplicate_suppressions[:64]
        diagnostics["canonical_nms_iou_threshold"] = float(
            profile.params.get("iou_threshold", 0.45)
        )
        diagnostics["post_worker_duplicate_suppression"] = True
        diagnostics["projected_detection_count"] = len(instances)
        diagnostics["projection_rejected_count"] = max(
            0,
            len(canonical_detections) - len(instances),
        )
        runtime.last_observer_diagnostics = diagnostics
        return ObserverResult(
            matched=matched,
            observer_id=profile.observer_id,
            observer_type=profile.observer_type,
            output=profile.output,
            point_x=(primary.point_x if primary else None),
            point_y=(primary.point_y if primary else None),
            bbox=(primary.bbox if primary else None),
            match_count=len(instances),
            aggregate_match_count=len(instances),
            confidence=confidence,
            sample_count=width * height,
            reason=(
                f"approved_yolo_detections:{len(instances)}:model_resource={model.model_id}"
                if matched else f"approved_yolo_no_detection:model_resource={model.model_id}"
            ),
            instances=tuple(instances),
            component_extraction_complete=True,
            authoritative_absence=(not matched and profile.output.kind == "entity_position"),
            source_metadata={
                "model_resource_id": model.model_id,
                "model_role": model.model_role,
                "model_scope": dict(model.model_scope),
                "resource_revision": model.resource_revision,
            },
        )

    handlers[YOLO_DETECT_OBSERVER] = yolo_handler
    registry = ObserverRuntimeRegistry(handlers, ocr_backend_registry=ocr_backend_registry)
    runtime_yolo = ApprovedYoloModelRuntime(
        model=model,
        session=session,
        observer_registry=registry,
        observer_id=observer_id,
        runtime_admissions=runtime_admissions,
    )
    runtime_holder_yolo["runtime"] = runtime_yolo
    return runtime_yolo


__all__ = [
    "APPROVED_MODEL_RUNTIME_CONTRACT",
    "APPROVED_RGB_LINEAR_ARTIFACT_KIND",
    "APPROVED_RGB_LINEAR_MODEL_SCHEMA",
    "YOLO_LOCAL_ARTIFACT_KIND",
    "APPROVED_YOLO_RUNTIME_CONTRACT",
    "APPROVED_YOLO_STACK_RUNTIME_CONTRACT",
    "MODEL_STACK_OBSERVER_EXECUTION_CANONICAL",
    "MODEL_STACK_OBSERVER_EXECUTION_SEQUENTIAL",
    "MODEL_STACK_OBSERVER_EXECUTION_BOUNDED_CONCURRENT_CANDIDATE",
    "SUPPORTED_MODEL_STACK_OBSERVER_EXECUTION_MODES",
    "MODEL_RUNTIME_BINDING_AMBIGUOUS",
    "MODEL_RUNTIME_ARTIFACT_DESCRIPTOR_INVALID",
    "MODEL_RUNTIME_ARTIFACT_PATH_INVALID",
    "MODEL_RUNTIME_ARTIFACT_NOT_FOUND",
    "MODEL_RUNTIME_ARTIFACT_HASH_MISMATCH",
    "MODEL_RUNTIME_MODEL_SCHEMA_INVALID",
    "MODEL_RUNTIME_EXECUTABLE_CONTENT_FORBIDDEN",
    "MODEL_RUNTIME_EXTERNAL_SCENE_PROVIDER_FORBIDDEN",
    "MODEL_RUNTIME_BACKEND_UNSUPPORTED",
    "MODEL_RUNTIME_CLASS_MAP_INVALID",
    "MODEL_RUNTIME_MULTI_BINDING_UNSUPPORTED",
    "MODEL_RUNTIME_ADMISSION_REQUIRED",
    "MODEL_RUNTIME_ADMISSION_BINDING_NOT_READY",
    "MODEL_RUNTIME_ADMISSION_IDENTITY_MISMATCH",
    "MODEL_RUNTIME_ADMISSION_LEGACY_BINDING_UNSUPPORTED",
    "MODEL_RUNTIME_YOLO_WORKER_START_FAILED",
    "MODEL_RUNTIME_CLEANUP_INCOMPLETE",
    "ApprovedModelRuntimeError",
    "ApprovedModelRuntime",
    "LoadedYoloArtifact",
    "ApprovedYoloModelRuntime",
    "ApprovedYoloModelStackRuntime",
    "materialize_approved_model_runtime",
    "validate_approved_model_runtime_dependencies",
]
