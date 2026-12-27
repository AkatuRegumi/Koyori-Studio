from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from automation_studio.capture_source_registry import WindowBindingResource
from automation_studio.product_window_target_binding import (
    ProductWindowTargetError,
    ResolvedRuntimeWindowLease,
)
from automation_studio.game_control_profile import ControlBinding, GameControlProfile, SemanticControlAction
from automation_studio.input_ownership import InputOwnership
from automation_studio.services.input_service import (
    InputRequest,
    InputResult,
    InputService,
    TARGETED_WIN32_MESSAGE_BACKEND,
)


INPUT_EXECUTION_POLICY_RESOURCE_TYPE = "input_execution_policy"
INPUT_EXECUTION_POLICY_SCHEMA = "input_execution_policy_resource_v0_1"
EXTERNAL_BOUNDED_INPUT_SCHEMA = "external_bounded_input_runtime_v0_1"
EXTERNAL_BOUNDED_INPUT_CONTRACT = (
    "saved_input_policy_and_window_binding_to_single_authorized_foreground_semantic_action_v0_1"
)
EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_CONTRACT = (
    "saved_input_policy_product_window_target_lease_to_single_authorized_foreground_semantic_action_v0_1"
)
EXTERNAL_BOUNDED_INPUT_TARGETED_OS_CONTRACT = (
    "saved_input_policy_and_exact_window_to_authorized_targeted_os_semantic_action_v0_1"
)
EXTERNAL_BOUNDED_INPUT_TARGETED_OS_PRODUCT_TARGET_CONTRACT = (
    "saved_input_policy_product_window_target_lease_to_authorized_targeted_os_semantic_action_v0_1"
)
BOUNDED_REAL_MODE = "bounded_foreground_real"
BOUNDED_TARGETED_REAL_MODE = "bounded_exact_window_real"
BOUNDED_REAL_BACKEND = "bound_foreground_pyautogui"
BOUNDED_TARGETED_REAL_BACKEND = TARGETED_WIN32_MESSAGE_BACKEND

# DA0 keeps explicit finite bounds as runaway guards, but removes the old
# one-dispatch / 15-second prototype ceiling.  These are product-wide hard
# limits; Saved Blueprint policies may choose any smaller envelope.
DEFAULT_BOUNDED_MAX_DISPATCHES = 256
MAX_BOUNDED_DISPATCHES = 4096
DEFAULT_BOUNDED_TOTAL_DURATION_MS = 300_000
MAX_BOUNDED_TOTAL_DURATION_MS = 3_600_000
DEFAULT_BOUNDED_MAX_PRESS_MS = 1_000
MAX_BOUNDED_MAX_PRESS_MS = 10_000

class ExternalBoundedInputError(RuntimeError):
    pass


def _tuple_of_strings(value: Any) -> tuple[str, ...]:
    if value in (None, ""):
        return ()
    if not isinstance(value, (list, tuple, set)):
        raise ValueError("expected a list of strings")
    return tuple(str(item or "").strip().lower() for item in value if str(item or "").strip())


