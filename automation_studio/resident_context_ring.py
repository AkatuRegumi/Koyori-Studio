from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

"""Bounded immutable recent-context history for the long-lived Koyori Resident.

The context ring stores only detached JSON-like facts already owned by the
Resident host, inbox, state projection and read-only environment observation.
It never retains Capture/FrameBus/FrameLease objects, RuntimePlan, Runner,
InputOwnership, HWND authority, provider objects, or mutable execution state.

R4 intentionally stores semantic SceneState/frame-manifest context rather than
raw desktop pixels. A later visual-context/artifact layer may attach bounded
image assets without changing this ownership boundary.
"""

from collections import deque
from dataclasses import dataclass, field
import hashlib
import json
import threading
import time
import uuid
from typing import Any, Callable, Mapping, Sequence

from automation_studio.resident_state_projection import project_resident_state


RESIDENT_CONTEXT_RING_SCHEMA = "resident_context_ring_v0_1"
RESIDENT_CONTEXT_RING_CONTRACT = (
    "bounded_process_local_detached_recent_resident_state_environment_scene_and_frame_manifest_"
    "context_no_live_capture_no_framelease_no_runtimeplan_no_runner_no_input_no_shell_no_hidden_queue_v0_1"
)
RESIDENT_CONTEXT_SAMPLE_SCHEMA = "resident_context_sample_v0_1"
RESIDENT_ATTENTION_SESSION_SCHEMA = "resident_attention_session_v0_1"

DEFAULT_CONTEXT_RETENTION_MS = 5 * 60 * 1000
DEFAULT_CONTEXT_MAX_SAMPLES = 300
DEFAULT_CONTEXT_SAMPLE_INTERVAL_MS = 1000
MIN_CONTEXT_SAMPLE_INTERVAL_MS = 100
DEFAULT_ATTENTION_DURATION_MS = 60_000
MAX_ATTENTION_DURATION_MS = 10 * 60 * 1000

NowMs = Callable[[], int]
ConsultationHealth = Callable[[], Mapping[str, Any]]


def _json_detached(value: Any) -> Any:
    """Round-trip through JSON so stored facts cannot alias live product state."""

    return json.loads(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str))


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _stable_signature(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ResidentAttentionSession:
    session_id: str
    reason: str
    focus: str
    started_at_ms: int
    expires_at_ms: int
    active: bool = True
    ended_at_ms: int = 0
    end_reason: str = ""
    schema: str = RESIDENT_ATTENTION_SESSION_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "session_id": self.session_id,
            "reason": self.reason,
            "focus": self.focus,
            "started_at_ms": int(self.started_at_ms),
            "expires_at_ms": int(self.expires_at_ms),
            "active": bool(self.active),
            "ended_at_ms": int(self.ended_at_ms),
            "end_reason": self.end_reason,
            "execution_authority": False,
            "input_authority": False,
            "capture_authority": False,
        }


@dataclass(frozen=True)
class ResidentContextSample:
    sample_id: str
    sampled_at_ms: int
    projection: Mapping[str, Any]
    environment: Mapping[str, Any]
    observation: Mapping[str, Any]
    attention_session: Mapping[str, Any] = field(default_factory=dict)
    signature: str = ""
    schema: str = RESIDENT_CONTEXT_SAMPLE_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "sample_id": self.sample_id,
            "sampled_at_ms": int(self.sampled_at_ms),
            "projection": _json_detached(dict(self.projection or {})),
            "environment": _json_detached(dict(self.environment or {})),
            "observation": _json_detached(dict(self.observation or {})),
            "attention_session": _json_detached(dict(self.attention_session or {})),
            "signature": self.signature,
            "detached_snapshot": True,
            "raw_pixel_payload_persisted": False,
            "live_capture_state_persisted": False,
            "framelease_persisted": False,
            "runtime_plan_persisted": False,
            "runner_persisted": False,
            "input_ownership_persisted": False,
        }


