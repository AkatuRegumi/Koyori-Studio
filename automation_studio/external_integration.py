from __future__ import annotations

"""Protocol-neutral contracts for detachable external integrations.

This module deliberately contains no MCP, browser, provider-SDK, RuntimePlan,
Runner, input-backend, or Strategy Memory dependency.  External protocols may
project proposals into these types, but core authority stays with Koyori.
"""

from copy import deepcopy
from dataclasses import dataclass, field
import json
import re
from typing import Any, Mapping


EXTERNAL_INTEGRATION_CONTRACT = "detachable_protocol_neutral_external_integration_boundary_v0_2"
EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA = "external_integration_worker_request_v0_1"
EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA = "external_integration_worker_result_v0_1"
EXTERNAL_INTEGRATION_DISCOVERY_SCHEMA = "external_integration_discovery_v0_1"
EXTERNAL_INTEGRATION_INVOCATION_SCHEMA = "external_integration_invocation_result_v0_1"
EXTERNAL_INTEGRATION_INPUT_REQUIRED_SCHEMA = "external_integration_input_required_v0_1"
EXTERNAL_INTEGRATION_TASK_HANDLE_SCHEMA = "external_integration_task_handle_v0_1"
EXTERNAL_INTEGRATION_HEALTH_SCHEMA = "external_integration_health_v0_1"

EXTERNAL_OPERATION_DISCOVER = "DISCOVER"
EXTERNAL_OPERATION_INVOKE = "INVOKE"
EXTERNAL_OPERATIONS = {EXTERNAL_OPERATION_DISCOVER, EXTERNAL_OPERATION_INVOKE}

EXTERNAL_INVOCATION_PURPOSE_ADVISORY = "ADVISORY"
EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE = "READ_ONLY_EVIDENCE"
EXTERNAL_INVOCATION_PURPOSE_AUTHORIZED_ACTUATION = "AUTHORIZED_ACTUATION"
EXTERNAL_INVOCATION_PURPOSES = {
    EXTERNAL_INVOCATION_PURPOSE_ADVISORY,
    EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE,
    EXTERNAL_INVOCATION_PURPOSE_AUTHORIZED_ACTUATION,
}

EXTERNAL_INVOCATION_AUTHORITY_NONE = "NONE"
EXTERNAL_INVOCATION_AUTHORITY_CANONICAL_OUTPUT_DISPATCH = "CANONICAL_OUTPUT_DISPATCH_FINAL_ADMISSION"
EXTERNAL_INVOCATION_AUTHORITY_CLASSES = {
    EXTERNAL_INVOCATION_AUTHORITY_NONE,
    EXTERNAL_INVOCATION_AUTHORITY_CANONICAL_OUTPUT_DISPATCH,
}

EXTERNAL_RESULT_SUCCEEDED = "SUCCEEDED"
EXTERNAL_RESULT_FAILED = "FAILED"
EXTERNAL_RESULT_INPUT_REQUIRED = "INPUT_REQUIRED"
EXTERNAL_RESULT_STATUSES = {
    EXTERNAL_RESULT_SUCCEEDED,
    EXTERNAL_RESULT_FAILED,
    EXTERNAL_RESULT_INPUT_REQUIRED,
}

EXTERNAL_TASK_PENDING = "PENDING"
EXTERNAL_TASK_RUNNING = "RUNNING"
EXTERNAL_TASK_SUCCEEDED = "SUCCEEDED"
EXTERNAL_TASK_FAILED = "FAILED"
EXTERNAL_TASK_CANCELLED = "CANCELLED"
EXTERNAL_TASK_STATUSES = {
    EXTERNAL_TASK_PENDING,
    EXTERNAL_TASK_RUNNING,
    EXTERNAL_TASK_SUCCEEDED,
    EXTERNAL_TASK_FAILED,
    EXTERNAL_TASK_CANCELLED,
}

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,191}$")


class ExternalIntegrationContractError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = str(code)
        self.detail = str(detail)


