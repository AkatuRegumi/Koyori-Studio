from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
import base64
import json
import tempfile
import time

from automation_studio.runtime_adapters import (
    YOLO_HOST_BACKEND_ADAPTER_CONTRACT,
    YOLOBackendRegistry,
    YOLOBackendStatus,
    YOLOImageFrame,
    UltralyticsYOLOAdapter,
)
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendRequest, YOLOBackendResult

YOLO_HOST_BACKEND_ADAPTER_MATRIX = "yolo_host_backend_adapter_matrix_v0_1"
YOLO_HOST_BACKEND_ADAPTER_REPORT = "yolo_host_backend_adapter_report_v0_1"

_WHITE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAEAAAAAgCAIAAAAt/+nTAAAAQElEQVR4nO3PQQ0AIBDAMMC/50MEj4ZkVbDtmVk/OzrgVQNaA1oDWgNaA1oDWgNaA1oDWgNaA1oDWgNaA1oD2gUyKwM953EnbgAAAABJRU5ErkJggg=="
)


@dataclass(slots=True)
class YOLOHostAdapterScenario:
    name: str
    ok: bool
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class YOLOHostAdapterMatrixResult:
    ok: bool
    scenarios: list[YOLOHostAdapterScenario]
    elapsed_ms: int
    errors: list[str] = field(default_factory=list)
    schema_version: str = YOLO_HOST_BACKEND_ADAPTER_REPORT
    contract: str = YOLO_HOST_BACKEND_ADAPTER_MATRIX

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "adapter_contract": YOLO_HOST_BACKEND_ADAPTER_CONTRACT,
            "ok": self.ok,
            "elapsed_ms": self.elapsed_ms,
            "errors": list(self.errors),
            "scenarios": [asdict(item) for item in self.scenarios],
        }


class _FakeAdapter:
    backend_id = "fake_available"
    label = "Fake Available"

    def __init__(self) -> None:
        self.calls = 0

    def probe(self) -> YOLOBackendStatus:
        return YOLOBackendStatus(
            self.backend_id,
            self.label,
            True,
            "deterministic test adapter",
            capabilities=("detect", "bounded_png_frame", "local_model_only"),
        )

    def detect(self, frame: YOLOImageFrame, request: YOLOBackendRequest) -> YOLOBackendResult:
        self.calls += 1
        return YOLOBackendResult(
            ok=True,
            detections=[
                {
                    "label": "cat",
                    "class_id": 0,
                    "confidence": 0.93,
                    "box": {"x": 2, "y": 3, "width": 20, "height": 8},
                    "coordinate_space": "region",
                },
                {
                    "label": "dog",
                    "class_id": 1,
                    "confidence": 0.74,
                    "box": {"x": 25, "y": 4, "width": 18, "height": 10},
                    "coordinate_space": "region",
                },
            ],
            backend_id=self.backend_id,
            model_id=str(request.model.get("path", "")),
            detail=f"node={request.node_id} calls={self.calls}",
            raw={"opaque": object(), "nested": {"values": list(range(300))}},
        )


class _UnavailableAdapter:
    backend_id = "fake_unavailable"
    label = "Fake Unavailable"

    def probe(self) -> YOLOBackendStatus:
        return YOLOBackendStatus(
            self.backend_id,
            self.label,
            False,
            "missing dependency",
            error_code="backend_unavailable",
        )

    def detect(self, frame: YOLOImageFrame, request: YOLOBackendRequest) -> YOLOBackendResult:
        raise AssertionError("unavailable adapter must never execute")


class _FlakyAdapter:
    backend_id = "fake_flaky"
    label = "Fake Flaky"

    def __init__(self) -> None:
        self.calls = 0

    def probe(self) -> YOLOBackendStatus:
        return YOLOBackendStatus(self.backend_id, self.label, True, "ready")

    def detect(self, frame: YOLOImageFrame, request: YOLOBackendRequest) -> YOLOBackendResult:
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("injected failure")
        return YOLOBackendResult(
            ok=True,
            detections=[],
            backend_id=self.backend_id,
            model_id=str(request.model.get("path", "")),
            detail="recovered",
        )


