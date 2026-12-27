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

from automation_studio.human_demonstration_capability_candidate_admission_assessment import (
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_ASSESSMENT_PROJECTION_SCHEMA,
    validate_human_demonstration_capability_candidate_admission_assessment,
)
from automation_studio.human_demonstration_capability_candidate_grounding_resolution import (
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_CONTRACT,
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_SCHEMA,
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PROJECTION_SCHEMA,
    resolve_human_demonstration_capability_candidate_grounding,
    validate_human_demonstration_capability_candidate_grounding_packet,
    validate_human_demonstration_capability_candidate_grounding_resolution,
)

HD10C_HARNESS_SCHEMA = (
    "hd10c_human_demonstration_capability_candidate_grounding_resolution_harness_report_v0_1"
)
HD10C_HARNESS_CONTRACT = (
    "read_committed_hd10b_assessments_and_optional_explicit_source_bound_grounding_packets_"
    "resolve_narrow_lc1_sc1_manifest_facing_candidate_facts_fail_closed_leave_executable_causal_"
    "boundary_verification_and_admission_blocked_no_manifest_registry_blueprint_runtime_runner_"
    "capture_input_or_model_authority_v0_1"
)


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _resolve(project_root: Path, path: Path) -> Path:
    return (path if path.is_absolute() else project_root / path).resolve(strict=False)


def _load_hd10b(project_root: Path, path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD10C_SOURCE_NOT_FOUND:{resolved}")
    payload = _mapping(
        json.loads(resolved.read_text(encoding="utf-8")),
        code="HD10C_SOURCE_OBJECT_REQUIRED",
    )
    if payload.get("schema") == HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_ASSESSMENT_PROJECTION_SCHEMA:
        projection = payload
    elif payload.get("ok") is True and isinstance(payload.get("projection"), Mapping):
        projection = dict(payload["projection"])
    else:
        raise RuntimeError(f"HD10C_HD10B_REPORT_OR_PROJECTION_REQUIRED:{resolved}")
    return resolved, validate_human_demonstration_capability_candidate_admission_assessment(projection)


def _load_grounding(project_root: Path, path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD10C_GROUNDING_NOT_FOUND:{resolved}")
    payload = _mapping(
        json.loads(resolved.read_text(encoding="utf-8")),
        code="HD10C_GROUNDING_OBJECT_REQUIRED",
    )
    if payload.get("schema") == HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_SCHEMA:
        packet = payload
    elif payload.get("ok") is True and isinstance(payload.get("grounding_packet"), Mapping):
        packet = dict(payload["grounding_packet"])
    else:
        raise RuntimeError(f"HD10C_GROUNDING_PACKET_REQUIRED:{resolved}")
    # Return the raw packet shape accepted by the resolver, while validating now.
    validate_human_demonstration_capability_candidate_grounding_packet(packet)
    return resolved, packet


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Koyori HD10C Human Demonstration CapabilityCandidate Grounding Resolution"
    )
    parser.add_argument("--project-root", default=".")
    parser.add_argument(
        "--report",
        action="append",
        default=[],
        help="Committed HD10B harness report or raw projection. May be repeated.",
    )
    parser.add_argument(
        "--grounding",
        action="append",
        default=[],
        help=(
            "Explicit source-bound HD10C grounding packet. Optional and may be repeated. "
            "Omitting it is valid for residual-only or still-ungrounded sources."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    if not args.report:
        print("[FAIL] HD10C_AT_LEAST_ONE_HD10B_SOURCE_REQUIRED", file=sys.stderr)
        return 1
    try:
        source_paths: list[str] = []
        sources: list[dict[str, Any]] = []
        for value in args.report:
            path, projection = _load_hd10b(project_root, Path(value).expanduser())
            source_paths.append(str(path))
            sources.append(projection)

        grounding_paths: list[str] = []
        grounding_packets: list[dict[str, Any]] = []
        for value in args.grounding:
            path, packet = _load_grounding(project_root, Path(value).expanduser())
            grounding_paths.append(str(path))
            grounding_packets.append(packet)

        projection = resolve_human_demonstration_capability_candidate_grounding(
            sources,
            grounding_packets,
        )
        validate_human_demonstration_capability_candidate_grounding_resolution(projection)

        timestamp = time.strftime("%Y%m%d-%H%M%S")
        run_root = project_root / "runs" / "latest" / "hd10c_capability_candidate_grounding_resolution"
        run_dir = run_root / timestamp
        run_dir.mkdir(parents=True, exist_ok=True)
        report = {
            "schema": HD10C_HARNESS_SCHEMA,
            "contract": HD10C_HARNESS_CONTRACT,
            "ok": True,
            "source_hd10b_reports": source_paths,
            "source_grounding_packets": grounding_paths,
            "hd10c_schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PROJECTION_SCHEMA,
            "hd10c_contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_CONTRACT,
            "projection": projection,
            "summary": {
                "source_count": int(projection["source_hd10b_projection_count"]),
                "grounding_packet_count": int(
                    projection["authoritative_grounding_evidence_packet_count"]
                ),
                "candidate_resolution_count": int(
                    projection["capability_candidate_grounding_resolution_count"]
                ),
                "grounding_scope_complete_count": int(
                    projection["grounding_scope_complete_count"]
                ),
                "admission_ready_count": int(projection["admission_ready_count"]),
                "residual_count": int(
                    projection["capability_candidate_grounding_residual_count"]
                ),
                "admission_performed": bool(projection["admission_performed"]),
            },
        }
        output = run_dir / "hd10c_capability_candidate_grounding_resolution_report.json"
        latest = run_root / "latest_report.json"
        text = json.dumps(report, ensure_ascii=False, indent=2)
        output.write_text(text, encoding="utf-8")
        latest.write_text(text, encoding="utf-8")

        summary = report["summary"]
        print("Automation Studio / Koyori HD10C CapabilityCandidate Authoritative Grounding Resolution")
        print("=" * 120)
        print(
            f"[OK] sources={summary['source_count']} grounding_packets={summary['grounding_packet_count']} "
            f"resolutions={summary['candidate_resolution_count']} "
            f"grounding_scope_complete={summary['grounding_scope_complete_count']} "
            f"admission_ready={summary['admission_ready_count']} residuals={summary['residual_count']}"
        )
        print(
            "[BOUNDARY] HD10C resolves only explicitly supplied manifest-facing semantic/typed grounding; "
            "opaque HD9 human-state literals are never parsed or guessed"
        )
        print(
            "[BOUNDARY] executable integrity/verified precondition/effect/causality/boundary/granularity "
            "remain later evidence; admission=False Manifest=False Registry=False Blueprint=False "
            "RuntimePlan=False Runner=False Capture=False input=False model=False"
        )
        print(f"[INFO] Report: {output}")
        print("[OK] HD10C explicit authoritative grounding resolution passed")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
