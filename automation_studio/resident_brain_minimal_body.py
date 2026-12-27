from __future__ import annotations

"""V4.447.0 minimal read-only living-body package for Resident Brain.

This module productizes a deliberately small set of *read-only* local body
capabilities behind the sealed EC2 typed capability bus.  It does not execute
Blueprints, create RuntimePlans, dispatch Runner/InputService, expose raw host
paths, open shell/subprocess/network authority, or write memory/product truth.

The Brain may provide only operation-specific bounded selector text in the
existing intent summary.  Workspace source files are discovered only from
product-owned allowlisted roots, converted to opaque ``res.src.*`` references,
and may be read only after that exact ref was issued to the same BE4 session.
"""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path, PureWindowsPath
import json
import re
import time
from typing import Any, Callable, Iterable, Mapping, Sequence

from automation_studio.brain_tool_workspace_capability import (
    BrainCapabilityFactProduction,
    BrainCapabilityFactRequirement,
    BrainToolCapabilityBinding,
    BrainToolCapabilityPlan,
    BrainToolWorkspaceCapabilityBus,
    FACT_RELATION_CORRELATED,
    FACT_RELATION_SCALAR,
    FACT_SESSION_ISSUED_SOURCE_RESOURCE_REF,
    FACT_SOURCE_CONTENT_VERSION,
    LocalToolCapabilityResult,
    ToolCapabilityOwner,
)


RESIDENT_BRAIN_MINIMAL_BODY_SCHEMA = "resident_brain_minimal_body_v0_1"
RESIDENT_BRAIN_MINIMAL_BODY_CONTRACT = (
    "v447_readonly_minimal_living_body_product_owned_ec2_catalog_query_exact_expand_"
    "workspace_search_opaque_resource_ref_bounded_source_read_body_health_application_"
    "state_startup_unfinished_context_no_raw_path_shell_subprocess_network_runtimeplan_"
    "runner_input_memory_write_or_second_runtime_authority_v0_1"
)

CATALOG_SEARCH_CAPABILITY_REF = "resident.body.capability_catalog.search"
CATALOG_EXPAND_CAPABILITY_REF = "resident.body.capability_catalog.expand"
WORKSPACE_SEARCH_CAPABILITY_REF = "resident.body.workspace.search"
WORKSPACE_READ_CAPABILITY_REF = "resident.body.workspace.read"
BODY_HEALTH_CAPABILITY_REF = "resident.body.health.snapshot"
APPLICATION_STATE_CAPABILITY_REF = "resident.body.application.snapshot"
STARTUP_CONTEXT_CAPABILITY_REF = "resident.body.startup_context.snapshot"

MAX_QUERY_CHARS = 320
MAX_SEARCH_RESULTS = 8
MAX_WORKSPACE_SCAN_FILES = 2200
MAX_SOURCE_BYTES = 512 * 1024
MAX_READ_LINES = 120
DEFAULT_READ_LINES = 80
MAX_READ_CONTENT_CHARS = 6_000
MAX_INLINE_TOOL_OUTPUT_BYTES = 8 * 1024
ALLOWED_SOURCE_SUFFIXES = frozenset({".py", ".pyi"})
ALLOWED_SOURCE_ROOTS = ("automation_studio", "provider_workers", "tools")
_RESOURCE_REF_RE = re.compile(r"\bres\.src\.[0-9a-f]{24}\b")
_LINE_RANGE_RE = re.compile(r"\blines?\s+(\d{1,7})(?:\s*[-:]\s*(\d{1,7}))?\b", re.IGNORECASE)
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+(?:[.:-][A-Za-z0-9_]+)*")


def _object_argument_schema(properties: Mapping[str, Any] | None = None, *, required: Sequence[str] = ()) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": dict(properties or {}),
        "required": list(required),
        "additionalProperties": False,
    }


class ResidentBrainMinimalBodyError(ValueError):
    pass


def _now_ms() -> int:
    return max(1, int(time.time() * 1000))


def _text(value: Any, *, code: str, limit: int = MAX_QUERY_CHARS, allow_empty: bool = False) -> str:
    result = str(value or "").strip()
    if not result and allow_empty:
        return ""
    if not result or len(result) > limit or any(ord(ch) < 9 for ch in result):
        raise ResidentBrainMinimalBodyError(code)
    return result


def _tokens(text: str) -> tuple[str, ...]:
    """Tokenize workspace-content queries without carrying sentence punctuation.

    Workspace search intentionally keeps its historical stop-word behavior: the
    query should normally narrow to filenames/symbols rather than generic body
    vocabulary.  Catalog discovery uses the separate semantic tokenizer below.
    """

    ignored = {
        "search", "find", "for", "the", "this", "that", "workspace", "source", "code",
        "capability", "catalog", "exact", "expand", "read", "inspect", "please", "resident",
    }
    values: list[str] = []
    for match in _TOKEN_RE.findall(text.lower()):
        if match in ignored:
            continue
        if match not in values:
            values.append(match)
    return tuple(values[:12])


_CATALOG_QUERY_IGNORED = frozenset({
    "a", "an", "and", "for", "of", "please", "resident", "the", "this", "that", "to",
    "tool", "capability", "using", "with",
})

_CATALOG_QUERY_ALIASES = {
    "builds": "build",
    "catalogs": "catalog",
    "edits": "edit",
    "editing": "edit",
    "execute": "run",
    "executing": "run",
    "files": "file",
    "find": "search",
    "inspection": "read",
    "inspect": "read",
    "logs": "log",
    "reading": "read",
    "sources": "source",
    "tasks": "task",
    "testing": "test",
    "tests": "test",
    "pytest": "test",
    "unittest": "test",
    "discover": "search",
    "discovery": "search",
    "view": "read",
}


def _catalog_query_tokens(text: str) -> tuple[str, ...]:
    """Normalize natural-language capability discovery into semantic terms.

    Unlike workspace-content search, words such as ``workspace``, ``source``,
    ``read``, ``search``, ``edit`` and ``log`` are capability-domain meaning and
    therefore must not be discarded as stop words.  A small provider-neutral
    alias table normalizes grammatical variants plus common tool/framework words
    into generic capability families; it never names a model, task id, binding,
    or capability, and never chooses a capability on the Brain's behalf.
    """

    values: list[str] = []
    for raw in _TOKEN_RE.findall(text.lower()):
        token = _CATALOG_QUERY_ALIASES.get(raw, raw)
        if token in _CATALOG_QUERY_IGNORED:
            continue
        if token not in values:
            values.append(token)
        if "." in raw and any(raw.endswith(suffix) for suffix in ALLOWED_SOURCE_SUFFIXES):
            for implied in ("source", "workspace"):
                if implied not in values:
                    values.append(implied)
    return tuple(values[:16])


def _catalog_field_tokens(value: Any) -> frozenset[str]:
    """Return bounded searchable terms for one public catalog field.

    Dot/colon/hyphen separated product identifiers expose their stable semantic
    components (``workspace.search`` -> ``workspace``, ``search``).  Underscores
    remain intact so effect labels such as ``read_only`` do not falsely advertise
    the semantic operation ``read``.
    """

    result: set[str] = set()
    for raw in _TOKEN_RE.findall(str(value or "").lower()):
        result.add(raw)
        for part in re.split(r"[.:-]+", raw):
            if len(part) >= 2:
                result.add(part)
    return frozenset(result)


