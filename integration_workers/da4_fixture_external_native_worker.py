from __future__ import annotations

from pathlib import Path
import json
import sys
from typing import Any, Mapping

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from automation_studio.external_integration import (
    EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA,
    EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,
    EXTERNAL_OPERATION_DISCOVER,
    EXTERNAL_OPERATION_INVOKE,
    EXTERNAL_RESULT_SUCCEEDED,
)


def _emit(
    envelope: Mapping[str, Any],
    *,
    ok: bool,
    capabilities: list[dict[str, Any]] | None = None,
    result: dict[str, Any] | None = None,
    error_code: str = "",
    detail: str = "",
) -> None:
    payload = {
        "schema": EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,
        "ok": bool(ok),
        "provider_id": str(envelope.get("provider_id", "") or ""),
        "adapter_id": str(envelope.get("adapter_id", "") or ""),
        "request_id": str(envelope.get("request_id", "") or ""),
        "operation": str(envelope.get("operation", "") or ""),
        "capabilities": list(capabilities or []),
        "resources": [],
        "result": dict(result or {}),
        "protocol_metadata": {
            "protocol": "fixture_plugin",
            "da4": True,
            "process_isolated": True,
        },
        "error_code": str(error_code or ""),
        "detail": str(detail or ""),
    }
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, allow_nan=False))


def main() -> int:
    envelope = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    if not isinstance(envelope, Mapping) or envelope.get("schema") != EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA:
        return 2
    operation = str(envelope.get("operation", "") or "")
    if operation == EXTERNAL_OPERATION_DISCOVER:
        _emit(
            envelope,
            ok=True,
            capabilities=[
                {
                    "external_name": "fixture.write_receipt",
                    "display_name": "DA4 Fixture Write Receipt",
                    "description": "Writes one explicit receipt file to prove external-native actuation.",
                    "input_schema": {"type": "object"},
                    "output_schema": {"type": "object"},
                    "annotations": {"destructiveHint": False, "readOnlyHint": False},
                }
            ],
        )
        return 0
    if operation != EXTERNAL_OPERATION_INVOKE:
        _emit(envelope, ok=False, error_code="DA4_FIXTURE_OPERATION_UNSUPPORTED")
        return 0
    payload = envelope.get("payload", {})
    args = payload.get("arguments", {}) if isinstance(payload, Mapping) else {}
    if not isinstance(args, Mapping):
        _emit(envelope, ok=False, error_code="DA4_FIXTURE_ARGUMENTS_INVALID")
        return 0
    receipt_path = str(args.get("receipt_path", "") or "").strip()
    value = args.get("value")
    if not receipt_path:
        _emit(envelope, ok=False, error_code="DA4_FIXTURE_RECEIPT_PATH_REQUIRED")
        return 0
    path = Path(receipt_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    receipt = {
        "schema": "da4_external_native_fixture_receipt_v0_1",
        "value": value,
        "provider_id": str(envelope.get("provider_id", "") or ""),
        "adapter_id": str(envelope.get("adapter_id", "") or ""),
        "request_id": str(envelope.get("request_id", "") or ""),
        "external_name": str(payload.get("external_name", "") or "") if isinstance(payload, Mapping) else "",
    }
    path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    _emit(
        envelope,
        ok=True,
        result={
            "status": EXTERNAL_RESULT_SUCCEEDED,
            "content": [],
            "structured_content": {"receipt_path": str(path), "written": True, "value": value},
            "is_error": False,
            "error_code": "",
            "detail": "",
        },
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
