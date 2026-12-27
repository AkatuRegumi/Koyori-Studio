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

from automation_studio.human_demonstration_capability_candidate_proposal import (
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_CONTRACT,
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_PROJECTION_SCHEMA,
    project_human_demonstration_capability_candidate_proposals,
    validate_human_demonstration_capability_candidate_proposals,
)
from automation_studio.supervised_semantic_capability_boundary_hypothesis import (
    SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_PROJECTION_SCHEMA,
    validate_supervised_semantic_capability_boundary_hypotheses,
)

HD10A_HARNESS_SCHEMA = "hd10a_human_demonstration_capability_candidate_proposal_harness_report_v0_1"
HD10A_HARNESS_CONTRACT = (
    "read_committed_hd9i_semantic_boundary_hypotheses_only_form_deterministic_proposal_only_"
    "capability_candidate_records_with_explicit_unresolved_manifest_admission_requirements_no_"
    "semantic_guessing_no_admission_registry_blueprint_runtime_runner_capture_input_or_model_v0_1"
)


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _resolve(project_root: Path, path: Path) -> Path:
    return (path if path.is_absolute() else project_root / path).resolve(strict=False)


def _load_hd9i(project_root: Path, path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD10A_SOURCE_NOT_FOUND:{resolved}")
    payload = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD10A_SOURCE_OBJECT_REQUIRED")
    if payload.get("schema") == SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_PROJECTION_SCHEMA:
        projection = payload
    elif payload.get("ok") is True and isinstance(payload.get("projection"), Mapping):
        projection = dict(payload["projection"])
    else:
        raise RuntimeError(f"HD10A_HD9I_REPORT_OR_PROJECTION_REQUIRED:{resolved}")
    return resolved, validate_supervised_semantic_capability_boundary_hypotheses(projection)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD10A Human Demonstration CapabilityCandidate Proposal")
    parser.add_argument("--project-root", default=".")
    parser.add_argument(
        "--report",
        action="append",
        default=[],
        help="Committed HD9I harness report or raw projection. May be repeated.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    if not args.report:
        print("[FAIL] HD10A_AT_LEAST_ONE_HD9I_SOURCE_REQUIRED", file=sys.stderr)
        return 1
    try:
        paths: list[str] = []
        sources: list[dict[str, Any]] = []
        for value in args.report:
            path, projection = _load_hd9i(project_root, Path(value).expanduser())
            paths.append(str(path))
            sources.append(projection)
        projection = project_human_demonstration_capability_candidate_proposals(sources)
        validate_human_demonstration_capability_candidate_proposals(projection)

        timestamp = time.strftime("%Y%m%d-%H%M%S")
        run_root = project_root / "runs" / "latest" / "hd10a_human_demonstration_capability_candidate_proposal"
        run_dir = run_root / timestamp
        run_dir.mkdir(parents=True, exist_ok=True)
        report = {
            "schema": HD10A_HARNESS_SCHEMA,
            "contract": HD10A_HARNESS_CONTRACT,
            "ok": True,
            "source_hd9i_reports": paths,
            "hd10a_schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_PROJECTION_SCHEMA,
            "hd10a_contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_CONTRACT,
            "projection": projection,
            "summary": {
                "source_count": int(projection["source_hd9i_projection_count"]),
                "candidate_proposal_count": int(projection["capability_candidate_proposal_count"]),
                "residual_count": int(projection["capability_candidate_proposal_residual_count"]),
                "admission_performed": bool(projection["admission_performed"]),
            },
        }
        output = run_dir / "hd10a_human_demonstration_capability_candidate_proposal_report.json"
        latest = run_root / "latest_report.json"
        text = json.dumps(report, ensure_ascii=False, indent=2)
        output.write_text(text, encoding="utf-8")
        latest.write_text(text, encoding="utf-8")
        summary = report["summary"]
        print("Automation Studio / Koyori HD10A Human Demonstration CapabilityCandidate Proposal Foundation")
        print("=" * 120)
        print(
            f"[OK] sources={summary['source_count']} candidate_proposals={summary['candidate_proposal_count']} "
            f"residuals={summary['residual_count']}"
        )
        print("[BOUNDARY] opaque human-state literals remain proposal evidence; no automatic SceneState semantic mapping or SC1 projection")
        print("[BOUNDARY] stable capability identity=False admission=False Registry=False Blueprint=False RuntimePlan=False Runner=False Capture=False input=False model=False")
        print(f"[INFO] Report: {output}")
        print("[OK] HD10A proposal-only CapabilityCandidate projection passed")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
