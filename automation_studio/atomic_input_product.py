from __future__ import annotations

from copy import deepcopy
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from automation_studio.input_ownership import InputOwnership
from automation_studio.io_transport_resources import (
    OutputTransportResource,
    preflight_output_transport,
)
from automation_studio.product_window_target_binding import (
    ProductWindowTargetError,
    ResolvedRuntimeWindowLease,
)
from automation_studio.runtime_plan.runner import RuntimeInputResult
from automation_studio.services.input_service import InputRequest, InputResult, InputService


ATOMIC_INPUT_PRODUCT_SCHEMA = "atomic_input_product_v0_1"
ATOMIC_INPUT_PRODUCT_CONTRACT = (
    "operator_approved_single_atomic_keypress_product_window_target_lease_to_unique_runner_input_executor_v0_1"
)
ATOMIC_INPUT_AUTHORIZATION_SCHEMA = "atomic_input_authorization_v0_1"
ATOMIC_INPUT_AUTHORIZATION_CONTRACT = (
    "run_scoped_operator_confirmed_exact_saved_atomic_keypress_one_dispatch_v0_1"
)
ATOMIC_INPUT_TARGET_ROLE = "primary"
ATOMIC_INPUT_EXECUTOR_REQUIRED = "REAL_INPUT_EXECUTOR_REQUIRED"


class AtomicInputProductError(RuntimeError):
    pass


@dataclass(frozen=True)
class AtomicInputAuthorization:
    authorization_id: str
    run_id: str
    node_id: str
    key: str
    target_role: str
    max_dispatches: int
    max_press_ms: int
    issued_at_ms: int
    expires_at_ms: int
    operator_confirmed: bool = True
    schema: str = ATOMIC_INPUT_AUTHORIZATION_SCHEMA
    contract: str = ATOMIC_INPUT_AUTHORIZATION_CONTRACT

    @classmethod
    def from_value(cls, value: Any) -> "AtomicInputAuthorization":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise ValueError("atomic input authorization must be an object")
        data = dict(value)
        auth = cls(
            authorization_id=str(data.get("authorization_id", "") or "").strip(),
            run_id=str(data.get("run_id", "") or "").strip(),
            node_id=str(data.get("node_id", "") or "").strip(),
            key=str(data.get("key", "") or "").strip().lower(),
            target_role=str(data.get("target_role", "") or "").strip().lower(),
            max_dispatches=int(data.get("max_dispatches", 0) or 0),
            max_press_ms=int(data.get("max_press_ms", 0) or 0),
            issued_at_ms=int(data.get("issued_at_ms", 0) or 0),
            expires_at_ms=int(data.get("expires_at_ms", 0) or 0),
            operator_confirmed=bool(data.get("operator_confirmed", False)),
            schema=str(data.get("schema", ATOMIC_INPUT_AUTHORIZATION_SCHEMA) or ATOMIC_INPUT_AUTHORIZATION_SCHEMA),
            contract=str(data.get("contract", ATOMIC_INPUT_AUTHORIZATION_CONTRACT) or ATOMIC_INPUT_AUTHORIZATION_CONTRACT),
        )
        auth.validate(now_ms=None)
        return auth

    def validate(self, *, now_ms: int | None) -> None:
        if self.schema != ATOMIC_INPUT_AUTHORIZATION_SCHEMA or self.contract != ATOMIC_INPUT_AUTHORIZATION_CONTRACT:
            raise ValueError("atomic input authorization schema/contract mismatch")
        if not self.authorization_id or not self.run_id or not self.node_id:
            raise ValueError("atomic input authorization identity is incomplete")
        if not self.operator_confirmed:
            raise ValueError("operator confirmation is required")
        if not self.key:
            raise ValueError("authorized key is required")
        if self.target_role != ATOMIC_INPUT_TARGET_ROLE:
            raise ValueError("atomic input authorization requires primary target role")
        if self.max_dispatches != 1:
            raise ValueError("atomic input authorization requires exactly one dispatch")
        if not (1 <= int(self.max_press_ms) <= 250):
            raise ValueError("max_press_ms must be within 1..250")
        if self.issued_at_ms <= 0 or self.expires_at_ms <= self.issued_at_ms:
            raise ValueError("atomic input authorization time window is invalid")
        if now_ms is not None and not (self.issued_at_ms <= int(now_ms) <= self.expires_at_ms):
            raise ValueError("atomic input authorization expired or not yet active")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "authorization_id": self.authorization_id,
            "run_id": self.run_id,
            "node_id": self.node_id,
            "key": self.key,
            "target_role": self.target_role,
            "max_dispatches": int(self.max_dispatches),
            "max_press_ms": int(self.max_press_ms),
            "issued_at_ms": int(self.issued_at_ms),
            "expires_at_ms": int(self.expires_at_ms),
            "operator_confirmed": bool(self.operator_confirmed),
        }


