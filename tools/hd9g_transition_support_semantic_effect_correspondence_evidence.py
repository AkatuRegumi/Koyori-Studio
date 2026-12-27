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

from automation_studio.supervised_semantic_precondition_effect_signature_proposal import (
    SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_PROJECTION_SCHEMA,
    validate_supervised_semantic_precondition_effect_signature_proposals,
)
from automation_studio.supervised_transition_support_semantic_effect_correspondence_evidence import (
    SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_CONTRACT,
    SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_PROJECTION_SCHEMA,
    project_supervised_transition_support_semantic_effect_correspondence_evidence,
    validate_supervised_transition_support_semantic_effect_correspondence_evidence,
)


HD9G_HARNESS_SCHEMA = "hd9g_transition_support_semantic_effect_correspondence_evidence_harness_report_v0_1"
HD9G_HARNESS_CONTRACT = (
    "read_committed_hd9f_role_proposals_only_form_exact_transition_support_to_semantic_role_"
    "correspondence_evidence_without_action_identity_causality_or_capability_promotion_v0_1"
)


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _resolve(project_root: Path, path: Path) -> Path:
    return (path if path.is_absolute() else project_root / path).resolve(strict=False)


def _load_hd9f(project_root: Path, path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD9G_SOURCE_NOT_FOUND:{resolved}")
    payload = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD9G_SOURCE_OBJECT_REQUIRED")
    if payload.get("schema") == SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_PROJECTION_SCHEMA:
        projection = payload
    elif payload.get("ok") is True and isinstance(payload.get("projection"), Mapping):
        projection = dict(payload["projection"])
    else:
        raise RuntimeError(f"HD9G_HD9F_REPORT_OR_PROJECTION_REQUIRED:{resolved}")
    return resolved, validate_supervised_semantic_precondition_effect_signature_proposals(projection)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD9G transition-support / semantic-effect correspondence evidence")
    parser.add_argument("--project-root", default=".")
    parser.add_argument(
        "--report",
        action="append",
        default=[],
        help="Committed HD9F harness report or raw HD9F projection. May be repeated.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    if not args.report:
        print("[FAIL] HD9G_AT_LEAST_ONE_HD9F_SOURCE_REQUIRED", file=sys.stderr)
        return 1
    try:
        paths: list[str] = []
        sources: list[dict[str, Any]] = []
        for value in args.report:
            path, projection = _load_hd9f(project_root, Path(value).expanduser())
            paths.append(str(path))
            sources.append(projection)

        projection = project_supervised_transition_support_semantic_effect_correspondence_evidence(sources)
        validate_supervised_transition_support_semantic_effect_correspondence_evidence(projection)

        timestamp = time.strftime("%Y%m%d-%H%M%S")
        run_root = project_root / "runs" / "latest" / "hd9g_transition_support_semantic_effect_correspondence_evidence"
        run_dir = run_root / timestamp
        run_dir.mkdir(parents=True, exist_ok=True)
        report = {
            "schema": HD9G_HARNESS_SCHEMA,
            "contract": HD9G_HARNESS_CONTRACT,
            "ok": True,
            "source_hd9f_reports": paths,
            "hd9g_schema": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_PROJECTION_SCHEMA,
            "hd9g_contract": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_CONTRACT,
            "projection": projection,
            "summary": {
                "source_count": int(projection["source_hd9f_projection_count"]),
                "correspondence_candidate_count": int(projection["transition_support_semantic_effect_correspondence_candidate_count"]),
                "residual_count": int(projection["transition_support_semantic_effect_correspondence_residual_count"]),
                "ambiguity_count": int(projection["transition_support_semantic_effect_correspondence_ambiguity_count"]),
            },
            "authority": {
                "proposal_only": True,
                "exact_transition_support_semantic_role_correspondence_only": True,
                "action_identity_inferred": False,
                "executable_action_inferred": False,
                "correspondence_is_causal_binding": False,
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
        output = run_dir / "hd9g_transition_support_semantic_effect_correspondence_evidence_report.json"
        latest = run_root / "latest_report.json"
        text = json.dumps(report, ensure_ascii=False, indent=2)
        output.write_text(text, encoding="utf-8")
        latest.write_text(text, encoding="utf-8")

        summary = report["summary"]
        print("Automation Studio / Koyori HD9G Transition-Support / Semantic-Effect Correspondence Evidence")
        print("=" * 116)
        print(
            f"[OK] sources={summary['source_count']} correspondences={summary['correspondence_candidate_count']} "
            f"residuals={summary['residual_count']} ambiguities={summary['ambiguity_count']}"
        )
        for index, candidate in enumerate(projection["transition_support_semantic_effect_correspondence_candidates"][:40]):
            print(
                f"[CORRESPONDENCE {index}] behavior={candidate['transition_support_signature_hash'][7:19]} "
                f"semantic_role={candidate['semantic_precondition_effect_signature_hash'][7:19]} "
                f"subjects={candidate['supporting_grounded_source_subject_count']}/"
                f"{candidate['total_grounded_source_subject_count_for_semantic_role']} "
                f"complete={candidate['complete_semantic_role_subject_coverage']} causal=False"
            )
        if len(projection["transition_support_semantic_effect_correspondence_candidates"]) > 40:
            print("[INFO] correspondence detail truncated in console; full report retains all items")
        print("[BOUNDARY] behavior_semantic_correspondence=True action_identity=False semantic_identity=False causal_binding=False")
        print("[BOUNDARY] semantic_precondition_verified=False semantic_effect_verified=False capability_boundary=False capability_candidate=False")
        print("[BOUNDARY] registry=False blueprint=False runtime_plan=False runner=False capture=False input=False model=False")
        print(f"[INFO] Report: {output}")
        print("[OK] HD9G proposal-only transition-support / semantic-effect correspondence projection passed")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