def _catalog_row_score(row: Mapping[str, Any], query: str, terms: Sequence[str]) -> int:
    capability_ref = str(row.get("capability_ref", "") or "").lower()
    binding_id = str(row.get("binding_id", "") or "").lower()
    query_lower = query.lower().strip()
    if query_lower in {capability_ref, binding_id}:
        return 100_000

    ref_tokens = _catalog_field_tokens(capability_ref) | _catalog_field_tokens(binding_id)
    tag_tokens = frozenset(
        token
        for item in row.get("semantic_tags", []) or []
        for token in _catalog_field_tokens(item)
    )
    operation_tokens = _catalog_field_tokens(row.get("operation_ref", ""))
    target_tokens = _catalog_field_tokens(row.get("target_ref", "")) | _catalog_field_tokens(row.get("profile_ref", ""))
    family_tokens = _catalog_field_tokens(row.get("capability_family", ""))
    description_tokens = _catalog_field_tokens(row.get("description", ""))

    matched_terms = 0
    score = 0
    for term in terms:
        term_score = 0
        if term in ref_tokens:
            term_score = max(term_score, 40)
        if term in tag_tokens:
            term_score = max(term_score, 36)
        if term in operation_tokens:
            term_score = max(term_score, 34)
        if term in target_tokens:
            term_score = max(term_score, 22)
        if term in family_tokens:
            term_score = max(term_score, 16)
        if term in description_tokens:
            term_score = max(term_score, 12)
        if term_score:
            matched_terms += 1
            score += term_score

    if matched_terms <= 0:
        return 0
    if matched_terms == len(terms):
        score += 24
    elif matched_terms >= 2:
        score += min(16, matched_terms * 3)
    return score


def _opaque_resource_ref(relative_name: str) -> str:
    digest = sha256(relative_name.replace("\\", "/").encode("utf-8")).hexdigest()[:24]
    return f"res.src.{digest}"


def _safe_name(path: Path) -> str:
    return path.name[:160]


def _bounded_records(snapshot: Mapping[str, Any], *, limit: int = 8) -> list[dict[str, Any]]:
    raw = snapshot.get("records", []) if isinstance(snapshot, Mapping) else []
    result: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return result
    for item in raw[:limit]:
        if not isinstance(item, Mapping):
            continue
        result.append(
            {
                "work_id": str(item.get("work_id", "") or "")[:256],
                "goal_ref": str(item.get("goal_ref", "") or "")[:256],
                "current_stage": str(item.get("current_stage", "") or "")[:256],
                "reason": str(item.get("reason", "") or "")[:512],
                "pending_kind": str(item.get("pending_kind", "") or "")[:256],
                "required_next_actor": str(item.get("required_next_actor", "") or "")[:256],
                "allowed_resume_route": str(item.get("allowed_resume_route", "") or "")[:256],
                "terminal_state": str(item.get("terminal_state", "") or "")[:128],
                "record_revision": int(item.get("record_revision", 0) or 0),
            }
        )
    return result


def _bounded_wake_events(snapshot: Mapping[str, Any], *, limit: int = 8) -> list[dict[str, Any]]:
    raw = snapshot.get("events", []) if isinstance(snapshot, Mapping) else []
    result: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return result
    for item in raw[:limit]:
        if not isinstance(item, Mapping):
            continue
        result.append(
            {
                "event_id": str(item.get("event_id", "") or "")[:256],
                "cursor": int(item.get("cursor", 0) or 0),
                "wake_id": str(item.get("wake_id", "") or "")[:256],
                "task_ref": str(item.get("task_ref", "") or "")[:512],
                "goal_ref": str(item.get("goal_ref", "") or "")[:512],
                "due_at_ms": int(item.get("due_at_ms", 0) or 0),
                "fired_at_ms": int(item.get("fired_at_ms", 0) or 0),
                "missed_during_downtime": bool(item.get("missed_during_downtime", False)),
                "checkpoint_ref": str(item.get("checkpoint_ref", "") or "")[:512],
                "last_verified_step": str(item.get("last_verified_step", "") or "")[:1024],
                "unknown_effect": bool(item.get("unknown_effect", False)),
                "revalidation_requirements": [
                    str(value or "")[:64]
                    for value in list(item.get("revalidation_requirements", []) or [])[:8]
                ],
                "continuity_work_id": str(item.get("continuity_work_id", "") or "")[:512],
                "needs_brain_reassessment": bool(item.get("needs_brain_reassessment", True)),
            }
        )
    return result


@dataclass(frozen=True, slots=True)
class _SourceResource:
    resource_ref: str
    workspace_ref: str
    relative_name: str
    absolute_file: Path
    size_bytes: int


