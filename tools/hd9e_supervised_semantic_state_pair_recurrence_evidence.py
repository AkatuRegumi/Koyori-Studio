from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time
from typing import Any, Mapping

if __package__ in (None, ""):
    _ROOT = Path(__file__).resolve().parents[1]
    if str(_ROOT) not in sys.path:
        sys.path.insert(0, str(_ROOT))

from automation_studio.supervised_semantic_state_predicate_proposal import (
    SUPERVISED_SEMANTIC_STATE_PREDICATE_PROJECTION_SCHEMA,
    validate_supervised_semantic_state_predicate_proposals,
)
from automation_studio.supervised_semantic_state_pair_recurrence_evidence import (
    SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_CONTRACT,
    SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_PROJECTION_SCHEMA,
    project_supervised_semantic_state_pair_recurrence_evidence,
    validate_supervised_semantic_state_pair_recurrence_evidence,
)


HD9E_HARNESS_SCHEMA = "hd9e_supervised_semantic_state_pair_recurrence_evidence_harness_report_v0_1"
HD9E_HARNESS_CONTRACT = (
    "read_committed_hd9d_projection_only_form_exact_ordered_state_pair_recurrence_evidence_over_"
    "three_distinct_grounded_source_subjects_proposal_only_no_semantic_truth_or_capability_v0_1"
)


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _resolve(project_root: Path, path: Path) -> Path:
    return (path if path.is_absolute() else project_root / path).resolve(strict=False)


def _load_hd9d(project_root: Path, path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD9E_SOURCE_NOT_FOUND:{resolved}")
    payload = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD9E_SOURCE_OBJECT_REQUIRED")
    if payload.get("schema") == SUPERVISED_SEMANTIC_STATE_PREDICATE_PROJECTION_SCHEMA:
        projection = payload
    elif payload.get("ok") is True and isinstance(payload.get("projection"), Mapping):
        projection = dict(payload["projection"])
    else:
        raise RuntimeError(f"HD9E_HD9D_REPORT_OR_PROJECTION_REQUIRED:{resolved}")
    return resolved, validate_supervised_semantic_state_predicate_proposals(projection)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD9E supervised semantic state-pair recurrence evidence")
    parser.add_argument("--project-root", default=".")
    parser.add_argument(
        "--report",
        action="append",
        default=[],
        help="Committed HD9D harness report or raw HD9D projection. May be repeated.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    if not args.report:
        print("[FAIL] HD9E_AT_LEAST_ONE_HD9D_SOURCE_REQUIRED", file=sys.stderr)
        return 1
    try:
        paths: list[str] = []
        sources: list[dict[str, Any]] = []
        for value in args.report:
            path, projection = _load_hd9d(project_root, Path(value).expanduser())
            paths.append(str(path))
            sources.append(projection)

        projection = project_supervised_semantic_state_pair_recurrence_evidence(sources)
        validate_supervised_semantic_state_pair_recurrence_evidence(projection)

        timestamp = time.strftime("%Y%m%d-%H%M%S")
        run_root = project_root / "runs" / "latest" / "hd9e_supervised_semantic_state_pair_recurrence_evidence"
        run_dir = run_root / timestamp
        run_dir.mkdir(parents=True, exist_ok=True)
        report = {
            "schema": HD9E_HARNESS_SCHEMA,
            "contract": HD9E_HARNESS_CONTRACT,
            "ok": True,
            "source_hd9d_reports": paths,
            "hd9e_schema": SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_PROJECTION_SCHEMA,
            "hd9e_contract": SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_CONTRACT,
            "projection": projection,
            "summary": {
                "source_count": int(projection["source_hd9d_projection_count"]),
                "pair_occurrence_count": int(projection["source_state_pair_occurrence_count"]),
                "recurrence_candidate_count": int(projection["semantic_state_pair_recurrence_candidate_count"]),
                "insufficient_recurrence_residual_count": int(projection["insufficient_recurrence_residual_count"]),
                "propagated_hd9d_residual_count": int(projection["propagated_hd9d_residual_count"]),
            },
            "authority": {
                "proposal_only": True,
                "exact_ordered_pair_recurrence_only": True,
                "independence_counted_by_grounded_source_subject": True,
                "natural_language_semantic_parsing_performed": False,
                "semantic_state_truth_verified": False,
                "semantic_transition_verified": False,
                "semantic_precondition_verified": False,
                "semantic_effect_verified": False,
                "capability_boundary_inferred": False,
                "capability_candidate_formed": False,
                "registry_mutated": False,
                "blueprint_materialized": False,
                "runtime_plan_constructed": False,
                "runner_invoked": False,
                "capture_owned": False,
                "input_observed": False,
                "input_dispatched": False,
                "model_inference_performed": False,
            },
        }
        output = run_dir / "hd9e_supervised_semantic_state_pair_recurrence_evidence_report.json"
        latest = run_root / "latest_report.json"
        text = json.dumps(report, ensure_ascii=False, indent=2)
        output.write_text(text, encoding="utf-8")
        latest.write_text(text, encoding="utf-8")

        summary = report["summary"]
        print("Automation Studio / Koyori HD9E Supervised Semantic State-Pair Recurrence Evidence")
        print("=" * 108)
        print(
            f"[OK] sources={summary['source_count']} pair_occurrences={summary['pair_occurrence_count']} "
            f"recurrence_candidates={summary['recurrence_candidate_count']} "
            f"insufficient={summary['insufficient_recurrence_residual_count']} "
            f"propagated_residuals={summary['propagated_hd9d_residual_count']}"
        )
        for index, candidate in enumerate(projection["semantic_state_pair_recurrence_candidates"][:40]):
            print(
                f"[RECURRENCE {index}] subjects={candidate['distinct_grounded_source_subject_count']} "
                f"source_kinds={candidate['source_kinds']} "
                f"before={candidate['before_state_predicate_proposal_id']} -> "
                f"after={candidate['after_state_predicate_proposal_id']} semantic_truth=False"
            )
        if len(projection["semantic_state_pair_recurrence_candidates"]) > 40:
            print("[INFO] recurrence detail truncated in console; full report retains all items")
        print("[BOUNDARY] exact_ordered_pair_recurrence=True independence=grounded_source_subject semantic_identity=False")
        print("[BOUNDARY] precondition_verified=False effect_verified=False capability_candidate=False")
        print("[BOUNDARY] registry=False blueprint=False runtime_plan=False runner=False capture=False input=False model=False")
        print(f"[INFO] Report: {output}")
        print("[OK] HD9E proposal-only exact semantic state-pair recurrence projection passed")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
