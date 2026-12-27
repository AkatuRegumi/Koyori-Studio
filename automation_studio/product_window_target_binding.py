from __future__ import annotations

"""Product-owned read-only external window target identity authority (WB1).

The authority answers *which external application/window Koyori is bound to*.
It does not capture pixels, dispatch input, build RuntimePlan, invoke Runner,
launch processes, or own learning semantics.  Durable recognition criteria are
separate from the ephemeral concrete HWND/PID lease.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
import threading
import time
from typing import Any, Callable, Mapping, Sequence

from automation_studio.services.window_service import RectInfo, WindowInfo, WindowService
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository


WINDOW_TARGET_PROFILE_SCHEMA = "window_target_profile_v0_1"
WINDOW_TARGET_PROFILE_CONTRACT = (
    "durable_external_application_window_recognition_identity_without_runtime_handle_v0_1"
)
PRODUCT_WINDOW_TARGET_AUTHORITY_SCHEMA = "product_window_target_authority_v0_1"
PRODUCT_WINDOW_TARGET_AUTHORITY_CONTRACT = (
    "product_owned_strict_window_identity_resolution_generation_fail_closed_no_runner_capture_input_learning_v0_1"
)
ACTIVE_WINDOW_BINDING_SCHEMA = "active_window_binding_v0_1"
RESOLVED_RUNTIME_WINDOW_LEASE_SCHEMA = "resolved_runtime_window_lease_v0_1"

BINDING_MODE_UNBOUND = "UNBOUND"
BINDING_MODE_STRICT = "BOUND_STRICT"

STATUS_UNBOUND = "UNBOUND"
STATUS_BOUND_RESOLVED = "BOUND_RESOLVED"
STATUS_BOUND_TARGET_UNAVAILABLE = "BOUND_TARGET_UNAVAILABLE"
STATUS_BOUND_TARGET_AMBIGUOUS = "BOUND_TARGET_AMBIGUOUS"
STATUS_BOUND_PROFILE_MISSING = "BOUND_PROFILE_MISSING"

WINDOW_TARGET_PROFILE_INVALID = "WINDOW_TARGET_PROFILE_INVALID"
WINDOW_TARGET_PROFILE_NOT_FOUND = "WINDOW_TARGET_PROFILE_NOT_FOUND"
WINDOW_TARGET_PROFILE_VOLATILE_FIELD_FORBIDDEN = "WINDOW_TARGET_PROFILE_VOLATILE_FIELD_FORBIDDEN"
WINDOW_TARGET_AMBIGUOUS = "WINDOW_TARGET_AMBIGUOUS"
WINDOW_TARGET_UNAVAILABLE = "WINDOW_TARGET_UNAVAILABLE"
WINDOW_TARGET_NOT_BOUND = "WINDOW_TARGET_NOT_BOUND"
WINDOW_TARGET_ROLE_UNSUPPORTED = "WINDOW_TARGET_ROLE_UNSUPPORTED"
WINDOW_TARGET_LEASE_STALE = "WINDOW_TARGET_LEASE_STALE"
WINDOW_TARGET_LEASE_INVALID = "WINDOW_TARGET_LEASE_INVALID"

SUPPORTED_TITLE_MODES = frozenset({"any", "exact", "contains", "prefix", "suffix"})
VOLATILE_PROFILE_FIELD_NAMES = frozenset(
    {
        "hwnd",
        "live_hwnd",
        "pid",
        "process_id",
        "client_rect",
        "window_rect",
        "screen_rect",
        "rect",
        "dpi",
        "dpi_scale",
        "binding_generation",
        "window_generation",
        "runtime_generation",
        "frame_id",
        "focus_state",
        "foreground",
        "is_foreground",
    }
)


class ProductWindowTargetError(ValueError):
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


def _walk_forbidden_runtime_keys(value: Any, *, path: str = "profile") -> None:
    if isinstance(value, Mapping):
        for raw_key, child in value.items():
            key = str(raw_key or "").strip().casefold()
            if key in VOLATILE_PROFILE_FIELD_NAMES:
                raise ProductWindowTargetError(
                    WINDOW_TARGET_PROFILE_VOLATILE_FIELD_FORBIDDEN,
                    f"{path}.{raw_key} is ephemeral runtime identity and cannot be persisted",
                )
            _walk_forbidden_runtime_keys(child, path=f"{path}.{raw_key}")
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            _walk_forbidden_runtime_keys(child, path=f"{path}[{index}]")


def _title_matches(title: str, *, mode: str, value: str, aliases: Sequence[str]) -> bool:
    if mode == "any":
        return True
    left = _stable_text(title).casefold()
    values = [_stable_text(value), *[_stable_text(item) for item in aliases]]
    values = [item.casefold() for item in values if item]
    if not values:
        return False
    if mode == "exact":
        return any(left == item for item in values)
    if mode == "contains":
        return any(item in left for item in values)
    if mode == "prefix":
        return any(left.startswith(item) for item in values)
    if mode == "suffix":
        return any(left.endswith(item) for item in values)
    return False


def _executable_matches(actual: str, expected: str) -> bool:
    actual_text = _stable_text(actual).replace("/", "\\").casefold()
    expected_text = _stable_text(expected).replace("/", "\\").casefold()
    if not expected_text:
        return True
    if actual_text == expected_text:
        return True
    return actual_text.rsplit("\\", 1)[-1] == expected_text.rsplit("\\", 1)[-1]


def _rect_dict(rect: RectInfo | None) -> dict[str, int]:
    if rect is None:
        return {}
    return {
        "left": int(rect.left),
        "top": int(rect.top),
        "right": int(rect.right),
        "bottom": int(rect.bottom),
        "width": int(rect.width),
        "height": int(rect.height),
    }


@dataclass(frozen=True)
class WindowTargetProfile:
    profile_id: str
    display_name: str
    title_mode: str = "exact"
    title_value: str = ""
    title_aliases: tuple[str, ...] = ()
    window_class: str = ""
    process_executable: str = ""
    instance_policy: str = "unique_match"
    ambiguity_policy: str = "fail_closed"
    profile_revision: int = 1
    content_hash: str = ""
    provenance: str = "explicit_user_binding"
    schema: str = WINDOW_TARGET_PROFILE_SCHEMA
    contract: str = WINDOW_TARGET_PROFILE_CONTRACT

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "WindowTargetProfile":
        if not isinstance(raw, Mapping):
            raise ProductWindowTargetError(WINDOW_TARGET_PROFILE_INVALID, "profile must be an object")
        data = deepcopy(dict(raw))
        _walk_forbidden_runtime_keys(data)
        schema = _stable_text(data.get("schema")) or WINDOW_TARGET_PROFILE_SCHEMA
        contract = _stable_text(data.get("contract")) or WINDOW_TARGET_PROFILE_CONTRACT
        if schema != WINDOW_TARGET_PROFILE_SCHEMA or contract != WINDOW_TARGET_PROFILE_CONTRACT:
            raise ProductWindowTargetError(WINDOW_TARGET_PROFILE_INVALID, "profile schema/contract mismatch")
        profile_id = _stable_text(data.get("profile_id"))
        display_name = _stable_text(data.get("display_name")) or profile_id
        title = data.get("title_identity", {})
        if title in (None, ""):
            title = {}
        if not isinstance(title, Mapping):
            raise ProductWindowTargetError(WINDOW_TARGET_PROFILE_INVALID, "title_identity must be an object")
        app = data.get("application_identity", {})
        if app in (None, ""):
            app = {}
        if not isinstance(app, Mapping):
            raise ProductWindowTargetError(WINDOW_TARGET_PROFILE_INVALID, "application_identity must be an object")
        title_mode = _stable_text(title.get("mode")) or "any"
        title_value = _stable_text(title.get("value"))
        aliases_value = title.get("aliases", [])
        if aliases_value in (None, ""):
            aliases_value = []
        if not isinstance(aliases_value, (list, tuple)):
            raise ProductWindowTargetError(WINDOW_TARGET_PROFILE_INVALID, "title_identity.aliases must be a list")
        aliases = tuple(dict.fromkeys(_stable_text(item) for item in aliases_value if _stable_text(item)))
        window_class = _stable_text(app.get("window_class"))
        process_executable = _stable_text(app.get("process_executable"))
        instance_policy = _stable_text(data.get("instance_policy")) or "unique_match"
        ambiguity_policy = _stable_text(data.get("ambiguity_policy")) or "fail_closed"
        revision = data.get("profile_revision", 1)
        if not profile_id:
            raise ProductWindowTargetError(WINDOW_TARGET_PROFILE_INVALID, "profile_id is required")
        if title_mode not in SUPPORTED_TITLE_MODES:
            raise ProductWindowTargetError(WINDOW_TARGET_PROFILE_INVALID, f"unsupported title mode: {title_mode}")
        if title_mode != "any" and not (title_value or aliases):
            raise ProductWindowTargetError(WINDOW_TARGET_PROFILE_INVALID, "title matcher requires value or aliases")
        if title_mode == "any" and (title_value or aliases):
            raise ProductWindowTargetError(WINDOW_TARGET_PROFILE_INVALID, "title mode 'any' cannot carry value/aliases")
        if not (title_value or aliases or window_class or process_executable):
            raise ProductWindowTargetError(WINDOW_TARGET_PROFILE_INVALID, "profile needs at least one stable recognition criterion")
        if instance_policy != "unique_match":
            raise ProductWindowTargetError(WINDOW_TARGET_PROFILE_INVALID, "WB1 instance_policy must be unique_match")
        if ambiguity_policy != "fail_closed":
            raise ProductWindowTargetError(WINDOW_TARGET_PROFILE_INVALID, "ambiguity_policy must be fail_closed")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            raise ProductWindowTargetError(WINDOW_TARGET_PROFILE_INVALID, "profile_revision must be a positive integer")
        candidate = cls(
            profile_id=profile_id,
            display_name=display_name,
            title_mode=title_mode,
            title_value=title_value,
            title_aliases=aliases,
            window_class=window_class,
            process_executable=process_executable,
            instance_policy=instance_policy,
            ambiguity_policy=ambiguity_policy,
            profile_revision=int(revision),
            content_hash="",
            provenance=_stable_text(data.get("provenance")) or "explicit_user_binding",
        )
        expected_hash = candidate.compute_content_hash()
        supplied_hash = _stable_text(data.get("content_hash"))
        if supplied_hash and supplied_hash != expected_hash:
            raise ProductWindowTargetError(WINDOW_TARGET_PROFILE_INVALID, "content_hash mismatch")
        return cls(**{**candidate.__dict__, "content_hash": expected_hash})

    @classmethod
    def from_window_info(
        cls,
        info: WindowInfo,
        *,
        profile_id: str,
        display_name: str = "",
        provenance: str = "explicit_user_window_selection",
    ) -> "WindowTargetProfile":
        payload = {
            "schema": WINDOW_TARGET_PROFILE_SCHEMA,
            "contract": WINDOW_TARGET_PROFILE_CONTRACT,
            "profile_id": _stable_text(profile_id),
            "display_name": _stable_text(display_name) or _stable_text(getattr(info, "title", "")) or _stable_text(profile_id),
            "title_identity": {
                "mode": "exact" if _stable_text(getattr(info, "title", "")) else "any",
                "value": _stable_text(getattr(info, "title", "")),
                "aliases": [],
            },
            "application_identity": {
                "process_executable": _stable_text(getattr(info, "process_executable", "")),
                "window_class": _stable_text(getattr(info, "class_name", "")),
            },
            "instance_policy": "unique_match",
            "ambiguity_policy": "fail_closed",
            "profile_revision": 1,
            "provenance": provenance,
        }
        return cls.from_dict(payload)

    def identity_payload(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "display_name": self.display_name,
            "title_identity": {
                "mode": self.title_mode,
                "value": self.title_value,
                "aliases": list(self.title_aliases),
            },
            "application_identity": {
                "process_executable": self.process_executable,
                "window_class": self.window_class,
            },
            "instance_policy": self.instance_policy,
            "ambiguity_policy": self.ambiguity_policy,
            "provenance": self.provenance,
        }

    def compute_content_hash(self) -> str:
        return _sha256_payload(self.identity_payload())

    def with_revision(self, revision: int) -> "WindowTargetProfile":
        payload = self.to_dict()
        payload["profile_revision"] = int(revision)
        payload["content_hash"] = ""
        return WindowTargetProfile.from_dict(payload)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "profile_id": self.profile_id,
            "display_name": self.display_name,
            "title_identity": {
                "mode": self.title_mode,
                "value": self.title_value,
                "aliases": list(self.title_aliases),
            },
            "application_identity": {
                "process_executable": self.process_executable,
                "window_class": self.window_class,
            },
            "instance_policy": self.instance_policy,
            "ambiguity_policy": self.ambiguity_policy,
            "profile_revision": int(self.profile_revision),
            "content_hash": self.content_hash or self.compute_content_hash(),
            "provenance": self.provenance,
        }

    def matches(self, info: WindowInfo) -> bool:
        if not _title_matches(
            getattr(info, "title", ""),
            mode=self.title_mode,
            value=self.title_value,
            aliases=self.title_aliases,
        ):
            return False
        if self.window_class and _stable_text(getattr(info, "class_name", "")).casefold() != self.window_class.casefold():
            return False
        if not _executable_matches(getattr(info, "process_executable", ""), self.process_executable):
            return False
        client = getattr(info, "client_rect", None)
        if client is None or int(getattr(client, "width", 0)) <= 0 or int(getattr(client, "height", 0)) <= 0:
            return False
        return True


@dataclass(frozen=True)
class ResolvedRuntimeWindowLease:
    lease_id: str
    profile_id: str
    profile_content_hash: str
    binding_generation: int
    window_generation: int
    resolved_at_ms: int
    resolved_hwnd: int
    process_id: int
    current_title: str
    window_class: str
    process_executable: str
    client_rect: Mapping[str, int] = field(default_factory=dict)
    window_rect: Mapping[str, int] = field(default_factory=dict)
    dpi: int = 96
    schema: str = RESOLVED_RUNTIME_WINDOW_LEASE_SCHEMA

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ResolvedRuntimeWindowLease":
        if not isinstance(raw, Mapping):
            raise ProductWindowTargetError(WINDOW_TARGET_LEASE_INVALID, "runtime lease must be an object")
        data = dict(raw)
        schema = _stable_text(data.get("schema")) or RESOLVED_RUNTIME_WINDOW_LEASE_SCHEMA
        if schema != RESOLVED_RUNTIME_WINDOW_LEASE_SCHEMA:
            raise ProductWindowTargetError(WINDOW_TARGET_LEASE_INVALID, "runtime lease schema mismatch")
        return cls(
            lease_id=_stable_text(data.get("lease_id")),
            profile_id=_stable_text(data.get("profile_id")),
            profile_content_hash=_stable_text(data.get("profile_content_hash")),
            binding_generation=int(data.get("binding_generation", 0) or 0),
            window_generation=int(data.get("window_generation", 0) or 0),
            resolved_at_ms=int(data.get("resolved_at_ms", 0) or 0),
            resolved_hwnd=int(data.get("runtime_hwnd", data.get("resolved_hwnd", 0)) or 0),
            process_id=int(data.get("runtime_pid", data.get("process_id", 0)) or 0),
            current_title=_stable_text(data.get("current_title")),
            window_class=_stable_text(data.get("window_class")),
            process_executable=_stable_text(data.get("process_executable")),
            client_rect=dict(data.get("client_rect", {}) or {}),
            window_rect=dict(data.get("window_rect", {}) or {}),
            dpi=int(data.get("dpi", 96) or 96),
            schema=schema,
        )

    @classmethod
    def from_window_info(
        cls,
        info: WindowInfo,
        *,
        profile: WindowTargetProfile,
        binding_generation: int,
        window_generation: int,
        resolved_at_ms: int,
    ) -> "ResolvedRuntimeWindowLease":
        identity = {
            "profile_id": profile.profile_id,
            "profile_content_hash": profile.content_hash,
            "binding_generation": int(binding_generation),
            "window_generation": int(window_generation),
            "resolved_hwnd": int(info.hwnd),
            "process_id": int(getattr(info, "process_id", 0) or 0),
            "current_title": _stable_text(getattr(info, "title", "")),
            "window_class": _stable_text(getattr(info, "class_name", "")),
            "process_executable": _stable_text(getattr(info, "process_executable", "")),
        }
        lease_id = "window.lease:" + sha256(_canonical_json(identity).encode("utf-8")).hexdigest()[:32]
        return cls(
            lease_id=lease_id,
            profile_id=profile.profile_id,
            profile_content_hash=profile.content_hash,
            binding_generation=int(binding_generation),
            window_generation=int(window_generation),
            resolved_at_ms=int(resolved_at_ms),
            resolved_hwnd=int(info.hwnd),
            process_id=int(getattr(info, "process_id", 0) or 0),
            current_title=_stable_text(getattr(info, "title", "")),
            window_class=_stable_text(getattr(info, "class_name", "")),
            process_executable=_stable_text(getattr(info, "process_executable", "")),
            client_rect=_rect_dict(getattr(info, "client_rect", None)),
            window_rect=_rect_dict(getattr(info, "rect", None)),
            dpi=int(getattr(info, "dpi", 96) or 96),
        )

    def runtime_identity(self) -> tuple[int, int]:
        return (int(self.resolved_hwnd), int(self.process_id))

    @staticmethod
    def _rect_from_mapping(value: Mapping[str, int], *, fallback: Mapping[str, int] | None = None) -> RectInfo:
        data = dict(value or fallback or {})
        left = int(data.get("left", 0) or 0)
        top = int(data.get("top", 0) or 0)
        if "right" in data and "bottom" in data:
            right = int(data.get("right", left) or left)
            bottom = int(data.get("bottom", top) or top)
        else:
            right = left + int(data.get("width", 0) or 0)
            bottom = top + int(data.get("height", 0) or 0)
        return RectInfo(left, top, right, bottom)

    def to_window_info(self) -> WindowInfo:
        """Project this immutable runtime lease into the technical WindowInfo shape.

        This does not turn the lease into durable identity.  Capture providers still
        receive only the exact run-scoped HWND/title/geometry selected by the
        product-owned authority.
        """

        window_rect = self._rect_from_mapping(self.window_rect, fallback=self.client_rect)
        client_rect = self._rect_from_mapping(self.client_rect, fallback=self.window_rect)
        return WindowInfo(
            hwnd=int(self.resolved_hwnd),
            title=self.current_title,
            rect=window_rect,
            client_rect=client_rect,
            class_name=self.window_class,
            dpi=int(self.dpi),
            process_id=int(self.process_id),
            process_executable=self.process_executable,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "lease_id": self.lease_id,
            "profile_id": self.profile_id,
            "profile_content_hash": self.profile_content_hash,
            "binding_generation": int(self.binding_generation),
            "window_generation": int(self.window_generation),
            "resolved_at_ms": int(self.resolved_at_ms),
            "runtime_hwnd": int(self.resolved_hwnd),
            "runtime_pid": int(self.process_id),
            "current_title": self.current_title,
            "window_class": self.window_class,
            "process_executable": self.process_executable,
            "client_rect": dict(self.client_rect or {}),
            "window_rect": dict(self.window_rect or {}),
            "dpi": int(self.dpi),
            "durable_identity": False,
            "ephemeral_runtime_lease": True,
        }


@dataclass(frozen=True)
class WindowTargetAuthoritySnapshot:
    status: str
    binding_mode: str
    active_profile_id: str
    binding_generation: int
    window_generation: int
    reason: str
    last_rebind_reason: str
    active_profile: Mapping[str, Any] = field(default_factory=dict)
    runtime_lease: Mapping[str, Any] = field(default_factory=dict)
    matched_window_count: int = 0
    profile_store_revision: int = 0
    repository: Mapping[str, Any] = field(default_factory=dict)
    runtime_resolution_blocked: bool = False
    runtime_resolution_block_reason: str = ""
    schema: str = PRODUCT_WINDOW_TARGET_AUTHORITY_SCHEMA
    contract: str = PRODUCT_WINDOW_TARGET_AUTHORITY_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "status": self.status,
            "binding_mode": self.binding_mode,
            "active_profile_id": self.active_profile_id,
            "binding_generation": int(self.binding_generation),
            "window_generation": int(self.window_generation),
            "reason": self.reason,
            "last_rebind_reason": self.last_rebind_reason,
            "matched_window_count": int(self.matched_window_count),
            "active_profile": dict(self.active_profile or {}),
            "runtime_lease": dict(self.runtime_lease or {}),
            "profile_store_revision": int(self.profile_store_revision),
            "repository": dict(self.repository or {}),
            "runtime_resolution_blocked": bool(self.runtime_resolution_blocked),
            "runtime_resolution_block_reason": str(self.runtime_resolution_block_reason),
            "strict_binding": self.binding_mode == BINDING_MODE_STRICT,
            "foreground_fallback_enabled": False,
            "automatic_guessing_enabled": False,
            "automatic_reidentification_enabled": True,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "capture_authority": False,
            "input_authority": False,
            "learning_authority": False,
            "process_launch_authority": False,
        }


def _profiles_from_repository_state(
    state: Mapping[str, Any],
) -> dict[str, WindowTargetProfile]:
    profiles: dict[str, WindowTargetProfile] = {}
    for item in list(state.get("profiles", []) or []):
        profile = WindowTargetProfile.from_dict(item)
        if profile.profile_id in profiles:
            raise ProductWindowTargetError(
                WINDOW_TARGET_PROFILE_INVALID,
                f"duplicate profile_id {profile.profile_id!r}",
            )
        profiles[profile.profile_id] = profile
    return profiles


def load_window_target_profile_descriptor(
    repository: WindowTargetProfileRepository,
    profile_id: str,
) -> WindowTargetProfile:
    """Read the formal descriptor without constructing a live window authority."""
    profiles = _profiles_from_repository_state(repository.load())
    profile = profiles.get(_stable_text(profile_id))
    if profile is None:
        raise ProductWindowTargetError(
            WINDOW_TARGET_PROFILE_NOT_FOUND, _stable_text(profile_id)
        )
    return profile


class ProductWindowTargetAuthority:
    """Own one explicit strict binding and resolve it read-only against WindowService."""

    def __init__(
        self,
        *,
        window_service: Any | None = None,
        repository: WindowTargetProfileRepository | None = None,
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._window_service = window_service or WindowService()
        self._repository = repository or WindowTargetProfileRepository()
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._profiles: dict[str, WindowTargetProfile] = {}
        self._profile_store_revision = 0
        self._active_profile_id = ""
        self._binding_generation = 0
        self._window_generation = 0
        self._status = STATUS_UNBOUND
        self._reason = "no active product window target"
        self._last_rebind_reason = ""
        self._matched_window_count = 0
        self._lease: ResolvedRuntimeWindowLease | None = None
        self._runtime_resolution_block_reason = ""
        self._load_profiles()

    @property
    def runner_authority(self) -> bool:
        return False

    @property
    def capture_authority(self) -> bool:
        return False

    @property
    def input_authority(self) -> bool:
        return False

    @property
    def learning_authority(self) -> bool:
        return False

    def _load_profiles(self) -> None:
        state = self._repository.load()
        profiles = _profiles_from_repository_state(state)
        with self._lock:
            self._profiles = profiles
            self._profile_store_revision = int(state.get("revision", 0) or 0)

    def list_profiles(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._profiles[key].to_dict() for key in sorted(self._profiles)]

    def list_candidate_windows(self, *, limit: int = 128) -> list[dict[str, Any]]:
        """Bounded read-only selection facts, not a binding or reusable HWND."""
        count = max(1, min(256, int(limit)))
        windows = self._window_service.list_windows()
        return [{"hwnd": int(w.hwnd), "title": str(w.title),
                 "process_id": int(getattr(w, "process_id", 0) or 0),
                 "class_name": str(getattr(w, "class_name", "") or "")}
                for w in windows[:count]]

    def get_profile(self, profile_id: str) -> WindowTargetProfile:
        with self._lock:
            profile = self._profiles.get(_stable_text(profile_id))
            if profile is None:
                raise ProductWindowTargetError(WINDOW_TARGET_PROFILE_NOT_FOUND, _stable_text(profile_id))
            return profile

    def register_profile(self, value: WindowTargetProfile | Mapping[str, Any]) -> WindowTargetProfile:
        candidate = value if isinstance(value, WindowTargetProfile) else WindowTargetProfile.from_dict(value)
        with self._lock:
            current = self._profiles.get(candidate.profile_id)
            if current is not None and current.content_hash == candidate.content_hash:
                return current
            revision = 1 if current is None else current.profile_revision + 1
            candidate = candidate.with_revision(revision)
            next_profiles = dict(self._profiles)
            next_profiles[candidate.profile_id] = candidate
            expected_store_revision = self._profile_store_revision
            state = {
                "revision": expected_store_revision + 1,
                "profiles": [next_profiles[key].to_dict() for key in sorted(next_profiles)],
            }
            committed = self._repository.compare_and_swap(state, expected_revision=expected_store_revision)
            self._profiles = next_profiles
            self._profile_store_revision = int(committed["revision"])
            active_changed = self._active_profile_id == candidate.profile_id
            if active_changed:
                self._binding_generation += 1
                self._invalidate_lease_locked("active profile revision changed")
                self._status = STATUS_BOUND_TARGET_UNAVAILABLE
                self._reason = "active target profile changed; explicit re-resolution required"
                self._last_rebind_reason = "profile_revision_changed"
        if active_changed:
            self.resolve_active(reason="profile_revision_changed")
        return candidate

    @staticmethod
    def profile_id_for_window_info(info: WindowInfo) -> str:
        """Derive a stable profile id from recognition criteria, never runtime identity.

        The hash intentionally excludes HWND/PID/geometry/DPI/focus/generation.  It is
        only a convenient UI default for an explicit user-selected window; the durable
        profile itself remains the source of recognition truth.
        """

        identity = {
            "title": _stable_text(getattr(info, "title", "")),
            "window_class": _stable_text(getattr(info, "class_name", "")),
            "process_executable": _stable_text(getattr(info, "process_executable", "")),
        }
        digest = sha256(_canonical_json(identity).encode("utf-8")).hexdigest()[:24]
        return f"window.target:{digest}"

    def bind_selected_window(
        self,
        info: WindowInfo,
        *,
        profile_id: str,
        display_name: str = "",
    ) -> WindowTargetAuthoritySnapshot:
        profile = WindowTargetProfile.from_window_info(
            info,
            profile_id=profile_id,
            display_name=display_name,
        )
        self.register_profile(profile)
        return self.bind_profile(profile.profile_id)

    def bind_selected_hwnd(
        self,
        hwnd: int,
        *,
        profile_id: str = "",
        display_name: str = "",
    ) -> WindowTargetAuthoritySnapshot:
        """Bind one explicitly selected current HWND through the product authority.

        HWND is accepted only as an ephemeral UI selection handle.  The authority
        immediately resolves it to a fresh WindowInfo and persists only stable
        WindowTargetProfile recognition criteria.
        """

        selected = int(hwnd)
        if selected <= 0:
            raise ProductWindowTargetError(WINDOW_TARGET_UNAVAILABLE, "selected HWND must be positive")
        lookup = getattr(self._window_service, "window_info", None)
        info = lookup(selected) if callable(lookup) else None
        if info is None:
            windows = list(self._window_service.list_windows(include_noise=True))
            info = next((item for item in windows if int(getattr(item, "hwnd", 0) or 0) == selected), None)
        if info is None:
            raise ProductWindowTargetError(
                WINDOW_TARGET_UNAVAILABLE,
                f"selected window is no longer available: hwnd={selected}",
            )
        stable_profile_id = _stable_text(profile_id) or self.profile_id_for_window_info(info)
        return self.bind_selected_window(
            info,
            profile_id=stable_profile_id,
            display_name=_stable_text(display_name),
        )

    def bind_profile(self, profile_id: str) -> WindowTargetAuthoritySnapshot:
        profile = self.get_profile(profile_id)
        with self._lock:
            self._binding_generation += 1
            self._active_profile_id = profile.profile_id
            self._invalidate_lease_locked("explicit product binding changed")
            self._status = STATUS_BOUND_TARGET_UNAVAILABLE
            self._reason = "target not resolved yet"
            self._last_rebind_reason = "explicit_bind"
            self._matched_window_count = 0
        return self.resolve_active(reason="explicit_bind")

    def unbind(self, *, reason: str = "explicit_unbind") -> WindowTargetAuthoritySnapshot:
        with self._lock:
            self._binding_generation += 1
            self._invalidate_lease_locked(reason)
            self._active_profile_id = ""
            self._status = STATUS_UNBOUND
            self._reason = _stable_text(reason) or "explicit_unbind"
            self._last_rebind_reason = self._reason
            self._matched_window_count = 0
            return self._snapshot_locked()

    def _invalidate_lease_locked(self, reason: str) -> None:
        if self._lease is not None:
            self._window_generation += 1
            self._lease = None
        self._last_rebind_reason = _stable_text(reason)

    def invalidate_runtime_continuity(
        self,
        *,
        reason: str,
        block_resolution: bool,
    ) -> WindowTargetAuthoritySnapshot:
        """Invalidate only the ephemeral runtime lease after an OS continuity break.

        Durable WindowTargetProfile identity remains selected.  When the interactive
        desktop is unavailable, new runtime resolution is blocked until the product
        explicitly reports restoration.  No execution or capture authority is gained.
        """

        normalized_reason = _stable_text(reason) or "runtime_continuity_invalidated"
        with self._lock:
            self._invalidate_lease_locked(normalized_reason)
            self._runtime_resolution_block_reason = normalized_reason if block_resolution else ""
            if self._active_profile_id:
                self._status = STATUS_BOUND_TARGET_UNAVAILABLE
                self._reason = (
                    f"runtime continuity unavailable: {normalized_reason}"
                    if block_resolution
                    else f"runtime continuity changed; fresh target resolution required: {normalized_reason}"
                )
                self._matched_window_count = 0
            else:
                self._status = STATUS_UNBOUND
                self._reason = "no active product window target"
            self._last_rebind_reason = normalized_reason
            return self._snapshot_locked()

    def restore_runtime_continuity(
        self,
        *,
        reason: str = "runtime_continuity_restored",
    ) -> WindowTargetAuthoritySnapshot:
        """Clear the continuity block without reusing or auto-resolving an old lease."""

        normalized_reason = _stable_text(reason) or "runtime_continuity_restored"
        with self._lock:
            self._runtime_resolution_block_reason = ""
            if self._active_profile_id:
                self._status = STATUS_BOUND_TARGET_UNAVAILABLE
                self._reason = f"runtime continuity restored; fresh target resolution required: {normalized_reason}"
                self._matched_window_count = 0
            else:
                self._status = STATUS_UNBOUND
                self._reason = "no active product window target"
            self._last_rebind_reason = normalized_reason
            return self._snapshot_locked()

    def resolve_active(self, *, reason: str = "explicit_reresolve") -> WindowTargetAuthoritySnapshot:
        with self._lock:
            profile_id = self._active_profile_id
            binding_generation = self._binding_generation
            profile = self._profiles.get(profile_id)
        if not profile_id:
            with self._lock:
                self._status = STATUS_UNBOUND
                self._reason = "no active product window target"
                self._matched_window_count = 0
                return self._snapshot_locked()
        if profile is None:
            with self._lock:
                self._invalidate_lease_locked("active profile missing")
                self._status = STATUS_BOUND_PROFILE_MISSING
                self._reason = f"profile not found: {profile_id}"
                self._matched_window_count = 0
                return self._snapshot_locked()

        with self._lock:
            continuity_block = self._runtime_resolution_block_reason
        if continuity_block:
            with self._lock:
                self._invalidate_lease_locked(continuity_block)
                self._status = STATUS_BOUND_TARGET_UNAVAILABLE
                self._reason = f"runtime continuity unavailable: {continuity_block}"
                self._matched_window_count = 0
                return self._snapshot_locked()

        windows = list(self._window_service.list_windows(include_noise=True))
        matches = [item for item in windows if profile.matches(item)]
        if len(matches) != 1:
            with self._lock:
                if self._binding_generation != binding_generation or self._active_profile_id != profile_id:
                    return self._snapshot_locked()
                self._matched_window_count = len(matches)
                if self._lease is not None:
                    self._invalidate_lease_locked(
                        "target became ambiguous" if len(matches) > 1 else "target became unavailable"
                    )
                self._status = STATUS_BOUND_TARGET_AMBIGUOUS if len(matches) > 1 else STATUS_BOUND_TARGET_UNAVAILABLE
                self._reason = (
                    f"durable target profile matched {len(matches)} windows; fail closed"
                    if len(matches) > 1
                    else "durable target profile matched no current window"
                )
                self._last_rebind_reason = _stable_text(reason)
                return self._snapshot_locked()

        info = matches[0]
        now = int(self._now_ms())
        with self._lock:
            if self._binding_generation != binding_generation or self._active_profile_id != profile_id:
                return self._snapshot_locked()
            previous_identity = self._lease.runtime_identity() if self._lease is not None else None
            current_identity = (int(info.hwnd), int(getattr(info, "process_id", 0) or 0))
            if previous_identity != current_identity:
                self._window_generation += 1
                if self._window_generation < 1:
                    self._window_generation = 1
            elif self._window_generation < 1:
                self._window_generation = 1
            self._lease = ResolvedRuntimeWindowLease.from_window_info(
                info,
                profile=profile,
                binding_generation=self._binding_generation,
                window_generation=self._window_generation,
                resolved_at_ms=now,
            )
            self._status = STATUS_BOUND_RESOLVED
            self._reason = "unique durable target match resolved"
            self._last_rebind_reason = _stable_text(reason)
            self._matched_window_count = 1
            return self._snapshot_locked()

    def current_lease(self) -> ResolvedRuntimeWindowLease | None:
        with self._lock:
            return self._lease

    def resolve_role_lease(
        self,
        target_role: str,
        *,
        reason: str = "product_consumer_materialization",
    ) -> ResolvedRuntimeWindowLease:
        """Resolve the one product-owned target role into a fresh immutable lease.

        WB2 intentionally admits only ``primary``.  The role is a Blueprint/runtime
        requirement; the concrete application identity remains owned by this authority.
        No foreground fallback or guessing occurs here.
        """

        role = _stable_text(target_role)
        if role != "primary":
            raise ProductWindowTargetError(
                WINDOW_TARGET_ROLE_UNSUPPORTED,
                f"unsupported product window target role: {role!r}",
            )
        snapshot = self.resolve_active(reason=reason)
        if snapshot.status == STATUS_UNBOUND:
            raise ProductWindowTargetError(WINDOW_TARGET_NOT_BOUND, "no active product window target is bound")
        if snapshot.status == STATUS_BOUND_TARGET_AMBIGUOUS:
            raise ProductWindowTargetError(WINDOW_TARGET_AMBIGUOUS, snapshot.reason)
        if snapshot.status in {STATUS_BOUND_TARGET_UNAVAILABLE, STATUS_BOUND_PROFILE_MISSING}:
            raise ProductWindowTargetError(WINDOW_TARGET_UNAVAILABLE, snapshot.reason)
        with self._lock:
            lease = self._lease
            if lease is None or self._status != STATUS_BOUND_RESOLVED:
                raise ProductWindowTargetError(WINDOW_TARGET_UNAVAILABLE, self._reason)
            return lease

    def validate_runtime_lease(
        self, lease: ResolvedRuntimeWindowLease, *, refresh_on_failure: bool = True,
    ) -> WindowInfo:
        """Fail closed when a consumer's lease is no longer the active target truth.

        Validation is read-only with respect to execution.  If the external HWND was
        destroyed/reused or its durable identity no longer matches, the authority may
        refresh its own resolution state, but the caller's old lease is always rejected.
        Status readers use refresh_on_failure=False: revoke an invalid lease without
        resolving another HWND. Recovery then requires the explicit re-resolve port.
        """

        if not isinstance(lease, ResolvedRuntimeWindowLease):
            raise ProductWindowTargetError(WINDOW_TARGET_LEASE_STALE, "runtime window lease type is invalid")
        with self._lock:
            current_lease = self._lease
            profile = self._profiles.get(self._active_profile_id)
            current_binding_generation = int(self._binding_generation)
            current_window_generation = int(self._window_generation)
            current_profile_id = self._active_profile_id
        if (
            current_lease is None
            or profile is None
            or current_profile_id != lease.profile_id
            or current_lease.lease_id != lease.lease_id
            or current_binding_generation != int(lease.binding_generation)
            or current_window_generation != int(lease.window_generation)
        ):
            raise ProductWindowTargetError(
                WINDOW_TARGET_LEASE_STALE,
                "runtime window lease is not the current active binding generation",
            )

        current: WindowInfo | None = None
        lookup = getattr(self._window_service, "window_info", None)
        if callable(lookup):
            current = lookup(int(lease.resolved_hwnd))
        else:
            windows = list(self._window_service.list_windows(include_noise=True))
            current = next(
                (item for item in windows if int(getattr(item, "hwnd", 0) or 0) == int(lease.resolved_hwnd)),
                None,
            )
        if (
            current is None
            or (int(getattr(current, "hwnd", 0) or 0), int(getattr(current, "process_id", 0) or 0)) != lease.runtime_identity()
            or not profile.matches(current)
        ):
            # Refresh only the authority's read-only resolution state.  A new target
            # may be discovered for a future materialization, but this old lease may
            # never hop to it inside the current consumer.
            if refresh_on_failure:
                self.resolve_active(reason="runtime_lease_invalidated")
            else:
                # Fence against a concurrent explicit bind: a late read of the
                # previous lease may never revoke the newly selected target.
                with self._lock:
                    if self._lease is not None and self._lease.lease_id == lease.lease_id:
                        self._invalidate_lease_locked("runtime_lease_invalidated")
                        self._status = STATUS_BOUND_TARGET_UNAVAILABLE
                        self._reason = (
                            "bound HWND no longer exists; explicit re-resolve required"
                            if current is None else
                            "bound HWND process identity changed; explicit re-resolve required"
                            if (int(current.hwnd), int(getattr(current, "process_id", 0) or 0)) != lease.runtime_identity()
                            else "bound window no longer matches the durable profile; explicit re-resolve required"
                        )
                        self._matched_window_count = 0
            raise ProductWindowTargetError(
                WINDOW_TARGET_LEASE_STALE,
                "runtime window lease target is gone, reused, or no longer matches the durable profile",
            )
        return current

    def snapshot(self) -> WindowTargetAuthoritySnapshot:
        with self._lock:
            return self._snapshot_locked()

    def _snapshot_locked(self) -> WindowTargetAuthoritySnapshot:
        profile = self._profiles.get(self._active_profile_id)
        return WindowTargetAuthoritySnapshot(
            status=self._status,
            binding_mode=(BINDING_MODE_STRICT if self._active_profile_id else BINDING_MODE_UNBOUND),
            active_profile_id=self._active_profile_id,
            binding_generation=int(self._binding_generation),
            window_generation=int(self._window_generation),
            reason=self._reason,
            last_rebind_reason=self._last_rebind_reason,
            active_profile=(profile.to_dict() if profile is not None else {}),
            runtime_lease=(self._lease.to_dict() if self._lease is not None else {}),
            matched_window_count=int(self._matched_window_count),
            profile_store_revision=int(self._profile_store_revision),
            repository=self._repository.diagnostics(),
            runtime_resolution_blocked=bool(self._runtime_resolution_block_reason),
            runtime_resolution_block_reason=str(self._runtime_resolution_block_reason),
        )


__all__ = [
    "WINDOW_TARGET_PROFILE_SCHEMA",
    "WINDOW_TARGET_PROFILE_CONTRACT",
    "PRODUCT_WINDOW_TARGET_AUTHORITY_SCHEMA",
    "PRODUCT_WINDOW_TARGET_AUTHORITY_CONTRACT",
    "ACTIVE_WINDOW_BINDING_SCHEMA",
    "RESOLVED_RUNTIME_WINDOW_LEASE_SCHEMA",
    "BINDING_MODE_UNBOUND",
    "BINDING_MODE_STRICT",
    "STATUS_UNBOUND",
    "STATUS_BOUND_RESOLVED",
    "STATUS_BOUND_TARGET_UNAVAILABLE",
    "STATUS_BOUND_TARGET_AMBIGUOUS",
    "STATUS_BOUND_PROFILE_MISSING",
    "WINDOW_TARGET_PROFILE_INVALID",
    "WINDOW_TARGET_LEASE_INVALID",
    "WINDOW_TARGET_PROFILE_NOT_FOUND",
    "WINDOW_TARGET_PROFILE_VOLATILE_FIELD_FORBIDDEN",
    "WINDOW_TARGET_AMBIGUOUS",
    "WINDOW_TARGET_UNAVAILABLE",
    "WINDOW_TARGET_NOT_BOUND",
    "WINDOW_TARGET_ROLE_UNSUPPORTED",
    "WINDOW_TARGET_LEASE_STALE",
    "ProductWindowTargetError",
    "WindowTargetProfile",
    "ResolvedRuntimeWindowLease",
    "WindowTargetAuthoritySnapshot",
    "ProductWindowTargetAuthority",
    "load_window_target_profile_descriptor",
]