def _strict_mapping(payload: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ExternalIntegrationContractError(code)
    return {str(k): deepcopy(v) for k, v in payload.items()}


def _no_extra(payload: Mapping[str, Any], allowed: set[str], *, code: str) -> None:
    additional = sorted(set(payload) - allowed)
    if additional:
        raise ExternalIntegrationContractError(code, ",".join(additional))


def _required_id(value: Any, *, code: str) -> str:
    text = str(value or "").strip()
    if not text or _ID_RE.fullmatch(text) is None:
        raise ExternalIntegrationContractError(code, text[:200])
    return text


def _optional_text(value: Any, *, max_len: int = 4096) -> str:
    text = str(value or "")
    if len(text) > max_len:
        raise ExternalIntegrationContractError("EXTERNAL_INTEGRATION_TEXT_TOO_LONG")
    return text


def _json_object(value: Any, *, code: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ExternalIntegrationContractError(code)
    result = {str(k): deepcopy(v) for k, v in value.items()}
    try:
        json.dumps(result, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ExternalIntegrationContractError(code, str(exc)) from exc
    return result


@dataclass(frozen=True)
class ExternalProviderIdentity:
    provider_id: str
    adapter_id: str
    endpoint_identity: str = ""

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ExternalProviderIdentity":
        data = _strict_mapping(payload, code="EXTERNAL_PROVIDER_IDENTITY_NOT_OBJECT")
        _no_extra(data, {"provider_id", "adapter_id", "endpoint_identity"}, code="EXTERNAL_PROVIDER_IDENTITY_ADDITIONAL_FIELD")
        return cls(
            provider_id=_required_id(data.get("provider_id"), code="EXTERNAL_PROVIDER_ID_INVALID"),
            adapter_id=_required_id(data.get("adapter_id"), code="EXTERNAL_ADAPTER_ID_INVALID"),
            endpoint_identity=_optional_text(data.get("endpoint_identity", ""), max_len=512),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "adapter_id": self.adapter_id,
            "endpoint_identity": self.endpoint_identity,
        }


@dataclass(frozen=True)
class ExternalAuthorityScope:
    blueprint_mutation: bool = False
    runtime_plan_generation: bool = False
    runner_creation: bool = False
    direct_input: bool = False
    shell_execution: bool = False
    strategy_memory_write: bool = False
    capability_truth_mutation: bool = False

    @classmethod
    def zero(cls) -> "ExternalAuthorityScope":
        return cls()

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ExternalAuthorityScope":
        data = _strict_mapping(payload, code="EXTERNAL_AUTHORITY_SCOPE_NOT_OBJECT")
        allowed = {
            "blueprint_mutation",
            "runtime_plan_generation",
            "runner_creation",
            "direct_input",
            "shell_execution",
            "strategy_memory_write",
            "capability_truth_mutation",
        }
        _no_extra(data, allowed, code="EXTERNAL_AUTHORITY_SCOPE_ADDITIONAL_FIELD")
        values = {name: data.get(name, False) for name in allowed}
        if any(type(value) is not bool for value in values.values()):
            raise ExternalIntegrationContractError("EXTERNAL_AUTHORITY_SCOPE_BOOLEAN_REQUIRED")
        return cls(**values)

    @property
    def is_zero(self) -> bool:
        return not any(self.to_dict().values())

    def to_dict(self) -> dict[str, bool]:
        return {
            "blueprint_mutation": self.blueprint_mutation,
            "runtime_plan_generation": self.runtime_plan_generation,
            "runner_creation": self.runner_creation,
            "direct_input": self.direct_input,
            "shell_execution": self.shell_execution,
            "strategy_memory_write": self.strategy_memory_write,
            "capability_truth_mutation": self.capability_truth_mutation,
        }


@dataclass(frozen=True)
class ExternalCapabilityDescriptor:
    external_name: str
    display_name: str = ""
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)
    annotations: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ExternalCapabilityDescriptor":
        data = _strict_mapping(payload, code="EXTERNAL_CAPABILITY_DESCRIPTOR_NOT_OBJECT")
        allowed = {"external_name", "display_name", "description", "input_schema", "output_schema", "annotations"}
        _no_extra(data, allowed, code="EXTERNAL_CAPABILITY_DESCRIPTOR_ADDITIONAL_FIELD")
        return cls(
            external_name=_required_id(data.get("external_name"), code="EXTERNAL_CAPABILITY_NAME_INVALID"),
            display_name=_optional_text(data.get("display_name", ""), max_len=512),
            description=_optional_text(data.get("description", ""), max_len=8192),
            input_schema=_json_object(data.get("input_schema", {}), code="EXTERNAL_CAPABILITY_INPUT_SCHEMA_INVALID"),
            output_schema=_json_object(data.get("output_schema", {}), code="EXTERNAL_CAPABILITY_OUTPUT_SCHEMA_INVALID"),
            annotations=_json_object(data.get("annotations", {}), code="EXTERNAL_CAPABILITY_ANNOTATIONS_INVALID"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "external_name": self.external_name,
            "display_name": self.display_name,
            "description": self.description,
            "input_schema": deepcopy(self.input_schema),
            "output_schema": deepcopy(self.output_schema),
            "annotations": deepcopy(self.annotations),
        }


@dataclass(frozen=True)
class ExternalResourceDescriptor:
    uri: str
    name: str = ""
    description: str = ""
    mime_type: str = ""
    annotations: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ExternalResourceDescriptor":
        data = _strict_mapping(payload, code="EXTERNAL_RESOURCE_DESCRIPTOR_NOT_OBJECT")
        allowed = {"uri", "name", "description", "mime_type", "annotations"}
        _no_extra(data, allowed, code="EXTERNAL_RESOURCE_DESCRIPTOR_ADDITIONAL_FIELD")
        uri = str(data.get("uri", "") or "").strip()
        if not uri or len(uri) > 4096:
            raise ExternalIntegrationContractError("EXTERNAL_RESOURCE_URI_INVALID")
        return cls(
            uri=uri,
            name=_optional_text(data.get("name", ""), max_len=512),
            description=_optional_text(data.get("description", ""), max_len=8192),
            mime_type=_optional_text(data.get("mime_type", ""), max_len=256),
            annotations=_json_object(data.get("annotations", {}), code="EXTERNAL_RESOURCE_ANNOTATIONS_INVALID"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "uri": self.uri,
            "name": self.name,
            "description": self.description,
            "mime_type": self.mime_type,
            "annotations": deepcopy(self.annotations),
        }


@dataclass(frozen=True)
class ExternalCapabilityAvailability:
    capability_id: str
    provider_id: str
    adapter_id: str
    external_name: str
    side_effect_class: str
    policy_admitted: bool
    invoke_allowed: bool
    rejection_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability_id": self.capability_id,
            "provider_id": self.provider_id,
            "adapter_id": self.adapter_id,
            "external_name": self.external_name,
            "side_effect_class": self.side_effect_class,
            "policy_admitted": self.policy_admitted,
            "invoke_allowed": self.invoke_allowed,
            "rejection_reason": self.rejection_reason,
        }


@dataclass(frozen=True)
class ExternalDiscoveryResult:
    request_id: str
    identity: ExternalProviderIdentity
    capabilities: tuple[ExternalCapabilityDescriptor, ...]
    resources: tuple[ExternalResourceDescriptor, ...]
    availability: tuple[ExternalCapabilityAvailability, ...]
    rejected_external_names: tuple[str, ...]
    protocol_metadata: dict[str, Any]
    ok: bool = True
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": EXTERNAL_INTEGRATION_DISCOVERY_SCHEMA,
            "request_id": self.request_id,
            "identity": self.identity.to_dict(),
            "capabilities": [item.to_dict() for item in self.capabilities],
            "resources": [item.to_dict() for item in self.resources],
            "availability": [item.to_dict() for item in self.availability],
            "rejected_external_names": list(self.rejected_external_names),
            "protocol_metadata": deepcopy(self.protocol_metadata),
            "ok": self.ok,
            "error_code": self.error_code,
            "detail": self.detail,
            "discovery_is_proposal_not_truth": True,
            "authority_scope": ExternalAuthorityScope.zero().to_dict(),
        }


@dataclass(frozen=True)
class ExternalInputRequired:
    request_id: str
    message: str
    input_schema: dict[str, Any]
    continuation_state: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": EXTERNAL_INTEGRATION_INPUT_REQUIRED_SCHEMA,
            "request_id": self.request_id,
            "message": self.message,
            "input_schema": deepcopy(self.input_schema),
            "continuation_state": self.continuation_state,
        }


@dataclass(frozen=True)
class ExternalTaskHandle:
    task_id: str
    provider_id: str
    adapter_id: str
    status: str
    opaque_state: str = ""

    def __post_init__(self) -> None:
        if self.status not in EXTERNAL_TASK_STATUSES:
            raise ExternalIntegrationContractError("EXTERNAL_TASK_STATUS_INVALID", self.status)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": EXTERNAL_INTEGRATION_TASK_HANDLE_SCHEMA,
            "task_id": self.task_id,
            "provider_id": self.provider_id,
            "adapter_id": self.adapter_id,
            "status": self.status,
            "opaque_state": self.opaque_state,
        }


