from __future__ import annotations

"""Host-approved visual evidence mediation for one pending external-agent dialogue.

Phase18M extends the sealed Phase18L/18K advisory boundary with one narrowly
bounded visual capability.  An external agent may *propose* current visual
evidence, but that proposal is never authority.  A separate authenticated
Resident control request is still required.  Koyori then materializes an
ephemeral PNG only through the already-existing ResidentVisualContextService,
validates the host-created artifact, and supplies that local ephemeral handle to
the already-sealed Phase18K second turn.

The caller cannot provide a file path, raw pixel payload, Blueprint, RuntimePlan,
Runner, input, shell, or Strategy Memory authority.  The control-plane result is
redacted: local artifact paths are never returned to the control client.  The
external integration worker receives only host-generated ephemeral image
handles needed for the synchronous advisory call.  No second capture producer is
created.
"""

from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import threading
import time
from typing import Any, Callable, Mapping, Sequence

from automation_studio.external_agent_bounded_dialogue import (
    ExternalAgentDialogueReplyRequest,
    ExternalAgentDialogueService,
)


EXTERNAL_AGENT_VISUAL_EVIDENCE_REQUEST_SCHEMA = "external_agent_visual_evidence_mediation_request_v0_1"
EXTERNAL_AGENT_VISUAL_EVIDENCE_BUNDLE_SCHEMA = "external_agent_visual_evidence_bundle_v0_1"
EXTERNAL_AGENT_VISUAL_EVIDENCE_ITEM_SCHEMA = "external_agent_visual_evidence_item_v0_1"
EXTERNAL_AGENT_VISUAL_EVIDENCE_RESULT_SCHEMA = "external_agent_visual_evidence_mediation_result_v0_1"
EXTERNAL_AGENT_VISUAL_EVIDENCE_HEALTH_SCHEMA = "external_agent_visual_evidence_mediation_health_v0_1"
EXTERNAL_AGENT_VISUAL_EVIDENCE_CONTRACT = (
    "external_agent_visual_evidence_proposal_is_not_authority_explicit_resident_control_host_allowlist_"
    "existing_resident_visual_context_ephemeral_png_single_detached_frame_local_adapter_handle_only_"
    "control_response_path_redacted_existing_phase18k_turn2_no_second_capture_no_blueprint_runtimeplan_"
    "runner_input_shell_memory_authority_v0_1"
)

EVIDENCE_VISUAL_CURRENT = "resident.evidence.visual.current"
DEFAULT_ALLOWED_VISUAL_EVIDENCE_CAPABILITIES = (EVIDENCE_VISUAL_CURRENT,)

MAX_VISUAL_EVIDENCE_CAPABILITIES = 4
MAX_VISUAL_ARTIFACTS = 3
MAX_VISUAL_ARTIFACT_BYTES = 32 * 1024 * 1024
MAX_VISUAL_EVIDENCE_METADATA_BYTES = 96 * 1024
MAX_TIMEOUT_MS = 120_000

NowMs = Callable[[], int]


class ExternalAgentVisualEvidenceMediationError(ValueError):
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
        raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_EVIDENCE_NOT_JSON", str(exc)) from exc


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
        raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_EVIDENCE_NOT_JSON", str(exc)) from exc


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _bounded_capability_ids(value: Any) -> tuple[str, ...]:
    if value in (None, ""):
        return ()
    if not isinstance(value, list) or len(value) > MAX_VISUAL_EVIDENCE_CAPABILITIES:
        raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_EVIDENCE_CAPABILITY_IDS_INVALID")
    result: list[str] = []
    for raw in value:
        item = str(raw or "").strip()
        if not item or len(item) > 256:
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_EVIDENCE_CAPABILITY_ID_INVALID")
        if item not in result:
            result.append(item)
    return tuple(result)


