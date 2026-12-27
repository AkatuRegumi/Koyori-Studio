from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Callable

from automation_studio.runtime_plan.run_history import RunHistory
from automation_studio.capability_recovery import RECOVERY_MISS, RECOVERY_PORT
from automation_studio.capability_service_registry import (
    CapabilityServiceRegistry,
)
from automation_studio.runtime_plan.models import (
    RuntimeCapabilityDefinition,
    RuntimeCapabilityInvocationInputs,
    RuntimeNode,
    RuntimePlan,
)

CAPABILITY_INVOCATION_FRAME_SCHEMA = "capability_invocation_frame_v0_1"
CAPABILITY_INVOCATION_RESULT_SCHEMA = "capability_invocation_result_v0_1"
CAPABILITY_INVOCATION_RECEIPT_SCHEMA = "capability_invocation_receipt_v0_1"
CAPABILITY_INVOCATION_CLEANUP_RECEIPT_SCHEMA = "capability_invocation_cleanup_receipt_v0_1"
CAPABILITY_INVOCATION_LIFECYCLE_CONTRACT = (
    "runner_managed_static_inline_capability_invocation_frame_typed_terminal_"
    "result_receipt_parent_cancel_deadline_local_state_cleanup_v0_1"
)

_TERMINAL_STATUSES = {"SUCCEEDED", "FAILED", "CANCELLED", "STOPPED", "TIMED_OUT"}


def _payload_value(payload: Any, port: str) -> Any:
    if not isinstance(payload, dict):
        return None
    key = str(port or "")
    if key in payload:
        return deepcopy(payload[key])
    if key in {"success", "failure", "timeout", "exec_out", "exec_in"}:
        return None
    if "result" in payload:
        return deepcopy(payload["result"])
    if "value" in payload:
        return deepcopy(payload["value"])
    return None


def _status_for_interrupt(interrupt: str) -> str:
    value = str(interrupt or "").lower()
    if value == "cancelled":
        return "CANCELLED"
    if value in {"stopped", "stopping"}:
        return "STOPPED"
    if value == "timeout":
        return "TIMED_OUT"
    return "FAILED"


@dataclass(frozen=True)
class CapabilityLifecycleEvent:
    event: str
    invocation_id: str
    import_id: str
    instance_path: str
    detail: str = ""
    terminal_evidence: dict[str, Any] | None = None
    terminal_result: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "event": self.event,
            "invocation_id": self.invocation_id,
            "import_id": self.import_id,
            "instance_path": self.instance_path,
            "detail": self.detail,
        }


