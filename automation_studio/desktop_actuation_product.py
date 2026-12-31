from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import time
from typing import Any, Callable, Mapping

from automation_studio.actuation_authority import (
    ACTUATION_OWNERSHIP_EXACT_WINDOW,
    ACTUATION_OWNERSHIP_EXTERNAL_CAPABILITY,
    ACTUATION_OWNERSHIP_PHYSICAL_HID,
    ActuationProviderContract,
    provider_contract_from_backend_spec,
)
from automation_studio.atomic_input_product import (
    ATOMIC_INPUT_TARGET_ROLE,
    AtomicInputProductRuntime,
    is_exact_atomic_keypress_compatible_plan,
    materialize_atomic_input_product,
)
from automation_studio.capture_source_registry import resolve_window_target
from automation_studio.generic_input_product import (
    GenericInputProductRuntime,
    bounded_input_target_reference,
    materialize_generic_input_product,
)
from automation_studio.input_ownership import InputOwnership
from automation_studio.io_transport_resources import output_backend_spec
from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease
from automation_studio.supervised_desktop_io import (
    SupervisedDesktopInputRuntime,
    materialize_supervised_desktop_io_product,
    supervised_input_target_reference,
)


DESKTOP_ACTUATION_PRODUCT_SCHEMA = "desktop_actuation_product_v0_1"
DESKTOP_ACTUATION_PRODUCT_CONTRACT = (
    "canonical_blueprint_product_unified_actuation_authority_topology_v0_1"
)
ACTUATION_FAMILY_GENERIC = "generic_semantic"
ACTUATION_FAMILY_ATOMIC = "atomic_compatibility"
ACTUATION_FAMILY_SUPERVISED = "supervised_desktop"


class DesktopActuationProductError(RuntimeError):
    pass


def preview_desktop_input_target(
    plan: Any, *, supervised: bool, services: Any, window_target_status: Callable[[], Mapping[str, Any]],
) -> dict[str, Any]:
    """Project the selected target without obtaining a lease or an authorization."""
    from automation_studio.external_bounded_input import INPUT_EXECUTION_POLICY_RESOURCE_TYPE
    from automation_studio.services.input_service import InputService

    scope = dict(plan.settings or {}).get("execution_scope", "WINDOW")
    if scope in {"DISPLAY", "DESKTOP"}:
        source = next(node.params["compiled_capture_source"] for node in plan.nodes
                      if node.params.get("compiled_capture_source", {}).get("execution_scope") == scope)
        return {"status": "DECLARED_SCOPE", "source": "CaptureSource",
                "execution_scope": scope, "monitor_index": source.get("monitor_index")}
    preview = {}
    try:
        if supervised:
            binding, role = supervised_input_target_reference(plan, services.input_service or InputService())
        elif any(r.resource_type == INPUT_EXECUTION_POLICY_RESOURCE_TYPE for r in plan.resources):
            binding, role = bounded_input_target_reference(plan)
        elif is_exact_atomic_keypress_compatible_plan(plan):
            binding, role = None, ATOMIC_INPUT_TARGET_ROLE
        else:
            return {"status": "UNRESOLVED", "reason": "没有可解析的正式输入目标"}
        if binding is not None:
            preview["source"] = "Blueprint WindowBinding"
            service = services.input_window_service or services.capture_window_service
            window = resolve_window_target(service, binding.to_compiled_dict())
            preview.update(status="RESOLVED", title=window.title, process=window.process_executable, hwnd=window.hwnd)
        elif role:
            preview.update(source="Product Window Target", role=role)
            snapshot = window_target_status()
            preview.update(status=snapshot.get("status") or "UNRESOLVED", reason=snapshot.get("reason", ""))
            if snapshot.get("runtime_resolution_blocked"):
                preview.update(status="UNRESOLVED", reason=snapshot.get("runtime_resolution_block_reason", ""))
            elif preview["status"] == "BOUND_RESOLVED":
                lease = snapshot.get("runtime_lease") or {}
                if lease.get("runtime_hwnd"):
                    preview.update(title=lease.get("current_title", ""), process=lease.get("process_executable", ""),
                                   hwnd=lease["runtime_hwnd"])
                else:
                    preview["status"] = "UNRESOLVED"
        else:
            preview.update(status="NO_FIXED_TARGET", reason="所选输出后端没有固定窗口目标")
    except Exception as exc:
        preview.update(status=getattr(exc, "code", "UNRESOLVED"), reason=str(exc))
    return preview


