from __future__ import annotations

"""PP1 standing permission policy for bounded autonomous practice.

The profile is durable *policy*, never execution authority.  It pins an exact
product WindowTarget profile revision, an exact capability allowlist, exact
SideEffectPolicy classes, and hard session/action/failure budgets.  Admission
re-resolves the current product WindowTarget and fails closed on stale profile,
target, capability, side effect, expiry, or budget mismatch.

Nothing in this module compiles a Blueprint, builds RuntimePlan, acquires
InputOwnership, invokes Runner, sends input, or starts/resumes a practice
session.  AP1 must consume a fresh admission decision and still use the normal
Saved Blueprint -> canonical product submission -> unique Runner path.
"""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any, Callable, Iterator, Mapping, Sequence

from automation_studio.environment_goal_contract import REQUEST_SIDE_EFFECT_CLASSES
from automation_studio.product_window_target_binding import STATUS_BOUND_RESOLVED


PRACTICE_PERMISSION_PROFILE_SCHEMA = "practice_permission_profile_v0_1"
PRACTICE_PERMISSION_PROFILE_CONTRACT = (
    "versioned_revisioned_exact_window_target_exact_capability_exact_side_effect_"
    "bounded_practice_permission_no_runner_no_runtimeplan_no_input_ownership_"
    "no_session_or_execution_authority_v0_1"
)
PRACTICE_PERMISSION_STATE_SCHEMA = "practice_permission_state_v0_1"
PRACTICE_PERMISSION_STATE_CONTRACT = (
    "durable_atomic_cas_practice_permission_profiles_only_no_active_session_"
    "no_runner_no_runtimeplan_no_input_state_v0_1"
)
PRACTICE_PERMISSION_ADMISSION_SCHEMA = "practice_permission_admission_v0_1"
PRACTICE_PERMISSION_ADMISSION_CONTRACT = (
    "fresh_fail_closed_policy_check_only_exact_target_capability_side_effect_budget_"
    "must_revalidate_before_practice_no_execution_authority_v0_1"
)

PRACTICE_PERMISSION_PROFILE_NOT_FOUND = "PRACTICE_PERMISSION_PROFILE_NOT_FOUND"
PRACTICE_PERMISSION_PROFILE_INVALID = "PRACTICE_PERMISSION_PROFILE_INVALID"
PRACTICE_PERMISSION_REVISION_CONFLICT = "PRACTICE_PERMISSION_REVISION_CONFLICT"
PRACTICE_PERMISSION_STALE_REVISION = "PRACTICE_PERMISSION_STALE_REVISION"
PRACTICE_PERMISSION_STALE_HASH = "PRACTICE_PERMISSION_STALE_HASH"
PRACTICE_PERMISSION_DISABLED = "PRACTICE_PERMISSION_DISABLED"
PRACTICE_PERMISSION_EXPIRED = "PRACTICE_PERMISSION_EXPIRED"
PRACTICE_PERMISSION_TARGET_NOT_RESOLVED = "PRACTICE_PERMISSION_TARGET_NOT_RESOLVED"
PRACTICE_PERMISSION_TARGET_MISMATCH = "PRACTICE_PERMISSION_TARGET_MISMATCH"
PRACTICE_PERMISSION_TARGET_STALE = "PRACTICE_PERMISSION_TARGET_STALE"
PRACTICE_PERMISSION_CAPABILITY_NOT_ALLOWED = "PRACTICE_PERMISSION_CAPABILITY_NOT_ALLOWED"
PRACTICE_PERMISSION_SIDE_EFFECT_NOT_ALLOWED = "PRACTICE_PERMISSION_SIDE_EFFECT_NOT_ALLOWED"
PRACTICE_PERMISSION_BUDGET_EXCEEDED = "PRACTICE_PERMISSION_BUDGET_EXCEEDED"

MAX_PRACTICE_SESSION_DURATION_MS = 8 * 60 * 60 * 1000
MAX_PRACTICE_ACTIONS = 100_000
MAX_PRACTICE_FAILURES = 10_000