@dataclass(frozen=True)
class InputExecutionPolicy:
    policy_id: str
    # Historical load-only annotations.  They are intentionally not consulted
    # by modern product execution; explicit OutputTransport owns backend truth.
    mode: str
    backend: str
    window_binding_id: str
    target_role: str
    allowed_actions: tuple[str, ...]
    max_dispatches: int = DEFAULT_BOUNDED_MAX_DISPATCHES
    max_total_duration_ms: int = DEFAULT_BOUNDED_TOTAL_DURATION_MS
    max_press_ms: int = DEFAULT_BOUNDED_MAX_PRESS_MS
    require_foreground_activation: bool = True
    resource_revision: str = "rev-0001"
    schema: str = INPUT_EXECUTION_POLICY_SCHEMA

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "InputExecutionPolicy":
        data = dict(payload or {})
        schema = str(data.get("schema", data.get("schema_version", "")) or "")
        if schema != INPUT_EXECUTION_POLICY_SCHEMA:
            raise ValueError(f"input execution policy schema invalid: {schema!r}")
        policy = cls(
            policy_id=str(data.get("policy_id", "") or "").strip(),
            mode=str(data.get("mode", "") or "").strip().lower(),
            backend=str(data.get("backend", "") or "").strip(),
            window_binding_id=str(data.get("window_binding_id", "") or "").strip(),
            target_role=str(data.get("target_role", "") or "").strip().lower(),
            allowed_actions=_tuple_of_strings(data.get("allowed_actions")),
            max_dispatches=int(data.get("max_dispatches", DEFAULT_BOUNDED_MAX_DISPATCHES) or DEFAULT_BOUNDED_MAX_DISPATCHES),
            max_total_duration_ms=int(data.get("max_total_duration_ms", DEFAULT_BOUNDED_TOTAL_DURATION_MS) or DEFAULT_BOUNDED_TOTAL_DURATION_MS),
            max_press_ms=int(data.get("max_press_ms", DEFAULT_BOUNDED_MAX_PRESS_MS) or DEFAULT_BOUNDED_MAX_PRESS_MS),
            require_foreground_activation=bool(data.get("require_foreground_activation", False)),
            resource_revision=str(data.get("resource_revision", "rev-0001") or "rev-0001"),
            schema=schema,
        )
        policy.validate()
        return policy

    def validate(self) -> None:
        if not self.policy_id:
            raise ValueError("policy_id is required")
        # mode/backend are load-only historical annotations.  Modern backend,
        # foreground and actuation semantics come exclusively from the explicit
        # OutputTransport -> InputBackendDescriptorRegistry projection.
        if bool(self.window_binding_id) == bool(self.target_role):
            raise ValueError("exactly one of window_binding_id or target_role is required")
        if self.target_role and self.target_role != "primary":
            raise ValueError(f"unsupported product target_role: {self.target_role!r}")
        if not self.allowed_actions:
            raise ValueError("allowed_actions must not be empty")
        for action in self.allowed_actions:
            SemanticControlAction.parse(action)
        if not (1 <= self.max_dispatches <= MAX_BOUNDED_DISPATCHES):
            raise ValueError(
                f"max_dispatches must be within 1..{MAX_BOUNDED_DISPATCHES}"
            )
        if not (100 <= self.max_total_duration_ms <= MAX_BOUNDED_TOTAL_DURATION_MS):
            raise ValueError(
                "max_total_duration_ms must be within "
                f"100..{MAX_BOUNDED_TOTAL_DURATION_MS}"
            )
        if not (1 <= self.max_press_ms <= MAX_BOUNDED_MAX_PRESS_MS):
            raise ValueError(
                f"max_press_ms must be within 1..{MAX_BOUNDED_MAX_PRESS_MS}"
            )
        # require_foreground_activation is likewise historical annotation only.

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "policy_id": self.policy_id,
            "mode": self.mode,
            "backend": self.backend,
            "window_binding_id": self.window_binding_id,
            "target_role": self.target_role,
            "allowed_actions": list(self.allowed_actions),
            "max_dispatches": self.max_dispatches,
            "max_total_duration_ms": self.max_total_duration_ms,
            "max_press_ms": self.max_press_ms,
            "require_foreground_activation": self.require_foreground_activation,
            "resource_revision": self.resource_revision,
        }


