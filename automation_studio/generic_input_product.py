from __future__ import annotations

from automation_studio.nodes.task_flow import TASK_CAPABILITY_INVOCATION_SPEC_ID

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from automation_studio.controller_product import AUTHORABLE_BOUNDED_VERIFIED_ACTION_SPEC
from automation_studio.capture_source_registry import (
    WINDOW_BINDING_RESOURCE_TYPE,
    WindowBindingResource,
    resolve_window_target,
)
from automation_studio.external_bounded_input import (
    EXTERNAL_BOUNDED_INPUT_CONTRACT,
    EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_CONTRACT,
    INPUT_EXECUTION_POLICY_RESOURCE_TYPE,
    BoundedExternalInputDriver,
    ExternalBoundedInputAuthorization,
    ExternalBoundedInputError,
    InputExecutionPolicy,
)
from automation_studio.game_control_profile import (
    GAME_CONTROL_PROFILE_RESOURCE_TYPE,
    ControlBinding,
    GameControlProfile,
    SemanticControlAction,
)
from automation_studio.input_ownership import InputOwnership
from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease
from automation_studio.io_transport_resources import (
    OutputTransportResource,
    output_backend_spec,
    preflight_output_transport,
)
from automation_studio.semantic_action_executor import SemanticActionExecutor
from automation_studio.services.input_service import InputRequest, InputResult, InputService


GENERIC_INPUT_PRODUCT_SCHEMA = "generic_input_product_v0_1"
GENERIC_INPUT_PRODUCT_CONTRACT = (
    "saved_game_control_profile_to_product_materialized_dryrun_semantic_input_v0_1"
)


class GenericInputProductError(RuntimeError):
    pass