def _atomic_keypress_nodes(plan: Any) -> list[Any]:
    return [
        node
        for node in list(getattr(plan, "nodes", []) or [])
        if str(getattr(node, "op", "") or "") == "key_press"
        and str(getattr(node, "spec", "") or "") == "input.key_press"
        and bool(getattr(node, "enabled", True))
    ]


def _all_physical_input_nodes(plan: Any) -> list[Any]:
    physical_ops = {
        "key_press", "key_down", "key_up", "hotkey", "key_sequence", "type_text", "mouse_move_relative",
        "mouse_move", "mouse_click", "mouse_down", "mouse_up", "mouse_double_click",
        "mouse_press", "mouse_drag", "mouse_scroll", "click_target", "move_to_target",
        "click_target_adv", "double_click_target", "press_target", "drag_target", "scroll_target",
    }
    return [
        node
        for node in list(getattr(plan, "nodes", []) or [])
        if str(getattr(node, "op", "") or "") in physical_ops and bool(getattr(node, "enabled", True))
    ]


def is_exact_atomic_keypress_compatible_plan(plan: Any) -> bool:
    """Return whether *plan* matches the existing atomic real-input product.

    This is the single structural predicate shared by application-level live
    admission and the run-scoped atomic authorization builder.  It intentionally
    inspects the *compiled RuntimePlan* rather than Saved-Blueprint surface shape,
    so canonical SubBlueprint composition and any other standard compiler
    normalization cannot make the front admission disagree with the later
    unique-Runner authorization gate.
    """

    physical = _all_physical_input_nodes(plan)
    atomic = _atomic_keypress_nodes(plan)
    if len(physical) != 1 or len(atomic) != 1:
        return False
    params = dict(getattr(atomic[0], "params", {}) or {})
    key = str(params.get("key", "") or "").strip().lower()
    if not key:
        return False
    try:
        duration_ms = int(round(max(0.0, float(params.get("duration", 0.0) or 0.0)) * 1000.0))
    except (TypeError, ValueError):
        return False
    return duration_ms <= 120


def build_atomic_input_authorization_for_plan(
    plan: Any,
    *,
    run_id: str,
    operator_confirmed: bool,
    now_ms: int | None = None,
    real_input_requested: bool | None = None,
) -> AtomicInputAuthorization | None:
    """Create the strict run-scoped permission for the legacy-normal atomic path.

    This is intentionally *not* target identity and not a new execution path.
    It only admits one exact authored ``input.key_press`` for one canonical run.
    Blueprints that already carry a richer saved input policy continue using the
    existing Generic/Supervised products instead of this compatibility product.
    """

    if not operator_confirmed:
        return None
    if real_input_requested is None:
        real_input_requested = bool(dict(getattr(plan, "settings", {}) or {}).get("real_input", False))
    if not bool(real_input_requested):
        return None
    if not is_exact_atomic_keypress_compatible_plan(plan):
        return None
    node = _atomic_keypress_nodes(plan)[0]
    params = dict(getattr(node, "params", {}) or {})
    key = str(params.get("key", "") or "").strip().lower()
    if not key:
        return None
    try:
        duration_ms = int(round(max(0.0, float(params.get("duration", 0.0) or 0.0)) * 1000.0))
    except (TypeError, ValueError):
        return None
    if duration_ms > 120:
        return None
    issued = int(now_ms if now_ms is not None else time.monotonic() * 1000)
    return AtomicInputAuthorization(
        authorization_id=f"atomic_app_auth_{uuid.uuid4().hex[:16]}",
        run_id=str(run_id or ""),
        node_id=str(getattr(node, "id", "") or ""),
        key=key,
        target_role=ATOMIC_INPUT_TARGET_ROLE,
        max_dispatches=1,
        max_press_ms=120,
        issued_at_ms=issued,
        expires_at_ms=issued + 30_000,
        operator_confirmed=True,
    )


