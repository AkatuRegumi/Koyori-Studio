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

from automation_studio.human_demonstration_learned_capability_library_ingestion import (
    HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_SCHEMA,
    validate_human_demonstration_learned_capability_library_ingestion,
)
from automation_studio.human_demonstration_learned_capability_registry_synchronization import (
    HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_CONTRACT,
    HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_SCHEMA,
    synchronize_human_demonstration_learned_capability_registry,
    validate_human_demonstration_learned_capability_registry_synchronization,
)


HD11B_HARNESS_SCHEMA = "hd11b_human_demonstration_learned_capability_registry_synchronization_harness_v0_1"
HD11B_HARNESS_CONTRACT = (
    "hd11b_cli_existing_library_truth_existing_registry_derived_sync_rebuild_no_execution_authority_v0_1"
)


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _resolve(project_root: Path, path: Path) -> Path:
    return path.resolve(strict=False) if path.is_absolute() else (project_root / path).resolve(strict=False)


def _load_hd11a(project_root: Path, path: Path) -> tuple[Path, str, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD11B_HD11A_REPORT_NOT_FOUND:{resolved}")
    payload = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD11B_HD11A_REPORT_OBJECT_REQUIRED")
    library_root = str(payload.get("library_root") or "").strip()
    if payload.get("schema") == HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_SCHEMA:
        projection = payload
        if not library_root:
            raise RuntimeError("HD11B_RAW_HD11A_PROJECTION_REQUIRES_LIBRARY_ROOT_OVERRIDE")
    elif payload.get("ok") is True and isinstance(payload.get("projection"), Mapping):
        projection = dict(payload["projection"])
        if not library_root:
            raise RuntimeError(f"HD11B_HD11A_HARNESS_LIBRARY_ROOT_MISSING:{resolved}")
    else:
        raise RuntimeError(f"HD11B_HD11A_REPORT_OR_PROJECTION_REQUIRED:{resolved}")
    return resolved, library_root, validate_human_demonstration_learned_capability_library_ingestion(projection)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Koyori HD11B existing LearnedBehaviorLibrary -> existing derived LearnedCapabilityRegistry synchronization/rebuild"
    )
    parser.add_argument("--project-root", default=".")
    parser.add_argument(
        "--report",
        action="append",
        default=[],
        help="Committed HD11A harness report. May be repeated when all reports use the same Library root.",
    )
    parser.add_argument(
        "--library-root",
        default="",
        help="Explicit Library root override. Required only for raw HD11A projection files.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    if not args.report:
        print("[FAIL] HD11B_AT_LEAST_ONE_HD11A_SOURCE_REQUIRED", file=sys.stderr)
        return 1
    try:
        source_paths: list[str] = []
        sources: list[dict[str, Any]] = []
        roots: set[Path] = set()
        override = str(args.library_root or "").strip()
        override_root = _resolve(project_root, Path(override).expanduser()) if override else None
        for value in args.report:
            resolved, reported_root, projection = _load_hd11a(project_root, Path(value).expanduser())
            source_paths.append(str(resolved))
            sources.append(projection)
            root = override_root or Path(reported_root).expanduser().resolve(strict=False)
            roots.add(root)
        if len(roots) != 1:
            raise RuntimeError("HD11B_HD11A_SOURCES_MUST_SHARE_ONE_LIBRARY_ROOT")
        library_root = next(iter(roots))

        timestamp = time.strftime("%Y%m%d-%H%M%S")
        run_root = project_root / "runs" / "latest" / "hd11b_learned_capability_registry_synchronization"
        run_dir = run_root / timestamp
        run_dir.mkdir(parents=True, exist_ok=True)

        projection = synchronize_human_demonstration_learned_capability_registry(
            sources, library_root=library_root
        )
        validate_human_demonstration_learned_capability_registry_synchronization(projection)
        report = {
            "schema": HD11B_HARNESS_SCHEMA,
            "contract": HD11B_HARNESS_CONTRACT,
            "ok": True,
            "source_hd11a_reports": source_paths,
            "library_root": str(library_root),
            "hd11b_schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_SCHEMA,
            "hd11b_contract": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_CONTRACT,
            "projection": projection,
            "summary": {
                "source_count": int(projection["source_hd11a_projection_count"]),
                "source_membership_indexed_count": int(projection["source_membership_indexed_count"]),
                "registry_entry_count": int(projection["registry_entry_count"]),
                "residual_count": int(projection["registry_synchronization_residual_count"]),
                "source_library_revision": int(projection["source_library_revision"]),
                "registry_mutated": bool(projection["registry_mutated"]),
                "registry_idempotent": bool(projection["registry_idempotent"]),
                "registry_rebuilt_from_corruption": bool(projection["registry_rebuilt_from_corruption"]),
            },
        }
        output = run_dir / "hd11b_learned_capability_registry_synchronization_report.json"
        latest = run_root / "latest_report.json"
        text = json.dumps(report, ensure_ascii=False, indent=2)
        output.write_text(text, encoding="utf-8")
        latest.write_text(text, encoding="utf-8")

        summary = report["summary"]
        print("Automation Studio / Koyori HD11B Derived LearnedCapabilityRegistry Synchronization / Rebuild")
        print("=" * 120)
        print(
            f"[OK] sources={summary['source_count']} indexed={summary['source_membership_indexed_count']} "
            f"registry_entries={summary['registry_entry_count']} residuals={summary['residual_count']} "
            f"library_revision={summary['source_library_revision']} registry_mutated={summary['registry_mutated']} "
            f"idempotent={summary['registry_idempotent']} rebuilt_from_corruption={summary['registry_rebuilt_from_corruption']}"
        )
        print(
            "[BOUNDARY] LearnedBehaviorLibrary + exact LC1 Manifests remain truth; LearnedCapabilityRegistry is only a rebuildable derived metadata index"
        )
        print(
            "[BOUNDARY] SecondRegistry=False BlueprintAuthored=False RuntimePlan=False Runner=False Capture=False input=False model=False"
        )
        print(f"[INFO] Library/Registry root: {library_root}")
        print(f"[INFO] Report: {output}")
        print("[OK] HD11B derived LearnedCapabilityRegistry synchronization/rebuild passed")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
