from __future__ import annotations

from automation_studio.runtime_plan.headless_screen_capture import (
    SCREEN_MSS_HEADLESS_CAPTURE_CONTRACT,
    SCREEN_MSS_HEADLESS_CAPTURE_SMOKE_SCHEMA,
    build_screen_mss_headless_capture_smoke,
    check_screen_headless_capture_smoke_payload,
    render_screen_headless_capture_smoke_text,
)
from automation_studio.runtime_plan.capture_contract import HEADLESS_FRAME_SCHEMA


def test_screen_mss_headless_capture_smoke_contract_or_fallback(tmp_path):
    payload = build_screen_mss_headless_capture_smoke(output_dir=tmp_path)
    assert payload["schema_version"] == SCREEN_MSS_HEADLESS_CAPTURE_SMOKE_SCHEMA
    assert payload["contract"] == SCREEN_MSS_HEADLESS_CAPTURE_CONTRACT
    assert payload["ok"] is True
    assert not check_screen_headless_capture_smoke_payload(payload)
    frame = payload["frame_manifest"]
    assert frame["schema_version"] == HEADLESS_FRAME_SCHEMA
    assert frame["data_included"] is False
    assert frame["data_size"] > 0
    assert float(frame["captured_at_monotonic"]) > 0.0
    metadata = frame["metadata"]
    assert metadata["no_qpixmap"] is True
    assert metadata["no_qimage"] is True
    assert metadata["no_qobject"] is True
    assert metadata["no_qt_capture_service"] is True
    assert (tmp_path / "screen_headless_capture_smoke.json").exists()
    assert (tmp_path / "screen_headless_capture_smoke.txt").exists()


def test_screen_mss_headless_capture_text_mentions_boundary(tmp_path):
    payload = build_screen_mss_headless_capture_smoke(output_dir=tmp_path)
    text = render_screen_headless_capture_smoke_text(payload)
    assert "Screen MSS Headless Capture Smoke" in text
    assert "No QPixmap" in text or "QPixmap" in text
    assert "Frame:" in text