class CapabilityInvocationLifecycleManager:
    """Runner-owned lifecycle projection for statically flattened capabilities.

    This manager does not execute child graphs and does not select a second
    runtime. The standard compiler has already flattened every capability into
    the one RuntimePlan. The unique Runner calls this manager at node entry,
    node exit and terminal cleanup so each invocation gets an exact frame,
    isolated local state, typed terminal result and terminal-once receipt.
    """

    def __init__(
        self,
        plan: RuntimePlan,
        *,
        run_id: str,
        clock_ns: Callable[[], int],
        history_limit: int | None = None,
    ) -> None:
        self.plan = plan
        self.run_id = str(run_id or "")
        self.clock_ns = clock_ns
        self.definitions: dict[str, RuntimeCapabilityDefinition] = {
            str(item.import_id): item
            for item in list(getattr(plan, "capability_definitions", []) or [])
            if str(getattr(item, "import_id", "") or "")
        }
        self.input_records: dict[str, RuntimeCapabilityInvocationInputs] = {
            str(item.import_id): item
            for item in list(getattr(plan, "capability_invocation_inputs", []) or [])
            if str(getattr(item, "import_id", "") or "")
        }
        self.entry_map: dict[str, RuntimeCapabilityDefinition] = {
            str(item.entry_runtime_node_id): item
            for item in self.definitions.values()
            if str(item.entry_runtime_node_id or "")
        }
        self.instance_map: dict[str, RuntimeCapabilityDefinition] = {
            str(item.instance_path): item
            for item in self.definitions.values()
            if str(item.instance_path or "")
        }
        self._counters: dict[str, int] = {}
        self._active_stack: list[dict[str, Any]] = []
        self._frames = RunHistory[dict[str, Any]](history_limit)
        self._results = RunHistory[dict[str, Any]](history_limit)
        self._receipts = RunHistory[dict[str, Any]](history_limit)
        self._cleanup_receipts = RunHistory[dict[str, Any]](history_limit)
        self.service_registry = CapabilityServiceRegistry(plan, history_limit=history_limit)

    @property
    def enabled(self) -> bool:
        return bool(self.definitions)

    @property
    def active_stack_empty(self) -> bool:
        return not self._active_stack

    def _definition_for_node(self, node: RuntimeNode | None) -> RuntimeCapabilityDefinition | None:
        if node is None:
            return None
        instance_path = str((node.provenance or {}).get("instance_path", "") or "")
        if not instance_path:
            return None
        exact = self.instance_map.get(instance_path)
        if exact is not None:
            return exact
        # Nested canonical instance paths are matched by longest exact prefix.
        candidates = [
            item
            for path, item in self.instance_map.items()
            if path and (instance_path == path or instance_path.startswith(path + "/"))
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda item: len(str(item.instance_path or "")))

    def _active_frame_for_definition(
        self, definition: RuntimeCapabilityDefinition | None
    ) -> dict[str, Any] | None:
        if definition is None:
            return None
        for frame in reversed(self._active_stack):
            if frame.get("import_id") == definition.import_id:
                return frame
        return None

    def active_invocation_id_for(self, node: RuntimeNode | None) -> str:
        definition = self._definition_for_node(node)
        frame = self._active_frame_for_definition(definition)
        return str((frame or {}).get("invocation_id", "") or "")

    def _resolve_typed_inputs(
        self,
        definition: RuntimeCapabilityDefinition,
        data_outputs: dict[str, dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], str]:
        record = self.input_records.get(str(definition.import_id))
        rows = list(getattr(record, "inputs", []) or []) if record is not None else []
        typed: list[dict[str, Any]] = []
        for raw in rows:
            row = dict(raw)
            edge_kind = str(row.get("edge_kind", "") or "")
            port_id = str(row.get("interface_port_id", "") or "")
            source_kind = str(row.get("source_kind", "unbound") or "unbound")
            value: Any = None
            if source_kind == "blueprint_edge":
                source_node = str(row.get("runtime_source_node_id", "") or "")
                source_port = str(row.get("runtime_source_port_id", "") or "")
                if edge_kind == "resource":
                    resource = self.plan.resource_map().get(source_node)
                    if resource is not None:
                        value = deepcopy(resource.value)
                else:
                    value = _payload_value(data_outputs.get(source_node), source_port)
            elif source_kind in {
                "parameter_override",
                "resource_override",
                "interface_default",
            }:
                value = deepcopy(row.get("bound_value"))
            value_present = edge_kind == "exec" or value is not None
            if bool(row.get("required", False)) and not value_present:
                return [], (
                    "CAPABILITY_INVOCATION_REQUIRED_INPUT_MISSING: "
                    f"import={definition.import_id} port={port_id} source={source_kind}"
                )
            typed.append(
                {
                    "interface_port_id": port_id,
                    "edge_kind": edge_kind,
                    "port_type": str(row.get("port_type", "") or ""),
                    "contract_id": str(row.get("contract_id", "") or ""),
                    "source_kind": source_kind,
                    "source_edge_id": str(row.get("source_edge_id", "") or ""),
                    "value_present": bool(value_present),
                    "value": deepcopy(value),
                }
            )
        return typed, ""

    def before_node(
        self,
        node: RuntimeNode | None,
        *,
        data_outputs: dict[str, dict[str, Any]],
    ) -> tuple[CapabilityLifecycleEvent | None, str]:
        if not self.enabled or node is None:
            return None, ""
        if self.service_registry.validation_error:
            return None, self.service_registry.validation_error
        definition = self._definition_for_node(node)
        if definition is None:
            return None, ""
        active = self._active_frame_for_definition(definition)
        if str(node.id) != str(definition.entry_runtime_node_id):
            if active is None:
                return None, (
                    "CAPABILITY_INVOCATION_ENTRY_BYPASSED: "
                    f"import={definition.import_id} node={node.id}"
                )
            return None, ""
        if active is not None:
            return None, (
                "CAPABILITY_INVOCATION_REENTRANT_WHILE_ACTIVE: "
                f"import={definition.import_id} invocation={active.get('invocation_id', '')}"
            )

        typed_inputs, error = self._resolve_typed_inputs(definition, data_outputs)
        if error:
            return None, error
        counter = int(self._counters.get(definition.import_id, 0)) + 1
        self._counters[definition.import_id] = counter
        invocation_id = f"{self.run_id}:{definition.import_id}:{counter}"
        parent_invocation_id = (
            str(self._active_stack[-1].get("invocation_id", ""))
            if self._active_stack
            else ""
        )
        started_ns = int(self.clock_ns())
        service_lease, service_error = self.service_registry.acquire(
            definition,
            invocation_id=invocation_id,
            run_id=self.run_id,
            acquired_ns=started_ns,
        )
        if service_error or service_lease is None:
            return None, service_error or (
                "CAPABILITY_SERVICE_LEASE_ACQUIRE_FAILED: "
                f"import={definition.import_id}"
            )
        timeout_ms = max(1, int(definition.invocation_timeout_ms or 1))
        frame = {
            "schema": CAPABILITY_INVOCATION_FRAME_SCHEMA,
            "contract": CAPABILITY_INVOCATION_LIFECYCLE_CONTRACT,
            "invocation_id": invocation_id,
            "parent_invocation_id": parent_invocation_id,
            "capability_service_id": str(service_lease.get("service_id", "")),
            "capability_service_binding_id": str(service_lease.get("binding_id", "")),
            "capability_service_lease_id": str(service_lease.get("lease_id", "")),
            "run_id": self.run_id,
            "capability_id": str(definition.capability_id),
            "import_id": str(definition.import_id),
            "instance_path": str(definition.instance_path),
            "definition_document_id": str(definition.definition_document_id),
            "entry_runtime_node_id": str(definition.entry_runtime_node_id),
            "capability_revision_or_hash": str(
                definition.capability_revision_or_hash
            ),
            "typed_inputs": typed_inputs,
            "invocation_timeout_ms": timeout_ms,
            "cancel_propagation": bool(definition.cancel_propagation),
            "local_state_policy": str(definition.local_state_policy),
            "result_policy": str(definition.result_policy),
            "cleanup_policy": str(definition.cleanup_policy),
            "started_ns": started_ns,
            "deadline_ns": started_ns + timeout_ms * 1_000_000,
            "finished_ns": 0,
            "elapsed_ms": 0.0,
            "state": "ACTIVE",
            "terminal_once": False,
            "terminal_port": "",
            "local_variables": {},
            "local_timers": {},
            "provenance": dict(definition.provenance or {}),
        }
        self._active_stack.append(frame)
        self._frames.append(frame)
        return CapabilityLifecycleEvent(
            event="capability_invocation_started",
            invocation_id=invocation_id,
            import_id=str(definition.import_id),
            instance_path=str(definition.instance_path),
            detail=f"timeout_ms={timeout_ms}",
        ), ""

    def local_variable_store_for(
        self, node: RuntimeNode | None, global_store: dict[str, Any]
    ) -> dict[str, Any]:
        definition = self._definition_for_node(node)
        frame = self._active_frame_for_definition(definition)
        if frame is None:
            return global_store
        return frame["local_variables"]

    def local_timer_store_for(
        self, node: RuntimeNode | None, global_store: dict[str, float]
    ) -> dict[str, float]:
        definition = self._definition_for_node(node)
        frame = self._active_frame_for_definition(definition)
        if frame is None:
            return global_store
        return frame["local_timers"]

    def deadline_error_for_node(self, node: RuntimeNode | None) -> str:
        definition = self._definition_for_node(node)
        frame = self._active_frame_for_definition(definition)
        if frame is None:
            return ""
        if int(self.clock_ns()) < int(frame.get("deadline_ns", 0) or 0):
            return ""
        return (
            "CAPABILITY_INVOCATION_DEADLINE_EXCEEDED: "
            f"invocation={frame.get('invocation_id', '')} import={frame.get('import_id', '')}"
        )

    def _typed_outputs(
        self,
        definition: RuntimeCapabilityDefinition,
        data_outputs: dict[str, dict[str, Any]],
        *,
        terminal_port: str,
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for port_id, binding in sorted(definition.output_port_bindings.items()):
            edge_kind = str(binding.get("edge_kind", "") or "")
            runtime_node_id = str(binding.get("runtime_node_id", "") or "")
            runtime_port_id = str(binding.get("runtime_port_id", "") or "")
            value = (
                terminal_port == port_id
                if edge_kind == "exec"
                else _payload_value(data_outputs.get(runtime_node_id), runtime_port_id)
            )
            rows.append(
                {
                    "interface_port_id": str(port_id),
                    "edge_kind": edge_kind,
                    "port_type": str(binding.get("port_type", "") or ""),
                    "contract_id": str(binding.get("contract_id", "") or ""),
                    "runtime_node_id": runtime_node_id,
                    "runtime_port_id": runtime_port_id,
                    "value_present": edge_kind == "exec" or value is not None,
                    "value": deepcopy(value),
                }
            )
        return rows

    def _remove_active_frame(self, frame: dict[str, Any]) -> None:
        if self._active_stack and self._active_stack[-1] is frame:
            self._active_stack.pop()
            return
        if frame in self._active_stack:
            self._active_stack.remove(frame)

    def _finalize(
        self,
        frame: dict[str, Any],
        definition: RuntimeCapabilityDefinition,
        *,
        status: str,
        reason: str,
        terminal_port: str,
        data_outputs: dict[str, dict[str, Any]],
        parent_continuation_admitted: bool,
        cancel_propagated: bool,
    ) -> CapabilityLifecycleEvent:
        if bool(frame.get("terminal_once", False)):
            return CapabilityLifecycleEvent(
                event="capability_invocation_terminal_duplicate_ignored",
                invocation_id=str(frame.get("invocation_id", "")),
                import_id=str(frame.get("import_id", "")),
                instance_path=str(frame.get("instance_path", "")),
                detail=reason,
            )
        finished_ns = int(self.clock_ns())
        local_variables_snapshot = deepcopy(frame.get("local_variables", {}))
        local_timers_snapshot = deepcopy(frame.get("local_timers", {}))
        frame["finished_ns"] = finished_ns
        frame["elapsed_ms"] = round(
            max(0, finished_ns - int(frame.get("started_ns", finished_ns))) / 1_000_000,
            3,
        )
        frame["state"] = status
        frame["terminal_once"] = True
        frame["terminal_port"] = str(terminal_port or "")
        frame["local_state_snapshot"] = {
            "variables": local_variables_snapshot,
            "timers": local_timers_snapshot,
        }
        typed_outputs = self._typed_outputs(
            definition,
            data_outputs,
            terminal_port=str(terminal_port or ""),
        )
        service_lease, service_release_error = self.service_registry.release(
            binding_id=str(frame.get("capability_service_binding_id", "")),
            lease_id=str(frame.get("capability_service_lease_id", "")),
            released_ns=finished_ns,
            reason=f"{status}:{reason}",
        )
        service_lease_released = service_release_error == "" and service_lease is not None
        if service_release_error:
            status = "FAILED"
            reason = service_release_error
            parent_continuation_admitted = False
        frame["state"] = status
        frame["terminal_reason"] = str(reason or "")
        result = {
            "schema": CAPABILITY_INVOCATION_RESULT_SCHEMA,
            "contract": CAPABILITY_INVOCATION_LIFECYCLE_CONTRACT,
            "invocation_id": str(frame.get("invocation_id", "")),
            "parent_invocation_id": str(frame.get("parent_invocation_id", "")),
            "run_id": self.run_id,
            "capability_id": str(definition.capability_id),
            "import_id": str(definition.import_id),
            "instance_path": str(definition.instance_path),
            "capability_service_id": str(frame.get("capability_service_id", "")),
            "capability_service_binding_id": str(
                frame.get("capability_service_binding_id", "")
            ),
            "capability_service_lease_id": str(
                frame.get("capability_service_lease_id", "")
            ),
            "status": status,
            "ok": status == "SUCCEEDED",
            "terminal_port": str(terminal_port or ""),
            "reason": str(reason or ""),
            "typed_outputs": typed_outputs,
            "elapsed_ms": frame["elapsed_ms"],
            "provenance": dict(definition.provenance or {}),
        }
        receipt = {
            "schema": CAPABILITY_INVOCATION_RECEIPT_SCHEMA,
            "contract": CAPABILITY_INVOCATION_LIFECYCLE_CONTRACT,
            "invocation_id": str(frame.get("invocation_id", "")),
            "run_id": self.run_id,
            "capability_id": str(definition.capability_id),
            "import_id": str(definition.import_id),
            "instance_path": str(definition.instance_path),
            "capability_service_id": str(frame.get("capability_service_id", "")),
            "capability_service_binding_id": str(
                frame.get("capability_service_binding_id", "")
            ),
            "capability_service_lease_id": str(
                frame.get("capability_service_lease_id", "")
            ),
            "terminal_status": status,
            "terminal_once": True,
            "parent_continuation_admitted": bool(parent_continuation_admitted),
            "cancel_propagated": bool(cancel_propagated),
            "deadline_enforced": True,
            "result_schema": CAPABILITY_INVOCATION_RESULT_SCHEMA,
            "cleanup_schema": CAPABILITY_INVOCATION_CLEANUP_RECEIPT_SCHEMA,
            "provenance": dict(definition.provenance or {}),
        }
        cleanup = {
            "schema": CAPABILITY_INVOCATION_CLEANUP_RECEIPT_SCHEMA,
            "contract": CAPABILITY_INVOCATION_LIFECYCLE_CONTRACT,
            "invocation_id": str(frame.get("invocation_id", "")),
            "run_id": self.run_id,
            "import_id": str(definition.import_id),
            "instance_path": str(definition.instance_path),
            "local_variable_count_before_release": len(local_variables_snapshot),
            "local_timer_count_before_release": len(local_timers_snapshot),
            "temporary_resource_count": 0,
            "capability_service_lease_id": str(
                frame.get("capability_service_lease_id", "")
            ),
            "capability_service_lease_released": bool(service_lease_released),
            "capability_service_release_error": str(service_release_error or ""),
            "local_variables_released": True,
            "local_timers_released": True,
            "temporary_resources_released": True,
            "cleanup_complete": bool(service_lease_released),
            "terminal_once": True,
        }
        frame["local_variables"].clear()
        frame["local_timers"].clear()
        self._results.append(result)
        self._receipts.append(receipt)
        self._cleanup_receipts.append(cleanup)
        self._remove_active_frame(frame)
        return CapabilityLifecycleEvent(
            event="capability_invocation_terminal",
            invocation_id=str(frame.get("invocation_id", "")),
            import_id=str(definition.import_id),
            instance_path=str(definition.instance_path),
            detail=f"status={status} port={terminal_port or '-'} reason={reason}",
            terminal_evidence={"receipt": receipt, "cleanup": cleanup} if self._receipts.maxlen is not None else None,
            terminal_result=result,
        )

    def after_node(
        self,
        node: RuntimeNode | None,
        *,
        outcome: str,
        data_outputs: dict[str, dict[str, Any]],
    ) -> tuple[CapabilityLifecycleEvent | None, str]:
        if not self.enabled or node is None:
            return None, ""
        if self.service_registry.validation_error:
            return None, self.service_registry.validation_error
        definition = self._definition_for_node(node)
        frame = self._active_frame_for_definition(definition)
        if definition is None or frame is None:
            return None, ""
        deadline_error = self.deadline_error_for_node(node)
        if deadline_error:
            event = self._finalize(
                frame,
                definition,
                status="TIMED_OUT",
                reason=deadline_error,
                terminal_port="",
                data_outputs=data_outputs,
                parent_continuation_admitted=False,
                cancel_propagated=False,
            )
            return event, deadline_error
        if outcome == RECOVERY_PORT:
            event = self._finalize(
                frame, definition, status="FAILED", reason=RECOVERY_MISS, terminal_port=RECOVERY_PORT,
                data_outputs=data_outputs, parent_continuation_admitted=True, cancel_propagated=False,
            )
            reason = event.terminal_result["reason"]
            return event, "" if reason == RECOVERY_MISS else reason
        terminal_port = ""
        for port_id, binding in definition.output_port_bindings.items():
            if str(binding.get("edge_kind", "") or "") != "exec":
                continue
            if (
                str(binding.get("runtime_node_id", "") or "") == str(node.id)
                and str(binding.get("runtime_port_id", "") or "") == str(outcome)
            ):
                terminal_port = str(port_id)
                break
        if not terminal_port:
            return None, ""
        status = "SUCCEEDED" if str(outcome) not in {"failure", "timeout"} else (
            "TIMED_OUT" if str(outcome) == "timeout" else "FAILED"
        )
        event = self._finalize(
            frame,
            definition,
            status=status,
            reason=f"terminal exec output {terminal_port}",
            terminal_port=terminal_port,
            data_outputs=data_outputs,
            parent_continuation_admitted=status == "SUCCEEDED",
            cancel_propagated=False,
        )
        return event, ""

    def finalize_active(
        self,
        *,
        interrupt: str,
        reason: str,
        data_outputs: dict[str, dict[str, Any]],
    ) -> list[CapabilityLifecycleEvent]:
        events: list[CapabilityLifecycleEvent] = []
        status = _status_for_interrupt(interrupt)
        for frame in list(reversed(self._active_stack)):
            definition = self.definitions.get(str(frame.get("import_id", "")))
            if definition is None:
                self._remove_active_frame(frame)
                continue
            events.append(
                self._finalize(
                    frame,
                    definition,
                    status=status,
                    reason=str(reason or interrupt or status),
                    terminal_port="",
                    data_outputs=data_outputs,
                    parent_continuation_admitted=False,
                    cancel_propagated=status in {"CANCELLED", "STOPPED", "TIMED_OUT"},
                )
            )
        return events

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": "capability_invocation_lifecycle_snapshot_v0_1",
            "contract": CAPABILITY_INVOCATION_LIFECYCLE_CONTRACT,
            "enabled": self.enabled,
            "frame_count": self._frames.total,
            "result_count": self._results.total,
            "receipt_count": self._receipts.total,
            "cleanup_receipt_count": self._cleanup_receipts.total,
            "active_stack_size": len(self._active_stack),
            "active_stack_empty": self.active_stack_empty,
            "frames": deepcopy(list(self._frames)),
            "results": deepcopy(list(self._results)),
            "receipts": deepcopy(list(self._receipts)),
            "cleanup_receipts": deepcopy(list(self._cleanup_receipts)),
            **({"history_retention": {
                "capability_invocation_frames": self._frames.retention(),
                "capability_invocation_results": self._results.retention(),
                "capability_invocation_receipts": self._receipts.retention(),
                "capability_cleanup_receipts": self._cleanup_receipts.retention(),
            }} if self._frames.maxlen is not None else {}),
            "service_registry": self.service_registry.snapshot(),
        }


__all__ = [
    "CAPABILITY_INVOCATION_FRAME_SCHEMA",
    "CAPABILITY_INVOCATION_RESULT_SCHEMA",
    "CAPABILITY_INVOCATION_RECEIPT_SCHEMA",
    "CAPABILITY_INVOCATION_CLEANUP_RECEIPT_SCHEMA",
    "CAPABILITY_INVOCATION_LIFECYCLE_CONTRACT",
    "CapabilityLifecycleEvent",
    "CapabilityInvocationLifecycleManager",
]
