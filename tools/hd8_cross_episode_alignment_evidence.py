from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.human_demonstration_cross_episode_alignment_evidence import (
    HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CONTRACT,
    HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_SCHEMA,
    project_human_demonstration_cross_episode_alignment_evidence,
    validate_human_demonstration_cross_episode_alignment_evidence,
)
from automation_studio.human_demonstration_semantic_transition_hypothesis import (
    validate_human_demonstration_semantic_transition_hypothesis_projection,
)


HD8_HARNESS_SCHEMA = "hd8_cross_episode_alignment_evidence_harness_report_v0_1"
HD8_HARNESS_CONTRACT = (
    "explicit_multi_hd7_report_readonly_cross_episode_alignment_evidence_gate_"
    "proposal_only_no_semantic_identity_no_capability_promotion_v0_1"
)


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _load_hd7_report(project_root: Path, report_path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = report_path if report_path.is_absolute() else project_root / report_path
    resolved = resolved.resolve(strict=False)
    if not resolved.is_file():
        raise RuntimeError(f"HD8_HD7_REPORT_NOT_FOUND:{resolved}")
    report = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD8_HD7_REPORT_OBJECT_REQUIRED")
    if report.get("ok") is not True:
        raise RuntimeError(f"HD8_HD7_REPORT_NOT_SUCCESSFUL:{resolved}")
    projection = validate_human_demonstration_semantic_transition_hypothesis_projection(
        _mapping(report.get("projection"), code="HD8_HD7_PROJECTION_REQUIRED")
    )
    return resolved, projection


def _run(project_root: Path, report_paths: list[Path]) -> int:
    if len(report_paths) < 2:
        raise RuntimeError("HD8_AT_LEAST_TWO_HD7_REPORTS_REQUIRED")
    loaded = [_load_hd7_report(project_root, path) for path in report_paths]
    projection = project_human_demonstration_cross_episode_alignment_evidence([item[1] for item in loaded])
    validate_human_demonstration_cross_episode_alignment_evidence(projection)

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    run_root = project_root / "runs" / "latest" / "hd8_cross_episode_alignment_evidence"
    run_dir = run_root / timestamp
    run_dir.mkdir(parents=True, exist_ok=True)

    report = {
        "schema": HD8_HARNESS_SCHEMA,
        "contract": HD8_HARNESS_CONTRACT,
        "ok": True,
        "source_hd7_reports": [str(item[0]) for item in loaded],
        "source_episode_ids": [str(item[1]["source_episode_id"]) for item in loaded],
        "hd8_schema": HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_SCHEMA,
        "hd8_contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_ALIGNMENT_CONTRACT,
        "projection": projection,
        "summary": {
            "source_episode_count": int(projection["source_episode_count"]),
            "source_hypothesis_count": int(projection["source_hypothesis_count"]),
            "pair_count": int(projection["pairwise_alignment_evidence_count"]),
            "pair_class_counts": dict(projection["pair_class_counts"]),
            "alignment_candidate_count": int(projection["alignment_candidate_count"]),
            "unmatched_hypothesis_count": int(projection["unmatched_hypothesis_count"]),
            "ambiguous_membership_count": int(projection["ambiguous_membership_count"]),
        },
        "authority": {
            "cross_episode_alignment_performed": True,
            "cross_episode_verified": False,
            "semantic_identity_inferred": False,
            "semantic_label_inferred": False,
            "causal_attribution_claimed": False,
            "capability_boundary_inferred": False,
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
    output = run_dir / "hd8_cross_episode_alignment_evidence_report.json"
    latest = run_root / "latest_report.json"
    text = json.dumps(report, ensure_ascii=False, indent=2)
    output.write_text(text, encoding="utf-8")
    latest.write_text(text, encoding="utf-8")

    summary = report["summary"]
    print("Automation Studio / Koyori HD8A Cross-Episode Alignment Evidence")
    print("=" * 86)
    print(f"[OK] source_episodes={summary['source_episode_count']} source_hypotheses={summary['source_hypothesis_count']}")
    print(
        f"[INFO] pairs={summary['pair_count']} classes={summary['pair_class_counts']} "
        f"candidates={summary['alignment_candidate_count']} unmatched={summary['unmatched_hypothesis_count']} "
        f"ambiguous={summary['ambiguous_membership_count']}"
    )
    for index, candidate in enumerate(projection["alignment_candidates"]):
        members = candidate["member_hypotheses"]
        print(
            "[ALIGNMENT {0}] support={1} members={2}:{3} <-> {4}:{5} ambiguous={6} semantic_identity=<unknown>".format(
                index,
                candidate["support_level"],
                members[0]["source_episode_id"],
                members[0]["semantic_transition_hypothesis_id"],
                members[1]["source_episode_id"],
                members[1]["semantic_transition_hypothesis_id"],
                candidate["membership_ambiguous"],
            )
        )
    print("[BOUNDARY] cross_episode_alignment=True proposal_only=True semantic_identity=False semantic_label=False")
    print("[BOUNDARY] causal_attribution=False capability_boundary=False capability_candidate=False induction=False")
    print("[BOUNDARY] registry=False blueprint=False runtime_plan=False runner=False capture=False second_capture=False input=False")
    print(f"[INFO] Report: {output}")
    print("[OK] HD8A proposal-only cross-Episode alignment evidence projection passed")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD8A cross-Episode alignment evidence")
    parser.add_argument("--project-root", default=".")
    parser.add_argument(
        "--report",
        action="append",
        default=[],
        help="Path to an HD7 harness report; specify at least twice for independent Episodes.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    report_paths = [Path(value).expanduser() for value in args.report]
    try:
        return _run(project_root, report_paths)
    except Exception as exc:
        print(f"[FAIL] HD8A cross-Episode alignment evidence failed: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
