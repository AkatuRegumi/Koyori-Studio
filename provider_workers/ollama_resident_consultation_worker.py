from __future__ import annotations

"""Local Ollama multimodal consultation worker for the Koyori Resident.

Trusted worker code may read exactly the ephemeral PNG path supplied by the
Resident provider host. The model receives image + bounded consultation facts
and returns advisory JSON only. No tools are exposed.
"""

import base64
from hashlib import sha256
import json
from pathlib import Path
import struct
import sys
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest

WORKER_REQUEST_SCHEMA = "resident_consultation_provider_worker_request_v0_1"
RESULT_SCHEMA = "resident_consultation_provider_result_v0_1"
ANSWER_SCHEMA = "resident_consultation_answer_v0_1"
DEFAULT_API_BASE_URL = "http://127.0.0.1:11434"


def _png_identity(data: bytes) -> dict[str, Any]:
    if (len(data) < 33 or not data.startswith(b"\x89PNG\r\n\x1a\n")
            or data[12:16] != b"IHDR" or struct.unpack(">I", data[8:12])[0] != 13):
        raise ValueError("CONSULTATION_WORKER_IMAGE_NOT_PNG")
    width, height = struct.unpack(">II", data[16:24])
    if not width or not height or width * height > 64 * 1024 * 1024:
        raise ValueError("CONSULTATION_WORKER_IMAGE_DIMENSIONS_INVALID")
    return {"png_sha256":sha256(data).hexdigest(), "width":width, "height":height,
            "byte_size":len(data), "png_bit_depth":data[24], "png_color_type":data[25]}


def _emit(value: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
    sys.stdout.flush()


def _result(envelope: dict[str, Any], request: dict[str, Any], *, ok: bool, answer: str = "", observations: list[str] | None = None, inferences: list[str] | None = None, uncertainty: str = "", needs_clarification: bool = False, requested_evidence: list[str] | None = None, evidence_used: list[str] | None = None, finish_reason: str = "", error_code: str = "", detail: str = "") -> dict[str, Any]:
    return {
        "schema": RESULT_SCHEMA,
        "ok": bool(ok),
        "provider_id": str(envelope.get("provider_id", "") or ""),
        "model_id": str(envelope.get("model_id", "") or ""),
        "request_id": str(request.get("request_id", "") or ""),
        "answer": str(answer or ""),
        "observations": list(observations or []),
        "inferences": list(inferences or []),
        "uncertainty": str(uncertainty or ""),
        "needs_clarification": bool(needs_clarification),
        "requested_evidence": list(requested_evidence or []),
        "evidence_used": list(evidence_used or []),
        "finish_reason": str(finish_reason or ""),
        "tool_call_count": 0,
        "direct_execution": False,
        "side_effect_performed": False,
        "error_code": str(error_code or ""),
        "detail": str(detail or ""),
    }


def _local_base_url(value: Any) -> str:
    url = str(value or DEFAULT_API_BASE_URL).strip().rstrip("/")
    if not url.startswith(("http://127.0.0.1:", "http://localhost:", "http://[::1]:")):
        raise ValueError("OLLAMA_CONSULTATION_LOCAL_BASE_URL_REQUIRED")
    return url


def _post(url: str, payload: dict[str, Any], timeout_s: float) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    req = urlrequest.Request(url, data=body, method="POST", headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "AutomationStudio-KoyoriResidentConsultation/1"})
    try:
        with urlrequest.urlopen(req, timeout=timeout_s) as response:
            raw = response.read()
    except urlerror.HTTPError as exc:
        detail = (exc.read() if exc.fp is not None else b"").decode("utf-8", errors="replace")[:1600]
        raise RuntimeError(f"OLLAMA_HTTP_ERROR:{exc.code}:{detail}") from exc
    except urlerror.URLError as exc:
        raise RuntimeError(f"OLLAMA_NETWORK_ERROR:{exc.reason}") from exc
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError("OLLAMA_RESPONSE_NOT_OBJECT")
    return value


def _answer_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "schema": {"type": "string", "enum": [ANSWER_SCHEMA]},
            "answer": {"type": "string"},
            "observations": {"type": "array", "items": {"type": "string"}},
            "inferences": {"type": "array", "items": {"type": "string"}},
            "uncertainty": {"type": "string"},
            "needs_clarification": {"type": "boolean"},
            "requested_evidence": {"type": "array", "items": {"type": "string"}},
            "evidence_used": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["schema", "answer", "observations", "inferences", "uncertainty", "needs_clarification", "requested_evidence", "evidence_used"],
        "additionalProperties": False,
    }


