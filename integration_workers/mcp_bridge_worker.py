from __future__ import annotations

from pathlib import Path
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

"""Optional MCP v2 bridge worker.

This module is intentionally outside ``automation_studio`` core.  It imports
MCP lazily, translates to the generic worker envelope, and exits cleanly if the
optional SDK is absent.  No Runner/Blueprint/input/Strategy Memory imports are
allowed here.
"""

import asyncio
import json
import os
from typing import Any, Mapping

from automation_studio.external_integration import (
    EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA,
    EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,
    EXTERNAL_OPERATION_DISCOVER,
    EXTERNAL_OPERATION_INVOKE,
)
from automation_studio.integrations.mcp.adapter import (
    mcp_protocol_metadata,
    project_resources,
    project_tool_result,
    project_tools,
)


def _emit(*, envelope: Mapping[str, Any], ok: bool, capabilities=None, resources=None, result=None, metadata=None, error_code: str = "", detail: str = "") -> None:
    payload = {
        "schema": EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,
        "ok": bool(ok),
        "provider_id": str(envelope.get("provider_id", "") or ""),
        "adapter_id": str(envelope.get("adapter_id", "") or ""),
        "request_id": str(envelope.get("request_id", "") or ""),
        "operation": str(envelope.get("operation", "") or ""),
        "capabilities": list(capabilities or []),
        "resources": list(resources or []),
        "result": dict(result or {}),
        "protocol_metadata": dict(metadata or {}),
        "error_code": str(error_code or ""),
        "detail": str(detail or ""),
    }
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, allow_nan=False))


def _trusted_target(settings: Mapping[str, Any]):
    from mcp import StdioServerParameters, stdio_client

    transport = str(settings.get("transport", "") or "").strip().lower()
    if transport == "streamable_http":
        url = str(settings.get("url", "") or "").strip()
        if not url.startswith(("https://", "http://127.0.0.1", "http://localhost")):
            raise ValueError("MCP_HTTP_TARGET_NOT_TRUSTED")
        return url
    if transport == "stdio":
        command = str(settings.get("command", "") or "").strip()
        args = settings.get("args", [])
        env = settings.get("env", {})
        cwd = str(settings.get("cwd", "") or "").strip() or None
        if not command or not isinstance(args, list) or not isinstance(env, Mapping):
            raise ValueError("MCP_STDIO_TARGET_INVALID")
        # These fields come only from the host-owned ExternalIntegrationWorkerSpec.
        server = StdioServerParameters(
            command=command,
            args=[str(item) for item in args],
            env={str(k): str(v) for k, v in env.items()},
            cwd=cwd,
        )
        # MCP Python SDK 2.0.0 exports StdioServerParameters, but its high-level
        # Client does not yet special-case that configuration object.  Wrap the
        # parameters with stdio_client() so Client receives the documented
        # Transport async-context-manager.  Keeping this compatibility shim in
        # the detachable bridge prevents SDK transport details from leaking into
        # Koyori core contracts.
        return stdio_client(server)
    raise ValueError("MCP_TRANSPORT_UNSUPPORTED")


async def _run(envelope: Mapping[str, Any]) -> dict[str, Any]:
    try:
        from mcp import Client
    except Exception as exc:
        return {"ok": False, "error_code": "MCP_SDK_UNAVAILABLE", "detail": f"{type(exc).__name__}: {exc}"}

    settings = envelope.get("settings", {})
    if not isinstance(settings, Mapping):
        return {"ok": False, "error_code": "MCP_SETTINGS_INVALID", "detail": ""}
    target = _trusted_target(settings)
    operation = str(envelope.get("operation", "") or "")
    async with Client(target) as client:
        metadata = mcp_protocol_metadata(
            negotiated_version=str(getattr(client, "protocol_version", "") or ""),
            server_info=getattr(client, "server_info", None),
        )
        if operation == EXTERNAL_OPERATION_DISCOVER:
            tools: list[Any] = []
            resources: list[Any] = []
            discovery_errors: dict[str, str] = {}
            try:
                tools_result = await client.list_tools()
                tools = list(getattr(tools_result, "tools", []) or [])
            except Exception as exc:
                discovery_errors["tools"] = f"{type(exc).__name__}: {exc}"
            try:
                resources_result = await client.list_resources()
                resources = list(getattr(resources_result, "resources", []) or [])
            except Exception as exc:
                discovery_errors["resources"] = f"{type(exc).__name__}: {exc}"
            metadata["discovery_errors"] = discovery_errors
            metadata["tool_discovery_ok"] = "tools" not in discovery_errors
            metadata["resource_discovery_ok"] = "resources" not in discovery_errors
            if len(discovery_errors) == 2:
                return {
                    "ok": False,
                    "error_code": "MCP_DISCOVERY_UNAVAILABLE",
                    "detail": "Both MCP tool and resource discovery failed.",
                    "protocol_metadata": metadata,
                }
            return {
                "ok": True,
                "capabilities": project_tools(tools),
                "resources": project_resources(resources),
                "protocol_metadata": metadata,
            }
        if operation == EXTERNAL_OPERATION_INVOKE:
            payload = envelope.get("payload", {})
            if not isinstance(payload, Mapping):
                return {"ok": False, "error_code": "MCP_INVOCATION_PAYLOAD_INVALID", "detail": ""}
            external_name = str(payload.get("external_name", "") or "")
            arguments = payload.get("arguments", {})
            if not external_name or not isinstance(arguments, Mapping):
                return {"ok": False, "error_code": "MCP_INVOCATION_PAYLOAD_INVALID", "detail": ""}
            tool_result = await client.call_tool(external_name, dict(arguments))
            return {
                "ok": True,
                "result": project_tool_result(tool_result, request_id=str(envelope.get("request_id", "") or "")),
                "protocol_metadata": metadata,
            }
        return {"ok": False, "error_code": "MCP_OPERATION_UNSUPPORTED", "detail": operation}


def main() -> int:
    try:
        envelope = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except Exception as exc:
        sys.stderr.write(f"MCP_BRIDGE_BAD_INPUT:{type(exc).__name__}:{exc}\n")
        return 2
    if not isinstance(envelope, Mapping) or envelope.get("schema") != EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA:
        sys.stderr.write("MCP_BRIDGE_BAD_SCHEMA\n")
        return 2
    authority = envelope.get("authority_scope", {})
    if not isinstance(authority, Mapping) or any(bool(value) for value in authority.values()):
        _emit(envelope=envelope, ok=False, error_code="MCP_BRIDGE_NONZERO_AUTHORITY_REFUSED", detail="")
        return 0
    try:
        result = asyncio.run(_run(envelope))
    except Exception as exc:
        _emit(envelope=envelope, ok=False, error_code="MCP_BRIDGE_EXCEPTION", detail=f"{type(exc).__name__}: {exc}")
        return 0
    _emit(
        envelope=envelope,
        ok=bool(result.get("ok", False)),
        capabilities=result.get("capabilities", []),
        resources=result.get("resources", []),
        result=result.get("result", {}),
        metadata=result.get("protocol_metadata", {}),
        error_code=str(result.get("error_code", "") or ""),
        detail=str(result.get("detail", "") or ""),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
