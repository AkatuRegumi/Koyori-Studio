from __future__ import annotations

"""Protocol-neutral approved read-only evidence mediation for external agents.

Phase18L allows Koyori to satisfy a bounded external-agent FOLLOWUP_REQUIRED
request using only already-existing Resident read-only context facts.  The
external agent may *propose* evidence capability ids, but those ids are not
authority.  A separate authenticated Resident control request triggers
mediation; Koyori intersects the proposals with a fixed host-owned allowlist,
materializes only detached JSON evidence, and then consumes the existing
Phase18K second-turn budget through ``ExternalAgentDialogueService.reply``.

No raw pixels, Blueprint, RuntimePlan, Runner, input, shell, Strategy Memory,
or MCP objects are introduced here.  Unsupported proposals are rejected before
the pending dialogue fact is consumed.
"""

from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import threading
import time
from typing import Any, Callable, Mapping, Sequence

from automation_studio.external_agent_bounded_dialogue import (
    ExternalAgentDialogueError,
    ExternalAgentDialogueReplyRequest,
    ExternalAgentDialogueService,
)


EXTERNAL_AGENT_EVIDENCE_MEDIATION_REQUEST_SCHEMA = "external_agent_evidence_mediation_request_v0_1"
EXTERNAL_AGENT_EVIDENCE_BUNDLE_SCHEMA = "external_agent_readonly_evidence_bundle_v0_1"
EXTERNAL_AGENT_EVIDENCE_ITEM_SCHEMA = "external_agent_readonly_evidence_item_v0_1"
EXTERNAL_AGENT_EVIDENCE_MEDIATION_RESULT_SCHEMA = "external_agent_evidence_mediation_result_v0_1"
EXTERNAL_AGENT_EVIDENCE_MEDIATION_HEALTH_SCHEMA = "external_agent_evidence_mediation_health_v0_1"
EXTERNAL_AGENT_EVIDENCE_MEDIATION_CONTRACT = (
    "external_agent_evidence_proposal_is_not_authority_explicit_resident_control_intersects_host_allowlist_"
    "materializes_only_detached_readonly_context_then_existing_phase18k_second_turn_no_raw_pixels_no_"
    "automatic_execution_no_blueprint_runtimeplan_runner_input_shell_memory_authority_v0_1"
)

EVIDENCE_CONTEXT_CURRENT = "resident.evidence.context.current"
EVIDENCE_CONTEXT_RECENT = "resident.evidence.context.recent"
EVIDENCE_OBSERVATION_CURRENT = "resident.evidence.observation.current"
DEFAULT_ALLOWED_EVIDENCE_CAPABILITIES = (
    EVIDENCE_CONTEXT_CURRENT,
    EVIDENCE_CONTEXT_RECENT,
    EVIDENCE_OBSERVATION_CURRENT,
)

MAX_EVIDENCE_CAPABILITIES = 8
MAX_RECENT_LIMIT = 6
MAX_EVIDENCE_BUNDLE_BYTES = 192 * 1024
MAX_TIMEOUT_MS = 120_000

NowMs = Callable[[], int]


class ExternalAgentEvidenceMediationError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = str(code)
        self.detail = str(detail)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _json_detached(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, default=str))
    except (TypeError, ValueError) as exc:
        raise ExternalAgentEvidenceMediationError("EXTERNAL_AGENT_EVIDENCE_NOT_JSON", str(exc)) from exc