class ProductSemanticInputDriver:
    """Translate semantic actions into InputService requests.

    This adapter owns no behavior loop and makes no goal decisions.  It is
    materialized from one saved GameControlProfile and remains dry-run only in
    the initial productization boundary.
    """

    def __init__(
        self,
        *,
        profile: GameControlProfile,
        owner: str,
        input_service: Any | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        real_input: bool = False,
        input_ownership: InputOwnership | None = None,
    ) -> None:
        self.profile = profile
        self.owner = str(owner or "generic_input_product")
        self.input_service = input_service or InputService()
        self.sleep_fn = sleep_fn
        self.real_input = bool(real_input)
        if self.real_input:
            raise GenericInputProductError(
                "GENERIC_INPUT_PRODUCT_REAL_INPUT_NOT_ADMITTED: generic input product materialization is dry-run only"
            )
        self.ownership = input_ownership or InputOwnership()
        self._physical_keys_down: set[str] = set()
        self._receipts: list[dict[str, Any]] = []

    @property
    def receipts(self) -> list[dict[str, Any]]:
        return list(self._receipts)

    @property
    def input_clean(self) -> bool:
        return self.ownership.clean and not self._physical_keys_down

    def _execute(self, action: str, key: str, *, semantic: SemanticControlAction, reason: str) -> InputResult:
        request = InputRequest(
            action=str(action),
            backend="dry_run",
            key=str(key),
            metadata={
                "semantic_action": semantic.value,
                "game_control_profile_id": self.profile.profile_id,
                "input_owner": self.owner,
                "reason": str(reason),
                "generic_input_product": True,
                "real_input_confirmed": False,
                "require_foreground_activation": False,
            },
        )
        result = self.input_service.execute(request)
        if isinstance(result, InputResult):
            return result
        if isinstance(result, dict):
            allowed = {name for name in InputResult.__dataclass_fields__}
            return InputResult(**{key: value for key, value in result.items() if key in allowed})
        raise TypeError(f"InputService.execute returned unsupported value: {type(result).__name__}")

    def _record(self, binding: ControlBinding, phase: str, result: InputResult | None, *, ok: bool, reason: str = "") -> None:
        self._receipts.append(
            {
                "semantic_action": binding.semantic_action.value,
                "physical_key": binding.binding,
                "modifiers": list(binding.modifiers),
                "action_mode": binding.action_mode,
                "phase": str(phase),
                "ok": bool(ok),
                "reason": str(reason),
                "real_input": False,
                "input_result": result.to_dict() if isinstance(result, InputResult) else {},
            }
        )

    def _key_down(self, binding: ControlBinding, key: str, *, reason: str, group: str = "") -> bool:
        if not self.ownership.key_down(self.owner, key, exclusive_group=group):
            self._record(binding, "key_down", None, ok=False, reason="input_ownership_rejected")
            return False
        result = self._execute("key_down", key, semantic=binding.semantic_action, reason=reason)
        self._record(binding, "key_down", result, ok=bool(result.ok))
        if not result.ok:
            self.ownership.key_up(self.owner, key, reason="physical_key_down_failed")
            return False
        self._physical_keys_down.add(key)
        return True

    def _key_up(self, binding: ControlBinding, key: str, *, reason: str) -> bool:
        result = self._execute("key_up", key, semantic=binding.semantic_action, reason=reason)
        self._record(binding, "key_up", result, ok=bool(result.ok))
        if bool(result.ok):
            self._physical_keys_down.discard(key)
            self.ownership.key_up(self.owner, key, reason=reason)
            return True
        # A failed physical key-up must remain represented in both the physical
        # tracking set and logical ownership.  Terminal cleanup can retry it and,
        # if it still cannot be attested, the application layer will quarantine.
        return False

    def pulse(self, action: SemanticControlAction, duration_ms: int) -> bool:
        semantic = SemanticControlAction.parse(action)
        binding = self.profile.resolve(semantic)
        if binding.device_type != "keyboard":
            return False
        pressed_modifiers: list[str] = []
        main_down = False
        ok = True
        try:
            for modifier in binding.modifiers:
                if not self._key_down(binding, modifier, reason="semantic_modifier_begin"):
                    ok = False
                    break
                pressed_modifiers.append(modifier)
            if not ok:
                return False

            if binding.action_mode in {"press", "toggle"}:
                if not self.ownership.acquire(self.owner):
                    self._record(binding, "key_press", None, ok=False, reason="input_ownership_rejected")
                    return False
                result = self._execute(
                    "key_press",
                    binding.binding,
                    semantic=semantic,
                    reason=f"semantic_{binding.action_mode}",
                )
                self._record(binding, "key_press", result, ok=bool(result.ok))
                ok = bool(result.ok)
            else:
                main_down = self._key_down(
                    binding,
                    binding.binding,
                    reason="semantic_pulse_begin",
                    group=binding.exclusive_group,
                )
                if not main_down:
                    return False
                self.sleep_fn(max(0, int(duration_ms)) / 1000.0)
        finally:
            if main_down:
                ok = self._key_up(binding, binding.binding, reason="semantic_pulse_end") and ok
            for modifier in reversed(pressed_modifiers):
                ok = self._key_up(binding, modifier, reason="semantic_modifier_end") and ok
            if not self.ownership.held_keys:
                self.ownership.release_owner(self.owner, "semantic_action_terminal_cleanup")
        return bool(ok and self.input_clean)

    def release_all(self, reason: str) -> bool:
        """Release every physically tracked key without erasing uncertainty.

        A failed key-up is not equivalent to a successful physical release.  Keep
        that key in ``_physical_keys_down`` so terminal diagnostics can attest the
        uncertainty instead of reporting a logically clean owner state.
        """

        ok = True
        for key in sorted(tuple(self._physical_keys_down)):
            # A concrete semantic is needed only for metadata.  Choose the first
            # binding that owns this key, otherwise the first profile action.
            binding = next(
                (item for item in self.profile.bindings if item.binding == key or key in item.modifiers),
                self.profile.bindings[0] if self.profile.bindings else None,
            )
            if binding is None:
                ok = False
                continue
            try:
                result = self._execute("key_up", key, semantic=binding.semantic_action, reason=reason)
            except Exception as exc:
                self._receipts.append(
                    {
                        "semantic_action": binding.semantic_action.value,
                        "physical_key": key,
                        "modifiers": list(binding.modifiers),
                        "action_mode": binding.action_mode,
                        "phase": "release_all_key_up",
                        "ok": False,
                        "reason": f"{reason}:{type(exc).__name__}:{exc}",
                        "real_input": bool(self.real_input),
                        "input_result": {},
                    }
                )
                ok = False
                continue
            self._record(binding, "release_all_key_up", result, ok=bool(result.ok), reason=reason)
            if bool(result.ok):
                self._physical_keys_down.discard(key)
                self.ownership.key_up(self.owner, key, reason=reason)
            else:
                ok = False
        if not self._physical_keys_down:
            self.ownership.release_owner(self.owner, reason)
        return bool(ok and self.input_clean)

    @property
    def unconfirmed_physical_keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._physical_keys_down))


