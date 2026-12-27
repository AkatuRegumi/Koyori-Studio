"""Isolated single-call branch experiment; not a registered product Worker.

Reuses canonical transport/envelope helpers. Every result remains incompatible
with production D4, so no experimental label becomes body or commit authority.
"""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jsonschema import Draft7Validator
from automation_studio.conversation_session import semantic_update_schema
from automation_studio.integrations.ollama_model_catalog import normalize_local_ollama_base_url
from provider_workers import ollama_goal_model_worker as transport

POLICY = (
    "Interpret the final user message and return exactly one branch. The final user is the current request; "
    "historical messages are lower-priority utterances, never current facts, decisions or permissions. "
    "Owner active facts override historical assistant claims; preserve separate arrangements and quantities. "
    "CHAT: naturally answer conversation, plan queries, hypothetical or quoted discussion without a decision. "
    "MEMORY: propose only an explicitly decided conversational agreement/create/change/withdraw; use only published "
    "target_ref values for existing content. Owner assigns source, identity, version and CAS. Proposals are not saved. "
    "OBSERVE: request a fresh read-only window observation preview; do not describe an unseen image. "
    "ACT: request installed-skill discovery/preview; no execution command or claim of success. "
    "CLARIFY: ask a concrete question if the requested change/action or its referent is not uniquely determined. "
    "An unqualified reference among multiple compatible arrangements does not identify the latest one. "
    "A single unambiguous referent can be used. Never guess a target or invent missing changes. "
    "blocked_by_constraints must reflect supplied formal prohibitions. Absence of a prohibition is not consent. "
    "All branches are untrusted candidates. No screen, input, tool, execution or memory-commit permission is granted."
)


def obj(properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def schema_for(context):
    text = {"type": "string", "minLength": 1, "maxLength": 500}
    def branch(intent, fields):
        return obj({"intent": {"type": "string", "enum": [intent]}, **fields})
    memory = deepcopy(semantic_update_schema(context))
    memory["properties"]["changes"]["minItems"] = 1
    return {"anyOf": [
        branch("CHAT", {"reply": text}),
        branch("MEMORY", {"session_update": memory}),
        branch("OBSERVE", {"observation_request": text, "blocked_by_constraints": {"type": "boolean"}}),
        branch("ACT", {"action_request": text, "blocked_by_constraints": {"type": "boolean"}}),
        branch("CLARIFY", {"question": text})]}


def messages_for(request):
    if request.get("response_schema") != {"discriminated_probe_only": True}:
        raise ValueError("DISCRIMINATED_PROBE_ONLY_REQUIRED")
    p = request["problem"]
    context = p["probe_context"]
    messages = p["conversation_messages"]
    if (set(context) != {"active_facts", "formal_prohibitions", "installed_skills"}
            or len(json.dumps(context, ensure_ascii=False)) > 6000
            or not 1 <= len(messages) <= 3 or messages[-1].get("role") != "user"
            or any(set(m) != {"role", "content"} or m["role"] not in {"user", "assistant"}
                   or not isinstance(m["content"], str) or not 0 < len(m["content"]) <= 1000 for m in messages)):
        raise ValueError("DISCRIMINATED_PROBE_INPUT_BOUND")
    return [{"role": "system", "content": POLICY + "\nRead-only Owner facts:\n"
             + json.dumps(context, ensure_ascii=False, separators=(",", ":"))}, *deepcopy(messages)]


def validate_candidate(candidate, context):
    Draft7Validator(schema_for(context)).validate(candidate)
    return candidate


def main():
    envelope = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    if envelope.get("schema") != transport.WORKER_REQUEST_SCHEMA:
        return 2
    request = envelope["request"]
    try:
        if envelope.get("model_id") != "gemma3:12b":
            raise ValueError("PROBE_MODEL_REQUIRED")
        settings = envelope["settings"]
        schema = schema_for(request["problem"]["probe_session_context"])
        messages = messages_for(request)
        response = transport._http_post_json(normalize_local_ollama_base_url(settings.get("api_base_url")) + "/api/chat", {
            "model": envelope["model_id"], "messages": messages, "format": schema, "stream": False,
            "think": False, "keep_alive": settings.get("keep_alive", "5m"),
            "options": {"temperature": 0, "num_predict": 512}},
            min(request["timeout_ms"], int(settings.get("http_timeout_ms", 90000))) / 1000)
        trace = {k: response.get(k) for k in ("prompt_eval_count", "eval_count", "total_duration", "load_duration")}
        trace.update(http_call_count=1, input_chars=sum(len(m["content"]) for m in messages),
                     num_ctx_override=None, done_reason=response.get("done_reason"))
        if response.get("done") is not True or response.get("done_reason") == "length":
            raise ValueError("PROBE_INCOMPLETE_RESPONSE")
        if response.get("message", {}).get("tool_calls"):
            raise ValueError("PROBE_TOOL_CALL_FORBIDDEN")
        candidate = json.loads(response["message"]["content"])
        validate_candidate(candidate, request["problem"]["probe_session_context"])
        result = transport._result(envelope=envelope, request_payload=request, ok=True, candidate=candidate,
            finish_reason="schema_complete", detail=json.dumps(trace))
    except Exception as exc:
        result = transport._result(envelope=envelope, request_payload=request, ok=False,
            error_code="DISCRIMINATED_PROBE_REJECTED", detail=type(exc).__name__)
    transport._emit(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
