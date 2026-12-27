from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from typing import Any

from automation_studio.runtime_plan.run_history import RunHistory
from automation_studio.runtime_plan.models import (
    RuntimeCapabilityDefinition,
    RuntimeCapabilityServiceBinding,
    RuntimeCapabilityServiceDescriptor,
    RuntimePlan,
)

CAPABILITY_SERVICE_REGISTRY_SCHEMA = "capability_service_registry_snapshot_v0_1"
CAPABILITY_SERVICE_REGISTRY_CONTRACT = (
    "host_owned_typed_capability_service_registry_exact_compiler_binding_"
    "runner_managed_invocation_lease_no_second_dispatcher_v0_1"
)
CAPABILITY_SERVICE_LEASE_SCHEMA = "capability_service_lease_v0_1"
CAPABILITY_SERVICE_RESOLUTION_RECEIPT_SCHEMA = (
    "capability_service_resolution_receipt_v0_1"
)


def _canonical_payload(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def capability_service_contract_hash(
    *,
    capability_id: str,
    capability_revision_or_hash: str,
    interface_id: str,
    interface_revision_or_hash: str,
    lifecycle_model: str,
    port_contracts: dict[str, str],
) -> str:
    payload = {
        "capability_id": str(capability_id or ""),
        "capability_revision_or_hash": str(capability_revision_or_hash or ""),
        "interface_id": str(interface_id or ""),
        "interface_revision_or_hash": str(interface_revision_or_hash or ""),
        "lifecycle_model": str(lifecycle_model or ""),
        "port_contracts": {
            str(key): str(value)
            for key, value in sorted(dict(port_contracts or {}).items())
        },
    }
    return "sha256:" + hashlib.sha256(_canonical_payload(payload).encode("utf-8")).hexdigest()


def capability_service_id(contract_hash: str) -> str:
    digest = str(contract_hash or "").removeprefix("sha256:")
    return f"capability.service.{digest[:24]}" if digest else ""


def capability_service_binding_id(import_id: str, instance_path: str) -> str:
    payload = f"{str(import_id or '')}\n{str(instance_path or '')}"
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"capability.binding.{digest[:24]}"


@dataclass(frozen=True)
class CapabilityServiceResolution:
    descriptor: RuntimeCapabilityServiceDescriptor
    binding: RuntimeCapabilityServiceBinding


class CapabilityServiceRegistry:
    """Immutable host-owned registry for compiler-owned capability services.

    The registry resolves and leases exact typed capability services.  It never
    executes RuntimeNodes, chooses routes, or dispatches a second runtime path.
    Node execution remains exclusively owned by the existing RuntimePlan Runner.
    """

    def __init__(self, plan: RuntimePlan, *, history_limit: int | None = None) -> None:
        self._descriptors: dict[str, RuntimeCapabilityServiceDescriptor] = {}
        self._bindings: dict[str, RuntimeCapabilityServiceBinding] = {}
        self._bindings_by_import: dict[str, RuntimeCapabilityServiceBinding] = {}
        self._definitions = plan.capability_definition_map()
        self._active_leases: dict[str, dict[str, Any]] = {}
        self._leases = RunHistory[dict[str, Any]](history_limit)
        self._resolution_receipts = RunHistory[dict[str, Any]](history_limit)
        self._lease_counters: dict[str, int] = {}
        self.validation_error = ""
        self._load(plan)

    @property
    def enabled(self) -> bool:
        return bool(self._bindings)

    @property
    def active_lease_count(self) -> int:
        return len(self._active_leases)

    @property
    def active_leases_empty(self) -> bool:
        return not self._active_leases

    @property
    def dispatch_enabled(self) -> bool:
        return False

    def _fail(self, code: str, detail: str) -> None:
        if not self.validation_error:
            self.validation_error = f"{code}: {detail}"

    def _load(self, plan: RuntimePlan) -> None:
        for descriptor in list(plan.capability_services or []):
            service_id = str(descriptor.service_id or "")
            if not service_id:
                self._fail("CAPABILITY_SERVICE_ID_EMPTY", "service descriptor has empty service_id")
                continue
            existing = self._descriptors.get(service_id)
            if existing is not None and existing.to_dict() != descriptor.to_dict():
                self._fail(
                    "CAPABILITY_SERVICE_DUPLICATE_MISMATCH",
                    f"service_id={service_id}",
                )
                continue
            expected_hash = capability_service_contract_hash(
                capability_id=descriptor.capability_id,
                capability_revision_or_hash=descriptor.capability_revision_or_hash,
                interface_id=descriptor.interface_id,
                interface_revision_or_hash=descriptor.interface_revision_or_hash,
                lifecycle_model=descriptor.lifecycle_model,
                port_contracts=descriptor.port_contracts,
            )
            if str(descriptor.service_contract_hash or "") != expected_hash:
                self._fail(
                    "CAPABILITY_SERVICE_CONTRACT_HASH_MISMATCH",
                    f"service_id={service_id}",
                )
            if capability_service_id(expected_hash) != service_id:
                self._fail(
                    "CAPABILITY_SERVICE_ID_HASH_MISMATCH",
                    f"service_id={service_id}",
                )
            self._descriptors[service_id] = descriptor

        for binding in list(plan.capability_service_bindings or []):
            binding_id = str(binding.binding_id or "")
            import_id = str(binding.import_id or "")
            if not binding_id or not import_id:
                self._fail(
                    "CAPABILITY_SERVICE_BINDING_ID_EMPTY",
                    f"binding_id={binding_id or '<empty>'} import_id={import_id or '<empty>'}",
                )
                continue
            if binding_id in self._bindings:
                self._fail(
                    "CAPABILITY_SERVICE_BINDING_DUPLICATE",
                    f"binding_id={binding_id}",
                )
                continue
            if import_id in self._bindings_by_import:
                self._fail(
                    "CAPABILITY_SERVICE_IMPORT_DUPLICATE_BINDING",
                    f"import_id={import_id}",
                )
                continue
            descriptor = self._descriptors.get(str(binding.service_id or ""))
            definition = self._definitions.get(import_id)
            if descriptor is None:
                self._fail(
                    "CAPABILITY_SERVICE_DESCRIPTOR_NOT_FOUND",
                    f"binding_id={binding_id} service_id={binding.service_id}",
                )
            if definition is None:
                self._fail(
                    "CAPABILITY_SERVICE_DEFINITION_NOT_FOUND",
                    f"binding_id={binding_id} import_id={import_id}",
                )
            if descriptor is not None and definition is not None:
                mismatch = self._definition_mismatch(definition, descriptor, binding)
                if mismatch:
                    self._fail("CAPABILITY_SERVICE_BINDING_MISMATCH", mismatch)
            self._bindings[binding_id] = binding
            self._bindings_by_import[import_id] = binding

        if self._definitions and not self._bindings:
            self._fail(
                "CAPABILITY_SERVICE_BINDINGS_REQUIRED",
                "RuntimeCapabilityDefinitions exist without compiler-owned service bindings",
            )
        for import_id in sorted(self._definitions):
            if import_id not in self._bindings_by_import:
                self._fail(
                    "CAPABILITY_SERVICE_IMPORT_UNBOUND",
                    f"import_id={import_id}",
                )

    @staticmethod
    def _definition_mismatch(
        definition: RuntimeCapabilityDefinition,
        descriptor: RuntimeCapabilityServiceDescriptor,
        binding: RuntimeCapabilityServiceBinding,
    ) -> str:
        pairs = (
            ("capability_id", definition.capability_id, descriptor.capability_id),
            (
                "capability_revision_or_hash",
                definition.capability_revision_or_hash,
                descriptor.capability_revision_or_hash,
            ),
            ("interface_id", definition.interface_id, descriptor.interface_id),
            (
                "interface_revision_or_hash",
                definition.interface_revision_or_hash,
                descriptor.interface_revision_or_hash,
            ),
            ("lifecycle_model", definition.lifecycle_model, descriptor.lifecycle_model),
            ("port_contracts", definition.port_contracts, descriptor.port_contracts),
            ("binding.import_id", definition.import_id, binding.import_id),
            ("binding.instance_path", definition.instance_path, binding.instance_path),
            (
                "binding.definition_document_id",
                definition.definition_document_id,
                binding.definition_document_id,
            ),
            (
                "binding.service_contract_hash",
                descriptor.service_contract_hash,
                binding.service_contract_hash,
            ),
            (
                "binding.invocation_timeout_ms",
                int(definition.invocation_timeout_ms),
                int(binding.invocation_timeout_ms),
            ),
        )
        for label, left, right in pairs:
            if left != right:
                return f"{label} mismatch for import_id={definition.import_id}"
        expected_binding_id = capability_service_binding_id(
            definition.import_id, definition.instance_path
        )
        if str(binding.binding_id or "") != expected_binding_id:
            return f"binding_id mismatch for import_id={definition.import_id}"
        return ""

    def resolve_definition(
        self, definition: RuntimeCapabilityDefinition
    ) -> tuple[CapabilityServiceResolution | None, str]:
        if self.validation_error:
            return None, self.validation_error
        binding = self._bindings_by_import.get(str(definition.import_id or ""))
        if binding is None:
            return None, (
                "CAPABILITY_SERVICE_BINDING_NOT_FOUND: "
                f"import_id={definition.import_id}"
            )
        descriptor = self._descriptors.get(str(binding.service_id or ""))
        if descriptor is None:
            return None, (
                "CAPABILITY_SERVICE_DESCRIPTOR_NOT_FOUND: "
                f"service_id={binding.service_id}"
            )
        mismatch = self._definition_mismatch(definition, descriptor, binding)
        if mismatch:
            return None, f"CAPABILITY_SERVICE_BINDING_MISMATCH: {mismatch}"
        return CapabilityServiceResolution(descriptor=descriptor, binding=binding), ""

    def acquire(
        self,
        definition: RuntimeCapabilityDefinition,
        *,
        invocation_id: str,
        run_id: str,
        acquired_ns: int,
    ) -> tuple[dict[str, Any] | None, str]:
        resolution, error = self.resolve_definition(definition)
        if error or resolution is None:
            return None, error
        binding_id = str(resolution.binding.binding_id)
        if binding_id in self._active_leases:
            return None, (
                "CAPABILITY_SERVICE_BINDING_ALREADY_LEASED: "
                f"binding_id={binding_id} invocation={invocation_id}"
            )
        count = int(self._lease_counters.get(binding_id, 0)) + 1
        self._lease_counters[binding_id] = count
        lease_id = f"{run_id}:{binding_id}:{count}"
        lease = {
            "schema": CAPABILITY_SERVICE_LEASE_SCHEMA,
            "contract": CAPABILITY_SERVICE_REGISTRY_CONTRACT,
            "lease_id": lease_id,
            "run_id": str(run_id or ""),
            "invocation_id": str(invocation_id or ""),
            "service_id": str(resolution.descriptor.service_id),
            "binding_id": binding_id,
            "import_id": str(definition.import_id),
            "instance_path": str(definition.instance_path),
            "service_contract_hash": str(
                resolution.descriptor.service_contract_hash
            ),
            "acquired_ns": int(acquired_ns),
            "released_ns": 0,
            "state": "ACTIVE",
            "release_reason": "",
            "dispatch_enabled": False,
            "runner_owned": True,
        }
        self._active_leases[binding_id] = lease
        self._leases.append(lease)
        self._resolution_receipts.append(
            {
                "schema": CAPABILITY_SERVICE_RESOLUTION_RECEIPT_SCHEMA,
                "contract": CAPABILITY_SERVICE_REGISTRY_CONTRACT,
                "run_id": str(run_id or ""),
                "invocation_id": str(invocation_id or ""),
                "service_id": str(resolution.descriptor.service_id),
                "binding_id": binding_id,
                "import_id": str(definition.import_id),
                "instance_path": str(definition.instance_path),
                "resolved": True,
                "exact_contract": True,
                "host_owned": True,
                "second_dispatcher": False,
            }
        )
        return lease, ""

    def release(
        self,
        *,
        binding_id: str,
        lease_id: str,
        released_ns: int,
        reason: str,
    ) -> tuple[dict[str, Any] | None, str]:
        active = self._active_leases.get(str(binding_id or ""))
        if active is None:
            return None, (
                "CAPABILITY_SERVICE_LEASE_NOT_ACTIVE: "
                f"binding_id={binding_id} lease_id={lease_id}"
            )
        if str(active.get("lease_id", "")) != str(lease_id or ""):
            return None, (
                "CAPABILITY_SERVICE_LEASE_ID_MISMATCH: "
                f"binding_id={binding_id} lease_id={lease_id}"
            )
        active["released_ns"] = int(released_ns)
        active["state"] = "RELEASED"
        active["release_reason"] = str(reason or "")
        self._active_leases.pop(str(binding_id or ""), None)
        return active, ""

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": CAPABILITY_SERVICE_REGISTRY_SCHEMA,
            "contract": CAPABILITY_SERVICE_REGISTRY_CONTRACT,
            "enabled": self.enabled,
            "host_owned": True,
            "dispatch_enabled": False,
            "second_dispatcher": False,
            "validation_error": self.validation_error,
            "service_count": len(self._descriptors),
            "binding_count": len(self._bindings),
            "lease_count": self._leases.total,
            "active_lease_count": len(self._active_leases),
            "active_leases_empty": self.active_leases_empty,
            "services": [
                self._descriptors[key].to_dict() for key in sorted(self._descriptors)
            ],
            "bindings": [
                self._bindings[key].to_dict() for key in sorted(self._bindings)
            ],
            "leases": deepcopy(list(self._leases)),
            "resolution_receipts": deepcopy(list(self._resolution_receipts)),
            **({"history_retention": {"capability_service_leases": self._leases.retention(),
                "capability_service_resolution_receipts": self._resolution_receipts.retention()}}
               if self._leases.maxlen is not None else {}),
        }


__all__ = [
    "CAPABILITY_SERVICE_REGISTRY_SCHEMA",
    "CAPABILITY_SERVICE_REGISTRY_CONTRACT",
    "CAPABILITY_SERVICE_LEASE_SCHEMA",
    "CAPABILITY_SERVICE_RESOLUTION_RECEIPT_SCHEMA",
    "CapabilityServiceResolution",
    "CapabilityServiceRegistry",
    "capability_service_contract_hash",
    "capability_service_id",
    "capability_service_binding_id",
]