@dataclass
class DryRunInputExecutor:
    """Adapt Runner-normalized requests to the existing simulation backend."""

    input_service: Any
    run_id: str
    cancel_requested: Callable[[], bool] | None = None
    dispatch_count: int = 0
    latest_scene_state_peek: Callable[[], Mapping[str, Any] | None] | None = None
    replay_monotonic_fn: Callable[[], float] | None = None

    def execute(self, node: Any, plan: Any, recognition_results: Any = None):
        from automation_studio.runtime_plan.runner import RuntimeInputResult
        from automation_studio.output_dispatch_final_admission import evaluate_output_dispatch_final_admission
        from automation_studio.services.input_service import InputRequest, InputResult

        action = str(getattr(node, "op", "") or "")
        params = dict(getattr(node, "params", {}) or {})
        metadata = deepcopy(dict(params.get("__output_metadata", {}) or {}))
        metadata.update({
            "run_id": self.run_id,
            "node_id": str(getattr(node, "id", "") or ""),
            "physical_input_issued": False,
            "effect_verified": False,
        })

        def rejected(reason: str):
            result = InputResult(
                ok=False, action=action, backend="dry_run", dry_run=True,
                error=reason, metadata={**metadata, "input_not_issued": True},
            )
            return RuntimeInputResult(ok=False, detail=reason, input_result=result.to_dict())

        settings = dict(getattr(plan, "settings", {}) or {})
        if settings.get("real_input") is not False or settings.get("dry_run") is not True:
            return rejected("DRY_RUN_INPUT_EXECUTION_MODE_MISMATCH")
        try:
            if self.cancel_requested is not None and self.cancel_requested():
                return rejected("DRY_RUN_INPUT_CANCELLED_BEFORE_DISPATCH")
        except Exception as exc:
            return rejected(f"DRY_RUN_INPUT_CANCEL_PROBE_FAILED:{type(exc).__name__}:{exc}")
        self.dispatch_count += 1
        metadata.update({
            "dispatch_id": f"dry_input:{self.run_id}:{self.dispatch_count}",
            "simulated_dispatch": True,
        })

        def admit_target(moment):
            # Only the simulation executor uses the host's isolated replay clock.
            return evaluate_output_dispatch_final_admission(
                metadata,
                issue_boundary_monotonic=self.replay_monotonic_fn() if self.replay_monotonic_fn else moment,
                latest_scene_state=self.latest_scene_state_peek() if self.latest_scene_state_peek else None,
            )

        request = InputRequest(
            action=action,
            backend="dry_run",
            dispatch_final_admission=admit_target if metadata.get("action_target") else None,
            x=int(params["x"]) if params.get("x") is not None else None,
            y=int(params["y"]) if params.get("y") is not None else None,
            button=str(params.get("button", "left") or "left"),
            key=str(params.get("key", "") or ""),
            duration=float(params.get("duration", 0.0) or 0.0),
            coordinate_space=str(params.get("coordinate_space", "screen") or "screen"),
            target_mode=str(params.get("target_mode", "explicit") or "explicit"),
            metadata=metadata,
            real_input_enabled=False,
            safety_confirmed=False,
            requires_foreground=False,
        )
        try:
            result = self.input_service.execute(request)
        except Exception as exc:
            return rejected(f"DRY_RUN_INPUT_SERVICE_FAILED:{type(exc).__name__}:{exc}")
        if not isinstance(result, InputResult):
            return rejected("DRY_RUN_INPUT_RESULT_TYPE_INVALID")
        if result.backend != "dry_run" or not result.dry_run or result.real_input_enabled:
            return rejected("DRY_RUN_INPUT_RESULT_MODE_MISMATCH")
        return RuntimeInputResult(ok=bool(result.ok), detail=str(result.error or ""), input_result=result.to_dict())


@dataclass(frozen=True)
class ActuationFamilyBinding:
    family: str
    executor_surface: str
    backend_id: str
    provider: ActuationProviderContract
    real_input: bool
    policy_resource_id: str = ""
    output_transport_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "family": self.family,
            "executor_surface": self.executor_surface,
            "backend_id": self.backend_id,
            "provider": self.provider.to_dict(),
            "real_input": self.real_input,
            "policy_resource_id": self.policy_resource_id,
            "output_transport_id": self.output_transport_id,
        }