class PracticePermissionError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_payload(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _state_hash(payload: Mapping[str, Any]) -> str:
    canonical = {key: value for key, value in payload.items() if key != "state_hash"}
    return _sha256_payload(canonical)


def _positive_int(value: Any, *, code: str, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > maximum:
        raise PracticePermissionError(code, f"expected integer within 1..{maximum}")
    return int(value)


def _nonnegative_int(value: Any, *, code: str, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > maximum:
        raise PracticePermissionError(code, f"expected integer within 0..{maximum}")
    return int(value)


def _exact_string_tuple(value: Any, *, code: str, allow_empty: bool = False) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise PracticePermissionError(code, "expected list")
    items = tuple(dict.fromkeys(_stable_text(item) for item in value if _stable_text(item)))
    if not allow_empty and not items:
        raise PracticePermissionError(code, "at least one exact value is required")
    if any(item in {"*", "any", "ANY"} for item in items):
        raise PracticePermissionError(code, "wildcards are forbidden")
    return items


@dataclass(frozen=True)
class PracticeBudget:
    max_session_duration_ms: int
    max_actions: int
    max_failures: int

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "PracticeBudget":
        if not isinstance(raw, Mapping):
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "budget must be an object")
        data = dict(raw)
        allowed = {"max_session_duration_ms", "max_actions", "max_failures"}
        extra = set(data) - allowed
        if extra:
            raise PracticePermissionError(
                PRACTICE_PERMISSION_PROFILE_INVALID,
                f"budget has unsupported fields: {sorted(extra)}",
            )
        return cls(
            max_session_duration_ms=_positive_int(
                data.get("max_session_duration_ms"),
                code=PRACTICE_PERMISSION_PROFILE_INVALID,
                maximum=MAX_PRACTICE_SESSION_DURATION_MS,
            ),
            max_actions=_positive_int(
                data.get("max_actions"),
                code=PRACTICE_PERMISSION_PROFILE_INVALID,
                maximum=MAX_PRACTICE_ACTIONS,
            ),
            max_failures=_nonnegative_int(
                data.get("max_failures"),
                code=PRACTICE_PERMISSION_PROFILE_INVALID,
                maximum=MAX_PRACTICE_FAILURES,
            ),
        )

    def to_dict(self) -> dict[str, int]:
        return {
            "max_session_duration_ms": int(self.max_session_duration_ms),
            "max_actions": int(self.max_actions),
            "max_failures": int(self.max_failures),
        }

    def contains(self, requested: "PracticeBudget") -> bool:
        return (
            int(requested.max_session_duration_ms) <= int(self.max_session_duration_ms)
            and int(requested.max_actions) <= int(self.max_actions)
            and int(requested.max_failures) <= int(self.max_failures)
        )


@dataclass(frozen=True)
class PracticePermissionProfile:
    profile_id: str
    display_name: str
    target_profile_id: str
    target_profile_revision: int
    capability_ids: tuple[str, ...]
    allowed_side_effect_policies: tuple[str, ...]
    budget: PracticeBudget
    enabled: bool = True
    valid_until_ms: int = 0
    profile_revision: int = 1
    content_hash: str = ""
    provenance: str = "explicit_user_practice_permission"
    schema: str = PRACTICE_PERMISSION_PROFILE_SCHEMA
    contract: str = PRACTICE_PERMISSION_PROFILE_CONTRACT

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "PracticePermissionProfile":
        if not isinstance(raw, Mapping):
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "profile must be an object")
        data = raw
        schema = _stable_text(data.get("schema")) or PRACTICE_PERMISSION_PROFILE_SCHEMA
        contract = _stable_text(data.get("contract")) or PRACTICE_PERMISSION_PROFILE_CONTRACT
        if schema != PRACTICE_PERMISSION_PROFILE_SCHEMA or contract != PRACTICE_PERMISSION_PROFILE_CONTRACT:
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "profile schema/contract mismatch")
        profile_id = _stable_text(data.get("profile_id"))
        if not profile_id or profile_id in {"*", "any", "ANY"}:
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "exact profile_id is required")
        target_profile_id = _stable_text(data.get("target_profile_id"))
        if not target_profile_id or target_profile_id in {"*", "any", "ANY"}:
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "exact target_profile_id is required")
        target_profile_revision = _positive_int(
            data.get("target_profile_revision"),
            code=PRACTICE_PERMISSION_PROFILE_INVALID,
            maximum=2_147_483_647,
        )
        capability_ids = _exact_string_tuple(
            data.get("capability_ids", []), code=PRACTICE_PERMISSION_PROFILE_INVALID
        )
        side_effects = _exact_string_tuple(
            data.get("allowed_side_effect_policies", []), code=PRACTICE_PERMISSION_PROFILE_INVALID
        )
        unknown = sorted(set(side_effects) - set(REQUEST_SIDE_EFFECT_CLASSES))
        if unknown:
            raise PracticePermissionError(
                PRACTICE_PERMISSION_PROFILE_INVALID,
                f"unsupported side-effect policies: {unknown}",
            )
        budget = PracticeBudget.from_dict(data.get("budget", {}))
        enabled = data.get("enabled", True)
        if not isinstance(enabled, bool):
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "enabled must be boolean")
        valid_until_ms = data.get("valid_until_ms", 0)
        if isinstance(valid_until_ms, bool) or not isinstance(valid_until_ms, int) or valid_until_ms < 0:
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "valid_until_ms must be >= 0")
        revision = _positive_int(
            data.get("profile_revision", 1),
            code=PRACTICE_PERMISSION_PROFILE_INVALID,
            maximum=2_147_483_647,
        )
        candidate = cls(
            profile_id=profile_id,
            display_name=_stable_text(data.get("display_name")) or profile_id,
            target_profile_id=target_profile_id,
            target_profile_revision=target_profile_revision,
            capability_ids=capability_ids,
            allowed_side_effect_policies=side_effects,
            budget=budget,
            enabled=bool(enabled),
            valid_until_ms=int(valid_until_ms),
            profile_revision=revision,
            content_hash="",
            provenance=_stable_text(data.get("provenance")) or "explicit_user_practice_permission",
        )
        expected_hash = candidate.compute_content_hash()
        supplied_hash = _stable_text(data.get("content_hash"))
        if supplied_hash and supplied_hash != expected_hash:
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "content_hash mismatch")
        return cls(**{**candidate.__dict__, "content_hash": expected_hash})

    def identity_payload(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "display_name": self.display_name,
            "target_profile_id": self.target_profile_id,
            "target_profile_revision": int(self.target_profile_revision),
            "capability_ids": list(self.capability_ids),
            "allowed_side_effect_policies": list(self.allowed_side_effect_policies),
            "budget": self.budget.to_dict(),
            "enabled": bool(self.enabled),
            "valid_until_ms": int(self.valid_until_ms),
            "provenance": self.provenance,
        }

    def compute_content_hash(self) -> str:
        return _sha256_payload(self.identity_payload())

    def with_revision(self, revision: int) -> "PracticePermissionProfile":
        payload = self.to_dict()
        payload["profile_revision"] = int(revision)
        payload["content_hash"] = ""
        return PracticePermissionProfile.from_dict(payload)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            **self.identity_payload(),
            "profile_revision": int(self.profile_revision),
            "content_hash": self.content_hash or self.compute_content_hash(),
            "standing_permission_only": True,
            "execution_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "input_ownership_granted": False,
        }


