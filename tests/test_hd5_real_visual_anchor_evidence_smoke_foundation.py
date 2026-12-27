from __future__ import annotations

from pathlib import Path

import tools.hd5_real_visual_anchor_evidence_smoke as smoke


def test_hd5_real_smoke_requests_visual_evidence_on_existing_hd2_control_surface() -> None:
    source = Path(smoke.__file__).read_text(encoding="utf-8")
    assert '"record_visual_evidence": True' in source
    assert "CONTROL_HUMAN_DEMONSTRATION_BEGIN" in source
    assert "CONTROL_HUMAN_DEMONSTRATION_END" in source
    assert "visual_evidence_committed" in source
    assert "distinct_artifact_hash_count" in source


def test_hd5_real_smoke_reuses_existing_resident_capture_and_never_generates_input() -> None:
    source = Path(smoke.__file__).read_text(encoding="utf-8")
    forbidden = (
        "SendInput",
        "pyautogui",
        "pynput",
        "mouse_event(",
        "keybd_event(",
        "CreateCaptureSession",
        "WindowsGraphicsCapture",
    )
    for token in forbidden:
        assert token not in source
    assert "_existing_default_resident" in source
    assert "_start_temporary_resident" in source
    assert "second_capture_producer" in source


def test_hd5_launcher_runs_foundation_before_interactive_real_smoke() -> None:
    root = Path(smoke.__file__).resolve().parents[1]
    launcher = (root / "scripts" / "run_hd5_real_visual_anchor_evidence_smoke_keep_open.bat").read_text(encoding="utf-8")
    assert "test_hd5_human_demonstration_visual_anchor_evidence.py" in launcher
    assert "test_hd5_real_visual_anchor_evidence_smoke_foundation.py" in launcher
    assert "tools\\hd5_real_visual_anchor_evidence_smoke.py" in launcher