@dataclass
class DesktopActuationProductRuntime:
    generic_runtime: GenericInputProductRuntime | None = None
    atomic_runtime: AtomicInputProductRuntime | None = None
    supervised_runtime: SupervisedDesktopInputRuntime | None = None
    physical_hid_ownership: InputOwnership = field(default_factory=InputOwnership)
    physical_hid_ownership_host_supplied: bool = False
    exact_window_ownerships: dict[str, InputOwnership] = field(default_factory=dict)
    external_capability_ownerships: dict[str, InputOwnership] = field(default_factory=dict)
    family_bindings: tuple[ActuationFamilyBinding, ...] = ()
    dry_run_input: DryRunInputExecutor | None = field(default=None, kw_only=True)

    @property
    def goal_dispatch_executor(self) -> Callable[..., Any] | None:
        if self.generic_runtime is None:
            return None
        return self.generic_runtime.executor

    @property
    def goal_dispatch_executor_real_input(self) -> bool:
        return bool(self.generic_runtime is not None and self.generic_runtime.real_input)

    @property
    def input_executor(self) -> Callable[..., Any] | None:
        candidates: list[Callable[..., Any]] = []
        if self.atomic_runtime is not None:
            candidates.append(self.atomic_runtime.execute)
        if self.supervised_runtime is not None:
            candidates.append(self.supervised_runtime.execute)
        if self.dry_run_input is not None:
            candidates.append(self.dry_run_input.execute)
        if len(candidates) > 1:
            raise DesktopActuationProductError(
                "DESKTOP_ACTUATION_INPUT_EXECUTOR_AMBIGUOUS: atomic compatibility and supervised desktop cannot coexist"
            )
        return candidates[0] if candidates else None

    def release_for_pause(self) -> bool:
        return self.release_held_input("application_pause")

    def release_held_input(self, reason: str) -> bool:
        """Yield held input through its original transport/ownership owner."""
        confirmed = []
        if self.generic_runtime is not None:
            confirmed.append(self.generic_runtime.driver.release_all(reason))
        if self.atomic_runtime is not None:
            confirmed.append(self.atomic_runtime.release_all(reason))
        if self.supervised_runtime is not None:
            confirmed.append(self.supervised_runtime.release_all(reason))
        ledgers = [self.physical_hid_ownership, *self.exact_window_ownerships.values(),
                   *self.external_capability_ownerships.values()]
        return all(confirmed) and all(ledger.clean for ledger in ledgers)

    def proprioception_snapshot(self) -> dict[str, Any]:
        """Read existing run-scoped bindings/ledgers; never validate or dispatch."""
        ledgers = [self.physical_hid_ownership]
        ledgers += list(self.exact_window_ownerships.values())
        ledgers += list(self.external_capability_ownerships.values())
        runtimes = [self.generic_runtime, self.atomic_runtime, self.supervised_runtime]
        for runtime in runtimes:
            ledger = getattr(runtime, "ownership", None) or getattr(getattr(runtime, "driver", None), "ownership", None)
            if ledger is not None and all(ledger is not item for item in ledgers):
                ledgers.append(ledger)
        owners = []
        for ledger in ledgers:
            owners.append({
                "owner": ledger.current_owner,
                "held_keys": sorted(ledger.held_keys)[:32],
                "held_mouse_buttons": sorted(ledger.held_mouse_buttons)[:8],
                "logical_clean": ledger.clean,
            })
        release = [getattr(item, "terminal_input_release_confirmed", None)
                   for item in runtimes if item is not None]
        authorizations = []
        for runtime in runtimes:
            auth = getattr(runtime, "authorization", None) or getattr(getattr(runtime, "driver", None), "authorization", None)
            if auth is not None:
                authorizations.append({key: getattr(auth, key, None) for key in (
                    "authorization_id", "run_id", "issued_at_ms", "expires_at_ms", "max_dispatches"
                )} | {"dispatch_count": getattr(runtime, "dispatch_count", None),
                     "runtime_closed": getattr(runtime, "closed", None)})
        return {
            "source": "DesktopActuationProductRuntime/InputOwnership",
            "bindings": [item.to_dict() for item in self.family_bindings],
            "authorizations": authorizations,
            "ownership": owners[:32],
            "logical_clean": all(item["logical_clean"] for item in owners),
            # During a dispatch the absence of an uncertainty flag is not an UP receipt.
            "release_uncertain": any(item is False for item in release) or bool(
                getattr(getattr(self.generic_runtime, "driver", None), "unconfirmed_physical_keys", ())
            ),
            "terminal_input_release_confirmed": None,
            "read_only": True,
        }

    def summary(self) -> dict[str, Any]:
        physical_families = [
            item.family
            for item in self.family_bindings
            if item.real_input and item.provider.ownership_domain == ACTUATION_OWNERSHIP_PHYSICAL_HID
        ]
        targeted_families = [
            item.family
            for item in self.family_bindings
            if item.real_input and item.provider.ownership_domain == ACTUATION_OWNERSHIP_EXACT_WINDOW
        ]
        external_native_families = [
            item.family
            for item in self.family_bindings
            if item.real_input and item.provider.ownership_domain == ACTUATION_OWNERSHIP_EXTERNAL_CAPABILITY
        ]
        return {
            "schema": DESKTOP_ACTUATION_PRODUCT_SCHEMA,
            "contract": DESKTOP_ACTUATION_PRODUCT_CONTRACT,
            "family_count": len(self.family_bindings),
            "families": [item.to_dict() for item in self.family_bindings],
            "active_real_input_families": [item.family for item in self.family_bindings if item.real_input],
            "authority_classes": sorted({item.provider.authority_class for item in self.family_bindings}),
            "ownership_domains": sorted({item.provider.ownership_domain for item in self.family_bindings}),
            "physical_hid_family_bindings": physical_families,
            "physical_hid_shared_ownership": bool(physical_families),
            "physical_hid_ownership_clean": self.physical_hid_ownership.clean,
            "physical_hid_ownership_host_injectable": True,
            "physical_hid_ownership_host_supplied": bool(self.physical_hid_ownership_host_supplied),
            "physical_hid_ownership_trace_retention": self.physical_hid_ownership.trace_retention(),
            "targeted_exact_window_family_bindings": targeted_families,
            "exact_window_ownership_count": len(self.exact_window_ownerships),
            "exact_window_ownership_keys": sorted(self.exact_window_ownerships),
            "exact_window_ownership_clean": all(item.clean for item in self.exact_window_ownerships.values()),
            "external_native_family_bindings": external_native_families,
            "external_capability_ownership_count": len(self.external_capability_ownerships),
            "external_capability_ownership_keys": sorted(self.external_capability_ownerships),
            "external_capability_ownership_clean": all(item.clean for item in self.external_capability_ownerships.values()),
            "generic_present": self.generic_runtime is not None,
            "atomic_present": self.atomic_runtime is not None,
            "supervised_present": self.supervised_runtime is not None,
            "supervised_output_transport_count": (
                len(getattr(self.supervised_runtime, "output_transport_bindings", {}) or {})
                if self.supervised_runtime is not None
                else 0
            ),
            "supervised_output_transport_ids": (
                sorted(
                    str(key)
                    for key in dict(
                        getattr(self.supervised_runtime, "output_transport_bindings", {}) or {}
                    )
                )
                if self.supervised_runtime is not None
                else []
            ),
            "per_consumer_output_transport_routing": bool(
                self.supervised_runtime is not None
                and getattr(self.supervised_runtime, "output_transport_bindings", {})
            ),
            "goal_dispatch_executor_bound": self.goal_dispatch_executor is not None,
            "input_executor_bound": self.input_executor is not None,
            "dry_run_input_bound": self.dry_run_input is not None,
            "single_runner_execution_truth": True,
            "second_runner": False,
            "automatic_backend_selection": False,
            "silent_fallback": False,
            "background_actuation_added": bool(targeted_families),
            "targeted_win32_candidate_added": any(
                item.backend_id == "targeted_win32_message" for item in self.family_bindings
            ),
            "ui_automation_candidate_added": any(
                item.backend_id == "windows_ui_automation" for item in self.family_bindings
            ),
            "external_native_transport_added": bool(external_native_families),
            "external_native_mcp_plugin_compatible_transport_added": any(
                item.backend_id == "external_native_capability" for item in self.family_bindings
            ),
            # Historical DA1 diagnostic key retained for compatibility.  In DA4 it
            # means the unified external-native transport can front the detachable
            # MCP adapter; it does not mean an MCP-only execution path exists.
            "mcp_transport_added": any(
                item.backend_id == "external_native_capability" for item in self.family_bindings
            ),
            "mcp_specific_transport_added": False,
        }