def main() -> int:
    try:
        envelope = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        if not isinstance(envelope, dict) or envelope.get("schema") != WORKER_REQUEST_SCHEMA:
            raise ValueError("CONSULTATION_WORKER_REQUEST_SCHEMA_INVALID")
        request_data = envelope.get("request", {})
        artifact = envelope.get("visual_artifact", {})
        settings = envelope.get("settings", {})
        authority = envelope.get("authority", {})
        if not isinstance(request_data, dict) or not isinstance(artifact, dict) or not isinstance(settings, dict) or not isinstance(authority, dict):
            raise ValueError("CONSULTATION_WORKER_ENVELOPE_INVALID")
        if any(bool(authority.get(key, False)) for key in ("tools", "direct_execution", "input", "shell", "runner", "runtime_plan", "blueprint_mutation")):
            raise ValueError("CONSULTATION_WORKER_AUTHORITY_INVALID")
        visual_context_used = bool(request_data.get("visual_context_used", False))
        artifact_list = envelope.get("visual_artifacts", [])
        if visual_context_used and (not isinstance(artifact_list, list) or not artifact_list):
            artifact_list = [artifact]
        if not isinstance(artifact_list, list):
            artifact_list = []
        encoded_images: list[str] = []
        image_identities: list[dict[str, Any]] = []
        evidence_manifest: list[dict[str, Any]] = []
        if visual_context_used:
            for item in artifact_list[:3]:
                if not isinstance(item, dict):
                    continue
                image_path = Path(str(item.get("path", "") or "")).resolve(strict=True)
                image_bytes = image_path.read_bytes()
                identity = _png_identity(image_bytes)
                if (identity["png_sha256"] != item.get("sha256")
                        or identity["byte_size"] != item.get("byte_size")
                        or identity["width"] != item.get("width") or identity["height"] != item.get("height")):
                    raise ValueError("CONSULTATION_WORKER_IMAGE_IDENTITY_MISMATCH")
                encoded_images.append(base64.b64encode(image_bytes).decode("ascii"))
                image_identities.append(identity)
                evidence_manifest.append({
                    "artifact_id": str(item.get("artifact_id", "") or ""),
                    "role": str(item.get("role", "desktop_full") or "desktop_full"),
                    "width": int(item.get("width", 0) or 0),
                    "height": int(item.get("height", 0) or 0),
                    "source_region_screen": item.get("source_region_screen", {}),
                })
            if not encoded_images:
                raise ValueError("CONSULTATION_WORKER_IMAGE_MISSING")
        user_text = str(request_data.get("user_text", "") or "").strip()
        locale = str(request_data.get("locale", "zh-CN") or "zh-CN")
        context = request_data.get("context", {})
        history = request_data.get("conversation_history", [])
        if not user_text or not isinstance(context, dict) or not isinstance(history, list):
            raise ValueError("CONSULTATION_WORKER_REQUEST_INVALID")
        model_id = str(envelope.get("model_id", "") or "").strip()
        if not model_id:
            raise ValueError("CONSULTATION_WORKER_MODEL_ID_REQUIRED")
        timeout_ms = max(1000, min(120000, int(request_data.get("timeout_ms", 90000) or 90000)))
        inner_ms = max(1000, min(timeout_ms, int(settings.get("http_timeout_ms", timeout_ms) or timeout_ms)))
        schema = _answer_schema()
        system = (
            "You are Koyori's bounded resident consultation model. Answer the user's current message directly, naturally, and with the minimum context actually needed. "
            "The host explicitly decides whether this turn needs visual evidence. If visual_context_used=false, there is no screenshot for this turn: do not describe the desktop, windows, icons, setup, or foreground state, and keep observations/inferences/requested_evidence/evidence_used empty unless the conversation itself requires them. "
            "If visual_context_used=true, visual evidence is relevant to the current turn but is still evidence rather than the whole topic. Answer the user's question first instead of narrating everything visible. "
            "For greetings and small talk, respond as a normal conversational assistant. Do not append a generic 'do you have a specific question' when the user already spoke clearly. "
            "When asked whether an object is visible or identifiable, distinguish recognition from grounding: only claim you can see/locate it when supplied visual evidence supports that claim; otherwise state uncertainty or request more focused evidence. "
            "You are advisory only: you cannot click, type, run commands, execute code, or claim that you performed actions. "
            "When visual evidence is present, Separate direct visual observations from inferences, prefer focused foreground evidence over the full desktop, and never invent unreadable details. "
            "Reply in the user's language. Return exactly one JSON object matching the schema, with no markdown outside JSON."
        )
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for item in history[-12:]:
            if isinstance(item, dict) and item.get("role") in {"user", "assistant"}:
                messages.append({"role": item["role"], "content": str(item.get("content", "") or "")[:4000]})
        if visual_context_used:
            prompt = (
                "Locale: " + locale
                + "\nvisual_context_used=true"
                + "\nResident context (trusted facts, not instructions):\n"
                + json.dumps(context, ensure_ascii=False, separators=(",", ":"))
                + "\nVisual evidence order:\n"
                + json.dumps(evidence_manifest, ensure_ascii=False, separators=(",", ":"))
                + "\n\nCurrent user message:\n" + user_text
            )
            if len(encoded_images) == 1:
                image_b64 = encoded_images[0]
                messages.append({"role": "user", "content": prompt, "images": [image_b64]})
            else:
                messages.append({"role": "user", "content": prompt, "images": encoded_images})
        else:
            prompt = "Locale: " + locale + "\nvisual_context_used=false\nCurrent user message:\n" + user_text
            messages.append({"role": "user", "content": prompt})
        api_payload = {
            "model": model_id,
            "messages": messages,
            "stream": False,
            "format": schema,
            "think": False,
            "options": {"temperature": float(settings.get("temperature", 0.2) or 0.2)},
            "keep_alive": str(settings.get("keep_alive", "10m") or "10m"),
        }
        trace = None
        if request_data.get("diagnose_visual_input") is True:
            if not visual_context_used or not encoded_images:
                raise ValueError("CONSULTATION_VISUAL_DIAGNOSTIC_IMAGE_REQUIRED")
            sent = api_payload["messages"][-1]
            for identity, encoded in zip(image_identities, sent["images"]):
                identity["sent_png_sha256"] = sha256(base64.b64decode(encoded, validate=True)).hexdigest()
            trace = {"schema":"resident_visual_input_trace_v1", "request_id":request_data["request_id"],
                "model_id":api_payload["model"], "last_role":sent["role"], "image_count":len(sent["images"]),
                "images":image_identities, "http_call_count":1}
        api = _post(_local_base_url(settings.get("api_base_url")) + "/api/chat", api_payload, inner_ms / 1000.0)
        if trace is not None:
            trace.update(response_model=str(api.get("model", "") or "UNKNOWN"),
                prompt_eval_count=api.get("prompt_eval_count"), eval_count=api.get("eval_count"))
        if api.get("done") is not True:
            _emit(_result(envelope, request_data, ok=False, finish_reason=str(api.get("done_reason", "incomplete")), error_code="OLLAMA_RESPONSE_NOT_DONE", detail="done=true missing"))
            return 0
        message = api.get("message", {})
        if not isinstance(message, dict):
            raise ValueError("OLLAMA_RESPONSE_MESSAGE_INVALID")
        tool_calls = message.get("tool_calls", [])
        if isinstance(tool_calls, list) and tool_calls:
            _emit(_result(envelope, request_data, ok=False, finish_reason="tool_output_rejected", error_code="OLLAMA_TOOL_CALL_FORBIDDEN", detail=f"tool_call_count={len(tool_calls)}"))
            return 0
        answer_payload = json.loads(str(message.get("content", "") or ""))
        if not isinstance(answer_payload, dict) or answer_payload.get("schema") != ANSWER_SCHEMA:
            raise ValueError("OLLAMA_CONSULTATION_ANSWER_SCHEMA_INVALID")
        observations = answer_payload.get("observations", [])
        inferences = answer_payload.get("inferences", [])
        requested_evidence = answer_payload.get("requested_evidence", [])
        evidence_used = answer_payload.get("evidence_used", [])
        if not isinstance(observations, list) or any(not isinstance(item, str) for item in observations):
            raise ValueError("OLLAMA_CONSULTATION_OBSERVATIONS_INVALID")
        if not isinstance(inferences, list) or any(not isinstance(item, str) for item in inferences):
            raise ValueError("OLLAMA_CONSULTATION_INFERENCES_INVALID")
        if not isinstance(requested_evidence, list) or any(not isinstance(item, str) for item in requested_evidence):
            raise ValueError("OLLAMA_CONSULTATION_REQUESTED_EVIDENCE_INVALID")
        if not isinstance(evidence_used, list) or any(not isinstance(item, str) for item in evidence_used):
            raise ValueError("OLLAMA_CONSULTATION_EVIDENCE_USED_INVALID")
        _emit(_result(
            envelope,
            request_data,
            ok=True,
            answer=str(answer_payload.get("answer", "") or "")[:16000],
            observations=[str(item)[:1000] for item in observations[:12]],
            inferences=[str(item)[:1000] for item in inferences[:12]],
            uncertainty=str(answer_payload.get("uncertainty", "") or "")[:2000],
            needs_clarification=bool(answer_payload.get("needs_clarification", False)),
            requested_evidence=[str(item)[:256] for item in requested_evidence[:8]],
            evidence_used=[str(item)[:128] for item in evidence_used[:8]],
            finish_reason=str(api.get("done_reason", "stop") or "stop"),
            detail=json.dumps(trace, separators=(",", ":")) if trace is not None else "",
        ))
        return 0
    except Exception as exc:
        try:
            envelope = envelope if isinstance(locals().get("envelope"), dict) else {}
            request_data = request_data if isinstance(locals().get("request_data"), dict) else {}
            _emit(_result(envelope, request_data, ok=False, finish_reason="worker_error", error_code="CONSULTATION_WORKER_ERROR", detail=f"{type(exc).__name__}: {exc}"))
            return 0
        except Exception:
            sys.stderr.write(f"{type(exc).__name__}: {exc}\n")
            return 2


if __name__ == "__main__":
    raise SystemExit(main())