class ResidentContextRing:
    """Thread-safe bounded ring of detached recent context samples."""

    def __init__(
        self,
        *,
        max_samples: int = DEFAULT_CONTEXT_MAX_SAMPLES,
        retention_ms: int = DEFAULT_CONTEXT_RETENTION_MS,
        now_ms: NowMs | None = None,
    ) -> None:
        if int(max_samples) < 1:
            raise ValueError("RESIDENT_CONTEXT_MAX_SAMPLES_INVALID")
        if int(retention_ms) < 1:
            raise ValueError("RESIDENT_CONTEXT_RETENTION_INVALID")
        self._max_samples = int(max_samples)
        self._retention_ms = int(retention_ms)
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._lock = threading.RLock()
        self._samples: deque[ResidentContextSample] = deque()

    def _prune_locked(self, now: int) -> None:
        cutoff = int(now) - self._retention_ms
        while self._samples and self._samples[0].sampled_at_ms < cutoff:
            self._samples.popleft()
        while len(self._samples) > self._max_samples:
            self._samples.popleft()

    def append(self, sample: ResidentContextSample) -> ResidentContextSample:
        with self._lock:
            self._prune_locked(int(sample.sampled_at_ms))
            if self._samples and self._samples[-1].signature == sample.signature:
                return self._samples[-1]
            self._samples.append(sample)
            self._prune_locked(int(sample.sampled_at_ms))
            return sample

    def latest(self) -> ResidentContextSample | None:
        with self._lock:
            self._prune_locked(int(self._now_ms()))
            return self._samples[-1] if self._samples else None

    def recent(self, *, limit: int = 30, since_ms: int = 0) -> tuple[ResidentContextSample, ...]:
        safe_limit = max(1, min(self._max_samples, int(limit)))
        with self._lock:
            self._prune_locked(int(self._now_ms()))
            items = [item for item in self._samples if item.sampled_at_ms >= int(since_ms or 0)]
            return tuple(items[-safe_limit:])

    def summary(self) -> dict[str, Any]:
        with self._lock:
            self._prune_locked(int(self._now_ms()))
            latest = self._samples[-1] if self._samples else None
            return {
                "schema": RESIDENT_CONTEXT_RING_SCHEMA,
                "contract": RESIDENT_CONTEXT_RING_CONTRACT,
                "sample_count": len(self._samples),
                "max_samples": self._max_samples,
                "retention_ms": self._retention_ms,
                "latest_sample_id": latest.sample_id if latest else "",
                "latest_sampled_at_ms": latest.sampled_at_ms if latest else 0,
                "raw_pixel_payload_persisted": False,
                "live_capture_state_persisted": False,
                "framelease_persisted": False,
                "runtime_plan_persisted": False,
                "runner_persisted": False,
                "input_ownership_persisted": False,
                "hidden_queue": False,
            }


