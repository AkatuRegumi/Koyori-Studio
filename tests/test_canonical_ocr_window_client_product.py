from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_ocr_product import (
    CANONICAL_OCR_CAPTURE_SOURCE_UNSUPPORTED,
    CANONICAL_OCR_PRODUCT_CONTRACT,
    CANONICAL_OCR_WINDOW_TARGET_REQUIRED,
)
from automation_studio.canonical_product_run_service import (
    PRODUCT_RUN_MATERIALIZATION_FAILED,
    CanonicalProductRunRequest,
    run_canonical_product,
)
from automation_studio.io_transport_resources import (
    CaptureProviderDescriptor,
    CaptureProviderRegistry,
)
from automation_studio.runtime_adapters import (
    OCRBackendRegistry,
    OCRBackendStatus,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.ocr_runtime import OCRBackendResult
from automation_studio.services.window_service import RectInfo, WindowInfo
from automation_studio.wgc_window_capture import WGC_PROVIDER_ID


class _WindowOCRAdapter:
    backend_id = "rapidocr"
    label = "Window OCR deterministic adapter"

    def probe(self) -> OCRBackendStatus:
        return OCRBackendStatus(
            self.backend_id,
            self.label,
            True,
            "window-client OCR test backend",
            capabilities=("text", "boxes"),
            languages=("chi_sim", "eng"),
        )

    def recognize(self, frame, request) -> OCRBackendResult:
        assert frame.png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        assert frame.coordinate_space == "window_client"
        assert frame.origin_x == 120
        assert frame.origin_y == 240
        assert frame.width == 320
        assert frame.height == 96
        return OCRBackendResult(
            ok=True,
            text="角色A 188",
            confidence=0.99,
            lines=["角色A 188"],
            words=[],
            boxes=[],
            backend_id=self.backend_id,
            detail="window-client OCR success",
            raw={"error_code": ""},
        )


class _WindowFrameProvider:
    provider_id = WGC_PROVIDER_ID

    def __init__(self) -> None:
        self.calls: list[tuple[object, int]] = []
        self.closed = False

    def capture_frame(self, *, region=None, frame_id: int = 1) -> FrameSnapshot:
        assert region is None
        self.calls.append((region, int(frame_id)))
        width, height = 1600, 900
        return FrameSnapshot(
            width=width,
            height=height,
            pixel_format="RGB",
            data=bytes((30, 40, 50)) * width * height,
            bytes_per_line=width * 3,
            frame_id=int(frame_id),
            timestamp="2026-09-30T00:00:00.000+00:00",
            source="window-test",
            provider_id=self.provider_id,
            coordinate_space="window_client",
            region=(0, 0, width, height),
            captured_at_monotonic=4321.25,
            metadata={"test_double": True, "real_capture": True},
        )

    def close(self, reason: str = "") -> None:
        self.closed = True


def _project(*, capture_source: str = "window_client") -> BlueprintV2Project:
    return BlueprintV2Project(
        name="Canonical Window Client OCR",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", position=Position(0, 0)),
            BlueprintV2Node(
                "capture",
                "resource.capture_source",
                position=Position(0, 180),
                params={"source": capture_source},
            ),
            BlueprintV2Node(
                "region",
                "resource.region",
                position=Position(0, 280),
                params={
                    "x": 120,
                    "y": 240,
                    "width": 320,
                    "height": 96,
                    "space": "window_client",
                },
            ),
            BlueprintV2Node(
                "ocr",
                "vision.ocr_read",
                position=Position(340, 0),
                params={
                    "backend_id": "auto",
                    "languages": "eng+chi_sim",
                    "match_mode": "non_empty",
                    "expected_text": "",
                    "min_confidence": 0.0,
                    "coordinate_space": "window_client",
                },
            ),
            BlueprintV2Node(
                "ok",
                "core.log",
                position=Position(700, -80),
                params={"message": "ocr ok"},
            ),
            BlueprintV2Node(
                "miss",
                "core.log",
                position=Position(700, 120),
                params={"message": "ocr miss"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e_start", "exec", "start", "success", "ocr", "exec_in"),
            BlueprintV2Edge("e_capture", "resource", "capture", "capture_source", "ocr", "capture_source"),
            BlueprintV2Edge("e_region", "resource", "region", "region", "ocr", "region"),
            BlueprintV2Edge("e_ok", "exec", "ocr", "success", "ok", "exec_in"),
            BlueprintV2Edge("e_miss", "exec", "ocr", "failure", "miss", "exec_in"),
        ],
    )


def _window() -> WindowInfo:
    return WindowInfo(
        hwnd=4242,
        title="OCR Window",
        rect=RectInfo(20, 30, 1640, 960),
        client_rect=RectInfo(30, 50, 1630, 950),
        class_name="OCRWindow",
        dpi=96,
        process_id=888,
        process_executable=r"C:\Games\Example.exe",
    )


def _provider_registry(provider: _WindowFrameProvider) -> CaptureProviderRegistry:
    registry = CaptureProviderRegistry()
    registry.register(
        CaptureProviderDescriptor(
            provider_id=WGC_PROVIDER_ID,
            source_kinds=frozenset({"window_client"}),
            coordinate_spaces=frozenset({"window_client"}),
            requires_window=True,
            factory=lambda **_kwargs: provider,
        )
    )
    return registry


def _services(
    provider: _WindowFrameProvider,
    *,
    with_window_target: bool = True,
) -> RuntimeServiceBundle:
    lease = SimpleNamespace(
        profile_id="window.target:test",
        resolved_hwnd=4242,
        current_title="OCR Window",
    )
    return RuntimeServiceBundle(
        ocr_backend_registry=OCRBackendRegistry([_WindowOCRAdapter()]),
        capture_provider_registry=_provider_registry(provider),
        window_target_lease_provider=(
            (lambda role: lease if role == "primary" else None)
            if with_window_target
            else None
        ),
        window_target_lease_validator=(
            (lambda incoming: _window() if incoming is lease else None)
            if with_window_target
            else None
        ),
    )


def test_window_client_ocr_runs_canonical_chain_and_closes_owned_provider(
    tmp_path: Path,
) -> None:
    path = tmp_path / "window_ocr.blueprint_v2.json"
    save_blueprint_v2(_project(), path)
    provider = _WindowFrameProvider()

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=path),
        services=_services(provider),
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None and outcome.result.ok is True
    recognition = outcome.result.recognition_results["ocr"]
    assert recognition["text"] == "角色A 188"
    assert recognition["frame_manifest"]["frame_id"] == 1
    assert recognition["frame_manifest"]["captured_at_monotonic"] == 4321.25
    assert recognition["frame_manifest"]["coordinate_space"] == "window_client"
    assert provider.calls == [(None, 1)]
    assert provider.closed is True

    diagnostic = outcome.service_diagnostics["canonical_ocr_product"]
    assert diagnostic["contract"] == CANONICAL_OCR_PRODUCT_CONTRACT
    assert diagnostic["coordinate_space"] == "window_client"
    assert diagnostic["capture_provider_id"] == WGC_PROVIDER_ID
    assert diagnostic["window_target_authority_consumed"] is True
    assert diagnostic["window_target_profile_id"] == "window.target:test"
    assert diagnostic["capture_count"] == 1
    assert diagnostic["closed"] is True
    assert diagnostic["qt_capture_service"] is False
    assert diagnostic["second_runner"] is False


def test_window_region_with_screen_capture_source_fails_before_runner(
    tmp_path: Path,
) -> None:
    path = tmp_path / "mismatched_source.blueprint_v2.json"
    save_blueprint_v2(_project(capture_source="screen"), path)
    provider = _WindowFrameProvider()

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=path),
        services=_services(provider),
    )

    assert outcome.receipt.ok is False
    assert outcome.receipt.terminal_reason == PRODUCT_RUN_MATERIALIZATION_FAILED
    assert outcome.receipt.runner_started is False
    assert (
        outcome.receipt.failure_provenance["error_code"]
        == CANONICAL_OCR_CAPTURE_SOURCE_UNSUPPORTED
    )


def test_window_client_ocr_requires_product_window_target_before_runner(
    tmp_path: Path,
) -> None:
    path = tmp_path / "missing_target.blueprint_v2.json"
    save_blueprint_v2(_project(), path)
    provider = _WindowFrameProvider()

    outcome = run_canonical_product(
        CanonicalProductRunRequest(project_path=path),
        services=_services(provider, with_window_target=False),
    )

    assert outcome.receipt.ok is False
    assert outcome.receipt.terminal_reason == PRODUCT_RUN_MATERIALIZATION_FAILED
    assert outcome.receipt.runner_started is False
    assert (
        outcome.receipt.failure_provenance["error_code"]
        == CANONICAL_OCR_WINDOW_TARGET_REQUIRED
    )


def test_window_ocr_product_source_remains_game_neutral_and_qt_free() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "canonical_ocr_product.py"
    ).read_text(encoding="utf-8")
    assert "DNF" not in source
    assert "automation_studio.ui_qt" not in source
    assert "CaptureService" not in source
    assert "QPixmap" not in source
    assert "QImage" not in source
    assert "run_minimal_runtime_plan(" not in source
