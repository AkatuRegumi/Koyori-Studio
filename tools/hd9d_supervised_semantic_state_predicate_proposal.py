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

from automation_studio.supervised_typed_semantic_transition_proposal import (
    SUPERVISED_TYPED_SEMANTIC_TRANSITION_PROJECTION_SCHEMA,
    validate_supervised_typed_semantic_transition_proposals,
)
from automation_studio.supervised_semantic_state_predicate_proposal import (
    SUPERVISED_SEMANTIC_STATE_PREDICATE_CONTRACT,
    SUPERVISED_SEMANTIC_STATE_PREDICATE_PROJECTION_SCHEMA,
    project_supervised_semantic_state_predicate_proposals,
    validate_supervised_semantic_state_predicate_proposals,
)

HD9D_HARNESS_SCHEMA = "hd9d_supervised_semantic_state_predicate_proposal_harness_report_v0_1"
HD9D_HARNESS_CONTRACT = (
    "exact_hd9c_to_opaque_machine_comparable_state_predicate_and_ordered_pair_proposal_only_no_semantic_parsing_or_capability_v0_1"
)


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _resolve(project_root: Path, path: Path) -> Path:
    return (path if path.is_absolute() else project_root / path).resolve(strict=False)


def _load_hd9c(project_root: Path, path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD9D_SOURCE_NOT_FOUND:{resolved}")
    payload = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD9D_SOURCE_OBJECT_REQUIRED")
    if payload.get("schema") == SUPERVISED_TYPED_SEMANTIC_TRANSITION_PROJECTION_SCHEMA:
        projection = payload
    elif payload.get("ok") is True and isinstance(payload.get("projection"), Mapping):
        projection = dict(payload["projection"])
    else:
        raise RuntimeError(f"HD9D_HD9C_REPORT_OR_PROJECTION_REQUIRED:{resolved}")
    return resolved, validate_supervised_typed_semantic_transition_proposals(projection)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD9D supervised semantic-state predicate proposal")
    parser.add_argument("--project-root", default=".")
    parser.add_argument(
        "--report",
        action="append",
        default=[],
        help="Committed HD9C harness report or raw HD9C projection. May be repeated.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    if not args.report:
        print("[FAIL] HD9D_AT_LEAST_ONE_HD9C_SOURCE_REQUIRED", file=sys.stderr)
        return 1
    try:
        paths: list[str] = []
        sources: list[dict[str, Any]] = []
        for value in args.report:
            path, projection = _load_hd9c(project_root, Path(value).expanduser())
            paths.append(str(path))
            sources.append(projection)
        projection = project_supervised_semantic_state_predicate_proposals(sources)
        validate_supervised_semantic_state_predicate_proposals(projection)

        timestamp = time.strftime("%Y%m%d-%H%M%S")
        run_root = project_root / "runs" / "latest" / "hd9d_supervised_semantic_state_predicate_proposal"
        run_dir = run_root / timestamp
        run_dir.mkdir(parents=True, exist_ok=True)
        report = {
            "schema": HD9D_HARNESS_SCHEMA,
            "contract": HD9D_HARNESS_CONTRACT,
            "ok": True,
            "source_hd9c_reports": paths,
            "hd9d_schema": SUPERVISED_SEMANTIC_STATE_PREDICATE_PROJECTION_SCHEMA,
            "hd9d_contract": SUPERVISED_SEMANTIC_STATE_PREDICATE_CONTRACT,
            "projection": projection,
            "summary": {
                "source_count": int(projection["source_hd9c_projection_count"]),
                "predicate_count": int(projection["semantic_state_predicate_proposal_count"]),
                "state_pair_count": int(projection["semantic_state_pair_signature_proposal_count"]),
                "repeated_exact_pair_signature_count": int(projection["exact_ordered_pair_signature_repeat_count"]),
                "propagated_hd9c_residual_count": int(projection["propagated_hd9c_residual_count"]),
            },
            "authority": {
                "proposal_only": True,
                "textual_normalization_only": True,
                "natural_language_semantic_parsing_performed": False,
                "semantic_state_truth_verified": False,
                "ordered_pair_signature_is_semantic_identity_truth": False,
                "semantic_precondition_inferred": False,
                "semantic_effect_inferred": False,
                "causal_attribution_claimed": False,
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
        output = run_dir / "hd9d_supervised_semantic_state_predicate_proposal_report.json"
        latest = run_root / "latest_report.json"
        text = json.dumps(report, ensure_ascii=False, indent=2)
        output.write_text(text, encoding="utf-8")
        latest.write_text(text, encoding="utf-8")

        summary = report["summary"]
        print("Automation Studio / Koyori HD9D Supervised Semantic-State Predicate Proposal")
        print("=" * 104)
        print(
            f"[OK] sources={summary['source_count']} predicates={summary['predicate_count']} "
            f"state_pairs={summary['state_pair_count']} repeated_exact_pairs={summary['repeated_exact_pair_signature_count']} "
            f"propagated_residuals={summary['propagated_hd9c_residual_count']}"
        )
        for index, pair in enumerate(projection["semantic_state_pair_signature_proposals"][:40]):
            print(
                f"[PAIR {index}] source={pair['source_kind']} label={pair['human_semantic_label']!r} "
                f"before={pair['before_state_predicate_proposal_id']} -> after={pair['after_state_predicate_proposal_id']} "
                f"semantic_identity=False"
            )
        if len(projection["semantic_state_pair_signature_proposals"]) > 40:
            print("[INFO] state-pair detail truncated in console; full report retains all items")
        print("[BOUNDARY] opaque_human_state_literals=True textual_normalization_only=True semantic_parsing=False")
        print("[BOUNDARY] exact_text_or_pair_equality_is_semantic_truth=False precondition=False effect=False capability_candidate=False")
        print("[BOUNDARY] registry=False blueprint=False runtime_plan=False runner=False capture=False input=False model=False")
        print(f"[INFO] Report: {output}")
        print("[OK] HD9D proposal-only semantic-state predicate projection passed")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
