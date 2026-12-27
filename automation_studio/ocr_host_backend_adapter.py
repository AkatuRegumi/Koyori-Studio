from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
import base64
import json
import time

from automation_studio.runtime_adapters import (
    OCR_HOST_BACKEND_ADAPTER_CONTRACT,
    OCRBackendRegistry,
    OCRBackendStatus,
    OCRImageFrame,
    TesseractCliOCRAdapter,
)
from automation_studio.runtime_plan.ocr_runtime import OCRBackendRequest, OCRBackendResult

OCR_HOST_BACKEND_ADAPTER_MATRIX = "ocr_host_backend_adapter_matrix_v0_1"
OCR_HOST_BACKEND_ADAPTER_REPORT = "ocr_host_backend_adapter_report_v0_1"

# 64x32 white RGB PNG. It is deliberately text-free: a real backend smoke only
# needs to prove bounded PNG decode / invocation / result normalization.
_WHITE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAEAAAAAgCAIAAAAt/+nTAAAAQElEQVR4nO3PQQ0AIBDAMMC/50MEj4ZkVbDtmVk/OzrgVQNaA1oDWgNaA1oDWgNaA1oDWgNaA1oDWgNaA1oD2gUyKwM953EnbgAAAABJRU5ErkJggg=="
)


@dataclass(slots=True)
class OCRHostAdapterScenario:
    name: str
    ok: bool
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class OCRHostAdapterMatrixResult:
    ok: bool
    scenarios: list[OCRHostAdapterScenario]
    elapsed_ms: int
    errors: list[str] = field(default_factory=list)
    schema_version: str = OCR_HOST_BACKEND_ADAPTER_REPORT
    contract: str = OCR_HOST_BACKEND_ADAPTER_MATRIX

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "adapter_contract": OCR_HOST_BACKEND_ADAPTER_CONTRACT,
            "ok": self.ok,
            "elapsed_ms": self.elapsed_ms,
            "errors": list(self.errors),
            "scenarios": [asdict(item) for item in self.scenarios],
        }


class _FakeAdapter:
    backend_id = "fake_available"
    label = "Fake Available"

    def probe(self) -> OCRBackendStatus:
        return OCRBackendStatus(self.backend_id, self.label, True, "deterministic test adapter", capabilities=("text", "boxes"))

    def recognize(self, frame: OCRImageFrame, request: OCRBackendRequest) -> OCRBackendResult:
        return OCRBackendResult(
            ok=True,
            text="host adapter ok",
            confidence=0.91,
            lines=["host adapter ok"],
            words=[{
                "text": "host",
                "confidence": 0.92,
                "box": {
                    "x": frame.origin_x + 2,
                    "y": frame.origin_y + 3,
                    "width": 20,
                    "height": 8,
                    "coordinate_space": frame.coordinate_space,
                },
            }],
            boxes=[{
                "x": frame.origin_x + 2,
                "y": frame.origin_y + 3,
                "width": 20,
                "height": 8,
                "coordinate_space": frame.coordinate_space,
            }],
            backend_id=self.backend_id,
            detail=f"node={request.node_id}",
            raw={"error_code": ""},
        )


class _UnavailableAdapter:
    backend_id = "fake_unavailable"
    label = "Fake Unavailable"

    def probe(self) -> OCRBackendStatus:
        return OCRBackendStatus(self.backend_id, self.label, False, "missing dependency", error_code="backend_unavailable")

    def recognize(self, frame: OCRImageFrame, request: OCRBackendRequest) -> OCRBackendResult:
        raise AssertionError("unavailable adapter must never execute")


def _request(backend_id: str = "fake_available") -> OCRBackendRequest:
    return OCRBackendRequest(
        node_id="ocr_read",
        backend_id=backend_id,
        languages=("eng",),
        region={"x": 100, "y": 200, "width": 64, "height": 32, "coordinate_space": "screen"},
        capture_source={"source_type": "screen_qt"},
        match_mode="non_empty",
        expected_text="",
        case_sensitive=False,
        min_confidence=0.0,
        max_chars=4096,
        params={"backend_timeout_ms": 3000, "tesseract_psm": 6},
    )