def _request(model_path: str, backend_id: str = "fake_available") -> YOLOBackendRequest:
    return YOLOBackendRequest(
        node_id="yolo_detect",
        backend_id=backend_id,
        model={"path": model_path, "device": "cpu"},
        region={"x": 100, "y": 200, "width": 64, "height": 32, "coordinate_space": "screen"},
        capture_source={"source_type": "screen_qt"},
        confidence_threshold=0.25,
        iou_threshold=0.45,
        class_filter=(),
        max_detections=1,
        selection_mode="best_confidence",
        coordinate_space="screen",
        params={"backend_timeout_ms": 3000},
    )


def _frame() -> YOLOImageFrame:
    return YOLOImageFrame(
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


def run_yolo_host_backend_adapter_matrix() -> YOLOHostAdapterMatrixResult:
    started = time.monotonic()
    scenarios: list[YOLOHostAdapterScenario] = []

    with tempfile.TemporaryDirectory(prefix="automation_studio_yolo_matrix_") as tmp:
        model_path = Path(tmp) / "model.pt"
        model_path.write_bytes(b"deterministic-placeholder")
        fake = _FakeAdapter()
        flaky = _FlakyAdapter()
        registry = YOLOBackendRegistry([_UnavailableAdapter(), fake, flaky])

        manifest = registry.manifest()
        scenarios.append(YOLOHostAdapterScenario(
            "registry_manifest_and_boundaries",
            bool(
                manifest.get("contract") == YOLO_HOST_BACKEND_ADAPTER_CONTRACT
                and manifest.get("available_backends") == ["fake_available", "fake_flaky"]
                and manifest.get("default_on") is False
                and manifest.get("persistent_task") is False
                and manifest.get("local_model_required") is True
                and manifest.get("auto_download") is False
                and manifest.get("hard_timeout_enforced") is False
            ),
            metrics={"available": manifest.get("available_backends", []), "cache_scope": manifest.get("model_cache_scope")},
        ))

        adapter, status = registry.resolve("fake_available")
        scenarios.append(YOLOHostAdapterScenario(
            "explicit_backend_resolution",
            bool(adapter is fake and status.available and status.backend_id == "fake_available"),
            detail=status.detail,
        ))

        unavailable = registry.execute("fake_unavailable", _frame(), _request(str(model_path), "fake_unavailable"))
        scenarios.append(YOLOHostAdapterScenario(
            "unavailable_backend_is_classified",
            bool(not unavailable.ok and unavailable.raw.get("error_code") == "backend_unavailable"),
            detail=unavailable.detail,
        ))

        unknown = registry.execute("missing_backend", _frame(), _request(str(model_path), "missing_backend"))
        scenarios.append(YOLOHostAdapterScenario(
            "unknown_backend_fails_closed",
            bool(not unknown.ok and unknown.raw.get("error_code") == "backend_unavailable"),
            detail=unknown.detail,
        ))

        missing_model = registry.execute("fake_available", _frame(), _request(str(Path(tmp) / "missing.pt")))
        scenarios.append(YOLOHostAdapterScenario(
            "missing_model_fails_closed_without_download",
            bool(
                not missing_model.ok
                and missing_model.raw.get("error_code") == "model_not_found"
                and missing_model.raw.get("auto_download") is False
            ),
            detail=missing_model.detail,
        ))

        result = registry.execute("fake_available", _frame(), _request(str(model_path)))
        scenarios.append(YOLOHostAdapterScenario(
            "bounded_frame_execution_and_result_cap",
            bool(
                result.ok
                and result.backend_id == "fake_available"
                and len(result.detections) == 1
                and result.detections[0].get("class_id") == 0
                and result.raw.get("registry_contract") == YOLO_HOST_BACKEND_ADAPTER_CONTRACT
                and result.raw.get("image_persisted") is False
                and result.raw.get("model_object_serialized") is False
            ),
            metrics={"detections": result.detections, "raw_keys": sorted(result.raw)},
        ))

        invalid = registry.execute("fake_available", YOLOImageFrame(b"", 0, 0), _request(str(model_path)))
        scenarios.append(YOLOHostAdapterScenario(
            "frame_validation_contract",
            bool(not invalid.ok and invalid.raw.get("error_code") == "invalid_frame"),
            detail=invalid.detail,
            metrics={"validation_errors": YOLOImageFrame(b"", 0, 0).validate()},
        ))

        failed = registry.execute("fake_flaky", _frame(), _request(str(model_path), "fake_flaky"))
        recovered = registry.execute("fake_flaky", _frame(), _request(str(model_path), "fake_flaky"))
        scenarios.append(YOLOHostAdapterScenario(
            "backend_exception_isolated_and_next_call_recovers",
            bool(
                not failed.ok
                and failed.raw.get("error_code") == "backend_execution_failed"
                and recovered.ok
                and recovered.detail == "recovered"
            ),
            detail=f"first={failed.detail}; second={recovered.detail}",
        ))

        raw = result.raw
        nested_values = raw.get("nested", {}).get("values", []) if isinstance(raw.get("nested"), dict) else []
        scenarios.append(YOLOHostAdapterScenario(
            "raw_payload_is_json_safe_and_bounded",
            bool(
                isinstance(raw.get("opaque"), str)
                and isinstance(nested_values, list)
                and len(nested_values) == 257
                and nested_values[-1] == "<truncated>"
            ),
            metrics={"opaque": raw.get("opaque"), "nested_values": len(nested_values)},
        ))

        ultralytics = UltralyticsYOLOAdapter()
        optional_status = ultralytics.probe()
        scenarios.append(YOLOHostAdapterScenario(
            "ultralytics_probe_is_lazy_and_optional",
            bool(
                optional_status.backend_id == "ultralytics"
                and isinstance(optional_status.available, bool)
                and bool(optional_status.detail)
                and len(ultralytics._models) == 0
            ),
            detail=f"available={optional_status.available} {optional_status.detail}",
            metrics={"version": optional_status.version, "error_code": optional_status.error_code},
        ))

    errors = [item.name for item in scenarios if not item.ok]
    return YOLOHostAdapterMatrixResult(
        ok=not errors,
        scenarios=scenarios,
        elapsed_ms=int((time.monotonic() - started) * 1000.0),
        errors=errors,
    )


def validate_yolo_host_backend_adapter(result: YOLOHostAdapterMatrixResult) -> list[str]:
    errors = list(result.errors)
    if result.schema_version != YOLO_HOST_BACKEND_ADAPTER_REPORT:
        errors.append("unexpected report schema")
    if result.contract != YOLO_HOST_BACKEND_ADAPTER_MATRIX:
        errors.append("unexpected matrix contract")
    if len(result.scenarios) != 10:
        errors.append(f"expected 10 scenarios, got {len(result.scenarios)}")
    return list(dict.fromkeys(errors))


def render_yolo_host_backend_adapter(result: YOLOHostAdapterMatrixResult) -> str:
    lines = [
        "Automation Studio V4.36.6 YOLO Host Backend Adapter / UI Preview",
        "=" * 78,
        f"Schema: {result.schema_version}",
        f"Contract: {result.contract}",
        f"Adapter contract: {YOLO_HOST_BACKEND_ADAPTER_CONTRACT}",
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
        "  ultralytics_optional=True",
        "  auto_never_uses_mock=True",
        "  local_model_required=True",
        "  auto_download=False",
        "  bounded_image_frame=True",
        "  image_persisted=False",
        "  model_object_serialized=False",
        "  model_cache=ui_session_bounded_lru",
        "  runtime_default_on=False",
        "  read_only_result=True",
        "  real_input_enabled=False",
        "  watcher_enabled=False",
        "  subblueprint_enabled=False",
        "  persistent_backend_task=False",
        "  hard_timeout_enforced=False",
    ])
    if result.errors:
        lines.extend(["", "Errors:"] + [f"  - {item}" for item in result.errors])
    return "\n".join(lines) + "\n"


def write_yolo_host_backend_adapter(result: YOLOHostAdapterMatrixResult, output_dir: str | Path) -> tuple[Path, Path]:
    dest = Path(output_dir)
    dest.mkdir(parents=True, exist_ok=True)
    json_path = dest / "yolo_host_backend_adapter.json"
    text_path = dest / "yolo_host_backend_adapter.txt"
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_yolo_host_backend_adapter(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "YOLO_HOST_BACKEND_ADAPTER_MATRIX",
    "YOLO_HOST_BACKEND_ADAPTER_REPORT",
    "YOLOHostAdapterScenario",
    "YOLOHostAdapterMatrixResult",
    "run_yolo_host_backend_adapter_matrix",
    "validate_yolo_host_backend_adapter",
    "render_yolo_host_backend_adapter",
    "write_yolo_host_backend_adapter",
]
