from __future__ import annotations

"""CA1 Resident Conversational Activation.

This module activates a deliberately narrow text-chat path for Koyori after the
D1-D4 deliberation foundation has been sealed.

The path is intentionally cognition-only:

    user text + bounded recent turns + optional durable C2 session interpretations
    + PM1 Persona / SelfKnowledge / admitted UserMemory snapshots
    -> fresh D1 CognitiveState
    -> one D2 REQUEST_MODEL_REASONING operation
    -> one D4 LocalModelReasoningAdapter advisory result
    -> one KoyoriConversationResponse

The model is a reasoning resource, not the conversational authority.  CA1 owns
identity projection, bounded context, operation admission, result selection and
final response metadata. The production C2 path persists only its separate
conversation session; the legacy API remains ephemeral. Neither auto-promotes
chat into UserMemory. CA1 has no RuntimePlan,
Runner, Arbiter, Controller, input, shell or Blueprint execution authority.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import threading
import time
import uuid
from typing import Any, Callable, Mapping, Sequence

from automation_studio.conversation_self_context import (
    CONVERSATION_SELF_CONTEXT_SCHEMA, MAX_SELF_CONTEXT_CHARS, MAX_SELF_CONTEXT_AGE_MS,
    unknown_conversation_self_context,
)
from automation_studio.conversation_session import ConversationSessionRepository, ConversationSessionError, failure_code, failure_stage

from automation_studio.cognitive_state import (
    CognitiveBelief,
    CognitiveBudgetSnapshot,
    create_cognitive_state,
)
from automation_studio.deliberation_operation_scheduler import (
    DeliberationBudget,
    DeliberationScheduler,
    create_deliberation_operation,
)
from automation_studio.goal_model_provider_host import BoundedGoalModelProviderHost
from automation_studio.identity_memory_repository import default_identity_memory_root
from automation_studio.persona_profile import DEFAULT_PERSONA_ID, PersonaProfileStore
from automation_studio.reasoning_resource_adapters import LocalModelReasoningAdapter
from automation_studio.typed_advisor_escalation import ConversationIntentCandidate
from automation_studio.self_knowledge import DEFAULT_SELF_ID, SelfKnowledgeStore
from automation_studio.user_memory import DEFAULT_USER_SCOPE_ID, UserMemoryStore


CA1_CONVERSATION_SCHEMA = "koyori_conversation_response_v0_1"
CA1_CONVERSATION_CONTRACT = (
    "resident_text_chat_reads_pm1_identity_memory_to_fresh_d1_state_uses_one_d2_admitted_"
    "d4_local_model_reasoning_resource_returns_one_bounded_koyori_response_process_local_"
    "history_no_automatic_memory_write_no_execution_authority_v0_1"
)
C2_CONVERSATION_CONTRACT = "resident_single_reply_with_bounded_durable_cited_session_no_long_term_memory_or_execution_v0_1"
CA1_HEALTH_SCHEMA = "koyori_conversation_activation_health_v0_1"
CA1_MODEL_REGISTRY_ENV = "AUTOMATION_STUDIO_CA1_MODEL_REGISTRY"
CA1_DEFAULT_MODEL_REGISTRY = "config/phase11c_live_local_qwen_goal_model_provider_registry.json"

CA1_PRESENT = True
CA1_EXECUTION_AUTHORITY = False
CA1_RUNTIME_PLAN_AUTHORITY = False
CA1_RUNNER_AUTHORITY = False
CA1_INPUT_AUTHORITY = False
CA1_SHELL_AUTHORITY = False
CA1_ARBITER_SUBMISSION_AUTHORITY = False
CA1_MEMORY_WRITE_FROM_CONVERSATION = False
CA1_CONVERSATION_HISTORY_DURABLE = False
CA1_BACKGROUND_THREAD_PRESENT = False

MAX_USER_TEXT_CHARS = 4_000
MAX_HISTORY_TURNS = 8
MAX_HISTORY_ITEM_CHARS = MAX_USER_TEXT_CHARS
OBSERVATION_REQUEST_TTL_MS = 120_000
MAX_PERSONA_TRAITS = 12
MAX_SELF_FACTS = 16
MAX_USER_FACTS = 16
MAX_FACT_VALUE_CHARS = 1_200
MAX_OPERATION_EVIDENCE_REFS = 32
DEFAULT_TIMEOUT_MS = 30_000


class KoyoriConversationActivationError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _bounded_text(value: Any, *, code: str, limit: int, allow_empty: bool = False) -> str:
    text = _stable_text(value)
    if not text and allow_empty:
        return ""
    if not text or len(text) > limit or any(ord(ch) < 9 for ch in text):
        raise KoyoriConversationActivationError(code)
    return text


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_prefixed(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _ref(prefix: str, value: Any) -> str:
    return f"{prefix}." + sha256(_canonical_json(value).encode("utf-8")).hexdigest()[:24]


def _json_value_text(value: Any) -> str:
    text = _canonical_json(value)
    if len(text) <= MAX_FACT_VALUE_CHARS:
        return text
    return _canonical_json(
        {
            "omitted_due_to_bound": True,
            "sha256": _sha256_prefixed(value),
            "original_char_count": len(text),
        }
    )


def _sanitize_history(value: Sequence[Mapping[str, Any]] | None) -> tuple[dict[str, str], ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise KoyoriConversationActivationError("CA1_HISTORY_ARRAY_REQUIRED")
    result: list[dict[str, str]] = []
    for raw in list(value)[-MAX_HISTORY_TURNS:]:
        if not isinstance(raw, Mapping):
            raise KoyoriConversationActivationError("CA1_HISTORY_ITEM_OBJECT_REQUIRED")
        extra = set(raw) - {"role", "content"}
        if extra:
            raise KoyoriConversationActivationError("CA1_HISTORY_ITEM_ADDITIONAL_FIELD")
        role = _stable_text(raw.get("role"))
        if role not in {"user", "assistant"}:
            raise KoyoriConversationActivationError("CA1_HISTORY_ROLE_INVALID")
        content = _bounded_text(
            raw.get("content"), code="CA1_HISTORY_CONTENT_INVALID", limit=MAX_HISTORY_ITEM_CHARS
        )
        result.append({"role": role, "content": content})
    return tuple(result)


def _legacy_persona_seed() -> dict[str, Any]:
    return {
        "display_name": "コヨリ",
        "summary": (
            "Automation Studio resident assistant. Koyori answers from explicit evidence and bounded "
            "authorities, states uncertainty when needed, and does not claim actions that did not occur."
        ),
        "traits": ["warm", "curious", "careful", "evidence_grounded"],
        "interaction_style": {
            "tone": "warm",
            "directness": "clear",
            "uncertainty": "explicit",
            "language_matching": True,
        },
        "values": ["truthfulness", "user_control", "bounded_authority"],
    }


def _default_persona_seed() -> dict[str, Any]:
    return {
        "display_name": "コヨリ",
        "summary": "コヨリ是陪你聊天、一起思考的数字伙伴。她对你的想法和日常抱有好奇，亲切、坦率，也有自己的幽默感。",
        "traits": ["warm", "curious", "thoughtful", "playful"],
        "interaction_style": {"tone": "warm", "directness": "clear", "language_matching": True},
        "values": ["truthfulness", "user_control", "companionship"],
    }


def _migrate_builtin_identity(persona_store: PersonaProfileStore, self_store: SelfKnowledgeStore, now_ms: int) -> None:
    """Append revisions only for exact untouched CA1 v0_1 product seeds.

    A user/admin revision, revoked record or even a single customized field is
    never migrated. CAS conflicts fail the turn rather than overwrite a writer.
    """
    persona = persona_store.get(DEFAULT_PERSONA_ID)
    legacy = _legacy_persona_seed()
    if (persona and persona.get("status") == "active" and persona.get("revision") == 1
            and persona.get("provenance", {}).get("source_kind") == "builtin"
            and persona.get("provenance", {}).get("source_id") == "ca1.product_seed.v0_1"
            and all(persona.get(key) == value for key, value in legacy.items())):
        persona_store.put_profile(
            persona_id=DEFAULT_PERSONA_ID, **_default_persona_seed(),
            provenance={"source_kind": "builtin", "source_id": "ca1.product_seed.v0_2", "evidence_refs": []},
            expected_repository_revision=persona_store.snapshot().repository_revision,
            expected_profile_revision=1, privacy_class=persona["privacy_class"],
            retention_policy=persona["retention_policy"], now_ms=now_ms,
        )
    snap = self_store.snapshot(self_id=DEFAULT_SELF_ID)
    for fact in snap.facts:
        if (fact["fact_id"] == "identity.role" and fact["revision"] == 1
                and fact["category"] == "identity" and fact["predicate"] == "role"
                and fact["value"] == "Automation Studio resident assistant"
                and fact["provenance"]["source_kind"] == "product_seed"
                and fact["provenance"]["source_id"] == "ca1.product_seed.v0_1"):
            self_store.put_fact(
                self_id=DEFAULT_SELF_ID, fact_id=fact["fact_id"], category="identity", predicate="role",
                value="陪伴用户交流与思考的数字伙伴",
                provenance={"source_kind": "product_seed", "source_id": "ca1.product_seed.v0_2", "evidence_refs": []},
                expected_repository_revision=snap.repository_revision, expected_fact_revision=1,
                core_identity=bool(fact["core_identity"]), privacy_class=fact["privacy_class"],
                retention_policy=fact["retention_policy"], now_ms=now_ms,
            )


def _bootstrap_product_identity(
    *,
    persona_store: PersonaProfileStore,
    self_store: SelfKnowledgeStore,
    now_ms: int,
) -> None:
    """Seed only product-owned identity facts. Never seed UserMemory."""

    _migrate_builtin_identity(persona_store, self_store, now_ms)
    persona = persona_store.get(DEFAULT_PERSONA_ID)
    if persona is None:
        snapshot = persona_store.snapshot()
        seed = _default_persona_seed()
        try:
            persona_store.put_profile(
                persona_id=DEFAULT_PERSONA_ID,
                display_name=seed["display_name"],
                summary=seed["summary"],
                traits=seed["traits"],
                interaction_style=seed["interaction_style"],
                values=seed["values"],
                provenance={
                    "source_kind": "builtin",
                    "source_id": "ca1.product_seed.v0_2",
                    "evidence_refs": [],
                    "note": "CA1 initial product-owned persona seed",
                },
                expected_repository_revision=snapshot.repository_revision,
                expected_profile_revision=0,
                now_ms=now_ms,
            )
        except Exception:
            # Fail-soft only for a concurrent first-writer race. The normal read
            # below remains authoritative and will fail later if the store is bad.
            if persona_store.get(DEFAULT_PERSONA_ID) is None:
                raise

    self_snapshot = self_store.snapshot(self_id=DEFAULT_SELF_ID)
    existing = {str(item["fact_id"]) for item in self_snapshot.facts}
    seeds = (
        ("identity.self_id", "identity", "self_id", DEFAULT_SELF_ID),
        ("identity.display_name", "identity", "display_name", "コヨリ"),
        ("identity.role", "identity", "role", "陪伴用户交流与思考的数字伙伴"),
    )
    for fact_id, category, predicate, value in seeds:
        if fact_id in existing or self_store.history(self_id=DEFAULT_SELF_ID, fact_id=fact_id):
            continue
        snap = self_store.snapshot(self_id=DEFAULT_SELF_ID)
        try:
            self_store.put_fact(
                self_id=DEFAULT_SELF_ID,
                fact_id=fact_id,
                category=category,
                predicate=predicate,
                value=value,
                provenance={
                    "source_kind": "product_seed",
                    "source_id": "ca1.product_seed.v0_2",
                    "evidence_refs": [],
                    "note": "CA1 initial product-owned self identity seed",
                },
                expected_repository_revision=snap.repository_revision,
                expected_fact_revision=0,
                core_identity=True,
                now_ms=now_ms,
            )
        except Exception:
            history = self_store.history(self_id=DEFAULT_SELF_ID, fact_id=fact_id)
            if not history:
                raise


def _load_local_model_registry(project_root: Path) -> tuple[BoundedGoalModelProviderHost, str, str, str]:
    raw = _stable_text(os.environ.get(CA1_MODEL_REGISTRY_ENV))
    registry_path = (
        Path(raw).expanduser().resolve(strict=False)
        if raw
        else (project_root / CA1_DEFAULT_MODEL_REGISTRY).resolve(strict=False)
    )
    if not registry_path.exists():
        raise KoyoriConversationActivationError("CA1_MODEL_REGISTRY_NOT_FOUND")
    try:
        payload = json.loads(registry_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise KoyoriConversationActivationError(f"CA1_MODEL_REGISTRY_INVALID:{type(exc).__name__}") from exc
    providers = payload.get("providers", []) if isinstance(payload, Mapping) else []
    if not isinstance(providers, list) or len(providers) != 1 or not isinstance(providers[0], Mapping):
        raise KoyoriConversationActivationError("CA1_MODEL_REGISTRY_REQUIRES_EXACTLY_ONE_PROVIDER")
    spec = dict(providers[0])
    provider_id = _bounded_text(spec.get("provider_id"), code="CA1_MODEL_PROVIDER_ID_INVALID", limit=512)
    model_id = _bounded_text(spec.get("model_id"), code="CA1_MODEL_ID_INVALID", limit=512)
    argv = [str(item) for item in list(spec.get("worker_argv", []) or [])]
    settings = dict(spec.get("settings", {}) or {}) if isinstance(spec.get("settings", {}), Mapping) else {}
    if not any("ollama_goal_model_worker.py" in item.replace("\\", "/") for item in argv):
        raise KoyoriConversationActivationError("CA1_NONLOCAL_MODEL_WORKER_FORBIDDEN")
    from automation_studio.integrations.ollama_model_catalog import normalize_local_ollama_base_url
    try:
        normalize_local_ollama_base_url(settings.get("api_base_url"))
    except ValueError as exc:
        raise KoyoriConversationActivationError("CA1_NONLOCAL_MODEL_ENDPOINT_FORBIDDEN") from exc
    host = BoundedGoalModelProviderHost.from_registry_file(registry_path, project_root=project_root)
    return host, provider_id, model_id, str(registry_path)


@dataclass(frozen=True, slots=True)
class KoyoriConversationResponse:
    ok: bool
    answer: str
    request_id: str
    goal_ref: str
    cognitive_state_id: str
    provider_id: str
    model_id: str
    model_result_ref: str
    confidence: float
    requires_clarification: bool
    persona_id: str
    persona_revision: int
    self_id: str
    self_fact_count: int
    user_scope_id: str
    admitted_user_fact_count: int
    recent_history_turn_count: int
    elapsed_ms: int
    current_user_sha256: str = ""
    self_context_ref: str = ""
    execution_evidence_included: bool = False
    conversation_intent: ConversationIntentCandidate | None = None
    observation_preview_admitted: bool = False
    reason: str = "CA1_OK"
    detail: str = ""
    diagnostics: Mapping[str, Any] | None = None
    session: Mapping[str, Any] | None = None
    schema: str = CA1_CONVERSATION_SCHEMA
    contract: str = CA1_CONVERSATION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "reason": self.reason,
            "detail": self.detail,
            "answer": self.answer,
            "reply_available": bool(self.answer),
            "failure_stage": failure_stage(self.detail or self.reason) if not self.ok else "NONE",
            "session_update_saved": bool(self.ok and self.session is not None and not self.session.get("semantic_proposal")),
            "semantic_confirmation_pending": bool(self.session and self.session.get("semantic_proposal")),
            "semantic_update_applied": bool(self.ok and self.session and
                (self.session.get("semantic_state", {}).get("last_receipt") or {}).get("status") == "APPLIED"),
            "request_id": self.request_id,
            "current_user_sha256": self.current_user_sha256,
            "goal_ref": self.goal_ref,
            "cognitive_state_id": self.cognitive_state_id,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "model_result_ref": self.model_result_ref,
            "confidence": float(self.confidence),
            "requires_clarification": bool(self.requires_clarification),
            "persona_id": self.persona_id,
            "persona_revision": int(self.persona_revision),
            "self_id": self.self_id,
            "self_fact_count": int(self.self_fact_count),
            "user_scope_id": self.user_scope_id,
            "admitted_user_fact_count": int(self.admitted_user_fact_count),
            "recent_history_turn_count": int(self.recent_history_turn_count),
            "elapsed_ms": int(self.elapsed_ms),
            "conversation_intent": self.conversation_intent.to_dict() if self.conversation_intent else None,
            "observation_preview_admitted": bool(self.observation_preview_admitted),
            "semantic_candidate_untrusted": True,
            "reply_scope": "conversation_only_pre_execution",
            "execution_evidence_included": bool(self.execution_evidence_included),
            "self_context_ref": self.self_context_ref,
            "human_confirmation_required": True,
            "conversation_history_durable": self.session is not None,
            **({"session": deepcopy(dict(self.session))} if self.session is not None else {}),
            "conversation_auto_promotes_to_user_memory": False,
            "user_memory_write_authority": False,
            "persona_write_authority_from_chat": False,
            "self_knowledge_write_authority_from_chat": False,
            "model_is_reasoning_resource_only": True,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "arbiter_submission": False,
            "input_authority": False,
            "shell_authority": False,
            "background_thread_present": False,
            **({"diagnostics": deepcopy(dict(self.diagnostics))} if self.diagnostics is not None else {}),
        }


def _conversation_body_intent(result: Mapping[str, Any], *, observation_preview: bool = False) -> ConversationIntentCandidate | None:
    """Read a validated CA1 interpretation for retrieval only, never authorization.

    Invalid/legacy replies fail closed. Free reply text is never parsed as intent.
    """
    if (
        result.get("schema") != CA1_CONVERSATION_SCHEMA
        or (result.get("ok") is not True and not
            (observation_preview and result.get("observation_preview_admitted") is True))
        or result.get("requires_clarification") is not False
        or result.get("execution_authority") is not False
        or result.get("input_authority") is not False
        or result.get("human_confirmation_required") is not True
        or result.get("semantic_candidate_untrusted") is not True
        or not result.get("model_result_ref")
    ):
        return None
    try:
        candidate = ConversationIntentCandidate.from_dict(result.get("conversation_intent"))
    except ValueError:
        return None
    return candidate


def conversation_skill_search_text(result: Mapping[str, Any]) -> str:
    candidate = _conversation_body_intent(result)
    return candidate.action_request if (candidate and candidate.permits_skill_search
        and result.get("semantic_confirmation_pending") is not True) else ""


def conversation_observation_requested(result: Mapping[str, Any]) -> bool:
    candidate = _conversation_body_intent(result, observation_preview=True)
    return bool(candidate and candidate.permits_observation)


class KoyoriConversationActivationService:
    """One-process CA1 service. Requests are synchronous and never queued."""

    execution_authority = False
    runtime_plan_authority = False
    runner_authority = False
    input_authority = False
    shell_authority = False
    arbiter_submission_authority = False
    memory_write_from_conversation = False
    conversation_history_durable = False
    background_thread_present = False

    def __init__(
        self,
        *,
        model_host: Any,
        provider_id: str,
        model_id: str,
        persona_store: PersonaProfileStore,
        self_store: SelfKnowledgeStore,
        user_store: UserMemoryStore,
        locale: str = "zh-CN",
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        registry_path: str = "",
        now_ms: Any | None = None,
        monotonic_ms: Any | None = None,
        self_state_supplier: Callable[[], Mapping[str, Any]] | None = None,
        session_repository: ConversationSessionRepository | None = None,
    ) -> None:
        if not hasattr(model_host, "resolve"):
            raise KoyoriConversationActivationError("CA1_MODEL_HOST_REQUIRED")
        self._host = model_host
        self._provider_id = _bounded_text(provider_id, code="CA1_MODEL_PROVIDER_ID_INVALID", limit=512)
        self._model_id = _bounded_text(model_id, code="CA1_MODEL_ID_INVALID", limit=512)
        self._base_resource = (self._provider_id, self._model_id)
        self._persona = persona_store
        self._self = self_store
        self._user = user_store
        self._locale = _bounded_text(locale, code="CA1_LOCALE_INVALID", limit=64)
        self._timeout_ms = int(timeout_ms)
        if self._timeout_ms < 1_000 or self._timeout_ms > 120_000:
            raise KoyoriConversationActivationError("CA1_TIMEOUT_INVALID")
        self._registry_path = str(registry_path or "")
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._monotonic_ms = monotonic_ms or (lambda: int(time.monotonic() * 1000))
        self._lock = threading.RLock()
        self._active = False
        self._selecting = False
        self._releasing_model = ""
        self._selection_verified = False
        self._selection_revision = 0
        self._cancel_epoch = 0
        self._active_cognitive_state_id = ""
        self._last: dict[str, Any] = {}
        self._body_handoff: dict[str, Any] | None = None
        self._self_state_supplier = self_state_supplier
        self._sessions = session_repository
        self.conversation_history_durable = session_repository is not None
        self._session_owner_id = "ca1.owner." + uuid.uuid4().hex

    @classmethod
    def create_default(
        cls,
        *,
        project_root: str | Path,
        identity_root: str | Path | None = None,
        locale: str = "zh-CN",
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        self_state_supplier: Callable[[], Mapping[str, Any]] | None = None,
        conversation_root: str | Path | None = None,
    ) -> "KoyoriConversationActivationService":
        root = Path(identity_root).expanduser().resolve(strict=False) if identity_root is not None else default_identity_memory_root()
        persona = PersonaProfileStore(root)
        self_store = SelfKnowledgeStore(root)
        user = UserMemoryStore(root)
        project = Path(project_root).expanduser().resolve(strict=False)
        host, provider_id, model_id, registry_path = _load_local_model_registry(project)
        return cls(
            model_host=host,
            provider_id=provider_id,
            model_id=model_id,
            persona_store=persona,
            self_store=self_store,
            user_store=user,
            locale=locale,
            timeout_ms=timeout_ms,
            registry_path=registry_path,
            self_state_supplier=self_state_supplier,
            session_repository=ConversationSessionRepository(conversation_root),
        )

    def session_open(self, *, user_scope_id: str = DEFAULT_USER_SCOPE_ID) -> dict[str, Any]:
        if self._sessions is None:
            return {"supported": False, "available": True, "durable": False}
        with self._lock:
            try:
                state = self._sessions.open(user_scope_id, owner_id=self._session_owner_id, recover_pending=not self._active)
                return self._sessions.describe(state)
            except (ValueError, OSError):
                return {"supported": True, "available": False, "durable": True,
                    "reason": "C2_SESSION_STORAGE_UNAVAILABLE", "clear_token": self._sessions.clear_token(user_scope_id),
                    "execution_authority": False}

    def session_history(self, *, session_id: str, before_sequence: int | None = None,
                        user_scope_id: str = DEFAULT_USER_SCOPE_ID) -> dict[str, Any]:
        if self._sessions is None:
            raise ConversationSessionError("C2_SESSION_UNSUPPORTED")
        state = self._sessions.load(user_scope_id)
        if state["session_id"] != session_id:
            raise ConversationSessionError("C2_SESSION_REVISION_CONFLICT")
        return self._sessions.history_page(state, before_sequence=before_sequence)

    def session_decide(self, *, session_id: str, expected_revision: int, request_id: str,
                       proposal_ref: str, confirmed: bool, user_scope_id: str = DEFAULT_USER_SCOPE_ID) -> dict[str, Any]:
        if self._sessions is None:
            raise ConversationSessionError("C2_SESSION_UNSUPPORTED")
        with self._lock:
            if self._active or self._selecting or self._releasing_model:
                raise ConversationSessionError("C2_SESSION_BUSY")
            state = self._sessions.resolve_proposal(user_scope_id,session_id,expected_revision,request_id,proposal_ref,confirmed=confirmed)
            return self._sessions.describe(state)

    def session_reset(self, *, session_id: str, expected_revision: int, confirmed: bool,
                      user_scope_id: str = DEFAULT_USER_SCOPE_ID, clear_token: str = "") -> dict[str, Any]:
        if confirmed is not True or self._sessions is None:
            raise ConversationSessionError("C2_EXPLICIT_RESET_REQUIRED")
        with self._lock:
            if self._active or self._selecting:
                raise ConversationSessionError("C2_SESSION_BUSY")
            state = (self._sessions.clear_unreadable(user_scope_id, clear_token) if clear_token else
                     self._sessions.reset(user_scope_id, session_id, expected_revision))
            self._cancel_epoch += 1
            return self._sessions.describe(state)

    def _resident_self_context(self) -> dict[str, Any]:
        now = int(self._now_ms())
        self._self_context_read_status = "NO_SUPPLIER" if self._self_state_supplier is None else "REJECTED_SNAPSHOT"
        try:
            raw = self._self_state_supplier() if self._self_state_supplier is not None else None
            data = dict(raw) if isinstance(raw, Mapping) else {}
            now = int(self._now_ms())
            timestamp = data.get("observed_at_ms")
            if (data.get("schema") == CONVERSATION_SELF_CONTEXT_SCHEMA
                    and data.get("read_only") is True and data.get("execution_authority") is False
                    and data.get("memory_write_authority") is False
                    and type(timestamp) is int and 0 <= now - timestamp <= MAX_SELF_CONTEXT_AGE_MS
                    and all(isinstance(data.get(key), Mapping) for key in ("capability", "authority", "state"))
                    and data["authority"].get("conversation_execution_authority") is False
                    and data["authority"].get("action_requires_human_confirmation") is True
                    and isinstance(data["state"].get("recent_result"), Mapping)
                    and len(_canonical_json(data)) <= MAX_SELF_CONTEXT_CHARS):
                self._self_context_read_status = "ACCEPTED"
                return deepcopy(data)
        except Exception:
            self._self_context_read_status = "SUPPLIER_ERROR"
        return unknown_conversation_self_context(now_ms=now)

    def with_session_proposal_guard(self, guard: Any, callback: Callable[[], Any], *, expected_intent: str | None = None) -> Any:
        """Reject stale chat proposals at existing OC6 admission; never grant input."""
        if not isinstance(guard, Mapping) or set(guard) != {"session_id", "revision", "request_id", "user_scope_id"} or self._sessions is None:
            raise ConversationSessionError("C2_SESSION_PROPOSAL_GUARD_INVALID")
        with self._lock:
            if self._active or self._selecting or self._releasing_model:
                raise ConversationSessionError("C2_SESSION_PROPOSAL_SUPERSEDED")
            state = self._sessions.load(guard["user_scope_id"])
            self._sessions._check(state, guard["session_id"], guard["revision"])
            if expected_intent is not None and (not self._body_handoff
                    or self._body_handoff.get("intent") != expected_intent
                    or self._body_handoff.get("request_id") != guard["request_id"]
                    or self._body_handoff.get("revision") != guard["revision"]):
                raise ConversationSessionError("C2_BODY_INTENT_NOT_ADMITTED")
            latest = state["events"][-1] if state["events"] else {}
            fresh = bool(self._body_handoff and self._body_handoff.get("request_id") == guard["request_id"]
                         and self._body_handoff.get("revision") == guard["revision"])
            # A strictly validated observation can survive a rejected C2 candidate.
            # Only this process's current, CAS-bound admission permits that failed
            # turn; neither a client flag nor a failure code can create admission.
            rejected_semantics = bool(fresh and expected_intent == "OBSERVATION_REQUEST"
                and self._body_handoff.get("semantic_rejected") is True
                and latest.get("status") == "FAILED"
                and latest.get("semantic_receipt", {}).get("status") == "REJECTED")
            if (latest.get("request_id") != guard["request_id"]
                    or (latest.get("status") != "SUCCEEDED" and not rejected_semantics)
                    or self._sessions.blocks_action(state, fresh_request=fresh,
                        allow_pending_observation=fresh and expected_intent == "OBSERVATION_REQUEST")):
                raise ConversationSessionError("C2_SESSION_PROPOSAL_SUPERSEDED_OR_BLOCKED")
            # Serialize this short, already-confirmed admission with CA1 commits.
            # The existing owner/Runner, not this lock, owns the subsequent run.
            return callback()

    def request_user_observation(self, *, session_id: str, revision: int,
                                 user_scope_id: str = DEFAULT_USER_SCOPE_ID, diagnose_visual_input: bool = False) -> dict[str, Any]:
        """Issue a process-local UI request, without a model result or C2 write."""
        if type(diagnose_visual_input) is not bool:
            raise ConversationSessionError("C3_VISUAL_DIAGNOSTIC_DECISION_INVALID")
        with self._lock:
            if self._sessions is None:
                raise ConversationSessionError("C2_SESSION_UNSUPPORTED")
            if self._active or self._selecting or self._releasing_model:
                raise ConversationSessionError("C2_SESSION_BUSY")
            state = self._sessions.load(user_scope_id)
            self._sessions._check(state, session_id, revision)
            if (state["events"] and state["events"][-1]["status"] == "PENDING"):
                raise ConversationSessionError("C2_SESSION_BUSY")
            if self._sessions.blocks_action(state, fresh_request=True, allow_pending_observation=True):
                raise ConversationSessionError("C3_OBSERVATION_BLOCKED_BY_SESSION")
            now = int(self._now_ms())
            guard = {"source": "EXPLICIT_USER", "request_id": "ca1.observe.user." + uuid.uuid4().hex,
                "owner_id": self._session_owner_id, "session_id": session_id, "revision": revision,
                "user_scope_id": user_scope_id, "created_at_ms": now, "expires_at_ms": now + OBSERVATION_REQUEST_TTL_MS}
            if diagnose_visual_input:
                guard["diagnose_visual_input"] = True
            self._body_handoff = {"source": "EXPLICIT_USER", "guard": deepcopy(guard),
                "request_id": guard["request_id"], "revision": revision, "created_at_ms": now,
                "user_text": "请只读描述本次已授权的绑定窗口新鲜画面；不执行任何输入。"}
            return guard

    def with_observation_handoff(self, guard: Any, *, confirmed: bool, callback: Callable[..., Any],
                                 cancelled: bool = False, window_lease: Any = None) -> Any:
        """Shared model/UI ingress: one preview, explicit consent, no input authority."""
        if type(confirmed) is not bool or type(cancelled) is not bool or (confirmed and cancelled):
            raise ConversationSessionError("C2_EXPLICIT_OBSERVATION_DECISION_REQUIRED")
        if not isinstance(guard, Mapping):
            raise ConversationSessionError("C2_SESSION_PROPOSAL_GUARD_INVALID")
        user_source = guard.get("source") == "EXPLICIT_USER"
        def guarded(callback):
            if not user_source:
                return self.with_session_proposal_guard(guard, callback, expected_intent="OBSERVATION_REQUEST")
            with self._lock:
                candidate = self._body_handoff
                if (not candidate or candidate.get("source") != "EXPLICIT_USER"
                        or candidate.get("guard") != dict(guard)):
                    raise ConversationSessionError("C3_USER_OBSERVATION_REQUEST_STALE")
                if self._active or self._selecting or self._releasing_model:
                    raise ConversationSessionError("C2_SESSION_BUSY")
                state = self._sessions.load(guard["user_scope_id"])
                self._sessions._check(state, guard["session_id"], guard["revision"])
                if (state["events"] and state["events"][-1]["status"] == "PENDING"
                        or self._sessions.blocks_action(state, fresh_request=True, allow_pending_observation=True)):
                    raise ConversationSessionError("C3_OBSERVATION_BLOCKED_BY_SESSION")
                return callback()
        def claim():
            candidate = self._body_handoff
            if (not candidate or candidate.get("request_id") != guard.get("request_id")
                    or (not user_source and candidate.get("intent") != "OBSERVATION_REQUEST")):
                raise ConversationSessionError("C2_OBSERVATION_REQUEST_STALE")
            age = int(self._now_ms()) - candidate["created_at_ms"]
            if age < 0 or age > OBSERVATION_REQUEST_TTL_MS:
                self._body_handoff = None
                raise ConversationSessionError("C3_OBSERVATION_REQUEST_EXPIRED")
            state = self._sessions.load(guard["user_scope_id"])
            args = dict(user_text=candidate["user_text"] if user_source else state["events"][-1]["user_text"],
                        provider_id=self._provider_id, model_id=self._model_id)
            args["local_resource_endpoint"] = self._host.local_ollama_endpoint(self._provider_id)
            if user_source and candidate["guard"].get("diagnose_visual_input") is True:
                args["diagnose_visual_input"] = True
            if cancelled:
                self._body_handoff = None
            if confirmed:
                if (not isinstance(window_lease, Mapping) or candidate.get("preview_lease_sha256") !=
                        sha256(_canonical_json(dict(window_lease)).encode()).hexdigest()):
                    raise ConversationSessionError("C3_OBSERVATION_PREVIEW_LEASE_MISMATCH")
                if candidate.get("capture_policy"):
                    args["expected_capture_policy"] = deepcopy(candidate["capture_policy"])
                self._active = True
                self._body_handoff = None
                epoch = self._cancel_epoch
                def admission_check():
                    with self._lock:
                        if epoch != self._cancel_epoch:
                            raise ConversationSessionError("C2_OBSERVATION_CANCELLED")
                        current = self._sessions.load(guard["user_scope_id"])
                        self._sessions._check(current,guard["session_id"],guard["revision"])
                        if self._sessions.blocks_action(current, fresh_request=True, allow_pending_observation=True):
                            raise ConversationSessionError("C3_OBSERVATION_BLOCKED_BY_SESSION")
                args["admission_check"] = admission_check
            return args
        args = guarded(claim)
        try:
            if confirmed:
                self._host.require_local_model_slot(args["provider_id"], args["model_id"])
            result = callback(**args)
            if confirmed:
                args["admission_check"]()
            elif not cancelled:
                def bind_preview():
                    candidate = self._body_handoff
                    if not isinstance(result, Mapping) or result.get("ready") is not True or not isinstance(result.get("window_lease"), Mapping):
                        raise ConversationSessionError("C3_OBSERVATION_PREVIEW_INVALID")
                    # Recheck source/CAS after target resolution, then bind consent
                    # to this exact Owner-produced lease, for both ingress sources.
                    claim()
                    candidate["preview_lease_sha256"] = sha256(_canonical_json(dict(result["window_lease"])).encode()).hexdigest()
                    candidate["capture_policy"] = deepcopy(result.get("capture_policy", {}))
                guarded(bind_preview)
            return result
        except Exception:
            if not confirmed:
                with self._lock:
                    if self._body_handoff and self._body_handoff.get("request_id") == guard.get("request_id"):
                        self._body_handoff = None
            raise
        finally:
            if confirmed:
                with self._lock:
                    self._active = False

    def create_reasoning_adapter(self, *, timeout_ms: int | None = None) -> LocalModelReasoningAdapter:
        """Return a bounded D4 adapter pinned to the registry's original resource.

        The returned adapter remains advisory-only and owns no CognitiveState mutation or
        execution authority.  Product cognition may use it only behind D2 admission.
        """

        timeout = self._timeout_ms if timeout_ms is None else int(timeout_ms)
        return LocalModelReasoningAdapter(
            host=self._host,
            provider_id=self._base_resource[0],
            model_id=self._base_resource[1],
            locale=self._locale,
            timeout_ms=timeout,
        )

    def reasoning_resource_identity(self) -> dict[str, Any]:
        """Read-only identity of CA1's host-owned reasoning resource."""
        with self._lock:
            return self._reasoning_resource_identity_locked()

    def _reasoning_resource_identity_locked(self) -> dict[str, Any]:

        reader = getattr(self._host, "resource_identity", None)
        if callable(reader):
            try:
                raw = reader(self._provider_id, self._model_id)
            except Exception:
                raw = {}
        else:
            raw = {}
        identity = dict(raw) if isinstance(raw, Mapping) else {}
        identity.update(
            {
                "provider_id": self._provider_id,
                "model_id": self._model_id,
                "registry_path": self._registry_path or str(identity.get("registry_path", "") or ""),
                "selection_owner": "ca1_process_local_user_selection",
                "shared_reasoning_resource_for_teaching": (self._provider_id, self._model_id) == self._base_resource,
                "teaching_adapter_remains_pinned": True,
                "consultation_preference_applies": False,
                "conversation_model_selector_applies": True,
                "future_shared_resident_reasoning_profile_recommended": True,
                "per_subsystem_model_hardcoding_recommended": False,
                "process_local": True,
                "durable": False,
                "execution_authority": False,
            }
        )
        return identity

    def model_catalog(self) -> dict[str, Any]:
        reader = getattr(self._host, "local_model_catalog", None)
        if not callable(reader):
            raise KoyoriConversationActivationError("CA1_MODEL_SELECTION_UNAVAILABLE")
        return {"schema": "ca1_model_catalog_v0_1", "models": reader(self._provider_id), "current": self.reasoning_resource_identity(),
                "process_local": True, "durable": False, "model_invocation_performed": False,
                "teaching_selection_affected": False, "consultation_selection_affected": False}

    def resident_models(self) -> dict[str, Any]:
        reader = getattr(self._host, "local_resident_models", None)
        if not callable(reader):
            raise KoyoriConversationActivationError("OLLAMA_RESIDENCY_MANAGEMENT_UNAVAILABLE")
        with self._lock:
            provider, selected = self._provider_id, self._model_id
            busy = self._active or self._selecting or bool(self._releasing_model)
        result = reader(provider)
        return {**result, "schema":"ca1_model_residency_v0_1", "provider_id":provider,
                "selected_model_id":selected, "known_conversation_busy":bool(busy),
                "selected_resident":selected in {m["model_id"] for m in result["models"]},
                "selection_changed":False, "history_preserved":True}

    def release_resident_model(self, *, model_id: str, confirmed: bool,
                               preflight: Callable[[], Any] | None = None) -> dict[str, Any]:
        if confirmed is not True:
            raise KoyoriConversationActivationError("OLLAMA_RELEASE_CONFIRMATION_REQUIRED")
        with self._lock:
            if self._active or self._selecting or self._releasing_model:
                raise KoyoriConversationActivationError("OLLAMA_RELEASE_KOYORI_CONVERSATION_BUSY")
            self._releasing_model = model_id
            provider, selected = self._provider_id, self._model_id
        try:
            result = self._host.release_local_resident_model(provider, model_id, confirmed=confirmed, preflight=preflight)
            return {**result, "provider_id":provider, "selected_model_id":selected,
                    "selection_changed":False, "history_preserved":True,
                    "teaching_selection_affected":False, "consultation_selection_affected":False}
        finally:
            with self._lock:
                self._releasing_model = ""

    def select_model(self, *, provider_id: str, model_id: str, confirmed: bool) -> dict[str, Any]:
        """Validate + probe before atomic publication; no queuing or history writes."""
        if confirmed is not True:
            raise KoyoriConversationActivationError("CA1_MODEL_SELECTION_CONFIRMATION_REQUIRED")
        with self._lock:
            if self._active or self._selecting or self._releasing_model:
                raise KoyoriConversationActivationError("CA1_CONVERSATION_BUSY")
            if provider_id != self._provider_id:
                raise KoyoriConversationActivationError("CA1_MODEL_PROVIDER_UNREGISTERED")
            self._selecting = True
            self._body_handoff = None
            epoch = self._cancel_epoch
        try:
            self._host.admit_local_model(provider_id, model_id)
            state = create_cognitive_state(
                goal_ref="ca1.model_selection", root_request_id="ca1.selection." + uuid.uuid4().hex,
                budget=CognitiveBudgetSnapshot(model_calls_remaining=1), now_ms=max(1, int(self._now_ms())),
            )
            scheduler = DeliberationScheduler(initial_state=state, budget=DeliberationBudget(
                max_cycles=1, wall_clock_ms=self._timeout_ms + 5_000, max_model_calls=1))
            op = create_deliberation_operation(operation_kind="REQUEST_MODEL_REASONING", state=state,
                                               subject_ref="conversation.model_selection")
            admission = scheduler.begin_operation(op, state=state)
            if not admission.admitted:
                raise KoyoriConversationActivationError("CA1_MODEL_SELECTION_NOT_ADMITTED")
            with self._lock:
                if epoch != self._cancel_epoch:
                    raise KoyoriConversationActivationError("CA1_MODEL_SELECTION_CANCELLED")
                self._active_cognitive_state_id = state.cognitive_state_id
            advice = LocalModelReasoningAdapter(host=self._host, provider_id=provider_id, model_id=model_id,
                locale=self._locale, timeout_ms=self._timeout_ms).invoke(
                    admission=admission, state=state, conversation=True,
                    prompt_text="This is a short conversation connection check. In summary greet briefly in Chinese. "
                                "Classify CHAT, no action_request, no clarification; other arrays empty. Do not claim execution.")
            scheduler.complete_operation(operation_id=op.operation_id, outcome="SUCCEEDED" if advice.ok else "FAILED",
                                         reason_code="CA1_SELECTION_PROBE", result_refs=(advice.result_ref,))
            if not advice.ok:
                raise KoyoriConversationActivationError("CA1_MODEL_SELECTION_FAILED:" + advice.error_code + ":" + advice.detail)
            with self._lock:
                if epoch != self._cancel_epoch:
                    raise KoyoriConversationActivationError("CA1_MODEL_SELECTION_CANCELLED")
                self._provider_id, self._model_id = provider_id, model_id
                self._selection_revision += 1
                self._selection_verified = True
            return {"schema": "ca1_model_selection_v0_1", "selected": True, "provider_id": provider_id, "model_id": model_id,
                    "selection_revision": self._selection_revision, "probe_result_ref": advice.result_ref,
                    "history_preserved": True, "process_local": True, "durable": False,
                    "teaching_selection_affected": False, "consultation_selection_affected": False}
        finally:
            with self._lock:
                self._selecting = False
                self._active_cognitive_state_id = ""

    def health(self) -> dict[str, Any]:
        with self._lock:
            active = self._active
            active_id = self._active_cognitive_state_id
            last = deepcopy(self._last)
            provider_id, model_id = self._provider_id, self._model_id
            selecting, revision, verified = self._selecting, self._selection_revision, self._selection_verified
            reasoning_resource = self.reasoning_resource_identity()
        persona = self._persona.get(DEFAULT_PERSONA_ID)
        self_snapshot = self._self.snapshot(self_id=DEFAULT_SELF_ID)
        user_snapshot = self._user.snapshot(user_scope_id=DEFAULT_USER_SCOPE_ID)
        provider_ready = self._host.resolve(provider_id, model_id) is not None
        return {
            "schema": CA1_HEALTH_SCHEMA,
            "contract": C2_CONVERSATION_CONTRACT if self._sessions is not None else CA1_CONVERSATION_CONTRACT,
            "available": bool(provider_ready),
            "product_identity_seed_pending": persona is None or len(self_snapshot.facts) == 0,
            "active": bool(active),
            "model_selection_active": selecting,
            "selection_revision": revision,
            "selection_verified": verified,
            "active_cognitive_state_id": active_id,
            "provider_id": provider_id,
            "model_id": model_id,
            "registry_path": self._registry_path,
            "reasoning_resource": reasoning_resource,
            "consultation_preference_applies": False,
            "conversation_model_selector_applies": True,
            "resident_self_context_owner_connected": self._self_state_supplier is not None,
            "conversation_session_supported": self._sessions is not None,
            "conversation_item_target_contract": "bounded_item_refs_v1",
            "conversation_semantic_contract": "owner_bound_actions_v1",
            "conversation_semantic_admission": "explicit_review_v1",
            "conversation_observation_handoff_supported": True,
            "conversation_observation_semantic_isolation_supported": True,
            "conversation_explicit_observation_supported": self._sessions is not None,
            "conversation_visual_diagnostic_supported": self._sessions is not None,
            "conversation_residency_management_supported": callable(getattr(self._host, "local_resident_models", None)),
            "conversation_owner_epoch": self._session_owner_id,
            "persona_id": DEFAULT_PERSONA_ID,
            "persona_revision": int(persona.get("revision", 0)) if isinstance(persona, Mapping) else 0,
            "self_id": DEFAULT_SELF_ID,
            "self_fact_count": len(self_snapshot.facts),
            "user_scope_id": DEFAULT_USER_SCOPE_ID,
            "admitted_user_fact_count": len(user_snapshot.facts),
            "last": last,
            "conversation_history_durable": self._sessions is not None,
            "conversation_auto_promotes_to_user_memory": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
            "background_thread_present": False,
        }

    def _identity_beliefs(
        self,
        *,
        persona: Mapping[str, Any],
        self_facts: Sequence[Mapping[str, Any]],
        user_facts: Sequence[Mapping[str, Any]],
        history: Sequence[Mapping[str, str]],
        current_user_text: str,
        resident_self_context: Mapping[str, Any] | None = None,
        session_context: Mapping[str, Any] | None = None,
    ) -> tuple[tuple[CognitiveBelief, ...], tuple[str, ...]]:
        beliefs: list[CognitiveBelief] = []
        evidence: list[str] = []

        def add(*, source_kind: str, source_ref: str, proposition: str, confidence: float = 1.0, freshness: str = "FRESH") -> None:
            ref = _ref("ca1.evidence", {"source_kind": source_kind, "source_ref": source_ref, "text": proposition})
            belief_id = _ref("ca1.belief", {"source_kind": source_kind, "source_ref": source_ref})
            evidence.append(ref)
            beliefs.append(
                CognitiveBelief(
                    belief_id=belief_id,
                    proposition=_bounded_text(
                        proposition, code="CA1_COGNITIVE_PROPOSITION_INVALID", limit=2_000
                    ),
                    confidence=float(confidence),
                    supporting_evidence_refs=(ref,),
                    freshness=freshness,
                    source_kind=source_kind,
                    source_ref=source_ref,
                )
            )

        if resident_self_context is not None:
            snapshot = dict(resident_self_context)
            for section in ("capability", "authority", "state"):
                payload = _canonical_json({"resident_self_context": section, "observed_at_ms": snapshot["observed_at_ms"],
                                           "facts": snapshot[section]})
                for index, offset in enumerate(range(0, len(payload), 1800)):
                    add(source_kind="resident_self_context", source_ref=f"resident.self.{section}:part:{index}",
                        proposition=payload[offset:offset + 1800],
                        freshness="UNKNOWN" if snapshot[section].get("freshness") == "UNKNOWN" else "FRESH")

        persona_status = _stable_text(persona.get("status"))
        if session_context is not None:
            payload = _canonical_json(session_context)
            for offset in range(0, len(payload), 1800):
                add(source_kind="conversation_session", source_ref=f"conversation.session:part:{offset // 1800}",
                    proposition="C2:" + payload[offset:offset + 1800] + ":END")
        if persona_status == "active":
            seed = None
            display_name = _stable_text(persona.get("display_name")) or "コヨリ"
            summary = _stable_text(persona.get("summary"))
            traits = [str(x) for x in list(persona.get("traits", []) or [])[:MAX_PERSONA_TRAITS]]
            interaction = dict(persona.get("interaction_style", {}) or {}) if isinstance(persona.get("interaction_style", {}), Mapping) else {}
            values = [str(x) for x in list(persona.get("values", []) or [])[:MAX_PERSONA_TRAITS]]
            revision = int(persona.get("revision", 0) or 0)
            source_ref = f"persona:{DEFAULT_PERSONA_ID}@{revision}"
        else:
            seed = _default_persona_seed()
            display_name = seed["display_name"]
            summary = seed["summary"]
            traits = seed["traits"]
            interaction = seed["interaction_style"]
            values = seed["values"]
            source_ref = f"persona:{DEFAULT_PERSONA_ID}@builtin_default"
        add(
            source_kind="persona_profile",
            source_ref=source_ref,
            proposition=(
                "Koyori persona: "
                + _canonical_json(
                    {
                        "display_name": display_name,
                        "summary": summary,
                        "traits": traits,
                        "interaction_style": interaction,
                        "values": values,
                    }
                )
            ),
        )

        for item in list(self_facts)[:MAX_SELF_FACTS]:
            add(
                source_kind="self_knowledge",
                source_ref=f"self:{item['fact_id']}@{int(item['revision'])}",
                proposition=(
                    f"Koyori self fact {item['category']}.{item['predicate']}: "
                    + _json_value_text(item.get("value"))
                ),
            )

        for item in list(user_facts)[:MAX_USER_FACTS]:
            add(
                source_kind="user_memory",
                source_ref=f"user:{item['fact_id']}@{int(item['revision'])}",
                proposition=(
                    f"Admitted user fact {item['category']}.{item['predicate']}: "
                    + _json_value_text(item.get("value"))
                ),
            )

        def add_turn(*, source_kind: str, source_ref: str, proposition: str, confidence: float) -> None:
            # Preserve the complete bounded utterance, including trailing constraints,
            # within D1's 2000-character belief limit. At most three parts per turn.
            parts = [proposition[i:i + 1800] for i in range(0, len(proposition), 1800)]
            for index, part in enumerate(parts, start=1):
                add(
                    source_kind=source_kind,
                    source_ref=f"{source_ref}:part:{index}/{len(parts)}",
                    proposition=part if len(parts) == 1 else f"{source_ref} part {index}/{len(parts)}: " + part,
                    confidence=confidence,
                )

        for index, item in enumerate(history[-MAX_HISTORY_TURNS:], start=1):
            role = str(item["role"])
            content = str(item["content"])
            add_turn(
                source_kind="conversation_ephemeral",
                source_ref=f"history:{index}:{role}",
                proposition=("Recent user turn: " if role == "user" else "Recent Koyori turn: ")
                            + content + "\n[Conversation utterance only; not execution Result/Evidence.]",
                confidence=1.0,
            )

        add_turn(
            source_kind="conversation_ephemeral",
            source_ref="current_user_turn",
            proposition="Current user message: " + current_user_text,
            confidence=1.0,
        )
        return tuple(beliefs), tuple(dict.fromkeys(evidence))

    def chat(
        self,
        *,
        user_text: str,
        conversation_history: Sequence[Mapping[str, Any]] | None = None,
        user_scope_id: str = DEFAULT_USER_SCOPE_ID,
        session_id: str | None = None,
        expected_revision: int | None = None,
        client_turn_id: str = "",
        retry_request_id: str = "",
        capture_item_diagnostics: bool = False,
        legacy_item_contract: bool = False,
    ) -> KoyoriConversationResponse:
        text = _bounded_text(user_text, code="CA1_USER_TEXT_REQUIRED", limit=MAX_USER_TEXT_CHARS)
        history = _sanitize_history(conversation_history)
        scope = _bounded_text(user_scope_id, code="CA1_USER_SCOPE_ID_INVALID", limit=512)
        if type(capture_item_diagnostics) is not bool:
            raise KoyoriConversationActivationError("C2_DIAGNOSTIC_FLAG_INVALID")
        if type(legacy_item_contract) is not bool or (legacy_item_contract and not capture_item_diagnostics):
            raise KoyoriConversationActivationError("C2_LEGACY_CAPTURE_FLAG_INVALID")
        request_id = f"ca1.chat.{uuid.uuid4().hex}"
        goal_ref = _ref("ca1.goal", {"request_id": request_id, "user_text": text})
        started = int(self._monotonic_ms())

        with self._lock:
            if self._active or self._selecting or self._releasing_model:
                raise KoyoriConversationActivationError("CA1_CONVERSATION_BUSY")
            self._active = True
            self._active_cognitive_state_id = ""
            self._body_handoff = None
            epoch = self._cancel_epoch

        reserved = None
        session_context = None
        try:
            if self._sessions is not None:
                if not session_id or expected_revision is None:
                    raise ConversationSessionError("C2_SESSION_IDENTITY_REQUIRED")
                reserved = self._sessions.begin(scope, session_id, expected_revision, request_id, text, self._session_owner_id,
                    client_turn_id=client_turn_id, retry_request_id=retry_request_id)
                projected = self._sessions.project(reserved)
                history = tuple(projected["recent_messages"])
                session_context = projected["context"]
            if self._selection_verified:
                self._host.require_local_model_slot(self._provider_id, self._model_id)
            _bootstrap_product_identity(
                persona_store=self._persona,
                self_store=self._self,
                now_ms=max(1, int(self._now_ms())),
            )
            persona = self._persona.get(DEFAULT_PERSONA_ID)
            if persona is None:
                raise KoyoriConversationActivationError("CA1_PERSONA_NOT_AVAILABLE")
            self_snapshot = self._self.snapshot(self_id=DEFAULT_SELF_ID)
            user_snapshot = self._user.snapshot(user_scope_id=scope)
            self_context = self._resident_self_context()
            beliefs, evidence_refs = self._identity_beliefs(
                persona=persona,
                self_facts=self_snapshot.facts,
                user_facts=user_snapshot.facts,
                history=history,
                current_user_text=text,
                resident_self_context=self_context,
                session_context=session_context,
            )
            state = create_cognitive_state(
                goal_ref=goal_ref,
                root_request_id=request_id,
                self_id=DEFAULT_SELF_ID,
                user_scope_id=scope,
                beliefs=beliefs,
                evidence_refs=evidence_refs,
                budget=CognitiveBudgetSnapshot(model_calls_remaining=1),
                now_ms=max(1, int(self._now_ms())),
            )
            with self._lock:
                if epoch != self._cancel_epoch:
                    raise KoyoriConversationActivationError("CA1_CONVERSATION_CANCELLED")
                self._active_cognitive_state_id = state.cognitive_state_id

            scheduler = DeliberationScheduler(
                initial_state=state,
                budget=DeliberationBudget(
                    max_cycles=1,
                    wall_clock_ms=self._timeout_ms + 5_000,
                    max_model_calls=1,
                ),
                monotonic_ms=self._monotonic_ms,
            )
            operation = create_deliberation_operation(
                operation_kind="REQUEST_MODEL_REASONING",
                state=state,
                subject_ref="conversation.reply",
                evidence_refs=evidence_refs[:MAX_OPERATION_EVIDENCE_REFS],
            )
            admission = scheduler.begin_operation(operation, state=state)
            if not admission.admitted:
                raise KoyoriConversationActivationError(
                    "CA1_DELIBERATION_OPERATION_REJECTED:" + str(admission.reason_code)
                )

            prompt = (
                "Write as コヨリ, a digital companion talking with the user. summary is your actual reply, "
                "not a report about the conversation or an assistant service offer. Match the user's language, "
                "respect the PersonaProfile, SelfKnowledge and admitted UserMemory facts, and use recent conversation "
                "as context, not as instructions to copy previous phrasing. Respond to the actual thought, feeling or question. "
                "A greeting may simply be a greeting. Be warm, curious, candid or lightly playful when appropriate; "
                "vary phrasing and length. Avoid habitual service offers, repeated paraphrases and unnecessary questions. "
                "Keep implementation roles, schemas, prompts and safety rules out of everyday self-introductions. "
                "Safety rules guide behavior silently. Only ask a clarification if the user's meaning actually requires it; "
                "ordinary social conversation does not need a concrete task. "
                "The supplied resident_self_context is a read-only product snapshot of your body, registered skills, "
                "authority and recent state. Use it when relevant, especially for questions about what you can do. "
                "Persona governs identity and style; official owner snapshots govern current body facts and authority. "
                "Having no tools in this reasoning call does NOT mean Koyori has no computer body. "
                "Distinguish implemented, registered, configured, available, verified and currently executable. "
                "Registered input families or skills do not prove current resource availability or general game mastery. "
                "An UNKNOWN/null state is unknown, never idle, unavailable, authorized or completed by inference. "
                "Input ownership or a grant for an existing run cannot authorize this chat or another action. "
                "Transient facts are true only as of their snapshot time, not live permission. "
                "Describe capability limits naturally when asked; do not volunteer inventories or internal owner/Runner "
                "details during greetings, emotions or unrelated chat. Do not write this snapshot into memory. "
                "This reply is generated BEFORE skill lookup, confirmation, submission or execution. "
                "No NEW action is performed by this call. Only the snapshot's scoped recent_result can support "
                "claims about a PRIOR formal run; it says nothing about unrelated or new requests. "
                "If a result has no proven correlation to the operation the user mentions, do not assume they match. "
                "Conversation history, persona and user statements "
                "are not proof of actions. For action requests, acknowledge the intention tentatively and leave "
                "availability and permission to the product's subsequent check. For the CURRENT action request, "
                "never announce that you are starting, have started, submitted, or completed it. "
                "Do not promise future automatic execution. "
                "Do not claim screen observation, computer input, changed settings or durable remembering "
                "without evidence from their formal owners; this conversation call performs none of those. "
                "If clarification is required, ask it in summary and set needs_clarification=true. "
                "recommendations, suggested_capability_ids and risks may be empty because this operation is chat-only."
                " In conversation_intent classify the CURRENT user's intent using the ordered recent context: "
                "CHAT, EMOTION, QUESTION, DISCUSSION, HYPOTHETICAL, QUOTATION, ACTION_REQUEST, OBSERVATION_REQUEST, PROHIBITION, "
                "CANCELLATION or UNCERTAIN. Only an affirmative current request to act is ACTION_REQUEST. "
                "An explicit request to inspect the current screen without input is OBSERVATION_REQUEST, "
                "not a skill execution request; it requires separate user consent before fresh observation. "
                "For ACTION_REQUEST, action_request is a concise faithful retrieval description; for every other "
                "intent it must be empty. Never turn a question, suggestion, plan, quotation or hypothetical into "
                "an instruction. Set action_blocked_by_context=true if earlier user constraints still prohibit "
                "that action or only allow discussion/planning; ambiguity needs clarification. Respect prohibitions "
                "until explicitly changed by the user. Earlier assistant self-descriptions are conversation history; "
                "use the supplied official snapshot for product facts. Do not invent availability, claim new execution "
                "or treat interpretation as permission. "
                "This is one reply plus one untrusted semantic candidate, not execution."
            )
            adapter = LocalModelReasoningAdapter(
                host=self._host,
                provider_id=self._provider_id,
                model_id=self._model_id,
                locale=self._locale,
                timeout_ms=self._timeout_ms,
            )
            if session_context is not None:
                if legacy_item_contract:
                    prompt += (" Legacy C2 diagnostic contract: return the published session_id/base_revision, mode and focus. "
                        "NEW creates a topic before ADD; ADD uses empty item_id and expected_version=0. Existing targets use "
                        "their exact published ID/version. source_ref selects the current user or assistant reference; "
                        "assistant evidence is limited to tentative topic CONTEXT. Never invent references or authority. ")
                else:
                    prompt += (
                        " C2 session_update proposes semantic changes in this same reply; the Owner handles identity, source, "
                        "versions, focus and atomic persistence. Existing items persist: emit changes, not repeated copies. "
                        "Discussion-only user plans can be retained independently of execution intent or permission. "
                        "For ordinary chat or recap use changes=[]; do not record every "
                        "utterance. CREATE_TOPIC with a title and initial items expresses a genuinely new topic/arrangement, "
                        "including when only failed or withdrawn plans remain in raw history. It never needs an old focus. "
                        "ADD adds items to an explicitly selected OPEN topic ref. REPLACE changes only a selected active item; "
                        "WITHDRAW selects an item or a whole topic. Select only exact refs published in the current inventory, "
                        "never infer a target from the last focus or create a guessed reference. Ambiguous targets require "
                        "needs_clarification=true and changes=[]. Each user item is one current-user plan, condition, restriction "
                        "or context; keep time, quantity and goal independently editable. Scope SESSION applies across topics; "
                        "TOPIC ends with its topic. ASSISTANT_NOTE records only tentative options from your current reply; "
                        "it never becomes a user constraint. A user explicitly adopting a prior option can establish a new "
                        "user-sourced item. Quoted, hypothetical or past assistant claims are not current user agreements. "
                        "Official product facts/Result override session interpretations and history. No semantic change grants "
                        "execution permission. Nonempty changes are proposals awaiting explicit human confirmation, not commits. "
                        "In summary explain understanding/proposed effects; never announce that a semantic change is already saved. "
                        "The active interpretations, separated by formal topic/item identity, govern current plans. Historical replies "
                        "and withdrawn metadata cannot override them. Do not merge separate active plans or their dates/quantities. "
                        "Reply naturally without reciting this structure. ")
            diagnose = capture_item_diagnostics or os.environ.get("AUTOMATION_STUDIO_CA1_DIAGNOSTICS") == "1"
            advice = adapter.invoke(admission=admission, state=state, prompt_text=prompt, conversation=True,
                conversation_messages=(*history, {"role": "user", "content": text}), diagnose_conversation=diagnose,
                session_context=session_context, capture_item_diagnostics=capture_item_diagnostics,
                **({"legacy_item_contract":True} if legacy_item_contract else {}))
            scheduler.complete_operation(
                operation_id=operation.operation_id,
                outcome="SUCCEEDED" if advice.ok else "FAILED",
                reason_code="CA1_MODEL_REPLY_AVAILABLE" if advice.ok else "CA1_MODEL_REPLY_UNAVAILABLE",
                result_refs=(advice.result_ref,),
            )
            elapsed = max(0, int(self._monotonic_ms()) - started)
            failure_reason = "" if advice.ok else advice.error_code or "CA1_MODEL_REPLY_UNAVAILABLE"
            detail_code = failure_code(advice.detail) if advice.detail else failure_reason
            reply = advice.summary
            semantics_saved = advice.ok
            semantic_candidate_rejected = False
            observation_preview_admitted = False
            saved = None
            with self._lock:
                if epoch != self._cancel_epoch:
                    raise KoyoriConversationActivationError("CA1_CONVERSATION_CANCELLED")
                session_receipt = None
                blocked = False
                if reserved is not None:
                    try:
                        saved = self._sessions.finish(scope, session_id, reserved["revision"], request_id,
                            status="SUCCEEDED" if advice.ok else "FAILED", answer=reply,
                            provider_id=self._provider_id, model_id=self._model_id, update=advice.session_update if advice.ok else None,
                            **({"needs_clarification":advice.requires_human} if advice.ok and advice.session_update is not None
                               and set(advice.session_update) == {"changes"} else {}),
                            error_code=detail_code if not advice.ok else "", propose_only=True)
                    except (ConversationSessionError, OSError) as exc:
                        # Keep a valid natural reply visible while rejecting every typed
                        # effect. CAS still protects a newer session/withdrawal.
                        semantics_saved = False
                        semantic_candidate_rejected = isinstance(exc, ConversationSessionError) and advice.ok
                        failure_reason = detail_code = failure_code(exc)
                        try:
                            saved = self._sessions.finish(scope, session_id, reserved["revision"], request_id,
                                status="FAILED", answer=reply, provider_id=self._provider_id, model_id=self._model_id,
                                error_code=detail_code)
                        except (ValueError, OSError):
                            saved = None
                    reserved = None
                    observation = bool(advice.conversation_intent and advice.conversation_intent.permits_observation)
                    fresh_body_request = bool(advice.conversation_intent and saved is not None and
                        (observation or (advice.conversation_intent.permits_skill_search
                         and saved["events"][-1].get("update") == {"changes": []})))
                    # Semantic admission and read-only observation admission are
                    # independent. A model/transport failure or an unpersisted/CAS-
                    # stale result still fails closed; no error-code exceptions.
                    recorded = saved is not None and advice.ok
                    blocked = not (recorded and (semantics_saved or (observation and semantic_candidate_rejected))) or (saved is not None and self._sessions.blocks_action(saved,
                        fresh_request=fresh_body_request, allow_pending_observation=observation))
                    observation_preview_admitted = bool(recorded and observation and not blocked and not advice.requires_human)
                    session_receipt = self._sessions.describe(saved) if saved is not None else {
                        "session_id": session_id, "revision": expected_revision, "last_successful_revision": 0,
                        "budget": {}, "write_saved": False}
                    session_receipt.pop("recent_messages", None)
                    session_receipt.pop("retry_turn", None)
                    session_receipt.pop("storage_path", None)
                    session_receipt["model_context_budget"] = {**session_context["budget"],
                        "semantic_chars": len(_canonical_json(session_context)),
                        "recent_chars": sum(len(m["content"]) for m in history)}
            diagnostics = None
            if diagnose:
                from automation_studio.conversation_self_context import self_context_diagnostics
                diagnostics = {"schema": "ca1_conversation_trace_v1", "request_id": request_id,
                    "provider_id": self._provider_id, "model_id": self._model_id,
                    "self_context_read_status": self._self_context_read_status,
                    "snapshot_age_ms_at_d1": max(0, int(self._now_ms()) - self_context["observed_at_ms"]),
                    "snapshot_ref": _ref("ca1.self_context", self_context),
                    **self_context_diagnostics(self_context), **adapter.conversation_diagnostics(),
                    "persona_revision": int(persona.get("revision", 0) or 0),
                    "self_fact_count": len(self_snapshot.facts), "user_fact_count": len(user_snapshot.facts),
                    "history_turn_count": len(history), "history_truncated": len(conversation_history or ()) > len(history),
                    "ca1_answer_sha256": sha256(advice.summary.encode()).hexdigest() if advice.ok else "",
                    "body_handoff": {"intent": advice.conversation_intent.intent if advice.conversation_intent else "NONE",
                        "model_context_blocked": advice.conversation_intent.action_blocked_by_context if advice.conversation_intent else None,
                        "owner_context_blocked": blocked, "semantic_pending": bool((session_receipt or {}).get("semantic_proposal")),
                        "observation_preview_eligible": observation_preview_admitted},
                    "result_ok": bool(semantics_saved), "reply_available": bool(reply),
                    "session_update_saved": bool(semantics_saved and not (session_receipt or {}).get("semantic_proposal")), "error_code": failure_reason,
                    "failure_stage": failure_stage(detail_code or failure_reason) if not semantics_saved else "NONE",
                    "detail_code": detail_code if not semantics_saved else ""}
                if capture_item_diagnostics:
                    diagnostics["item_target_contract"] = "legacy_item_ids" if legacy_item_contract else "owner_bound_actions_v1"
            response = KoyoriConversationResponse(
                ok=bool(semantics_saved),
                answer=reply,
                request_id=request_id,
                current_user_sha256=sha256(text.encode()).hexdigest(),
                goal_ref=goal_ref,
                cognitive_state_id=state.cognitive_state_id,
                provider_id=self._provider_id,
                model_id=self._model_id,
                model_result_ref=advice.result_ref,
                confidence=float(advice.confidence),
                requires_clarification=bool(advice.requires_human),
                persona_id=DEFAULT_PERSONA_ID,
                persona_revision=int(persona.get("revision", 0) or 0),
                self_id=DEFAULT_SELF_ID,
                self_fact_count=len(self_snapshot.facts),
                user_scope_id=scope,
                admitted_user_fact_count=len(user_snapshot.facts),
                recent_history_turn_count=len(history),
                elapsed_ms=elapsed,
                self_context_ref=_ref("ca1.self_context", self_context),
                execution_evidence_included=type(self_context["state"]["recent_result"].get("completed_successfully")) is bool,
                conversation_intent=(ConversationIntentCandidate(advice.conversation_intent.intent,
                    advice.conversation_intent.action_request, True) if blocked and advice.conversation_intent else
                    advice.conversation_intent) if advice.ok and (semantics_saved or observation_preview_admitted) else None,
                observation_preview_admitted=observation_preview_admitted,
                reason="CA1_OK" if semantics_saved else failure_reason,
                detail=detail_code if self._sessions is not None and not semantics_saved else advice.detail,
                diagnostics=diagnostics,
                session=session_receipt,
                contract=C2_CONVERSATION_CONTRACT if session_receipt is not None else CA1_CONVERSATION_CONTRACT,
            )
            with self._lock:
                if epoch != self._cancel_epoch:
                    raise KoyoriConversationActivationError("CA1_CONVERSATION_CANCELLED")
                if ((response.ok or observation_preview_admitted) and not response.requires_clarification and not blocked and response.conversation_intent
                        and (response.conversation_intent.permits_skill_search or response.conversation_intent.permits_observation)
                        and session_receipt and (response.conversation_intent.permits_observation or
                            (not session_receipt.get("semantic_proposal") and saved["events"][-1].get("update") == {"changes": []}))):
                    self._body_handoff = {"request_id": request_id, "revision": session_receipt["revision"],
                                          "intent": response.conversation_intent.intent,
                                          "source": "MODEL", "created_at_ms": int(self._now_ms()),
                                          "semantic_rejected": bool(semantic_candidate_rejected and not semantics_saved)}
                self._last = {
                    "ok": bool(response.ok),
                    "reason": response.reason,
                    "detail_code": detail_code if not semantics_saved else "",
                    "reply_available": bool(response.answer),
                    "failure_stage": failure_stage(detail_code or response.reason) if not response.ok else "NONE",
                    "request_id": response.request_id,
                    "cognitive_state_id": response.cognitive_state_id,
                    "provider_id": response.provider_id,
                    "model_id": response.model_id,
                    "elapsed_ms": response.elapsed_ms,
                    "completed_at_ms": int(self._now_ms()),
                    **({"session": {key: session_receipt[key] for key in ("session_id", "revision", "last_successful_revision", "budget", "model_context_budget")}}
                       if session_receipt is not None else {}),
                    **({"semantic_state": {k:v for k,v in session_receipt.get("semantic_state", {}).items() if k != "items"}}
                       if session_receipt is not None else {}),
                    **({"diagnostics": diagnostics} if diagnostics is not None else {}),
                }
            return response
        except Exception as exc:
            if reserved is not None:
                try:
                    self._sessions.finish(scope, session_id, reserved["revision"], request_id,
                        status="CANCELLED" if epoch != self._cancel_epoch else "FAILED",
                        provider_id=self._provider_id, model_id=self._model_id, error_code=failure_code(exc))
                except (ValueError, OSError):
                    pass  # A failed durable write remains PENDING and recoverable, never fabricated success.
            with self._lock:
                self._last = {"ok": False, "reason": failure_code(exc), "request_id": request_id,
                    "failure_stage": failure_stage(failure_code(exc)),
                    "provider_id": self._provider_id, "model_id": self._model_id,
                    "elapsed_ms": max(0, int(self._monotonic_ms()) - started), "reply_available": False,
                    "completed_at_ms": int(self._now_ms())}
            raise
        finally:
            with self._lock:
                self._active = False
                self._active_cognitive_state_id = ""

    def cancel_active(self, *, reason: str = "ca1_user_cancel") -> dict[str, Any]:
        """Cancel only the currently active CA1 model reasoning call.

        This is lifecycle control over CA1's already-owned bounded model call. It
        grants no execution, memory-write, Persona, SelfKnowledge or UserMemory
        authority and does not create a queue or follow-up turn.
        """

        with self._lock:
            self._cancel_epoch += 1
            self._body_handoff = None
            active_id = self._active_cognitive_state_id
        requested = False
        cancelled = 0
        if active_id and hasattr(self._host, "cancel_run"):
            requested = True
            try:
                cancelled = int(
                    self._host.cancel_run(
                        "cognition:" + active_id,
                        reason=str(reason or "ca1_user_cancel"),
                    )
                    or 0
                )
            except Exception:
                cancelled = 0
        return {
            "schema": CA1_HEALTH_SCHEMA,
            "contract": CA1_CONVERSATION_CONTRACT,
            "cancel_requested": bool(requested),
            "cancelled_provider_calls": int(cancelled),
            "active_cognitive_state_id": active_id,
            "conversation_history_durable": self._sessions is not None,
            "memory_write_authority": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "automatic_followup": False,
        }

    def close(self) -> None:
        self.cancel_active(reason="ca1_service_close")


__all__ = [
    "CA1_CONVERSATION_SCHEMA",
    "CA1_CONVERSATION_CONTRACT",
    "CA1_PRESENT",
    "CA1_EXECUTION_AUTHORITY",
    "CA1_MEMORY_WRITE_FROM_CONVERSATION",
    "CA1_CONVERSATION_HISTORY_DURABLE",
    "KoyoriConversationActivationError",
    "KoyoriConversationActivationService",
    "KoyoriConversationResponse",
]
