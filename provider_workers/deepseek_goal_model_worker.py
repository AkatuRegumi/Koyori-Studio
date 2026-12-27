"""DeepSeek Chat Completions adapter; Typed Edit candidates only, no tools.

Uses the existing Worker envelope/result ABI and shared Typed Edit schema builder.
JSON mode is checked locally before schema_complete is attested. No retries.
"""
import json
import os
import re
import sys
import time
import socket
import ssl
from urllib import error, request

_WORKER_STARTED = time.monotonic()
from jsonschema import Draft202012Validator
from ollama_goal_model_worker import (
    WORKER_REQUEST_SCHEMA, BRAIN_AUTHORING_TYPED_EDIT_SCHEMA,
    _brain_authoring_typed_edit_json_schema, _system_instructions,
    _brain_authoring_context, _goal_payload,
)

ENDPOINT = "https://api.deepseek.com"
CONNECTION_SCHEMA = "provider_connection_test_v0_1"


def _connection_event(diagnostics, phase, **facts):
    if diagnostics is None: return
    diagnostics.update(phase=phase, **facts)
    # Connection-only, bounded progress on the existing stderr pipe. No URLs,
    # headers, exception messages, credentials, prompts or response bodies.
    sys.stderr.write("DEEPSEEK_CONNECTION " + json.dumps(diagnostics) + "\n")
    sys.stderr.flush()


def _check_cloud_values(value, *, check_text=True):
    """Reject local identities in authored values; never silently rewrite them.

    The caller's safe projection hides source/resource paths. JSON/string node
    parameters can themselves hold local paths or handles, which this cloud-only
    boundary is explicitly forbidden to upload even after projection selection.
    """
    if isinstance(value, dict):
        if set(value) & {"hwnd", "window_hwnd", "window_handle", "blueprint_path",
            "source_blueprint_path", "memory_repository"} or value.get("schema") == "blueprint_v2":
            raise ValueError("DEEPSEEK_LOCAL_IDENTITY_NOT_FOR_CLOUD")
        for item in value.values(): _check_cloud_values(item, check_text=check_text)
    elif isinstance(value, list):
        for item in value: _check_cloud_values(item, check_text=check_text)
    elif check_text and isinstance(value, str) and re.search(r"[A-Za-z]:[\\/]|\\\\|file://|/(?:home|Users)/|(?i:hwnd)\s*[=:]", value):
        raise ValueError("DEEPSEEK_LOCAL_IDENTITY_NOT_FOR_CLOUD")


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http(path, key, timeout, body=None, *, diagnostics=None):
    req = request.Request(ENDPOINT + path,
        data=None if body is None else json.dumps(body, ensure_ascii=False).encode("utf8"),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="GET" if body is None else "POST")
    proxies = request.getproxies()
    opener = request.build_opener(request.ProxyHandler(proxies), _NoRedirect())
    if diagnostics is not None:
        _connection_event(diagnostics, "https_open", https_proxy_configured=bool(proxies.get("https")))
    opened = time.monotonic()
    with opener.open(req, timeout=timeout) as response:
        _connection_event(diagnostics, "response_read", http_status=response.status,
            https_open_ms=round((time.monotonic() - opened) * 1000, 2))
        reading = time.monotonic()
        raw = response.read(1_048_576)
        _connection_event(diagnostics, "response_decode", response_read_ms=round((time.monotonic() - reading) * 1000, 2))
        return json.loads(raw.decode("utf8"))