@dataclass(frozen=True)
class ExternalBoundedInputAuthorization:
    authorization_id: str
    policy_id: str
    window_binding_id: str
    operator_confirmed: bool
    allowed_actions: tuple[str, ...]
    max_dispatches: int
    issued_at_ms: int
    expires_at_ms: int
    target_role: str = ""

    @classmethod
    def from_value(cls, value: Any) -> "ExternalBoundedInputAuthorization":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise ValueError("external input authorization must be an object")
        data = dict(value)
        auth = cls(
            authorization_id=str(data.get("authorization_id", "") or "").strip(),
            policy_id=str(data.get("policy_id", "") or "").strip(),
            window_binding_id=str(data.get("window_binding_id", "") or "").strip(),
            operator_confirmed=bool(data.get("operator_confirmed", False)),
            allowed_actions=_tuple_of_strings(data.get("allowed_actions")),
            max_dispatches=int(data.get("max_dispatches", 0) or 0),
            issued_at_ms=int(data.get("issued_at_ms", 0) or 0),
            expires_at_ms=int(data.get("expires_at_ms", 0) or 0),
            target_role=str(data.get("target_role", "") or "").strip().lower(),
        )
        if not auth.authorization_id:
            raise ValueError("authorization_id is required")
        return auth

    def validate_for(self, policy: InputExecutionPolicy, *, now_ms: int) -> None:
        if not self.operator_confirmed:
            raise ValueError("operator_confirmed must be true")
        if self.policy_id != policy.policy_id:
            raise ValueError("authorization policy_id mismatch")
        if self.window_binding_id != policy.window_binding_id:
            raise ValueError("authorization window_binding_id mismatch")
        if self.target_role != policy.target_role:
            raise ValueError("authorization target_role mismatch")
        if self.max_dispatches != policy.max_dispatches:
            raise ValueError("authorization max_dispatches mismatch")
        if self.issued_at_ms <= 0 or self.expires_at_ms <= self.issued_at_ms:
            raise ValueError("authorization time window invalid")
        if now_ms < self.issued_at_ms or now_ms > self.expires_at_ms:
            raise ValueError("authorization expired or not yet active")
        if set(self.allowed_actions) != set(policy.allowed_actions):
            raise ValueError("authorization allowed_actions mismatch")

    def to_dict(self) -> dict[str, Any]:
        return {
            "authorization_id": self.authorization_id,
            "policy_id": self.policy_id,
            "window_binding_id": self.window_binding_id,
            "target_role": self.target_role,
            "operator_confirmed": self.operator_confirmed,
            "allowed_actions": list(self.allowed_actions),
            "max_dispatches": self.max_dispatches,
            "issued_at_ms": self.issued_at_ms,
            "expires_at_ms": self.expires_at_ms,
        }


def _title_matches(title: str, *, mode: str, value: str) -> bool:
    actual = str(title or "").casefold()
    expected = str(value or "").casefold()
    if mode == "exact":
        return actual == expected
    if mode == "contains":
        return expected in actual
    if mode == "prefix":
        return actual.startswith(expected)
    if mode == "suffix":
        return actual.endswith(expected)
    return False


def _rect_dict(rect: Any) -> dict[str, int] | None:
    if rect is None:
        return None
    return {
        "left": int(getattr(rect, "left", 0) or 0),
        "top": int(getattr(rect, "top", 0) or 0),
        "right": int(getattr(rect, "right", 0) or 0),
        "bottom": int(getattr(rect, "bottom", 0) or 0),
    }


def window_info_snapshot(info: Any) -> dict[str, Any]:
    return {
        "hwnd": int(getattr(info, "hwnd", 0) or 0),
        "title": str(getattr(info, "title", "") or ""),
        "class_name": str(getattr(info, "class_name", "") or ""),
        "rect": _rect_dict(getattr(info, "rect", None)),
        "client_rect": _rect_dict(getattr(info, "client_rect", None)),
        "dpi": int(getattr(info, "dpi", 96) or 96),
    }