def _frame() -> OCRImageFrame:
    return OCRImageFrame(
        png_bytes=_WHITE_PNG,
        width=64,
        height=32,
        frame_id="matrix:1",
        coordinate_space="screen",
        origin_x=100,
        origin_y=200,
        source_id="matrix_capture",
        source_type="screen_qt",
        capture_backend="screen_qt",
    )


def run_ocr_host_backend_adapter_matrix() -> OCRHostAdapterMatrixResult:
    started = time.monotonic()
    scenarios: list[OCRHostAdapterScenario] = []

    registry = OCRBackendRegistry([_UnavailableAdapter(), _FakeAdapter()])
    manifest = registry.manifest()
    scenarios.append(OCRHostAdapterScenario(
        "registry_manifest_and_availability",
        bool(
            manifest.get("contract") == OCR_HOST_BACKEND_ADAPTER_CONTRACT
            and manifest.get("available_backends") == ["fake_available"]
            and manifest.get("default_on") is False
            and manifest.get("persistent_task") is False
        ),
        metrics={"available": manifest.get("available_backends", []), "backends": [item.get("backend_id") for item in manifest.get("backends", [])]},
    ))

    adapter, status = registry.resolve("fake_available")
    scenarios.append(OCRHostAdapterScenario(
        "explicit_backend_resolution",
        bool(adapter is not None and status.available and status.backend_id == "fake_available"),
        detail=status.detail,
    ))

    unavailable = registry.execute("fake_unavailable", _frame(), _request("fake_unavailable"))
    scenarios.append(OCRHostAdapterScenario(
        "unavailable_backend_is_classified",
        bool(not unavailable.ok and unavailable.raw.get("error_code") == "backend_unavailable" and "missing dependency" in unavailable.detail),
        detail=unavailable.detail,
    ))

    missing = registry.execute("missing_backend", _frame(), _request("missing_backend"))
    scenarios.append(OCRHostAdapterScenario(
        "unknown_backend_fails_closed",
        bool(not missing.ok and missing.raw.get("error_code") == "backend_unavailable" and missing.backend_id == "missing_backend"),
        detail=missing.detail,
    ))

    result = registry.execute("fake_available", _frame(), _request())
    scenarios.append(OCRHostAdapterScenario(
        "bounded_frame_execution",
        bool(
            result.ok
            and result.text == "host adapter ok"
            and result.backend_id == "fake_available"
            and result.boxes[0].get("x") == 102
            and result.boxes[0].get("y") == 203
            and result.raw.get("registry_contract") == OCR_HOST_BACKEND_ADAPTER_CONTRACT
        ),
        metrics={"text": result.text, "confidence": result.confidence, "box": result.boxes[0] if result.boxes else {}},
    ))

    invalid = registry.execute(
        "fake_available",
        OCRImageFrame(b"", 0, 0),
        _request(),
    )
    invalid_errors = OCRImageFrame(b"", 0, 0).validate()
    scenarios.append(OCRHostAdapterScenario(
        "frame_validation_contract",
        bool(
            "png_bytes is empty" in invalid_errors
            and "frame dimensions must be positive" in invalid_errors
            and not invalid.ok
            and invalid.raw.get("error_code") == "invalid_frame"
        ),
        detail=invalid.detail,
        metrics={"validation_errors": invalid_errors},
    ))

    tesseract = TesseractCliOCRAdapter()
    status = tesseract.probe()
    scenarios.append(OCRHostAdapterScenario(
        "tesseract_availability_probe_never_implicit",
        bool(status.backend_id == "tesseract_cli" and isinstance(status.available, bool) and bool(status.detail)),
        detail=f"available={status.available} {status.detail}",
        metrics={"version": status.version, "error_code": status.error_code},
    ))

    if status.available:
        smoke = tesseract.recognize(_frame(), _request("tesseract_cli"))
        smoke_ok = bool(
            smoke.ok
            and smoke.backend_id == "tesseract_cli"
            and smoke.raw.get("frame", {}).get("png_size", 0) > 0
            and smoke.raw.get("temporary_input_file") is True
            and smoke.raw.get("temporary_input_retained") is False
        )
        smoke_detail = smoke.detail
    else:
        smoke_ok = True
        smoke_detail = "optional backend unavailable; correctly reported without fallback"
    scenarios.append(OCRHostAdapterScenario(
        "tesseract_bounded_png_smoke_when_available",
        smoke_ok,
        detail=smoke_detail,
        metrics={"available": status.available},
    ))

    errors = [item.name for item in scenarios if not item.ok]
    return OCRHostAdapterMatrixResult(
        ok=not errors,
        scenarios=scenarios,
        elapsed_ms=int((time.monotonic() - started) * 1000.0),
        errors=errors,
    )


