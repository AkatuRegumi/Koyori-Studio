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

from automation_studio.supervised_semantic_state_pair_recurrence_evidence import (
    SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_PROJECTION_SCHEMA,
    validate_supervised_semantic_state_pair_recurrence_evidence,
)
from automation_studio.supervised_semantic_precondition_effect_signature_proposal import (
    SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_CONTRACT,
    SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_PROJECTION_SCHEMA,
    project_supervised_semantic_precondition_effect_signature_proposals,
    validate_supervised_semantic_precondition_effect_signature_proposals,
)


HD9F_HARNESS_SCHEMA = "hd9f_supervised_semantic_precondition_effect_signature_proposal_harness_report_v0_1"
HD9F_HARNESS_CONTRACT = (
    "read_committed_hd9e_recurrence_evidence_only_form_candidate_precondition_and_post_effect_"
    "role_signatures_without_verified_semantics_or_capability_promotion_v0_1"
)


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _resolve(project_root: Path, path: Path) -> Path:
    return (path if path.is_absolute() else project_root / path).resolve(strict=False)


def _load_hd9e(project_root: Path, path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD9F_SOURCE_NOT_FOUND:{resolved}")
    payload = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD9F_SOURCE_OBJECT_REQUIRED")
    if payload.get("schema") == SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_PROJECTION_SCHEMA:
        projection = payload
    elif payload.get("ok") is True and isinstance(payload.get("projection"), Mapping):
        projection = dict(payload["projection"])
    else:
        raise RuntimeError(f"HD9F_HD9E_REPORT_OR_PROJECTION_REQUIRED:{resolved}")
    return resolved, validate_supervised_semantic_state_pair_recurrence_evidence(projection)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD9F supervised semantic precondition/effect signature proposal")
    parser.add_argument("--project-root", default=".")
    parser.add_argument(
        "--report",
        action="append",
        default=[],
        help="Committed HD9E harness report or raw HD9E projection. May be repeated.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    if not args.report:
        print("[FAIL] HD9F_AT_LEAST_ONE_HD9E_SOURCE_REQUIRED", file=sys.stderr)
        return 1
    try:
        paths: list[str] = []
        sources: list[dict[str, Any]] = []
        for value in args.report:
            path, projection = _load_hd9e(project_root, Path(value).expanduser())
            paths.append(str(path))
            sources.append(projection)

        projection = project_supervised_semantic_precondition_effect_signature_proposals(sources)
        validate_supervised_semantic_precondition_effect_signature_proposals(projection)

        timestamp = time.strftime("%Y%m%d-%H%M%S")
        run_root = project_root / "runs" / "latest" / "hd9f_supervised_semantic_precondition_effect_signature_proposal"
        run_dir = run_root / timestamp
        run_dir.mkdir(parents=True, exist_ok=True)
        report = {
            "schema": HD9F_HARNESS_SCHEMA,
            "contract": HD9F_HARNESS_CONTRACT,
            "ok": True,
            "source_hd9e_reports": paths,
            "hd9f_schema": SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_PROJECTION_SCHEMA,
            "hd9f_contract": SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_CONTRACT,
            "projection": projection,
            "summary": {
                "source_count": int(projection["source_hd9e_projection_count"]),
                "role_proposal_count": int(projection["semantic_precondition_effect_signature_proposal_count"]),
                "residual_count": int(projection["semantic_precondition_effect_signature_residual_count"]),
                "repeated_role_signature_count": int(projection["repeated_exact_precondition_effect_signature_count"]),
            },
            "authority": {
                "proposal_only": True,
                "candidate_precondition_role_only": True,
                "candidate_post_effect_role_only": True,
                "natural_language_semantic_parsing_performed": False,
                "semantic_state_truth_verified": False,
                "semantic_transition_verified": False,
                "semantic_precondition_verified": False,
                "semantic_effect_verified": False,
                "precondition_necessity_verified": False,
                "precondition_sufficiency_verified": False,
                "effect_causality_verified": False,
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
        output = run_dir / "hd9f_supervised_semantic_precondition_effect_signature_proposal_report.json"
        latest = run_root / "latest_report.json"
        text = json.dumps(report, ensure_ascii=False, indent=2)
        output.write_text(text, encoding="utf-8")
        latest.write_text(text, encoding="utf-8")

        summary = report["summary"]
        print("Automation Studio / Koyori HD9F Supervised Semantic Precondition/Effect Signature Proposal")
        print("=" * 112)
        print(
            f"[OK] sources={summary['source_count']} role_proposals={summary['role_proposal_count']} "
            f"residuals={summary['residual_count']} repeated_role_signatures={summary['repeated_role_signature_count']}"
        )
        for index, proposal in enumerate(projection["semantic_precondition_effect_signature_proposals"][:40]):
            print(
                f"[ROLE {index}] subjects={proposal['distinct_grounded_source_subject_count']} "
                f"precondition?={proposal['candidate_precondition_state_predicate_proposal_id']} -> "
                f"post_effect?={proposal['candidate_post_effect_state_predicate_proposal_id']} "
                f"verified=False ambiguity={proposal['source_identity_ambiguity_present']}"
            )
        if len(projection["semantic_precondition_effect_signature_proposals"]) > 40:
            print("[INFO] role-proposal detail truncated in console; full report retains all items")
        print("[BOUNDARY] recurrent_ordered_before_after_roles=True semantic_precondition_verified=False semantic_effect_verified=False")
        print("[BOUNDARY] necessity=False sufficiency=False causality=False natural_language_delta_inference=False")
        print("[BOUNDARY] capability_candidate=False registry=False blueprint=False runtime_plan=False runner=False capture=False input=False model=False")
        print(f"[INFO] Report: {output}")
        print("[OK] HD9F proposal-only semantic precondition/effect signature projection passed")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