@dataclass(frozen=True)
class ExternalInvocationAuthority:
    """Caller-side authority fact carried to the shared external host.

    This is deliberately not an execution authority by itself.  The host only
    accepts the canonical-output admission class for AUTHORIZED_ACTUATION, and
    read-only/advisory purposes must carry the zero authority fact.
    """

    authority_class: str = EXTERNAL_INVOCATION_AUTHORITY_NONE
    admitted: bool = False
    source_schema: str = ""
    source_contract: str = ""
    source_ref: str = ""

    @classmethod
    def zero(cls) -> "ExternalInvocationAuthority":
        return cls()

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any] | None) -> "ExternalInvocationAuthority":
        if payload is None:
            return cls.zero()
        data = _strict_mapping(payload, code="EXTERNAL_INVOCATION_AUTHORITY_NOT_OBJECT")
        allowed = {"authority_class", "admitted", "source_schema", "source_contract", "source_ref"}
        _no_extra(data, allowed, code="EXTERNAL_INVOCATION_AUTHORITY_ADDITIONAL_FIELD")
        authority_class = str(data.get("authority_class", EXTERNAL_INVOCATION_AUTHORITY_NONE) or "").strip().upper()
        if authority_class not in EXTERNAL_INVOCATION_AUTHORITY_CLASSES:
            raise ExternalIntegrationContractError("EXTERNAL_INVOCATION_AUTHORITY_CLASS_INVALID", authority_class)
        admitted = data.get("admitted", False)
        if type(admitted) is not bool:
            raise ExternalIntegrationContractError("EXTERNAL_INVOCATION_AUTHORITY_ADMITTED_INVALID")
        return cls(
            authority_class=authority_class,
            admitted=admitted,
            source_schema=_optional_text(data.get("source_schema", ""), max_len=512).strip(),
            source_contract=_optional_text(data.get("source_contract", ""), max_len=2048).strip(),
            source_ref=_optional_text(data.get("source_ref", ""), max_len=512).strip(),
        )

    @property
    def is_zero(self) -> bool:
        return (
            self.authority_class == EXTERNAL_INVOCATION_AUTHORITY_NONE
            and self.admitted is False
            and not self.source_schema
            and not self.source_contract
            and not self.source_ref
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "authority_class": self.authority_class,
            "admitted": self.admitted,
            "source_schema": self.source_schema,
            "source_contract": self.source_contract,
            "source_ref": self.source_ref,
        }