@dataclass
class AtomicInputProductRuntime:
    authorization: AtomicInputAuthorization
    input_service: Any
    input_window_service: Any
    lease: ResolvedRuntimeWindowLease
    lease_validator: Callable[[ResolvedRuntimeWindowLease], Any]
    now_ms: Callable[[], int]
    backend_id: str
    output_transport_id: str = ""
    output_transport_settings: dict[str, Any] = field(default_factory=dict)
    requires_foreground: bool = True
    foreground_policy: str = "none"
    requires_foreground_activation: bool = False
    background: bool = False
    risk_level: str = "unknown"
    ownership: InputOwnership = field(default_factory=InputOwnership)
    dispatch_count: int = 0
    receipts: list[dict[str, Any]] = field(default_factory=list)
    closed: bool = False
    terminal_input_release_confirmed: bool = True

    @property
    def real_input(self) -> bool:
        return True

    @property
    def input_clean(self) -> bool:
        return self.ownership.clean

    def _current_window(self) -> Any:
        try:
            current = self.lease_validator(self.lease)
        except ProductWindowTargetError as exc:
            raise AtomicInputProductError(
                f"ATOMIC_INPUT_PRODUCT_TARGET_LEASE_INVALID:{exc.code}:{exc.detail}"
            ) from exc
        except Exception as exc:
            raise AtomicInputProductError(
                f"ATOMIC_INPUT_PRODUCT_TARGET_LEASE_INVALID:{type(exc).__name__}:{exc}"
            ) from exc
        if int(getattr(current, "hwnd", 0) or 0) != int(self.lease.resolved_hwnd):
            raise AtomicInputProductError("ATOMIC_INPUT_PRODUCT_TARGET_IDENTITY_MISMATCH")
        if int(getattr(current, "process_id", 0) or 0) != int(self.lease.process_id):
            raise AtomicInputProductError("ATOMIC_INPUT_PRODUCT_TARGET_PROCESS_MISMATCH")
        if hasattr(self.input_window_service, "is_window_minimized") and self.input_window_service.is_window_minimized(int(self.lease.resolved_hwnd)):
            raise AtomicInputProductError("ATOMIC_INPUT_PRODUCT_WINDOW_MINIMIZED")
        client_rect = getattr(current, "client_rect", None)
        if client_rect is None or int(getattr(client_rect, "width", 0) or 0) <= 0 or int(getattr(client_rect, "height", 0) or 0) <= 0:
            raise AtomicInputProductError("ATOMIC_INPUT_PRODUCT_WINDOW_GEOMETRY_UNUSABLE")
        return current

    def execute(self, node: Any, _plan: Any, _recognition_results: Mapping[str, Any] | None = None) -> RuntimeInputResult:
        params = dict(getattr(node, "params", {}) or {})
        action = str(getattr(node, "op", "") or "")
        node_id = str(getattr(node, "id", "") or "")
        key = str(params.get("key", "") or "").strip().lower()
        try:
            duration_seconds = max(0.0, float(params.get("duration", 0.0) or 0.0))
        except (TypeError, ValueError):
            duration_seconds = 0.0
        duration_ms = int(round(duration_seconds * 1000.0))

        reason = ""
        current = None
        result: InputResult | None = None
        now = int(self.now_ms())
        try:
            self.authorization.validate(now_ms=now)
        except Exception as exc:
            reason = f"ATOMIC_INPUT_PRODUCT_AUTHORIZATION_INVALID:{type(exc).__name__}:{exc}"
        if not reason and action != "key_press":
            reason = "ATOMIC_INPUT_PRODUCT_ACTION_NOT_AUTHORIZED"
        if not reason and node_id != self.authorization.node_id:
            reason = "ATOMIC_INPUT_PRODUCT_NODE_IDENTITY_MISMATCH"
        if not reason and key != self.authorization.key:
            reason = "ATOMIC_INPUT_PRODUCT_KEY_NOT_AUTHORIZED"
        if not reason and duration_ms > int(self.authorization.max_press_ms):
            reason = "ATOMIC_INPUT_PRODUCT_PRESS_DURATION_EXCEEDS_AUTHORIZATION"
        if not reason and self.dispatch_count >= int(self.authorization.max_dispatches):
            reason = "ATOMIC_INPUT_PRODUCT_DISPATCH_BUDGET_EXHAUSTED"
        if not reason:
            try:
                current = self._current_window()
            except AtomicInputProductError as exc:
                reason = str(exc)

        owner = f"atomic_input_product:{self.authorization.run_id}:{self.authorization.node_id}"
        acquired = False
        if not reason:
            acquired = bool(self.ownership.acquire(owner))
            if not acquired:
                reason = "ATOMIC_INPUT_PRODUCT_INPUT_OWNERSHIP_REJECTED"

        ok = False
        input_service_entered = False
        try:
            if not reason:
                # Revalidate immediately before the irreversible backend call.
                current = self._current_window()
                self.dispatch_count += 1
                dispatch_id = f"atomic_dispatch_{uuid.uuid4().hex[:16]}"
                request = InputRequest(
                    action="key_press",
                    backend=self.backend_id,
                    key=key,
                    duration=duration_seconds,
                    coordinate_space="window_client",
                    target_mode="product_window_target_atomic_keypress",
                    hwnd=int(getattr(current, "hwnd", 0) or 0),
                    window_title=str(getattr(current, "title", "") or ""),
                    metadata={
                        "atomic_input_product": True,
                        "atomic_input_authorization_id": self.authorization.authorization_id,
                        "atomic_input_run_id": self.authorization.run_id,
                        "atomic_input_node_id": self.authorization.node_id,
                        "dispatch_id": dispatch_id,
                        "input_dispatch_id": dispatch_id,
                        "output_transport_id": self.output_transport_id,
                        "output_transport_settings": deepcopy(self.output_transport_settings),
                        "input_owner": owner,
                        "real_input_confirmed": True,
                        "requires_foreground": bool(self.requires_foreground),
                        "foreground_policy": self.foreground_policy,
                        "require_foreground_activation": bool(
                            self.requires_foreground_activation
                        ),
                        **(
                            {
                                "require_exact_foreground_hwnd": int(
                                    getattr(current, "hwnd", 0) or 0
                                )
                            }
                            if self.requires_foreground
                            else {}
                        ),
                        "product_window_target_role": ATOMIC_INPUT_TARGET_ROLE,
                        "product_window_target_profile_id": self.lease.profile_id,
                        "product_window_target_lease_id": self.lease.lease_id,
                        "product_binding_generation": int(self.lease.binding_generation),
                        "product_window_generation": int(self.lease.window_generation),
                        "bound_window": {
                            "hwnd": int(getattr(current, "hwnd", 0) or 0),
                            "title": str(getattr(current, "title", "") or ""),
                            "class_name": str(getattr(current, "class_name", "") or ""),
                            "process_id": int(getattr(current, "process_id", 0) or 0),
                        },
                    },
                    safety_confirmed=True,
                    real_input_enabled=True,
                    requires_foreground=bool(self.requires_foreground),
                )
                input_service_entered = True
                raw = self.input_service.execute(request)
                if isinstance(raw, InputResult):
                    result = raw
                elif isinstance(raw, Mapping):
                    allowed = set(InputResult.__dataclass_fields__)
                    result = InputResult(**{k: v for k, v in dict(raw).items() if k in allowed})
                else:
                    raise TypeError(f"InputService.execute returned unsupported value: {type(raw).__name__}")
                release_evidence = dict(result.metadata.get("key_press_release", {}) or {})
                if release_evidence:
                    if release_evidence.get("down_accepted") and not release_evidence.get("up_confirmed"):
                        self.terminal_input_release_confirmed = False
                elif not result.ok:
                    # An issued call without release evidence cannot attest release.
                    lifecycle = dict(result.metadata.get("output_dispatch_lifecycle", {}) or {})
                    if lifecycle.get("issued_at_monotonic") is not None:
                        self.terminal_input_release_confirmed = False
                ok = bool(
                    result.ok
                    and not result.dry_run
                    and str(result.backend or "") == self.backend_id
                    and int(result.hwnd or 0) == int(getattr(current, "hwnd", 0) or 0)
                    and (
                        bool(result.foreground_activated)
                        if self.requires_foreground
                        else True
                    )
                    and bool(result.safety_confirmed)
                    and bool(result.real_input_enabled)
                )
                if not ok:
                    reason = result.error or "ATOMIC_INPUT_PRODUCT_REAL_DISPATCH_SAFETY_CONTRACT_FAILED"
        except Exception as exc:
            ok = False
            reason = f"ATOMIC_INPUT_PRODUCT_INPUT_SERVICE_ERROR:{type(exc).__name__}:{exc}"
            if input_service_entered:
                self.terminal_input_release_confirmed = False
        except BaseException:
            # Interrupted calls may have accepted DOWN without returning a receipt.
            if input_service_entered:
                self.terminal_input_release_confirmed = False
            raise
        finally:
            if acquired:
                self.ownership.release_owner(owner, "atomic_input_product_terminal")

        if isinstance(result, InputResult):
            payload = result.to_dict()
        else:
            payload = {
                "schema_version": "input_result_v0",
                "ok": False,
                "action": action,
                "backend": self.backend_id,
                "target_mode": "product_window_target_atomic_keypress",
                "coordinate_space": "window_client",
                "requested_xy": None,
                "resolved_xy": None,
                "button": "",
                "key": key,
                "hwnd": int(self.lease.resolved_hwnd),
                "window_title": self.lease.current_title,
                "dry_run": False,
                "background": bool(self.background),
                "cursor_seized": False,
                "requires_foreground": bool(self.requires_foreground),
                "foreground_activated": False,
                "real_input_enabled": False,
                "safety_confirmed": True,
                "risk_level": self.risk_level,
                "error": reason,
                "metadata": {},
            }
        metadata = payload.setdefault("metadata", {})
        metadata.update({
            "atomic_input_product": True,
            "atomic_input_authorization_id": self.authorization.authorization_id,
            "product_window_target_role": ATOMIC_INPUT_TARGET_ROLE,
            "product_window_target_profile_id": self.lease.profile_id,
            "product_window_target_lease_id": self.lease.lease_id,
            "product_binding_generation": int(self.lease.binding_generation),
            "product_window_generation": int(self.lease.window_generation),
            "dispatch_count": int(self.dispatch_count),
            "dispatch_budget": int(self.authorization.max_dispatches),
            "input_ownership_clean": self.input_clean,
            "terminal_input_release_confirmed": bool(self.terminal_input_release_confirmed),
        })
        receipt = {
            "schema": ATOMIC_INPUT_PRODUCT_SCHEMA,
            "contract": ATOMIC_INPUT_PRODUCT_CONTRACT,
            "ok": bool(ok),
            "reason": "real_dispatch_succeeded" if ok else str(reason),
            "action": action,
            "key": key,
            "dispatch_count": int(self.dispatch_count),
            "dispatch_budget": int(self.authorization.max_dispatches),
            "real_input": bool(ok),
            "input_result": dict(payload),
        }
        self.receipts.append(receipt)
        return RuntimeInputResult(ok=bool(ok), detail=receipt["reason"], input_result=payload)

    def release_all(self, reason: str) -> bool:
        self.ownership.release_all(reason)
        # Logical cleanup must not erase an earlier unmatched accepted DOWN.
        return bool(self.input_clean and self.terminal_input_release_confirmed)

    def close(self) -> None:
        if self.closed:
            return
        self.terminal_input_release_confirmed = bool(self.release_all("atomic_input_product_close"))
        self.closed = True

    def summary(self) -> dict[str, Any]:
        last_receipt = deepcopy(self.receipts[-1]) if self.receipts else {}
        last_input_result = (
            deepcopy(dict(last_receipt.get("input_result", {}) or {}))
            if last_receipt
            else {}
        )
        return {
            "schema": ATOMIC_INPUT_PRODUCT_SCHEMA,
            "contract": ATOMIC_INPUT_PRODUCT_CONTRACT,
            "authorization": self.authorization.to_dict(),
            "target_role": ATOMIC_INPUT_TARGET_ROLE,
            "product_window_target_lease": self.lease.to_dict(),
            "product_window_target_authority_consumed": True,
            "dispatch_count": int(self.dispatch_count),
            "receipt_count": len(self.receipts),
            "last_receipt": last_receipt,
            "last_input_result": last_input_result,
            "real_input": True,
            "dry_run": False,
            "backend_id": self.backend_id,
            "foreground_policy": self.foreground_policy,
            "requires_foreground_activation": bool(
                self.requires_foreground_activation
            ),
            "risk_level": self.risk_level,
            "output_transport_id": self.output_transport_id,
            "output_transport_settings": deepcopy(self.output_transport_settings),
            "input_clean": self.input_clean,
            "terminal_input_release_confirmed": bool(self.terminal_input_release_confirmed),
            "closed": self.closed,
            "unique_runner": True,
            "second_runner": False,
            "binding_grants_permission": False,
        }