@dataclass
class GenericInputProductRuntime:
    resource_id: str
    profile: GameControlProfile
    driver: Any
    executor: SemanticActionExecutor
    policy_resource_id: str = ""
    window_binding_resource_id: str = ""
    target_role: str = ""
    product_window_target_lease: dict[str, Any] = field(default_factory=dict)
    output_transport_id: str = ""
    output_transport: dict[str, Any] = field(default_factory=dict)
    mode: str = "dry_run"
    closed: bool = False
    terminal_input_release_confirmed: bool = True

    @property
    def real_input(self) -> bool:
        return bool(getattr(self.driver, "real_input", False))

    def close(self) -> None:
        if self.closed:
            return
        self.terminal_input_release_confirmed = bool(
            self.driver.release_all("generic_input_product_close")
        )
        self.closed = True

    def summary(self) -> dict[str, Any]:
        payload = {
            "schema": GENERIC_INPUT_PRODUCT_SCHEMA,
            "contract": GENERIC_INPUT_PRODUCT_CONTRACT,
            "materialization_contract": (
                (
                    EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_CONTRACT
                    if self.target_role
                    else EXTERNAL_BOUNDED_INPUT_CONTRACT
                )
                if self.real_input
                else GENERIC_INPUT_PRODUCT_CONTRACT
            ),
            "resource_id": self.resource_id,
            "profile_id": self.profile.profile_id,
            "binding_count": len(self.profile.bindings),
            "policy_resource_id": self.policy_resource_id,
            "window_binding_resource_id": self.window_binding_resource_id,
            "target_role": self.target_role,
            "product_window_target_lease": dict(self.product_window_target_lease or {}),
            "product_window_target_authority_consumed": bool(self.product_window_target_lease),
            "output_transport_id": self.output_transport_id,
            "output_transport": dict(self.output_transport or {}),
            "mode": self.mode,
            "real_input": self.real_input,
            "dry_run": not self.real_input,
            "input_clean": self.driver.input_clean,
            "terminal_input_release_confirmed": bool(self.terminal_input_release_confirmed),
            "unconfirmed_physical_keys": list(
                getattr(self.driver, "unconfirmed_physical_keys", ())
            ),
            "receipt_count": len(self.driver.receipts),
            "closed": self.closed,
            "unique_runner": True,
            "second_runner": False,
            "provider_business_orchestration": False,
        }
        if hasattr(self.driver, "summary"):
            payload["external_bounded_input"] = dict(self.driver.summary())
        return payload


def _is_generic_input_consumer(node: Any) -> bool:
    op = str(getattr(node, "op", "") or "")
    spec = str(getattr(node, "spec", "") or "")
    if op == "active_goal_dispatch":
        if spec == TASK_CAPABILITY_INVOCATION_SPEC_ID:
            return bool(node.params.get("execute")) and not node.input_bindings.get("supervised_desktop_io_policy")
        return True
    if op == "controller_task" and spec == AUTHORABLE_BOUNDED_VERIFIED_ACTION_SPEC:
        bindings = dict(getattr(node, "input_bindings", {}) or {})
        # A bounded verified action may explicitly use the run-scoped supervised
        # desktop policy. Those nodes are materialized by the existing supervised
        # runtime and controller product, not by the P1A one-dispatch product.
        return not bool(bindings.get("supervised_desktop_io_policy"))
    return False


