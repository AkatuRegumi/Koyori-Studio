from __future__ import annotations

"""LS1 manual/ambient learning-session mode and provenance foundation.

This module owns *learning eligibility and provenance only*.  It does not own a
Capture producer, human-input hook, RuntimePlan, Runner, controller, or input
dispatch path.

Two product learning origins are represented explicitly:

``manual_supervised``
    A human explicitly arms a focused learning session around one exact target
    window identity.  Evidence is eligible only while that target is the actual
    foreground window.  Alt+Tab therefore pauses evidence admission and returning
    to the exact target resumes it.  Titles are never used for identity matching.

``autonomous_ambient``
    Koyori may consider background/idle learning only after a configured period of
    human inactivity and only while the *actual* foreground application belongs to
    an explicit allowlist and no deny rule matches.  The module does not launch an
    application and does not begin Capture by itself.

The resulting provenance is suitable for binding to downstream Episode evidence.
It also preserves whether a session is product learning or test/benchmark/synthetic
material so later semantic-review eligibility can be decided without guessing.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import ntpath
import os
import threading
import time
from typing import Any, Callable, Mapping, Sequence


LEARNING_SESSION_SCHEMA = "learning_session_provenance_v0_1"
LEARNING_SESSION_CONTRACT = (
    "host_owned_manual_supervised_or_autonomous_ambient_learning_session_mode_and_provenance_"
    "manual_exact_target_foreground_gate_alt_tab_pause_resume_no_title_matching_ambient_user_idle_"
    "plus_explicit_application_scope_gate_validation_and_test_provenance_preserved_no_capture_input_"
    "runtimeplan_runner_controller_or_semantic_truth_authority_v0_1"
)
LEARNING_ELIGIBILITY_SCHEMA = "learning_session_eligibility_decision_v0_1"
LEARNING_POLICY_SCHEMA = "learning_session_policy_v0_1"

LEARNING_MODE_MANUAL_SUPERVISED = "manual_supervised"
LEARNING_MODE_AUTONOMOUS_AMBIENT = "autonomous_ambient"
LEARNING_MODES = {
    LEARNING_MODE_MANUAL_SUPERVISED,
    LEARNING_MODE_AUTONOMOUS_AMBIENT,
}

LEARNING_PURPOSE_PRODUCT = "product_learning"
LEARNING_PURPOSE_VALIDATION = "validation_harness"
LEARNING_PURPOSE_BENCHMARK = "benchmark"
LEARNING_PURPOSE_SYNTHETIC = "synthetic_fixture"
LEARNING_PURPOSE_REPLAY = "replay_analysis"
LEARNING_PURPOSES = {
    LEARNING_PURPOSE_PRODUCT,
    LEARNING_PURPOSE_VALIDATION,
    LEARNING_PURPOSE_BENCHMARK,
    LEARNING_PURPOSE_SYNTHETIC,
    LEARNING_PURPOSE_REPLAY,
}

LEARNING_STATE_STOPPED = "STOPPED"
LEARNING_STATE_ARMED_PAUSED = "ARMED_PAUSED"
LEARNING_STATE_ACTIVE = "ACTIVE"
LEARNING_STATES = {
    LEARNING_STATE_STOPPED,
    LEARNING_STATE_ARMED_PAUSED,
    LEARNING_STATE_ACTIVE,
}

MANUAL_REASON_TARGET_FOREGROUND = "MANUAL_TARGET_FOREGROUND"
MANUAL_REASON_TARGET_NOT_FOREGROUND = "MANUAL_TARGET_NOT_FOREGROUND"
MANUAL_REASON_FOREGROUND_UNAVAILABLE = "MANUAL_FOREGROUND_UNAVAILABLE"
AMBIENT_REASON_IDLE_AND_SCOPE_ALLOWED = "AMBIENT_IDLE_AND_SCOPE_ALLOWED"
AMBIENT_REASON_IDLE_THRESHOLD_NOT_MET = "AMBIENT_IDLE_THRESHOLD_NOT_MET"
AMBIENT_REASON_FOREGROUND_APPLICATION_NOT_ALLOWED = "AMBIENT_FOREGROUND_APPLICATION_NOT_ALLOWED"
AMBIENT_REASON_FOREGROUND_APPLICATION_EXCLUDED = "AMBIENT_FOREGROUND_APPLICATION_EXCLUDED"
AMBIENT_REASON_SCOPE_TAG_EXCLUDED = "AMBIENT_SCOPE_TAG_EXCLUDED"
AMBIENT_REASON_IDLE_UNAVAILABLE = "AMBIENT_IDLE_UNAVAILABLE"
LEARNING_REASON_NOT_ARMED = "LEARNING_SESSION_NOT_ARMED"

DEFAULT_AMBIENT_IDLE_THRESHOLD_MS = 10 * 60 * 1000
MIN_AMBIENT_IDLE_THRESHOLD_MS = 60 * 1000
MAX_AMBIENT_IDLE_THRESHOLD_MS = 24 * 60 * 60 * 1000
MAX_APPLICATION_SCOPE_ITEMS = 256
MAX_SCOPE_TAGS = 128
MAX_DEMONSTRATION_INTENT_LENGTH = 1000
MAX_TRANSITION_TRACE = 256

ForegroundProvider = Callable[[], Mapping[str, Any]]
IdleProbe = Callable[[], int | None]
NowMs = Callable[[], int]


class LearningSessionError(RuntimeError):
    pass


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256(payload: Any) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _bounded_text(value: Any, *, field: str, maximum: int, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise LearningSessionError(f"LS1_TEXT_REQUIRED:{field}")
    text = value.strip()
    if not allow_empty and not text:
        raise LearningSessionError(f"LS1_TEXT_EMPTY:{field}")
    if len(text) > maximum or any(ord(ch) < 32 and ch not in "\t" for ch in text):
        raise LearningSessionError(f"LS1_TEXT_INVALID:{field}")
    return text


def _normalize_executable(value: Any) -> str:
    text = str(value or "").strip().replace("/", "\\")
    return text.casefold()


def _application_scope_matches(values: Sequence[str], executable: Any) -> bool:
    """Match either an exact executable path or an explicitly supplied basename.

    WindowService reports a full process image path on Windows while the product
    UI intentionally allows users to type a simple executable name such as
    ``game.exe``.  A path-shaped rule remains exact; a basename rule matches only
    the actual basename.  No wildcard, substring, title, or process-family matching
    is introduced.
    """

    actual = _normalize_executable(executable)
    if not actual:
        return False
    actual_name = ntpath.basename(actual)
    for raw in values:
        rule = _normalize_executable(raw)
        if not rule:
            continue
        path_shaped = "\\" in rule or ":" in rule
        if (actual == rule) if path_shaped else (actual_name == rule):
            return True
    return False


def _normalize_app_scope(values: Sequence[Any], *, field: str) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or len(values) > MAX_APPLICATION_SCOPE_ITEMS:
        raise LearningSessionError(f"LS1_APPLICATION_SCOPE_INVALID:{field}")
    normalized: list[str] = []
    for item in values:
        text = _normalize_executable(item)
        if not text:
            raise LearningSessionError(f"LS1_APPLICATION_SCOPE_INVALID:{field}")
        normalized.append(text)
    return tuple(dict.fromkeys(normalized))


def _normalize_tags(values: Sequence[Any]) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or len(values) > MAX_SCOPE_TAGS:
        raise LearningSessionError("LS1_SCOPE_TAGS_INVALID")
    result: list[str] = []
    for item in values:
        text = str(item or "").strip().casefold()
        if not text or len(text) > 128:
            raise LearningSessionError("LS1_SCOPE_TAGS_INVALID")
        result.append(text)
    return tuple(dict.fromkeys(result))


def windows_user_idle_ms() -> int | None:
    """Return Windows human-input idle time without installing input hooks.

    ``GetLastInputInfo`` is a read-only OS fact.  On non-Windows systems this
    helper returns ``None`` rather than pretending idle evidence exists.
    """

    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
    user32.GetLastInputInfo.restype = wintypes.BOOL
    kernel32.GetTickCount.restype = wintypes.DWORD

    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return None
    now = int(kernel32.GetTickCount())
    return int((now - int(info.dwTime)) & 0xFFFFFFFF)


@dataclass(frozen=True, slots=True)
class LearningTargetIdentity:
    hwnd: int
    process_id: int = 0
    process_executable: str = ""
    window_binding_ref: str = ""

    def __post_init__(self) -> None:
        if int(self.hwnd) <= 0:
            raise LearningSessionError("LS1_MANUAL_TARGET_HWND_REQUIRED")
        if int(self.process_id) < 0:
            raise LearningSessionError("LS1_MANUAL_TARGET_PROCESS_ID_INVALID")
        if len(str(self.process_executable or "")) > 2048:
            raise LearningSessionError("LS1_MANUAL_TARGET_EXECUTABLE_INVALID")
        if len(str(self.window_binding_ref or "")) > 512:
            raise LearningSessionError("LS1_MANUAL_TARGET_BINDING_REF_INVALID")

    def to_dict(self) -> dict[str, Any]:
        return {
            "hwnd": int(self.hwnd),
            "process_id": int(self.process_id),
            "process_executable": str(self.process_executable or ""),
            "process_executable_normalized": _normalize_executable(self.process_executable),
            "window_binding_ref": str(self.window_binding_ref or ""),
            "title_matching_used": False,
            "automatic_rebind": False,
            "transient_window_identity": True,
        }


@dataclass(frozen=True, slots=True)
class LearningSessionPolicy:
    policy_id: str
    mode: str
    purpose: str = LEARNING_PURPOSE_PRODUCT
    require_target_foreground: bool = True
    pause_on_focus_loss: bool = True
    resume_on_target_foreground: bool = True
    ambient_idle_threshold_ms: int = DEFAULT_AMBIENT_IDLE_THRESHOLD_MS
    allowed_process_executables: tuple[str, ...] = ()
    excluded_process_executables: tuple[str, ...] = ()
    excluded_scope_tags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not str(self.policy_id or "").strip() or len(str(self.policy_id)) > 256:
            raise LearningSessionError("LS1_POLICY_ID_INVALID")
        if self.mode not in LEARNING_MODES:
            raise LearningSessionError("LS1_MODE_UNSUPPORTED")
        if self.purpose not in LEARNING_PURPOSES:
            raise LearningSessionError("LS1_PURPOSE_UNSUPPORTED")
        if self.mode == LEARNING_MODE_MANUAL_SUPERVISED:
            if not self.require_target_foreground:
                raise LearningSessionError("LS1_MANUAL_FOREGROUND_GATE_REQUIRED")
            if not self.pause_on_focus_loss or not self.resume_on_target_foreground:
                raise LearningSessionError("LS1_MANUAL_PAUSE_RESUME_REQUIRED")
        if self.mode == LEARNING_MODE_AUTONOMOUS_AMBIENT:
            idle = int(self.ambient_idle_threshold_ms)
            if idle < MIN_AMBIENT_IDLE_THRESHOLD_MS or idle > MAX_AMBIENT_IDLE_THRESHOLD_MS:
                raise LearningSessionError("LS1_AMBIENT_IDLE_THRESHOLD_OUT_OF_RANGE")
            if not self.allowed_process_executables:
                raise LearningSessionError("LS1_AMBIENT_ALLOWLIST_REQUIRED")

    @classmethod
    def manual(
        cls,
        *,
        policy_id: str = "learning.manual.default",
        purpose: str = LEARNING_PURPOSE_PRODUCT,
    ) -> "LearningSessionPolicy":
        return cls(
            policy_id=str(policy_id),
            mode=LEARNING_MODE_MANUAL_SUPERVISED,
            purpose=str(purpose),
            require_target_foreground=True,
            pause_on_focus_loss=True,
            resume_on_target_foreground=True,
        )

    @classmethod
    def ambient(
        cls,
        *,
        policy_id: str = "learning.ambient.default",
        purpose: str = LEARNING_PURPOSE_PRODUCT,
        idle_threshold_ms: int = DEFAULT_AMBIENT_IDLE_THRESHOLD_MS,
        allowed_process_executables: Sequence[str],
        excluded_process_executables: Sequence[str] = (),
        excluded_scope_tags: Sequence[str] = (),
    ) -> "LearningSessionPolicy":
        return cls(
            policy_id=str(policy_id),
            mode=LEARNING_MODE_AUTONOMOUS_AMBIENT,
            purpose=str(purpose),
            require_target_foreground=False,
            pause_on_focus_loss=False,
            resume_on_target_foreground=False,
            ambient_idle_threshold_ms=int(idle_threshold_ms),
            allowed_process_executables=_normalize_app_scope(
                tuple(allowed_process_executables), field="allowed_process_executables"
            ),
            excluded_process_executables=_normalize_app_scope(
                tuple(excluded_process_executables), field="excluded_process_executables"
            ),
            excluded_scope_tags=_normalize_tags(tuple(excluded_scope_tags)),
        )

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "schema": LEARNING_POLICY_SCHEMA,
            "contract": LEARNING_SESSION_CONTRACT,
            "policy_id": str(self.policy_id),
            "mode": str(self.mode),
            "purpose": str(self.purpose),
            "require_target_foreground": bool(self.require_target_foreground),
            "pause_on_focus_loss": bool(self.pause_on_focus_loss),
            "resume_on_target_foreground": bool(self.resume_on_target_foreground),
            "ambient_idle_threshold_ms": int(self.ambient_idle_threshold_ms),
            "allowed_process_executables": list(self.allowed_process_executables),
            "excluded_process_executables": list(self.excluded_process_executables),
            "excluded_scope_tags": list(self.excluded_scope_tags),
            "automatic_application_launch": False,
            "automatic_input_dispatch": False,
            "semantic_truth_authority": False,
        }
        payload["policy_hash"] = _sha256(payload)
        return payload


@dataclass(frozen=True, slots=True)
class LearningEligibilityDecision:
    mode: str
    state: str
    evidence_acceptance_allowed: bool
    reason: str
    evaluated_at_ms: int
    foreground_hwnd: int
    foreground_process_id: int
    foreground_process_executable: str
    user_idle_ms: int | None
    target_foreground_match: bool
    application_scope_allowed: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": LEARNING_ELIGIBILITY_SCHEMA,
            "contract": LEARNING_SESSION_CONTRACT,
            "mode": self.mode,
            "state": self.state,
            "evidence_acceptance_allowed": bool(self.evidence_acceptance_allowed),
            "reason": self.reason,
            "evaluated_at_ms": int(self.evaluated_at_ms),
            "foreground_hwnd": int(self.foreground_hwnd),
            "foreground_process_id": int(self.foreground_process_id),
            "foreground_process_executable": str(self.foreground_process_executable),
            "user_idle_ms": None if self.user_idle_ms is None else int(self.user_idle_ms),
            "target_foreground_match": bool(self.target_foreground_match),
            "application_scope_allowed": bool(self.application_scope_allowed),
            "learning_evidence_gate_only": True,
            "capture_authority": False,
            "input_observation_authority": False,
            "input_dispatch_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "semantic_truth_authority": False,
        }


class LearningSessionService:
    """Stateful learning-mode gate reusing host-owned foreground/idle facts.

    The service never starts Capture or an input hook.  Callers that already own
    an observation/evidence path may consult ``current_eligibility`` before
    admitting evidence.  This keeps manual focus switching and ambient idle scope
    rules centralized without creating a parallel runtime.
    """

    def __init__(
        self,
        *,
        foreground_provider: ForegroundProvider | None = None,
        idle_probe: IdleProbe | None = None,
        now_ms: NowMs | None = None,
    ) -> None:
        self._foreground_provider = foreground_provider
        self._idle_probe = idle_probe or windows_user_idle_ms
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._lock = threading.RLock()
        self._armed = False
        self._session_id = ""
        self._policy: LearningSessionPolicy | None = None
        self._target: LearningTargetIdentity | None = None
        self._demonstration_intent = ""
        self._started_at_ms = 0
        self._last_decision: dict[str, Any] = {}
        self._transition_trace: list[dict[str, Any]] = []
        self._last_state = LEARNING_STATE_STOPPED
        self._orchestration_wakers: set[Callable[[], None]] = set()

    def _subscribe_orchestration_wake(self, wake: Callable[[], None]) -> Callable[[], None]:
        """Process-local notification only; eligibility remains owned by LS1."""
        with self._lock:
            self._orchestration_wakers.add(wake)

        def unsubscribe() -> None:
            with self._lock:
                self._orchestration_wakers.discard(wake)
        return unsubscribe

    def _notify_orchestration_wake(self) -> None:
        with self._lock:
            wakers = tuple(self._orchestration_wakers)
        for wake in wakers:
            try:
                wake()
            except Exception:
                pass  # A diagnostic/coordinator listener has no LS1 authority.

    def _orchestration_armed(self) -> bool:
        with self._lock:
            return bool(self._armed)

    def begin_manual(
        self,
        *,
        session_id: str,
        target: LearningTargetIdentity,
        demonstration_intent: str = "",
        purpose: str = LEARNING_PURPOSE_PRODUCT,
        policy_id: str = "learning.manual.default",
    ) -> dict[str, Any]:
        policy = LearningSessionPolicy.manual(policy_id=policy_id, purpose=purpose)
        intent = _bounded_text(
            str(demonstration_intent or ""),
            field="demonstration_intent",
            maximum=MAX_DEMONSTRATION_INTENT_LENGTH,
            allow_empty=True,
        )
        return self._arm(
            session_id=session_id,
            policy=policy,
            target=target,
            demonstration_intent=intent,
        )

    def begin_ambient(
        self,
        *,
        session_id: str,
        allowed_process_executables: Sequence[str],
        idle_threshold_ms: int = DEFAULT_AMBIENT_IDLE_THRESHOLD_MS,
        excluded_process_executables: Sequence[str] = (),
        excluded_scope_tags: Sequence[str] = (),
        purpose: str = LEARNING_PURPOSE_PRODUCT,
        policy_id: str = "learning.ambient.default",
    ) -> dict[str, Any]:
        policy = LearningSessionPolicy.ambient(
            policy_id=policy_id,
            purpose=purpose,
            idle_threshold_ms=idle_threshold_ms,
            allowed_process_executables=allowed_process_executables,
            excluded_process_executables=excluded_process_executables,
            excluded_scope_tags=excluded_scope_tags,
        )
        return self._arm(
            session_id=session_id,
            policy=policy,
            target=None,
            demonstration_intent="",
        )

    def _arm(
        self,
        *,
        session_id: str,
        policy: LearningSessionPolicy,
        target: LearningTargetIdentity | None,
        demonstration_intent: str,
    ) -> dict[str, Any]:
        sid = _bounded_text(str(session_id or ""), field="session_id", maximum=256)
        with self._lock:
            if self._armed:
                raise LearningSessionError("LS1_SESSION_ALREADY_ARMED")
            self._armed = True
            self._session_id = sid
            self._policy = policy
            self._target = target
            self._demonstration_intent = demonstration_intent
            self._started_at_ms = int(self._now_ms())
            self._last_decision = {}
            self._transition_trace = []
            self._last_state = LEARNING_STATE_ARMED_PAUSED
        try:
            self.current_eligibility(refresh=True)
            return self.status(refresh=False)
        finally:
            self._notify_orchestration_wake()

    def _foreground_snapshot(self) -> dict[str, Any]:
        provider = self._foreground_provider
        if provider is None:
            return {}
        try:
            payload = provider()
        except Exception:
            return {}
        return dict(payload) if isinstance(payload, Mapping) else {}

    @staticmethod
    def _current_foreground(payload: Mapping[str, Any]) -> dict[str, Any]:
        current = payload.get("current") if isinstance(payload, Mapping) else None
        if isinstance(current, Mapping):
            return dict(current)
        # Tests and lightweight hosts may provide the raw current window directly.
        if any(key in payload for key in ("hwnd", "process_id", "process_executable")):
            return dict(payload)
        return {}

    @staticmethod
    def _manual_target_matches(target: LearningTargetIdentity, current: Mapping[str, Any]) -> bool:
        if int(current.get("hwnd", 0) or 0) != int(target.hwnd):
            return False
        if int(target.process_id) > 0 and int(current.get("process_id", 0) or 0) != int(target.process_id):
            return False
        target_exe = _normalize_executable(target.process_executable)
        if target_exe and _normalize_executable(current.get("process_executable")) != target_exe:
            return False
        return True

    def _evaluate(self) -> LearningEligibilityDecision:
        now = int(self._now_ms())
        with self._lock:
            armed = bool(self._armed)
            policy = self._policy
            target = self._target
        if not armed or policy is None:
            return LearningEligibilityDecision(
                mode="",
                state=LEARNING_STATE_STOPPED,
                evidence_acceptance_allowed=False,
                reason=LEARNING_REASON_NOT_ARMED,
                evaluated_at_ms=now,
                foreground_hwnd=0,
                foreground_process_id=0,
                foreground_process_executable="",
                user_idle_ms=None,
                target_foreground_match=False,
                application_scope_allowed=False,
            )

        foreground_snapshot = self._foreground_snapshot()
        current = self._current_foreground(foreground_snapshot)
        hwnd = int(current.get("hwnd", 0) or 0)
        pid = int(current.get("process_id", 0) or 0)
        exe = str(current.get("process_executable", "") or "")

        if policy.mode == LEARNING_MODE_MANUAL_SUPERVISED:
            if not current:
                allowed = False
                reason = MANUAL_REASON_FOREGROUND_UNAVAILABLE
                matched = False
            else:
                if target is None:
                    raise LearningSessionError("LS1_MANUAL_TARGET_MISSING")
                matched = self._manual_target_matches(target, current)
                allowed = bool(matched)
                reason = MANUAL_REASON_TARGET_FOREGROUND if matched else MANUAL_REASON_TARGET_NOT_FOREGROUND
            return LearningEligibilityDecision(
                mode=policy.mode,
                state=LEARNING_STATE_ACTIVE if allowed else LEARNING_STATE_ARMED_PAUSED,
                evidence_acceptance_allowed=allowed,
                reason=reason,
                evaluated_at_ms=now,
                foreground_hwnd=hwnd,
                foreground_process_id=pid,
                foreground_process_executable=exe,
                user_idle_ms=None,
                target_foreground_match=matched,
                application_scope_allowed=allowed,
            )

        idle = self._idle_probe()
        normalized_exe = _normalize_executable(exe)
        tags = _normalize_tags(tuple(current.get("scope_tags", []) or ())) if current.get("scope_tags") is not None else ()
        allowed_scope = _application_scope_matches(policy.allowed_process_executables, normalized_exe)
        if _application_scope_matches(policy.excluded_process_executables, normalized_exe):
            allowed = False
            reason = AMBIENT_REASON_FOREGROUND_APPLICATION_EXCLUDED
        elif set(tags) & set(policy.excluded_scope_tags):
            allowed = False
            reason = AMBIENT_REASON_SCOPE_TAG_EXCLUDED
        elif not allowed_scope:
            allowed = False
            reason = AMBIENT_REASON_FOREGROUND_APPLICATION_NOT_ALLOWED
        elif idle is None:
            allowed = False
            reason = AMBIENT_REASON_IDLE_UNAVAILABLE
        elif int(idle) < int(policy.ambient_idle_threshold_ms):
            allowed = False
            reason = AMBIENT_REASON_IDLE_THRESHOLD_NOT_MET
        else:
            allowed = True
            reason = AMBIENT_REASON_IDLE_AND_SCOPE_ALLOWED
        return LearningEligibilityDecision(
            mode=policy.mode,
            state=LEARNING_STATE_ACTIVE if allowed else LEARNING_STATE_ARMED_PAUSED,
            evidence_acceptance_allowed=allowed,
            reason=reason,
            evaluated_at_ms=now,
            foreground_hwnd=hwnd,
            foreground_process_id=pid,
            foreground_process_executable=exe,
            user_idle_ms=None if idle is None else int(idle),
            target_foreground_match=False,
            application_scope_allowed=bool(allowed_scope),
        )

    def current_eligibility(self, *, refresh: bool = True) -> dict[str, Any]:
        if not refresh:
            with self._lock:
                if self._last_decision:
                    return deepcopy(self._last_decision)
        decision = self._evaluate().to_dict()
        with self._lock:
            previous = self._last_state
            current = str(decision["state"])
            if current != previous:
                self._transition_trace.append({
                    "sequence": len(self._transition_trace),
                    "at_ms": int(decision["evaluated_at_ms"]),
                    "from_state": previous,
                    "to_state": current,
                    "reason": str(decision["reason"]),
                })
                if len(self._transition_trace) > MAX_TRANSITION_TRACE:
                    self._transition_trace = self._transition_trace[-MAX_TRANSITION_TRACE:]
                    for index, item in enumerate(self._transition_trace):
                        item["sequence"] = index
            self._last_state = current
            self._last_decision = deepcopy(decision)
        return decision

    def provenance(self) -> dict[str, Any]:
        with self._lock:
            if not self._armed or self._policy is None:
                raise LearningSessionError("LS1_SESSION_NOT_ARMED")
            policy = self._policy
            payload = {
                "schema": LEARNING_SESSION_SCHEMA,
                "contract": LEARNING_SESSION_CONTRACT,
                "session_id": self._session_id,
                "mode": policy.mode,
                "learning_origin": policy.mode,
                "purpose": policy.purpose,
                "started_at_ms": int(self._started_at_ms),
                "policy": policy.to_dict(),
                "target_window_identity": self._target.to_dict() if self._target is not None else {},
                "demonstration_intent": self._demonstration_intent,
                "human_declared_demonstration_intent": bool(self._demonstration_intent),
                "human_declared_demonstration_intent_is_semantic_truth": False,
                "semantic_review_eligible": policy.purpose == LEARNING_PURPOSE_PRODUCT,
                "validation_or_test_only": policy.purpose != LEARNING_PURPOSE_PRODUCT,
                "manual_target_title_matching": False,
                "manual_automatic_rebind": False,
                "ambient_automatic_application_launch": False,
                "ambient_automatic_input_dispatch": False,
                "capture_authority": False,
                "input_observation_authority": False,
                "input_dispatch_authority": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "controller_authority": False,
                "semantic_truth_authority": False,
                "capability_promotion_authority": False,
            }
        payload["provenance_hash"] = _sha256(payload)
        payload["correlation_ref"] = (
            f"learning-session:{payload['session_id']}:{payload['provenance_hash'][7:23]}"
        )
        return payload

    def status(self, *, refresh: bool = True) -> dict[str, Any]:
        decision = self.current_eligibility(refresh=refresh)
        with self._lock:
            policy = self._policy
            armed = bool(self._armed)
            trace = deepcopy(self._transition_trace)
            started = int(self._started_at_ms)
            session_id = self._session_id
        result = {
            "schema": LEARNING_SESSION_SCHEMA,
            "contract": LEARNING_SESSION_CONTRACT,
            "armed": armed,
            "session_id": session_id,
            "mode": str(policy.mode) if policy is not None else "",
            "purpose": str(policy.purpose) if policy is not None else "",
            "state": str(decision.get("state", LEARNING_STATE_STOPPED)),
            "started_at_ms": started,
            "eligibility": decision,
            "transition_trace": trace,
            "foreground_fact_source_reused": self._foreground_provider is not None,
            "idle_probe_readonly": True,
            "capture_authority": False,
            "input_observation_authority": False,
            "input_dispatch_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "semantic_truth_authority": False,
        }
        if armed:
            result["provenance"] = self.provenance()
        else:
            result["provenance"] = {}
        return result

    def stop(self, *, reason: str = "explicit_stop") -> dict[str, Any]:
        with self._lock:
            was_armed = bool(self._armed)
            previous = self._last_state
            self._armed = False
            self._last_state = LEARNING_STATE_STOPPED
            if was_armed:
                self._transition_trace.append({
                    "sequence": len(self._transition_trace),
                    "at_ms": int(self._now_ms()),
                    "from_state": previous,
                    "to_state": LEARNING_STATE_STOPPED,
                    "reason": str(reason or "explicit_stop"),
                })
            result = {
                "schema": LEARNING_SESSION_SCHEMA,
                "contract": LEARNING_SESSION_CONTRACT,
                "ok": True,
                "stopped": was_armed,
                "reason": str(reason or "explicit_stop"),
                "capture_stopped": False,
                "input_observer_stopped": False,
                "input_dispatched": False,
            }
            self._policy = None
            self._target = None
            self._demonstration_intent = ""
            self._session_id = ""
            self._started_at_ms = 0
            self._last_decision = {}
        self._notify_orchestration_wake()
        return result


__all__ = [
    "AMBIENT_REASON_FOREGROUND_APPLICATION_EXCLUDED",
    "AMBIENT_REASON_FOREGROUND_APPLICATION_NOT_ALLOWED",
    "AMBIENT_REASON_IDLE_AND_SCOPE_ALLOWED",
    "AMBIENT_REASON_IDLE_THRESHOLD_NOT_MET",
    "DEFAULT_AMBIENT_IDLE_THRESHOLD_MS",
    "LEARNING_MODE_AUTONOMOUS_AMBIENT",
    "LEARNING_MODE_MANUAL_SUPERVISED",
    "LEARNING_PURPOSE_BENCHMARK",
    "LEARNING_PURPOSE_PRODUCT",
    "LEARNING_PURPOSE_REPLAY",
    "LEARNING_PURPOSE_SYNTHETIC",
    "LEARNING_PURPOSE_VALIDATION",
    "LEARNING_SESSION_CONTRACT",
    "LEARNING_SESSION_SCHEMA",
    "LEARNING_STATE_ACTIVE",
    "LEARNING_STATE_ARMED_PAUSED",
    "LEARNING_STATE_STOPPED",
    "LearningEligibilityDecision",
    "LearningSessionError",
    "LearningSessionPolicy",
    "LearningSessionService",
    "LearningTargetIdentity",
    "MANUAL_REASON_TARGET_FOREGROUND",
    "MANUAL_REASON_TARGET_NOT_FOREGROUND",
    "windows_user_idle_ms",
]