def validate_ocr_host_backend_adapter(result: OCRHostAdapterMatrixResult) -> list[str]:
    errors = list(result.errors)
    if result.schema_version != OCR_HOST_BACKEND_ADAPTER_REPORT:
        errors.append("unexpected report schema")
    if result.contract != OCR_HOST_BACKEND_ADAPTER_MATRIX:
        errors.append("unexpected matrix contract")
    if len(result.scenarios) != 8:
        errors.append(f"expected 8 scenarios, got {len(result.scenarios)}")
    return list(dict.fromkeys(errors))


def render_ocr_host_backend_adapter(result: OCRHostAdapterMatrixResult) -> str:
    lines = [
        "Automation Studio V4.36.2 OCR Host Backend Adapter / UI Preview",
        "=" * 76,
        f"Schema: {result.schema_version}",
        f"Contract: {result.contract}",
        f"Adapter contract: {OCR_HOST_BACKEND_ADAPTER_CONTRACT}",
        f"OK: {result.ok}",
        f"Elapsed: {result.elapsed_ms}ms",
        "",
        "Scenarios:",
    ]
    for item in result.scenarios:
        lines.append(f"  [{'OK' if item.ok else 'FAILED'}] {item.name} — {item.detail or item.metrics}")
    lines.extend([
        "",
        "Boundaries:",
        "  adapter_registry=True",
        "  availability_probe=True",
        "  tesseract_cli_optional=True",
        "  rapidocr_optional=True",
        "  auto_never_uses_mock=True",
        "  bounded_image_frame=True",
        "  image_persisted=False",
        "  runtime_default_on=False",
        "  read_only_result=True",
        "  real_input_enabled=False",
        "  global_watcher_ocr=False",
        "  legacy_subblueprint_call_ocr=False",
        "  persistent_backend_task=False",
        "  yolo_enabled=False",
    ])
    if result.errors:
        lines.extend(["", "Errors:"] + [f"  - {item}" for item in result.errors])
    return "\n".join(lines) + "\n"


def write_ocr_host_backend_adapter(result: OCRHostAdapterMatrixResult, output_dir: str | Path) -> tuple[Path, Path]:
    dest = Path(output_dir)
    dest.mkdir(parents=True, exist_ok=True)
    json_path = dest / "ocr_host_backend_adapter.json"
    text_path = dest / "ocr_host_backend_adapter.txt"
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_ocr_host_backend_adapter(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "OCR_HOST_BACKEND_ADAPTER_MATRIX",
    "OCR_HOST_BACKEND_ADAPTER_REPORT",
    "OCRHostAdapterScenario",
    "OCRHostAdapterMatrixResult",
    "run_ocr_host_backend_adapter_matrix",
    "validate_ocr_host_backend_adapter",
    "render_ocr_host_backend_adapter",
    "write_ocr_host_backend_adapter",
]