def _json_bytes(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ExternalAgentEvidenceMediationError("EXTERNAL_AGENT_EVIDENCE_NOT_JSON", str(exc)) from exc


def _sha256(value: Any) -> str:
    return hashlib.sha256(_json_bytes(value)).hexdigest()


def _bounded_capability_ids(value: Any) -> tuple[str, ...]:
    if value in (None, ""):
        return ()
    if not isinstance(value, list) or len(value) > MAX_EVIDENCE_CAPABILITIES:
        raise ExternalAgentEvidenceMediationError("EXTERNAL_AGENT_EVIDENCE_CAPABILITY_IDS_INVALID")
    result: list[str] = []
    for raw in value:
        item = str(raw or "").strip()
        if not item or len(item) > 256:
            raise ExternalAgentEvidenceMediationError("EXTERNAL_AGENT_EVIDENCE_CAPABILITY_ID_INVALID")
        if item not in result:
            result.append(item)
    return tuple(result)


@dataclass(frozen=True)
class ExternalAgentEvidenceMediationRequest:
    dialogue_id: str
    reply_request_id: str
    capability_ids: tuple[str, ...] = field(default_factory=tuple)
    recent_limit: int = 4
    timeout_ms: int = 15_000

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ExternalAgentEvidenceMediationRequest":
        if not isinstance(payload, Mapping):
            raise ExternalAgentEvidenceMediationError("EXTERNAL_AGENT_EVIDENCE_REQUEST_NOT_OBJECT")
        data = {str(key): deepcopy(value) for key, value in payload.items()}
        allowed = {"dialogue_id", "reply_request_id", "capability_ids", "recent_limit", "timeout_ms"}
        extra = sorted(set(data) - allowed)
        if extra:
            raise ExternalAgentEvidenceMediationError("EXTERNAL_AGENT_EVIDENCE_REQUEST_ADDITIONAL_FIELD", ",".join(extra))
        dialogue_id = str(data.get("dialogue_id", "") or "").strip()
        reply_request_id = str(data.get("reply_request_id", "") or "").strip()
        if not dialogue_id or not reply_request_id:
            raise ExternalAgentEvidenceMediationError("EXTERNAL_AGENT_EVIDENCE_REQUEST_IDENTITY_INVALID")
        capability_ids = _bounded_capability_ids(data.get("capability_ids", []))
        recent_limit = int(data.get("recent_limit", 4) or 0)
        if recent_limit < 1 or recent_limit > MAX_RECENT_LIMIT:
            raise ExternalAgentEvidenceMediationError("EXTERNAL_AGENT_EVIDENCE_RECENT_LIMIT_INVALID")
        timeout_ms = int(data.get("timeout_ms", 15_000) or 0)
        if timeout_ms < 1 or timeout_ms > MAX_TIMEOUT_MS:
            raise ExternalAgentEvidenceMediationError("EXTERNAL_AGENT_EVIDENCE_TIMEOUT_INVALID")
        return cls(dialogue_id, reply_request_id, capability_ids, recent_limit, timeout_ms)


@dataclass(frozen=True)
class ExternalAgentEvidenceMediationResult:
    dialogue_id: str
    reply_request_id: str
    admitted_capability_ids: tuple[str, ...]
    rejected_capability_ids: tuple[str, ...]
    evidence_bundle: Mapping[str, Any]
    dialogue_result: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": EXTERNAL_AGENT_EVIDENCE_MEDIATION_RESULT_SCHEMA,
            "contract": EXTERNAL_AGENT_EVIDENCE_MEDIATION_CONTRACT,
            "dialogue_id": self.dialogue_id,
            "reply_request_id": self.reply_request_id,
            "ok": bool(self.dialogue_result.get("ok", False)),
            "status": str(self.dialogue_result.get("status", "") or ""),
            "terminal": bool(self.dialogue_result.get("terminal", False)),
            "admitted_capability_ids": list(self.admitted_capability_ids),
            "rejected_capability_ids": list(self.rejected_capability_ids),
            "evidence_bundle": _json_detached(dict(self.evidence_bundle)),
            "dialogue_result": _json_detached(dict(self.dialogue_result)),
            "explicit_resident_control_required": True,
            "external_proposal_is_authority": False,
            "automatic_followup": False,
            "automatic_retry": False,
            "automatic_new_resident_request": False,
            "raw_pixel_payload_in_external_evidence": False,
            "visual_artifact_path_exposed": False,
            "second_capture_producer": False,
            "blueprint_mutation": False,
            "runtime_plan_generation": False,
            "runner_creation": False,
            "direct_input": False,
            "shell_execution": False,
            "strategy_memory_write": False,
        }