def _runtime_provider_contract(input_service: Any, backend_id: str) -> ActuationProviderContract:
    return provider_contract_from_backend_spec(output_backend_spec(input_service, backend_id))


def _require_binding_identity(
    *,
    family: str,
    backend_id: Any,
    output_transport_id: Any,
) -> tuple[str, str]:
    backend = str(backend_id or "").strip()
    transport = str(output_transport_id or "").strip()
    if not backend:
        raise DesktopActuationProductError(
            f"DESKTOP_ACTUATION_BACKEND_ID_REQUIRED:{family}"
        )
    if not transport:
        raise DesktopActuationProductError(
            f"DESKTOP_ACTUATION_OUTPUT_TRANSPORT_ID_REQUIRED:{family}"
        )
    return backend, transport


def _binding_for_generic(runtime: GenericInputProductRuntime, input_service: Any) -> ActuationFamilyBinding:
    transport = dict(runtime.output_transport or {})
    backend_id, output_transport_id = _require_binding_identity(
        family=ACTUATION_FAMILY_GENERIC,
        backend_id=transport.get("backend_id"),
        output_transport_id=runtime.output_transport_id,
    )
    return ActuationFamilyBinding(
        family=ACTUATION_FAMILY_GENERIC,
        executor_surface="goal_dispatch_executor",
        backend_id=backend_id,
        provider=_runtime_provider_contract(input_service, backend_id),
        real_input=bool(runtime.real_input),
        policy_resource_id=str(runtime.policy_resource_id or ""),
        output_transport_id=output_transport_id,
    )


