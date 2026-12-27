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

from automation_studio.supervised_correspondence_contrast_counterevidence import (
    SUPERVISED_CORRESPONDENCE_CONTRAST_PROJECTION_SCHEMA,
    validate_supervised_correspondence_contrast_counterevidence,
)
from automation_studio.supervised_semantic_capability_boundary_hypothesis import (
    SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_CONTRACT,
    SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_PROJECTION_SCHEMA,
    project_supervised_semantic_capability_boundary_hypotheses,
    validate_supervised_semantic_capability_boundary_hypotheses,
)

HD9I_HARNESS_SCHEMA = "hd9i_semantic_capability_boundary_hypothesis_harness_report_v0_1"
HD9I_HARNESS_CONTRACT = "read_committed_hd9h_contrast_profiles_only_form_semantic_effect_shaped_boundary_hypotheses_without_verified_boundary_granularity_or_capability_candidate_promotion_v0_1"


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _resolve(project_root: Path, path: Path) -> Path:
    return (path if path.is_absolute() else project_root / path).resolve(strict=False)


def _load_hd9h(project_root: Path, path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD9I_SOURCE_NOT_FOUND:{resolved}")
    payload = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD9I_SOURCE_OBJECT_REQUIRED")
    if payload.get("schema") == SUPERVISED_CORRESPONDENCE_CONTRAST_PROJECTION_SCHEMA:
        projection = payload
    elif payload.get("ok") is True and isinstance(payload.get("projection"), Mapping):
        projection = dict(payload["projection"])
    else:
        raise RuntimeError(f"HD9I_HD9H_REPORT_OR_PROJECTION_REQUIRED:{resolved}")
    return resolved, validate_supervised_correspondence_contrast_counterevidence(projection)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD9I semantic Capability-boundary hypothesis evidence")
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--report", action="append", default=[], help="Committed HD9H harness report or raw projection. May be repeated.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    if not args.report:
        print("[FAIL] HD9I_AT_LEAST_ONE_HD9H_SOURCE_REQUIRED", file=sys.stderr)
        return 1
    try:
        paths: list[str] = []
        sources: list[dict[str, Any]] = []
        for value in args.report:
            path, projection = _load_hd9h(project_root, Path(value).expanduser())
            paths.append(str(path))
            sources.append(projection)
        projection = project_supervised_semantic_capability_boundary_hypotheses(sources)
        validate_supervised_semantic_capability_boundary_hypotheses(projection)

        timestamp = time.strftime("%Y%m%d-%H%M%S")
        run_root = project_root / "runs" / "latest" / "hd9i_semantic_capability_boundary_hypothesis"
        run_dir = run_root / timestamp
        run_dir.mkdir(parents=True, exist_ok=True)
        report = {
            "schema": HD9I_HARNESS_SCHEMA,
            "contract": HD9I_HARNESS_CONTRACT,
            "ok": True,
            "source_hd9h_reports": paths,
            "hd9i_schema": SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_PROJECTION_SCHEMA,
            "hd9i_contract": SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_CONTRACT,
            "projection": projection,
            "summary": {
                "source_count": int(projection["source_hd9h_projection_count"]),
                "semantic_boundary_hypothesis_count": int(projection["semantic_capability_boundary_hypothesis_count"]),
                "residual_count": int(projection["semantic_capability_boundary_residual_count"]),
            },
        }
        output = run_dir / "hd9i_semantic_capability_boundary_hypothesis_report.json"
        latest = run_root / "latest_report.json"
        text = json.dumps(report, ensure_ascii=False, indent=2)
        output.write_text(text, encoding="utf-8")
        latest.write_text(text, encoding="utf-8")
        summary = report["summary"]
        print("Automation Studio / Koyori HD9I Semantic Capability-Boundary Hypothesis Evidence")
        print("=" * 116)
        print(f"[OK] sources={summary['source_count']} boundary_hypotheses={summary['semantic_boundary_hypothesis_count']} residuals={summary['residual_count']}")
        print("[BOUNDARY] semantic_effect_shaped_boundary_hypothesis=True action_count_boundary=False verified_boundary=False verified_granularity=False")
        print("[BOUNDARY] capability_candidate=False registry=False blueprint=False runtime_plan=False runner=False capture=False input=False model=False")
        print(f"[INFO] Report: {output}")
        print("[OK] HD9I proposal-only semantic Capability-boundary hypothesis projection passed")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