class ExternalAgentReadonlyEvidenceMediator:
    """Materialize host-approved detached Resident evidence for one pending dialogue."""

    def __init__(
        self,
        dialogue_service: ExternalAgentDialogueService,
        context_service: Any,
        *,
        allowed_capability_ids: Sequence[str] = DEFAULT_ALLOWED_EVIDENCE_CAPABILITIES,
        now_ms: NowMs | None = None,
    ) -> None:
        self._dialogue_service = dialogue_service
        self._context_service = context_service
        self._allowed = tuple(dict.fromkeys(str(item).strip() for item in allowed_capability_ids if str(item).strip()))
        self._allowed_set = frozenset(self._allowed)
        self._now_ms = now_ms or _now_ms
        self._lock = threading.RLock()
        self._mediation_count = 0
        self._rejected_proposal_count = 0
        self._last_error = ""

    def _pending(self, dialogue_id: str) -> dict[str, Any]:
        value = self._dialogue_service.pending_for(dialogue_id)
        if not value:
            raise ExternalAgentEvidenceMediationError("EXTERNAL_AGENT_EVIDENCE_DIALOGUE_NOT_PENDING", dialogue_id)
        return value

    def _select(
        self,
        pending: Mapping[str, Any],
        requested: Sequence[str],
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        proposed = tuple(str(item) for item in list(pending.get("suggested_capability_ids", []) or []))
        proposed_set = frozenset(proposed)
        candidates = tuple(requested) if requested else proposed
        admitted: list[str] = []
        rejected: list[str] = []
        for capability_id in candidates:
            if capability_id in proposed_set and capability_id in self._allowed_set:
                if capability_id not in admitted:
                    admitted.append(capability_id)
            else:
                if capability_id not in rejected:
                    rejected.append(capability_id)
        for capability_id in proposed:
            if capability_id not in self._allowed_set and capability_id not in rejected:
                rejected.append(capability_id)
        if not admitted:
            with self._lock:
                self._rejected_proposal_count += len(rejected) or len(proposed)
                self._last_error = "EXTERNAL_AGENT_EVIDENCE_NO_ADMITTED_CAPABILITY"
            raise ExternalAgentEvidenceMediationError(
                "EXTERNAL_AGENT_EVIDENCE_NO_ADMITTED_CAPABILITY",
                ",".join(proposed) if proposed else "no evidence capability proposed",
            )
        return tuple(admitted), tuple(rejected)

    def _collect(
        self,
        capability_ids: Sequence[str],
        *,
        recent_limit: int,
    ) -> dict[str, Any]:
        current_cache: dict[str, Any] | None = None
        recent_cache: dict[str, Any] | None = None

        def current() -> dict[str, Any]:
            nonlocal current_cache
            if current_cache is None:
                value = self._context_service.current(refresh_observation=False)
                current_cache = _json_detached(value if isinstance(value, Mapping) else {})
            return deepcopy(current_cache)

        def recent() -> dict[str, Any]:
            nonlocal recent_cache
            if recent_cache is None:
                value = self._context_service.recent(limit=recent_limit, since_ms=0)
                recent_cache = _json_detached(value if isinstance(value, Mapping) else {})
            return deepcopy(recent_cache)

        items: list[dict[str, Any]] = []
        collected_at_ms = int(self._now_ms())
        for capability_id in capability_ids:
            if capability_id == EVIDENCE_CONTEXT_CURRENT:
                payload = current()
            elif capability_id == EVIDENCE_CONTEXT_RECENT:
                payload = recent()
            elif capability_id == EVIDENCE_OBSERVATION_CURRENT:
                current_payload = current()
                sample = current_payload.get("sample", {}) if isinstance(current_payload, Mapping) else {}
                sample = dict(sample) if isinstance(sample, Mapping) else {}
                payload = {
                    "sample_id": str(sample.get("sample_id", "") or ""),
                    "sampled_at_ms": int(sample.get("sampled_at_ms", 0) or 0),
                    "observation": _json_detached(sample.get("observation", {}) if isinstance(sample.get("observation"), Mapping) else {}),
                    "environment_observation_generation": int(
                        (sample.get("environment", {}) if isinstance(sample.get("environment"), Mapping) else {}).get("observation_generation", 0) or 0
                    ),
                    "detached_snapshot": True,
                }
            else:  # Defensive: selection should make this unreachable.
                raise ExternalAgentEvidenceMediationError("EXTERNAL_AGENT_EVIDENCE_CAPABILITY_UNSUPPORTED", capability_id)
            item = {
                "schema": EXTERNAL_AGENT_EVIDENCE_ITEM_SCHEMA,
                "capability_id": capability_id,
                "collected_at_ms": collected_at_ms,
                "payload": payload,
                "payload_sha256": _sha256(payload),
                "read_only": True,
                "raw_pixels": False,
                "execution_authority": False,
            }
            items.append(item)

        bundle = {
            "schema": EXTERNAL_AGENT_EVIDENCE_BUNDLE_SCHEMA,
            "contract": EXTERNAL_AGENT_EVIDENCE_MEDIATION_CONTRACT,
            "created_at_ms": collected_at_ms,
            "items": items,
            "item_count": len(items),
            "capability_ids": [item["capability_id"] for item in items],
            "detached_json_only": True,
            "raw_pixels": False,
            "visual_artifact_path_exposed": False,
            "second_capture_producer": False,
            "execution_authority": False,
        }
        encoded = _json_bytes(bundle)
        if len(encoded) > MAX_EVIDENCE_BUNDLE_BYTES:
            raise ExternalAgentEvidenceMediationError(
                "EXTERNAL_AGENT_EVIDENCE_BUNDLE_TOO_LARGE",
                f"{len(encoded)}>{MAX_EVIDENCE_BUNDLE_BYTES}",
            )
        bundle["bundle_sha256"] = hashlib.sha256(encoded).hexdigest()
        bundle["byte_size"] = len(encoded)
        return bundle

    def mediate(self, request: ExternalAgentEvidenceMediationRequest) -> ExternalAgentEvidenceMediationResult:
        pending = self._pending(request.dialogue_id)
        admitted, rejected = self._select(pending, request.capability_ids)
        bundle = self._collect(admitted, recent_limit=request.recent_limit)
        # Only after all local evidence has been admitted and materialized do we
        # consume the Phase18K pending fact and issue the single allowed turn 2.
        dialogue_result = self._dialogue_service.reply(
            ExternalAgentDialogueReplyRequest(
                dialogue_id=request.dialogue_id,
                reply_request_id=request.reply_request_id,
                followup_context={
                    "schema": EXTERNAL_AGENT_EVIDENCE_BUNDLE_SCHEMA,
                    "evidence_bundle": bundle,
                    "source": "resident_readonly_evidence_mediator",
                },
                timeout_ms=request.timeout_ms,
            )
        ).to_dict()
        with self._lock:
            self._mediation_count += 1
            self._rejected_proposal_count += len(rejected)
            self._last_error = ""
        return ExternalAgentEvidenceMediationResult(
            request.dialogue_id,
            request.reply_request_id,
            admitted,
            rejected,
            bundle,
            dialogue_result,
        )

    def health(self) -> dict[str, Any]:
        with self._lock:
            return {
                "schema": EXTERNAL_AGENT_EVIDENCE_MEDIATION_HEALTH_SCHEMA,
                "contract": EXTERNAL_AGENT_EVIDENCE_MEDIATION_CONTRACT,
                "enabled": True,
                "allowed_capability_ids": list(self._allowed),
                "mediation_count": self._mediation_count,
                "rejected_proposal_count": self._rejected_proposal_count,
                "last_error": self._last_error,
                "max_evidence_bundle_bytes": MAX_EVIDENCE_BUNDLE_BYTES,
                "max_recent_limit": MAX_RECENT_LIMIT,
                "explicit_resident_control_required": True,
                "external_proposal_is_authority": False,
                "automatic_followup": False,
                "raw_pixels": False,
                "second_capture_producer": False,
                "runtime_authority": False,
            }


__all__ = [
    "EXTERNAL_AGENT_EVIDENCE_MEDIATION_REQUEST_SCHEMA",
    "EXTERNAL_AGENT_EVIDENCE_BUNDLE_SCHEMA",
    "EXTERNAL_AGENT_EVIDENCE_ITEM_SCHEMA",
    "EXTERNAL_AGENT_EVIDENCE_MEDIATION_RESULT_SCHEMA",
    "EXTERNAL_AGENT_EVIDENCE_MEDIATION_HEALTH_SCHEMA",
    "EXTERNAL_AGENT_EVIDENCE_MEDIATION_CONTRACT",
    "EVIDENCE_CONTEXT_CURRENT",
    "EVIDENCE_CONTEXT_RECENT",
    "EVIDENCE_OBSERVATION_CURRENT",
    "DEFAULT_ALLOWED_EVIDENCE_CAPABILITIES",
    "MAX_EVIDENCE_CAPABILITIES",
    "MAX_RECENT_LIMIT",
    "MAX_EVIDENCE_BUNDLE_BYTES",
    "ExternalAgentEvidenceMediationError",
    "ExternalAgentEvidenceMediationRequest",
    "ExternalAgentEvidenceMediationResult",
    "ExternalAgentReadonlyEvidenceMediator",
]
