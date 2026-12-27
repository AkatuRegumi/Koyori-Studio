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

from automation_studio.human_demonstration_learned_capability_saved_blueprint_reuse_closure import (
    HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_CLOSURE_SCHEMA,
    validate_human_demonstration_learned_capability_saved_blueprint_reuse_closure,
)
from automation_studio.human_demonstration_learned_capability_canonical_product_reuse_closure import (
    HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_CLOSURE_CONTRACT,
    HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_CLOSURE_SCHEMA,
    project_human_demonstration_learned_capability_canonical_product_reuse_closure,
    validate_human_demonstration_learned_capability_canonical_product_reuse_closure,
)

HD11E_HARNESS_SCHEMA = (
    "hd11e_human_demonstration_learned_capability_canonical_product_reuse_closure_harness_v0_1"
)


def _mapping(value: Any, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _resolve(root: Path, path: Path) -> Path:
    return path.resolve(strict=False) if path.is_absolute() else (root / path).resolve(strict=False)


def _load(project_root: Path, path: Path) -> tuple[Path, str, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD11E_HD11D_REPORT_NOT_FOUND:{resolved}")
    payload = _mapping(
        json.loads(resolved.read_text(encoding="utf-8")), "HD11E_REPORT_OBJECT_REQUIRED"
    )
    library_root = str(payload.get("library_root") or "").strip()
    if payload.get("schema") == HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_CLOSURE_SCHEMA:
        projection = payload
        if not library_root:
            raise RuntimeError("HD11E_RAW_HD11D_PROJECTION_REQUIRES_LIBRARY_ROOT_OVERRIDE")
    elif payload.get("ok") is True and isinstance(payload.get("projection"), Mapping):
        projection = dict(payload["projection"])
        if not library_root:
            raise RuntimeError("HD11E_HD11D_HARNESS_LIBRARY_ROOT_MISSING")
    else:
        raise RuntimeError("HD11E_HD11D_REPORT_OR_PROJECTION_REQUIRED")
    return resolved, library_root, validate_human_demonstration_learned_capability_saved_blueprint_reuse_closure(projection)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Koyori HD11E: validate committed HD11D learned-capability lineage against the existing "
            "Resident submit_saved_blueprint -> CanonicalApplicationRunService -> standard compiler -> "
            "unique Runner product path; this CLI never executes on behalf of the product."
        )
    )
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--report", action="append", default=[])
    parser.add_argument("--library-root", default="")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    if not args.report:
        print("[FAIL] HD11E_AT_LEAST_ONE_HD11D_SOURCE_REQUIRED", file=sys.stderr)
        return 1
    try:
        sources: list[dict[str, Any]] = []
        paths: list[str] = []
        roots: set[Path] = set()
        override = (
            _resolve(project_root, Path(args.library_root).expanduser())
            if str(args.library_root or "").strip()
            else None
        )
        for value in args.report:
            path, reported_root, source = _load(project_root, Path(value).expanduser())
            paths.append(str(path))
            sources.append(source)
            roots.add(override or Path(reported_root).expanduser().resolve(strict=False))
        if len(roots) != 1:
            raise RuntimeError("HD11E_HD11D_SOURCES_MUST_SHARE_ONE_LIBRARY_ROOT")
        library_root = next(iter(roots))
        projection = project_human_demonstration_learned_capability_canonical_product_reuse_closure(
            sources, library_root=library_root
        )
        validate_human_demonstration_learned_capability_canonical_product_reuse_closure(projection)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        run_root = project_root / "runs" / "latest" / "hd11e_learned_capability_canonical_product_reuse_closure"
        run_dir = run_root / stamp
        run_dir.mkdir(parents=True, exist_ok=True)
        summary = {
            "source_count": projection["source_hd11d_projection_count"],
            "reuse_records": projection["canonical_product_reuse_record_count"],
            "submission_candidates": projection["normal_saved_blueprint_submission_candidate_count"],
            "residual_count": projection["canonical_product_reuse_residual_count"],
        }
        report = {
            "schema": HD11E_HARNESS_SCHEMA,
            "contract": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_CLOSURE_CONTRACT,
            "ok": True,
            "source_hd11d_reports": paths,
            "library_root": str(library_root),
            "hd11e_schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_CLOSURE_SCHEMA,
            "projection": projection,
            "summary": summary,
        }
        text = json.dumps(report, ensure_ascii=False, indent=2)
        output = run_dir / "hd11e_learned_capability_canonical_product_reuse_closure_report.json"
        output.write_text(text, encoding="utf-8")
        (run_root / "latest_report.json").write_text(text, encoding="utf-8")
        print("Automation Studio / Koyori HD11E Canonical Saved Blueprint Product Reuse Closure")
        print("=" * 120)
        print(
            f"[OK] sources={summary['source_count']} reuse_records={summary['reuse_records']} "
            f"submission_candidates={summary['submission_candidates']} residuals={summary['residual_count']}"
        )
        print(
            "[BOUNDARY] committed HD11D lineage is compatible with the existing Resident submit_saved_blueprint -> "
            "ResidentRequestInbox -> ResidentApplicationHost -> CanonicalApplicationRunService -> standard compiler -> unique Runner path"
        )
        print(
            "[BOUNDARY] HD11EProjectionExecutes=False SecondRunner=False DirectRuntimePlan=False "
            "Capture=False input=False model=False"
        )
        print(f"[INFO] Library/Semantic root: {library_root}")
        print(f"[INFO] Report: {output}")
        print("[OK] HD11E learned-capability canonical Saved Blueprint product reuse closure passed")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