def _binding_for_atomic(runtime: AtomicInputProductRuntime, input_service: Any) -> ActuationFamilyBinding:
    backend_id, output_transport_id = _require_binding_identity(
        family=ACTUATION_FAMILY_ATOMIC,
        backend_id=runtime.backend_id,
        output_transport_id=runtime.output_transport_id,
    )
    return ActuationFamilyBinding(
        family=ACTUATION_FAMILY_ATOMIC,
        executor_surface="input_executor",
        backend_id=backend_id,
        provider=_runtime_provider_contract(input_service, backend_id),
        real_input=True,
        policy_resource_id="",
        output_transport_id=output_transport_id,
    )


def _binding_for_supervised(runtime: SupervisedDesktopInputRuntime, input_service: Any) -> ActuationFamilyBinding:
    backend_id, output_transport_id = _require_binding_identity(
        family=ACTUATION_FAMILY_SUPERVISED,
        backend_id=runtime.backend_id,
        output_transport_id=runtime.output_transport_id,
    )
    return ActuationFamilyBinding(
        family=ACTUATION_FAMILY_SUPERVISED,
        executor_surface="input_executor_and_controller_capability",
        backend_id=backend_id,
        provider=_runtime_provider_contract(input_service, backend_id),
        real_input=bool(runtime.real_input),
        policy_resource_id=str(runtime.resource_id or ""),
        output_transport_id=output_transport_id,
    )