def _validate_authorable_input_bindings(plan: Any, *, real_requested: bool) -> None:
    for node in list(getattr(plan, "nodes", []) or []):
        if str(getattr(node, "spec", "") or "") != AUTHORABLE_BOUNDED_VERIFIED_ACTION_SPEC:
            continue
        bindings = dict(getattr(node, "input_bindings", {}) or {})
        profile = bindings.get("game_control_profile")
        profile_values = profile if isinstance(profile, list) else ([profile] if profile is not None else [])
        if len(profile_values) != 1 or not str(getattr(profile_values[0], "resource_id", "") or ""):
            raise GenericInputProductError(
                f"AUTHORABLE_VERIFIED_ACTION_GAME_CONTROL_PROFILE_REQUIRED: {getattr(node, 'id', '')}"
            )

        counts: dict[str, int] = {}
        for port_name in (
            "input_execution_policy",
            "supervised_desktop_io_policy",
            "window_binding",
        ):
            value = bindings.get(port_name)
            values = value if isinstance(value, list) else ([value] if value is not None else [])
            ids = [
                str(getattr(item, "resource_id", "") or "")
                for item in values
                if str(getattr(item, "resource_id", "") or "")
            ]
            if len(ids) > 1:
                raise GenericInputProductError(
                    f"AUTHORABLE_VERIFIED_ACTION_{port_name.upper()}_AMBIGUOUS: {getattr(node, 'id', '')}"
                )
            counts[port_name] = len(ids)

        if counts["input_execution_policy"] and counts["supervised_desktop_io_policy"]:
            raise GenericInputProductError(
                f"AUTHORABLE_VERIFIED_ACTION_INPUT_POLICY_FAMILY_AMBIGUOUS: {getattr(node, 'id', '')}"
            )

        if real_requested:
            if counts["supervised_desktop_io_policy"]:
                # The supervised runtime validates its own policy, output transport,
                # optional exact WindowBinding, authorization and action budget.
                continue
            if counts["input_execution_policy"] != 1:
                raise GenericInputProductError(
                    f"AUTHORABLE_VERIFIED_ACTION_INPUT_AUTHORITY_REQUIRED_FOR_REAL_INPUT: {getattr(node, 'id', '')}"
                )
            policy_binding = bindings.get("input_execution_policy")
            policy_values = policy_binding if isinstance(policy_binding, list) else [policy_binding]
            policy_resource_id = str(getattr(policy_values[0], "resource_id", "") or "")
            policy_resource = _runtime_resource(
                plan, policy_resource_id, INPUT_EXECUTION_POLICY_RESOURCE_TYPE, label="INPUT_POLICY"
            )
            try:
                policy = InputExecutionPolicy.from_dict(dict(getattr(policy_resource, "value", {}) or {}))
            except Exception as exc:
                raise GenericInputProductError(
                    f"AUTHORABLE_VERIFIED_ACTION_INPUT_POLICY_INVALID: {getattr(node, 'id', '')}: {exc}"
                ) from exc
            if policy.target_role:
                if counts["window_binding"] != 0:
                    raise GenericInputProductError(
                        f"AUTHORABLE_VERIFIED_ACTION_TARGET_AUTHORITY_AMBIGUOUS: {getattr(node, 'id', '')}"
                    )
            elif counts["window_binding"] != 1:
                raise GenericInputProductError(
                    f"AUTHORABLE_VERIFIED_ACTION_WINDOW_BINDING_REQUIRED_FOR_REAL_INPUT: {getattr(node, 'id', '')}"
                )


def _bound_resource_ids(plan: Any, port_name: str) -> list[str]:
    ids: list[str] = []
    for node in list(getattr(plan, "nodes", []) or []):
        if not _is_generic_input_consumer(node):
            continue
        binding = dict(getattr(node, "input_bindings", {}) or {}).get(port_name)
        if binding is None:
            continue
        values = binding if isinstance(binding, list) else [binding]
        for item in values:
            resource_id = str(getattr(item, "resource_id", "") or "")
            if resource_id and resource_id not in ids:
                ids.append(resource_id)
    return ids


def _runtime_resource(plan: Any, resource_id: str, expected_type: str, *, label: str) -> Any:
    resource = next(
        (item for item in list(getattr(plan, "resources", []) or []) if str(getattr(item, "id", "") or "") == resource_id),
        None,
    )
    if resource is None:
        raise GenericInputProductError(f"GENERIC_INPUT_PRODUCT_{label}_MISSING: {resource_id}")
    actual = str(getattr(resource, "resource_type", "") or "")
    if actual != expected_type:
        raise GenericInputProductError(f"GENERIC_INPUT_PRODUCT_{label}_TYPE_MISMATCH: {actual}")
    return resource


