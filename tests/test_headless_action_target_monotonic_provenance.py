from __future__ import annotations

import pytest

from automation_studio.output_dispatch_final_admission import (
    evaluate_output_dispatch_final_admission,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.runner import (
    _recognition_frame_lineage,
    _recognition_target_final_admission_policy,
)


def _recognition_from_frame(frame: FrameSnapshot) -> dict:
    return {
        "schema_version": "recognition_result_v1",
        "result_type": "multi_template_match",
        "evidence_origin": "real_capture",
        "ok": True,
        "matched": True,
        "hit": True,
        "coordinate_space": "screen",
        "center": {"x": 677, "y": 694},
        "frame_manifest": frame.to_manifest(include_data=False),
    }


def _action_target_from_recognition(recognition: dict, *, max_age_ms: float) -> dict:
    lineage = _recognition_frame_lineage(recognition)
    policy = _recognition_target_final_admission_policy(
        recognition,
        max_issue_source_frame_age_ms=max_age_ms,
    )
    return {
        "schema_version": "action_target_v1",
        "ok": True,
        "x": 677,
        "y": 694,
        "coordinate_space": "screen",
        "metadata": {
            "source_frame_manifest": dict(lineage["frame_manifest"]),
            "source_frame_captured_at_monotonic": float(
                lineage["captured_at_monotonic"]
            ),
            "max_dispatch_source_frame_age_ms": float(max_age_ms),
            "target_reference_kind": "spatial",
            "dispatch_final_admission": policy,
        },
    }


def test_headless_frame_manifest_carries_monotonic_source_provenance_into_final_admission() -> None:
    frame = FrameSnapshot(
        width=2,
        height=2,
        data=b"\x00" * 16,
        bytes_per_line=8,
        frame_id=7,
        timestamp="2026-09-27T15:43:53.248+00:00",
        source="screen_mss",
        provider_id="screen_mss_headless",
        coordinate_space="screen",
        region=(0, 0, 2, 2),
        captured_at_monotonic=100.0,
    )
    recognition = _recognition_from_frame(frame)
    lineage = _recognition_frame_lineage(recognition)

    assert recognition["frame_manifest"]["captured_at_monotonic"] == 100.0
    assert lineage["captured_at_monotonic"] == 100.0

    target = _action_target_from_recognition(recognition, max_age_ms=1000.0)
    assert target["metadata"]["source_frame_captured_at_monotonic"] == 100.0
    assert (
        target["metadata"]["dispatch_final_admission"][
            "source_frame_captured_at_monotonic"
        ]
        == 100.0
    )

    result = evaluate_output_dispatch_final_admission(
        {"action_target": target},
        issue_boundary_monotonic=100.250,
    )
    assert result.admitted is True
    assert result.reason == "exact_pre_issue_checks_passed"
    assert result.source_frame_age_ms == pytest.approx(250.0)


def test_utc_timestamp_never_substitutes_for_missing_monotonic_provenance() -> None:
    frame = FrameSnapshot(
        width=2,
        height=2,
        data=b"\x00" * 16,
        bytes_per_line=8,
        frame_id=8,
        timestamp="2026-09-27T15:43:53.248+00:00",
        source="screen_mss",
        provider_id="screen_mss_headless",
        coordinate_space="screen",
        region=(0, 0, 2, 2),
    )
    recognition = _recognition_from_frame(frame)
    target = _action_target_from_recognition(recognition, max_age_ms=1000.0)

    result = evaluate_output_dispatch_final_admission(
        {"action_target": target},
        issue_boundary_monotonic=100.250,
    )
    assert result.admitted is False
    assert result.reason == "source_frame_timestamp_missing_at_issue"
    assert result.source_frame_age_ms is None