class PracticePermissionRepository:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve(strict=False)
        self._lock_path = self.path.with_name(f".{self.path.name}.lock")
        self._thread_lock = threading.RLock()
        self._validated_bytes = None

    @staticmethod
    def _empty_state() -> dict[str, Any]:
        state = {
            "schema": PRACTICE_PERMISSION_STATE_SCHEMA,
            "contract": PRACTICE_PERMISSION_STATE_CONTRACT,
            "revision": 0,
            "profiles": [],
            "state_hash": "",
        }
        state["state_hash"] = _state_hash(state)
        return state

    @staticmethod
    def _validate_state(raw: Any) -> dict[str, Any]:
        if not isinstance(raw, Mapping):
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "state must be an object")
        state = dict(raw)
        if _stable_text(state.get("schema")) != PRACTICE_PERMISSION_STATE_SCHEMA:
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "state schema mismatch")
        if _stable_text(state.get("contract")) != PRACTICE_PERMISSION_STATE_CONTRACT:
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "state contract mismatch")
        revision = state.get("revision")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "state revision invalid")
        profiles = state.get("profiles")
        if not isinstance(profiles, list) or any(not isinstance(item, Mapping) for item in profiles):
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "state profiles invalid")
        seen = set()
        for item in profiles:
            key = PracticePermissionProfile.from_dict(item).profile_id
            if key in seen:
                raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "duplicate profile_id")
            seen.add(key)
        if _stable_text(state.get("state_hash")) != _state_hash(state):
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "state hash mismatch")
        return state

    @contextmanager
    def _exclusive_file_lock(self) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._lock_path, "a+b") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _load_unlocked(self) -> dict[str, Any]:
        if not self.path.exists():
            return self._empty_state()
        try:
            data = self.path.read_bytes()
            raw = json.loads(data.decode("utf-8"))
        except Exception as exc:
            raise PracticePermissionError(
                PRACTICE_PERMISSION_PROFILE_INVALID,
                f"state read failed:{type(exc).__name__}:{exc}",
            ) from exc
        # Re-read under the writer lock at every gate. Reuse validation only
        # for identical bytes, never the caller's dict or an admission decision.
        if data != self._validated_bytes:
            self._validate_state(raw)
            self._validated_bytes = data
        return raw

    def load(self) -> dict[str, Any]:
        with self._thread_lock:
            if not self.path.exists():
                return self._empty_state()
            with self._exclusive_file_lock():
                return self._load_unlocked()

    def compare_and_swap(self, state: Mapping[str, Any], *, expected_revision: int) -> dict[str, Any]:
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "expected state revision invalid")
        target = deepcopy(dict(state))
        if int(target.get("revision", -1)) != expected_revision + 1:
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "target state revision invalid")
        target["schema"] = PRACTICE_PERMISSION_STATE_SCHEMA
        target["contract"] = PRACTICE_PERMISSION_STATE_CONTRACT
        target["state_hash"] = ""
        target["state_hash"] = _state_hash(target)
        target = self._validate_state(target)
        with self._thread_lock:
            with self._exclusive_file_lock():
                current = self._load_unlocked()
                observed = int(current["revision"])
                if observed != expected_revision:
                    raise PracticePermissionError(
                        PRACTICE_PERMISSION_REVISION_CONFLICT,
                        f"expected={expected_revision}:observed={observed}",
                    )
                self.path.parent.mkdir(parents=True, exist_ok=True)
                temp_path: Path | None = None
                text = json.dumps(target, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
                try:
                    with tempfile.NamedTemporaryFile(
                        mode="w",
                        encoding="utf-8",
                        newline="\n",
                        prefix=f".{self.path.name}.",
                        suffix=".tmp",
                        dir=self.path.parent,
                        delete=False,
                    ) as handle:
                        temp_path = Path(handle.name)
                        handle.write(text)
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.replace(temp_path, self.path)
                    temp_path = None
                    try:
                        directory_fd = os.open(self.path.parent, os.O_RDONLY)
                    except (AttributeError, OSError):
                        directory_fd = None
                    if directory_fd is not None:
                        try:
                            os.fsync(directory_fd)
                        except OSError:
                            pass
                        finally:
                            os.close(directory_fd)
                finally:
                    if temp_path is not None:
                        try:
                            temp_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                return deepcopy(target)

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": PRACTICE_PERMISSION_STATE_SCHEMA,
            "contract": PRACTICE_PERMISSION_STATE_CONTRACT,
            "path": self.path.as_posix(),
            "relocatable_with_resident_state_dir": True,
            "stores_profiles_only": True,
            "stores_active_session": False,
            "stores_runtime_window_lease": False,
            "stores_input_ownership": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
        }