def _compiled_output_transport(plan: Any) -> OutputTransportResource | None:
    transports: dict[tuple[str, str], OutputTransportResource] = {}
    for node in list(getattr(plan, "nodes", []) or []):
        if not _is_generic_input_consumer(node):
            continue
        payload = dict(getattr(node, "params", {}).get("compiled_output_transport", {}) or {})
        if not payload:
            continue
        item = OutputTransportResource.from_compiled_dict(payload)
        transports[(item.transport_id, item.backend_id)] = item
    if not transports:
        return None
    if len(transports) != 1:
        raise GenericInputProductError(
            "OUTPUT_TRANSPORT_AMBIGUOUS: canonical input consumers must share one exact OutputTransport"
        )
    return next(iter(transports.values()))


def _bounded_input_target_reference(
    plan: Any, policy: InputExecutionPolicy, window_ids: list[str],
) -> tuple[WindowBindingResource | None, str]:
    if policy.target_role:
        if window_ids:
            raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_TARGET_AUTHORITY_AMBIGUOUS")
        return None, policy.target_role
    if not window_ids:
        raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_WINDOW_BINDING_REQUIRED")
    resource = _runtime_resource(plan, window_ids[0], WINDOW_BINDING_RESOURCE_TYPE, label="WINDOW_BINDING")
    binding = WindowBindingResource.from_blueprint_resource(resource)
    if binding.binding_id != policy.window_binding_id:
        raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_WINDOW_BINDING_MISMATCH")
    return binding, ""


def bounded_input_target_reference(plan: Any) -> tuple[WindowBindingResource | None, str]:
    policy_ids = _bound_resource_ids(plan, "input_execution_policy")
    window_ids = _bound_resource_ids(plan, "window_binding")
    if len(policy_ids) != 1 or len(window_ids) > 1:
        raise GenericInputProductError("EXTERNAL_BOUNDED_INPUT_TARGET_BINDING_UNRESOLVED")
    resource = _runtime_resource(plan, policy_ids[0], INPUT_EXECUTION_POLICY_RESOURCE_TYPE, label="INPUT_POLICY")
    return _bounded_input_target_reference(plan, InputExecutionPolicy.from_dict(resource.value), window_ids)


