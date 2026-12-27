"""DeepSeek BE2/BE0 adapter. Advisory Brain candidates, never Typed Edit patches."""
import json
from hashlib import sha256
from itertools import islice
import os
import sys
from urllib import error
from jsonschema import Draft202012Validator

from computer_use_protocol import OBSERVATION_SCHEMA, SYSTEM_PROMPT, candidate_schema, catalog
from ollama_brain_provider_worker import (
    COMPANION_BLUEPRINT_DRAFT_PROMPT, COMPANION_VISION_PROMPT,
    companion_blueprint_draft_turn, companion_vision_turn,
    _candidate_schema, _bind_trusted_provider_candidate, _task_plan_contract, _validated_sensory_message_parts,
)
from deepseek_goal_model_worker import _http, _check_cloud_values

_IDENTITY_FIELDS = frozenset({"request_id", "session_id", "turn_id", "goal_ref", "context_digest",
    "subject_ref", "candidate_ref", "evidence_refs", "constraint_refs", "capability_handle"})
_PROTOCOL_FIELDS = frozenset({"schema", "intent", "intent_kind", "disposition", "error_code"})


def _vision_messages(envelope, turn, schema, prompt):
    descriptors, images = _validated_sensory_message_parts(envelope, turn)
    if not images or any(item["kind"] != "IMAGE_FRAME" for item in descriptors):
        raise ValueError("BE2_DEEPSEEK_IMAGE_FRAME_REQUIRED")
    user = {field: turn[field] for field in ("goal_summary", "constraints", "context")}
    user["sensory_attachments"] = descriptors
    _check_cloud_values({field: user[field] for field in ("goal_summary", "constraints", "sensory_attachments")})
    # Titles and display names in the consented desktop observation are free text.
    # Structural local identity keys remain forbidden throughout that projection.
    for item in user["context"]:
        _check_cloud_values(item, check_text=item.get("source_schema") != OBSERVATION_SCHEMA)
    content = [{"type": "text", "text": json.dumps(user, ensure_ascii=False)}]
    content.extend({"type": "image_url", "image_url": {"url": f"data:{item['media_type']};base64,{image}"}}
                   for item, image in zip(descriptors, images))
    return [
        {"role": "system", "content": prompt + " Return one JSON object matching: " + json.dumps(schema)},
        {"role": "user", "content": content},
    ]


def _task_plan_response_schema(contract):
    """B3 model writes semantics only; the original BE0 envelope stays local."""
    return {"type": "object", "additionalProperties": False,
        "required": ["summary", "confidence", "plan"], "properties": {
            "summary": {"type": "string", "minLength": 1, "maxLength": 2000},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "plan": {"anyOf": [contract["payload"]["arguments_schema"], {"type": "null"}]}}}


def _task_plan_messages(turn, contract, schema):
    payload = contract["payload"]
    fields = ("local_ref", "kind", "parent_ref", "title", "description", "dependencies", "completion", "skill_binding")
    current = next((c["payload"] for c in turn.get("context", [])
        if c.get("source_schema") == "koyori_task_plan_v1"), None)
    context = {"goal": turn["goal_summary"], "mode": payload["mode"],
        "approved_skills": payload["approved_skill_choices"], "scene_path_catalog": payload["scene_path_catalog"],
        "rules": payload["rules"], "current_plan": None}
    if current is not None:
        context["current_plan"] = {"goal": current["goal"],
            "items": [{k: row[k] for k in fields if k in row} for row in current["items"]]}
        context["current_plan_partial"] = bool(current["omitted_items"] or
            any(row["omitted_dependencies"] for row in current["items"]))
    example = {"summary": "Draft for human review", "confidence": 0.5, "plan": {
        "goal": {"title": "User goal", "description": "", "completion": {"kind": "MANUAL_REVIEW"}},
        "items": [{"local_ref": "phase", "kind": "MILESTONE", "parent_ref": "", "title": "Phase",
            "description": "", "dependencies": [], "completion": {"kind": "MANUAL_REVIEW"}}],
        "explanation": "Stages to review", "uncertainties": []}}
    return [{"role": "system", "content":
        "Propose a task-plan draft for human editing and review, not execution. Return only one JSON object with "
        "exactly summary, confidence and plan. Use plan=null when you cannot offer a plan; do not claim success. "
        "Use only supplied skill references; unknown game mechanics or observations belong in uncertainties. "
        "Koyori adds all transport identities and routing locally. No tools, input instructions or hidden reasoning. "
        "Schema: " + json.dumps(schema, separators=(",", ":")) +
        " Format example only (use the user's actual goal, not this example's content): " + json.dumps(example)},
        {"role": "user", "content": json.dumps(context, ensure_ascii=False, separators=(",", ":"))}]


