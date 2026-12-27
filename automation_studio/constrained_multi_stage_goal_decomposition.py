from __future__ import annotations

"""Phase 16B constrained natural-language multi-stage decomposition.

This module lets a host-owned, schema-constrained language-model provider propose
*typed authoring requirements* for the Phase 16A multi-stage composition
boundary.  The provider never receives or acquires Blueprint mutation, Runner,
RuntimePlan, input, shell, memory-write, or dispatch authority.

The model may describe a required capability_id that is not present in the
catalog.  That does **not** create a capability.  It is intentionally preserved
as a normal Phase 16A ``CapabilityGap`` so the next phase can perform bounded,
verified replanning against explicit evidence rather than silently inventing
runtime behavior.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
from queue import Empty, Queue
import re
from threading import Thread
from time import monotonic
from typing import Any, Iterable

from automation_studio.capability_discovery import (
    CapabilityCatalogSnapshot,
    build_capability_catalog_snapshot,
)
from automation_studio.generalized_multi_stage_authoring import (
    GeneralizedMultiStageCompositionPlan,
    MultiStageCapabilityStage,
    MultiStageConnection,
    plan_generalized_multi_stage_composition,
)
from automation_studio.natural_language_goal_adapter import (
    ConstrainedGoalModelProvider,
    ConstrainedGoalModelProviderResult,
)
from automation_studio.nodes import NodeRegistry


CONSTRAINED_MULTI_STAGE_DECOMPOSITION_REQUEST_SCHEMA = (
    "constrained_multi_stage_decomposition_request_v0_1"
)
CONSTRAINED_MULTI_STAGE_DECOMPOSITION_CANDIDATE_SCHEMA = (
    "constrained_multi_stage_decomposition_candidate_v0_1"
)
CONSTRAINED_MULTI_STAGE_DECOMPOSITION_RESULT_SCHEMA = (
    "constrained_multi_stage_decomposition_result_v0_1"
)
CONSTRAINED_MULTI_STAGE_DECOMPOSITION_CONTRACT = (
    "host_owned_schema_constrained_natural_language_to_typed_multi_stage_requirements_"
    "catalog_revision_bound_candidate_only_phase16a_composition_plan_capability_gap_preserved_"
    "bounded_provider_timeout_no_blueprint_mutation_no_runtimeplan_no_runner_no_dispatch_no_input_"
    "no_shell_no_memory_write_no_direct_execution_v0_1"
)

DEFAULT_MAX_STAGES = 12
DEFAULT_MAX_CONNECTIONS = 24
MAX_GOAL_TEXT_LENGTH = 16_384
_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,160}$")


class ConstrainedMultiStageDecompositionError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "CONSTRAINED_MULTI_STAGE_DECOMPOSITION_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _stable_id(prefix: str, value: Any, *, length: int = 28) -> str:
    digest = sha256(_canonical_json(value).encode("utf-8")).hexdigest()[:length]
    return f"{prefix}.{digest}"


def _sha256_payload(value: Any) -> str:
    return sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _validate_identifier(value: Any, *, code: str) -> str:
    text = _stable_text(value)
    if not text or _ID_RE.fullmatch(text) is None:
        raise ConstrainedMultiStageDecompositionError(code, text)
    return text


def _catalog_projection(catalog: CapabilityCatalogSnapshot) -> dict[str, Any]:
    """Return only model-useful read-only capability facts; omit filesystem paths."""

    return {
        "catalog_revision": catalog.catalog_revision,
        "capabilities": [
            {
                "descriptor_id": item.descriptor_id,
                "capability_id": item.capability_id,
                "source_kind": item.source_kind,
                "display_name": item.display_name,
                "description": item.description,
                "semantic_tags": list(item.semantic_tags),
                "role_tags": list(item.role_tags),
                "ports": [
                    {
                        "port_id": port.port_id,
                        "direction": port.direction,
                        "edge_kind": port.edge_kind,
                        "port_type": port.port_type,
                        "required": bool(port.required),
                        "multiple": bool(port.multiple),
                    }
                    for port in item.ports
                ],
                "side_effect_policy": item.side_effect_policy,
                "side_effect_declared": bool(item.side_effect_declared),
                "runtime_mapping_declared": bool(item.runtime_mapping_declared),
            }
            for item in catalog.descriptors
        ],
    }


def _bounded_stage_id_allowlist(max_stages: int) -> list[str]:
    """Return host-owned structural stage slots for schema-constrained providers.

    Stage identifiers are authoring scaffolding, not behavioral authority.  Giving
    a small local model a bounded opaque slot vocabulary avoids asking it to invent
    cross-referenced identifiers while the parent still validates the complete
    candidate and all graph references fail-closed.
    """

    count = int(max_stages or 0)
    return [f"stage_{index:02d}" for index in range(1, count + 1)]


def _response_schema(
    max_stages: int,
    max_connections: int,
    *,
    catalog_revision: str,
    required_stage_capability_ids: tuple[str, ...] = (),
) -> dict[str, Any]:
    required_sequence = tuple(_stable_text(item) for item in required_stage_capability_ids if _stable_text(item))
    effective_stage_count = len(required_sequence) if required_sequence else int(max_stages)
    stage_ids = _bounded_stage_id_allowlist(effective_stage_count)
    stage_min = len(required_sequence) if required_sequence else 2
    stage_max = len(required_sequence) if required_sequence else int(max_stages)
    return {
        "schema_id": CONSTRAINED_MULTI_STAGE_DECOMPOSITION_CANDIDATE_SCHEMA,
        "additional_properties": False,
        "required": ["schema", "catalog_revision", "entry_stage_id", "stages", "connections"],
        "stage_count": {"min": stage_min, "max": stage_max},
        "connection_count": {"min": 0, "max": int(max_connections)},
        "stage_id_allowlist": stage_ids,
        "entry_stage_id_exact": stage_ids[0] if stage_ids else "",
        "stage_fields": ["stage_id", "object_id", "capability_id"],
        "connection_fields": [
            "connection_id",
            "kind",
            "src_stage_id",
            "src_port",
            "dst_stage_id",
            "dst_port",
        ],
        "connection_kind_enum": ["exec", "data", "resource"],
        "catalog_revision_exact": _stable_text(catalog_revision),
        "required_stage_capability_ids": list(required_sequence),
        "capability_id_allowlist": list(dict.fromkeys(required_sequence)),
        "provider_may_create_capabilities": False,
        "provider_may_supply_params": False,
        "provider_may_execute": False,
    }


def _invoke_provider_bounded(
    provider: ConstrainedGoalModelProvider,
    request: dict[str, Any],
    timeout_ms: int,
) -> tuple[ConstrainedGoalModelProviderResult | None, int, bool, Exception | None]:
    invoke_bounded = getattr(provider, "invoke_bounded", None)
    if callable(invoke_bounded):
        result, elapsed_ms, timed_out, exception = invoke_bounded(request, timeout_ms)
        return result, int(elapsed_ms or 0), bool(timed_out), exception

    queue: Queue[tuple[str, Any]] = Queue(maxsize=1)

    def worker() -> None:
        try:
            queue.put(("result", provider(deepcopy(request))))
        except Exception as exc:  # pragma: no cover - exercised through public result
            queue.put(("error", exc))

    started = monotonic()
    thread = Thread(target=worker, name="phase16b-constrained-decomposition-provider", daemon=True)
    thread.start()
    thread.join(max(0.001, timeout_ms / 1000.0))
    elapsed_ms = max(0, int((monotonic() - started) * 1000))
    if thread.is_alive():
        return None, elapsed_ms, True, None
    try:
        kind, payload = queue.get_nowait()
    except Empty:
        return None, elapsed_ms, False, RuntimeError("provider returned no result")
    if kind == "error":
        return None, elapsed_ms, False, payload
    return payload, elapsed_ms, False, None


def _strict_candidate(
    candidate: Any,
    *,
    catalog_revision: str,
    max_stages: int,
    max_connections: int,
    required_stage_capability_ids: tuple[str, ...] = (),
) -> tuple[str, tuple[MultiStageCapabilityStage, ...], tuple[MultiStageConnection, ...]]:
    if not isinstance(candidate, dict):
        raise ConstrainedMultiStageDecompositionError("MULTI_STAGE_DECOMPOSITION_CANDIDATE_NOT_OBJECT")
    allowed = {"schema", "catalog_revision", "entry_stage_id", "stages", "connections"}
    additional = sorted(set(candidate) - allowed)
    if additional:
        raise ConstrainedMultiStageDecompositionError(
            "MULTI_STAGE_DECOMPOSITION_CANDIDATE_ADDITIONAL_FIELD", ",".join(additional)
        )
    if _stable_text(candidate.get("schema")) != CONSTRAINED_MULTI_STAGE_DECOMPOSITION_CANDIDATE_SCHEMA:
        raise ConstrainedMultiStageDecompositionError("MULTI_STAGE_DECOMPOSITION_CANDIDATE_SCHEMA_INVALID")
    if _stable_text(candidate.get("catalog_revision")) != catalog_revision:
        raise ConstrainedMultiStageDecompositionError("MULTI_STAGE_DECOMPOSITION_CATALOG_REVISION_MISMATCH")

    raw_stages = candidate.get("stages")
    raw_connections = candidate.get("connections")
    if not isinstance(raw_stages, list):
        raise ConstrainedMultiStageDecompositionError("MULTI_STAGE_DECOMPOSITION_STAGES_INVALID")
    if not isinstance(raw_connections, list):
        raise ConstrainedMultiStageDecompositionError("MULTI_STAGE_DECOMPOSITION_CONNECTIONS_INVALID")
    if len(raw_stages) < 2:
        raise ConstrainedMultiStageDecompositionError("MULTI_STAGE_DECOMPOSITION_REQUIRES_MULTIPLE_STAGES")
    if len(raw_stages) > int(max_stages):
        raise ConstrainedMultiStageDecompositionError("MULTI_STAGE_DECOMPOSITION_STAGE_BUDGET_EXCEEDED")
    if len(raw_connections) > int(max_connections):
        raise ConstrainedMultiStageDecompositionError("MULTI_STAGE_DECOMPOSITION_CONNECTION_BUDGET_EXCEEDED")

    stages: list[MultiStageCapabilityStage] = []
    seen_stages: set[str] = set()
    seen_objects: set[str] = set()
    for index, raw in enumerate(raw_stages):
        if not isinstance(raw, dict):
            raise ConstrainedMultiStageDecompositionError(
                "MULTI_STAGE_DECOMPOSITION_STAGE_NOT_OBJECT", str(index)
            )
        stage_allowed = {"stage_id", "object_id", "capability_id"}
        stage_additional = sorted(set(raw) - stage_allowed)
        if stage_additional:
            raise ConstrainedMultiStageDecompositionError(
                "MULTI_STAGE_DECOMPOSITION_STAGE_ADDITIONAL_FIELD",
                f"{index}:" + ",".join(stage_additional),
            )
        stage_id = _validate_identifier(
            raw.get("stage_id"), code="MULTI_STAGE_DECOMPOSITION_STAGE_ID_INVALID"
        )
        object_id = _validate_identifier(
            raw.get("object_id"), code="MULTI_STAGE_DECOMPOSITION_OBJECT_ID_INVALID"
        )
        capability_id = _validate_identifier(
            raw.get("capability_id"), code="MULTI_STAGE_DECOMPOSITION_CAPABILITY_ID_INVALID"
        )
        if stage_id in seen_stages:
            raise ConstrainedMultiStageDecompositionError(
                "MULTI_STAGE_DECOMPOSITION_STAGE_ID_DUPLICATE", stage_id
            )
        if object_id in seen_objects:
            raise ConstrainedMultiStageDecompositionError(
                "MULTI_STAGE_DECOMPOSITION_OBJECT_ID_DUPLICATE", object_id
            )
        seen_stages.add(stage_id)
        seen_objects.add(object_id)
        stages.append(
            MultiStageCapabilityStage.create(
                stage_id,
                object_id=object_id,
                capability_id=capability_id,
                title="",
                x=float(index * 320),
                y=0.0,
            )
        )

    required_sequence = tuple(
        _stable_text(item) for item in required_stage_capability_ids if _stable_text(item)
    )
    if required_sequence:
        expected_stage_ids = _bounded_stage_id_allowlist(len(required_sequence))
        by_stage_id = {item.stage_id: item for item in stages}
        if set(by_stage_id) != set(expected_stage_ids):
            raise ConstrainedMultiStageDecompositionError(
                "MULTI_STAGE_DECOMPOSITION_REQUIRED_STAGE_SET_MISMATCH",
                ",".join(sorted(by_stage_id)),
            )
        for index, expected_capability_id in enumerate(required_sequence):
            stage_id = expected_stage_ids[index]
            actual_capability_id = by_stage_id[stage_id].requirement.capability_id
            if actual_capability_id != expected_capability_id:
                raise ConstrainedMultiStageDecompositionError(
                    "MULTI_STAGE_DECOMPOSITION_REQUIRED_CAPABILITY_MISMATCH",
                    f"{stage_id}:{actual_capability_id}!={expected_capability_id}",
                )

    entry_stage_id = _validate_identifier(
        candidate.get("entry_stage_id"), code="MULTI_STAGE_DECOMPOSITION_ENTRY_STAGE_ID_INVALID"
    )
    if entry_stage_id not in seen_stages:
        raise ConstrainedMultiStageDecompositionError(
            "MULTI_STAGE_DECOMPOSITION_ENTRY_STAGE_UNKNOWN", entry_stage_id
        )

    connections: list[MultiStageConnection] = []
    seen_connections: set[str] = set()
    for index, raw in enumerate(raw_connections):
        if not isinstance(raw, dict):
            raise ConstrainedMultiStageDecompositionError(
                "MULTI_STAGE_DECOMPOSITION_CONNECTION_NOT_OBJECT", str(index)
            )
        connection_allowed = {
            "connection_id",
            "kind",
            "src_stage_id",
            "src_port",
            "dst_stage_id",
            "dst_port",
        }
        connection_additional = sorted(set(raw) - connection_allowed)
        if connection_additional:
            raise ConstrainedMultiStageDecompositionError(
                "MULTI_STAGE_DECOMPOSITION_CONNECTION_ADDITIONAL_FIELD",
                f"{index}:" + ",".join(connection_additional),
            )
        connection_id = _validate_identifier(
            raw.get("connection_id"), code="MULTI_STAGE_DECOMPOSITION_CONNECTION_ID_INVALID"
        )
        if connection_id in seen_connections:
            raise ConstrainedMultiStageDecompositionError(
                "MULTI_STAGE_DECOMPOSITION_CONNECTION_ID_DUPLICATE", connection_id
            )
        seen_connections.add(connection_id)
        src_stage_id = _validate_identifier(
            raw.get("src_stage_id"), code="MULTI_STAGE_DECOMPOSITION_CONNECTION_STAGE_ID_INVALID"
        )
        dst_stage_id = _validate_identifier(
            raw.get("dst_stage_id"), code="MULTI_STAGE_DECOMPOSITION_CONNECTION_STAGE_ID_INVALID"
        )
        if src_stage_id not in seen_stages or dst_stage_id not in seen_stages:
            raise ConstrainedMultiStageDecompositionError(
                "MULTI_STAGE_DECOMPOSITION_CONNECTION_STAGE_UNKNOWN",
                f"{src_stage_id}->{dst_stage_id}",
            )
        src_port = _validate_identifier(
            raw.get("src_port"), code="MULTI_STAGE_DECOMPOSITION_CONNECTION_PORT_INVALID"
        )
        dst_port = _validate_identifier(
            raw.get("dst_port"), code="MULTI_STAGE_DECOMPOSITION_CONNECTION_PORT_INVALID"
        )
        kind = _stable_text(raw.get("kind"))
        if kind not in {"exec", "data", "resource"}:
            raise ConstrainedMultiStageDecompositionError(
                "MULTI_STAGE_DECOMPOSITION_CONNECTION_KIND_INVALID", kind
            )
        connections.append(
            MultiStageConnection(
                connection_id,
                kind,
                src_stage_id,
                src_port,
                dst_stage_id,
                dst_port,
            )
        )

    return entry_stage_id, tuple(stages), tuple(connections)


@dataclass(frozen=True, slots=True)
class ConstrainedMultiStageDecompositionResult:
    ok: bool
    goal_id: str = ""
    request_id: str = ""
    request_sha256: str = ""
    response_sha256: str = ""
    provider_id: str = ""
    model_id: str = ""
    provider_elapsed_ms: int = 0
    provider_timeout_ms: int = 0
    provider_finish_reason: str = ""
    catalog_revision: str = ""
    candidate: dict[str, Any] = field(default_factory=dict)
    plan: GeneralizedMultiStageCompositionPlan | None = None
    error_code: str = ""
    detail: str = ""
    schema: str = CONSTRAINED_MULTI_STAGE_DECOMPOSITION_RESULT_SCHEMA
    contract: str = CONSTRAINED_MULTI_STAGE_DECOMPOSITION_CONTRACT

    @property
    def ready_for_materialization(self) -> bool:
        return bool(self.ok and self.plan is not None and self.plan.ready_for_materialization)

    @property
    def requires_replanning(self) -> bool:
        return bool(self.ok and self.plan is not None and self.plan.gaps)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "goal_id": self.goal_id,
            "request_id": self.request_id,
            "request_sha256": self.request_sha256,
            "response_sha256": self.response_sha256,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "provider_elapsed_ms": int(self.provider_elapsed_ms),
            "provider_timeout_ms": int(self.provider_timeout_ms),
            "provider_finish_reason": self.provider_finish_reason,
            "catalog_revision": self.catalog_revision,
            "candidate": deepcopy(self.candidate),
            "plan": self.plan.to_dict() if self.plan is not None else None,
            "ready_for_materialization": self.ready_for_materialization,
            "requires_replanning": self.requires_replanning,
            "error_code": self.error_code,
            "detail": self.detail,
            "schema_constrained": True,
            "candidate_only": True,
            "natural_language_decomposition_performed": bool(self.ok),
            "bounded_replanning_performed": False,
            "blueprint_mutated": False,
            "runtime_plan_generated": False,
            "runner_created": False,
            "dispatch_authority": False,
            "input_authority": False,
            "shell_enabled": False,
            "memory_write": False,
            "provider_direct_execution": False,
        }


def decompose_natural_language_multi_stage_goal(
    goal_text: str,
    locale: str,
    registry: NodeRegistry,
    *,
    project_name: str,
    provider: ConstrainedGoalModelProvider | None,
    provider_id: str,
    model_id: str,
    capability_blueprint_paths: Iterable[str | Path] = (),
    provider_timeout_ms: int = 5_000,
    max_stages: int = DEFAULT_MAX_STAGES,
    max_connections: int = DEFAULT_MAX_CONNECTIONS,
    required_stage_capability_ids: Iterable[str] = (),
) -> ConstrainedMultiStageDecompositionResult:
    """Ask one bounded provider for typed stage requirements, then run Phase16A planning.

    No Blueprint is created or mutated here.  A successful result may still
    contain typed Phase16A CapabilityGap facts; those are deliberately preserved
    for the later bounded-replanning phase.
    """

    normalized_goal = " ".join(str(goal_text or "").strip().split())
    locale = _stable_text(locale)
    project_name = _stable_text(project_name)
    provider_id = _stable_text(provider_id)
    model_id = _stable_text(model_id)
    timeout_ms = int(provider_timeout_ms or 0)
    max_stages = int(max_stages or 0)
    max_connections = int(max_connections or 0)
    required_sequence = tuple(
        _stable_text(item) for item in required_stage_capability_ids if _stable_text(item)
    )
    if not normalized_goal:
        return ConstrainedMultiStageDecompositionResult(False, error_code="MULTI_STAGE_GOAL_TEXT_EMPTY")
    if len(normalized_goal) > MAX_GOAL_TEXT_LENGTH:
        return ConstrainedMultiStageDecompositionResult(False, error_code="MULTI_STAGE_GOAL_TEXT_TOO_LONG")
    if not locale:
        return ConstrainedMultiStageDecompositionResult(False, error_code="MULTI_STAGE_GOAL_LOCALE_EMPTY")
    if not project_name:
        return ConstrainedMultiStageDecompositionResult(False, error_code="MULTI_STAGE_PROJECT_NAME_EMPTY")
    if provider is None:
        return ConstrainedMultiStageDecompositionResult(False, error_code="MULTI_STAGE_PROVIDER_UNAVAILABLE")
    if not provider_id or not model_id:
        return ConstrainedMultiStageDecompositionResult(False, error_code="MULTI_STAGE_PROVIDER_IDENTITY_MISSING")
    if timeout_ms < 1 or timeout_ms > 120_000:
        return ConstrainedMultiStageDecompositionResult(False, error_code="MULTI_STAGE_PROVIDER_TIMEOUT_INVALID")
    if max_stages < 2 or max_stages > 32:
        return ConstrainedMultiStageDecompositionResult(False, error_code="MULTI_STAGE_MAX_STAGES_INVALID")
    if max_connections < 0 or max_connections > 128:
        return ConstrainedMultiStageDecompositionResult(False, error_code="MULTI_STAGE_MAX_CONNECTIONS_INVALID")
    if required_sequence and (len(required_sequence) < 2 or len(required_sequence) > max_stages):
        return ConstrainedMultiStageDecompositionResult(
            False, error_code="MULTI_STAGE_REQUIRED_CAPABILITY_SEQUENCE_INVALID"
        )
    try:
        required_sequence = tuple(
            _validate_identifier(
                item, code="MULTI_STAGE_REQUIRED_CAPABILITY_ID_INVALID"
            )
            for item in required_sequence
        )
    except ConstrainedMultiStageDecompositionError as exc:
        return ConstrainedMultiStageDecompositionResult(
            False, error_code=exc.code, detail=exc.detail
        )

    catalog = build_capability_catalog_snapshot(
        registry,
        blueprint_paths=tuple(capability_blueprint_paths),
    )
    goal_id = _stable_id("multi_stage_goal", {"locale": locale, "text": normalized_goal}, length=32)
    request_id = _stable_id(
        "multi_stage_decomposition_request",
        {
            "goal_id": goal_id,
            "catalog_revision": catalog.catalog_revision,
            "provider_id": provider_id,
            "model_id": model_id,
            "max_stages": max_stages,
            "max_connections": max_connections,
            "required_stage_capability_ids": list(required_sequence),
        },
        length=32,
    )
    request = {
        "schema": CONSTRAINED_MULTI_STAGE_DECOMPOSITION_REQUEST_SCHEMA,
        "request_id": request_id,
        "run_id": "",
        "provider_id": provider_id,
        "model_id": model_id,
        "timeout_ms": timeout_ms,
        "goal": {"text": normalized_goal, "locale": locale, "goal_id": goal_id},
        "catalog": _catalog_projection(catalog),
        "response_schema": _response_schema(
            max_stages,
            max_connections,
            catalog_revision=catalog.catalog_revision,
            required_stage_capability_ids=required_sequence,
        ),
        "authoring_constraints": {
            "required_stage_capability_ids": list(required_sequence),
            "caller_owned": bool(required_sequence),
            "provider_may_override": False,
        },
        "authority": {
            "candidate_only": True,
            "blueprint_mutation": False,
            "runtime_plan": False,
            "runner": False,
            "dispatch": False,
            "real_input": False,
            "shell": False,
            "memory_write": False,
            "direct_execution": False,
        },
    }
    request_sha = _sha256_payload(request)

    result, elapsed_ms, timed_out, exception = _invoke_provider_bounded(provider, request, timeout_ms)
    common = {
        "goal_id": goal_id,
        "request_id": request_id,
        "request_sha256": request_sha,
        "provider_id": provider_id,
        "model_id": model_id,
        "provider_elapsed_ms": elapsed_ms,
        "provider_timeout_ms": timeout_ms,
        "catalog_revision": catalog.catalog_revision,
    }
    if timed_out:
        return ConstrainedMultiStageDecompositionResult(
            False, **common, error_code="MULTI_STAGE_PROVIDER_TIMEOUT"
        )
    if exception is not None:
        return ConstrainedMultiStageDecompositionResult(
            False,
            **common,
            error_code="MULTI_STAGE_PROVIDER_EXCEPTION",
            detail=f"{type(exception).__name__}: {exception}",
        )
    if not isinstance(result, ConstrainedGoalModelProviderResult):
        return ConstrainedMultiStageDecompositionResult(
            False,
            **common,
            error_code="MULTI_STAGE_PROVIDER_RESULT_TYPE_INVALID",
            detail=type(result).__name__,
        )
    common["provider_finish_reason"] = result.finish_reason
    if result.provider_id != provider_id or result.model_id != model_id or result.request_id != request_id:
        return ConstrainedMultiStageDecompositionResult(
            False, **common, error_code="MULTI_STAGE_PROVIDER_IDENTITY_MISMATCH"
        )
    if not result.ok:
        return ConstrainedMultiStageDecompositionResult(
            False,
            **common,
            error_code=result.error_code or "MULTI_STAGE_PROVIDER_REJECTED",
            detail=result.detail,
        )
    if not result.schema_constrained:
        return ConstrainedMultiStageDecompositionResult(
            False, **common, error_code="MULTI_STAGE_PROVIDER_SCHEMA_ATTESTATION_MISSING"
        )
    if result.candidate_count != 1:
        return ConstrainedMultiStageDecompositionResult(
            False, **common, error_code="MULTI_STAGE_PROVIDER_CANDIDATE_COUNT_INVALID"
        )
    if result.finish_reason != "schema_complete":
        return ConstrainedMultiStageDecompositionResult(
            False, **common, error_code="MULTI_STAGE_PROVIDER_FINISH_REASON_INVALID"
        )
    if result.tool_call_count != 0 or result.direct_execution or result.side_effect_performed:
        return ConstrainedMultiStageDecompositionResult(
            False, **common, error_code="MULTI_STAGE_PROVIDER_AUTHORITY_VIOLATION"
        )

    candidate = deepcopy(result.candidate)
    response_sha = _sha256_payload(candidate)
    common["response_sha256"] = response_sha
    common["candidate"] = candidate
    try:
        entry_stage_id, stages, connections = _strict_candidate(
            candidate,
            catalog_revision=catalog.catalog_revision,
            max_stages=max_stages,
            max_connections=max_connections,
            required_stage_capability_ids=required_sequence,
        )
        plan = plan_generalized_multi_stage_composition(
            goal_id,
            registry,
            project_name=project_name,
            entry_stage_id=entry_stage_id,
            stages=stages,
            connections=connections,
            capability_blueprint_paths=tuple(capability_blueprint_paths),
        )
    except ConstrainedMultiStageDecompositionError as exc:
        return ConstrainedMultiStageDecompositionResult(
            False, **common, error_code=exc.code, detail=exc.detail
        )
    except Exception as exc:
        return ConstrainedMultiStageDecompositionResult(
            False,
            **common,
            error_code="MULTI_STAGE_TYPED_PLAN_REJECTED",
            detail=f"{type(exc).__name__}: {exc}",
        )

    # The provider was bound to the catalog snapshot that Phase16A independently
    # rebuilt.  Any mutation/race between the two boundaries fails closed.
    if plan.catalog.catalog_revision != catalog.catalog_revision:
        return ConstrainedMultiStageDecompositionResult(
            False, **common, error_code="MULTI_STAGE_CATALOG_CHANGED_DURING_DECOMPOSITION"
        )
    return ConstrainedMultiStageDecompositionResult(True, **common, plan=plan)


__all__ = [
    "CONSTRAINED_MULTI_STAGE_DECOMPOSITION_REQUEST_SCHEMA",
    "CONSTRAINED_MULTI_STAGE_DECOMPOSITION_CANDIDATE_SCHEMA",
    "CONSTRAINED_MULTI_STAGE_DECOMPOSITION_RESULT_SCHEMA",
    "CONSTRAINED_MULTI_STAGE_DECOMPOSITION_CONTRACT",
    "DEFAULT_MAX_STAGES",
    "DEFAULT_MAX_CONNECTIONS",
    "ConstrainedMultiStageDecompositionError",
    "ConstrainedMultiStageDecompositionResult",
    "decompose_natural_language_multi_stage_goal",
]