class BoundedExternalInputDriver:
    """Session-authorized bounded exact-target semantic input adapter.

    The driver is a capability consumed by SemanticActionExecutor. It owns no
    goal selection, no retry loop, no RuntimePlan construction and no window
    rebinding. The exact HWND resolved during product materialization is pinned
    for the whole run.  DA0 permits multiple dispatches inside one saved finite
    policy envelope; repeated human confirmation is not part of this runtime.
    """

    real_input = True

    def __init__(
        self,
        *,
        profile: GameControlProfile,
        policy: InputExecutionPolicy,
        authorization: ExternalBoundedInputAuthorization,
        window_service: Any,
        owner: str,
        input_service: Any | None = None,
        input_ownership: InputOwnership | None = None,
        now_ms: Callable[[], int],
        backend_id: str,
        backend_spec: Mapping[str, Any],
        output_transport_id: str,
        output_transport_settings: Mapping[str, Any] | None = None,
        window_binding: WindowBindingResource | None = None,
        resolved_window: Any | None = None,
        target_role: str = "",
        resolved_window_lease: ResolvedRuntimeWindowLease | None = None,
        window_target_lease_validator: Callable[[ResolvedRuntimeWindowLease], Any] | None = None,
    ) -> None:
        self.profile = profile
        self.policy = policy
        self.authorization = authorization
        self.window_binding = window_binding
        self.resolved_window = resolved_window
        self.target_role = str(target_role or "").strip().lower()
        self.resolved_window_lease = resolved_window_lease
        self.window_target_lease_validator = window_target_lease_validator
        self.window_service = window_service
        self.owner = str(owner or "external_bounded_input")
        self.input_service = input_service or InputService()
        self.now_ms = now_ms
        self.backend_id = str(backend_id or "").strip()
        self.output_transport_id = str(output_transport_id or "").strip()
        self.output_transport_settings = dict(output_transport_settings or {})
        self.backend_spec = dict(backend_spec or {})
        if not self.backend_id or not self.output_transport_id or not self.backend_spec:
            raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_OUTPUT_TRANSPORT_REQUIRED")
        if str(self.backend_spec.get("backend_id", "") or "") != self.backend_id:
            raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_BACKEND_DESCRIPTOR_IDENTITY_MISMATCH")
        if bool(self.backend_spec.get("dry_run", True)):
            raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_REAL_BACKEND_REQUIRED")
        if not bool(self.backend_spec.get("supports_keyboard", False)):
            raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_KEYBOARD_BACKEND_REQUIRED")
        if not bool(self.backend_spec.get("supports_window_handle", False)):
            raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_EXACT_WINDOW_BACKEND_REQUIRED")
        if str(self.backend_spec.get("actuation_target_scope", "") or "") != "exact_window":
            raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_EXACT_WINDOW_SCOPE_REQUIRED")

        # OutputTransport + the canonical descriptor registry are the only
        # transport-semantic authority.  The policy below owns only action and
        # budget constraints.
        self.requires_foreground = bool(self.backend_spec.get("requires_foreground", False))
        self.foreground_policy = str(self.backend_spec.get("foreground_policy", "none") or "none")
        self.requires_foreground_activation = bool(
            self.backend_spec.get("requires_foreground_activation", False)
        )
        self.background = bool(self.backend_spec.get("background", False))
        self.authority_class = str(
            self.backend_spec.get("actuation_authority_class", "") or ""
        )
        if self.authority_class not in {"foreground_physical", "targeted_os"}:
            raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_ACTUATION_AUTHORITY_UNSUPPORTED")
        if self.requires_foreground_activation and not self.requires_foreground:
            raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_FOREGROUND_DESCRIPTOR_CONTRACT_MISMATCH")
        if self.authority_class == "targeted_os":
            if self.requires_foreground or not self.background:
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_TARGETED_OS_BACKEND_CONTRACT_MISMATCH")
        elif not self.requires_foreground or self.background:
            raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_FOREGROUND_BACKEND_CONTRACT_MISMATCH")
        self.started_at_ms = int(now_ms())
        self.deadline_ms = min(
            self.started_at_ms + policy.max_total_duration_ms,
            authorization.expires_at_ms,
        )
        self.ownership = input_ownership or InputOwnership()
        self.dispatch_count = 0
        self._receipts: list[dict[str, Any]] = []
        self._physical_keys_down: set[str] = set()
        authorization.validate_for(policy, now_ms=self.started_at_ms)
        product_target = bool(self.target_role)
        if product_target:
            if self.target_role != policy.target_role:
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_TARGET_ROLE_MISMATCH")
            if self.window_binding is not None or self.resolved_window is not None:
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_TARGET_AUTHORITY_AMBIGUOUS")
            if not isinstance(self.resolved_window_lease, ResolvedRuntimeWindowLease):
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_LEASE_REQUIRED")
            if self.window_target_lease_validator is None:
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_VALIDATOR_REQUIRED")
        else:
            if self.window_binding is None or self.resolved_window is None:
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_WINDOW_BINDING_REQUIRED")
            if self.window_binding.binding_id != policy.window_binding_id:
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_WINDOW_BINDING_MISMATCH")
            if self.resolved_window_lease is not None or self.window_target_lease_validator is not None:
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_TARGET_AUTHORITY_AMBIGUOUS")
        self._validate_profile_bindings()
        self._require_exact_window()

    def _validate_profile_bindings(self) -> None:
        for action in self.policy.allowed_actions:
            binding = self.profile.resolve(action)
            if binding.device_type != "keyboard":
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_KEYBOARD_ONLY")
            if binding.action_mode != "press" or binding.release_policy != "after_press":
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_ATOMIC_PRESS_ONLY")
            if binding.modifiers:
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_MODIFIERS_NOT_ADMITTED")

    @property
    def receipts(self) -> list[dict[str, Any]]:
        return list(self._receipts)

    @property
    def input_clean(self) -> bool:
        return self.ownership.clean and not self._physical_keys_down

    @property
    def contract(self) -> str:
        if self.authority_class == "targeted_os":
            return (
                EXTERNAL_BOUNDED_INPUT_TARGETED_OS_PRODUCT_TARGET_CONTRACT
                if self.target_role
                else EXTERNAL_BOUNDED_INPUT_TARGETED_OS_CONTRACT
            )
        return (
            EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_CONTRACT
            if self.target_role
            else EXTERNAL_BOUNDED_INPUT_CONTRACT
        )

    def _require_exact_window(self) -> Any:
        if self.target_role:
            lease = self.resolved_window_lease
            validator = self.window_target_lease_validator
            if not isinstance(lease, ResolvedRuntimeWindowLease) or validator is None:
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_LEASE_REQUIRED")
            try:
                current = validator(lease)
            except ProductWindowTargetError as exc:
                raise ExternalBoundedInputError(
                    f"EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_LEASE_INVALID:{exc.code}:{exc.detail}"
                ) from exc
            except Exception as exc:
                raise ExternalBoundedInputError(
                    f"EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_LEASE_INVALID:{type(exc).__name__}:{exc}"
                ) from exc
            hwnd = int(getattr(current, "hwnd", 0) or 0)
            if hwnd != int(lease.resolved_hwnd):
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_IDENTITY_MISMATCH")
        else:
            hwnd = int(getattr(self.resolved_window, "hwnd", 0) or 0)
            if not hwnd:
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_WINDOW_MISSING")
            current = self.window_service.window_info(hwnd) if hasattr(self.window_service, "window_info") else None
            if current is None:
                windows = list(self.window_service.list_windows(include_noise=True))
                current = next((item for item in windows if int(getattr(item, "hwnd", 0) or 0) == hwnd), None)
            if current is None:
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_PINNED_WINDOW_DESTROYED")
            assert self.window_binding is not None
            if not _title_matches(
                getattr(current, "title", ""),
                mode=self.window_binding.title_mode,
                value=self.window_binding.title_value,
            ):
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_PINNED_WINDOW_IDENTITY_CHANGED")
            expected_class = self.window_binding.window_class
            if expected_class and str(getattr(current, "class_name", "") or "").casefold() != expected_class.casefold():
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_PINNED_WINDOW_IDENTITY_CHANGED")
        if self.requires_foreground and hasattr(self.window_service, "is_window_minimized") and self.window_service.is_window_minimized(hwnd):
            raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_WINDOW_MINIMIZED")
        client_rect = getattr(current, "client_rect", None)
        if client_rect is None or int(getattr(client_rect, "width", 0) or 0) <= 0 or int(getattr(client_rect, "height", 0) or 0) <= 0:
            raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_WINDOW_GEOMETRY_UNUSABLE")
        return current

    def _record(
        self,
        binding: ControlBinding,
        *,
        ok: bool,
        reason: str,
        result: InputResult | None = None,
    ) -> None:
        self._receipts.append(
            {
                "schema": EXTERNAL_BOUNDED_INPUT_SCHEMA,
                "contract": self.contract,
                "authorization_id": self.authorization.authorization_id,
                "policy_id": self.policy.policy_id,
                "window_binding_id": self.window_binding.binding_id if self.window_binding is not None else "",
                "target_role": self.target_role,
                "product_window_target_profile_id": getattr(self.resolved_window_lease, "profile_id", ""),
                "product_window_target_lease_id": getattr(self.resolved_window_lease, "lease_id", ""),
                "product_binding_generation": int(getattr(self.resolved_window_lease, "binding_generation", 0) or 0),
                "product_window_generation": int(getattr(self.resolved_window_lease, "window_generation", 0) or 0),
                "semantic_action": binding.semantic_action.value,
                "physical_key": binding.binding,
                "ok": bool(ok),
                "reason": str(reason),
                "dispatch_count": self.dispatch_count,
                "real_input": bool(result is not None and result.ok and not result.dry_run),
                "input_result": result.to_dict() if isinstance(result, InputResult) else {},
            }
        )

    def pulse(self, action: SemanticControlAction, duration_ms: int) -> bool:
        semantic = SemanticControlAction.parse(action)
        binding = self.profile.resolve(semantic)
        now = int(self.now_ms())
        if semantic.value not in self.policy.allowed_actions:
            self._record(binding, ok=False, reason="semantic_action_not_authorized")
            return False
        if self.dispatch_count >= self.policy.max_dispatches:
            self._record(binding, ok=False, reason="dispatch_budget_exhausted")
            return False
        if now > self.deadline_ms:
            self._record(binding, ok=False, reason="authorization_window_expired")
            return False
        if int(duration_ms) > self.policy.max_press_ms:
            self._record(binding, ok=False, reason="press_duration_exceeds_policy")
            return False
        try:
            current = self._require_exact_window()
        except ExternalBoundedInputError as exc:
            self._record(binding, ok=False, reason=str(exc))
            return False
        if not self.ownership.acquire(self.owner):
            self._record(binding, ok=False, reason="input_ownership_rejected")
            return False
        self.dispatch_count += 1
        result: InputResult | None = None
        ok = False
        try:
            request = InputRequest(
                action="key_press",
                backend=self.backend_id,
                key=binding.binding,
                hwnd=int(getattr(current, "hwnd", 0) or 0),
                window_title=str(getattr(current, "title", "") or ""),
                duration=max(0, int(duration_ms)) / 1000.0,
                metadata={
                    "semantic_action": semantic.value,
                    "game_control_profile_id": self.profile.profile_id,
                    "input_owner": self.owner,
                    "external_bounded_input": True,
                    "authorization_id": self.authorization.authorization_id,
                    "policy_id": self.policy.policy_id,
                    "real_input_confirmed": True,
                    "require_foreground_activation": bool(self.requires_foreground_activation),
                    "foreground_policy": self.foreground_policy,
                    "output_transport_id": self.output_transport_id,
                    "output_transport_settings": dict(self.output_transport_settings),
                    "bound_window": window_info_snapshot(current),
                    "product_window_target_role": self.target_role,
                    "product_window_target_profile_id": getattr(self.resolved_window_lease, "profile_id", ""),
                    "product_window_target_lease_id": getattr(self.resolved_window_lease, "lease_id", ""),
                    "product_binding_generation": int(getattr(self.resolved_window_lease, "binding_generation", 0) or 0),
                    "product_window_generation": int(getattr(self.resolved_window_lease, "window_generation", 0) or 0),
                },
            )
            raw = self.input_service.execute(request)
            if isinstance(raw, InputResult):
                result = raw
            elif isinstance(raw, Mapping):
                allowed = set(InputResult.__dataclass_fields__)
                result = InputResult(**{key: value for key, value in dict(raw).items() if key in allowed})
            else:
                raise TypeError(f"InputService.execute returned unsupported value: {type(raw).__name__}")
            ok = bool(
                result.ok
                and not result.dry_run
                and str(result.backend or "") == self.backend_id
                and int(result.hwnd or 0) == int(getattr(current, "hwnd", 0) or 0)
                and bool(result.safety_confirmed)
                and bool(result.real_input_enabled)
            )
            if self.requires_foreground:
                ok = bool(ok and result.foreground_activated)
            if self.authority_class == "targeted_os":
                ok = bool(ok and result.background and not result.requires_foreground)
            failure_reason = result.error or "real_dispatch_result_failed_safety_contract"
            self._record(binding, ok=ok, reason="real_dispatch_succeeded" if ok else failure_reason, result=result)
        except Exception as exc:
            self._record(binding, ok=False, reason=f"input_service_error:{type(exc).__name__}:{exc}", result=result)
            ok = False
        finally:
            self.ownership.release_owner(self.owner, "external_bounded_input_terminal")
        return bool(ok and self.input_clean)

    def release_all(self, reason: str) -> bool:
        # V4.250 admits atomic key_press only, so no physical key may remain held.
        self._physical_keys_down.clear()
        self.ownership.release_all(reason)
        return self.input_clean

    def summary(self) -> dict[str, Any]:
        return {
            "schema": EXTERNAL_BOUNDED_INPUT_SCHEMA,
            "contract": self.contract,
            "policy": self.policy.to_dict(),
            "authorization": self.authorization.to_dict(),
            "window_binding": self.window_binding.to_compiled_dict() if self.window_binding is not None else {},
            "target_role": self.target_role,
            "resolved_window": window_info_snapshot(self.resolved_window) if self.resolved_window is not None else {},
            "product_window_target_lease": (
                self.resolved_window_lease.to_dict()
                if isinstance(self.resolved_window_lease, ResolvedRuntimeWindowLease)
                else {}
            ),
            "product_window_target_authority_consumed": isinstance(
                self.resolved_window_lease, ResolvedRuntimeWindowLease
            ),
            "dispatch_count": self.dispatch_count,
            "dispatch_budget": self.policy.max_dispatches,
            "receipt_count": len(self._receipts),
            "last_receipt": dict(self._receipts[-1]) if self._receipts else {},
            "deadline_ms": self.deadline_ms,
            "input_clean": self.input_clean,
            "real_input": True,
            "session_live_permission_required": True,
            "repeated_operator_confirmation_required": False,
            "finite_runaway_guard": True,
            "foreground_only": bool(self.requires_foreground),
            "background_targeted": bool(self.authority_class == "targeted_os"),
            "backend_id": self.backend_id,
            "output_transport_id": self.output_transport_id,
            "foreground_policy": self.foreground_policy,
            "requires_foreground_activation": bool(self.requires_foreground_activation),
            "actuation_authority_class": self.authority_class,
            "silent_rebind": False,
            "backend_auto_select": False,
            "fallback": False,
        }


__all__ = [
    "BOUNDED_REAL_BACKEND",
    "BOUNDED_REAL_MODE",
    "BOUNDED_TARGETED_REAL_BACKEND",
    "BOUNDED_TARGETED_REAL_MODE",
    "DEFAULT_BOUNDED_MAX_DISPATCHES",
    "MAX_BOUNDED_DISPATCHES",
    "DEFAULT_BOUNDED_TOTAL_DURATION_MS",
    "MAX_BOUNDED_TOTAL_DURATION_MS",
    "DEFAULT_BOUNDED_MAX_PRESS_MS",
    "MAX_BOUNDED_MAX_PRESS_MS",
    "EXTERNAL_BOUNDED_INPUT_CONTRACT",
    "EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_CONTRACT",
    "EXTERNAL_BOUNDED_INPUT_SCHEMA",
    "INPUT_EXECUTION_POLICY_RESOURCE_TYPE",
    "INPUT_EXECUTION_POLICY_SCHEMA",
    "BoundedExternalInputDriver",
    "ExternalBoundedInputAuthorization",
    "ExternalBoundedInputError",
    "InputExecutionPolicy",
    "window_info_snapshot",
]
