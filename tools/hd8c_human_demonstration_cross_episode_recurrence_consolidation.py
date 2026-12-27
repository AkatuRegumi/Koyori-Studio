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

from automation_studio.human_demonstration_cross_episode_recurrent_pattern_evidence import (
    validate_human_demonstration_cross_episode_recurrent_pattern_evidence,
)
from automation_studio.human_demonstration_cross_episode_recurrence_consolidation_evidence import (
    HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_CONTRACT,
    HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_SCHEMA,
    project_human_demonstration_cross_episode_recurrence_consolidation_evidence,
    validate_human_demonstration_cross_episode_recurrence_consolidation_evidence,
)


HD8C_HARNESS_SCHEMA = "hd8c_cross_episode_recurrence_consolidation_harness_report_v0_1"
HD8C_HARNESS_CONTRACT = (
    "explicit_committed_hd8b_readonly_maximal_complete_pair_multi_episode_recurrence_consolidation_gate_"
    "no_connected_component_or_transitive_semantic_identity_collapse_no_capability_or_execution_promotion_v0_1"
)
MAX_PRINTED_SETS = 40
MAX_PRINTED_OVERLAP_RESIDUALS = 40


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _load_hd8b_report(project_root: Path, report_path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = report_path if report_path.is_absolute() else project_root / report_path
    resolved = resolved.resolve(strict=False)
    if not resolved.is_file():
        raise RuntimeError(f"HD8C_HD8B_REPORT_NOT_FOUND:{resolved}")
    report = _mapping(
        json.loads(resolved.read_text(encoding="utf-8")),
        code="HD8C_HD8B_REPORT_OBJECT_REQUIRED",
    )
    if report.get("ok") is not True:
        raise RuntimeError(f"HD8C_HD8B_REPORT_NOT_SUCCESSFUL:{resolved}")
    projection = validate_human_demonstration_cross_episode_recurrent_pattern_evidence(
        _mapping(report.get("projection"), code="HD8C_HD8B_PROJECTION_REQUIRED")
    )
    return resolved, projection


def _run(project_root: Path, report_path: Path) -> int:
    source_path, hd8b = _load_hd8b_report(project_root, report_path)
    projection = project_human_demonstration_cross_episode_recurrence_consolidation_evidence(hd8b)
    validate_human_demonstration_cross_episode_recurrence_consolidation_evidence(projection)

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    run_root = project_root / "runs" / "latest" / "hd8c_cross_episode_recurrence_consolidation_evidence"
    run_dir = run_root / timestamp
    run_dir.mkdir(parents=True, exist_ok=True)

    report = {
        "schema": HD8C_HARNESS_SCHEMA,
        "contract": HD8C_HARNESS_CONTRACT,
        "ok": True,
        "source_hd8b_report": str(source_path),
        "source_hd8b_projection_hash": str(hd8b["projection_hash"]),
        "source_episode_ids": [str(item["source_episode_id"]) for item in hd8b["source_episode_refs"]],
        "hd8c_schema": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_SCHEMA,
        "hd8c_contract": HUMAN_DEMONSTRATION_CROSS_EPISODE_RECURRENCE_CONSOLIDATION_CONTRACT,
        "projection": projection,
        "summary": {
            "source_episode_count": len(hd8b["source_episode_refs"]),
            "source_hypothesis_count": len(hd8b["source_hypotheses"]),
            "source_recurrent_triangle_count": int(hd8b["recurrent_pattern_candidate_count"]),
            "consolidated_recurrence_set_count": int(projection["consolidated_recurrence_set_candidate_count"]),
            "multi_episode_consolidated_set_count": int(projection["multi_episode_consolidated_recurrence_set_count"]),
            "three_episode_maximal_set_count": int(projection["three_episode_maximal_recurrence_set_count"]),
            "non_mergeable_overlap_residual_count": int(projection["non_mergeable_overlap_residual_count"]),
            "non_mergeable_overlap_residual_retained_count": int(
                projection["non_mergeable_overlap_residual_retained_count"]
            ),
            "non_mergeable_overlap_residuals_truncated": bool(
                projection["non_mergeable_overlap_residuals_truncated"]
            ),
            "membership_ambiguity_count": int(projection["recurrence_set_membership_ambiguity_count"]),
            "triangle_consolidation_ambiguity_count": int(projection["triangle_consolidation_ambiguity_count"]),
        },
        "authority": {
            "recurrence_consolidation_performed": True,
            "source_triangles_required": True,
            "maximal_complete_pair_sets_only": True,
            "connected_components_are_clusters": False,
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

    output = run_dir / "hd8c_cross_episode_recurrence_consolidation_evidence_report.json"
    latest = run_root / "latest_report.json"
    text = json.dumps(report, ensure_ascii=False, indent=2)
    output.write_text(text, encoding="utf-8")
    latest.write_text(text, encoding="utf-8")

    summary = report["summary"]
    print("Automation Studio / Koyori HD8C Cross-Episode Recurrence Consolidation Evidence")
    print("=" * 90)
    print(
        f"[OK] source_episodes={summary['source_episode_count']} "
        f"source_hypotheses={summary['source_hypothesis_count']} "
        f"source_triangles={summary['source_recurrent_triangle_count']}"
    )
    print(
        f"[INFO] consolidated_sets={summary['consolidated_recurrence_set_count']} "
        f"multi_episode_sets={summary['multi_episode_consolidated_set_count']} "
        f"three_episode_sets={summary['three_episode_maximal_set_count']} "
        f"non_mergeable_overlaps={summary['non_mergeable_overlap_residual_count']} "
        f"retained_overlap_details={summary['non_mergeable_overlap_residual_retained_count']} "
        f"overlap_details_truncated={summary['non_mergeable_overlap_residuals_truncated']} "
        f"membership_ambiguities={summary['membership_ambiguity_count']} "
        f"triangle_ambiguities={summary['triangle_consolidation_ambiguity_count']}"
    )
    for index, candidate in enumerate(projection["consolidated_recurrence_set_candidates"][:MAX_PRINTED_SETS]):
        print(
            "[SET {0}] members={1} complete_pairs={2}/{3} source_triangles={4} ambiguous={5} semantic_identity=<unknown>".format(
                index,
                candidate["member_count"],
                candidate["supporting_pair_count"],
                candidate["required_complete_pair_count"],
                candidate["source_recurrent_pattern_candidate_count"],
                candidate["membership_ambiguous"],
            )
        )
    if len(projection["consolidated_recurrence_set_candidates"]) > MAX_PRINTED_SETS:
        print(
            f"[SET SUMMARY] printed={MAX_PRINTED_SETS}/"
            f"{len(projection['consolidated_recurrence_set_candidates'])} details_bounded=True"
        )
    for index, residual in enumerate(
        projection["non_mergeable_overlap_residuals"][:MAX_PRINTED_OVERLAP_RESIDUALS]
    ):
        print(
            f"[OVERLAP {index}] overlap_members={residual['overlap_member_count']} "
            f"blocked_relations={residual['blocking_relation_count']} "
            "union_rejected=True semantic_identity=<unknown>"
        )
    if len(projection["non_mergeable_overlap_residuals"]) > MAX_PRINTED_OVERLAP_RESIDUALS:
        print(
            f"[OVERLAP DETAIL SUMMARY] printed={MAX_PRINTED_OVERLAP_RESIDUALS}/"
            f"{len(projection['non_mergeable_overlap_residuals'])} retained_details=True"
        )
    if projection["non_mergeable_overlap_residuals_truncated"]:
        print(
            "[OVERLAP SUMMARY] retained={0}/{1} digest={2} reconstructable_from_committed_hd8b=True".format(
                projection["non_mergeable_overlap_residual_retained_count"],
                projection["non_mergeable_overlap_residual_count"],
                projection["non_mergeable_overlap_residual_stream_digest"],
            )
        )
    print("[BOUNDARY] consolidation_evidence=True proposal_only=True recurrence_verified=False semantic_identity=False")
    print("[BOUNDARY] connected_component_cluster=False transitive_identity_collapse=False causal_attribution=False")
    print("[BOUNDARY] capability_boundary=False capability_candidate=False registry=False blueprint=False runtime_plan=False")
    print("[BOUNDARY] runner=False capture=False second_capture=False input=False")
    print(f"[INFO] Report: {output}")
    print("[OK] HD8C proposal-only recurrence consolidation evidence projection passed")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD8C cross-Episode recurrence consolidation evidence")
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--report", required=True, help="Path to a committed HD8B harness report.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    report_path = Path(args.report).expanduser()
    try:
        return _run(project_root, report_path)
    except Exception as exc:
        print(f"[FAIL] HD8C recurrence consolidation evidence failed: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