@dataclass(frozen=True)
class ExternalAgentVisualEvidenceMediationRequest:
    dialogue_id: str
    reply_request_id: str
    capability_ids: tuple[str, ...] = field(default_factory=tuple)
    refresh_observation: bool = True
    timeout_ms: int = 15_000

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ExternalAgentVisualEvidenceMediationRequest":
        if not isinstance(payload, Mapping):
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_EVIDENCE_REQUEST_NOT_OBJECT")
        data = {str(key): deepcopy(value) for key, value in payload.items()}
        allowed = {"dialogue_id", "reply_request_id", "capability_ids", "refresh_observation", "timeout_ms"}
        extra = sorted(set(data) - allowed)
        if extra:
            raise ExternalAgentVisualEvidenceMediationError(
                "EXTERNAL_AGENT_VISUAL_EVIDENCE_REQUEST_ADDITIONAL_FIELD", ",".join(extra)
            )
        dialogue_id = str(data.get("dialogue_id", "") or "").strip()
        reply_request_id = str(data.get("reply_request_id", "") or "").strip()
        if not dialogue_id or not reply_request_id:
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_EVIDENCE_REQUEST_IDENTITY_INVALID")
        refresh = data.get("refresh_observation", True)
        if type(refresh) is not bool:
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_EVIDENCE_REFRESH_INVALID")
        timeout_ms = int(data.get("timeout_ms", 15_000) or 0)
        if timeout_ms < 1 or timeout_ms > MAX_TIMEOUT_MS:
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_EVIDENCE_TIMEOUT_INVALID")
        return cls(
            dialogue_id=dialogue_id,
            reply_request_id=reply_request_id,
            capability_ids=_bounded_capability_ids(data.get("capability_ids", [])),
            refresh_observation=refresh,
            timeout_ms=timeout_ms,
        )


@dataclass(frozen=True)
class ExternalAgentVisualEvidenceMediationResult:
    dialogue_id: str
    reply_request_id: str
    admitted_capability_ids: tuple[str, ...]
    rejected_capability_ids: tuple[str, ...]
    evidence_bundle: Mapping[str, Any]
    dialogue_result: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": EXTERNAL_AGENT_VISUAL_EVIDENCE_RESULT_SCHEMA,
            "contract": EXTERNAL_AGENT_VISUAL_EVIDENCE_CONTRACT,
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
            "raw_pixel_payload_in_control_response": False,
            "visual_artifact_path_in_control_response": False,
            "local_adapter_handle_is_host_generated": True,
            "arbitrary_external_visual_path_accepted": False,
            "second_capture_producer": False,
            "framelease_escaped": False,
            "blueprint_mutation": False,
            "runtime_plan_generation": False,
            "runner_creation": False,
            "direct_input": False,
            "shell_execution": False,
            "strategy_memory_write": False,
        }


