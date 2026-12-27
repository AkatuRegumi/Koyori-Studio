from __future__ import annotations

import argparse
import json
from pathlib import Path
import time
import sys
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.human_demonstration_segment_transition_evidence import (
    validate_human_demonstration_segment_transition_projection,
)
from automation_studio.human_demonstration_segment_visual_transition_evidence import (
    validate_human_demonstration_segment_visual_transition_projection,
)
from automation_studio.human_demonstration_semantic_transition_hypothesis import (
    HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_CONTRACT,
    HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_SCHEMA,
    project_human_demonstration_semantic_transition_hypotheses,
    validate_human_demonstration_semantic_transition_hypothesis_projection,
)


HD7_HARNESS_SCHEMA = "hd7_semantic_transition_hypothesis_harness_report_v0_1"
HD7_HARNESS_CONTRACT = (
    "latest_real_hd6_readonly_anonymous_single_episode_transition_hypothesis_gate_"
    "no_semantic_label_no_causal_attribution_no_capability_promotion_v0_1"
)
DEFAULT_HD6_REPORT = Path("runs/latest/hd6_human_demonstration_segment_visual_transition_evidence/latest_report.json")


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _load(project_root: Path, report_path: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    resolved = report_path if report_path.is_absolute() else project_root / report_path
    resolved = resolved.resolve(strict=False)
    if not resolved.is_file():
        raise RuntimeError(f"HD7_HD6_REPORT_NOT_FOUND:{resolved}")
    report = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD7_HD6_REPORT_OBJECT_REQUIRED")
    if report.get("ok") is not True:
        raise RuntimeError("HD7_HD6_REPORT_NOT_SUCCESSFUL")
    hd4 = validate_human_demonstration_segment_transition_projection(
        _mapping(report.get("structural_transition_projection"), code="HD7_HD4_PROJECTION_REQUIRED")
    )
    hd6 = validate_human_demonstration_segment_visual_transition_projection(
        _mapping(report.get("projection"), code="HD7_HD6_PROJECTION_REQUIRED")
    )
    if str(report.get("source_hd5_episode_id", "")) != str(hd6.get("source_episode_id", "")):
        raise RuntimeError("HD7_HD6_REPORT_EPISODE_LINK_MISMATCH")
    return report, hd4, hd6


def _run(project_root: Path, report_path: Path) -> int:
    source_report, hd4, hd6 = _load(project_root, report_path)
    projection = project_human_demonstration_semantic_transition_hypotheses(hd4, hd6)
    validate_human_demonstration_semantic_transition_hypothesis_projection(projection)

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    run_root = project_root / "runs" / "latest" / "hd7_human_demonstration_semantic_transition_hypothesis"
    run_dir = run_root / timestamp
    run_dir.mkdir(parents=True, exist_ok=True)

    report = {
        "schema": HD7_HARNESS_SCHEMA,
        "contract": HD7_HARNESS_CONTRACT,
        "ok": True,
        "source_hd6_report": str((report_path if report_path.is_absolute() else project_root / report_path).resolve(strict=False)),
        "source_episode_id": str(projection["source_episode_id"]),
        "source_hd6_projection_hash": str(hd6["projection_hash"]),
        "hd7_schema": HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_SCHEMA,
        "hd7_contract": HUMAN_DEMONSTRATION_SEMANTIC_TRANSITION_HYPOTHESIS_CONTRACT,
        "projection": projection,
        "summary": {
            "source_segment_count": int(projection["source_segment_count"]),
            "hypothesis_count": int(projection["semantic_transition_hypothesis_count"]),
            "insufficient_support_count": int(projection["insufficient_transition_support_count"]),
            "support_kind_counts": dict(projection["support_kind_counts"]),
            "causally_ambiguous_hypotheses": sum(
                1 for item in projection["semantic_transition_hypotheses"] if item["causal_ambiguity_present"]
            ),
            "distinct_transition_support_signatures": len({
                item["transition_support_signature_hash"] for item in projection["semantic_transition_hypotheses"]
            }),
            "source_hd6_visual_change_segments": int(hd6["segments_with_visual_change"]),
            "source_hd6_pixel_change_segments": int(hd6["segments_with_pixel_change"]),
            "source_hd4_state_bearing_segments": int(hd4["segments_with_state_bearing_change"]),
        },
        "authority": {
            "single_episode_hypothesis_only": True,
            "anonymous_transition_hypothesis_only": True,
            "semantic_label_inferred": False,
            "causal_attribution_claimed": False,
            "semantic_effect_inferred": False,
            "semantic_precondition_inferred": False,
            "cross_episode_alignment_performed": False,
            "capability_candidate_formed": False,
            "capability_induction_performed": False,
            "registry_mutated": False,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_owned": False,
            "second_capture_producer": False,
            "input_observed": False,
            "input_dispatched": False,
        },
    }
    output = run_dir / "hd7_semantic_transition_hypothesis_report.json"
    latest = run_root / "latest_report.json"
    text = json.dumps(report, ensure_ascii=False, indent=2)
    output.write_text(text, encoding="utf-8")
    latest.write_text(text, encoding="utf-8")

    summary = report["summary"]
    print("Automation Studio / Koyori HD7 Semantic Transition Hypothesis Foundation")
    print("=" * 86)
    print(f"[OK] source_episode={report['source_episode_id']}")
    print(
        "[INFO] segments={0} hypotheses={1} insufficient={2} support_kinds={3}".format(
            summary["source_segment_count"], summary["hypothesis_count"],
            summary["insufficient_support_count"], summary["support_kind_counts"],
        )
    )
    print(
        f"[SUPPORT] hd4_state_bearing={summary['source_hd4_state_bearing_segments']} "
        f"hd6_visual_change={summary['source_hd6_visual_change_segments']} "
        f"hd6_pixel_change={summary['source_hd6_pixel_change_segments']} "
        f"distinct_support_signatures={summary['distinct_transition_support_signatures']} "
        f"causally_ambiguous={summary['causally_ambiguous_hypotheses']}"
    )
    for index, item in enumerate(projection["semantic_transition_hypotheses"]):
        shape = item["visual_support_shape"]
        print(
            "[HYPOTHESIS {0}] kind={1} atom={2} support={3} anchors={4}->{5} "
            "state_paths={6} visual_tiles={7} competing={8} signature={9} semantic_label=<unknown>".format(
                index,
                item["segment_candidate_kind"],
                ",".join(item.get("segment_atom_kinds", [])),
                item["support_kind"],
                item["before_anchor_sequence"],
                item["after_anchor_sequence"],
                len(item["state_bearing_support_shape"]),
                len(shape["changed_support_tile_coordinates"]),
                len(item["competing_supported_segment_candidate_ids"]),
                item["transition_support_signature_hash"][7:19],
            )
        )
    for index, item in enumerate(projection["insufficient_transition_support_segments"]):
        print(
            "[INSUFFICIENT {0}] kind={1} atom={2} anchors={3}->{4} reasons={5}".format(
                index,
                item["segment_candidate_kind"],
                ",".join(item.get("segment_atom_kinds", [])),
                item["before_anchor_sequence"],
                item["after_anchor_sequence"],
                item["insufficient_support_reasons"],
            )
        )
    print("[BOUNDARY] single_episode=True anonymous_hypothesis=True cross_episode_alignment=False")
    print("[BOUNDARY] semantic_label=False causal_attribution=False semantic_effect=False capability_candidate=False induction=False")
    print("[BOUNDARY] registry=False blueprint=False runtime_plan=False runner=False capture=False second_capture=False input=False")
    print(f"[INFO] Report: {output}")
    print("[OK] HD7 proposal-only semantic transition hypothesis projection passed")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD7 semantic transition hypothesis foundation")
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--report", default=str(DEFAULT_HD6_REPORT))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    report_path = Path(args.report).expanduser()
    try:
        return _run(project_root, report_path)
    except Exception as exc:
        print(f"[FAIL] HD7 semantic transition hypothesis projection failed: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