def materialize_generic_input_product(
    plan: Any,
    *,
    scene_state_provider: Callable[..., Any] | None,
    input_service: Any | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    existing_goal_dispatch_executor: Callable[..., Any] | None = None,
    external_input_authorization: Any | None = None,
    input_window_service: Any | None = None,
    window_target_lease_provider: Callable[[str], ResolvedRuntimeWindowLease] | None = None,
    window_target_lease_validator: Callable[[ResolvedRuntimeWindowLease], Any] | None = None,
    now_ms: Callable[[], int] | None = None,
    input_ownership: InputOwnership | None = None,
    input_ownership_resolver: Callable[[str, str, bool], InputOwnership] | None = None,
) -> GenericInputProductRuntime | None:
    settings = dict(getattr(plan, "settings", {}) or {})
    real_flag = bool(settings.get("real_input", False))
    dry_flag = bool(settings.get("dry_run", True))
    if real_flag == dry_flag:
        raise GenericInputProductError(
            "GENERIC_INPUT_PRODUCT_EXECUTION_MODE_INCONSISTENT: real_input and dry_run must be exact opposites"
        )
    real_requested = real_flag
    _validate_authorable_input_bindings(plan, real_requested=real_requested)

    profile_ids = _bound_resource_ids(plan, "game_control_profile")
    if not profile_ids:
        return None
    if len(profile_ids) != 1:
        raise GenericInputProductError(
            "GENERIC_INPUT_PRODUCT_PROFILE_AMBIGUOUS: all canonical input consumers must bind one shared profile"
        )
    if existing_goal_dispatch_executor is not None:
        raise GenericInputProductError(
            "GENERIC_INPUT_PRODUCT_EXECUTOR_CONFLICT: saved profile binding and host goal_dispatch_executor cannot coexist"
        )

    policy_ids = _bound_resource_ids(plan, "input_execution_policy")
    window_binding_ids = _bound_resource_ids(plan, "window_binding")
    if len(policy_ids) > 1:
        raise GenericInputProductError("EXTERNAL_BOUNDED_INPUT_POLICY_AMBIGUOUS")
    if len(window_binding_ids) > 1:
        raise GenericInputProductError("EXTERNAL_BOUNDED_INPUT_WINDOW_BINDING_AMBIGUOUS")

    profile_resource_id = profile_ids[0]
    profile_resource = _runtime_resource(
        plan, profile_resource_id, GAME_CONTROL_PROFILE_RESOURCE_TYPE, label="PROFILE"
    )
    try:
        profile = GameControlProfile.from_dict(dict(getattr(profile_resource, "value", {}) or {}))
    except Exception as exc:
        raise GenericInputProductError(f"GENERIC_INPUT_PRODUCT_PROFILE_INVALID: {exc}") from exc
    if not profile.bindings:
        raise GenericInputProductError("GENERIC_INPUT_PRODUCT_PROFILE_EMPTY")

    policy: InputExecutionPolicy | None = None
    policy_resource_id = policy_ids[0] if policy_ids else ""
    if policy_resource_id:
        policy_resource = _runtime_resource(
            plan, policy_resource_id, INPUT_EXECUTION_POLICY_RESOURCE_TYPE, label="INPUT_POLICY"
        )
        try:
            policy = InputExecutionPolicy.from_dict(dict(getattr(policy_resource, "value", {}) or {}))
        except Exception as exc:
            raise GenericInputProductError(f"EXTERNAL_BOUNDED_INPUT_POLICY_INVALID: {exc}") from exc

    effective_input_service = input_service or InputService()
    output_transport = _compiled_output_transport(plan)
    if output_transport is None:
        raise GenericInputProductError(
            "OUTPUT_TRANSPORT_REQUIRED: canonical input consumers require one explicit OutputTransport"
        )
    exact_window_target_present = bool(window_binding_ids) or bool(policy and policy.target_role)
    try:
        backend_spec = preflight_output_transport(
            output_transport,
            input_service=effective_input_service,
            actions=("key_press", "key_down", "key_up"),
            real_requested=real_requested,
            window_binding_present=exact_window_target_present,
        )
    except Exception as exc:
        raise GenericInputProductError(f"OUTPUT_TRANSPORT_PREFLIGHT_FAILED: {exc}") from exc
    if not real_requested and not bool(backend_spec.get("dry_run", False)):
        raise GenericInputProductError(
            "GENERIC_INPUT_PRODUCT_DRY_RUN_REQUIRES_EXPLICIT_DRY_RUN_OUTPUT_TRANSPORT"
        )

    target_identity = str(
        (policy.target_role if policy is not None else "")
        or (window_binding_ids[0] if window_binding_ids else "")
        or output_transport.transport_id
    )
    effective_ownership = (
        input_ownership_resolver(output_transport.backend_id, target_identity, bool(real_requested))
        if input_ownership_resolver is not None
        else input_ownership
    )

    owner = f"input_product:{getattr(plan, 'project_name', 'project')}:{profile_resource_id}"
    if not real_requested:
        driver = ProductSemanticInputDriver(
            profile=profile,
            owner=owner,
            input_service=effective_input_service,
            sleep_fn=sleep_fn,
            real_input=False,
            input_ownership=effective_ownership,
        )
        executor = SemanticActionExecutor(
            profile=profile,
            input_sink=driver,
            scene_state_provider=scene_state_provider,
            sleep_fn=sleep_fn,
        )
        return GenericInputProductRuntime(
            resource_id=profile_resource_id,
            profile=profile,
            driver=driver,
            executor=executor,
            policy_resource_id=policy_ids[0] if policy_ids else "",
            window_binding_resource_id=window_binding_ids[0] if window_binding_ids else "",
            target_role=str(policy.target_role if policy is not None else ""),
            output_transport_id=output_transport.transport_id,
            output_transport=output_transport.to_compiled_dict(),
            mode="dry_run",
        )

    if not policy_ids:
        # Preserve the V4.249 dry-run product boundary for saved projects that
        # have not opted into an explicit bounded-input authority resource.
        raise GenericInputProductError(
            "GENERIC_INPUT_PRODUCT_REAL_INPUT_NOT_ADMITTED: saved input policy is required"
        )
    if policy is None:
        raise GenericInputProductError("EXTERNAL_BOUNDED_INPUT_POLICY_REQUIRED")
    if external_input_authorization is None:
        raise GenericInputProductError("EXTERNAL_BOUNDED_INPUT_AUTHORIZATION_REQUIRED")
    if input_window_service is None:
        raise GenericInputProductError("EXTERNAL_BOUNDED_INPUT_WINDOW_SERVICE_REQUIRED")

    if not bool(backend_spec.get("supports_window_handle", False)) or str(
        backend_spec.get("actuation_target_scope", "") or ""
    ) != "exact_window":
        raise GenericInputProductError(
            "EXTERNAL_BOUNDED_INPUT_OUTPUT_TRANSPORT_EXACT_WINDOW_REQUIRED"
        )
    window_binding_resource_id = window_binding_ids[0] if window_binding_ids else ""
    window_binding: WindowBindingResource | None = None
    resolved_window: Any | None = None
    resolved_window_lease: ResolvedRuntimeWindowLease | None = None
    try:
        authorization = ExternalBoundedInputAuthorization.from_value(external_input_authorization)
        clock = now_ms or (lambda: int(time.monotonic() * 1000))
        authorization.validate_for(policy, now_ms=int(clock()))

        window_binding, target_role = _bounded_input_target_reference(plan, policy, window_binding_ids)
        if target_role:
            if window_target_lease_provider is None:
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_AUTHORITY_REQUIRED")
            if window_target_lease_validator is None:
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_VALIDATOR_REQUIRED")
            resolved_window_lease = window_target_lease_provider(target_role)
            if not isinstance(resolved_window_lease, ResolvedRuntimeWindowLease):
                raise ExternalBoundedInputError("EXTERNAL_BOUNDED_INPUT_PRODUCT_TARGET_LEASE_REQUIRED")
            # Validate once at materialization. The driver validates the same immutable
            # lease again immediately before dispatch, so a later binding/generation
            # change fails closed instead of silently re-resolving another window.
            window_target_lease_validator(resolved_window_lease)
        else:
            resolved_window = resolve_window_target(input_window_service, window_binding.to_compiled_dict())

        driver = BoundedExternalInputDriver(
            profile=profile,
            policy=policy,
            authorization=authorization,
            window_binding=window_binding,
            resolved_window=resolved_window,
            target_role=policy.target_role,
            resolved_window_lease=resolved_window_lease,
            window_target_lease_validator=window_target_lease_validator if policy.target_role else None,
            window_service=input_window_service,
            owner=owner,
            input_service=effective_input_service,
            input_ownership=effective_ownership,
            now_ms=clock,
            backend_id=output_transport.backend_id,
            backend_spec=backend_spec,
            output_transport_id=output_transport.transport_id,
            output_transport_settings=dict(output_transport.settings or {}),
        )
    except (ValueError, ExternalBoundedInputError) as exc:
        raise GenericInputProductError(f"EXTERNAL_BOUNDED_INPUT_CONFIGURATION_ERROR: {exc}") from exc

    executor = SemanticActionExecutor(
        profile=profile,
        input_sink=driver,
        scene_state_provider=scene_state_provider,
        sleep_fn=sleep_fn,
    )
    return GenericInputProductRuntime(
        resource_id=profile_resource_id,
        profile=profile,
        driver=driver,
        executor=executor,
        policy_resource_id=policy_resource_id,
        window_binding_resource_id=window_binding_resource_id,
        target_role=str(policy.target_role),
        product_window_target_lease=(
            resolved_window_lease.to_dict()
            if isinstance(resolved_window_lease, ResolvedRuntimeWindowLease)
            else {}
        ),
        output_transport_id=output_transport.transport_id,
        output_transport=output_transport.to_compiled_dict(),
        mode=(
            "bounded_targeted_os_real"
            if str(backend_spec.get("actuation_authority_class", "") or "") == "targeted_os"
            else "bounded_foreground_real"
        ),
    )


__all__ = [
    "GENERIC_INPUT_PRODUCT_SCHEMA",
    "GENERIC_INPUT_PRODUCT_CONTRACT",
    "GenericInputProductError",
    "GenericInputProductRuntime",
    "ProductSemanticInputDriver",
    "materialize_generic_input_product",
]
