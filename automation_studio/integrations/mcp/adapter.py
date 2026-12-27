from __future__ import annotations

"""Pure projection helpers from MCP-shaped payloads into Koyori generic contracts.

The real SDK import lives only in the process-isolated bridge worker.  Keeping
this module SDK-free makes it possible to test projection and physically remove
the optional SDK without affecting core imports.
"""

from copy import deepcopy
from typing import Any, Iterable, Mapping

from automation_studio.external_integration import (
    EXTERNAL_RESULT_FAILED,
    EXTERNAL_RESULT_INPUT_REQUIRED,
    EXTERNAL_RESULT_SUCCEEDED,
    ExternalCapabilityDescriptor,
    ExternalResourceDescriptor,
)
from automation_studio.integrations.mcp import (
    MCP_PROTOCOL_REVISION,
    MCP_PYTHON_SDK_VERSION,
    MCP_TASK_EXTENSION_SUPPORTED_BY_PINNED_SDK,
)


def mcp_protocol_metadata(*, negotiated_version: str = "", server_info: Any = None) -> dict[str, Any]:
    return {
        "protocol": "MCP",
        "target_revision": MCP_PROTOCOL_REVISION,
        "negotiated_version": str(negotiated_version or ""),
        "sdk_family": "python",
        "sdk_version": MCP_PYTHON_SDK_VERSION,
        "task_extension_supported": MCP_TASK_EXTENSION_SUPPORTED_BY_PINNED_SDK,
        "server_info": _plain(server_info),
    }


def project_tools(tools: Iterable[Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for tool in tools:
        plain = _plain(tool)
        if not isinstance(plain, Mapping):
            continue
        descriptor = ExternalCapabilityDescriptor(
            external_name=str(plain.get("name", "") or ""),
            display_name=str(plain.get("title", "") or plain.get("name", "") or ""),
            description=str(plain.get("description", "") or ""),
            input_schema=deepcopy(dict(plain.get("inputSchema", plain.get("input_schema", {})))) if isinstance(plain.get("inputSchema", plain.get("input_schema", {})), Mapping) else {},
            output_schema=deepcopy(dict(plain.get("outputSchema", plain.get("output_schema", {})))) if isinstance(plain.get("outputSchema", plain.get("output_schema", {})), Mapping) else {},
            annotations=deepcopy(dict(plain.get("annotations", {}))) if isinstance(plain.get("annotations"), Mapping) else {},
        )
        result.append(descriptor.to_dict())
    return result


def project_resources(resources: Iterable[Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for resource in resources:
        plain = _plain(resource)
        if not isinstance(plain, Mapping):
            continue
        uri = plain.get("uri", "")
        descriptor = ExternalResourceDescriptor(
            uri=str(uri),
            name=str(plain.get("name", "") or ""),
            description=str(plain.get("description", "") or ""),
            mime_type=str(plain.get("mimeType", plain.get("mime_type", "")) or ""),
            annotations=deepcopy(dict(plain.get("annotations", {}))) if isinstance(plain.get("annotations"), Mapping) else {},
        )
        result.append(descriptor.to_dict())
    return result


def project_tool_result(result: Any, *, request_id: str) -> dict[str, Any]:
    plain = _plain(result)
    if not isinstance(plain, Mapping):
        return {
            "status": EXTERNAL_RESULT_FAILED,
            "content": [],
            "structured_content": {},
            "is_error": True,
            "error_code": "MCP_TOOL_RESULT_INVALID",
            "detail": type(result).__name__,
        }
    result_type = str(plain.get("resultType", plain.get("result_type", "complete")) or "complete").lower()
    if result_type == "input_required":
        input_requests = plain.get("inputRequests", plain.get("input_requests", {}))
        first = {}
        if isinstance(input_requests, Mapping):
            first = next((dict(value) for value in input_requests.values() if isinstance(value, Mapping)), {})
        return {
            "status": EXTERNAL_RESULT_INPUT_REQUIRED,
            "content": [],
            "structured_content": {},
            "is_error": False,
            "input_required": {
                "message": str(first.get("message", "") or ""),
                "input_schema": deepcopy(dict(first.get("schema", {}))) if isinstance(first.get("schema"), Mapping) else {},
                "continuation_state": str(plain.get("requestState", plain.get("request_state", "")) or ""),
            },
        }
    content = plain.get("content", [])
    content_list = [_plain(item) for item in content] if isinstance(content, list) else []
    content_list = [item for item in content_list if isinstance(item, Mapping)]
    structured = plain.get("structuredContent", plain.get("structured_content", {}))
    return {
        "status": EXTERNAL_RESULT_FAILED if bool(plain.get("isError", plain.get("is_error", False))) else EXTERNAL_RESULT_SUCCEEDED,
        "content": [deepcopy(dict(item)) for item in content_list],
        "structured_content": deepcopy(dict(structured)) if isinstance(structured, Mapping) else {},
        "is_error": bool(plain.get("isError", plain.get("is_error", False))),
        "error_code": "MCP_TOOL_REPORTED_ERROR" if bool(plain.get("isError", plain.get("is_error", False))) else "",
        "detail": "",
    }


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return _plain(model_dump(by_alias=True, exclude_none=True))
        except TypeError:
            return _plain(model_dump())
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        return _plain(to_dict())
    if hasattr(value, "__dict__"):
        return {str(k): _plain(v) for k, v in vars(value).items() if not str(k).startswith("_")}
    return str(value)