def _task_plan_semantic_candidate(candidate):
    """Decode an already schema-validated model object into the existing ABI."""
    plan = candidate["plan"]
    return {"disposition": "CANDIDATE" if plan is not None else "NO_ACTION", "summary": candidate["summary"],
        "error_code": "", "intent": None if plan is None else {
            "intent_kind": "PROPOSE_TASK_PLAN", "summary": candidate["summary"], "capability_handle": "",
            "confidence": candidate["confidence"], "arguments": plan}}


def _blueprint_draft_response_schema(canonical_schema):
    """Companion blueprint drafting writes semantics only; the BE0 envelope stays local."""
    blueprint_schema = canonical_schema["properties"]["intent"]["properties"]["arguments"]["properties"]["blueprint"]
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["summary", "blueprint"],
        "properties": {
            "summary": {"type": "string", "minLength": 1, "maxLength": 2000},
            "blueprint": blueprint_schema,
        },
    }


def _blueprint_draft_messages(turn, schema):
    draft_payload = next(
        (c.get("payload") for c in turn.get("context", [])
         if c.get("source_schema") == "companion_blueprint_draft_v1"),
        {},
    )
    example = {
        "summary": "简短中文说明",
        "blueprint": {
            "name": "示例流程",
            "file_slug": "example_flow",
            "triggers": ["示例流程", "跑一下示例"],
            "description": "一句话说明",
            "entry_node": "start",
            "nodes": [
                {"id": "start", "spec": "core.start"},
                {"id": "step_1", "spec": "core.log", "params": {"message": "ok"}},
            ],
            "edges": [
                {"id": "e1", "kind": "exec", "src_node": "start", "src_port": "success",
                 "dst_node": "step_1", "dst_port": "exec_in"},
            ],
        },
    }
    return [
        {"role": "system", "content":
            "Draft one Blueprint v2 proposal for human review only (never execute or claim real input). "
            "Return ONLY one JSON object with exactly two top-level keys: summary and blueprint. "
            "Use only supplied tools and port names. Provide concise Chinese name, ASCII snake_case file_slug, "
            "and 2-4 Chinese trigger phrases in triggers. Koyori binds all BE0 routing locally. "
            "Schema: " + json.dumps(schema, separators=(",", ":"))
            + " Format example only (use the user's actual instruction): "
            + json.dumps(example, ensure_ascii=False, separators=(",", ":"))},
        {"role": "user", "content": json.dumps(draft_payload, ensure_ascii=False, separators=(",", ":"))},
    ]


def _blueprint_draft_semantic_candidate(candidate):
    """Wrap the flat blueprint draft into the strict BE0 RESPOND envelope locally."""
    return {
        "disposition": "CANDIDATE",
        "summary": candidate["summary"],
        "error_code": "",
        "intent": {
            "intent_kind": "RESPOND",
            "summary": candidate["summary"],
            "capability_handle": "",
            "confidence": 0.9,
            "arguments": {"blueprint": candidate["blueprint"]},
        },
    }