class ExternalAgentVisualEvidenceMediator:
    """Materialize one host-approved current visual evidence set for turn two."""

    def __init__(
        self,
        dialogue_service: ExternalAgentDialogueService,
        visual_context_service: Any,
        *,
        allowed_capability_ids: Sequence[str] = DEFAULT_ALLOWED_VISUAL_EVIDENCE_CAPABILITIES,
        now_ms: NowMs | None = None,
    ) -> None:
        self._dialogue_service = dialogue_service
        self._visual_context_service = visual_context_service
        self._allowed = tuple(dict.fromkeys(str(item).strip() for item in allowed_capability_ids if str(item).strip()))
        self._allowed_set = frozenset(self._allowed)
        self._now_ms = now_ms or _now_ms
        self._lock = threading.RLock()
        self._mediation_count = 0
        self._artifact_count = 0
        self._rejected_proposal_count = 0
        self._last_error = ""

    def _pending(self, dialogue_id: str) -> dict[str, Any]:
        value = self._dialogue_service.pending_for(dialogue_id)
        if not value:
            raise ExternalAgentVisualEvidenceMediationError(
                "EXTERNAL_AGENT_VISUAL_EVIDENCE_DIALOGUE_NOT_PENDING", dialogue_id
            )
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
            elif capability_id not in rejected:
                rejected.append(capability_id)
        for capability_id in proposed:
            if capability_id not in self._allowed_set and capability_id not in rejected:
                rejected.append(capability_id)
        if not admitted:
            with self._lock:
                self._rejected_proposal_count += len(rejected) or len(proposed)
                self._last_error = "EXTERNAL_AGENT_VISUAL_EVIDENCE_NO_ADMITTED_CAPABILITY"
            raise ExternalAgentVisualEvidenceMediationError(
                "EXTERNAL_AGENT_VISUAL_EVIDENCE_NO_ADMITTED_CAPABILITY",
                ",".join(proposed) if proposed else "no visual evidence capability proposed",
            )
        return tuple(admitted), tuple(rejected)

    def _validate_artifact(self, artifact: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        data = dict(artifact)
        path_text = str(data.get("path", "") or "").strip()
        sha = str(data.get("sha256", "") or "").lower().strip()
        if (
            not path_text
            or len(sha) != 64
            or str(data.get("mime_type", "") or "") != "image/png"
            or data.get("ephemeral") is not True
        ):
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_ARTIFACT_INVALID")
        try:
            path = Path(path_text).expanduser().resolve(strict=True)
        except OSError as exc:
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_ARTIFACT_MISSING", str(exc)) from exc
        expires_at_ms = int(data.get("expires_at_ms", 0) or 0)
        if expires_at_ms <= int(self._now_ms()):
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_ARTIFACT_EXPIRED")
        size = int(path.stat().st_size)
        declared_size = int(data.get("byte_size", size) or size)
        if size < 1 or size > MAX_VISUAL_ARTIFACT_BYTES or declared_size != size:
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_ARTIFACT_SIZE_INVALID")
        with path.open("rb") as handle:
            signature = handle.read(8)
        if signature != b"\x89PNG\r\n\x1a\n":
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_ARTIFACT_NOT_PNG")
        if _sha256_file(path).lower() != sha:
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_ARTIFACT_HASH_MISMATCH")

        source_manifest = data.get("source_frame_manifest", {})
        source_manifest = dict(source_manifest) if isinstance(source_manifest, Mapping) else {}
        public_item = {
            "schema": EXTERNAL_AGENT_VISUAL_EVIDENCE_ITEM_SCHEMA,
            "capability_id": EVIDENCE_VISUAL_CURRENT,
            "artifact_id": str(data.get("artifact_id", "") or "")[:256],
            "role": str(data.get("role", "desktop_full") or "desktop_full")[:128],
            "mime_type": "image/png",
            "width": int(data.get("width", 0) or 0),
            "height": int(data.get("height", 0) or 0),
            "byte_size": size,
            "sha256": sha,
            "created_at_ms": int(data.get("created_at_ms", 0) or 0),
            "expires_at_ms": expires_at_ms,
            "source_observation_session_id": str(data.get("source_observation_session_id", "") or "")[:256],
            "source_frame_manifest": _json_detached(source_manifest),
            "source_region_screen": _json_detached(
                data.get("source_region_screen", {}) if isinstance(data.get("source_region_screen"), Mapping) else {}
            ),
            "read_only": True,
            "ephemeral": True,
            "path_redacted": True,
            "raw_pixel_payload_in_control_response": False,
            "execution_authority": False,
        }
        delivery_item = deepcopy(public_item)
        delivery_item["path_redacted"] = False
        delivery_item["local_artifact_handle"] = {
            "path": str(path),
            "sha256": sha,
            "byte_size": size,
            "mime_type": "image/png",
            "ephemeral": True,
            "expires_at_ms": expires_at_ms,
            "host_generated": True,
            "caller_supplied": False,
            "arbitrary_path_authority": False,
        }
        return public_item, delivery_item

    def _collect(self, capability_ids: Sequence[str], *, refresh_observation: bool) -> tuple[dict[str, Any], dict[str, Any]]:
        if tuple(capability_ids) != (EVIDENCE_VISUAL_CURRENT,):
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_EVIDENCE_CAPABILITY_UNSUPPORTED")
        materialized = self._visual_context_service.materialize_evidence_set(
            refresh_observation=bool(refresh_observation)
        )
        if not isinstance(materialized, Mapping) or materialized.get("ok") is not True:
            detail = str((materialized or {}).get("reason", "") if isinstance(materialized, Mapping) else "")
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_CONTEXT_UNAVAILABLE", detail)
        if materialized.get("second_capture_producer") is not False:
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_SECOND_CAPTURE_FORBIDDEN")
        if materialized.get("framelease_escaped") is not False:
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_FRAMELEASE_ESCAPE_FORBIDDEN")
        if materialized.get("raw_pixel_payload_in_control_response") is not False:
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_RAW_CONTROL_PAYLOAD_FORBIDDEN")
        if materialized.get("execution_authority") is not False:
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_EXECUTION_AUTHORITY_FORBIDDEN")

        raw_artifacts = materialized.get("artifacts", [])
        if not isinstance(raw_artifacts, list) or not raw_artifacts:
            fallback = materialized.get("artifact", {})
            raw_artifacts = [fallback] if isinstance(fallback, Mapping) and fallback else []
        if not raw_artifacts:
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_ARTIFACT_MISSING")

        public_items: list[dict[str, Any]] = []
        delivery_items: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for raw in raw_artifacts[:MAX_VISUAL_ARTIFACTS]:
            if not isinstance(raw, Mapping):
                continue
            public, delivery = self._validate_artifact(raw)
            artifact_id = str(public.get("artifact_id", "") or "")
            if artifact_id and artifact_id in seen_ids:
                continue
            if artifact_id:
                seen_ids.add(artifact_id)
            public_items.append(public)
            delivery_items.append(delivery)
        if not public_items:
            raise ExternalAgentVisualEvidenceMediationError("EXTERNAL_AGENT_VISUAL_ARTIFACT_MISSING")

        created_at_ms = int(self._now_ms())
        common = {
            "schema": EXTERNAL_AGENT_VISUAL_EVIDENCE_BUNDLE_SCHEMA,
            "contract": EXTERNAL_AGENT_VISUAL_EVIDENCE_CONTRACT,
            "created_at_ms": created_at_ms,
            "capability_ids": [EVIDENCE_VISUAL_CURRENT],
            "item_count": len(public_items),
            "single_detached_source_frame": bool(materialized.get("single_detached_source_frame", len(public_items) == 1)),
            "second_capture_producer": False,
            "framelease_escaped": False,
            "execution_authority": False,
        }
        public_bundle = {
            **common,
            "items": public_items,
            "local_artifact_path_exposed": False,
            "raw_pixel_payload_in_control_response": False,
            "local_adapter_handles_present": False,
        }
        metadata_bytes = _json_bytes(public_bundle)
        if len(metadata_bytes) > MAX_VISUAL_EVIDENCE_METADATA_BYTES:
            raise ExternalAgentVisualEvidenceMediationError(
                "EXTERNAL_AGENT_VISUAL_EVIDENCE_METADATA_TOO_LARGE",
                f"{len(metadata_bytes)}>{MAX_VISUAL_EVIDENCE_METADATA_BYTES}",
            )
        public_bundle["bundle_sha256"] = hashlib.sha256(metadata_bytes).hexdigest()
        public_bundle["byte_size"] = len(metadata_bytes)

        delivery_bundle = {
            **common,
            "items": delivery_items,
            "local_adapter_handles_present": True,
            "local_adapter_handles_host_generated": True,
            "arbitrary_external_visual_path_accepted": False,
            "raw_pixel_payload_in_json": False,
        }
        return public_bundle, delivery_bundle

    def mediate(
        self,
        request: ExternalAgentVisualEvidenceMediationRequest,
    ) -> ExternalAgentVisualEvidenceMediationResult:
        pending = self._pending(request.dialogue_id)
        admitted, rejected = self._select(pending, request.capability_ids)
        public_bundle, delivery_bundle = self._collect(
            admitted,
            refresh_observation=request.refresh_observation,
        )
        # Consume the pending fact only after the visual capability is admitted,
        # an artifact exists, and its file/hash/PNG envelope has been validated.
        dialogue_result = self._dialogue_service.reply(
            ExternalAgentDialogueReplyRequest(
                dialogue_id=request.dialogue_id,
                reply_request_id=request.reply_request_id,
                followup_context={
                    "schema": EXTERNAL_AGENT_VISUAL_EVIDENCE_BUNDLE_SCHEMA,
                    "visual_evidence_bundle": delivery_bundle,
                    "source": "resident_approved_visual_evidence_mediator",
                },
                timeout_ms=request.timeout_ms,
            )
        ).to_dict()
        with self._lock:
            self._mediation_count += 1
            self._artifact_count += int(public_bundle.get("item_count", 0) or 0)
            self._rejected_proposal_count += len(rejected)
            self._last_error = ""
        return ExternalAgentVisualEvidenceMediationResult(
            dialogue_id=request.dialogue_id,
            reply_request_id=request.reply_request_id,
            admitted_capability_ids=admitted,
            rejected_capability_ids=rejected,
            evidence_bundle=public_bundle,
            dialogue_result=dialogue_result,
        )

    def health(self) -> dict[str, Any]:
        with self._lock:
            return {
                "schema": EXTERNAL_AGENT_VISUAL_EVIDENCE_HEALTH_SCHEMA,
                "contract": EXTERNAL_AGENT_VISUAL_EVIDENCE_CONTRACT,
                "enabled": True,
                "allowed_capability_ids": list(self._allowed),
                "mediation_count": self._mediation_count,
                "artifact_count": self._artifact_count,
                "rejected_proposal_count": self._rejected_proposal_count,
                "last_error": self._last_error,
                "max_visual_artifacts": MAX_VISUAL_ARTIFACTS,
                "max_visual_artifact_bytes": MAX_VISUAL_ARTIFACT_BYTES,
                "explicit_resident_control_required": True,
                "external_proposal_is_authority": False,
                "local_artifact_path_in_control_response": False,
                "arbitrary_external_visual_path_accepted": False,
                "second_capture_producer": False,
                "framelease_escaped": False,
                "runtime_authority": False,
            }


__all__ = [
    "EXTERNAL_AGENT_VISUAL_EVIDENCE_REQUEST_SCHEMA",
    "EXTERNAL_AGENT_VISUAL_EVIDENCE_BUNDLE_SCHEMA",
    "EXTERNAL_AGENT_VISUAL_EVIDENCE_ITEM_SCHEMA",
    "EXTERNAL_AGENT_VISUAL_EVIDENCE_RESULT_SCHEMA",
    "EXTERNAL_AGENT_VISUAL_EVIDENCE_HEALTH_SCHEMA",
    "EXTERNAL_AGENT_VISUAL_EVIDENCE_CONTRACT",
    "EVIDENCE_VISUAL_CURRENT",
    "DEFAULT_ALLOWED_VISUAL_EVIDENCE_CAPABILITIES",
    "MAX_VISUAL_EVIDENCE_CAPABILITIES",
    "MAX_VISUAL_ARTIFACTS",
    "MAX_VISUAL_ARTIFACT_BYTES",
    "MAX_VISUAL_EVIDENCE_METADATA_BYTES",
    "ExternalAgentVisualEvidenceMediationError",
    "ExternalAgentVisualEvidenceMediationRequest",
    "ExternalAgentVisualEvidenceMediationResult",
    "ExternalAgentVisualEvidenceMediator",
]
