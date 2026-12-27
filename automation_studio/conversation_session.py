"""C2 ordinary conversation only: bounded durable context, never task/permission memory.

Reuses PM1's mechanical CAS/atomic-file engine with a separate root, schema and
writer. One recoverable current session per user scope; explicit reset replaces
its private contents. No model, scheduler, action owner or memory admission here.
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import time
import uuid
from typing import Any, Mapping

from automation_studio.identity_memory_repository import (
    IdentityMemoryAuthorityRepository, IdentityMemoryRepositoryError,
    canonical_json, default_identity_memory_root, state_hash,
)

SESSION_SCHEMA = "conversation_session_v0_1"
SESSION_CONTRACT = "bounded_private_current_conversation_cas_no_long_term_memory_or_execution_v0_1"
SESSION_RESPONSE_SCHEMA = "typed_conversation_session_response_v0_1"
MAX_EVENTS = 128
HISTORY_PAGE_TURNS = 16
MAX_HISTORY_PAGE_CHARS = 128_000
MAX_TOPICS = 12
MAX_ITEMS = 32
MAX_CONTEXT_CHARS = 8_000
MAX_RECENT_MESSAGES = 8
MAX_RECENT_CHARS = 8_000
MAX_FILE_BYTES = 4_194_304
KINDS = ("CONTEXT", "PLAN", "CONSTRAINT", "PROHIBITION")
ITEM_STATUSES = ("MODEL_INTERPRETED", "TENTATIVE", "WITHDRAWN")


class ConversationSessionError(ValueError):
    pass


def failure_code(value: Any) -> str:
    """Persist only machine codes, never provider details or quoted private data."""
    text = str(value or "").split(":", 1)[0]
    return text if re.fullmatch(r"[A-Z][A-Z0-9_]{1,95}", text) else "C2_REQUEST_FAILED"


def failure_stage(code: str) -> str:
    if code in {"CA1_OK", ""}:
        return "NONE"
    if code in {"C2_SESSION_REVISION_CONFLICT", "C2_UPDATE_IDENTITY_CONFLICT", "C2_PENDING_REQUEST_CONFLICT", "C2_RETRY_STALE", "C2_REQUEST_REPLAY"}:
        return "CAS"
    if code.startswith(("C2_ITEM_TARGET_", "C2_ITEM_VERSION_", "C2_ITEM_KIND_", "C2_TOPIC_TARGET_", "C2_SEMANTIC_TARGET_")):
        return "TARGET"
    if code.startswith(("C2_SOURCE_", "C2_USER_SOURCE_", "C2_ASSISTANT_")):
        return "SOURCE"
    if "BUDGET" in code:
        return "CAPACITY"
    if code.startswith("C2_SESSION_") and ("WRITE" in code or "STORAGE" in code):
        return "STORAGE"
    if code.startswith("C2_") or "ADVISORY_INVALID" in code or "RESPONSE_" in code:
        return "SCHEMA"
    return "MODEL"


def _text(value: Any, limit: int, *, empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()) or any(ord(c) < 9 for c in value):
        raise ConversationSessionError("C2_TEXT_INVALID")
    return value


def _int(value: Any, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ConversationSessionError("C2_REVISION_INVALID")
    return value


def _exact(value: Any, keys: set[str]) -> dict[str, Any]:
    if not isinstance(value, Mapping) or set(value) != keys:
        raise ConversationSessionError("C2_FIELDS_INVALID")
    return deepcopy(dict(value))


def _id(value: Any, *, empty: bool = False) -> str:
    text = _text(value, 160, empty=empty)
    if text and not re.fullmatch(r"[A-Za-z0-9_.:-]+", text):
        raise ConversationSessionError("C2_ID_INVALID")
    return text


def _new_id(kind: str) -> str:
    return kind + "." + uuid.uuid4().hex


def default_conversation_root() -> Path:
    explicit = os.environ.get("AUTOMATION_STUDIO_CONVERSATION_ROOT", "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve(strict=False)
    data = os.environ.get("AUTOMATION_STUDIO_DATA_ROOT", "").strip()
    return ((Path(data).expanduser().resolve(strict=False) if data else default_identity_memory_root().parent)
            / "conversation_sessions")


def turn_source_ref(state: Mapping[str, Any], event: Mapping[str, Any], role: str) -> str:
    """Owner identity from durable session/sequence, never a model-generated ID.

    User identity survives retries. Assistant identity belongs to one attempt.
    Legacy records use the same derivation without rewriting their bytes.
    """
    if role not in {"user", "assistant"}:
        raise ConversationSessionError("C2_SOURCE_ROLE_INVALID")
    parts = [state["session_id"], str(event["sequence"]), role]
    if role == "assistant":
        parts.append(event["request_id"])
    return "c2." + role + "." + sha256(canonical_json(parts).encode()).hexdigest()[:32]


def item_target_ref(state: Mapping[str, Any], item: Mapping[str, Any]) -> str:
    """Owner-issued selector for one exact item version, never an authority token."""
    return "c2.item." + sha256(canonical_json([state["session_id"], item["item_id"], item["version"]]).encode()).hexdigest()[:32]


def topic_target_ref(state: Mapping[str, Any], topic: Mapping[str, Any]) -> str:
    return "c2.topic." + sha256(canonical_json([state["session_id"], topic["topic_id"]]).encode()).hexdigest()[:32]


def semantic_update_schema(context: Mapping[str, Any]) -> dict[str, Any]:
    """Same C2 candidate, without model-authored transaction/focus fields.

    Creating a topic and initial contents is one semantic action. Existing targets
    are bounded choices; Owner binds the actual request/source/version.
    """
    def obj(properties: dict[str, Any]) -> dict[str, Any]:
        return {"type":"object", "properties":properties, "required":list(properties), "additionalProperties":False}
    def enum(values: Any) -> dict[str, Any]: return {"type":"string", "enum":list(values)}
    text = {"type":"string", "minLength":1, "maxLength":500}
    user_item = obj({"kind":enum(KINDS), "scope":enum(["TOPIC", "SESSION"]), "content":text})
    note = obj({"kind":enum(["ASSISTANT_NOTE"]), "content":text})
    items = {"type":"array", "minItems":1, "maxItems":8, "items":{"anyOf":[user_item,note]}}
    topics = [t["target_ref"] for t in context["topics"] if t["status"] == "OPEN"]
    targets = [i["target_ref"] for i in context["interpretations"]]
    actions = [obj({"operation":enum(["CREATE_TOPIC"]), "title":{"type":"string", "minLength":1, "maxLength":80}, "items":items})]
    if topics:
        actions.append(obj({"operation":enum(["ADD"]), "target_ref":enum(topics), "items":items}))
    if targets:
        actions.append(obj({"operation":enum(["REPLACE"]), "target_ref":enum(targets), "content":text}))
    if topics or targets:
        actions.append(obj({"operation":enum(["WITHDRAW"]), "target_ref":enum([*topics,*targets])}))
    return obj({"changes":{"type":"array", "maxItems":8, "items":{"anyOf":actions},
                "description":"At most 8 proposed changes in total: count supplied items and REPLACE/WITHDRAW actions; whole-topic withdrawal counts once. Empty means no semantic change."}})


def _validate_semantic_update(value: Any) -> dict[str, Any]:
    data = _exact(value, {"changes"})
    if not isinstance(data["changes"], list) or len(data["changes"]) > 8:
        raise ConversationSessionError("C2_CHANGES_BOUND")
    expanded, seen = 0, set()
    for action in data["changes"]:
        if not isinstance(action, Mapping):
            raise ConversationSessionError("C2_CHANGE_INVALID")
        op = action.get("operation")
        if not isinstance(op, str):
            raise ConversationSessionError("C2_CHANGE_INVALID")
        if op in {"CREATE_TOPIC", "ADD"}:
            _exact(action, {"operation", "title" if op == "CREATE_TOPIC" else "target_ref", "items"})
            if op == "CREATE_TOPIC": _text(action["title"], 80)
            else: _id(action["target_ref"])
            if not isinstance(action["items"], list) or not 1 <= len(action["items"]) <= 8:
                raise ConversationSessionError("C2_CHANGES_BOUND")
            for item in action["items"]:
                note = isinstance(item, Mapping) and item.get("kind") == "ASSISTANT_NOTE"
                _exact(item, {"kind", "content"} if note else {"kind", "scope", "content"})
                if not note and (item["kind"] not in KINDS or item["scope"] not in ("TOPIC", "SESSION")):
                    raise ConversationSessionError("C2_CHANGE_INVALID")
                _text(item["content"], 500)
            expanded += len(action["items"])
        elif op in {"REPLACE", "WITHDRAW"}:
            _exact(action, {"operation", "target_ref", "content"} if op == "REPLACE" else {"operation", "target_ref"})
            _id(action["target_ref"])
            if action["target_ref"] in seen:
                raise ConversationSessionError("C2_DUPLICATE_CHANGE")
            seen.add(action["target_ref"])
            if op == "REPLACE": _text(action["content"], 500)
            expanded += 1
        else:
            raise ConversationSessionError("C2_CHANGE_INVALID")
    if expanded > 8:
        raise ConversationSessionError("C2_SEMANTIC_CHANGE_BUDGET_EXHAUSTED")
    return data


def _assistant_boundary(role: str, change: Mapping[str, Any]) -> None:
    if role not in {"user", "assistant"} or (role == "assistant" and
            (change["kind"] != "CONTEXT" or change["scope"] != "TOPIC" or change["status"] != "TENTATIVE")):
        raise ConversationSessionError("C2_ASSISTANT_CONTEXT_CANNOT_BECOME_USER_CONSTRAINT")


def source_candidate_diagnostics(value: Any, current: Mapping[str, Any], user_text: str, answer: str) -> dict[str, Any]:
    """Opt-in shape/match evidence only: no quotes or unknown candidate strings."""
    data = value if isinstance(value, Mapping) else {}
    changes = data.get("changes") if isinstance(data.get("changes"), list) else []
    if set(data) == {"changes"}:
        notes = sum(i.get("kind") == "ASSISTANT_NOTE" for a in changes[:8] if isinstance(a, Mapping)
                    for i in (a.get("items") if isinstance(a.get("items"), list) else [])[:8] if isinstance(i, Mapping))
        return {"semantic_contract":"owner_bound_actions_v1", "change_count":min(len(changes),9),
                "source_binding":"owner_current_turn", "assistant_note_count":notes,
                "model_assigned_identity_fields":False}
    roles = {"user": 0, "assistant": 0, "unknown": 0}
    refs = {"current_user": 0, "current_assistant": 0, "unresolved": 0, "legacy": 0}
    quotes = {"matches_user": 0, "matches_assistant": 0, "matches_neither": 0}
    for part in [data.get("focus"), *changes[:8]]:
        if not isinstance(part, Mapping) or part.get("operation") == "KEEP":
            continue
        if "source_ref" in part:
            ref = part["source_ref"]
            key = "current_user" if ref == current.get("user_source_ref") else (
                "current_assistant" if ref == current.get("assistant_source_ref") else "unresolved")
            refs[key] += 1
        else:
            refs["legacy"] += 1
            role = part.get("source_role", "user" if part is data.get("focus") else "unknown")
            roles[role if isinstance(role, str) and role in roles else "unknown"] += 1
            quote = part.get("source_quote")
            u = isinstance(quote, str) and bool(quote) and quote in user_text
            a = isinstance(quote, str) and bool(quote) and quote in answer
            quotes["matches_user"] += bool(u)
            quotes["matches_assistant"] += bool(a)
            quotes["matches_neither"] += not (u or a)
    return {"change_count": min(len(changes), 9), "reference_categories": refs,
            "legacy_role_claims": roles, "legacy_quote_matches": quotes}


def item_candidate_diagnostics(value: Any, context: Mapping[str, Any]) -> dict[str, Any]:
    """Opt-in replayable structure. All utterances and arbitrary IDs are redacted.

    Aliases preserve identity equality, operation and bounded numeric versions;
    this is a real candidate capture, never a reconstruction from an error code.
    """
    data = value if isinstance(value, Mapping) else {}
    aliases: dict[tuple[str, str], str] = {}
    def alias(kind: str, value: Any) -> str:
        if value == "":
            return ""
        if kind == "target" and value == "NEW":
            return "NEW"
        if not isinstance(value, str):
            return "INVALID"
        key = (kind, value)
        if key not in aliases:
            aliases[key] = f"{kind}.{sum(k[0] == kind for k in aliases)}"
        return aliases[key]
    def number(value: Any) -> Any:
        return value if type(value) is int and 0 <= value <= 1_000_000 else "INVALID"
    def enum(value: Any, choices: Any) -> str:
        return value if isinstance(value, str) and value in choices else "INVALID"
    current = context.get("current_turn", {})
    for role in ("user", "assistant"):
        ref = current.get(role + "_source_ref")
        if isinstance(ref, str):
            aliases[("source", ref)] = "CURRENT_" + role.upper()
    snapshot = []
    for item in [*context.get("interpretations", []), *context.get("withdrawn_interpretations", [])][:MAX_ITEMS]:
        snapshot.append({"item_id":alias("item", item.get("item_id")), "version":number(item.get("version")),
            "status":enum(item.get("status"), ITEM_STATUSES), "kind":enum(item.get("kind"), KINDS),
            "scope":enum(item.get("scope"), ["TOPIC", "SESSION"]), "topic_id":alias("topic", item.get("topic_id")),
            **({"target_ref":alias("target", item["target_ref"])} if "target_ref" in item else {})})
    topics = [{"topic_id":alias("topic", t.get("topic_id")), "status":enum(t.get("status"), ["OPEN", "WITHDRAWN"]),
               **({"target_ref":alias("target", t["target_ref"])} if "target_ref" in t else {})}
              for t in context.get("topics", [])[:MAX_TOPICS]]
    focus = data.get("focus") if isinstance(data.get("focus"), Mapping) else {}
    def source(part: Mapping[str, Any]) -> dict[str, Any]:
        if "source_ref" in part:
            return {"source_ref":alias("source", part["source_ref"])}
        return {"source_role":enum(part.get("source_role", "user"), ["user", "assistant"]),
                "source_quote":"REDACTED_QUOTE"}
    redacted_focus = {"operation":enum(focus.get("operation"), ["KEEP", "NEW", "SELECT", "WITHDRAW"]),
        "topic_id":alias("topic", focus.get("topic_id")), "title":"REDACTED_TOPIC", **source(focus)}
    if "source_ref" not in focus:
        redacted_focus.pop("source_role", None)
    changes = []
    raw = data.get("changes") if isinstance(data.get("changes"), list) else []
    for change in raw[:8]:
        c = change if isinstance(change, Mapping) else {}
        changes.append({"operation":enum(c.get("operation"), ["ADD", "REPLACE", "WITHDRAW"]),
            "kind":enum(c.get("kind"), KINDS), "scope":enum(c.get("scope"), ["TOPIC", "SESSION"]),
            "status":enum(c.get("status"), ITEM_STATUSES), "content":"REDACTED_CONTENT", **source(c),
            **({"target_ref":alias("target", c["target_ref"])} if "target_ref" in c else {
                "item_id":alias("item", c.get("item_id")), "expected_version":number(c.get("expected_version"))})})
    candidate = {"session_id":"SESSION" if data.get("session_id") == context.get("session_id") else "OTHER_SESSION",
                 "base_revision":number(data.get("base_revision")), "mode":enum(data.get("mode"), ["UPDATE", "UNCHANGED", "CLARIFY"]),
                 "focus":redacted_focus, "changes":changes}
    semantic = set(data) == {"changes"}
    if semantic:
        actions = []
        for c in raw[:8]:
            if not isinstance(c, Mapping):
                actions.append({"operation":"INVALID"})
                continue
            action = {"operation":enum(c.get("operation"), ["CREATE_TOPIC", "ADD", "REPLACE", "WITHDRAW"])}
            if "target_ref" in c: action["target_ref"] = alias("target",c["target_ref"])
            if "title" in c: action["title"] = "REDACTED_TOPIC"
            if "content" in c: action["content"] = "REDACTED_CONTENT"
            if isinstance(c.get("items"),list):
                action["items"] = [{"kind":enum(i.get("kind"), [*KINDS,"ASSISTANT_NOTE"]), "content":"REDACTED_CONTENT",
                    **({"scope":enum(i["scope"],["TOPIC","SESSION"])} if "scope" in i else {})}
                    for i in c["items"][:8] if isinstance(i,Mapping)]
            actions.append(action)
        candidate = {"changes":actions}
    try:
        digest = sha256(canonical_json(data).encode()).hexdigest()
    except (TypeError, ValueError):
        digest = ""  # Diagnostics must not turn a provider error into a new failure.
    return {"schema":"c2_semantic_candidate_capture_v1" if semantic else "c2_item_candidate_capture_v1", "snapshot":{"base_revision":number(context.get("base_revision")),
        "items":snapshot, "topics":topics, "active_items":len(context.get("interpretations", [])),
        "withdrawn_items":len(context.get("withdrawn_interpretations", []))},
        "candidate":candidate,
        "raw_candidate_sha256":digest, "text_redacted":True}


def session_update_schema(session_id: str, revision: int, current_turn: Mapping[str, Any] | None = None,
                          item_targets: Any = None, open_topic_ids: Any = None) -> dict[str, Any]:
    def obj(properties: dict[str, Any]) -> dict[str, Any]:
        return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}
    def enum(values: Any) -> dict[str, Any]:
        return {"type": "string", "enum": list(values)}
    def string(limit: int) -> dict[str, Any]:
        return {"type": "string", "maxLength": limit}
    focus_source = {"source_quote": string(400)}
    item_source = {"source_role": enum(["user", "assistant"]), "source_quote": string(400)}
    if current_turn:
        # The model selects an existing owner reference. It does not assign roles
        # or reproduce the user's exact wording to establish who spoke.
        focus_source = {"source_ref": enum(["", current_turn["user_source_ref"]])}
        item_source = {"source_ref": enum([current_turn["user_source_ref"], current_turn["assistant_source_ref"]])}
    operations = ["ADD", "REPLACE", "WITHDRAW"]
    target = {"item_id":string(160), "expected_version":{"type":"integer", "minimum":0}}
    focus_operations = ["KEEP", "NEW", "SELECT", "WITHDRAW"]
    topic = string(160)
    if item_targets is not None:
        refs = [i["target_ref"] for i in item_targets]
        operations = operations if refs else ["ADD"]
        target = {"target_ref":enum(["NEW", *refs])}
        if open_topic_ids is not None:
            focus_operations = focus_operations if open_topic_ids else ["KEEP", "NEW"]
            topic = enum(["", *open_topic_ids])
    return obj({"session_id": enum([session_id]), "base_revision": {"type": "integer", "enum": [revision]},
        "mode": enum(["UPDATE", "UNCHANGED", "CLARIFY"]),
        "focus": obj({"operation": enum(focus_operations),
                      "topic_id": topic, "title": string(80), **focus_source}),
        "changes": {"type": "array", "maxItems": 8, "items": obj({
            "operation": enum(operations), **target,
            "kind": enum(KINDS), "scope": enum(["TOPIC", "SESSION"]),
            "content": string(500), "status": enum(["MODEL_INTERPRETED", "TENTATIVE"]),
            **item_source})}})


def validate_session_update(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping) and set(value) == {"changes"}:
        return _validate_semantic_update(value)
    data = _exact(value, {"session_id", "base_revision", "mode", "focus", "changes"})
    _id(data["session_id"])
    _int(data["base_revision"])
    if data["mode"] not in {"UPDATE", "UNCHANGED", "CLARIFY"}:
        raise ConversationSessionError("C2_UPDATE_MODE_INVALID")
    focus = data["focus"]
    modern_focus = isinstance(focus, Mapping) and "source_ref" in focus
    focus = _exact(focus, {"operation", "topic_id", "title", "source_ref" if modern_focus else "source_quote"})
    if focus["operation"] not in {"KEEP", "NEW", "SELECT", "WITHDRAW"}:
        raise ConversationSessionError("C2_FOCUS_INVALID")
    _id(focus["topic_id"], empty=True)
    _text(focus["title"], 80, empty=True)
    if modern_focus:
        _id(focus["source_ref"], empty=focus["operation"] == "KEEP")
    else:
        _text(focus["source_quote"], 400, empty=focus["operation"] == "KEEP")
    if not isinstance(data["changes"], list) or len(data["changes"]) > 8:
        raise ConversationSessionError("C2_CHANGES_BOUND")
    seen = set()
    for change in data["changes"]:
        modern = isinstance(change, Mapping) and "source_ref" in change
        selector = isinstance(change, Mapping) and "target_ref" in change
        _exact(change, {"operation", "kind", "scope", "content", "status"}
               | ({"target_ref"} if selector else {"item_id", "expected_version"})
               | ({"source_ref"} if modern else {"source_quote", "source_role"}))
        if modern:
            _id(change["source_ref"])
        else:
            _assistant_boundary(change["source_role"], change)
        if change["operation"] not in {"ADD", "REPLACE", "WITHDRAW"} or change["kind"] not in KINDS or change["scope"] not in {"TOPIC", "SESSION"}:
            raise ConversationSessionError("C2_CHANGE_INVALID")
        if selector:
            _id(change["target_ref"])
        else:
            _id(change["item_id"], empty=change["operation"] == "ADD")
            _int(change["expected_version"])
        _text(change["content"], 500, empty=change["operation"] == "WITHDRAW")
        if not modern:
            _text(change["source_quote"], 400)
        if change["status"] not in {"MODEL_INTERPRETED", "TENTATIVE"}:
            raise ConversationSessionError("C2_CERTAINTY_INVALID")
        if change["operation"] == "ADD":
            if (selector and change["target_ref"] != "NEW") or (not selector and (change["item_id"] or change["expected_version"] != 0)):
                raise ConversationSessionError("C2_NEW_ITEM_ID_INVALID")
        else:
            key = change["target_ref"] if selector else change["item_id"]
            if selector and key == "NEW":
                raise ConversationSessionError("C2_ITEM_TARGET_REQUIRED")
            if key in seen:
                raise ConversationSessionError("C2_DUPLICATE_CHANGE")
            seen.add(key)
    if data["mode"] != "UPDATE" and (data["changes"] or focus["operation"] != "KEEP"):
        raise ConversationSessionError("C2_UNCERTAIN_OR_UNCHANGED_MUTATION")
    return data


def _empty(scope: str) -> dict[str, Any]:
    state = {"schema": SESSION_SCHEMA, "contract": SESSION_CONTRACT, "revision": 0,
        "user_scope_id": scope, "session_id": "", "created_at_ms": 0, "updated_at_ms": 0,
        "last_successful_revision": 0, "sequence": 0, "focus_topic_id": "", "topics": [], "items": [], "events": []}
    state["state_hash"] = state_hash(state)
    return state


def _validate_state(value: Any) -> dict[str, Any]:
    state = _exact(value, set(_empty("local_owner")))
    if state["schema"] != SESSION_SCHEMA or state["contract"] != SESSION_CONTRACT:
        raise ConversationSessionError("C2_STORAGE_SCHEMA_INVALID")
    _text(state["user_scope_id"], 256)
    _id(state["session_id"], empty=True)
    _id(state["focus_topic_id"], empty=True)
    for key in ("revision", "sequence", "created_at_ms", "updated_at_ms", "last_successful_revision"):
        _int(state[key])
    if state["last_successful_revision"] > state["revision"]:
        raise ConversationSessionError("C2_SUCCESS_REVISION_INVALID")
    for key, bound in (("topics", MAX_TOPICS), ("items", MAX_ITEMS), ("events", MAX_EVENTS)):
        if not isinstance(state[key], list) or len(state[key]) > bound:
            raise ConversationSessionError("C2_STORAGE_BOUND")
    topic_ids, item_ids, request_ids = set(), set(), set()
    for topic in state["topics"]:
        _exact({k:v for k,v in topic.items() if k != "source_turn_id"}, {"topic_id", "title", "status", "source_request_id", "source_quote"})
        if "source_turn_id" in topic:
            _id(topic["source_turn_id"])
        _id(topic["topic_id"])
        _text(topic["title"], 80)
        _id(topic["source_request_id"])
        _text(topic["source_quote"], 400)
        if topic["topic_id"] in topic_ids or topic["status"] not in {"OPEN", "WITHDRAWN"}:
            raise ConversationSessionError("C2_TOPIC_INVALID")
        topic_ids.add(topic["topic_id"])
    for item in state["items"]:
        _exact({k:v for k,v in item.items() if k != "source_turn_id"}, {"item_id", "topic_id", "kind", "scope", "content", "status", "version", "source_request_id", "source_quote", "supersedes_version", "source_role"})
        if "source_turn_id" in item:
            _id(item["source_turn_id"])
        if item["source_role"] not in {"user", "assistant"} or (item["source_role"] == "assistant" and
                (item["kind"] != "CONTEXT" or item["scope"] != "TOPIC" or item["status"] not in {"TENTATIVE", "WITHDRAWN"})):
            raise ConversationSessionError("C2_ASSISTANT_CONTEXT_AUTHORITY_INVALID")
        _id(item["item_id"])
        _id(item["source_request_id"])
        _text(item["source_quote"], 400)
        _text(item["content"], 500)
        _int(item["version"], 1)
        if item["supersedes_version"] != item["version"] - 1 or item["item_id"] in item_ids or item["topic_id"] not in topic_ids:
            raise ConversationSessionError("C2_ITEM_VERSION_INVALID")
        if item["kind"] not in KINDS or item["status"] not in ITEM_STATUSES or item["scope"] not in {"TOPIC", "SESSION"}:
            raise ConversationSessionError("C2_ITEM_INVALID")
        item_ids.add(item["item_id"])
    if state["focus_topic_id"] and state["focus_topic_id"] not in topic_ids:
        raise ConversationSessionError("C2_FOCUS_NOT_FOUND")
    pending = 0
    for event in state["events"]:
        optional = {"client_turn_id", "failure_code", "attempts", "semantic_receipt", "semantic_proposal", "semantic_decision"}
        _exact({k: v for k, v in event.items() if k not in optional}, {"request_id", "sequence", "status", "user_text", "assistant_text", "provider_id", "model_id", "owner_id", "at_ms", "update"})
        if "client_turn_id" in event:
            _id(event["client_turn_id"], empty=True)
        if "failure_code" in event and failure_code(event["failure_code"]) != event["failure_code"]:
            raise ConversationSessionError("C2_FAILURE_CODE_INVALID")
        if "semantic_receipt" in event:
            receipt = _exact({k:v for k,v in event["semantic_receipt"].items() if k != "reason"}, {"status", "request_id", "user_source_ref", "base_revision", "committed_revision", "change_count", "active_items", "withdrawn_items"})
            if "reason" in event["semantic_receipt"] and failure_code(event["semantic_receipt"]["reason"]) != event["semantic_receipt"]["reason"]:
                raise ConversationSessionError("C2_RECEIPT_INVALID")
            if receipt["status"] not in {"APPLIED", "UNCHANGED", "REJECTED"} or receipt["request_id"] != event["request_id"] or receipt["user_source_ref"] != turn_source_ref(state, event, "user"):
                raise ConversationSessionError("C2_RECEIPT_INVALID")
            for key in ("base_revision", "committed_revision", "change_count", "active_items", "withdrawn_items"):
                _int(receipt[key])
            if receipt["committed_revision"] != receipt["base_revision"] + 1:
                raise ConversationSessionError("C2_RECEIPT_INVALID")
            if receipt["committed_revision"] > state["revision"] or ((receipt["status"] == "REJECTED") == (event["status"] == "SUCCEEDED")):
                raise ConversationSessionError("C2_RECEIPT_INVALID")
        if "attempts" in event:
            if not isinstance(event["attempts"], list) or len(event["attempts"]) > 16:
                raise ConversationSessionError("C2_RETRY_LIMIT")
            for attempt in event["attempts"]:
                _exact({k:v for k,v in attempt.items() if k != "assistant_text"}, {"request_id", "status", "failure_code"})
                if "assistant_text" in attempt:
                    _text(attempt["assistant_text"], 4000, empty=True)
                _id(attempt["request_id"])
                if attempt["status"] not in {"FAILED", "CANCELLED", "INTERRUPTED"} or failure_code(attempt["failure_code"]) != attempt["failure_code"]:
                    raise ConversationSessionError("C2_RETRY_INVALID")
        _id(event["request_id"])
        _int(event["sequence"], 1)
        _int(event["at_ms"])
        _text(event["user_text"], 4000)
        _text(event["assistant_text"], 4000, empty=True)
        for key in ("provider_id", "model_id", "owner_id"):
            _text(event[key], 512, empty=True)
        if event["request_id"] in request_ids or event["status"] not in {"PENDING", "SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED"}:
            raise ConversationSessionError("C2_EVENT_INVALID")
        request_ids.add(event["request_id"])
        pending += event["status"] == "PENDING"
        if event["update"] is not None:
            validate_session_update(event["update"])
        if "semantic_proposal" in event:
            proposal = _exact(event["semantic_proposal"], {"ref", "candidate", "recorded_revision"})
            _id(proposal["ref"])
            _int(proposal["recorded_revision"], 1)
            validate_session_update(proposal["candidate"])
            if (event is not state["events"][-1] or event["status"] != "SUCCEEDED" or event["update"] is not None
                    or proposal["recorded_revision"] != state["revision"]
                    or event.get("semantic_receipt", {}).get("reason") != "C2_SEMANTIC_CONFIRMATION_REQUIRED"):
                raise ConversationSessionError("C2_SEMANTIC_PROPOSAL_INVALID")
        if "semantic_decision" in event:
            decision = _exact(event["semantic_decision"], {"proposal_ref","confirmed","at_revision","candidate","reason"})
            _id(decision["proposal_ref"])
            _int(decision["at_revision"],1)
            if type(decision["confirmed"]) is not bool or decision["at_revision"]>state["revision"]:
                raise ConversationSessionError("C2_SEMANTIC_PROPOSAL_INVALID")
            validate_session_update(decision["candidate"])
            if decision["reason"] not in {"CONFIRMED","DECLINED","SUPERSEDED"}:
                raise ConversationSessionError("C2_SEMANTIC_PROPOSAL_INVALID")
    if pending > 1 or (pending and state["events"][-1]["status"] != "PENDING"):
        raise ConversationSessionError("C2_PENDING_INVALID")
    if len(canonical_json(state).encode()) > MAX_FILE_BYTES:
        raise ConversationSessionError("C2_STORAGE_BOUND")
    return state


class _SessionFile(IdentityMemoryAuthorityRepository):
    def _load_unlocked(self) -> dict[str, Any]:
        if self.path.exists() and self.path.stat().st_size > MAX_FILE_BYTES:
            raise ConversationSessionError("C2_STORAGE_BOUND")
        return super()._load_unlocked()


class ConversationSessionRepository:
    def __init__(self, root: str | Path | None = None, *, now_ms: Any = None) -> None:
        self.root = Path(root).expanduser().resolve(strict=False) if root is not None else default_conversation_root()
        self._now = now_ms or (lambda: int(time.time() * 1000))

    def _file(self, scope: str) -> _SessionFile:
        _text(scope, 256)
        name = sha256(scope.encode()).hexdigest() + ".json"
        return _SessionFile(root=self.root, authority_kind="current", filename=name,
            state_schema=SESSION_SCHEMA, state_contract=SESSION_CONTRACT,
            empty_state_factory=lambda: _empty(scope), state_validator=_validate_state)

    def load(self, scope: str) -> dict[str, Any]:
        try:
            state = self._file(scope).load()
            if state["user_scope_id"] != scope:
                raise ConversationSessionError("C2_SCOPE_MISMATCH")
            return state
        except (OSError, ValueError) as exc:
            raise ConversationSessionError("C2_SESSION_STORAGE_UNAVAILABLE") from exc

    def _write(self, state: dict[str, Any], expected: int) -> dict[str, Any]:
        state["revision"] = expected + 1
        state["updated_at_ms"] = int(self._now())
        state["state_hash"] = state_hash(state)
        try:
            return self._file(state["user_scope_id"]).compare_and_swap_write(state, expected_revision=expected)
        except IdentityMemoryRepositoryError as exc:
            code = "C2_SESSION_REVISION_CONFLICT" if str(exc).startswith("IDENTITY_MEMORY_REVISION_CONFLICT") else "C2_SESSION_WRITE_UNAVAILABLE"
            raise ConversationSessionError(code) from exc
        except OSError as exc:
            raise ConversationSessionError("C2_SESSION_WRITE_UNAVAILABLE") from exc

    @staticmethod
    def _check(state: Mapping[str, Any], session_id: str, revision: int) -> None:
        if state["session_id"] != session_id or state["revision"] != _int(revision):
            raise ConversationSessionError("C2_SESSION_REVISION_CONFLICT")

    def open(self, scope: str, *, owner_id: str, recover_pending: bool = False) -> dict[str, Any]:
        state = self.load(scope)
        if not state["session_id"]:
            state["session_id"], state["created_at_ms"] = _new_id("session"), int(self._now())
            state = self._write(state, state["revision"])
        elif (state["events"] and state["events"][-1]["status"] == "PENDING"
              and (recover_pending or state["events"][-1]["owner_id"] != owner_id)):
            # Called by the sole CA1 Resident owner on recovery, never by a new window owner.
            state["events"][-1]["status"] = "INTERRUPTED"
            state["events"][-1]["failure_code"] = "C2_REQUEST_INTERRUPTED"
            state = self._write(state, state["revision"])
        return state

    def reset(self, scope: str, session_id: str, revision: int) -> dict[str, Any]:
        state = self.load(scope)
        self._check(state, session_id, revision)
        fresh = _empty(scope)
        fresh.update(session_id=_new_id("session"), created_at_ms=int(self._now()))
        return self._write(fresh, revision)

    def clear_token(self, scope: str) -> str:
        try:
            stat = self._file(scope).path.stat()
            return sha256(f"{stat.st_mtime_ns}:{stat.st_size}:{stat.st_ino}".encode()).hexdigest()
        except OSError:
            return ""

    def clear_unreadable(self, scope: str, token: str) -> dict[str, Any]:
        engine = self._file(scope)
        with engine._thread_lock, engine._exclusive_file_lock():
            if not token or token != self.clear_token(scope):
                raise ConversationSessionError("C2_CLEAR_TOKEN_CONFLICT")
            try:
                engine._load_unlocked()
            except (ValueError, OSError):
                fresh = _empty(scope)
                fresh.update(session_id=_new_id("session"), created_at_ms=int(self._now()), revision=1)
                fresh["state_hash"] = state_hash(fresh)
                engine._atomic_write_unlocked(fresh)
                return fresh
            raise ConversationSessionError("C2_CLEAR_REQUIRES_FRESH_SESSION_REVISION")

    def begin(self, scope: str, session_id: str, revision: int, request_id: str, user_text: str, owner_id: str,
              *, client_turn_id: str = "", retry_request_id: str = "") -> dict[str, Any]:
        state = self.load(scope)
        self._check(state, session_id, revision)
        if state["events"] and state["events"][-1]["status"] == "PENDING":
            raise ConversationSessionError("C2_SESSION_BUSY")
        if any(e["request_id"] == request_id for e in state["events"]):
            raise ConversationSessionError("C2_REQUEST_REPLAY")
        _text(user_text, 4000)
        _id(request_id)
        _id(client_turn_id, empty=True)
        _id(retry_request_id, empty=True)
        matches = [e for e in state["events"] if (client_turn_id and e.get("client_turn_id") == client_turn_id)
                   or (retry_request_id and e["request_id"] == retry_request_id)]
        if retry_request_id and not matches:
            raise ConversationSessionError("C2_RETRY_STALE")
        if matches:
            event = matches[-1]
            if event is not state["events"][-1] or event["user_text"] != user_text:
                raise ConversationSessionError("C2_RETRY_STALE")
            if retry_request_id and event["request_id"] != retry_request_id:
                raise ConversationSessionError("C2_RETRY_STALE")
            if client_turn_id and event.get("client_turn_id") and event["client_turn_id"] != client_turn_id:
                raise ConversationSessionError("C2_RETRY_IDENTITY_CONFLICT")
            if event["status"] == "SUCCEEDED":
                raise ConversationSessionError("C2_REQUEST_REPLAY")
            attempts = event.setdefault("attempts", [])
            if len(attempts) >= 16:
                raise ConversationSessionError("C2_RETRY_LIMIT")
            attempts.append({"request_id": event["request_id"], "status": event["status"],
                             "failure_code": event.get("failure_code", "C2_PREVIOUS_FAILURE_UNRECORDED"),
                             **({"assistant_text": event["assistant_text"]} if event["assistant_text"] else {})})
            event.update(request_id=request_id, status="PENDING", provider_id="", model_id="", owner_id=owner_id,
                         client_turn_id=client_turn_id or event.get("client_turn_id", ""), assistant_text="")
            event.pop("failure_code", None)
            event.pop("semantic_receipt", None)
            return self._write(state, revision)
        previous_proposal = state["events"][-1].pop("semantic_proposal",None) if state["events"] else None
        if previous_proposal is not None:
            old = state["events"][-1]
            old["semantic_receipt"]["reason"] = "C2_SEMANTIC_PROPOSAL_SUPERSEDED"
            old["semantic_decision"] = {"proposal_ref":previous_proposal["ref"],"confirmed":False,"at_revision":revision+1,
                "candidate":previous_proposal["candidate"],"reason":"SUPERSEDED"}
        state["sequence"] += 1
        state["events"].append({"request_id": request_id, "sequence": state["sequence"], "status": "PENDING",
            "user_text": user_text, "assistant_text": "", "provider_id": "", "model_id": "", "owner_id": owner_id,
            "at_ms": int(self._now()), "update": None, "client_turn_id": client_turn_id})
        state["events"] = state["events"][-MAX_EVENTS:]
        return self._write(state, revision)

    def finish(self, scope: str, session_id: str, revision: int, request_id: str, *, status: str,
               answer: str = "", provider_id: str = "", model_id: str = "", update: Any = None,
               error_code: str = "", needs_clarification: bool = False, propose_only: bool = False) -> dict[str, Any]:
        state = self.load(scope)
        self._check(state, session_id, revision)
        event = state["events"][-1] if state["events"] else {}
        if event.get("request_id") != request_id or event.get("status") != "PENDING":
            raise ConversationSessionError("C2_PENDING_REQUEST_CONFLICT")
        if status not in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            raise ConversationSessionError("C2_FINISH_STATUS_INVALID")
        candidate,semantic,proposed = {},False,False
        if status == "SUCCEEDED":
            candidate = validate_session_update(update)
            semantic = set(candidate) == {"changes"}
            if semantic and candidate["changes"]:
                # Exact Owner identity/content equality only. Repeating the saved
                # value is not a new agreement or a reason to rewrite provenance.
                # Mixed candidates (including withdrawals) still require review.
                active = {item_target_ref(state, i): i for i in state["items"] if i["status"] != "WITHDRAWN"}
                if all(c["operation"] == "REPLACE" and c["target_ref"] in active
                       and c["content"] == active[c["target_ref"]]["content"] for c in candidate["changes"]):
                    candidate = {"changes": []}
            if not semantic and (candidate["session_id"] != session_id or candidate["base_revision"] != revision):
                raise ConversationSessionError("C2_UPDATE_IDENTITY_CONFLICT")
            event["assistant_text"] = answer
            mutates = bool(candidate["changes"]) or (not semantic and candidate["mode"] == "UPDATE" and candidate["focus"]["operation"] != "KEEP")
            proposed = bool(propose_only and mutates)
            target_state = deepcopy(state) if proposed else state
            if semantic:
                if type(needs_clarification) is not bool or (needs_clarification and candidate["changes"]):
                    raise ConversationSessionError("C2_CLARIFICATION_CONTRACT_INVALID")
                self._apply_semantic(target_state, candidate, event)
            else:
                self._apply(target_state, candidate, event)
            self.project(target_state)  # Validate capacity/targets before offering a proposal.
            if proposed:
                ref = "c2.proposal." + sha256(canonical_json([session_id,request_id,revision+1,candidate]).encode()).hexdigest()[:32]
                event["semantic_proposal"] = {"ref":ref, "candidate":candidate, "recorded_revision":revision+1}
            else:
                event["update"] = candidate
            state["last_successful_revision"] = revision + 1
        elif update is not None or (status == "CANCELLED" and answer):
            raise ConversationSessionError("C2_FAILED_TURN_CANNOT_COMMIT_SEMANTICS")
        if error_code:
            event["failure_code"] = failure_code(error_code)
        event.update(status=status, assistant_text=answer, provider_id=provider_id, model_id=model_id)
        applied = status == "SUCCEEDED" and not proposed and (bool(candidate["changes"]) if semantic else (
            candidate["mode"] == "UPDATE" and bool(candidate["changes"] or candidate["focus"]["operation"] != "KEEP")))
        event["semantic_receipt"] = {"status": ("APPLIED" if applied else "UNCHANGED") if status == "SUCCEEDED" else "REJECTED",
            "reason": ("C2_SEMANTIC_CHANGES_APPLIED" if applied else (
                "C2_CLARIFICATION_REQUIRED" if needs_clarification or candidate.get("mode") == "CLARIFY" else "C2_NO_SEMANTIC_CHANGES"))
                if status == "SUCCEEDED" else failure_code(error_code or "C2_REQUEST_FAILED"),
            "request_id": request_id, "user_source_ref": turn_source_ref(state, event, "user"),
            "base_revision": revision, "committed_revision": revision + 1,
            "change_count": len(candidate["changes"]) if applied else 0,
            "active_items": sum(i["status"] != "WITHDRAWN" for i in state["items"]),
            "withdrawn_items": sum(i["status"] == "WITHDRAWN" for i in state["items"])}
        if status == "SUCCEEDED" and proposed:
            event["semantic_receipt"]["reason"] = "C2_SEMANTIC_CONFIRMATION_REQUIRED"
        # Refuse overflow; never silently drop an active constraint to fit a prompt.
        if status == "SUCCEEDED":
            self.project(state)
        return self._write(state, revision)

    def resolve_proposal(self, scope: str, session_id: str, revision: int, request_id: str,
                         proposal_ref: str, *, confirmed: bool) -> dict[str, Any]:
        """One explicit human decision; no inference, rebasing or target guessing."""
        if type(confirmed) is not bool:
            raise ConversationSessionError("C2_EXPLICIT_SEMANTIC_DECISION_REQUIRED")
        state = self.load(scope)
        self._check(state, session_id, revision)
        event = state["events"][-1] if state["events"] else {}
        proposal = event.get("semantic_proposal", {})
        if (event.get("request_id") != request_id or proposal.get("ref") != proposal_ref
                or not proposal_ref or proposal.get("recorded_revision") != revision):
            raise ConversationSessionError("C2_SEMANTIC_PROPOSAL_STALE")
        candidate = validate_session_update(proposal["candidate"])
        if confirmed:
            if set(candidate) == {"changes"}: self._apply_semantic(state,candidate,event)
            else: self._apply(state,candidate,event)
            event["update"] = candidate
            state["last_successful_revision"] = revision+1
        event.pop("semantic_proposal")
        event["semantic_decision"] = {"proposal_ref":proposal_ref,"confirmed":confirmed,"at_revision":revision+1,
            "candidate":candidate,"reason":"CONFIRMED" if confirmed else "DECLINED"}
        event["semantic_receipt"].update(status="APPLIED" if confirmed else "UNCHANGED",
            reason="C2_SEMANTIC_CHANGES_APPLIED" if confirmed else "C2_SEMANTIC_PROPOSAL_DECLINED",
            base_revision=revision, committed_revision=revision+1, change_count=len(candidate["changes"]) if confirmed else 0,
            active_items=sum(i["status"]!="WITHDRAWN" for i in state["items"]),
            withdrawn_items=sum(i["status"]=="WITHDRAWN" for i in state["items"]))
        self.project(state)
        return self._write(state,revision)

    def proposal_view(self, state: Mapping[str, Any]) -> dict[str, Any] | None:
        event = state["events"][-1] if state["events"] else {}
        proposal = event.get("semantic_proposal")
        if not proposal: return None
        preview = deepcopy(dict(state))
        candidate = proposal["candidate"]
        if set(candidate)=={"changes"}: self._apply_semantic(preview,candidate,preview["events"][-1])
        else: self._apply(preview,candidate,preview["events"][-1])
        before,after = self.active_inventory(state),self.active_inventory(preview)
        old,new = {i["item_id"]:i for i in before},{i["item_id"]:i for i in after}
        effects = [{"operation":"REMOVE" if key not in new else "REPLACE", "topic_title":item["topic_title"],"topic_number":item["topic_number"],
                    "before":item["content"], "after":new[key]["content"] if key in new else ""}
                   for key,item in old.items() if key not in new or item!=new[key]]
        effects += [{"operation":"ADD", "topic_title":item["topic_title"],"topic_number":item["topic_number"], "before":"", "after":item["content"]}
                    for key,item in new.items() if key not in old]
        return {"ref":proposal["ref"], "request_id":event["request_id"], "revision":state["revision"],
                "before":before, "after":after, "effects":effects,
                "topic_changes":[{"title":t["title"],"status":t["status"],"topic_number":n} for n,t in enumerate(preview["topics"],1)
                    if not any(t==old_topic for old_topic in state["topics"])]}

    @staticmethod
    def active_inventory(state: Mapping[str, Any]) -> list[dict[str, Any]]:
        titles = {t["topic_id"]:t["title"] for t in state["topics"]}
        numbers = {t["topic_id"]:n for n,t in enumerate(state["topics"],1)}
        return [{"topic_id":i["topic_id"], "topic_title":titles[i["topic_id"]], "item_id":i["item_id"],
                 "topic_number":numbers[i["topic_id"]],
                 "kind":i["kind"], "scope":i["scope"], "content":i["content"], "source_role":i["source_role"], "status":i["status"]}
                for i in state["items"] if i["status"]!="WITHDRAWN"]

    @staticmethod
    def history_page(state: Mapping[str, Any], *, before_sequence: int | None = None) -> dict[str, Any]:
        """Raw display records are independent of the model's small recent window."""
        if before_sequence is not None:
            _int(before_sequence, 1)
        events = [e for e in state["events"] if before_sequence is None or e["sequence"] < before_sequence]
        page, chars = [], 0
        for event in reversed(events[-HISTORY_PAGE_TURNS:]):
            size = len(event["user_text"]) + len(event["assistant_text"]) + sum(len(a.get("assistant_text", "")) for a in event.get("attempts", []))
            if page and chars + size > MAX_HISTORY_PAGE_CHARS:
                break
            page.insert(0, event)
            chars += size
        messages = []
        for event in page:
            meta = {k: event[k] for k in ("request_id", "sequence", "at_ms", "status")}
            meta["failure_code"] = event.get("failure_code", "")
            meta["semantic_pending"] = bool(event.get("semantic_proposal"))
            meta["semantic_reason"] = event.get("semantic_receipt",{}).get("reason", "")
            messages.append({**meta, "role": "user", "source_ref": turn_source_ref(state,event,"user"), "content": event["user_text"]})
            for attempt in event.get("attempts", []):
                if attempt.get("assistant_text"):
                    prior = {**event, "request_id": attempt["request_id"]}
                    messages.append({**meta, **{k:attempt[k] for k in ("request_id", "status", "failure_code")},
                        "role":"assistant", "source_ref":turn_source_ref(state,prior,"assistant"), "content":attempt["assistant_text"]})
            if event["assistant_text"]:
                messages.append({**meta, "role": "assistant", "source_ref": turn_source_ref(state,event,"assistant"), "content": event["assistant_text"]})
        return {"session_id": state["session_id"], "revision": state["revision"], "messages": messages,
            "before_sequence": before_sequence, "next_before_sequence": page[0]["sequence"] if len(events) > len(page) else None,
            "retained_turns": len(state["events"]), "trimmed_turns": max(0, state["sequence"] - len(state["events"])),
            "page_turns": HISTORY_PAGE_TURNS}

    def _apply_semantic(self, state: dict[str, Any], candidate: dict[str, Any], event: dict[str, Any]) -> None:
        """Bind semantic actions to the exact admitted pre-apply snapshot.

        Reuse existing source admission and mutations. No nearest-target choice,
        latest-version substitution or natural-language routing occurs here.
        """
        topics = {topic_target_ref(state,t):t for t in deepcopy(state["topics"]) if t["status"] == "OPEN"}
        items = {item_target_ref(state,i):i for i in deepcopy(state["items"]) if i["status"] != "WITHDRAWN"}
        user_ref, assistant_ref = (turn_source_ref(state,event,r) for r in ("user", "assistant"))
        bound, changed_topics, withdrawn_topics, touched_items = [], set(), set(), set()
        for action in candidate["changes"]:
            op = action["operation"]
            focus = {"operation":"KEEP", "topic_id":"", "title":"", "source_ref":""}
            changes, topic_withdrawal, item_withdrawal_topic = [], False, ""
            if op == "CREATE_TOPIC":
                focus.update(operation="NEW", title=action["title"], source_ref=user_ref)
            elif op == "ADD" or (op == "WITHDRAW" and action["target_ref"] in topics):
                topic = topics.get(action["target_ref"])
                if topic is None:
                    raise ConversationSessionError("C2_TOPIC_TARGET_REF_NOT_FOUND")
                tid = topic["topic_id"]
                focus.update(operation="SELECT" if op == "ADD" else "WITHDRAW", topic_id=tid, source_ref=user_ref)
                if op == "ADD":
                    if any(i["kind"] == "ASSISTANT_NOTE" or i["scope"] == "TOPIC" for i in action["items"]):
                        changed_topics.add(tid)
                else:
                    if tid in withdrawn_topics:
                        raise ConversationSessionError("C2_DUPLICATE_CHANGE")
                    withdrawn_topics.add(tid)
                    topic_withdrawal = True
            else:
                item = items.get(action["target_ref"])
                if item is None:
                    raise ConversationSessionError("C2_SEMANTIC_TARGET_REF_NOT_FOUND")
                if item["item_id"] in touched_items:
                    raise ConversationSessionError("C2_DUPLICATE_CHANGE")
                touched_items.add(item["item_id"])
                if any(t["topic_id"] == item["topic_id"] for t in topics.values()):
                    focus.update(operation="SELECT", topic_id=item["topic_id"], source_ref=user_ref)
                if item["scope"] == "TOPIC":
                    if op == "REPLACE": changed_topics.add(item["topic_id"])
                    else: item_withdrawal_topic = item["topic_id"]
                changes.append({"operation":op, "item_id":item["item_id"], "expected_version":item["version"],
                    "kind":item["kind"], "scope":item["scope"], "content":action.get("content", ""),
                    "status":"MODEL_INTERPRETED", "source_ref":user_ref})
            if op in {"CREATE_TOPIC", "ADD"}:
                for item in action["items"]:
                    note = item["kind"] == "ASSISTANT_NOTE"
                    changes.append({"operation":"ADD", "target_ref":"NEW", "kind":"CONTEXT" if note else item["kind"],
                        "scope":"TOPIC" if note else item["scope"], "content":item["content"],
                        "status":"TENTATIVE" if note else "MODEL_INTERPRETED", "source_ref":assistant_ref if note else user_ref})
            update = {"session_id":state["session_id"], "base_revision":state["revision"], "mode":"UPDATE", "focus":focus, "changes":changes}
            bound.append((update, topic_withdrawal, item_withdrawal_topic))
        if changed_topics & withdrawn_topics:
            raise ConversationSessionError("C2_SEMANTIC_TARGET_CONFLICT")
        # Topic closure runs last. Session-wide prohibitions survive it; explicit
        # redundant item withdrawals in that closure update each version once.
        for update, _, item_topic in sorted(bound, key=lambda entry:entry[1]):
            if item_topic and item_topic in withdrawn_topics:
                continue
            self._apply(state, update, event)

    def _apply(self, state: dict[str, Any], update: dict[str, Any], event: dict[str, Any]) -> None:
        if update["mode"] != "UPDATE":
            return
        focus = update["focus"]
        def evidence(value: Mapping[str, Any], *, focus: bool = False) -> dict[str, str]:
            if "source_ref" in value:
                ref = value["source_ref"]
                role = next((r for r in ("user", "assistant") if ref == turn_source_ref(state, event, r)), None)
                if role is None:
                    historic = any(ref == turn_source_ref(state, old, r) for old in state["events"] for r in ("user", "assistant"))
                    historic = historic or any(ref == turn_source_ref(state, {**old, "request_id":a["request_id"]}, "assistant")
                        for old in state["events"] for a in old.get("attempts", []) if a.get("assistant_text"))
                    if historic:
                        raise ConversationSessionError("C2_SOURCE_NOT_CURRENT_TURN")
                    raise ConversationSessionError("C2_SOURCE_REF_NOT_FOUND")
                quote = event["user_text" if role == "user" else "assistant_text"][:400]
                if not quote:
                    raise ConversationSessionError("C2_SOURCE_TEXT_UNAVAILABLE")
            else:
                # Legacy payloads remain valid only with exact evidence from the
                # declared CURRENT speaker. Never repair a mismatch by guessing.
                role = "user" if focus else value["source_role"]
                quote = value["source_quote"]
                if not quote or quote not in event["user_text" if role == "user" else "assistant_text"]:
                    raise ConversationSessionError("C2_USER_SOURCE_NOT_FOUND" if role == "user" else "C2_ASSISTANT_SOURCE_NOT_FOUND")
                ref = turn_source_ref(state, event, role)
            if focus and role != "user":
                raise ConversationSessionError("C2_ASSISTANT_CONTEXT_CANNOT_BECOME_USER_CONSTRAINT")
            if not focus:
                _assistant_boundary(role, value)
            return {"source_role": role, "source_quote": quote, "source_turn_id": ref, "source_request_id": event["request_id"]}
        # Resolve every target against the SAME pre-apply snapshot. A selector
        # never means "use whatever version is newest when this is committed".
        frozen = {i["item_id"]:deepcopy(i) for i in state["items"]}
        selectors = {item_target_ref(state, i):i for i in frozen.values() if i["status"] != "WITHDRAWN"}
        bound, seen = [], set()
        for change in update["changes"]:
            source = evidence(change)
            original = None
            if change["operation"] != "ADD":
                if "target_ref" in change:
                    original = selectors.get(change["target_ref"])
                    if original is None:
                        raise ConversationSessionError("C2_ITEM_TARGET_REF_NOT_FOUND")
                    expected = original["version"]
                else:
                    original = frozen.get(change["item_id"])
                    expected = change["expected_version"]
                    if original is None:
                        raise ConversationSessionError("C2_ITEM_TARGET_NOT_FOUND")
                if original["status"] == "WITHDRAWN":
                    raise ConversationSessionError("C2_ITEM_TARGET_WITHDRAWN")
                if original["version"] != expected:
                    raise ConversationSessionError("C2_ITEM_VERSION_CONFLICT")
                if original["scope"] != change["scope"] or original["kind"] != change["kind"]:
                    raise ConversationSessionError("C2_ITEM_KIND_CONFLICT")
                if source["source_role"] == "assistant" and original["source_role"] != "assistant":
                    raise ConversationSessionError("C2_ASSISTANT_CANNOT_REVISE_USER_CONTEXT")
                if original["item_id"] in seen:
                    raise ConversationSessionError("C2_DUPLICATE_CHANGE")
                seen.add(original["item_id"])
            bound.append((change, source, original))
        topic_id = state["focus_topic_id"]
        withdrawn_by_focus = set()
        if focus["operation"] != "KEEP":
            source = evidence(focus, focus=True)
            if focus["operation"] == "NEW":
                if len(state["topics"]) >= MAX_TOPICS:
                    raise ConversationSessionError("C2_TOPIC_BUDGET_EXHAUSTED")
                topic_id = _new_id("topic")
                state["topics"].append({"topic_id": topic_id, "title": _text(focus["title"], 80), "status": "OPEN",
                    **{k:v for k,v in source.items() if k != "source_role"}})
            else:
                topic_id = focus["topic_id"]
                topic = next((t for t in state["topics"] if t["topic_id"] == topic_id), None)
                if topic is None or topic["status"] != "OPEN":
                    raise ConversationSessionError("C2_TOPIC_NOT_OPEN")
                if focus["operation"] == "WITHDRAW":
                    topic["status"] = "WITHDRAWN"
                    for item in state["items"]:
                        if item["topic_id"] == topic_id and item["scope"] == "TOPIC" and item["status"] != "WITHDRAWN":
                            withdrawn_by_focus.add(item["item_id"])
                            item.update(status="WITHDRAWN", supersedes_version=item["version"], version=item["version"] + 1, **source)
        state["focus_topic_id"] = topic_id
        for change, source, original in bound:
            if change["operation"] == "ADD":
                if len(state["items"]) >= MAX_ITEMS:
                    retired = next((i for i in state["items"] if i["status"] == "WITHDRAWN"), None)
                    if retired is not None:
                        state["items"].remove(retired)
                if len(state["items"]) >= MAX_ITEMS:
                    raise ConversationSessionError("C2_ITEM_BUDGET_EXHAUSTED")
                if not topic_id:
                    raise ConversationSessionError("C2_FOCUS_REQUIRED")
                topic = next(t for t in state["topics"] if t["topic_id"] == topic_id)
                if topic["status"] != "OPEN":
                    raise ConversationSessionError("C2_TOPIC_NOT_OPEN")
                state["items"].append({"item_id": _new_id("item"), "topic_id": topic_id,
                    "kind": change["kind"], "scope": change["scope"], "content": change["content"],
                    "status": change["status"], "version": 1, "supersedes_version": 0,
                    **source})
            else:
                if original["item_id"] in withdrawn_by_focus:
                    if change["operation"] == "WITHDRAW":
                        continue  # Same candidate's topic withdrawal already did this once.
                    raise ConversationSessionError("C2_ITEM_TARGET_WITHDRAWN")
                item = next(i for i in state["items"] if i["item_id"] == original["item_id"])
                if item["version"] != original["version"]:
                    raise ConversationSessionError("C2_ITEM_VERSION_CONFLICT")
                item.update(content=change["content"] if change["operation"] == "REPLACE" else item["content"],
                    status=change["status"] if change["operation"] == "REPLACE" else "WITHDRAWN",
                    supersedes_version=item["version"], version=item["version"] + 1,
                    **source)

    @staticmethod
    def project(state: Mapping[str, Any]) -> dict[str, Any]:
        groups = []
        source_groups = []
        for event in state["events"]:
            if event["status"] == "PENDING":
                continue
            group = [{"role": "user", "content": event["user_text"]}]
            refs = [{"role": "user", "source_ref": turn_source_ref(state, event, "user")}]
            if event["status"] == "SUCCEEDED":
                group.append({"role": "assistant", "content": event["assistant_text"]})
                refs.append({"role": "assistant", "source_ref": turn_source_ref(state, event, "assistant")})
            groups.append(group)
            source_groups.append(refs)
        total_messages = sum(len(group) for group in groups)
        recent = []
        recent_refs = []
        chars = 0
        for group, refs in reversed(list(zip(groups, source_groups))):
            size = sum(len(m["content"]) for m in group)
            if len(recent) + len(group) > MAX_RECENT_MESSAGES or chars + size > MAX_RECENT_CHARS:
                break
            recent = group + recent
            recent_refs = refs + recent_refs
            chars += size
        # The caller's current user message has its own final role message.
        context = {"session_id": state["session_id"], "base_revision": state["revision"],
            "recent_message_sources": recent_refs,
              "focus_topic_id": state["focus_topic_id"] if any(t["topic_id"]==state["focus_topic_id"] and t["status"]=="OPEN" for t in state["topics"]) else "",
              "topics": [{k:t[k] for k in ("topic_id","title","status")} for t in state["topics"] if t["status"]=="OPEN"],
              "withdrawn_topics": [{k:t[k] for k in ("topic_id","status")} for t in state["topics"] if t["status"]=="WITHDRAWN"],
              "interpretations": [{k:v for k,v in i.items() if k!="source_quote"} for i in state["items"] if i["status"] != "WITHDRAWN"],
            "withdrawn_interpretations": [{key: i[key] for key in ("item_id", "topic_id", "version", "status", "source_request_id")}
                                         for i in state["items"] if i["status"] == "WITHDRAWN"],
            "interpretation_source": "model_interpretation_of_cited_utterances; assistant_context_is_tentative_never_user_authority",
            "world_fact_authority": False, "execution_authority": False, "long_term_memory_write": False,
            "history_authority": "utterances_only_not_product_facts_or_permission",
              "semantic_admission": "nonempty_proposals_require_explicit_human_confirmation; APPLIED_is_commit_not_semantic_entailment",
              "fact_precedence": "official_Result_Evidence > active_interpretations_by_identity > historical_utterances; never_merge_distinct_active_plans",
            "budget": {"recent_messages": len(recent), "older_messages_not_in_raw_context": total_messages - len(recent),
                       "retained_events": len(state["events"]), "earlier_raw_events_trimmed": max(0, state["sequence"] - len(state["events"])),
                       "max_recent_chars": MAX_RECENT_CHARS, "max_semantic_chars": MAX_CONTEXT_CHARS}}
        for item in context["interpretations"]:
            item["target_ref"] = item_target_ref(state, item)
        for topic in context["topics"]:
            if topic["status"] == "OPEN":
                topic["target_ref"] = topic_target_ref(state, topic)
        if state["events"] and state["events"][-1]["status"] == "PENDING":
            event = state["events"][-1]
            context["current_turn"] = {"sequence": event["sequence"], "request_id": event["request_id"],
                "user_source_ref": turn_source_ref(state, event, "user"),
                "assistant_source_ref": turn_source_ref(state, event, "assistant")}
        if len(canonical_json(context)) > MAX_CONTEXT_CHARS:
            raise ConversationSessionError("C2_CONTEXT_BUDGET_EXHAUSTED")
        return {"context": context, "recent_messages": recent}

    def describe(self, state: Mapping[str, Any]) -> dict[str, Any]:
        try:
            projection = self.project(state)
            budget, context_error = projection["context"]["budget"], ""
        except ConversationSessionError as exc:
            # A semantic budget failure must not prevent reading private raw history.
            projection, budget, context_error = {"recent_messages": []}, {}, failure_code(exc)
        last = state["events"][-1] if state["events"] else {}
        receipt = deepcopy(last.get("semantic_receipt"))
        if receipt is not None and "reason" not in receipt:
            receipt["reason"] = (failure_code(last.get("failure_code") or "C2_REQUEST_FAILED") if receipt["status"] == "REJECTED"
                else "C2_SEMANTIC_CHANGES_APPLIED" if receipt["status"] == "APPLIED"
                else "C2_CLARIFICATION_REQUIRED" if (last.get("update") or {}).get("mode") == "CLARIFY" else "C2_NO_SEMANTIC_CHANGES")
        retry = {key: last.get(key, "") for key in ("request_id", "client_turn_id", "user_text")} if (
            last.get("status") in {"FAILED", "CANCELLED", "INTERRUPTED"}) else None
        return {"supported": True, "available": True, "durable": True, "session_id": state["session_id"],
            "revision": state["revision"], "last_successful_revision": state["last_successful_revision"],
            "restored": bool(state["events"]), "busy": bool(state["events"] and state["events"][-1]["status"] == "PENDING"),
            "recent_messages": projection["recent_messages"], "budget": budget, "context_error": context_error,
            "history_page": self.history_page(state),
            "retry_turn": retry,
            "semantic_proposal": self.proposal_view(state),
            "active_inventory": self.active_inventory(state),
            "semantic_state": {"active_items": sum(i["status"] != "WITHDRAWN" for i in state["items"]),
                "withdrawn_items": sum(i["status"] == "WITHDRAWN" for i in state["items"]),
                "items": deepcopy(state["items"]),
                "last_receipt": receipt,
                "last_semantic_commit_revision": max((e["semantic_receipt"]["committed_revision"] for e in state["events"]
                    if e.get("semantic_receipt", {}).get("status") == "APPLIED"), default=None)},
            "storage_path": str(self._file(state["user_scope_id"]).path), "execution_authority": False,
            "retention": "one_current_session; up_to_128_turns_and_bounded_cited_semantics; explicit_reset_replaces_content",
            "automatic_long_term_memory": False}

    @staticmethod
    def blocks_action(state: Mapping[str, Any], *, fresh_request: bool = False,
                      allow_pending_observation: bool = False) -> bool:
        # Only CA1's separately bound OBSERVATION_REQUEST may pass this fence.
        # Pending semantics never authorize input, and confirmed prohibitions
        # below still apply to read-only observation.
        if not allow_pending_observation and state["events"] and state["events"][-1].get("semantic_proposal"):
            return True
        focus = state["focus_topic_id"]
        if not fresh_request and any(t["topic_id"] == focus and t["status"] == "WITHDRAWN" for t in state["topics"]):
            return True
        return any(i["kind"] == "PROHIBITION" and i["status"] != "WITHDRAWN"
                   and (i["scope"] == "SESSION" or i["topic_id"] == focus) for i in state["items"])