def _schema_errors(schema, candidate):
    """Bounded schema-only diagnostics: no instance values or error.message."""
    errors = list(Draft202012Validator(schema).iter_errors(candidate))
    if not errors:
        return []
    rows = []
    for err in errors:
        if list(err.path) == ["plan"] and err.validator == "anyOf" and candidate.get("plan") is not None:
            branch = schema["properties"]["plan"]["anyOf"][0]
            rows.extend((["plan", *e.path], e) for e in Draft202012Validator(branch).iter_errors(candidate["plan"]))
            continue
        if list(err.path) == ["intent"] and err.validator == "anyOf" and isinstance(candidate.get("intent"), dict):
            kind = candidate["intent"].get("intent_kind")
            branch = next((b for b in schema["properties"]["intent"]["anyOf"]
                if kind in b.get("properties", {}).get("intent_kind", {}).get("enum", [])), None)
            if branch is not None:
                for sub in Draft202012Validator(branch).iter_errors(candidate["intent"]):
                    args = candidate["intent"].get("arguments")
                    if list(sub.path) == ["arguments"] and sub.validator == "anyOf" and isinstance(args, dict):
                        action = args.get("action")
                        arg_branch = next((b for b in branch["properties"]["arguments"].get("anyOf", ())
                            if action in b.get("properties", {}).get("action", {}).get("enum", [])), None)
                        if arg_branch is not None:
                            rows.extend((["intent", "arguments", *e.path], e)
                                        for e in Draft202012Validator(arg_branch).iter_errors(args))
                            continue
                    rows.append((["intent", *sub.path], sub))
                continue
        rows.append((list(err.path), err))
    diagnostics = []
    for path, err in islice(rows, 3):
        json_path = "$" + "".join(f"[{p}]" if isinstance(p, int) else "." + p for p in path)
        row = {"json_path": json_path[:160], "validator": err.validator, "category": "SCHEMA_VALIDATION"}
        value = err.validator_value
        if err.validator == "required" and isinstance(err.instance, dict):
            row["missing_fields"] = [k[:48] for k in value if k not in err.instance][:6]
        elif isinstance(value, (str, int, float, bool)):
            row["constraint"] = value[:96] if isinstance(value, str) else value
        elif err.validator == "enum":
            row["allowed_value_count"] = len(value)
        if err.validator == "additionalProperties" and isinstance(err.instance, dict):
            extras = set(err.instance) - set(err.schema.get("properties", {}))
            row["extra_property_categories"] = {
                "known_identity_fields": sorted(extras & _IDENTITY_FIELDS),
                "known_protocol_fields": sorted(extras & _PROTOCOL_FIELDS),
                "unknown_property_count": len(extras - _IDENTITY_FIELDS - _PROTOCOL_FIELDS)}
        diagnostics.append(row)
    return diagnostics