@dataclass(frozen=True)
class PracticePermissionAdmissionRequest:
    profile_id: str
    expected_profile_revision: int
    capability_id: str
    side_effect_policy: str
    requested_budget: PracticeBudget
    expected_profile_content_hash: str = ""

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "PracticePermissionAdmissionRequest":
        if not isinstance(raw, Mapping):
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "admission request must be an object")
        profile_id = _stable_text(raw.get("profile_id"))
        capability_id = _stable_text(raw.get("capability_id"))
        side_effect = _stable_text(raw.get("side_effect_policy"))
        if not profile_id or not capability_id or not side_effect:
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "exact profile/capability/side-effect are required")
        if side_effect not in REQUEST_SIDE_EFFECT_CLASSES:
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "unsupported side-effect policy")
        return cls(
            profile_id=profile_id,
            expected_profile_revision=_positive_int(
                raw.get("expected_profile_revision"),
                code=PRACTICE_PERMISSION_PROFILE_INVALID,
                maximum=2_147_483_647,
            ),
            capability_id=capability_id,
            side_effect_policy=side_effect,
            requested_budget=PracticeBudget.from_dict(raw.get("requested_budget", {})),
            expected_profile_content_hash=_stable_text(raw.get("expected_profile_content_hash")),
        )


@dataclass(frozen=True)
class PracticePermissionAdmissionResult:
    admitted: bool
    reason: str
    profile_id: str
    profile_revision: int = 0
    profile_content_hash: str = ""
    target_profile_id: str = ""
    target_profile_revision: int = 0
    capability_id: str = ""
    side_effect_policy: str = ""
    requested_budget: Mapping[str, int] = field(default_factory=dict)
    permitted_budget: Mapping[str, int] = field(default_factory=dict)
    decision_hash: str = ""
    evaluated_at_ms: int = 0
    # Process-local evidence of this exact evaluation, never standing permission.
    binding_generation: int = 0
    window_generation: int = 0

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "schema": PRACTICE_PERMISSION_ADMISSION_SCHEMA,
            "contract": PRACTICE_PERMISSION_ADMISSION_CONTRACT,
            "admitted": bool(self.admitted),
            "reason": str(self.reason),
            "profile_id": str(self.profile_id),
            "profile_revision": int(self.profile_revision),
            "profile_content_hash": str(self.profile_content_hash),
            "target_profile_id": str(self.target_profile_id),
            "target_profile_revision": int(self.target_profile_revision),
            "capability_id": str(self.capability_id),
            "side_effect_policy": str(self.side_effect_policy),
            "requested_budget": dict(self.requested_budget or {}),
            "permitted_budget": dict(self.permitted_budget or {}),
            "evaluated_at_ms": int(self.evaluated_at_ms),
            "standing_permission_only": True,
            "admission_is_ephemeral": True,
            "must_revalidate_before_practice_session": True,
            "must_revalidate_fresh_target_before_each_canonical_run": True,
            "fresh_scene_state_still_required": True,
            "normal_applicability_and_admission_still_required": True,
            "saved_blueprint_required": True,
            "canonical_product_submission_required": True,
            "input_ownership_required_at_runtime": True,
            "input_ownership_granted": False,
            "execution_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "automatic_resume_authority": False,
        }
        payload["decision_hash"] = str(self.decision_hash or _sha256_payload(payload))
        return payload


