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

from automation_studio.human_demonstration_capability_candidate_grounding_resolution import (
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PROJECTION_SCHEMA,
    validate_human_demonstration_capability_candidate_grounding_resolution,
)
from automation_studio.human_demonstration_capability_candidate_evidence_binding import (
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_CONTRACT,
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_PROJECTION_SCHEMA,
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_SCHEMA,
    bind_human_demonstration_capability_candidate_verified_evidence,
    validate_human_demonstration_capability_candidate_evidence_packet,
    validate_human_demonstration_capability_candidate_verified_evidence_binding,
)

HD10D_HARNESS_SCHEMA = (
    "hd10d_human_demonstration_capability_candidate_verified_evidence_binding_harness_report_v0_1"
)
HD10D_HARNESS_CONTRACT = (
    "read_committed_hd10c_grounding_resolutions_and_optional_source_bound_canonical_product_or_"
    "explicit_review_evidence_bind_exact_blueprint_integrity_repeated_verified_scene_transition_"
    "and_semantic_boundary_granularity_review_fail_closed_stop_at_admission_readiness_no_manifest_"
    "registry_blueprint_runtimeplan_runner_capture_input_or_model_authority_v0_1"
)


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _resolve(project_root: Path, path: Path) -> Path:
    return (path if path.is_absolute() else project_root / path).resolve(strict=False)


def _load_hd10c(project_root: Path, path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD10D_SOURCE_NOT_FOUND:{resolved}")
    payload = _mapping(
        json.loads(resolved.read_text(encoding="utf-8")),
        code="HD10D_SOURCE_OBJECT_REQUIRED",
    )
    if payload.get("schema") == HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PROJECTION_SCHEMA:
        projection = payload
    elif payload.get("ok") is True and isinstance(payload.get("projection"), Mapping):
        projection = dict(payload["projection"])
    else:
        raise RuntimeError(f"HD10D_HD10C_REPORT_OR_PROJECTION_REQUIRED:{resolved}")
    return resolved, validate_human_demonstration_capability_candidate_grounding_resolution(projection)


def _load_evidence(project_root: Path, path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD10D_EVIDENCE_NOT_FOUND:{resolved}")
    payload = _mapping(
        json.loads(resolved.read_text(encoding="utf-8")),
        code="HD10D_EVIDENCE_OBJECT_REQUIRED",
    )
    if payload.get("schema") == HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_SCHEMA:
        packet = payload
    elif payload.get("ok") is True and isinstance(payload.get("evidence_packet"), Mapping):
        packet = dict(payload["evidence_packet"])
    else:
        raise RuntimeError(f"HD10D_EVIDENCE_PACKET_REQUIRED:{resolved}")
    validate_human_demonstration_capability_candidate_evidence_packet(packet)
    return resolved, packet


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Koyori HD10D Human Demonstration CapabilityCandidate Verified Evidence Binding"
    )
    parser.add_argument("--project-root", default=".")
    parser.add_argument(
        "--report",
        action="append",
        default=[],
        help="Committed HD10C harness report or raw projection. May be repeated.",
    )
    parser.add_argument(
        "--evidence",
        action="append",
        default=[],
        help=(
            "Source-bound HD10D canonical-product or explicit-review evidence packet. "
            "Optional and may be repeated."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    if not args.report:
        print("[FAIL] HD10D_AT_LEAST_ONE_HD10C_SOURCE_REQUIRED", file=sys.stderr)
        return 1
    try:
        source_paths: list[str] = []
        sources: list[dict[str, Any]] = []
        for value in args.report:
            path, projection = _load_hd10c(project_root, Path(value).expanduser())
            source_paths.append(str(path))
            sources.append(projection)

        evidence_paths: list[str] = []
        evidence_packets: list[dict[str, Any]] = []
        for value in args.evidence:
            path, packet = _load_evidence(project_root, Path(value).expanduser())
            evidence_paths.append(str(path))
            evidence_packets.append(packet)

        projection = bind_human_demonstration_capability_candidate_verified_evidence(
            sources,
            evidence_packets,
            blueprint_root=project_root,
        )
        validate_human_demonstration_capability_candidate_verified_evidence_binding(projection)

        timestamp = time.strftime("%Y%m%d-%H%M%S")
        run_root = project_root / "runs" / "latest" / "hd10d_capability_candidate_verified_evidence_binding"
        run_dir = run_root / timestamp
        run_dir.mkdir(parents=True, exist_ok=True)
        report = {
            "schema": HD10D_HARNESS_SCHEMA,
            "contract": HD10D_HARNESS_CONTRACT,
            "ok": True,
            "source_hd10c_reports": source_paths,
            "source_evidence_packets": evidence_paths,
            "hd10d_schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_PROJECTION_SCHEMA,
            "hd10d_contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_CONTRACT,
            "projection": projection,
            "summary": {
                "source_count": int(projection["source_hd10c_projection_count"]),
                "evidence_packet_count": int(projection["verified_evidence_packet_count"]),
                "candidate_binding_count": int(
                    projection["capability_candidate_verified_evidence_binding_count"]
                ),
                "evidence_scope_complete_count": int(projection["evidence_scope_complete_count"]),
                "admission_ready_count": int(projection["admission_ready_count"]),
                "residual_count": int(
                    projection["capability_candidate_verified_evidence_binding_residual_count"]
                ),
                "admission_performed": bool(projection["admission_performed"]),
            },
        }
        output = run_dir / "hd10d_capability_candidate_verified_evidence_binding_report.json"
        latest = run_root / "latest_report.json"
        text = json.dumps(report, ensure_ascii=False, indent=2)
        output.write_text(text, encoding="utf-8")
        latest.write_text(text, encoding="utf-8")

        summary = report["summary"]
        print("Automation Studio / Koyori HD10D CapabilityCandidate Verified Evidence Binding")
        print("=" * 120)
        print(
            f"[OK] sources={summary['source_count']} evidence_packets={summary['evidence_packet_count']} "
            f"bindings={summary['candidate_binding_count']} "
            f"evidence_scope_complete={summary['evidence_scope_complete_count']} "
            f"admission_ready={summary['admission_ready_count']} residuals={summary['residual_count']}"
        )
        print(
            "[BOUNDARY] canonical product evidence may verify exact executable reference and repeated "
            "precondition/effect transitions; semantic boundary/granularity and ambiguity/counterevidence "
            "handling require separate explicit review authority"
        )
        print(
            "[BOUNDARY] HD10D never selects a behavior variant as action identity and never performs "
            "admission; Manifest=False Registry=False BlueprintMaterialized=False RuntimePlan=False "
            "RunnerInvoked=False Capture=False input=False model=False"
        )
        print(f"[INFO] Report: {output}")
        print("[OK] HD10D verified executable/causal/boundary evidence binding passed")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