class ResidentBrainMinimalBodyService:
    """Product-owned owner collection for the first Resident Brain body toolkit."""

    def __init__(
        self,
        *,
        project_root: str | Path,
        host_health_supplier: Callable[[], Any],
        foreground_supplier: Callable[[], Mapping[str, Any]],
        visual_health_supplier: Callable[[], Mapping[str, Any]],
        context_health_supplier: Callable[[], Mapping[str, Any]],
        unresolved_current_supplier: Callable[[], Mapping[str, Any]],
        unresolved_startup_supplier: Callable[[], Mapping[str, Any]],
        temporal_wake_supplier: Callable[[], Mapping[str, Any]] | None = None,
        device_health_supplier: Callable[[], Mapping[str, Any]] | None = None,
        body_proprioception_supplier: Callable[[], Mapping[str, Any]] | None = None,
        additional_source_roots: Sequence[Mapping[str, Any]] = (),
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        self._root = Path(project_root).expanduser().resolve(strict=False)
        self._host_health_supplier = host_health_supplier
        self._foreground_supplier = foreground_supplier
        self._visual_health_supplier = visual_health_supplier
        self._context_health_supplier = context_health_supplier
        self._unresolved_current_supplier = unresolved_current_supplier
        self._unresolved_startup_supplier = unresolved_startup_supplier
        self._temporal_wake_supplier = temporal_wake_supplier or (lambda: {"available": False, "events": []})
        self._device_health_supplier = device_health_supplier or (
            lambda: {
                "schema": "device_health_body_brain_projection_v0_1",
                "state": "UNKNOWN",
                "fresh": False,
                "health_generation": 0,
                "reason_codes": ["DEVICE_HEALTH_UNAVAILABLE"],
                "components": [],
            }
        )
        self._now_ms = now_ms or _now_ms
        self._body_proprioception_supplier = body_proprioception_supplier
        source_roots: list[tuple[str, Path, tuple[str, ...]]] = []
        for root_name in ALLOWED_SOURCE_ROOTS:
            source_roots.append((f"workspace.project.{root_name}", (self._root / root_name).resolve(strict=False), tuple(sorted(ALLOWED_SOURCE_SUFFIXES))))
        for raw in additional_source_roots:
            if not isinstance(raw, Mapping):
                raise ResidentBrainMinimalBodyError("V447_ADDITIONAL_SOURCE_ROOT_INVALID")
            workspace_ref = _text(raw.get("workspace_ref"), code="V447_ADDITIONAL_WORKSPACE_REF_INVALID", limit=160)
            root_path = Path(str(raw.get("root", "") or "")).expanduser().resolve(strict=False)
            suffixes_raw = raw.get("allowed_suffixes", tuple(sorted(ALLOWED_SOURCE_SUFFIXES)))
            if not isinstance(suffixes_raw, (list, tuple)) or not suffixes_raw:
                raise ResidentBrainMinimalBodyError("V447_ADDITIONAL_SUFFIXES_INVALID")
            suffixes: list[str] = []
            for item in suffixes_raw:
                value = str(item or "").strip().lower()
                if not value.startswith(".") or len(value) > 16 or any(ch not in ".abcdefghijklmnopqrstuvwxyz0123456789" for ch in value):
                    raise ResidentBrainMinimalBodyError("V447_ADDITIONAL_SUFFIX_INVALID")
                if value not in suffixes:
                    suffixes.append(value)
            source_roots.append((workspace_ref, root_path, tuple(suffixes)))
        self._source_roots = tuple(source_roots)
        self._tool_bus: BrainToolWorkspaceCapabilityBus | None = None
        self._source_resources: dict[str, _SourceResource] = {}
        self._issued_resources: dict[str, set[str]] = {}
        self._resource_issuance_lineage: dict[str, dict[str, dict[str, Any]]] = {}
        self._issued_source_versions: dict[str, dict[str, dict[str, Any]]] = {}
        self._source_index_ready = False
        self._catalog_search_count = 0
        self._catalog_expand_count = 0
        self._workspace_search_count = 0
        self._workspace_read_count = 0
        self._released_session_count = 0
        self._released_resource_ref_count = 0

    def release_session(self, session_id: str) -> dict[str, int]:
        session = str(session_id or "").strip()
        if not session:
            raise ResidentBrainMinimalBodyError("V447_RELEASE_SESSION_ID_REQUIRED")
        resource_count = len(self._issued_resources.pop(session, set()))
        self._resource_issuance_lineage.pop(session, None)
        self._issued_source_versions.pop(session, None)
        self._released_session_count += 1
        self._released_resource_ref_count += resource_count
        return {"released_session_count": 1, "released_resource_ref_count": resource_count}

    def attach_tool_bus(self, bus: BrainToolWorkspaceCapabilityBus) -> None:
        if self._tool_bus is not None and self._tool_bus is not bus:
            raise ResidentBrainMinimalBodyError("V447_TOOL_BUS_ALREADY_ATTACHED")
        self._tool_bus = bus

    @staticmethod
    def bindings() -> tuple[BrainToolCapabilityBinding, ...]:
        read_only = "READ_ONLY"
        return (
            BrainToolCapabilityBinding(
                binding_id="resident.body.binding.capability_catalog.search",
                capability_ref=CATALOG_SEARCH_CAPABILITY_REF,
                capability_family="WORKSPACE_READ",
                effect_class=read_only,
                owner_id="resident.body.owner.capability_catalog.search",
                target_ref="resident.body.catalog",
                operation_ref="search",
                profile_ref="resident.body.catalog.v0_1",
                result_schema="resident_body_capability_catalog_search_result_v0_1",
                description=(
                    "Search the authoritative Resident Brain body capability catalog using typed intent.arguments.query/limit. "
                    "Each match is already a directly callable opaque capability_handle card with its typed argument_schema; "
                    "call the returned handle directly instead of routing it back through catalog expansion. "
                    "No filesystem path, command, endpoint or arbitrary argument object is accepted."
                ),
                semantic_tags=("catalog", "capability", "discovery", "search", "read_only"),
                argument_schema=_object_argument_schema(
                    {
                        "query": {"type": "string", "minLength": 1, "maxLength": MAX_QUERY_CHARS},
                        "limit": {"type": "integer", "minimum": 1, "maximum": MAX_SEARCH_RESULTS},
                    },
                    required=("query",),
                ),
                bootstrap_visible=True,
                deadline_ms=2_000,
                max_output_bytes=MAX_INLINE_TOOL_OUTPUT_BYTES,
            ),
            BrainToolCapabilityBinding(
                binding_id="resident.body.binding.capability_catalog.expand",
                capability_ref=CATALOG_EXPAND_CAPABILITY_REF,
                capability_family="WORKSPACE_READ",
                effect_class=read_only,
                owner_id="resident.body.owner.capability_catalog.expand",
                target_ref="resident.body.catalog",
                operation_ref="exact_expand",
                profile_ref="resident.body.catalog.v0_1",
                result_schema="resident_body_capability_catalog_expand_result_v0_1",
                description=(
                    "Expand one exact body capability using typed intent.arguments.capability_handle. The authoritative product catalog, "
                    "not BE1 top-k visibility, resolves the opaque handle internally."
                ),
                semantic_tags=("catalog", "capability", "exact", "read_only"),
                argument_schema=_object_argument_schema(
                    {"capability_handle": {"type": "string", "pattern": r"^body\.cap\.[0-9a-f]{40}$"}},
                    required=("capability_handle",),
                ),
                # Search results already carry complete directly-callable cards.  Keeping
                # exact-expand permanently bootstrap-visible makes it a self-referential
                # attractor for replaceable models ("expand" before they have a handle).
                # It remains discoverable/callable, but is not part of the mandatory
                # bootstrap surface.
                bootstrap_visible=False,
                deadline_ms=2_000,
                max_output_bytes=MAX_INLINE_TOOL_OUTPUT_BYTES,
            ),
            BrainToolCapabilityBinding(
                binding_id="resident.body.binding.workspace.search",
                capability_ref=WORKSPACE_SEARCH_CAPABILITY_REF,
                capability_family="CODE_INSPECTION",
                effect_class=read_only,
                owner_id="resident.body.owner.workspace.search",
                target_ref="resident.source.workspace",
                operation_ref="search",
                profile_ref="resident.source.workspace.v0_1",
                result_schema="resident_body_workspace_search_result_v0_1",
                description=(
                    "Search product-owned source roots using typed intent.arguments.query/limit. Results expose only opaque "
                    "res.src.* references, safe names and snippets; raw host paths are never returned."
                ),
                semantic_tags=("workspace", "search", "source", "opaque_resource", "read_only"),
                argument_schema=_object_argument_schema(
                    {
                        "query": {"type": "string", "minLength": 1, "maxLength": MAX_QUERY_CHARS},
                        "limit": {"type": "integer", "minimum": 1, "maximum": MAX_SEARCH_RESULTS},
                    },
                    required=("query",),
                ),
                produces=(
                    BrainCapabilityFactProduction(
                        fact_kind=FACT_SESSION_ISSUED_SOURCE_RESOURCE_REF,
                        relation=FACT_RELATION_SCALAR,
                        output_bindings=(("results[].resource_ref", "resource_ref"),),
                    ),
                ),
                deadline_ms=10_000,
                max_output_bytes=MAX_INLINE_TOOL_OUTPUT_BYTES,
            ),
            BrainToolCapabilityBinding(
                binding_id="resident.body.binding.workspace.read",
                capability_ref=WORKSPACE_READ_CAPABILITY_REF,
                capability_family="CODE_INSPECTION",
                effect_class=read_only,
                owner_id="resident.body.owner.workspace.read",
                target_ref="resident.source.workspace",
                operation_ref="read_issued_resource",
                profile_ref="resident.source.workspace.v0_1",
                result_schema="resident_body_workspace_read_result_v0_1",
                description=(
                    "Read a bounded source window from one opaque res.src.* ref previously issued by workspace.search to this "
                    "same BE4 session using typed resource_ref/start_line/max_lines arguments."
                ),
                semantic_tags=("workspace", "read", "source", "opaque_resource", "read_only"),
                argument_schema=_object_argument_schema(
                    {
                        "resource_ref": {"type": "string", "pattern": r"^res\.src\.[0-9a-f]{24}$"},
                        "start_line": {"type": "integer", "minimum": 1, "maximum": MAX_SOURCE_BYTES},
                        "max_lines": {"type": "integer", "minimum": 1, "maximum": MAX_READ_LINES},
                    },
                    required=("resource_ref",),
                ),
                requires=(
                    BrainCapabilityFactRequirement(
                        fact_kind=FACT_SESSION_ISSUED_SOURCE_RESOURCE_REF,
                        relation=FACT_RELATION_SCALAR,
                        argument_bindings=(("resource_ref", "resource_ref"),),
                        discovery_semantics=("workspace", "search", "source", "opaque_resource"),
                        detail="Requires a same-session source resource reference formally issued by workspace source discovery.",
                    ),
                ),
                produces=(
                    BrainCapabilityFactProduction(
                        fact_kind=FACT_SOURCE_CONTENT_VERSION,
                        relation=FACT_RELATION_CORRELATED,
                        output_bindings=(("resource_ref", "resource_ref"), ("content_digest", "expected_sha256")),
                    ),
                ),
                deadline_ms=3_000,
                max_output_bytes=MAX_INLINE_TOOL_OUTPUT_BYTES,
            ),
            BrainToolCapabilityBinding(
                binding_id="resident.body.binding.health.snapshot",
                capability_ref=BODY_HEALTH_CAPABILITY_REF,
                capability_family="WORKSPACE_READ",
                effect_class=read_only,
                owner_id="resident.body.owner.health.snapshot",
                target_ref="resident.body.health",
                operation_ref="snapshot",
                profile_ref="resident.body.health.v0_1",
                result_schema="resident_body_health_snapshot_v0_1",
                description="Read body proprioception: senses, bound target, input ownership, selected run transport, standing permissions and device health. Exists/configured/current/authorized/occupied are distinct; null means unknown. This snapshot never grants execution permission.",
                semantic_tags=("health", "proprioception", "resident", "read_only"),
                argument_schema=_object_argument_schema(),
                deadline_ms=2_000,
                max_output_bytes=64 * 1024,
            ),
            BrainToolCapabilityBinding(
                binding_id="resident.body.binding.application.snapshot",
                capability_ref=APPLICATION_STATE_CAPABILITY_REF,
                capability_family="WORKSPACE_READ",
                effect_class=read_only,
                owner_id="resident.body.owner.application.snapshot",
                target_ref="resident.application.state",
                operation_ref="snapshot",
                profile_ref="resident.application.state.v0_1",
                result_schema="resident_body_application_snapshot_v0_1",
                description="Read bounded current Resident host/run and foreground application state without control authority.",
                semantic_tags=("application", "process", "foreground", "state", "read_only"),
                argument_schema=_object_argument_schema(),
                deadline_ms=2_000,
                max_output_bytes=MAX_INLINE_TOOL_OUTPUT_BYTES,
            ),
            BrainToolCapabilityBinding(
                binding_id="resident.body.binding.startup_context.snapshot",
                capability_ref=STARTUP_CONTEXT_CAPABILITY_REF,
                capability_family="WORKSPACE_READ",
                effect_class=read_only,
                owner_id="resident.body.owner.startup_context.snapshot",
                target_ref="resident.startup.context",
                operation_ref="snapshot",
                profile_ref="resident.startup.context.v0_1",
                result_schema="resident_body_startup_context_snapshot_v0_1",
                description=(
                    "Read bounded startup/current unresolved-work metadata. This is continuity context only: it never "
                    "restores Runner/Input/FrameLease/MCP state and never auto-resumes work."
                ),
                semantic_tags=("startup", "continuity", "unfinished_work", "read_only"),
                argument_schema=_object_argument_schema(),
                deadline_ms=2_000,
                max_output_bytes=MAX_INLINE_TOOL_OUTPUT_BYTES,
            ),
        )

    def owners(self) -> Mapping[str, ToolCapabilityOwner]:
        return {
            "resident.body.owner.capability_catalog.search": self._catalog_search_owner,
            "resident.body.owner.capability_catalog.expand": self._catalog_expand_owner,
            "resident.body.owner.workspace.search": self._workspace_search_owner,
            "resident.body.owner.workspace.read": self._workspace_read_owner,
            "resident.body.owner.health.snapshot": self._body_health_owner,
            "resident.body.owner.application.snapshot": self._application_state_owner,
            "resident.body.owner.startup_context.snapshot": self._startup_context_owner,
        }

    def _result(
        self,
        plan: BrainToolCapabilityPlan,
        *,
        reason: str,
        output_schema: str,
        output: Mapping[str, Any],
        ttl_ms: int = 60_000,
    ) -> LocalToolCapabilityResult:
        now = max(1, int(self._now_ms()))
        return LocalToolCapabilityResult(
            ok=True,
            reason=reason,
            owner_id=plan.owner_id,
            target_ref=plan.target_ref,
            output_schema=output_schema,
            output=dict(output),
            observed_at_ms=now,
            expires_at_ms=now + max(1_000, int(ttl_ms)),
            provenance_refs=(plan.profile_ref, plan.operation_ref),
        )

    def _catalog_rows(self) -> tuple[dict[str, Any], ...]:
        if self._tool_bus is None:
            raise ResidentBrainMinimalBodyError("V447_TOOL_BUS_NOT_ATTACHED")
        return self._tool_bus.authoritative_catalog_public_rows()

    def _catalog_search_owner(self, plan: BrainToolCapabilityPlan) -> LocalToolCapabilityResult:
        args = dict(plan.request_arguments or {})
        query = _text(args.get("query") or plan.request_summary, code="V447_CATALOG_QUERY_INVALID")
        limit_raw = args.get("limit", MAX_SEARCH_RESULTS)
        if isinstance(limit_raw, bool) or not isinstance(limit_raw, int) or not 1 <= limit_raw <= MAX_SEARCH_RESULTS:
            raise ResidentBrainMinimalBodyError("V447_CATALOG_LIMIT_INVALID")
        limit = int(limit_raw)
        terms = _catalog_query_tokens(query)
        if not terms:
            raise ResidentBrainMinimalBodyError("V447_CATALOG_QUERY_EMPTY")
        rows = self._catalog_rows()
        scored: list[tuple[int, dict[str, Any]]] = []
        for row in rows:
            score = _catalog_row_score(row, query, terms)
            if score <= 0:
                continue
            scored.append((score, row))
        scored.sort(key=lambda item: (-item[0], str(item[1].get("capability_ref", ""))))
        matches: list[dict[str, Any]] = []
        dependency_candidates: list[dict[str, Any]] = []
        if self._tool_bus is None:
            raise ResidentBrainMinimalBodyError("V447_TOOL_BUS_NOT_ATTACHED")
        for _, row in scored[:limit]:
            handle = self._tool_bus.capability_handle_for(plan.session_id, str(row.get("binding_id", "") or ""))
            card = self._tool_bus.brain_capability_card_for_handle(plan.session_id, handle)
            matches.append(
                {
                    "capability_handle": card.get("capability_handle", ""),
                    "purpose": card.get("purpose", ""),
                    "capability_family": card.get("capability_family", ""),
                    "semantic_tags": list(card.get("semantic_tags", []) or []),
                    "effect_class": card.get("effect_class", ""),
                    "availability": card.get("availability", ""),
                    "grounding_mode": card.get("grounding_mode", ""),
                    "argument_schema": dict(card.get("argument_schema", {}) or {}),
                }
            )
            # Preserve V4.455 first-class dependency metadata without inflating every
            # catalog match.  The compact match list remains backward-compatible;
            # dependency_cards enrich matched handles only and never add authority.
            # Provider cards are one-level disclosure only (no recursive provider
            # expansion, selection or invocation).
            if card.get("requires") or card.get("prerequisite_providers"):
                providers: list[dict[str, Any]] = []
                for raw_provider in list(card.get("prerequisite_providers", []) or [])[:16]:
                    if not isinstance(raw_provider, Mapping):
                        continue
                    providers.append(
                        {
                            "capability_handle": raw_provider.get("capability_handle", ""),
                            "purpose": raw_provider.get("purpose", ""),
                            "capability_family": raw_provider.get("capability_family", ""),
                            "semantic_tags": list(raw_provider.get("semantic_tags", []) or []),
                            "effect_class": raw_provider.get("effect_class", ""),
                            "availability": raw_provider.get("availability", ""),
                            "grounding_mode": raw_provider.get("grounding_mode", ""),
                            "argument_schema": dict(raw_provider.get("argument_schema", {}) or {}),
                            "requires": list(raw_provider.get("requires", []) or []),
                            "produces": list(raw_provider.get("produces", []) or []),
                            "provides_fact_kind": raw_provider.get("provides_fact_kind", ""),
                            "satisfies_argument_paths": list(raw_provider.get("satisfies_argument_paths", []) or []),
                            "provider_disclosure_reason": raw_provider.get("provider_disclosure_reason", ""),
                            "auto_selected": bool(raw_provider.get("auto_selected", False)),
                            "auto_invoked": bool(raw_provider.get("auto_invoked", False)),
                        }
                    )
                dependency_candidates.append(
                    {
                        "capability_handle": card.get("capability_handle", ""),
                        "requires": list(card.get("requires", []) or []),
                        "produces": list(card.get("produces", []) or []),
                        "prerequisite_providers": providers,
                        "prerequisite_provider_count": len(providers),
                        "prerequisite_providers_are_disclosure_only": True,
                        "backend_auto_planning": False,
                    }
                )

        output: dict[str, Any] = {
            "query": query,
            "catalog_digest": self._tool_bus.authoritative_catalog_digest if self._tool_bus is not None else "",
            "match_count": len(matches),
            "matches": matches,
            "matches_are_directly_callable": True,
            "call_discovered_handle_directly": True,
            "catalog_expand_required_before_call": False,
            "bounded": True,
            "authoritative_catalog": True,
            "be1_top_k_is_not_authority": True,
        }
        # Keep the whole public catalog result inside the long-standing BE1 inline
        # budget.  A large blocked capability must not crowd compact discovery
        # matches out of the result; enrich only dependency cards that fit.
        dependency_cards: list[dict[str, Any]] = []
        for detail in dependency_candidates:
            prospective = dict(output)
            prospective["dependency_cards"] = [*dependency_cards, detail]
            prospective["dependency_card_count"] = len(dependency_cards) + 1
            prospective["dependency_cards_are_enrichment_only"] = True
            if len(json.dumps(prospective, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")) > MAX_INLINE_TOOL_OUTPUT_BYTES:
                continue
            dependency_cards.append(detail)
        if dependency_candidates:
            output["dependency_cards"] = dependency_cards
            output["dependency_card_count"] = len(dependency_cards)
            output["dependency_cards_are_enrichment_only"] = True
            output["dependency_cards_budget_applied"] = len(dependency_cards) < len(dependency_candidates)

        self._catalog_search_count += 1
        return self._result(
            plan,
            reason="V447_CAPABILITY_CATALOG_SEARCH_READY",
            output_schema=plan.result_schema,
            output=output,
        )

    def _catalog_expand_owner(self, plan: BrainToolCapabilityPlan) -> LocalToolCapabilityResult:
        args = dict(plan.request_arguments or {})
        selector = _text(
            args.get("capability_handle") or args.get("selector") or plan.request_summary,
            code="V447_CATALOG_SELECTOR_INVALID",
            limit=512,
        )
        if self._tool_bus is None:
            raise ResidentBrainMinimalBodyError("V447_TOOL_BUS_NOT_ATTACHED")
        try:
            if selector.startswith("body.cap."):
                card = self._tool_bus.brain_capability_card_for_handle(plan.session_id, selector)
            else:
                # Historical deterministic tests may still use a private product-side
                # selector.  Convert it immediately to the same opaque card; it is never
                # projected as the replaceable-Brain product contract.
                handle = self._tool_bus.capability_handle_for(plan.session_id, selector)
                card = self._tool_bus.brain_capability_card_for_handle(plan.session_id, handle)
        except Exception as exc:
            raise ResidentBrainMinimalBodyError("V447_CAPABILITY_EXACT_SELECTOR_NOT_FOUND") from exc
        self._catalog_expand_count += 1
        return self._result(
            plan,
            reason="V447_CAPABILITY_CATALOG_EXPAND_READY",
            output_schema=plan.result_schema,
            output={
                "capability": card,
                "authoritative_catalog": True,
                "read_only": True,
                "execution_authority": False,
                "internal_binding_identity_exposed": False,
            },
        )

    def _ensure_source_index(self) -> None:
        if self._source_index_ready:
            return
        resources: dict[str, _SourceResource] = {}
        seen = 0
        for workspace_ref, root, suffixes in self._source_roots:
            if not root.is_dir():
                continue
            for path in sorted(root.rglob("*")):
                if seen >= MAX_WORKSPACE_SCAN_FILES:
                    break
                if not path.is_file() or path.suffix.lower() not in set(suffixes):
                    continue
                try:
                    resolved = path.resolve(strict=True)
                    relative = resolved.relative_to(root)
                    size = resolved.stat().st_size
                except (OSError, ValueError):
                    continue
                if size <= 0 or size > MAX_SOURCE_BYTES:
                    continue
                rel = relative.as_posix()
                ref = _opaque_resource_ref(f"{workspace_ref}|{rel}")
                resources[ref] = _SourceResource(ref, workspace_ref, rel, resolved, size)
                seen += 1
            if seen >= MAX_WORKSPACE_SCAN_FILES:
                break
        self._source_resources = resources
        self._source_index_ready = True

    def resolve_issued_resource(self, session_id: str, resource_ref: str) -> Mapping[str, Any]:
        """Internal product lookup for a same-session opaque source resource.

        The returned absolute file is never projected to the Brain; side-effect owners
        may use it only after their own workspace authorization checks.
        """
        issued = self._issued_resources.get(str(session_id or ""), set())
        if resource_ref not in issued:
            raise ResidentBrainMinimalBodyError("V447_WORKSPACE_RESOURCE_NOT_ISSUED_TO_SESSION")
        self._ensure_source_index()
        resource = self._source_resources.get(resource_ref)
        if resource is None:
            raise ResidentBrainMinimalBodyError("V447_WORKSPACE_RESOURCE_NOT_FOUND")
        return {
            "resource_ref": resource.resource_ref,
            "workspace_ref": resource.workspace_ref,
            "relative_name": resource.relative_name,
            "absolute_file": resource.absolute_file,
            "size_bytes": resource.size_bytes,
        }

    def _workspace_search_owner(self, plan: BrainToolCapabilityPlan) -> LocalToolCapabilityResult:
        args = dict(plan.request_arguments or {})
        query = _text(args.get("query") or plan.request_summary, code="V447_WORKSPACE_QUERY_INVALID")
        limit_raw = args.get("limit", MAX_SEARCH_RESULTS)
        if isinstance(limit_raw, bool) or not isinstance(limit_raw, int) or not 1 <= limit_raw <= MAX_SEARCH_RESULTS:
            raise ResidentBrainMinimalBodyError("V447_WORKSPACE_LIMIT_INVALID")
        limit = int(limit_raw)
        terms = _tokens(query)
        if not terms:
            raise ResidentBrainMinimalBodyError("V447_WORKSPACE_QUERY_EMPTY")
        self._ensure_source_index()
        scored: list[tuple[int, _SourceResource, str, int]] = []
        filename_candidates: list[tuple[int, _SourceResource]] = []
        for resource in self._source_resources.values():
            rel_lower = resource.relative_name.lower()
            filename_hits = sum(1 for term in terms if term in rel_lower)
            if filename_hits > 0:
                filename_candidates.append((filename_hits, resource))

        # Exact/name-oriented source lookup is the overwhelmingly common first step
        # for Resident code work.  Do not read every allowlisted source file merely
        # to discover a filename match: on a cold Windows filesystem/AV cache that
        # can exceed EC2's operation deadline even though the desired file was
        # identifiable from product-owned metadata alone.  If any filename matches
        # exist, inspect only those candidates for previews/content tie-breaking.
        # Content-only search remains available as a bounded fallback when the name
        # phase finds nothing.
        scan_resources: Iterable[_SourceResource]
        if filename_candidates:
            filename_candidates.sort(key=lambda item: (-item[0], item[1].relative_name))
            scan_resources = (item[1] for item in filename_candidates[: max(MAX_SEARCH_RESULTS * 4, MAX_SEARCH_RESULTS)])
        else:
            scan_resources = self._source_resources.values()

        for resource in scan_resources:
            rel_lower = resource.relative_name.lower()
            filename_hits = sum(1 for term in terms if term in rel_lower)
            try:
                text = resource.absolute_file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            content_lower = text.lower()
            content_hits = sum(content_lower.count(term) for term in terms)
            if filename_hits <= 0 and content_hits <= 0:
                continue
            first_line = 1
            preview = ""
            for index, line in enumerate(text.splitlines(), start=1):
                lower = line.lower()
                if any(term in lower for term in terms):
                    first_line = index
                    preview = line.strip()[:360]
                    break
            score = filename_hits * 100 + min(content_hits, 50) * 5
            scored.append((score, resource, preview, first_line))
        scored.sort(key=lambda item: (-item[0], item[1].relative_name))
        selected = scored[:limit]
        issued = self._issued_resources.setdefault(plan.session_id, set())
        lineage = self._resource_issuance_lineage.setdefault(plan.session_id, {})
        results: list[dict[str, Any]] = []
        for score, resource, preview, first_line in selected:
            issued.add(resource.resource_ref)
            lineage[resource.resource_ref] = {
                "issued_at_ms": int(self._now_ms()),
                "issuer": "resident.body.owner.workspace.search",
                "workspace_ref": resource.workspace_ref,
            }
            results.append(
                {
                    "resource_ref": resource.resource_ref,
                    "workspace_ref": resource.workspace_ref,
                    "display_name": _safe_name(resource.absolute_file),
                    "resource_kind": "python_source",
                    "size_bytes": resource.size_bytes,
                    "score": score,
                    "line_hint": first_line,
                    "match_preview": preview,
                    "raw_host_location_exposed": False,
                }
            )
        self._workspace_search_count += 1
        return self._result(
            plan,
            reason="V447_WORKSPACE_SEARCH_READY",
            output_schema=plan.result_schema,
            output={
                "query": query,
                "result_count": len(results),
                "results": results,
                "opaque_resource_refs": True,
                "raw_host_locations_exposed": False,
                "scan_file_budget": MAX_WORKSPACE_SCAN_FILES,
            },
        )

    def _workspace_read_owner(self, plan: BrainToolCapabilityPlan) -> LocalToolCapabilityResult:
        args = dict(plan.request_arguments or {})
        selector = _text(plan.request_summary, code="V447_WORKSPACE_READ_SELECTOR_INVALID")
        resource_arg = str(args.get("resource_ref", "") or "").strip()
        refs = [resource_arg] if _RESOURCE_REF_RE.fullmatch(resource_arg) else _RESOURCE_REF_RE.findall(selector)
        if len(refs) != 1:
            raise ResidentBrainMinimalBodyError("V447_WORKSPACE_READ_RESOURCE_REF_REQUIRED")
        resource_ref = refs[0]
        issued = self._issued_resources.get(plan.session_id, set())
        if resource_ref not in issued:
            raise ResidentBrainMinimalBodyError("V447_WORKSPACE_READ_RESOURCE_NOT_ISSUED_TO_SESSION")
        self._ensure_source_index()
        resource = self._source_resources.get(resource_ref)
        if resource is None:
            raise ResidentBrainMinimalBodyError("V447_WORKSPACE_READ_RESOURCE_NOT_FOUND")
        try:
            lines = resource.absolute_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as exc:
            raise ResidentBrainMinimalBodyError(f"V447_WORKSPACE_READ_FAILED:{type(exc).__name__}") from exc
        start = 1
        max_lines = DEFAULT_READ_LINES
        if "start_line" in args:
            raw_start = args.get("start_line")
            if isinstance(raw_start, bool) or not isinstance(raw_start, int) or raw_start < 1:
                raise ResidentBrainMinimalBodyError("V447_WORKSPACE_READ_LINE_START_INVALID")
            start = int(raw_start)
        if "max_lines" in args:
            raw_max_lines = args.get("max_lines")
            if isinstance(raw_max_lines, bool) or not isinstance(raw_max_lines, int) or not 1 <= raw_max_lines <= MAX_READ_LINES:
                raise ResidentBrainMinimalBodyError("V447_WORKSPACE_READ_MAX_LINES_INVALID")
            max_lines = int(raw_max_lines)
        line_match = _LINE_RANGE_RE.search(selector)
        if line_match and "start_line" not in args:
            start = max(1, int(line_match.group(1)))
            explicit_end = int(line_match.group(2) or start + DEFAULT_READ_LINES - 1)
            max_lines = min(MAX_READ_LINES, max(1, explicit_end - start + 1))
        if start > max(1, len(lines)):
            raise ResidentBrainMinimalBodyError("V447_WORKSPACE_READ_LINE_START_OUT_OF_RANGE")
        requested_end = min(len(lines), start + max_lines - 1)
        rendered: list[str] = []
        end = start - 1
        used_chars = 0
        for number in range(start, requested_end + 1):
            row = f"{number}: {lines[number - 1]}"
            addition = len(row) + (1 if rendered else 0)
            if rendered and used_chars + addition > MAX_READ_CONTENT_CHARS:
                break
            if not rendered and addition > MAX_READ_CONTENT_CHARS:
                row = row[:MAX_READ_CONTENT_CHARS]
                addition = len(row)
            rendered.append(row)
            used_chars += addition
            end = number
        content = "\n".join(rendered)
        next_start_line = end + 1 if end < len(lines) else 0
        content_digest = "sha256:" + sha256(resource.absolute_file.read_bytes()).hexdigest()
        self._issued_source_versions.setdefault(plan.session_id, {})[resource_ref] = {
            "resource_ref": resource_ref,
            "expected_sha256": content_digest,
            "issued_at_ms": int(self._now_ms()),
            "issuer": "resident.body.owner.workspace.read",
            "workspace_ref": resource.workspace_ref,
        }
        self._workspace_read_count += 1
        return self._result(
            plan,
            reason="V447_WORKSPACE_READ_READY",
            output_schema=plan.result_schema,
            output={
                "resource_ref": resource_ref,
                "workspace_ref": resource.workspace_ref,
                "display_name": _safe_name(resource.absolute_file),
                "resource_kind": "python_source",
                "start_line": start,
                "end_line": end,
                "total_lines": len(lines),
                "next_start_line": next_start_line,
                "eof": next_start_line == 0,
                "truncated": end < requested_end or next_start_line != 0,
                "content": content,
                "content_digest": content_digest,
                "raw_host_location_exposed": False,
                "bounded_read": True,
            },
            ttl_ms=120_000,
        )

    def session_fact_records(self, session_id: str) -> tuple[dict[str, Any], ...]:
        """Reconstruct current same-session source facts from owner issuance ledgers.

        This is a read-only projection over the existing source authority.  It does
        not infer new content-version facts from mere resource discovery: a version
        becomes usable only after workspace.read formally issued that digest.
        """
        session = str(session_id or "").strip()
        if not session:
            return ()
        self._ensure_source_index()
        rows: list[dict[str, Any]] = []
        issued = self._issued_resources.get(session, set())
        lineage = self._resource_issuance_lineage.get(session, {})
        versions = self._issued_source_versions.get(session, {})
        for ref in sorted(issued)[:32]:
            resource = self._source_resources.get(ref)
            meta = dict(lineage.get(ref, {}) or {})
            if resource is None:
                continue
            rows.append({
                "fact_kind": FACT_SESSION_ISSUED_SOURCE_RESOURCE_REF,
                "scope": "SAME_BE4_SESSION",
                "subject_ref": ref,
                "bundle_id": "fact.source.ref." + sha256(f"{session}|{ref}".encode("utf-8")).hexdigest()[:24],
                "value": {"resource_ref": ref},
                "issued_at_ms": int(meta.get("issued_at_ms", 0) or 0),
                "issuer": str(meta.get("issuer", "resident.body.owner.workspace.search") or "")[:160],
                "validity": "CURRENT",
                "lineage": {"workspace_ref": resource.workspace_ref},
            })
            version = dict(versions.get(ref, {}) or {})
            expected = str(version.get("expected_sha256", "") or "")
            if not expected.startswith("sha256:") or not resource.absolute_file.is_file():
                continue
            try:
                current = "sha256:" + sha256(resource.absolute_file.read_bytes()).hexdigest()
            except OSError:
                continue
            if current != expected:
                continue
            rows.append({
                "fact_kind": FACT_SOURCE_CONTENT_VERSION,
                "scope": "SAME_BE4_SESSION",
                "subject_ref": ref,
                "bundle_id": "fact.source.version." + sha256(f"{session}|{ref}|{expected}".encode("utf-8")).hexdigest()[:24],
                "value": {"resource_ref": ref, "expected_sha256": expected},
                "issued_at_ms": int(version.get("issued_at_ms", 0) or 0),
                "issuer": str(version.get("issuer", "resident.body.owner.workspace.read") or "")[:160],
                "validity": "CURRENT",
                "lineage": {"workspace_ref": resource.workspace_ref, "content_digest": expected},
            })
        return tuple(rows[:64])

    @staticmethod
    def _mapping(value: Any) -> dict[str, Any]:
        if hasattr(value, "to_dict") and callable(value.to_dict):
            value = value.to_dict()
        return dict(value or {}) if isinstance(value, Mapping) else {}

    def _body_health_owner(self, plan: BrainToolCapabilityPlan) -> LocalToolCapabilityResult:
        if self._body_proprioception_supplier is not None:
            try:
                body = self._mapping(self._body_proprioception_supplier())
            except Exception as exc:
                body = {"read_only": True, "available": False, "reason": f"{type(exc).__name__}:{exc}"}
            return self._result(plan, reason="BODY_PROPRIOCEPTION_READ",
                                output_schema=plan.result_schema,
                                output={"read_only": True, "control_authority": False,
                                        "proprioception": body}, ttl_ms=1_000)
        host = self._mapping(self._host_health_supplier())
        visual = self._mapping(self._visual_health_supplier())
        context = self._mapping(self._context_health_supplier())
        device = self._mapping(self._device_health_supplier())
        tool_diag = self._tool_bus.diagnostics() if self._tool_bus is not None else {}
        device_state = str(device.get("state", "UNKNOWN") or "UNKNOWN").upper()
        device_fresh = bool(device.get("fresh", False))
        device_attention = (
            not device_fresh
            or device_state in {"ELEVATED", "HOT", "CRITICAL", "DEGRADED", "COOLDOWN", "UNKNOWN"}
        )
        output = {
            "host_state": host.get("state", ""),
            "accepting_submissions": bool(host.get("accepting_submissions", False)),
            "active_run_id": str(host.get("active_run_id", "") or ""),
            "run_thread_alive": bool(host.get("run_thread_alive", False)),
            "last_terminal_reason": str(host.get("last_terminal_reason", "") or "")[:512],
            "last_error": str(host.get("last_error", "") or "")[:512],
            "resident_observation_enabled": bool(host.get("resident_observation_enabled", False)),
            "visual_materialization_count": int(visual.get("materialization_count", 0) or 0),
            "visual_last_error": str(visual.get("last_error", "") or "")[:512],
            "context_sampler_thread_alive": bool(context.get("sampler_thread_alive", False)),
            "tool_binding_count": int(tool_diag.get("binding_count", 0) or 0),
            "tool_active_operation_count": int(tool_diag.get("operation_lifecycle", {}).get("active_operation_count", 0) or 0),
            "tool_late_result_discarded_count": int(tool_diag.get("operation_lifecycle", {}).get("late_result_discarded_count", 0) or 0),
            "tool_effect_unknown_supported": bool(tool_diag.get("effect_unknown_state_present", False)),
            "device_health_state": device_state,
            "device_health_fresh": device_fresh,
            "device_health_generation": int(device.get("health_generation", 0) or 0),
            "device_health_reason_codes": [str(value or "")[:256] for value in list(device.get("reason_codes", []) or [])[:24]],
            "device_health_attention_required": device_attention,
            "device_health": device,
            "degraded": bool(host.get("last_error") or visual.get("last_error") or device_attention),
            "read_only": True,
            "control_authority": False,
        }
        return self._result(plan, reason="V447_BODY_HEALTH_READY", output_schema=plan.result_schema, output=output, ttl_ms=10_000)

    def _application_state_owner(self, plan: BrainToolCapabilityPlan) -> LocalToolCapabilityResult:
        host = self._mapping(self._host_health_supplier())
        foreground = self._mapping(self._foreground_supplier())
        target_raw = foreground.get("target") or foreground.get("current") or {}
        target = dict(target_raw) if isinstance(target_raw, Mapping) else {}
        executable = str(target.get("process_executable", "") or "")
        application_name = (PureWindowsPath(executable).name if "\\" in executable else Path(executable).name) if executable else ""
        output = {
            "host_process_id": int(host.get("process_id", 0) or 0),
            "host_state": str(host.get("state", "") or ""),
            "active_run_id": str(host.get("active_run_id", "") or ""),
            "run_thread_alive": bool(host.get("run_thread_alive", False)),
            "foreground_hwnd": int(target.get("hwnd", 0) or 0),
            "foreground_process_id": int(target.get("process_id", 0) or 0),
            "foreground_application": application_name[:256],
            "foreground_title": str(target.get("title", "") or "")[:512],
            "foreground_generation": int(target.get("generation", 0) or 0),
            "foreground_fresh": bool(target.get("fresh", False)),
            "foreground_target_reason": str(foreground.get("target_reason", "") or "")[:256],
            "foreground_available": bool(target),
            "raw_host_location_exposed": False,
            "read_only": True,
            "control_authority": False,
        }
        return self._result(plan, reason="V447_APPLICATION_STATE_READY", output_schema=plan.result_schema, output=output, ttl_ms=5_000)

    def _startup_context_owner(self, plan: BrainToolCapabilityPlan) -> LocalToolCapabilityResult:
        startup = self._mapping(self._unresolved_startup_supplier())
        current = self._mapping(self._unresolved_current_supplier())
        startup_records = _bounded_records(startup)
        current_records = _bounded_records(current)
        wake = self._mapping(self._temporal_wake_supplier())
        wake_events = _bounded_wake_events(wake)
        output = {
            "startup_available": bool(startup.get("available", False)),
            "startup_unresolved_count": int(startup.get("unresolved_count", len(startup_records)) or 0),
            "startup_records": startup_records,
            "current_available": bool(current.get("available", False)),
            "current_unresolved_count": int(current.get("unresolved_count", len(current_records)) or 0),
            "current_records": current_records,
            "temporal_wake_available": bool(wake.get("available", False)),
            "temporal_wake_pending_event_count": int(wake.get("pending_event_count", len(wake_events)) or 0),
            "temporal_wake_events": wake_events,
            "temporal_wake_next_cursor": int(wake.get("next_cursor", 0) or 0),
            "wake_events_require_fresh_brain_reassessment": True,
            "old_request_resumed": False,
            "old_run_resumed": False,
            "runtime_state_restored": False,
            "input_ownership_restored": False,
            "framelease_restored": False,
            "mcp_session_restored": False,
            "automatic_resume": False,
            "read_only": True,
        }
        return self._result(plan, reason="V447_STARTUP_CONTEXT_READY", output_schema=plan.result_schema, output=output, ttl_ms=30_000)

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": RESIDENT_BRAIN_MINIMAL_BODY_SCHEMA,
            "contract": RESIDENT_BRAIN_MINIMAL_BODY_CONTRACT,
            "capability_count": len(self.bindings()),
            "tool_bus_attached": self._tool_bus is not None,
            "source_index_ready": self._source_index_ready,
            "source_resource_count": len(self._source_resources),
            "issued_resource_session_count": len(self._issued_resources),
            "released_session_count": int(self._released_session_count),
            "released_resource_ref_count": int(self._released_resource_ref_count),
            "catalog_search_count": self._catalog_search_count,
            "catalog_expand_count": self._catalog_expand_count,
            "workspace_search_count": self._workspace_search_count,
            "workspace_read_count": self._workspace_read_count,
            "device_health_supplier_present": self._device_health_supplier is not None,
            "device_health_read_only_projection": True,
            "read_only_package": True,
            "opaque_resource_refs": True,
            "raw_host_locations_exposed": False,
            "generic_shell_present": False,
            "generic_subprocess_present": False,
            "network_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "memory_write_authority": False,
            "background_scheduler_present": False,
            "second_runtime_present": False,
            "second_runner_present": False,
        }


def resident_brain_minimal_body_authority_facts() -> dict[str, Any]:
    return {
        "contract": RESIDENT_BRAIN_MINIMAL_BODY_CONTRACT,
        "capability_catalog_query_present": True,
        "capability_catalog_exact_expand_present": True,
        "workspace_search_present": True,
        "workspace_opaque_resource_read_present": True,
        "body_health_query_present": True,
        "application_state_query_present": True,
        "startup_unfinished_context_query_present": True,
        "read_only_package": True,
        "opaque_resource_refs": True,
        "raw_host_locations_exposed": False,
        "generic_shell_present": False,
        "generic_subprocess_present": False,
        "network_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "memory_write_authority": False,
        "background_scheduler_present": False,
        "second_runtime_present": False,
        "second_runner_present": False,
    }


__all__ = [
    "RESIDENT_BRAIN_MINIMAL_BODY_SCHEMA",
    "RESIDENT_BRAIN_MINIMAL_BODY_CONTRACT",
    "CATALOG_SEARCH_CAPABILITY_REF",
    "CATALOG_EXPAND_CAPABILITY_REF",
    "WORKSPACE_SEARCH_CAPABILITY_REF",
    "WORKSPACE_READ_CAPABILITY_REF",
    "BODY_HEALTH_CAPABILITY_REF",
    "APPLICATION_STATE_CAPABILITY_REF",
    "STARTUP_CONTEXT_CAPABILITY_REF",
    "ResidentBrainMinimalBodyError",
    "ResidentBrainMinimalBodyService",
    "resident_brain_minimal_body_authority_facts",
]
