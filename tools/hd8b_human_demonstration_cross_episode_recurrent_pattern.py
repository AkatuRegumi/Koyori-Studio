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
    validate_human_demonstration_cross_episode_alignment_evidence,
)
from automation_studio.human_demonstration_cross_episode_recurrent_pattern_evidence import (
    HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_CONTRACT,
    HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_SCHEMA,
    project_human_demonstration_cross_episode_recurrent_pattern_evidence,
    validate_human_demonstration_cross_episode_recurrent_pattern_evidence,
)


HD8B_HARNESS_SCHEMA = "hd8b_cross_episode_recurrent_pattern_harness_report_v0_1"
HD8B_HARNESS_CONTRACT = (
    "explicit_committed_hd8a_readonly_three_episode_complete_pair_recurrence_gate_"
    "no_transitive_identity_collapse_no_semantic_or_capability_promotion_v0_1"
)


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _load_hd8a_report(project_root: Path, report_path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = report_path if report_path.is_absolute() else project_root / report_path
    resolved = resolved.resolve(strict=False)
    if not resolved.is_file():
        raise RuntimeError(f"HD8B_HD8A_REPORT_NOT_FOUND:{resolved}")
    report = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD8B_HD8A_REPORT_OBJECT_REQUIRED")
    if report.get("ok") is not True:
        raise RuntimeError(f"HD8B_HD8A_REPORT_NOT_SUCCESSFUL:{resolved}")
    projection = validate_human_demonstration_cross_episode_alignment_evidence(
        _mapping(report.get("projection"), code="HD8B_HD8A_PROJECTION_REQUIRED")
    )
    return resolved, projection


def _run(project_root: Path, report_path: Path) -> int:
    source_path, hd8a = _load_hd8a_report(project_root, report_path)
    projection = project_human_demonstration_cross_episode_recurrent_pattern_evidence(hd8a)
    validate_human_demonstration_cross_episode_recurrent_pattern_evidence(projection)

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    run_root = project_root / "runs" / "latest" / "hd8b_cross_episode_recurrent_pattern_evidence"
    run_dir = run_root / timestamp
    run_dir.mkdir(parents=True, exist_ok=True)

    report = {
        "schema": HD8B_HARNESS_SCHEMA,
        "contract": HD8B_HARNESS_CONTRACT,
        "ok": True,
        "source_hd8a_report": str(source_path),
        "source_hd8a_projection_hash": str(hd8a["projection_hash"]),
        "source_episode_ids": [str(item["source_episode_id"]) for item in hd8a["source_episode_refs"]],
        "hd8b_schema": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_SCHEMA,
        "hd8b_contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENT_PATTERN_CONTRACT,
        "projection": projection,
        "summary": {
            "source_episode_count": len(hd8a["source_episode_refs"]),
            "source_hypothesis_count": len(hd8a["source_hypotheses"]),
            "source_supported_pair_count": int(hd8a["pair_class_counts"]["exact_support_match"])
            + int(hd8a["pair_class_counts"]["compatible_support_not_exact"]),
            "alignment_neighborhood_count": int(projection["alignment_neighborhood_count"]),
            "recurrent_pattern_candidate_count": int(projection["recurrent_pattern_candidate_count"]),
            "pair_only_alignment_residual_count": int(projection["pair_only_alignment_residual_count"]),
            "transitive_bridge_warning_count": int(projection["transitive_bridge_warning_count"]),
            "recurrent_pattern_membership_ambiguity_count": int(
                projection["recurrent_pattern_membership_ambiguity_count"]
            ),
        },
        "authority": {
            "higher_order_cross_episode_grouping_performed": True,
            "three_episode_complete_pair_recurrence_only": True,
            "connected_neighborhoods_are_clusters": False,
            "transitive_identity_collapse_performed": False,
            "recurrence_verified": False,
            "semantic_pattern_truth_inferred": False,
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

    output = run_dir / "hd8b_cross_episode_recurrent_pattern_evidence_report.json"
    latest = run_root / "latest_report.json"
    text = json.dumps(report, ensure_ascii=False, indent=2)
    output.write_text(text, encoding="utf-8")
    latest.write_text(text, encoding="utf-8")

    summary = report["summary"]
    print("Automation Studio / Koyori HD8B Cross-Episode Recurrent Pattern Evidence")
    print("=" * 86)
    print(
        f"[OK] source_episodes={summary['source_episode_count']} "
        f"source_hypotheses={summary['source_hypothesis_count']} "
        f"supported_pairs={summary['source_supported_pair_count']}"
    )
    print(
        f"[INFO] neighborhoods={summary['alignment_neighborhood_count']} "
        f"three_episode_candidates={summary['recurrent_pattern_candidate_count']} "
        f"pair_only_residuals={summary['pair_only_alignment_residual_count']} "
        f"transitive_bridges={summary['transitive_bridge_warning_count']} "
        f"ambiguous_memberships={summary['recurrent_pattern_membership_ambiguity_count']}"
    )
    for index, candidate in enumerate(projection["recurrent_pattern_candidates"]):
        members = candidate["member_hypotheses"]
        print(
            "[RECURRENCE {0}] members={1} pairs={2} exact_signatures={3} ambiguous={4} semantic_identity=<unknown>".format(
                index,
                " | ".join(
                    f"{item['source_episode_id']}:{item['semantic_transition_hypothesis_id']}" for item in members
                ),
                len(candidate["supporting_pair_evidence_ids"]),
                candidate["generalized_support_envelope"]["all_transition_support_signatures_equal"],
                candidate["membership_ambiguous"],
            )
        )
    for index, warning in enumerate(projection["transitive_bridge_warnings"]):
        print(
            f"[BRIDGE {index}] relation={warning['outer_relation']} "
            "transitive_grouping_rejected=True semantic_identity=<unknown>"
        )
    print("[BOUNDARY] recurrence_evidence=True proposal_only=True recurrence_verified=False semantic_identity=False")
    print("[BOUNDARY] transitive_identity_collapse=False causal_attribution=False capability_boundary=False capability_candidate=False")
    print("[BOUNDARY] registry=False blueprint=False runtime_plan=False runner=False capture=False second_capture=False input=False")
    print(f"[INFO] Report: {output}")
    print("[OK] HD8B proposal-only higher-order recurrent-pattern evidence projection passed")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD8B cross-Episode recurrent-pattern evidence")
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--report", required=True, help="Path to a committed HD8A harness report.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    report_path = Path(args.report).expanduser()
    try:
        return _run(project_root, report_path)
    except Exception as exc:
        print(f"[FAIL] HD8B recurrent-pattern evidence failed: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