class PracticePermissionService:
    """Durable profile CRUD plus fresh fail-closed policy admission."""

    def __init__(
        self,
        repository: PracticePermissionRepository,
        *,
        window_target_snapshot_provider: Callable[[], Mapping[str, Any]],
        window_target_reresolve: Callable[..., Mapping[str, Any]],
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        self._repository = repository
        self._window_target_snapshot_provider = window_target_snapshot_provider
        self._window_target_reresolve = window_target_reresolve
        self._now_ms = now_ms or (lambda: 0)
        self._lock = threading.RLock()

    @property
    def runner_authority(self) -> bool:
        return False

    @property
    def runtime_plan_authority(self) -> bool:
        return False

    @property
    def input_authority(self) -> bool:
        return False

    def _state(self) -> dict[str, Any]:
        return self._repository.load()

    def _profiles(self, state: Mapping[str, Any] | None = None) -> dict[str, PracticePermissionProfile]:
        source = self._state() if state is None else dict(state)
        result: dict[str, PracticePermissionProfile] = {}
        for item in list(source.get("profiles", []) or []):
            profile = PracticePermissionProfile.from_dict(item)
            if profile.profile_id in result:
                raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "duplicate profile_id")
            result[profile.profile_id] = profile
        return result

    def status(self) -> dict[str, Any]:
        state = self._state()
        profiles = self._profiles(state)
        return {
            "schema": "practice_permission_service_status_v0_1",
            "contract": PRACTICE_PERMISSION_PROFILE_CONTRACT,
            "available": True,
            "state_revision": int(state.get("revision", 0) or 0),
            "profile_count": len(profiles),
            "enabled_profile_count": sum(1 for item in profiles.values() if item.enabled),
            "repository": self._repository.diagnostics(),
            "standing_permission_only": True,
            "execution_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
        }

    def list_profiles(self) -> dict[str, Any]:
        state = self._state()
        profiles = self._profiles(state)
        return {
            "schema": "practice_permission_profile_list_v0_1",
            "state_revision": int(state.get("revision", 0) or 0),
            "profiles": [profiles[key].to_dict() for key in sorted(profiles)],
            "execution_authority": False,
        }

    def get_profile(self, profile_id: str) -> PracticePermissionProfile:
        key = _stable_text(profile_id)
        profile = next((PracticePermissionProfile.from_dict(item) for item in self._state()["profiles"]
                        if _stable_text(item["profile_id"]) == key), None)
        if profile is None:
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_NOT_FOUND, _stable_text(profile_id))
        return profile

    def upsert_profile(
        self,
        raw_profile: Mapping[str, Any],
        *,
        expected_profile_revision: int,
    ) -> PracticePermissionProfile:
        candidate = PracticePermissionProfile.from_dict(raw_profile)
        if isinstance(expected_profile_revision, bool) or not isinstance(expected_profile_revision, int) or expected_profile_revision < 0:
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "expected_profile_revision must be >= 0")
        with self._lock:
            state = self._state()
            profiles = self._profiles(state)
            current = profiles.get(candidate.profile_id)
            observed = 0 if current is None else int(current.profile_revision)
            if observed != int(expected_profile_revision):
                raise PracticePermissionError(
                    PRACTICE_PERMISSION_STALE_REVISION,
                    f"expected={expected_profile_revision}:observed={observed}",
                )
            if current is not None and current.content_hash == candidate.content_hash:
                return current
            committed = candidate.with_revision(observed + 1)
            profiles[committed.profile_id] = committed
            expected_state_revision = int(state.get("revision", 0) or 0)
            target = {
                "revision": expected_state_revision + 1,
                "profiles": [profiles[key].to_dict() for key in sorted(profiles)],
            }
            self._repository.compare_and_swap(target, expected_revision=expected_state_revision)
            return committed

    def set_enabled(
        self,
        profile_id: str,
        *,
        expected_profile_revision: int,
        enabled: bool,
    ) -> PracticePermissionProfile:
        if not isinstance(enabled, bool):
            raise PracticePermissionError(PRACTICE_PERMISSION_PROFILE_INVALID, "enabled must be boolean")
        current = self.get_profile(profile_id)
        payload = current.to_dict()
        payload["enabled"] = enabled
        payload["profile_revision"] = 1
        payload["content_hash"] = ""
        return self.upsert_profile(payload, expected_profile_revision=expected_profile_revision)

    def resolves_with(self, resolver) -> bool:
        return self._window_target_reresolve == resolver

    def evaluate(
        self,
        request: PracticePermissionAdmissionRequest | Mapping[str, Any],
        *,
        additional_capability_ids: tuple[str, ...] = (),
    ) -> PracticePermissionAdmissionResult:
        candidate = request if isinstance(request, PracticePermissionAdmissionRequest) else PracticePermissionAdmissionRequest.from_dict(request)
        now = int(self._now_ms())
        try:
            profile = self.get_profile(candidate.profile_id)
        except PracticePermissionError as exc:
            return self._rejected(candidate, code=exc.code, now=now)

        def reject(code: str) -> PracticePermissionAdmissionResult:
            return self._rejected(candidate, code=code, now=now, profile=profile)

        if int(candidate.expected_profile_revision) != int(profile.profile_revision):
            return reject(PRACTICE_PERMISSION_STALE_REVISION)
        if candidate.expected_profile_content_hash and candidate.expected_profile_content_hash != profile.content_hash:
            return reject(PRACTICE_PERMISSION_STALE_HASH)
        if not profile.enabled:
            return reject(PRACTICE_PERMISSION_DISABLED)
        if profile.valid_until_ms > 0 and now > int(profile.valid_until_ms):
            return reject(PRACTICE_PERMISSION_EXPIRED)
        # One gate, one fresh profile and target. Additional IDs only narrow
        # admission, never authorize a different action via this receipt.
        if not {candidate.capability_id, *additional_capability_ids}.issubset(profile.capability_ids):
            return reject(PRACTICE_PERMISSION_CAPABILITY_NOT_ALLOWED)
        if candidate.side_effect_policy not in set(profile.allowed_side_effect_policies):
            return reject(PRACTICE_PERMISSION_SIDE_EFFECT_NOT_ALLOWED)
        if not profile.budget.contains(candidate.requested_budget):
            return reject(PRACTICE_PERMISSION_BUDGET_EXCEEDED)

        # Freshly re-resolve the product-owned target.  This is still only a
        # policy check; no HWND/PID is persisted into the permission profile.
        snapshot_raw = self._window_target_reresolve(reason="practice_permission_evaluate")
        snapshot = dict(snapshot_raw or {})
        active = dict(snapshot.get("active_profile", {}) or {})
        if _stable_text(snapshot.get("status")) != STATUS_BOUND_RESOLVED:
            return reject(PRACTICE_PERMISSION_TARGET_NOT_RESOLVED)
        if _stable_text(snapshot.get("active_profile_id")) != profile.target_profile_id:
            return reject(PRACTICE_PERMISSION_TARGET_MISMATCH)
        active_revision = int(active.get("profile_revision", 0) or 0)
        if active_revision != int(profile.target_profile_revision):
            return reject(PRACTICE_PERMISSION_TARGET_STALE)

        provisional = PracticePermissionAdmissionResult(
            admitted=True,
            reason="PRACTICE_PERMISSION_ADMITTED",
            profile_id=profile.profile_id,
            profile_revision=profile.profile_revision,
            profile_content_hash=profile.content_hash,
            target_profile_id=profile.target_profile_id,
            target_profile_revision=profile.target_profile_revision,
            capability_id=candidate.capability_id,
            side_effect_policy=candidate.side_effect_policy,
            requested_budget=candidate.requested_budget.to_dict(),
            permitted_budget=profile.budget.to_dict(),
            evaluated_at_ms=now,
            binding_generation=int(snapshot.get("binding_generation", 0) or 0),
            window_generation=int(snapshot.get("window_generation", 0) or 0),
        )
        payload = provisional.to_dict()
        return PracticePermissionAdmissionResult(
            **{
                **provisional.__dict__,
                "decision_hash": _sha256_payload({k: v for k, v in payload.items() if k != "decision_hash"}),
            }
        )

    def _rejected(
        self,
        candidate: PracticePermissionAdmissionRequest,
        *,
        code: str,
        now: int,
        profile: PracticePermissionProfile | None = None,
    ) -> PracticePermissionAdmissionResult:
        provisional = PracticePermissionAdmissionResult(
            admitted=False,
            reason=code,
            profile_id=candidate.profile_id,
            profile_revision=0 if profile is None else profile.profile_revision,
            profile_content_hash="" if profile is None else profile.content_hash,
            target_profile_id="" if profile is None else profile.target_profile_id,
            target_profile_revision=0 if profile is None else profile.target_profile_revision,
            capability_id=candidate.capability_id,
            side_effect_policy=candidate.side_effect_policy,
            requested_budget=candidate.requested_budget.to_dict(),
            permitted_budget={} if profile is None else profile.budget.to_dict(),
            evaluated_at_ms=now,
        )
        payload = provisional.to_dict()
        return PracticePermissionAdmissionResult(
            **{
                **provisional.__dict__,
                "decision_hash": _sha256_payload({k: v for k, v in payload.items() if k != "decision_hash"}),
            }
        )


