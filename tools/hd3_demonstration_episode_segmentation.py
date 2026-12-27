from __future__ import annotations

"""HD3 empirical inspection + deterministic segmentation projection harness.

This tool consumes the committed HD1 Episode embedded in an HD2R real-smoke
report and calls the formal HD3 projection module.  It never observes input,
never captures pixels, never mutates the HD1 evidence repository, and never
induces/promotes a capability.
"""

import argparse
import json
from pathlib import Path
import sys
import time
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.human_demonstration_episode_segmentation import (  # noqa: E402
    HUMAN_DEMONSTRATION_SEGMENTATION_CONTRACT,
    HUMAN_DEMONSTRATION_SEGMENTATION_SCHEMA,
    project_human_demonstration_segments,
    validate_human_demonstration_segmentation_projection,
)


HD3_HARNESS_SCHEMA = "hd3_real_episode_segmentation_harness_v0_2"
HD3_HARNESS_CONTRACT = (
    "read_existing_hd2r_report_project_exact_committed_hd1_episode_through_formal_hd3_readonly_segmentation_"
    "with_episode_relative_motion_residuals_wheel_gesture_normalization_and_exact_provenance_"
    "no_capture_no_input_observation_no_induction_no_registry_or_runtime_authority_v0_2"
)
DEFAULT_HD2R_REPORT = Path("runs/latest/hd2_real_human_demonstration_smoke/latest_report.json")


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _load_episode(report_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    if not report_path.is_file():
        raise RuntimeError(f"HD3_HD2R_REPORT_NOT_FOUND:{report_path}")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report = _mapping(report, code="HD3_HD2R_REPORT_OBJECT_REQUIRED")
    if report.get("ok") is not True:
        raise RuntimeError("HD3_HD2R_REPORT_NOT_SUCCESSFUL")
    episode = _mapping(report.get("episode"), code="HD3_HD2R_REPORT_EPISODE_REQUIRED")
    return report, episode


def _candidate_counts(projection: Mapping[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for candidate in projection.get("segment_candidates", []):
        if isinstance(candidate, Mapping):
            kind = str(candidate.get("candidate_kind", ""))
            counts[kind] = counts.get(kind, 0) + 1
    return counts


def _run(project_root: Path, report_path: Path) -> int:
    resolved_report = report_path if report_path.is_absolute() else (project_root / report_path)
    resolved_report = resolved_report.resolve(strict=False)
    _source_report, episode = _load_episode(resolved_report)
    projection = project_human_demonstration_segments(episode)
    validate_human_demonstration_segmentation_projection(projection)
    profile = projection["empirical_profile"]
    candidate_counts = _candidate_counts(projection)

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    run_root = project_root / "runs" / "latest" / "hd3_demonstration_episode_segmentation"
    run_dir = run_root / timestamp
    run_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "schema": HD3_HARNESS_SCHEMA,
        "contract": HD3_HARNESS_CONTRACT,
        "ok": True,
        "source_hd2r_report": str(resolved_report),
        "source_episode_id": projection["source_episode_id"],
        "source_episode_content_hash": projection["source_episode_content_hash"],
        "segmentation_schema": HUMAN_DEMONSTRATION_SEGMENTATION_SCHEMA,
        "segmentation_contract": HUMAN_DEMONSTRATION_SEGMENTATION_CONTRACT,
        "projection": projection,
        "summary": {
            "input_event_count": profile["input_event_count"],
            "device_counts": profile["device_counts"],
            "keyboard_pair_count": len(profile["keyboard_lifecycles"]),
            "keyboard_unmatched_count": len(profile["keyboard_unmatched_sequences"]),
            "mouse_button_pair_count": len(profile["mouse_button_lifecycles"]),
            "mouse_button_unmatched_count": len(profile["mouse_button_unmatched_sequences"]),
            "mouse_move_event_count": profile["mouse_move"]["event_count"],
            "mouse_motion_stroke_count": profile["mouse_move"]["stroke_count"],
            "mouse_motion_candidate_eligible_stroke_count": profile["mouse_move"]["candidate_eligible_stroke_count"],
            "mouse_motion_residual_stroke_count": profile["mouse_move"]["residual_stroke_count"],
            "mouse_motion_canonical_point_count": sum(
                int(stroke.get("motion_trace", {}).get("canonical_point_count", 0))
                for stroke in profile["mouse_move"]["strokes"]
            ),
            "mouse_wheel_event_count": profile["mouse_wheel"]["event_count"],
            "mouse_wheel_gesture_count": profile["mouse_wheel"]["gesture_count"],
            "adaptive_mouse_wheel_burst_gap_ms": profile["mouse_wheel"]["adaptive_burst_gap_ms"],
            "residual_evidence_count": projection["residual_evidence_count"],
            "action_counts": dict(profile["action_counts"]),
            "activity_atom_diagnostics": dict(profile["activity_atom_diagnostics"]),
            "scene_anchor_count": profile["scene_anchor_count"],
            "scene_delta_marker_count": len(profile["scene_delta_markers"]),
            "adaptive_mouse_stroke_gap_ms": profile["mouse_move"]["adaptive_stroke_gap_ms"],
            "adaptive_activity_idle_gap_ms": profile["adaptive_activity_idle_gap_ms"],
            "natural_idle_gap_count": len(profile["natural_idle_gap_markers"]),
            "segment_candidate_count": projection["candidate_count"],
            "candidate_counts": candidate_counts,
        },
        "authority": {
            "source_episode_mutated": False,
            "hd1_repository_mutated": False,
            "raw_input_is_capability_truth": False,
            "segment_is_capability_truth": False,
            "unique_partition_claimed": False,
            "capability_semantics_inferred": False,
            "capability_induction_performed": False,
            "promotion_performed": False,
            "registry_mutated": False,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_owned": False,
            "input_observed": False,
            "input_dispatched": False,
        },
    }
    report_path_out = run_dir / "hd3_segmentation_report.json"
    latest_path = run_root / "latest_report.json"
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    report_path_out.write_text(payload, encoding="utf-8")
    latest_path.write_text(payload, encoding="utf-8")

    summary = report["summary"]
    print("Automation Studio / Koyori HD3 Demonstration Episode Segmentation Foundation")
    print("=" * 82)
    print(f"[OK] source_episode={report['source_episode_id']}")
    print(
        "[INFO] input_events={0} keyboard={1} mouse={2}".format(
            summary["input_event_count"],
            summary["device_counts"].get("keyboard", 0),
            summary["device_counts"].get("mouse", 0),
        )
    )
    print(
        "[INFO] keyboard_pairs={0} mouse_button_pairs={1} mouse_moves={2} -> motion_strokes={3} "
        "(eligible={4} residual={5}) -> canonical_points={6}".format(
            summary["keyboard_pair_count"],
            summary["mouse_button_pair_count"],
            summary["mouse_move_event_count"],
            summary["mouse_motion_stroke_count"],
            summary["mouse_motion_candidate_eligible_stroke_count"],
            summary["mouse_motion_residual_stroke_count"],
            summary["mouse_motion_canonical_point_count"],
        )
    )
    print(
        "[INFO] mouse_wheel_events={0} -> wheel_gestures={1} wheel_burst_gap={2}ms residual_evidence={3}".format(
            summary["mouse_wheel_event_count"],
            summary["mouse_wheel_gesture_count"],
            summary["adaptive_mouse_wheel_burst_gap_ms"],
            summary["residual_evidence_count"],
        )
    )
    print(f"[DIAG] action_counts={summary['action_counts']}")
    atom_diag = summary["activity_atom_diagnostics"]
    print(
        "[DIAG] atom_kinds={0} boundary_integrity={1} eligibility={2}".format(
            atom_diag.get("atom_kind_counts", {}),
            atom_diag.get("boundary_integrity_counts", {}),
            atom_diag.get("candidate_eligibility_counts", {}),
        )
    )
    print(
        "[DIAG] motion_classes={0} residual_reasons={1} residual_atoms={2} residual_events={3}".format(
            atom_diag.get("motion_evidence_class_counts", {}),
            atom_diag.get("residual_reason_counts", {}),
            atom_diag.get("residual_atom_count", 0),
            atom_diag.get("residual_event_count", 0),
        )
    )
    residual = atom_diag.get("residual_events", [])
    if residual:
        compact = [
            "#{0}:{1}/{2}/{3}/{4}/{5}".format(
                item.get("sequence"), item.get("device"), item.get("action"),
                item.get("control", ""), item.get("boundary_integrity", ""),
                item.get("residual_reason", ""),
            )
            for item in residual
        ]
        print(f"[DIAG] residual_detail={compact}")
    print(f"[DIAG] mouse_stroke_boundary_reasons={atom_diag.get('mouse_stroke_boundary_reason_counts', {})}")
    print(f"[DIAG] wheel_gesture_boundary_reasons={atom_diag.get('wheel_gesture_boundary_reason_counts', {})}")
    for index, stroke in enumerate(profile["mouse_move"]["strokes"]):
        trace = stroke.get("motion_trace", {})
        print(
            "[MOTION {0}] raw={1} canonical={2} class={3} eligible={4} mouse_held={5} key_events={6} "
            "keys_held={7} boundary={8}->{9} net={10} path={11} straightness={12}".format(
                index,
                stroke.get("event_count", 0),
                trace.get("canonical_point_count", 0),
                stroke.get("motion_evidence_class", ""),
                stroke.get("interaction_candidate_eligible", False),
                stroke.get("held_mouse_buttons", []),
                stroke.get("concurrent_keyboard_controls", []),
                stroke.get("concurrent_keyboard_held_controls", []),
                stroke.get("start_boundary_reason", ""),
                stroke.get("end_boundary_reason", ""),
                trace.get("net_delta", {}),
                trace.get("path_distance_px", 0),
                trace.get("straightness_ratio", 0),
            )
        )
    for index, gesture in enumerate(profile["mouse_wheel"]["gestures"]):
        print(
            "[WHEEL {0}] raw={1} delta={2} direction={3} boundary={4}->{5}".format(
                index,
                gesture.get("event_count", 0),
                gesture.get("total_delta", 0),
                gesture.get("direction", 0),
                gesture.get("start_boundary_reason", ""),
                gesture.get("end_boundary_reason", ""),
            )
        )
    print(
        "[INFO] scene_anchors={0} scene_deltas={1} mouse_stroke_gap={2}ms activity_idle_gap={3}ms".format(
            summary["scene_anchor_count"],
            summary["scene_delta_marker_count"],
            summary["adaptive_mouse_stroke_gap_ms"],
            summary["adaptive_activity_idle_gap_ms"],
        )
    )
    print(f"[INFO] segment_candidates={summary['segment_candidate_count']} by_kind={summary['candidate_counts']}")
    print("[BOUNDARY] overlapping_candidates=True unique_partition=False segment_is_capability=False induction=False")
    print("[BOUNDARY] registry=False blueprint=False runtime_plan=False runner=False capture=False input=False")
    print(f"[INFO] Report: {report_path_out}")
    print("[OK] HD3 read-only segmentation projection passed")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD3 demonstration episode segmentation foundation")
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--report", default=str(DEFAULT_HD2R_REPORT))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    report_path = Path(args.report).expanduser()
    try:
        return _run(project_root, report_path)
    except Exception as exc:
        print(f"[FAIL] HD3 segmentation projection failed: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
