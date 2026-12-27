from __future__ import annotations

"""HD4 real-Episode structural transition evidence harness.

Consumes the latest successful HD3 report and its referenced HD2R Episode.  It
performs only the formal HD4 read-only projection and writes a diagnostic report.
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

from automation_studio.human_demonstration_segment_transition_evidence import (  # noqa: E402
    HUMAN_DEMONSTRATION_SEGMENT_TRANSITION_CONTRACT,
    HUMAN_DEMONSTRATION_SEGMENT_TRANSITION_SCHEMA,
    project_human_demonstration_segment_transitions,
    validate_human_demonstration_segment_transition_projection,
)


HD4_HARNESS_SCHEMA = "hd4_real_episode_segment_transition_evidence_harness_v0_2"
HD4_HARNESS_CONTRACT = (
    "read_latest_hd3_and_exact_hd2r_episode_project_bounded_structural_transition_evidence_"
    "separate_canonical_observation_transport_metadata_from_state_bearing_support_without_dropping_raw_evidence_"
    "no_causal_attribution_no_capability_semantics_no_induction_no_registry_runtime_capture_or_input_authority_v0_2"
)
DEFAULT_HD3_REPORT = Path("runs/latest/hd3_demonstration_episode_segmentation/latest_report.json")


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _load(project_root: Path, hd3_report_path: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    resolved = hd3_report_path if hd3_report_path.is_absolute() else project_root / hd3_report_path
    resolved = resolved.resolve(strict=False)
    if not resolved.is_file():
        raise RuntimeError(f"HD4_HD3_REPORT_NOT_FOUND:{resolved}")
    hd3_report = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD4_HD3_REPORT_OBJECT_REQUIRED")
    if hd3_report.get("ok") is not True:
        raise RuntimeError("HD4_HD3_REPORT_NOT_SUCCESSFUL")
    segmentation = _mapping(hd3_report.get("projection"), code="HD4_HD3_PROJECTION_REQUIRED")
    source_hd2r = Path(str(hd3_report.get("source_hd2r_report", "")))
    if not source_hd2r.is_absolute():
        source_hd2r = project_root / source_hd2r
    source_hd2r = source_hd2r.resolve(strict=False)
    if not source_hd2r.is_file():
        raise RuntimeError(f"HD4_HD2R_REPORT_NOT_FOUND:{source_hd2r}")
    hd2r_report = _mapping(json.loads(source_hd2r.read_text(encoding="utf-8")), code="HD4_HD2R_REPORT_OBJECT_REQUIRED")
    if hd2r_report.get("ok") is not True:
        raise RuntimeError("HD4_HD2R_REPORT_NOT_SUCCESSFUL")
    episode = _mapping(hd2r_report.get("episode"), code="HD4_HD2R_EPISODE_REQUIRED")
    return hd3_report, episode, segmentation


def _run(project_root: Path, report_path: Path) -> int:
    hd3_report, episode, segmentation = _load(project_root, report_path)
    projection = project_human_demonstration_segment_transitions(episode, segmentation)
    validate_human_demonstration_segment_transition_projection(projection)

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    run_root = project_root / "runs" / "latest" / "hd4_human_demonstration_segment_transition_evidence"
    run_dir = run_root / timestamp
    run_dir.mkdir(parents=True, exist_ok=True)

    unique_paths = sorted({
        path
        for item in projection["segment_transition_evidence"]
        for path in item["changed_leaf_paths"]
    })
    unique_transport_paths = sorted({
        path
        for item in projection["segment_transition_evidence"]
        for path in item["observation_transport_changed_leaf_paths"]
    })
    unique_state_bearing_paths = sorted({
        path
        for item in projection["segment_transition_evidence"]
        for path in item["state_bearing_changed_leaf_paths"]
    })
    by_kind: dict[str, int] = {}
    for item in projection["segment_transition_evidence"]:
        kind = str(item["segment_candidate_kind"])
        by_kind[kind] = by_kind.get(kind, 0) + 1

    report = {
        "schema": HD4_HARNESS_SCHEMA,
        "contract": HD4_HARNESS_CONTRACT,
        "ok": True,
        "source_hd3_report": str(report_path if report_path.is_absolute() else (project_root / report_path).resolve(strict=False)),
        "source_episode_id": projection["source_episode_id"],
        "source_episode_content_hash": projection["source_episode_content_hash"],
        "source_segmentation_projection_hash": projection["source_segmentation_projection_hash"],
        "transition_schema": HUMAN_DEMONSTRATION_SEGMENT_TRANSITION_SCHEMA,
        "transition_contract": HUMAN_DEMONSTRATION_SEGMENT_TRANSITION_CONTRACT,
        "projection": projection,
        "summary": {
            "segment_count": projection["segment_transition_evidence_count"],
            "segments_with_structural_change": projection["segments_with_structural_change"],
            "segments_with_state_bearing_change": projection["segments_with_state_bearing_change"],
            "segments_with_transport_only_change": projection["segments_with_transport_only_change"],
            "segments_without_structural_change": projection["segments_without_structural_change"],
            "segment_kinds": by_kind,
            "unique_changed_leaf_path_count": len(unique_paths),
            "unique_changed_leaf_paths": unique_paths,
            "unique_observation_transport_changed_leaf_path_count": len(unique_transport_paths),
            "unique_observation_transport_changed_leaf_paths": unique_transport_paths,
            "unique_state_bearing_changed_leaf_path_count": len(unique_state_bearing_paths),
            "unique_state_bearing_changed_leaf_paths": unique_state_bearing_paths,
            "source_hd3_candidate_count": int(hd3_report.get("summary", {}).get("segment_candidate_count", 0)),
        },
        "authority": {
            "structural_state_transition_evidence_only": True,
            "causal_attribution_claimed": False,
            "semantic_effect_inferred": False,
            "semantic_precondition_inferred": False,
            "capability_candidate_formed": False,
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
    output = run_dir / "hd4_segment_transition_evidence_report.json"
    latest = run_root / "latest_report.json"
    text = json.dumps(report, ensure_ascii=False, indent=2)
    output.write_text(text, encoding="utf-8")
    latest.write_text(text, encoding="utf-8")

    summary = report["summary"]
    print("Automation Studio / Koyori HD4 Segment State-Transition Evidence Foundation")
    print("=" * 84)
    print(f"[OK] source_episode={report['source_episode_id']}")
    print(
        "[INFO] segments={0} any_structural_change={1} state_bearing_change={2} transport_only={3} no_structural_change={4} by_kind={5}".format(
            summary["segment_count"], summary["segments_with_structural_change"],
            summary["segments_with_state_bearing_change"], summary["segments_with_transport_only_change"],
            summary["segments_without_structural_change"], summary["segment_kinds"],
        )
    )
    print(f"[INFO] unique_changed_leaf_paths={summary['unique_changed_leaf_path_count']} {summary['unique_changed_leaf_paths']}")
    print(
        f"[SUPPORT] transport_paths={summary['unique_observation_transport_changed_leaf_path_count']} "
        f"{summary['unique_observation_transport_changed_leaf_paths']}"
    )
    print(
        f"[SUPPORT] state_bearing_paths={summary['unique_state_bearing_changed_leaf_path_count']} "
        f"{summary['unique_state_bearing_changed_leaf_paths']}"
    )
    for index, item in enumerate(projection["segment_transition_evidence"]):
        atom = ",".join(item.get("segment_atom_kinds", []))
        print(
            "[TRANSITION {0}] kind={1} atom={2} events={3} anchors={4}->{5} qualification={6} "
            "state_bearing={7} transport={8} overlap={9}".format(
                index, item["segment_candidate_kind"], atom,
                len(item["raw_event_sequences"]), item["before_anchor_sequence"], item["after_anchor_sequence"],
                item["transition_support_qualification"], item["state_bearing_changed_leaf_paths"],
                item["observation_transport_changed_leaf_paths"], len(item["overlapping_segment_candidate_ids"]),
            )
        )
    print("[BOUNDARY] transport_metadata_separated=True raw_structural_evidence_preserved=True")
    print("[BOUNDARY] structural_evidence_only=True causal_attribution=False semantic_effect=False capability_candidate=False induction=False")
    print("[BOUNDARY] registry=False blueprint=False runtime_plan=False runner=False capture=False input=False")
    print(f"[INFO] Report: {output}")
    print("[OK] HD4 read-only segment state-transition evidence projection passed")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD4 segment state-transition evidence foundation")
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--report", default=str(DEFAULT_HD3_REPORT))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    report_path = Path(args.report).expanduser()
    try:
        return _run(project_root, report_path)
    except Exception as exc:
        print(f"[FAIL] HD4 transition evidence projection failed: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
