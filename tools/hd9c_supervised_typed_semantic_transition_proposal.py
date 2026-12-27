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

from automation_studio.human_demonstration_supervised_semantic_grounding_evidence import (
    HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA,
    validate_human_demonstration_supervised_semantic_grounding_evidence,
)
from automation_studio.resident_ambient_grounding_review_bridge import (
    AMBIENT_GROUNDING_REVIEW_RECEIPT_SCHEMA,
)
from automation_studio.supervised_typed_semantic_transition_proposal import (
    SUPERVISED_TYPED_SEMANTIC_TRANSITION_CONTRACT,
    SUPERVISED_TYPED_SEMANTIC_TRANSITION_PROJECTION_SCHEMA,
    project_supervised_typed_semantic_transition_proposals,
    validate_ambient_grounding_receipt_for_hd9c,
    validate_supervised_typed_semantic_transition_proposals,
)

HD9C_HARNESS_SCHEMA = "hd9c_supervised_typed_semantic_transition_proposal_harness_report_v0_1"
HD9C_HARNESS_CONTRACT = (
    "explicit_grounding_evidence_to_typed_before_after_transition_proposal_only_no_inference_or_capability_v0_1"
)


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _resolve(project_root: Path, path: Path) -> Path:
    return (path if path.is_absolute() else project_root / path).resolve(strict=False)


def _load_json(project_root: Path, path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD9C_SOURCE_NOT_FOUND:{resolved}")
    payload = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD9C_SOURCE_OBJECT_REQUIRED")
    return resolved, payload


def _load_manual(project_root: Path, path: Path) -> tuple[Path, dict[str, Any]]:
    resolved, payload = _load_json(project_root, path)
    if payload.get("schema") == HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA:
        projection = payload
    elif payload.get("ok") is True and isinstance(payload.get("projection"), Mapping):
        projection = dict(payload["projection"])
    else:
        raise RuntimeError(f"HD9C_HD9B_REPORT_OR_PROJECTION_REQUIRED:{resolved}")
    return resolved, validate_human_demonstration_supervised_semantic_grounding_evidence(projection)


def _load_ambient(project_root: Path, path: Path) -> tuple[Path, dict[str, Any]]:
    resolved, payload = _load_json(project_root, path)
    if payload.get("schema") != AMBIENT_GROUNDING_REVIEW_RECEIPT_SCHEMA:
        raise RuntimeError(f"HD9C_GR2_RECEIPT_REQUIRED:{resolved}")
    return resolved, validate_ambient_grounding_receipt_for_hd9c(payload)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD9C supervised typed semantic-transition proposal")
    parser.add_argument("--project-root", default=".")
    parser.add_argument(
        "--report",
        action="append",
        default=[],
        help="Committed HD9B harness report or raw HD9B projection. May be repeated.",
    )
    parser.add_argument(
        "--ambient-receipt",
        action="append",
        default=[],
        help="Committed GR2 ambient grounding-review receipt. May be repeated.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    if not args.report and not args.ambient_receipt:
        print("[FAIL] HD9C_AT_LEAST_ONE_GROUNDING_SOURCE_REQUIRED", file=sys.stderr)
        return 1
    try:
        manual_paths: list[str] = []
        manual = []
        for value in args.report:
            path, projection = _load_manual(project_root, Path(value).expanduser())
            manual_paths.append(str(path))
            manual.append(projection)
        ambient_paths: list[str] = []
        ambient = []
        for value in args.ambient_receipt:
            path, receipt = _load_ambient(project_root, Path(value).expanduser())
            ambient_paths.append(str(path))
            ambient.append(receipt)
        projection = project_supervised_typed_semantic_transition_proposals(
            manual_hd9b_projections=manual,
            ambient_gr2_receipts=ambient,
        )
        validate_supervised_typed_semantic_transition_proposals(projection)

        timestamp = time.strftime("%Y%m%d-%H%M%S")
        run_root = project_root / "runs" / "latest" / "hd9c_supervised_typed_semantic_transition_proposal"
        run_dir = run_root / timestamp
        run_dir.mkdir(parents=True, exist_ok=True)
        report = {
            "schema": HD9C_HARNESS_SCHEMA,
            "contract": HD9C_HARNESS_CONTRACT,
            "ok": True,
            "source_hd9b_reports": manual_paths,
            "source_ambient_gr2_receipts": ambient_paths,
            "hd9c_schema": SUPERVISED_TYPED_SEMANTIC_TRANSITION_PROJECTION_SCHEMA,
            "hd9c_contract": SUPERVISED_TYPED_SEMANTIC_TRANSITION_CONTRACT,
            "projection": projection,
            "summary": {
                "source_count": int(projection["source_grounding_evidence_count"]),
                "grounding_item_count": int(projection["grounding_item_count"]),
                "typed_transition_proposal_count": int(projection["typed_semantic_transition_proposal_count"]),
                "typed_state_detail_incomplete_count": int(projection["grounded_but_typed_state_detail_incomplete_count"]),
                "human_review_rejected_count": int(projection["human_review_rejected_count"]),
                "human_review_deferred_count": int(projection["human_review_deferred_count"]),
            },
            "authority": {
                "proposal_only": True,
                "semantic_transition_verified": False,
                "semantic_grounding_verified": False,
                "human_claim_is_semantic_truth": False,
                "natural_language_predicate_parsing_performed": False,
                "semantic_identity_inferred": False,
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
        output = run_dir / "hd9c_supervised_typed_semantic_transition_proposal_report.json"
        latest = run_root / "latest_report.json"
        text = json.dumps(report, ensure_ascii=False, indent=2)
        output.write_text(text, encoding="utf-8")
        latest.write_text(text, encoding="utf-8")

        summary = report["summary"]
        print("Automation Studio / Koyori HD9C Supervised Typed Semantic-Transition Proposal")
        print("=" * 100)
        print(
            f"[OK] sources={summary['source_count']} grounding_items={summary['grounding_item_count']} "
            f"typed_proposals={summary['typed_transition_proposal_count']} "
            f"needs_typed_state_detail={summary['typed_state_detail_incomplete_count']} "
            f"rejected={summary['human_review_rejected_count']} deferred={summary['human_review_deferred_count']}"
        )
        for index, item in enumerate(projection["typed_semantic_transition_proposals"][:40]):
            print(
                f"[PROPOSAL {index}] source={item['source_kind']} label={item['human_semantic_label']!r} "
                f"before={item['before_state']['human_state_description']!r} -> "
                f"after={item['after_state']['human_state_description']!r} verified=False"
            )
        if len(projection["typed_semantic_transition_proposals"]) > 40:
            print(f"[INFO] proposal detail truncated in console; full report retains {projection['typed_semantic_transition_proposal_count']} items")
        print("[BOUNDARY] structural_typing_only=True natural_language_predicate_parsing=False semantic_transition_verified=False")
        print("[BOUNDARY] human_claim_is_semantic_truth=False causal_attribution=False capability_boundary=False capability_candidate=False")
        print("[BOUNDARY] registry=False blueprint=False runtime_plan=False runner=False capture=False input=False model=False")
        print(f"[INFO] Report: {output}")
        print("[OK] HD9C proposal-only typed semantic-transition projection passed")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