def handle(envelope):
    payload = envelope.get("request", {})
    contract = payload.get("response_schema")
    diagnostics = {} if isinstance(contract, dict) and contract.get("schema_id") == CONNECTION_SCHEMA else None
    _connection_event(diagnostics, "worker_ready", worker_ready_ms=round((time.monotonic() - _WORKER_STARTED) * 1000, 2))
    result = {"schema": "constrained_goal_model_provider_result_v0_1", "ok": False,
        "provider_id": envelope.get("provider_id", ""), "model_id": envelope.get("model_id", ""),
        "request_id": payload.get("request_id", ""), "candidate": {}, "candidate_count": 0,
        "finish_reason": "provider_error", "schema_constrained": False, "tool_call_count": 0,
        "direct_execution": False, "side_effect_performed": False, "error_code": "", "detail": ""}
    try:
        settings = envelope.get("settings", {})
        if (envelope.get("schema") != WORKER_REQUEST_SCHEMA
            or envelope.get("provider_id") != "provider.deepseek.api"
            or settings.get("api_base_url") not in {ENDPOINT, ENDPOINT + "/", ENDPOINT + "/v1"}):
            raise ValueError("DEEPSEEK_WORKER_IDENTITY_INVALID")
        key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if not key:
            raise ValueError("DEEPSEEK_API_KEY_MISSING")
        timeout = min(int(payload["timeout_ms"]), int(settings.get("http_timeout_ms", 90000))) / 1000
        contract = payload.get("response_schema", {})
        if contract.get("schema_id") == CONNECTION_SCHEMA:
            data = _http("/models", key, timeout, diagnostics=diagnostics)
            model_ids = [row["id"] for row in data["data"]]
            available = result["model_id"] in model_ids
            result.update(ok=available, finish_reason="connection_test_complete",
                error_code="" if available else "DEEPSEEK_MODEL_UNAVAILABLE",
                detail=json.dumps({"http_status": 200, "model_available": available,
                    "available_model_ids": model_ids}))
            _connection_event(diagnostics, "models_received", http_status=200)
            return result
        if contract.get("schema_id") != BRAIN_AUTHORING_TYPED_EDIT_SCHEMA:
            raise ValueError("DEEPSEEK_TYPED_EDIT_ONLY")
        schema = _brain_authoring_typed_edit_json_schema(contract)
        text, locale = _goal_payload(payload)
        for value in (text, payload.get("authoring_projection", {}), payload.get("repair_context", {})):
            _check_cloud_values(value)
        body = {"model": result["model_id"], "stream": False,
            "thinking": {"type": "disabled"}, "max_tokens": 4096,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": "Return one JSON object. " + _system_instructions(contract, schema)},
                {"role": "user", "content": "Locale: " + locale + "\n" + _brain_authoring_context(payload) + "\nGoal:\n" + text}]}
        data = _http("/chat/completions", key, timeout, body)
        if data.get("model") != result["model_id"]:
            raise ValueError("DEEPSEEK_RESPONSE_MODEL_MISMATCH")
        choices = data.get("choices", [])
        if len(choices) != 1:
            raise ValueError("DEEPSEEK_SINGLE_CHOICE_REQUIRED")
        choice = choices[0]
        result["finish_reason"] = choice.get("finish_reason", "")
        if choice.get("finish_reason") != "stop":
            raise ValueError("DEEPSEEK_RESPONSE_INCOMPLETE")
        message = choice.get("message", {})
        if message.get("tool_calls") or message.get("function_call"):
            result["tool_call_count"] = len(message.get("tool_calls") or []) or 1
            raise ValueError("DEEPSEEK_TOOL_CALL_FORBIDDEN")
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("DEEPSEEK_RESPONSE_EMPTY")
        if key in content:
            raise ValueError("DEEPSEEK_RESPONSE_CONTAINS_CREDENTIAL")
        candidate = json.loads(content)
        if isinstance(candidate, dict):
            result.update(candidate=candidate, candidate_count=1)
        if not Draft202012Validator(schema).is_valid(candidate):
            raise ValueError("DEEPSEEK_TYPED_EDIT_SCHEMA_INVALID")
        result.update(ok=True, candidate=candidate, candidate_count=1,
            finish_reason="schema_complete", schema_constrained=True,
            detail=json.dumps({"http_status": 200, "actual_model": data["model"],
                "api_finish_reason": choice["finish_reason"]}))
    except error.HTTPError as exc:
        result.update(error_code=f"DEEPSEEK_HTTP_{exc.code}", detail=f"HTTP {exc.code}")
        _connection_event(diagnostics, "http_error", http_status=exc.code)
    except TimeoutError:
        result.update(error_code="DEEPSEEK_HTTP_TIMEOUT", detail="HTTP timeout")
    except error.URLError as exc:
        result.update(error_code="DEEPSEEK_HTTP_TIMEOUT" if isinstance(exc.reason, TimeoutError)
            else "DEEPSEEK_DNS_ERROR" if isinstance(exc.reason, socket.gaierror)
            else "DEEPSEEK_TLS_ERROR" if isinstance(exc.reason, ssl.SSLError)
            else "DEEPSEEK_NETWORK_ERROR", detail="HTTP request unavailable")
        _connection_event(diagnostics, "network_error", network_errno=getattr(exc.reason, "errno", None),
            network_winerror=getattr(exc.reason, "winerror", None))
    except ValueError as exc:
        # JSON/validator exceptions may embed model content. Only our fixed codes leave.
        code = str(exc)
        result["error_code"] = code if code.startswith("DEEPSEEK_") and code.replace("_", "").isalnum() else "DEEPSEEK_RESPONSE_INVALID"
    except (KeyError, TypeError, AttributeError):
        result["error_code"] = "DEEPSEEK_RESPONSE_INVALID"
    return result


if __name__ == "__main__":
    try:
        envelope = json.loads(sys.stdin.buffer.read().decode("utf8"))
        result = handle(envelope)
    except (ValueError, AttributeError, TypeError):
        sys.stderr.write("DEEPSEEK_WORKER_REQUEST_INVALID\n")
        raise SystemExit(2)
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