__all__ = [
    "PRACTICE_PERMISSION_PROFILE_SCHEMA",
    "PRACTICE_PERMISSION_PROFILE_CONTRACT",
    "PRACTICE_PERMISSION_STATE_SCHEMA",
    "PRACTICE_PERMISSION_STATE_CONTRACT",
    "PRACTICE_PERMISSION_ADMISSION_SCHEMA",
    "PRACTICE_PERMISSION_ADMISSION_CONTRACT",
    "PRACTICE_PERMISSION_PROFILE_NOT_FOUND",
    "PRACTICE_PERMISSION_PROFILE_INVALID",
    "PRACTICE_PERMISSION_REVISION_CONFLICT",
    "PRACTICE_PERMISSION_STALE_REVISION",
    "PRACTICE_PERMISSION_STALE_HASH",
    "PRACTICE_PERMISSION_DISABLED",
    "PRACTICE_PERMISSION_EXPIRED",
    "PRACTICE_PERMISSION_TARGET_NOT_RESOLVED",
    "PRACTICE_PERMISSION_TARGET_MISMATCH",
    "PRACTICE_PERMISSION_TARGET_STALE",
    "PRACTICE_PERMISSION_CAPABILITY_NOT_ALLOWED",
    "PRACTICE_PERMISSION_SIDE_EFFECT_NOT_ALLOWED",
    "PRACTICE_PERMISSION_BUDGET_EXCEEDED",
    "PracticePermissionError",
    "PracticeBudget",
    "PracticePermissionProfile",
    "PracticePermissionRepository",
    "PracticePermissionAdmissionRequest",
    "PracticePermissionAdmissionResult",
    "PracticePermissionService",
]