def materialize_atomic_input_product(
    plan: Any,
    *,
    input_service: Any | None = None,
    existing_input_executor: Callable[..., Any] | None = None,
    atomic_input_authorization: Any | None = None,
    input_window_service: Any | None = None,
    window_target_lease_provider: Callable[[str], ResolvedRuntimeWindowLease] | None = None,
    window_target_lease_validator: Callable[[ResolvedRuntimeWindowLease], Any] | None = None,
    now_ms: Callable[[], int] | None = None,
    input_ownership: InputOwnership | None = None,
    input_ownership_resolver: Callable[[str, str, bool], InputOwnership] | None = None,
) -> AtomicInputProductRuntime | None:
    settings = dict(getattr(plan, "settings", {}) or {})
    if not bool(settings.get("real_input", False)):
        return None
    atomic_nodes = _atomic_keypress_nodes(plan)
    if not atomic_nodes:
        return None
    # No run-scoped atomic authorization means this plan belongs to another
    # input product (for example supervised broad-desktop I/O) or must be
    # rejected later by the unique Runner's real-input fail-closed guard.
    # Do not preempt those richer products merely because an atomic node exists.
    if atomic_input_authorization is None:
        return None
    if existing_input_executor is not None:
        raise AtomicInputProductError("ATOMIC_INPUT_PRODUCT_EXECUTOR_CONFLICT")
    if len(_all_physical_input_nodes(plan)) != 1 or len(atomic_nodes) != 1:
        raise AtomicInputProductError("ATOMIC_INPUT_PRODUCT_REQUIRES_EXACTLY_ONE_ATOMIC_KEY_PRESS")

    try:
        authorization = AtomicInputAuthorization.from_value(atomic_input_authorization)
    except Exception as exc:
        raise AtomicInputProductError(f"ATOMIC_INPUT_PRODUCT_AUTHORIZATION_INVALID:{exc}") from exc
    node = atomic_nodes[0]
    if str(getattr(node, "id", "") or "") != authorization.node_id:
        raise AtomicInputProductError("ATOMIC_INPUT_PRODUCT_AUTHORIZATION_NODE_MISMATCH")
    key = str(dict(getattr(node, "params", {}) or {}).get("key", "") or "").strip().lower()
    if key != authorization.key:
        raise AtomicInputProductError("ATOMIC_INPUT_PRODUCT_AUTHORIZATION_KEY_MISMATCH")

    effective_input_service = input_service or InputService()
    node_params = dict(getattr(node, "params", {}) or {})
    compiled_transport_raw = node_params.get("compiled_output_transport", {})
    if not isinstance(compiled_transport_raw, Mapping) or not compiled_transport_raw:
        raise AtomicInputProductError(
            "ATOMIC_INPUT_PRODUCT_OUTPUT_TRANSPORT_REQUIRED"
        )
    try:
        output_transport = OutputTransportResource.from_compiled_dict(
            dict(compiled_transport_raw)
        )
        backend_spec = preflight_output_transport(
            output_transport,
            input_service=effective_input_service,
            actions=("key_press",),
            real_requested=True,
            window_binding_present=True,
        )
    except Exception as exc:
        raise AtomicInputProductError(
            f"ATOMIC_INPUT_PRODUCT_OUTPUT_TRANSPORT_INVALID:{exc}"
        ) from exc

    backend_id = output_transport.backend_id
    output_transport_id = output_transport.transport_id
    output_transport_settings = dict(output_transport.settings or {})
    if not bool(backend_spec.get("supports_window_handle", False)):
        raise AtomicInputProductError(
            f"ATOMIC_INPUT_PRODUCT_OUTPUT_BACKEND_EXACT_WINDOW_UNSUPPORTED:{backend_id}"
        )

    requires_foreground = bool(backend_spec.get("requires_foreground", False))
    foreground_policy = str(
        backend_spec.get("foreground_policy", "none") or "none"
    )
    requires_foreground_activation = bool(
        backend_spec.get("requires_foreground_activation", False)
    )
    if requires_foreground_activation and not requires_foreground:
        raise AtomicInputProductError(
            "ATOMIC_INPUT_PRODUCT_FOREGROUND_DESCRIPTOR_CONTRACT_MISMATCH"
        )
    background = bool(backend_spec.get("background", False))
    risk_level = str(backend_spec.get("risk_level", "unknown") or "unknown")

    clock = now_ms or (lambda: int(time.monotonic() * 1000))
    try:
        authorization.validate(now_ms=int(clock()))
    except Exception as exc:
        raise AtomicInputProductError(f"ATOMIC_INPUT_PRODUCT_AUTHORIZATION_INVALID:{exc}") from exc
    if input_window_service is None:
        raise AtomicInputProductError("ATOMIC_INPUT_PRODUCT_WINDOW_SERVICE_REQUIRED")
    if window_target_lease_provider is None or window_target_lease_validator is None:
        raise AtomicInputProductError("ATOMIC_INPUT_PRODUCT_PRODUCT_TARGET_AUTHORITY_REQUIRED")
    try:
        lease = window_target_lease_provider(ATOMIC_INPUT_TARGET_ROLE)
    except Exception as exc:
        raise AtomicInputProductError(
            f"ATOMIC_INPUT_PRODUCT_TARGET_RESOLUTION_FAILED:{type(exc).__name__}:{exc}"
        ) from exc
    if not isinstance(lease, ResolvedRuntimeWindowLease):
        raise AtomicInputProductError("ATOMIC_INPUT_PRODUCT_TARGET_LEASE_REQUIRED")
    try:
        window_target_lease_validator(lease)
    except Exception as exc:
        raise AtomicInputProductError(
            f"ATOMIC_INPUT_PRODUCT_TARGET_LEASE_INVALID:{type(exc).__name__}:{exc}"
        ) from exc

    selected_ownership = input_ownership
    if callable(input_ownership_resolver):
        selected_ownership = input_ownership_resolver(
            backend_id,
            str(lease.profile_id or ""),
            True,
        )

    return AtomicInputProductRuntime(
        authorization=authorization,
        input_service=effective_input_service,
        input_window_service=input_window_service,
        lease=lease,
        lease_validator=window_target_lease_validator,
        now_ms=clock,
        backend_id=backend_id,
        output_transport_id=output_transport_id,
        output_transport_settings=output_transport_settings,
        requires_foreground=requires_foreground,
        foreground_policy=foreground_policy,
        requires_foreground_activation=requires_foreground_activation,
        background=background,
        risk_level=risk_level,
        ownership=selected_ownership or InputOwnership(),
    )


__all__ = [
    "ATOMIC_INPUT_PRODUCT_SCHEMA",
    "ATOMIC_INPUT_PRODUCT_CONTRACT",
    "ATOMIC_INPUT_AUTHORIZATION_SCHEMA",
    "ATOMIC_INPUT_AUTHORIZATION_CONTRACT",
    "ATOMIC_INPUT_EXECUTOR_REQUIRED",
    "AtomicInputProductError",
    "AtomicInputAuthorization",
    "AtomicInputProductRuntime",
    "is_exact_atomic_keypress_compatible_plan",
    "build_atomic_input_authorization_for_plan",
    "materialize_atomic_input_product",
]