def materialize_desktop_actuation_product(
    plan: Any,
    *,
    run_id: str,
    scene_state_provider: Callable[..., Any] | None,
    input_service: Any | None = None,
    external_integration_host: Any | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    existing_goal_dispatch_executor: Callable[..., Any] | None = None,
    existing_input_executor: Callable[..., Any] | None = None,
    dry_run_input_requested: bool = False,
    replay_monotonic_fn: Callable[[], float] | None = None,
    external_input_authorization: Any | None = None,
    atomic_input_authorization: Any | None = None,
    supervised_desktop_authorization: Any | None = None,
    input_window_service: Any | None = None,
    window_target_lease_provider: Callable[[str], ResolvedRuntimeWindowLease] | None = None,
    window_target_lease_validator: Callable[[ResolvedRuntimeWindowLease], Any] | None = None,
    now_ms: Callable[[], int] | None = None,
    latest_scene_state_peek: Callable[[], Mapping[str, Any] | None] | None = None,
    fresh_scene_state_awaiter: Callable[..., Any] | None = None,
    cancel_requested: Callable[[], bool] | None = None,
    emergency_stop_requested: Callable[[], bool] | None = None,
    human_takeover_requested: Callable[[], bool] | None = None,
    live_control_diagnostics_observer: Callable[[Mapping[str, Any]], Any] | None = None,
    desktop_scope_geometry: Callable[[], Mapping[str, Any]] | None = None,
    host_physical_hid_ownership: InputOwnership | None = None,
    strategy_utility_projector: Callable[..., Any] | None = None,
) -> DesktopActuationProductRuntime:
    """Materialize all canonical desktop-actuation capabilities under one topology.

    DA1 deliberately does not create a second dispatcher. Existing Generic,
    Atomic and Supervised products remain the concrete adapters consumed by the
    unique Runner. This function is the one host-owned materialization point
    that classifies provider authority and shares the physical-HID ownership
    lease across every current foreground-physical family.
    """

    from automation_studio.services.input_service import InputService

    settings = dict(getattr(plan, "settings", {}) or {})
    if settings.get("execution_scope") in {"DISPLAY", "DESKTOP"} and settings.get("real_input"):
        if not settings.get("supervised_broad_desktop"):
            raise DesktopActuationProductError("EXECUTION_SCOPE_SUPERVISED_INPUT_REQUIRED")
        if human_takeover_requested is None:
            raise DesktopActuationProductError("EXECUTION_SCOPE_HUMAN_TAKEOVER_REQUIRED")
    if dry_run_input_requested:
        if settings.get("real_input") is not False or settings.get("dry_run") is not True:
            raise DesktopActuationProductError("DRY_RUN_INPUT_EXECUTION_MODE_MISMATCH")
        if any(item is not None for item in (
            external_input_authorization, atomic_input_authorization, supervised_desktop_authorization,
        )) or bool(settings.get("supervised_broad_desktop", False)):
            raise DesktopActuationProductError("DRY_RUN_INPUT_AUTHORIZATION_CONFLICT")
    effective_input_service = input_service or InputService(external_integration_host=external_integration_host)
    if host_physical_hid_ownership is not None and not isinstance(host_physical_hid_ownership, InputOwnership):
        raise DesktopActuationProductError("DESKTOP_ACTUATION_HOST_PHYSICAL_HID_OWNERSHIP_TYPE_INVALID")
    physical_hid_ownership = (
        host_physical_hid_ownership
        if host_physical_hid_ownership is not None
        else InputOwnership()
    )
    simulation_ownership = InputOwnership()
    exact_window_ownerships: dict[str, InputOwnership] = {}
    external_capability_ownerships: dict[str, InputOwnership] = {}

    def ownership_resolver(backend_id: str, target_identity: str, real_input: bool) -> InputOwnership:
        if not real_input:
            return simulation_ownership
        provider = _runtime_provider_contract(effective_input_service, backend_id)
        if provider.ownership_domain == ACTUATION_OWNERSHIP_PHYSICAL_HID:
            return physical_hid_ownership
        if provider.ownership_domain == ACTUATION_OWNERSHIP_EXACT_WINDOW:
            key = str(target_identity or backend_id or "exact_window")
            return exact_window_ownerships.setdefault(key, InputOwnership())
        if provider.ownership_domain == ACTUATION_OWNERSHIP_EXTERNAL_CAPABILITY:
            key = str(target_identity or backend_id or "external_capability")
            return external_capability_ownerships.setdefault(key, InputOwnership())
        raise DesktopActuationProductError(
            f"DESKTOP_ACTUATION_OWNERSHIP_DOMAIN_NOT_MATERIALIZED:{provider.ownership_domain}:{backend_id}"
        )
    settings = dict(getattr(plan, "settings", {}) or {})
    real_input_requested = bool(settings.get("real_input", False))
    supervised_real_requested = bool(
        settings.get("supervised_broad_desktop", False)
        or supervised_desktop_authorization is not None
    )

    generic_runtime = materialize_generic_input_product(
        plan,
        scene_state_provider=scene_state_provider,
        input_service=effective_input_service,
        sleep_fn=sleep_fn,
        existing_goal_dispatch_executor=existing_goal_dispatch_executor,
        external_input_authorization=external_input_authorization,
        input_window_service=input_window_service,
        window_target_lease_provider=window_target_lease_provider,
        window_target_lease_validator=window_target_lease_validator,
        now_ms=now_ms,
        input_ownership=(physical_hid_ownership if real_input_requested else simulation_ownership),
        input_ownership_resolver=ownership_resolver,
    )

    atomic_runtime = materialize_atomic_input_product(
        plan,
        input_service=effective_input_service,
        existing_input_executor=existing_input_executor,
        atomic_input_authorization=atomic_input_authorization,
        input_window_service=input_window_service,
        window_target_lease_provider=window_target_lease_provider,
        window_target_lease_validator=window_target_lease_validator,
        now_ms=now_ms,
        input_ownership=physical_hid_ownership,
        input_ownership_resolver=ownership_resolver,
    )

    supervised_runtime = materialize_supervised_desktop_io_product(
        plan,
        run_id=str(run_id or ""),
        real_requested=supervised_real_requested,
        input_service=effective_input_service,
        input_window_service=input_window_service,
        window_target_lease_provider=window_target_lease_provider,
        window_target_lease_validator=window_target_lease_validator,
        authorization=supervised_desktop_authorization,
        now_ms=now_ms,
        latest_scene_state_peek=latest_scene_state_peek,
        fresh_scene_state_awaiter=fresh_scene_state_awaiter,
        cancel_requested=cancel_requested,
        emergency_stop_requested=emergency_stop_requested,
        human_takeover_requested=human_takeover_requested,
        live_control_diagnostics_observer=live_control_diagnostics_observer,
        input_ownership=(physical_hid_ownership if supervised_real_requested else simulation_ownership),
        input_ownership_resolver=ownership_resolver,
        desktop_scope_geometry=desktop_scope_geometry,
        strategy_utility_projector=strategy_utility_projector,
    )

    if supervised_runtime is not None and atomic_runtime is not None:
        raise DesktopActuationProductError(
            "DESKTOP_ACTUATION_INPUT_EXECUTOR_AMBIGUOUS: atomic compatibility and supervised desktop cannot coexist"
        )
    if supervised_runtime is not None and existing_input_executor is not None:
        raise DesktopActuationProductError(
            "DESKTOP_ACTUATION_HOST_INPUT_EXECUTOR_CONFLICT: supervised desktop cannot coexist with a second host input_executor"
        )

    dry_run_input = None
    if (
        dry_run_input_requested
        and existing_input_executor is None
        and atomic_runtime is None
        and supervised_runtime is None
    ):
        dry_run_input = DryRunInputExecutor(
            input_service=effective_input_service,
            run_id=str(run_id),
            cancel_requested=cancel_requested,
            latest_scene_state_peek=latest_scene_state_peek,
            replay_monotonic_fn=replay_monotonic_fn,
        )

    bindings: list[ActuationFamilyBinding] = []
    if generic_runtime is not None:
        bindings.append(_binding_for_generic(generic_runtime, effective_input_service))
    if atomic_runtime is not None:
        bindings.append(_binding_for_atomic(atomic_runtime, effective_input_service))
    if supervised_runtime is not None:
        bindings.append(_binding_for_supervised(supervised_runtime, effective_input_service))
    if dry_run_input is not None:
        bindings.append(ActuationFamilyBinding(
            family="dry_run_input",
            executor_surface="input_executor",
            backend_id="dry_run",
            provider=_runtime_provider_contract(effective_input_service, "dry_run"),
            real_input=False,
        ))

    for binding in bindings:
        runtime_ownership = None
        if binding.family == ACTUATION_FAMILY_GENERIC and generic_runtime is not None:
            runtime_ownership = getattr(generic_runtime.driver, "ownership", None)
        elif binding.family == ACTUATION_FAMILY_ATOMIC and atomic_runtime is not None:
            runtime_ownership = atomic_runtime.ownership
        elif binding.family == ACTUATION_FAMILY_SUPERVISED and supervised_runtime is not None:
            runtime_ownership = supervised_runtime.ownership

        if binding.real_input and binding.provider.ownership_domain == ACTUATION_OWNERSHIP_PHYSICAL_HID:
            if runtime_ownership is not physical_hid_ownership:
                raise DesktopActuationProductError(
                    f"DESKTOP_ACTUATION_PHYSICAL_HID_OWNERSHIP_NOT_SHARED:{binding.family}"
                )
        if binding.real_input and binding.provider.ownership_domain == ACTUATION_OWNERSHIP_EXACT_WINDOW:
            if runtime_ownership is physical_hid_ownership or all(runtime_ownership is not item for item in exact_window_ownerships.values()):
                raise DesktopActuationProductError(
                    f"DESKTOP_ACTUATION_EXACT_WINDOW_OWNERSHIP_NOT_ISOLATED:{binding.family}"
                )
        if binding.real_input and binding.provider.ownership_domain == ACTUATION_OWNERSHIP_EXTERNAL_CAPABILITY:
            if (
                runtime_ownership is physical_hid_ownership
                or any(runtime_ownership is item for item in exact_window_ownerships.values())
                or all(runtime_ownership is not item for item in external_capability_ownerships.values())
            ):
                raise DesktopActuationProductError(
                    f"DESKTOP_ACTUATION_EXTERNAL_CAPABILITY_OWNERSHIP_NOT_ISOLATED:{binding.family}"
                )

    if supervised_runtime is not None:
        for transport_id, payload in dict(
            supervised_runtime.output_transport_bindings or {}
        ).items():
            backend_id = str(dict(payload).get("backend_id", "") or "")
            provider = _runtime_provider_contract(
                effective_input_service, backend_id
            )
            runtime_ownership = supervised_runtime.ownership_for_transport(
                transport_id
            )
            if (
                supervised_runtime.real_input
                and provider.ownership_domain == ACTUATION_OWNERSHIP_PHYSICAL_HID
                and runtime_ownership is not physical_hid_ownership
            ):
                raise DesktopActuationProductError(
                    "DESKTOP_ACTUATION_PHYSICAL_HID_OWNERSHIP_NOT_SHARED:"
                    f"{ACTUATION_FAMILY_SUPERVISED}:{transport_id}"
                )
            if (
                supervised_runtime.real_input
                and provider.ownership_domain == ACTUATION_OWNERSHIP_EXACT_WINDOW
                and (
                    runtime_ownership is physical_hid_ownership
                    or all(
                        runtime_ownership is not item
                        for item in exact_window_ownerships.values()
                    )
                )
            ):
                raise DesktopActuationProductError(
                    "DESKTOP_ACTUATION_EXACT_WINDOW_OWNERSHIP_NOT_ISOLATED:"
                    f"{ACTUATION_FAMILY_SUPERVISED}:{transport_id}"
                )
            if (
                supervised_runtime.real_input
                and provider.ownership_domain
                == ACTUATION_OWNERSHIP_EXTERNAL_CAPABILITY
                and (
                    runtime_ownership is physical_hid_ownership
                    or any(
                        runtime_ownership is item
                        for item in exact_window_ownerships.values()
                    )
                    or all(
                        runtime_ownership is not item
                        for item in external_capability_ownerships.values()
                    )
                )
            ):
                raise DesktopActuationProductError(
                    "DESKTOP_ACTUATION_EXTERNAL_CAPABILITY_OWNERSHIP_NOT_ISOLATED:"
                    f"{ACTUATION_FAMILY_SUPERVISED}:{transport_id}"
                )

    return DesktopActuationProductRuntime(
        generic_runtime=generic_runtime,
        atomic_runtime=atomic_runtime,
        supervised_runtime=supervised_runtime,
        physical_hid_ownership=physical_hid_ownership,
        physical_hid_ownership_host_supplied=host_physical_hid_ownership is not None,
        exact_window_ownerships=exact_window_ownerships,
        external_capability_ownerships=external_capability_ownerships,
        family_bindings=tuple(bindings),
        dry_run_input=dry_run_input,
    )


__all__ = [
    "DESKTOP_ACTUATION_PRODUCT_SCHEMA",
    "DESKTOP_ACTUATION_PRODUCT_CONTRACT",
    "ACTUATION_FAMILY_GENERIC",
    "ACTUATION_FAMILY_ATOMIC",
    "ACTUATION_FAMILY_SUPERVISED",
    "DesktopActuationProductError",
    "ActuationFamilyBinding",
    "DesktopActuationProductRuntime",
    "materialize_desktop_actuation_product",
]
