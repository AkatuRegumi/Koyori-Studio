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

from automation_studio.human_demonstration_stable_recurrence_core_evidence import (
    validate_human_demonstration_stable_recurrence_core_evidence,
)
from automation_studio.human_demonstration_supervised_semantic_grounding_evidence import (
    HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_CONTRACT,
    HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA,
    prepare_human_demonstration_supervised_semantic_grounding_review,
    project_human_demonstration_supervised_semantic_grounding_evidence,
    validate_human_demonstration_supervised_semantic_grounding_evidence,
)


HD9B_HARNESS_SCHEMA = "hd9b_supervised_semantic_grounding_evidence_harness_report_v0_1"
HD9B_HARNESS_CONTRACT = (
    "explicit_committed_hd9a_plus_human_review_semantic_grounding_evidence_only_"
    "no_semantic_truth_or_capability_promotion_v0_1"
)


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _resolve(project_root: Path, path: Path) -> Path:
    resolved = path if path.is_absolute() else project_root / path
    return resolved.resolve(strict=False)


def _load_hd9a_report(project_root: Path, report_path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = _resolve(project_root, report_path)
    if not resolved.is_file():
        raise RuntimeError(f"HD9B_HD9A_REPORT_NOT_FOUND:{resolved}")
    report = _mapping(
        json.loads(resolved.read_text(encoding="utf-8")),
        code="HD9B_HD9A_REPORT_OBJECT_REQUIRED",
    )
    if report.get("ok") is not True:
        raise RuntimeError(f"HD9B_HD9A_REPORT_NOT_SUCCESSFUL:{resolved}")
    projection = validate_human_demonstration_stable_recurrence_core_evidence(
        _mapping(report.get("projection"), code="HD9B_HD9A_PROJECTION_REQUIRED")
    )
    return resolved, projection


def _prepare_review(project_root: Path, report_path: Path, output_path: Path | None) -> int:
    source_path, hd9a = _load_hd9a_report(project_root, report_path)
    review = prepare_human_demonstration_supervised_semantic_grounding_review(hd9a)
    run_root = project_root / "runs" / "latest" / "hd9b_supervised_semantic_grounding_evidence"
    run_root.mkdir(parents=True, exist_ok=True)
    output = (
        _resolve(project_root, output_path)
        if output_path is not None
        else run_root / "latest_review_template.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")

    print("Automation Studio / Koyori HD9B Supervised Semantic Grounding Review Preparation")
    print("=" * 96)
    print(
        f"[OK] source_hd9a={source_path} stable_cores={review['review_item_count']} "
        "human_review_completed=False"
    )
    for index, item in enumerate(review["review_items"]):
        context = item["review_context"]
        print(
            "[REVIEW {0}] core={1} signature={2} episodes={3} options={4} "
            "atoms={5} within_episode_ambiguous={6}".format(
                index,
                str(item["stable_recurrence_core_candidate_id"]),
                str(item["transition_support_signature_hash"])[7:19],
                context["distinct_episode_count"],
                context["total_member_hypothesis_option_count"],
                ",".join(context["source_segment_atom_kinds"]) or "<none>",
                context["within_episode_member_identity_ambiguous"],
            )
        )
    print("[ACTION] Edit review_items only as instructed, then set human_review_completed=true.")
    print("[ACTION] grounded => fill human_semantic_label + human_transition_description.")
    print("[ACTION] reject => leave grounding text empty and explain in human_notes.")
    print("[ACTION] defer => leave all human text fields empty.")
    print("[BOUNDARY] Human words will be recorded as evidence, not verified semantic truth.")
    print(f"[INFO] Review template: {output}")
    print("[OK] HD9B supervised semantic grounding review template prepared")
    return 0


def _run_review(project_root: Path, report_path: Path, review_path: Path) -> int:
    source_path, hd9a = _load_hd9a_report(project_root, report_path)
    resolved_review = _resolve(project_root, review_path)
    if not resolved_review.is_file():
        raise RuntimeError(f"HD9B_HUMAN_REVIEW_NOT_FOUND:{resolved_review}")
    review = _mapping(
        json.loads(resolved_review.read_text(encoding="utf-8")),
        code="HD9B_HUMAN_REVIEW_OBJECT_REQUIRED",
    )
    projection = project_human_demonstration_supervised_semantic_grounding_evidence(
        hd9a, review
    )
    validate_human_demonstration_supervised_semantic_grounding_evidence(projection)

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    run_root = project_root / "runs" / "latest" / "hd9b_supervised_semantic_grounding_evidence"
    run_dir = run_root / timestamp
    run_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "schema": HD9B_HARNESS_SCHEMA,
        "contract": HD9B_HARNESS_CONTRACT,
        "ok": True,
        "source_hd9a_report": str(source_path),
        "source_hd9a_projection_hash": str(hd9a["projection_hash"]),
        "source_human_review": str(resolved_review),
        "hd9b_schema": HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA,
        "hd9b_contract": HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_CONTRACT,
        "projection": projection,
        "summary": {
            "reviewed_core_count": int(projection["reviewed_stable_recurrence_core_candidate_count"]),
            "grounding_claim_count": int(projection["supervised_semantic_grounding_claim_count"]),
            "rejected_core_count": len(projection["rejected_stable_recurrence_core_candidate_ids"]),
            "deferred_core_count": len(projection["deferred_stable_recurrence_core_candidate_ids"]),
        },
        "authority": {
            "supervised_human_review_consumed": True,
            "human_semantic_grounding_evidence_recorded": bool(
                projection["human_semantic_grounding_evidence_recorded"]
            ),
            "human_claim_is_semantic_truth": False,
            "semantic_grounding_verified": False,
            "semantic_identity_inferred": False,
            "semantic_label_inferred": False,
            "causal_attribution_claimed": False,
            "semantic_effect_inferred": False,
            "semantic_precondition_inferred": False,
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
    output = run_dir / "hd9b_supervised_semantic_grounding_evidence_report.json"
    latest = run_root / "latest_report.json"
    text = json.dumps(report, ensure_ascii=False, indent=2)
    output.write_text(text, encoding="utf-8")
    latest.write_text(text, encoding="utf-8")

    summary = report["summary"]
    print("Automation Studio / Koyori HD9B Supervised Semantic Grounding Evidence")
    print("=" * 96)
    print(
        f"[OK] reviewed_cores={summary['reviewed_core_count']} "
        f"grounded={summary['grounding_claim_count']} rejected={summary['rejected_core_count']} "
        f"deferred={summary['deferred_core_count']}"
    )
    for index, claim in enumerate(projection["supervised_semantic_grounding_claims"]):
        print(
            f"[GROUNDING {index}] core={claim['stable_recurrence_core_candidate_id']} "
            f"label={claim['human_semantic_label']!r} human_authored=True "
            "semantic_truth=False"
        )
    print("[BOUNDARY] supervised_semantic_grounding_evidence=True semantic_grounding_verified=False")
    print("[BOUNDARY] human_claim_is_semantic_truth=False semantic_label_inferred=False causal_attribution=False")
    print("[BOUNDARY] semantic_effect=False capability_boundary=False capability_candidate=False")
    print("[BOUNDARY] registry=False blueprint=False runtime_plan=False runner=False capture=False second_capture=False input=False")
    print(f"[INFO] Report: {output}")
    print("[OK] HD9B human-authored semantic grounding evidence projection passed")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Koyori HD9B supervised semantic grounding evidence"
    )
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--report", required=True, help="Path to a committed HD9A harness report.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--prepare-review",
        nargs="?",
        const="",
        default=None,
        metavar="PATH",
        help="Prepare a deterministic human-review JSON template. If PATH is omitted, write the default latest template.",
    )
    mode.add_argument("--review", help="Consume one completed human-review JSON file.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    report_path = Path(args.report).expanduser()
    try:
        if args.review:
            return _run_review(project_root, report_path, Path(args.review).expanduser())
        output_path = None
        if args.prepare_review not in (None, ""):
            output_path = Path(args.prepare_review).expanduser()
        return _prepare_review(project_root, report_path, output_path)
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
