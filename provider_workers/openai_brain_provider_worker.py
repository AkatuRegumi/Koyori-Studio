"""BE2 worker for OpenAI-compatible multimodal Computer Use candidates."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from urllib import request as urlrequest
from jsonschema import Draft202012Validator

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from computer_use_protocol import SYSTEM_PROMPT, candidate_schema, catalog
    from ollama_brain_provider_worker import (
        COMPANION_BLUEPRINT_DRAFT_PROMPT, COMPANION_TEXT_PROMPT, COMPANION_VISION_PROMPT,
        companion_blueprint_draft_turn, companion_chat_turn, _candidate_schema, _task_plan_contract,
        NoProviderRedirect, WORKER_REQUEST_SCHEMA, WORKER_RESULT_SCHEMA, _bind_trusted_provider_candidate,
        _emit, _loopback_base_url, _validated_sensory_message_parts,
    )
else:
    from provider_workers.computer_use_protocol import SYSTEM_PROMPT, candidate_schema, catalog
    from provider_workers.ollama_brain_provider_worker import (
        COMPANION_BLUEPRINT_DRAFT_PROMPT, COMPANION_TEXT_PROMPT, COMPANION_VISION_PROMPT,
        companion_blueprint_draft_turn, companion_chat_turn, _candidate_schema, _task_plan_contract,
        NoProviderRedirect, WORKER_REQUEST_SCHEMA, WORKER_RESULT_SCHEMA, _bind_trusted_provider_candidate,
        _emit, _loopback_base_url, _validated_sensory_message_parts,
    )

from automation_studio.provider_credentials import (
    OPENAI_COMPATIBLE_CREDENTIALS, OPENAI_PROVIDER, canonical_credential_endpoint,
)


def request_completion(endpoint, payload, *, key=None, timeout=60):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urlrequest.Request(endpoint.rstrip("/") + "/chat/completions",
                             data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    http = urlrequest.build_opener(urlrequest.ProxyHandler({}), NoProviderRedirect())
    with http.open(req, timeout=timeout) as response:
        body = response.read(1024 * 1024 + 1)
    if len(body) > 1024 * 1024:
        raise ValueError("BE2_OPENAI_RESPONSE_TOO_LARGE")
    return json.loads(body)


def main() -> int:
    provider_id = model_id = request_id = detail = ""
    try:
        envelope = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        if not isinstance(envelope, dict) or envelope.get("schema") != WORKER_REQUEST_SCHEMA:
            raise ValueError("BE2_OPENAI_WORKER_REQUEST_INVALID")
        provider_id, model_id = envelope["provider_id"], envelope["model_id"]
        turn, settings = envelope["turn"], envelope["settings"]
        request_id = turn["request_id"]
        desktop = catalog(turn)
        companion = not desktop and companion_chat_turn(turn)
        task_plan = not desktop and not companion and _task_plan_contract(turn) is not None
        if not (desktop or companion or task_plan):
            raise ValueError("BE2_OPENAI_COMPUTER_USE_CATALOG_REQUIRED")
        if task_plan and turn.get("sensory_attachment_count"):
            raise ValueError("BE2_TASK_PLAN_TEXT_ONLY")
        root = settings["api_base_url"]
        scope = envelope["network_scope"]
        if scope != os.environ.get("AUTOMATION_STUDIO_BRAIN_PROVIDER_NETWORK_SCOPE"):
            raise ValueError("BE2_OPENAI_NETWORK_SCOPE_INVALID")
        key = None
        if scope == "LOOPBACK_ONLY":
            root = _loopback_base_url(root)
        elif scope == "OFFICIAL_HTTPS" and provider_id in OPENAI_COMPATIBLE_CREDENTIALS:
            root = canonical_credential_endpoint(provider_id, root)
            key = os.environ.get(OPENAI_COMPATIBLE_CREDENTIALS[provider_id][1])
            if not key:
                raise ValueError("BE2_OPENAI_API_KEY_REQUIRED")
        else:
            raise ValueError("BE2_OPENAI_NETWORK_SCOPE_INVALID")
        descriptors, images = _validated_sensory_message_parts(envelope, turn)
        if (desktop or turn.get("sensory_attachment_count")) and not images:
            raise ValueError("BE2_OPENAI_IMAGE_REQUIRED")
        user = {key: turn[key] for key in ("goal_summary", "constraints", "context")}
        if descriptors:
            user["sensory_attachments"] = descriptors
        user_text = json.dumps(user, ensure_ascii=False, separators=(",", ":"))
        if images:
            parts = [{"type": "text", "text": user_text}]
            parts.extend({"type": "image_url", "image_url": {"url": f"data:{descriptor['media_type']};base64,{image}"}}
                         for descriptor, image in zip(descriptors, images))
        else:
            parts = user_text
        blueprint_draft = companion and companion_blueprint_draft_turn(turn)
        if blueprint_draft and not images:
            draft_payload = next(
                (c.get("payload") for c in turn.get("context", [])
                 if c.get("source_schema") == "companion_blueprint_draft_v1"),
                user,
            )
            parts = json.dumps(draft_payload, ensure_ascii=False, separators=(",", ":"))
        schema = candidate_schema(turn) if desktop else _candidate_schema(turn)
        system_prompt = (
            (COMPANION_BLUEPRINT_DRAFT_PROMPT if blueprint_draft
             else (COMPANION_VISION_PROMPT if images else COMPANION_TEXT_PROMPT))
            if companion else ("Propose a task plan for review using PROPOSE_TASK_PLAN. No tools or execution."
                               if task_plan else SYSTEM_PROMPT)
        )
        payload = {
            "model": model_id, "stream": False,
            "messages": [{"role": "system", "content": system_prompt},
                         {"role": "user", "content": parts}],
            "max_completion_tokens": 4096 if blueprint_draft or task_plan else 1024,
            "response_format": {"type": "json_schema", "json_schema": {
                "name": "companion_turn" if companion else "computer_use_turn", "strict": True, "schema": schema,
            }},
        }
        compatible_cloud = scope == "OFFICIAL_HTTPS" and provider_id != OPENAI_PROVIDER
        if compatible_cloud:
            # The compatible services may not implement OpenAI's strict JSON Schema dialect.
            schema = payload.pop("response_format")["json_schema"]["schema"]
            payload.pop("max_completion_tokens")
            payload["max_tokens"] = 4096 if blueprint_draft or task_plan else 2048
            payload["messages"][0]["content"] += " Return only one JSON object matching this schema: " + json.dumps(schema, separators=(",", ":"))
        elif blueprint_draft or task_plan or (desktop and "mcp_call" in desktop["payload"]["allowed_actions"]):
            # Strict structured output cannot express open node params / tool arguments objects.
            schema = payload["response_format"]["json_schema"]["schema"]
            payload["response_format"] = {"type": "json_object"}
            payload["messages"][0]["content"] += " Return only one JSON object matching this schema: " + json.dumps(schema, separators=(",", ":"))
        response_data = request_completion(root, payload, key=key)
        raw_usage = response_data.get("usage") if isinstance(response_data, dict) else None
        if isinstance(raw_usage, dict):
            usage = {
                key: int(raw_usage[key])
                for key in ("prompt_tokens", "completion_tokens", "total_tokens")
                if isinstance(raw_usage.get(key), int) and not isinstance(raw_usage.get(key), bool) and raw_usage[key] >= 0
            }
            if usage:
                detail = json.dumps({"http_status": 200, "usage": usage})
        choice = response_data["choices"][0]
        message = choice["message"]
        if (choice.get("finish_reason") != "stop" or message.get("refusal") or message.get("tool_calls")
                or message.get("function_call")):
            raise ValueError("BE2_OPENAI_RESPONSE_NOT_CANDIDATE")
        content = message["content"]
        if compatible_cloud and isinstance(content, str):
            content = content.strip()
            if content.startswith("```json\n") and content.endswith("\n```"):
                content = content[8:-4]
        raw = json.loads(content)
        if (not isinstance(raw, dict) or raw.keys() != {"disposition", "summary", "intent", "error_code"}
                or (raw["disposition"] != "CANDIDATE" and raw["intent"] is not None)):
            raise ValueError("BE2_OPENAI_CANDIDATE_INVALID")
        if (companion or task_plan) and not Draft202012Validator(schema).is_valid(raw):
            raise ValueError("BE2_OPENAI_CANDIDATE_INVALID")
        candidate = _bind_trusted_provider_candidate(turn, raw)
        return _emit({"schema": WORKER_RESULT_SCHEMA, "ok": True, "provider_id": provider_id,
                      "model_id": model_id, "request_id": request_id, "candidate": candidate,
                      "error_code": "", "detail": detail})
    except (ValueError, TypeError, OSError, KeyError, IndexError):
        # HTTP failures can include account or endpoint details. No remote body or secret
        # becomes a provider result or a subsequent model instruction.
        return _emit({"schema": WORKER_RESULT_SCHEMA, "ok": False, "provider_id": provider_id,
                      "model_id": model_id, "request_id": request_id, "candidate": None,
                      "error_code": "BE2_OPENAI_CANDIDATE_REJECTED", "detail": detail or "Invalid or unavailable provider response"})


if __name__ == "__main__":
    raise SystemExit(main())
