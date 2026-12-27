from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

"""Local Ollama catalog, capabilities and explicitly confirmed residency control.

This module never performs inference, exposes tools, or participates in
Runner/Input authority. Explicit residency control uses an empty unload request.
Only loopback Ollama endpoints are
accepted. ``/api/tags`` supplies installed model identities and ``/api/show``
supplies explicit capability facts such as ``vision``.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest
from urllib.parse import urlsplit

DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"


def normalize_local_ollama_base_url(value: Any) -> str:
    url = str(value or DEFAULT_OLLAMA_BASE_URL).strip().rstrip("/")
    parsed = urlsplit(url)
    if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed.username is not None or parsed.password is not None
            or parsed.path or parsed.query or parsed.fragment or parsed.port is None):
        raise ValueError("OLLAMA_MODEL_CATALOG_LOCAL_BASE_URL_REQUIRED")
    return url


def _request_json(
    url: str,
    *,
    timeout_s: float,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    local_only: bool = False,
) -> dict[str, Any]:
    body = None
    headers = {
        "Accept": "application/json",
        "User-Agent": "AutomationStudio-KoyoriOllamaModelCatalog/2",
    }
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urlrequest.Request(url, data=body, method=method, headers=headers)
    try:
        opener = (urlrequest.build_opener(urlrequest.ProxyHandler({}), _NoRedirect()).open
                  if local_only else urlrequest.urlopen)
        with opener(req, timeout=max(0.25, min(10.0, float(timeout_s)))) as response:
            raw = response.read(1_048_577) if local_only else response.read()
            if local_only and len(raw) > 1_048_576:
                raise RuntimeError("OLLAMA_RESIDENCY_RESPONSE_TOO_LARGE")
    except urlerror.HTTPError as exc:
        detail = ((exc.read(800) if local_only else exc.read()) if exc.fp is not None else b"").decode("utf-8", errors="replace")[:800]
        raise RuntimeError(f"OLLAMA_MODEL_CATALOG_HTTP_ERROR:{exc.code}:{detail}") from exc
    except urlerror.URLError as exc:
        raise RuntimeError(f"OLLAMA_MODEL_CATALOG_NETWORK_ERROR:{exc.reason}") from exc
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError("OLLAMA_MODEL_CATALOG_RESPONSE_INVALID")
    return value


class _NoRedirect(urlrequest.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError("OLLAMA_RESIDENCY_REDIRECT_FORBIDDEN")


def fetch_local_ollama_resident_models(api_base_url: Any, *, timeout_s: float = 2.5) -> list[dict[str, Any]]:
    """/api/ps proves residency, never that an external client is idle."""
    base = normalize_local_ollama_base_url(api_base_url)
    payload = _request_json(base + "/api/ps", timeout_s=timeout_s, local_only=True)
    models = payload.get("models")
    if not isinstance(models, list) or len(models) > 256:
        raise RuntimeError("OLLAMA_RESIDENCY_UNKNOWN")
    result, seen = [], set()
    for item in models:
        if not isinstance(item, dict):
            raise RuntimeError("OLLAMA_RESIDENCY_UNKNOWN")
        raw_name = item.get("name") or item.get("model")
        name = _valid_model_id(raw_name) if isinstance(raw_name, str) else ""
        if not name or name != raw_name or name in seen:
            raise RuntimeError("OLLAMA_RESIDENCY_UNKNOWN")
        seen.add(name)
        result.append({"model_id":name, "resident":True,
            "size":item.get("size") if type(item.get("size")) is int and item["size"] >= 0 else None,
            "size_vram":item.get("size_vram") if type(item.get("size_vram")) is int and item["size_vram"] >= 0 else None,
            "expires_at":str(item.get("expires_at", ""))[:128]})
    return sorted(result, key=lambda i:i["model_id"].casefold())


def release_local_ollama_resident_model(api_base_url: Any, model_id: str, *, confirmed: bool,
                                       preflight: Any = None) -> dict[str, Any]:
    """One fresh membership check, one empty unload request, one actual readback.

    Caller owns Koyori's inference exclusion. Arbitrary model/URL/worker inputs
    are never derived from chat; only fresh /api/ps members can reach POST.
    """
    if confirmed is not True:
        raise ValueError("OLLAMA_RELEASE_CONFIRMATION_REQUIRED")
    base = normalize_local_ollama_base_url(api_base_url)
    if not isinstance(model_id, str) or not model_id or _valid_model_id(model_id) != model_id:
        raise ValueError("OLLAMA_RELEASE_MODEL_ID_INVALID")
    before = fetch_local_ollama_resident_models(base)
    envelope = {"model_id":model_id, "external_usage":"UNKNOWN", "external_clients_verified_idle":False}
    if model_id not in {i["model_id"] for i in before}:
        return {**envelope, "ok":True, "status":"NOT_RESIDENT", "released":False,
                "request_sent":False, "readback_verified":True, "models":before, "error":""}
    if preflight is not None:
        preflight()
    request_error = ""
    try:
        response = _request_json(base + "/api/generate", timeout_s=5, method="POST", local_only=True,
                                 payload={"model":model_id, "keep_alive":0, "stream":False})
        if response.get("done") is not True or response.get("done_reason", "unload") != "unload":
            raise RuntimeError("OLLAMA_RELEASE_RESPONSE_INVALID")
    except Exception as exc:
        request_error = f"{type(exc).__name__}: {exc}"[:1000]
    try:
        after = fetch_local_ollama_resident_models(base)
    except Exception as exc:
        return {**envelope, "ok":False, "status":"READBACK_FAILED", "released":False,
                "request_sent":True, "readback_verified":False, "models":None,
                "error":request_error, "readback_error":f"{type(exc).__name__}: {exc}"[:1000]}
    absent = model_id not in {i["model_id"] for i in after}
    return {**envelope, "ok":absent and not request_error,
            "status":"REQUEST_FAILED" if request_error else ("RELEASED" if absent else "STILL_RESIDENT"),
            "released":absent, "request_sent":True, "readback_verified":True, "models":after,
            "error":request_error or ("" if absent else "OLLAMA_MODEL_STILL_RESIDENT_OR_RELOADED")}


def _valid_model_id(value: Any) -> str:
    name = str(value or "").strip()
    if not name or len(name) > 256 or any(ord(ch) < 32 for ch in name):
        return ""
    return name


def _normalize_capabilities(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    result: list[str] = []
    seen: set[str] = set()
    for raw in value:
        item = str(raw or "").strip().casefold()
        if not item or len(item) > 64 or any(ord(ch) < 32 for ch in item):
            continue
        if item not in seen:
            seen.add(item)
            result.append(item)
    return tuple(sorted(result))


def _show_model(base: str, model_id: str, *, timeout_s: float) -> dict[str, Any]:
    try:
        payload = _request_json(
            base + "/api/show",
            timeout_s=timeout_s,
            method="POST",
            payload={"model": model_id, "verbose": False},
        )
        raw_capabilities = payload.get("capabilities")
        capabilities_known = isinstance(raw_capabilities, list)
        capabilities = _normalize_capabilities(raw_capabilities)
        details = payload.get("details", {})
        if not isinstance(details, dict):
            details = {}
        return {
            "model_id": model_id,
            "capabilities": list(capabilities),
            "capabilities_known": capabilities_known,
            "supports_text": "completion" in capabilities,
            "supports_vision": "vision" in capabilities,
            "supports_tools": "tools" in capabilities,
            "supports_thinking": "thinking" in capabilities,
            "capability_source": "ollama_api_show" if capabilities_known else "ollama_api_show_without_capabilities",
            "capability_error": "" if capabilities_known else "OLLAMA_MODEL_CAPABILITIES_MISSING",
            "family": str(details.get("family", "") or "")[:128],
            "parameter_size": str(details.get("parameter_size", "") or "")[:64],
            "quantization_level": str(details.get("quantization_level", "") or "")[:64],
            "metadata_only": True,
            "model_invocation_performed": False,
        }
    except Exception as exc:
        return {
            "model_id": model_id,
            "capabilities": [],
            "capabilities_known": False,
            "supports_text": False,
            "supports_vision": False,
            "supports_tools": False,
            "supports_thinking": False,
            "capability_source": "unavailable",
            "capability_error": f"{type(exc).__name__}: {exc}"[:1000],
            "family": "",
            "parameter_size": "",
            "quantization_level": "",
            "metadata_only": True,
            "model_invocation_performed": False,
        }


@observe_background_work('integrations.ollama_model_catalog.fetch_local_ollama_model_catalog', counter='model_catalog_calls')
def fetch_local_ollama_model_catalog(api_base_url: Any, *, timeout_s: float = 2.5) -> list[dict[str, Any]]:
    """Return installed local models enriched with explicit Ollama capabilities.

    `/api/tags` is authoritative for installed identities. Capability facts are
    fetched from `/api/show` concurrently. Failure to obtain a model's details
    keeps that model visible for text consultation but marks its capabilities
    unknown; visual admission can then fail closed without guessing from names.
    """

    base = normalize_local_ollama_base_url(api_base_url)

    # Keep one canonical identity-discovery path.  Hotfix1 and older callers
    # already depend on ``fetch_local_ollama_model_ids`` as the /api/tags
    # abstraction; capability enrichment must compose on top of that identity
    # result instead of bypassing it with a second tags implementation.  This
    # also keeps tests/provider substitutes hermetic and prevents capability
    # discovery from silently consulting a different live catalog.
    names = fetch_local_ollama_model_ids(base, timeout_s=timeout_s)
    if not names:
        return []

    timeout = max(0.25, min(10.0, float(timeout_s)))
    workers = min(6, max(1, len(names)))
    by_name: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="koyori-ollama-model-show") as pool:
        futures = {pool.submit(_show_model, base, name, timeout_s=timeout): name for name in names}
        for future in as_completed(futures):
            name = futures[future]
            try:
                by_name[name] = future.result()
            except Exception as exc:  # defensive; _show_model already contains failures
                by_name[name] = {
                    "model_id": name,
                    "capabilities": [],
                    "capabilities_known": False,
                    "supports_text": False,
                    "supports_vision": False,
                    "supports_tools": False,
                    "supports_thinking": False,
                    "capability_source": "unavailable",
                    "capability_error": f"{type(exc).__name__}: {exc}"[:1000],
                    "family": "",
                    "parameter_size": "",
                    "quantization_level": "",
                    "metadata_only": True,
                    "model_invocation_performed": False,
                }
    return [by_name[name] for name in names]


def fetch_local_ollama_model_ids(api_base_url: Any, *, timeout_s: float = 2.5) -> list[str]:
    """Backward-compatible identity-only projection using `/api/tags` only."""

    base = normalize_local_ollama_base_url(api_base_url)
    payload = _request_json(base + "/api/tags", timeout_s=timeout_s)
    models = payload.get("models", [])
    if not isinstance(models, list):
        raise RuntimeError("OLLAMA_MODEL_CATALOG_RESPONSE_INVALID")
    result: list[str] = []
    seen: set[str] = set()
    for item in models:
        if not isinstance(item, dict):
            continue
        name = _valid_model_id(item.get("name") or item.get("model"))
        if name and name not in seen:
            seen.add(name)
            result.append(name)
    return sorted(result, key=str.casefold)


def require_local_ollama_residency_slot(api_base_url: Any, model_id: str) -> None:
    """Read residency only; never unload, download or start any model.

    A different loaded model requires the user to release it first. This keeps a
    conversational selection from silently adding another GPU resident model.
    """
    base = normalize_local_ollama_base_url(api_base_url)
    payload = _request_json(base + "/api/ps", timeout_s=2.5)
    models = payload.get("models")
    if not isinstance(models, list) or any(not isinstance(item, dict) for item in models):
        raise RuntimeError("OLLAMA_RESIDENCY_UNKNOWN")
    for item in models:
        name = _valid_model_id(item.get("name") or item.get("model"))
        if not name:
            raise RuntimeError("OLLAMA_RESIDENCY_UNKNOWN")
        if name != model_id:
            raise RuntimeError("OLLAMA_OTHER_MODEL_RESIDENT:" + name)


__all__ = [
    "DEFAULT_OLLAMA_BASE_URL",
    "normalize_local_ollama_base_url",
    "fetch_local_ollama_model_catalog",
    "fetch_local_ollama_model_ids",
]