def handle(envelope):
    turn = envelope.get("turn", {})
    result = {"schema": "brain_provider_worker_result_v0_1", "ok": False,
        "provider_id": envelope.get("provider_id", ""), "model_id": envelope.get("model_id", ""),
        "request_id": turn.get("request_id", ""), "candidate": None, "error_code": "", "detail": ""}
    try:
        if (envelope.get("schema") != "brain_provider_worker_request_v0_1"
            or envelope.get("network_scope") != "OFFICIAL_HTTPS"
            or result["provider_id"] != "provider.deepseek.api"):
            raise ValueError("BE2_DEEPSEEK_ENVELOPE_INVALID")
        key = os.environ.get("DEEPSEEK_API_KEY")
        if not key:
            raise ValueError("BE2_DEEPSEEK_CREDENTIAL_UNAVAILABLE")
        settings = envelope.get("settings", {})
        if settings.get("api_base_url") != "https://api.deepseek.com":
            raise ValueError("BE2_DEEPSEEK_ENDPOINT_NOT_APPROVED")
        computer_use = catalog(turn) is not None
        vision = computer_use or companion_vision_turn(turn)
        plan_contract = None
        blueprint_draft = companion_blueprint_draft_turn(turn)
        if vision:
            if result["model_id"] != "deepseek-flash":
                raise ValueError("BE2_DEEPSEEK_VISION_MODEL_NOT_APPROVED")
            schema = candidate_schema(turn) if computer_use else _candidate_schema(turn)
            prompt = SYSTEM_PROMPT if computer_use else (
                COMPANION_BLUEPRINT_DRAFT_PROMPT if blueprint_draft else COMPANION_VISION_PROMPT
            )
            messages = _vision_messages(envelope, turn, schema, prompt)
        else:
            _check_cloud_values(turn)
            canonical_schema = _candidate_schema(turn)
            plan_contract = _task_plan_contract(turn)
            if plan_contract:
                schema = _task_plan_response_schema(plan_contract)
                messages = _task_plan_messages(turn, plan_contract, schema)
            elif blueprint_draft:
                schema = _blueprint_draft_response_schema(canonical_schema)
                messages = _blueprint_draft_messages(turn, schema)
            else:
                schema = canonical_schema
                messages = [
                    {"role": "system", "content": "Return one JSON object satisfying this schema: "
                        + json.dumps(schema, separators=(",", ":"))
                        + ". You propose an unadmitted Brain intent only. Respect the current request constraints and available routes. "
                        "Use only supplied evidence and capability identities. Do not invent execution, input or memory authority. "
                        "No tools or hidden reasoning transcript. Do not return a Typed Edit patch."},
                    {"role": "user", "content": json.dumps(turn, ensure_ascii=False, separators=(",", ":"))}]
        thinking = computer_use and catalog(turn)["payload"].get("deepseek_thinking") is True
        body = {"model": result["model_id"], "stream": False,
            "thinking": {"type": "enabled" if thinking else "disabled"},
            "max_tokens": 4096 if (thinking or blueprint_draft) else 2048,
            "response_format": {"type": "json_object"}, "messages": messages}
        data = _http("/chat/completions", key, min(int(settings.get("http_timeout_ms", 90000)), 90000) / 1000, body)
        usage_info = {}
        raw_usage = data.get("usage")
        if isinstance(raw_usage, dict):
            usage = {
                key: int(raw_usage[key])
                for key in ("prompt_tokens", "completion_tokens", "total_tokens", "prompt_cache_hit_tokens")
                if isinstance(raw_usage.get(key), int) and not isinstance(raw_usage.get(key), bool) and raw_usage[key] >= 0
            }
            if usage:
                usage_info["usage"] = usage
                result["detail"] = json.dumps(usage_info)
        model_matches = data.get("model") == result["model_id"]
        if vision:
            model_matches = model_matches or data.get("model") == "deepseek-v4.1-flash-1017"
        if not model_matches or len(data.get("choices", [])) != 1:
            raise ValueError("BE2_DEEPSEEK_RESPONSE_IDENTITY_INVALID")
        choice = data["choices"][0]
        if (choice.get("finish_reason") != "stop" or choice["message"].get("tool_calls")
             or choice["message"].get("function_call") or (vision and choice["message"].get("refusal"))):
            raise ValueError("BE2_DEEPSEEK_RESPONSE_INCOMPLETE")
        content = choice["message"]["content"]
        if key in content:
            raise ValueError("BE2_DEEPSEEK_RESPONSE_CONTAINS_CREDENTIAL")
        if vision or blueprint_draft:
            content = content.strip()
            if content.startswith("```json\n") and content.endswith("\n```"):
                content = content[8:-4]
            elif content.startswith("```\n") and content.endswith("\n```"):
                content = content[4:-4]
        candidate = json.loads(content)
        errors = _schema_errors(schema, candidate)
        if errors:
            result.update(error_code="BE2_DEEPSEEK_CANDIDATE_SCHEMA_INVALID", detail=json.dumps({
                "schema": "brain_provider_schema_failure_v1",
                "actual_model": data["model"], "api_finish_reason": choice["finish_reason"],
                "max_tokens": body["max_tokens"], "content_sha256": sha256(content.encode("utf8")).hexdigest(),
                "errors": errors, **usage_info}, ensure_ascii=True, separators=(",", ":")))
            return result
        if computer_use and (candidate["intent"] is not None) != (candidate["disposition"] == "CANDIDATE"):
            raise ValueError("BE2_DEEPSEEK_CANDIDATE_DISPOSITION_INVALID")
        if plan_contract:
            candidate = _task_plan_semantic_candidate(candidate)
            if _schema_errors(canonical_schema, candidate):
                raise ValueError("BE2_DEEPSEEK_TASK_PLAN_NORMALIZATION_INVALID")
        elif blueprint_draft and not vision:
            candidate = _blueprint_draft_semantic_candidate(candidate)
            if _schema_errors(canonical_schema, candidate):
                raise ValueError("BE2_DEEPSEEK_BLUEPRINT_DRAFT_NORMALIZATION_INVALID")
        detail_payload = {"http_status": 200, "actual_model": data["model"], "api_finish_reason": "stop"}
        detail_payload.update(usage_info)
        result.update(ok=True, candidate=_bind_trusted_provider_candidate(turn, candidate),
            detail=json.dumps(detail_payload))
    except error.HTTPError as exc:
        result.update(error_code=f"BE2_DEEPSEEK_HTTP_{exc.code}", detail=f"HTTP {exc.code}")
    except (TimeoutError, error.URLError):
        result["error_code"] = "BE2_DEEPSEEK_NETWORK_OR_TIMEOUT"
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        code = str(exc)
        result["error_code"] = code if code.startswith(("BE2_DEEPSEEK_", "DEEPSEEK_")) and code.replace("_", "").isalnum() else "BE2_DEEPSEEK_RESPONSE_INVALID"
    return result


if __name__ == "__main__":
    result = handle(json.loads(sys.stdin.buffer.read().decode("utf-8")))
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
