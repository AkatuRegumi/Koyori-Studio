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

from automation_studio.human_demonstration_cross_episode_recurrence_consolidation_evidence import (
    validate_human_demonstration_cross_episode_recurrence_consolidation_evidence,
)
from automation_studio.human_demonstration_stable_recurrence_core_evidence import (
    HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_CONTRACT,
    HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_SCHEMA,
    project_human_demonstration_stable_recurrence_core_evidence,
    validate_human_demonstration_stable_recurrence_core_evidence,
)


HD9A_HARNESS_SCHEMA = "hd9a_stable_recurrence_core_evidence_harness_report_v0_1"
HD9A_HARNESS_CONTRACT = (
    "explicit_committed_hd8c_readonly_exact_signature_recurrence_core_grounding_review_preparation_gate_"
    "no_semantic_identity_or_capability_promotion_v0_1"
)
MAX_PRINTED_CORES = 40
MAX_PRINTED_AMBIGUITIES = 40
MAX_PRINTED_MIXED_RESIDUALS = 40


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _load_hd8c_report(project_root: Path, report_path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = report_path if report_path.is_absolute() else project_root / report_path
    resolved = resolved.resolve(strict=False)
    if not resolved.is_file():
        raise RuntimeError(f"HD9A_HD8C_REPORT_NOT_FOUND:{resolved}")
    report = _mapping(
        json.loads(resolved.read_text(encoding="utf-8")),
        code="HD9A_HD8C_REPORT_OBJECT_REQUIRED",
    )
    if report.get("ok") is not True:
        raise RuntimeError(f"HD9A_HD8C_REPORT_NOT_SUCCESSFUL:{resolved}")
    projection = validate_human_demonstration_cross_episode_recurrence_consolidation_evidence(
        _mapping(report.get("projection"), code="HD9A_HD8C_PROJECTION_REQUIRED")
    )
    return resolved, projection


def _run(project_root: Path, report_path: Path) -> int:
    source_path, hd8c = _load_hd8c_report(project_root, report_path)
    projection = project_human_demonstration_stable_recurrence_core_evidence(hd8c)
    validate_human_demonstration_stable_recurrence_core_evidence(projection)

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    run_root = project_root / "runs" / "latest" / "hd9a_stable_recurrence_core_evidence"
    run_dir = run_root / timestamp
    run_dir.mkdir(parents=True, exist_ok=True)

    report = {
        "schema": HD9A_HARNESS_SCHEMA,
        "contract": HD9A_HARNESS_CONTRACT,
        "ok": True,
        "source_hd8c_report": str(source_path),
        "source_hd8c_projection_hash": str(hd8c["projection_hash"]),
        "source_episode_ids": [str(item["source_episode_id"]) for item in hd8c["source_episode_refs"]],
        "hd9a_schema": HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_SCHEMA,
        "hd9a_contract": HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_CONTRACT,
        "projection": projection,
        "summary": {
            "source_episode_count": len(hd8c["source_episode_refs"]),
            "source_hypothesis_count": len(hd8c["source_hypotheses"]),
            "source_recurrence_set_count": int(hd8c["consolidated_recurrence_set_candidate_count"]),
            "stable_recurrence_core_count": int(projection["stable_recurrence_core_candidate_count"]),
            "within_episode_ambiguity_count": int(
                projection["stable_recurrence_core_within_episode_ambiguity_count"]
            ),
            "insufficient_exact_signature_group_count": int(
                projection["insufficient_exact_signature_recurrence_group_count"]
            ),
            "mixed_signature_recurrence_residual_count": int(
                projection["mixed_signature_recurrence_residual_count"]
            ),
            "mixed_signature_recurrence_residual_retained_count": int(
                projection["mixed_signature_recurrence_residual_retained_count"]
            ),
            "mixed_signature_recurrence_residuals_truncated": bool(
                projection["mixed_signature_recurrence_residuals_truncated"]
            ),
        },
        "authority": {
            "exact_signature_recurrence_core_projection_performed": True,
            "semantic_grounding_review_queue_prepared": bool(
                projection["semantic_grounding_review_queue_prepared"]
            ),
            "support_signature_is_semantic_identity": False,
            "compatible_recurrence_promoted_to_core": False,
            "within_episode_member_choice_performed": False,
            "semantic_grounding_performed": False,
            "semantic_identity_inferred": False,
            "semantic_label_inferred": False,
            "causal_attribution_claimed": False,
            "semantic_effect_inferred": False,
            "capability_boundary_inferred": False,
            "capability_candidate_formed": False,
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

    output = run_dir / "hd9a_stable_recurrence_core_evidence_report.json"
    latest = run_root / "latest_report.json"
    text = json.dumps(report, ensure_ascii=False, indent=2)
    output.write_text(text, encoding="utf-8")
    latest.write_text(text, encoding="utf-8")

    summary = report["summary"]
    print("Automation Studio / Koyori HD9A Stable Recurrence Core Evidence")
    print("=" * 92)
    print(
        f"[OK] source_episodes={summary['source_episode_count']} "
        f"source_hypotheses={summary['source_hypothesis_count']} "
        f"source_recurrence_sets={summary['source_recurrence_set_count']}"
    )
    print(
        f"[INFO] stable_cores={summary['stable_recurrence_core_count']} "
        f"within_episode_ambiguities={summary['within_episode_ambiguity_count']} "
        f"insufficient_exact_signature_groups={summary['insufficient_exact_signature_group_count']} "
        f"mixed_signature_sets={summary['mixed_signature_recurrence_residual_count']} "
        f"retained_mixed_details={summary['mixed_signature_recurrence_residual_retained_count']} "
        f"mixed_details_truncated={summary['mixed_signature_recurrence_residuals_truncated']}"
    )
    for index, candidate in enumerate(projection["stable_recurrence_core_candidates"][:MAX_PRINTED_CORES]):
        print(
            "[CORE {0}] signature={1} episodes={2} member_options={3} exact_pairs={4} "
            "within_episode_ambiguous={5} semantic_identity=<unknown>".format(
                index,
                str(candidate["transition_support_signature_hash"])[7:19],
                candidate["distinct_episode_count"],
                candidate["total_member_hypothesis_option_count"],
                candidate["exact_cross_episode_pair_evidence_count"],
                candidate["within_episode_member_identity_ambiguous"],
            )
        )
    if len(projection["stable_recurrence_core_candidates"]) > MAX_PRINTED_CORES:
        print(
            f"[CORE SUMMARY] printed={MAX_PRINTED_CORES}/"
            f"{len(projection['stable_recurrence_core_candidates'])} details_bounded=True"
        )
    for index, ambiguity in enumerate(
        projection["stable_recurrence_core_within_episode_ambiguities"][:MAX_PRINTED_AMBIGUITIES]
    ):
        print(
            f"[AMBIGUITY {index}] episode={ambiguity['source_episode_id']} "
            f"member_options={ambiguity['candidate_member_hypothesis_count']} "
            "member_identity_resolved=False"
        )
    for index, residual in enumerate(
        projection["mixed_signature_recurrence_residuals"][:MAX_PRINTED_MIXED_RESIDUALS]
    ):
        print(
            f"[MIXED {index}] signatures={residual['distinct_transition_support_signature_count']} "
            "whole_set_core=False compatibility_evidence_preserved=True"
        )
    if projection["mixed_signature_recurrence_residuals_truncated"]:
        print(
            "[MIXED SUMMARY] retained={0}/{1} digest={2} reconstructable_from_committed_hd8c=True".format(
                projection["mixed_signature_recurrence_residual_retained_count"],
                projection["mixed_signature_recurrence_residual_count"],
                projection["mixed_signature_recurrence_residual_stream_digest"],
            )
        )
    print("[BOUNDARY] exact_signature_recurrence_core_evidence=True grounding_review_only=True")
    print("[BOUNDARY] support_signature_is_semantic_identity=False semantic_grounding=False semantic_label=False")
    print("[BOUNDARY] causal_attribution=False semantic_effect=False capability_boundary=False capability_candidate=False")
    print("[BOUNDARY] registry=False blueprint=False runtime_plan=False runner=False capture=False second_capture=False input=False")
    print(f"[INFO] Report: {output}")
    print("[OK] HD9A proposal-only stable recurrence-core evidence projection passed")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD9A stable recurrence-core evidence")
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--report", required=True, help="Path to a committed HD8C harness report.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    report_path = Path(args.report).expanduser()
    try:
        return _run(project_root, report_path)
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