class ResidentContextService:
    """Build a bounded recent context ring from already-existing Resident facts.

    The sampler never captures independently. It reads the host's existing
    ResidentEnvironmentContext snapshot and therefore cannot create a second
    capture producer. Explicit refresh requests call the same host-owned
    ``observe_environment_once`` API used by R2.
    """

    def __init__(
        self,
        host: Any,
        inbox: Any,
        *,
        now_ms: NowMs | None = None,
        sample_interval_ms: int = DEFAULT_CONTEXT_SAMPLE_INTERVAL_MS,
        max_samples: int = DEFAULT_CONTEXT_MAX_SAMPLES,
        retention_ms: int = DEFAULT_CONTEXT_RETENTION_MS,
        consultation_health: ConsultationHealth | None = None,
    ) -> None:
        self._host = host
        self._inbox = inbox
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._sample_interval_ms = max(MIN_CONTEXT_SAMPLE_INTERVAL_MS, int(sample_interval_ms))
        self._ring = ResidentContextRing(max_samples=max_samples, retention_ms=retention_ms, now_ms=self._now_ms)
        self._lock = threading.RLock()
        self._attention: ResidentAttentionSession | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._consultation_health = consultation_health

    @property
    def ring(self) -> ResidentContextRing:
        return self._ring

    def set_consultation_health_provider(self, provider: ConsultationHealth | None) -> None:
        """Attach a read-only consultation health projection after service construction."""
        with self._lock:
            self._consultation_health = provider

    def _consultation_health_snapshot(self) -> dict[str, Any]:
        provider = self._consultation_health
        if provider is None:
            return {}
        try:
            value = provider()
            return dict(value) if isinstance(value, Mapping) else {}
        except Exception:
            return {}

    def _active_attention_locked(self, now: int) -> ResidentAttentionSession | None:
        session = self._attention
        if session is None:
            return None
        if session.active and int(now) >= session.expires_at_ms:
            session = ResidentAttentionSession(
                session_id=session.session_id,
                reason=session.reason,
                focus=session.focus,
                started_at_ms=session.started_at_ms,
                expires_at_ms=session.expires_at_ms,
                active=False,
                ended_at_ms=int(now),
                end_reason="attention_timeout",
            )
            self._attention = session
        return session if session.active else None

    def attention_snapshot(self) -> dict[str, Any]:
        now = int(self._now_ms())
        with self._lock:
            session = self._active_attention_locked(now)
            return session.to_dict() if session is not None else {}

    def begin_attention(self, *, reason: str, focus: str = "", duration_ms: int = DEFAULT_ATTENTION_DURATION_MS) -> ResidentAttentionSession:
        reason_text = str(reason or "").strip()
        if not reason_text:
            raise ValueError("RESIDENT_ATTENTION_REASON_REQUIRED")
        duration = max(1000, min(MAX_ATTENTION_DURATION_MS, int(duration_ms)))
        now = int(self._now_ms())
        session = ResidentAttentionSession(
            session_id=f"resident.attention.{uuid.uuid4().hex}",
            reason=reason_text,
            focus=str(focus or "").strip(),
            started_at_ms=now,
            expires_at_ms=now + duration,
        )
        with self._lock:
            self._attention = session
        self.sample(refresh_observation=True)
        return session

    def end_attention(self, *, reason: str = "attention_complete") -> ResidentAttentionSession | None:
        now = int(self._now_ms())
        with self._lock:
            current = self._attention
            if current is None:
                return None
            ended = ResidentAttentionSession(
                session_id=current.session_id,
                reason=current.reason,
                focus=current.focus,
                started_at_ms=current.started_at_ms,
                expires_at_ms=current.expires_at_ms,
                active=False,
                ended_at_ms=now,
                end_reason=str(reason or "attention_complete"),
            )
            self._attention = ended
            return ended

    def _projection(self) -> dict[str, Any]:
        host_health = self._host.health().to_dict()
        inbox_health = self._inbox.health().to_dict()
        active_run_id = str(host_health.get("active_run_id", "") or "")
        active_run: Mapping[str, Any] = {}
        if active_run_id:
            snapshot = self._host.snapshot(active_run_id)
            if snapshot is not None:
                if hasattr(snapshot, "to_dict"):
                    candidate = snapshot.to_dict()
                elif isinstance(snapshot, Mapping):
                    candidate = dict(snapshot)
                else:
                    candidate = {}
                if isinstance(candidate, Mapping):
                    active_run = candidate
        recent = [item.to_dict() for item in self._inbox.recent()]
        return project_resident_state(
            host_health=host_health,
            inbox_health=inbox_health,
            recent_submissions=recent,
            active_run=active_run,
            consultation_health=self._consultation_health_snapshot(),
            now_ms=int(self._now_ms()),
        ).to_dict()

    @observe_background_work('resident_context_ring.ResidentContextService.sample', counter='')
    def sample(self, *, refresh_observation: bool = False) -> ResidentContextSample:
        refresh_result: Mapping[str, Any] = {}
        if refresh_observation:
            result = self._host.observe_environment_once()
            if hasattr(result, "to_dict"):
                refresh_result = result.to_dict()
            elif isinstance(result, Mapping):
                refresh_result = dict(result)

        environment_obj = self._host.environment_snapshot()
        environment = environment_obj.to_dict() if hasattr(environment_obj, "to_dict") else _mapping(environment_obj)
        projection = self._projection()
        observation = _mapping(environment.get("last_observation"))
        attention = self.attention_snapshot()
        now = int(self._now_ms())
        signature_payload = {
            "projection_revision": str(projection.get("revision_signature", "") or ""),
            "observation_generation": int(environment.get("observation_generation", 0) or 0),
            "observation_count": int(environment.get("observation_count", 0) or 0),
            "observation_frame_id": str(observation.get("frame_id", "") or ""),
            "attention_session_id": str(attention.get("session_id", "") or ""),
            "attention_active": bool(attention.get("active", False)),
        }
        sample = ResidentContextSample(
            sample_id=f"resident.context.{uuid.uuid4().hex}",
            sampled_at_ms=now,
            projection=_json_detached(projection),
            environment=_json_detached(environment),
            observation=_json_detached(observation),
            attention_session=_json_detached(attention),
            signature=_stable_signature(signature_payload),
        )
        stored = self._ring.append(sample)
        if refresh_result:
            # Preserve the refresh receipt only in the returned detached copy;
            # the bounded ring remains based on canonical environment facts.
            payload = stored.to_dict()
            payload["refresh_observation"] = _json_detached(refresh_result)
            return ResidentContextSample(
                sample_id=payload["sample_id"],
                sampled_at_ms=payload["sampled_at_ms"],
                projection=payload["projection"],
                environment=payload["environment"],
                observation=payload["observation"],
                attention_session=payload["attention_session"],
                signature=payload["signature"],
            )
        return stored

    def current(self, *, refresh_observation: bool = False) -> dict[str, Any]:
        sample = self.sample(refresh_observation=refresh_observation)
        return {
            "schema": RESIDENT_CONTEXT_RING_SCHEMA,
            "contract": RESIDENT_CONTEXT_RING_CONTRACT,
            "sample": sample.to_dict(),
            "ring": self._ring.summary(),
            "attention": self.attention_snapshot(),
            "second_capture_producer": False,
            "raw_pixel_payload_persisted": False,
            "execution_authority": False,
        }

    def recent(self, *, limit: int = 30, since_ms: int = 0) -> dict[str, Any]:
        return {
            "schema": RESIDENT_CONTEXT_RING_SCHEMA,
            "contract": RESIDENT_CONTEXT_RING_CONTRACT,
            "samples": [item.to_dict() for item in self._ring.recent(limit=limit, since_ms=since_ms)],
            "ring": self._ring.summary(),
            "attention": self.attention_snapshot(),
            "second_capture_producer": False,
            "raw_pixel_payload_persisted": False,
            "execution_authority": False,
        }

    def _loop(self) -> None:
        while not self._stop.wait(self._sample_interval_ms / 1000.0):
            try:
                self.sample(refresh_observation=False)
            except Exception:
                # Context history is observational only and cannot become a
                # failure authority over the Resident product process.
                continue

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="koyori-resident-context-ring", daemon=True)
            self._thread.start()
        try:
            self.sample(refresh_observation=False)
        except Exception:
            pass

    def close(self, *, timeout_s: float = 2.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(0.0, float(timeout_s)))
        self._thread = None
        self.end_attention(reason="resident_context_service_closed")

    def health(self) -> dict[str, Any]:
        thread = self._thread
        return {
            "schema": RESIDENT_CONTEXT_RING_SCHEMA,
            "contract": RESIDENT_CONTEXT_RING_CONTRACT,
            "ring": self._ring.summary(),
            "attention": self.attention_snapshot(),
            "sampler_thread_alive": bool(thread is not None and thread.is_alive()),
            "sample_interval_ms": self._sample_interval_ms,
            "second_capture_producer": False,
            "raw_pixel_payload_persisted": False,
            "live_capture_state_persisted": False,
            "framelease_persisted": False,
            "runtime_plan_persisted": False,
            "runner_persisted": False,
            "input_ownership_persisted": False,
            "direct_input_authority": False,
            "shell_authority": False,
        }


__all__ = [
    "RESIDENT_CONTEXT_RING_SCHEMA",
    "RESIDENT_CONTEXT_RING_CONTRACT",
    "RESIDENT_CONTEXT_SAMPLE_SCHEMA",
    "RESIDENT_ATTENTION_SESSION_SCHEMA",
    "DEFAULT_CONTEXT_RETENTION_MS",
    "DEFAULT_CONTEXT_MAX_SAMPLES",
    "DEFAULT_CONTEXT_SAMPLE_INTERVAL_MS",
    "ResidentAttentionSession",
    "ResidentContextSample",
    "ResidentContextRing",
    "ResidentContextService",
]