@dataclass(frozen=True)
class ExternalInvocationRequest:
    request_id: str
    run_id: str
    provider_id: str
    capability_id: str
    invocation_purpose: str
    arguments: dict[str, Any]
    timeout_ms: int
    authority: ExternalInvocationAuthority = field(default_factory=ExternalInvocationAuthority.zero)

    def __post_init__(self) -> None:
        purpose = str(self.invocation_purpose or "").strip().upper()
        if purpose not in EXTERNAL_INVOCATION_PURPOSES:
            raise ExternalIntegrationContractError("EXTERNAL_INVOCATION_PURPOSE_INVALID", purpose)
        object.__setattr__(self, "invocation_purpose", purpose)
        if not isinstance(self.authority, ExternalInvocationAuthority):
            raise ExternalIntegrationContractError("EXTERNAL_INVOCATION_AUTHORITY_INVALID")

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ExternalInvocationRequest":
        data = _strict_mapping(payload, code="EXTERNAL_INVOCATION_REQUEST_NOT_OBJECT")
        allowed = {
            "request_id", "run_id", "provider_id", "capability_id", "invocation_purpose",
            "arguments", "timeout_ms", "authority",
        }
        _no_extra(data, allowed, code="EXTERNAL_INVOCATION_REQUEST_ADDITIONAL_FIELD")
        timeout_ms = int(data.get("timeout_ms", 0) or 0)
        if timeout_ms < 1 or timeout_ms > 120_000:
            raise ExternalIntegrationContractError("EXTERNAL_INVOCATION_TIMEOUT_INVALID")
        purpose = str(data.get("invocation_purpose", "") or "").strip().upper()
        if purpose not in EXTERNAL_INVOCATION_PURPOSES:
            raise ExternalIntegrationContractError("EXTERNAL_INVOCATION_PURPOSE_INVALID", purpose)
        return cls(
            request_id=_required_id(data.get("request_id"), code="EXTERNAL_INVOCATION_REQUEST_ID_INVALID"),
            run_id=str(data.get("run_id", "") or "").strip(),
            provider_id=_required_id(data.get("provider_id"), code="EXTERNAL_INVOCATION_PROVIDER_ID_INVALID"),
            capability_id=_required_id(data.get("capability_id"), code="EXTERNAL_INVOCATION_CAPABILITY_ID_INVALID"),
            invocation_purpose=purpose,
            arguments=_json_object(data.get("arguments", {}), code="EXTERNAL_INVOCATION_ARGUMENTS_INVALID"),
            timeout_ms=timeout_ms,
            authority=ExternalInvocationAuthority.from_dict(data.get("authority")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "run_id": self.run_id,
            "provider_id": self.provider_id,
            "capability_id": self.capability_id,
            "invocation_purpose": self.invocation_purpose,
            "arguments": deepcopy(self.arguments),
            "timeout_ms": self.timeout_ms,
            "authority": self.authority.to_dict(),
        }


@dataclass(frozen=True)
class ExternalInvocationResult:
    request_id: str
    provider_id: str
    adapter_id: str
    capability_id: str
    external_name: str
    status: str
    content: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    structured_content: dict[str, Any] = field(default_factory=dict)
    is_error: bool = False
    input_required: ExternalInputRequired | None = None
    task_handle: ExternalTaskHandle | None = None
    error_code: str = ""
    detail: str = ""
    protocol_metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status not in EXTERNAL_RESULT_STATUSES:
            raise ExternalIntegrationContractError("EXTERNAL_INVOCATION_STATUS_INVALID", self.status)
        if self.status == EXTERNAL_RESULT_INPUT_REQUIRED and self.input_required is None:
            raise ExternalIntegrationContractError("EXTERNAL_INVOCATION_INPUT_REQUIRED_MISSING")
        if self.status != EXTERNAL_RESULT_INPUT_REQUIRED and self.input_required is not None:
            raise ExternalIntegrationContractError("EXTERNAL_INVOCATION_INPUT_REQUIRED_CONFLICT")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": EXTERNAL_INTEGRATION_INVOCATION_SCHEMA,
            "request_id": self.request_id,
            "provider_id": self.provider_id,
            "adapter_id": self.adapter_id,
            "capability_id": self.capability_id,
            "external_name": self.external_name,
            "status": self.status,
            "content": [deepcopy(item) for item in self.content],
            "structured_content": deepcopy(self.structured_content),
            "is_error": self.is_error,
            "input_required": None if self.input_required is None else self.input_required.to_dict(),
            "task_handle": None if self.task_handle is None else self.task_handle.to_dict(),
            "error_code": self.error_code,
            "detail": self.detail,
            "protocol_metadata": deepcopy(self.protocol_metadata),
            "authority_scope": ExternalAuthorityScope.zero().to_dict(),
        }


@dataclass(frozen=True)
class ExternalIntegrationHealth:
    enabled: bool
    registered_provider_count: int
    active_request_count: int
    last_error: str = ""
    bridge_required_for_core: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": EXTERNAL_INTEGRATION_HEALTH_SCHEMA,
            "contract": EXTERNAL_INTEGRATION_CONTRACT,
            "enabled": self.enabled,
            "registered_provider_count": self.registered_provider_count,
            "active_request_count": self.active_request_count,
            "last_error": self.last_error,
            "bridge_required_for_core": self.bridge_required_for_core,
            "authority_scope": ExternalAuthorityScope.zero().to_dict(),
        }
