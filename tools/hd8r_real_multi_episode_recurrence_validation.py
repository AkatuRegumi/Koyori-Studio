from __future__ import annotations

"""HD8R REAL multi-Episode recurrence-evidence validation harness.

This harness does not create a new observation, capture, input, Runtime, Registry,
or semantic-learning authority.  It repeatedly invokes the already-accepted HD5
supervised real visual-evidence smoke so the human produces genuinely independent
Episodes, then reuses the accepted read-only HD6 -> HD7 -> HD8A -> HD8B -> HD8C
projection tools over the committed reports.

The real gate validates that the proposal-only cross-Episode evidence stack works
on independent human demonstrations.  Observing recurrent evidence is *not* a
claim that the recurring pattern has semantic identity, causal meaning, a
Capability boundary, or Capability truth.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.human_demonstration_cross_episode_alignment_evidence import (  # noqa: E402
    PAIR_CLASS_COMPATIBLE,
    PAIR_CLASS_EXACT,
    validate_human_demonstration_cross_episode_alignment_evidence,
)
from automation_studio.human_demonstration_cross_episode_recurrence_consolidation_evidence import (  # noqa: E402
    validate_human_demonstration_cross_episode_recurrence_consolidation_evidence,
)
from automation_studio.human_demonstration_cross_episode_recurrent_pattern_evidence import (  # noqa: E402
    validate_human_demonstration_cross_episode_recurrent_pattern_evidence,
)
from automation_studio.human_demonstration_segment_visual_transition_evidence import (  # noqa: E402
    validate_human_demonstration_segment_visual_transition_projection,
)
from automation_studio.human_demonstration_semantic_transition_hypothesis import (  # noqa: E402
    validate_human_demonstration_semantic_transition_hypothesis_projection,
)


HD8R_SCHEMA = "hd8r_real_multi_episode_recurrence_evidence_validation_report_v0_1"
HD8R_CONTRACT = (
    "three_or_more_independent_real_hd5_human_demonstration_episodes_reused_through_existing_hd6_hd7_hd8a_hd8b_hd8c_"
    "committed_report_chain_real_recurrence_evidence_observed_but_not_semantic_recurrence_truth_"
    "no_new_capture_or_input_authority_no_semantic_naming_causality_capability_registry_blueprint_runtime_or_runner_v0_1"
)
DEFAULT_EPISODE_COUNT = 3
MIN_EPISODE_COUNT = 3
MAX_EPISODE_COUNT = 6


class HD8RValidationError(RuntimeError):
    pass


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise HD8RValidationError(code)
    return dict(value)


def _load_json(path: Path, *, code: str) -> dict[str, Any]:
    if not path.is_file():
        raise HD8RValidationError(f"{code}_NOT_FOUND:{path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # pragma: no cover - filesystem corruption path.
        raise HD8RValidationError(f"{code}_INVALID_JSON:{path}:{exc}") from exc
    data = _mapping(value, code=f"{code}_OBJECT_REQUIRED")
    if data.get("ok") is not True:
        raise HD8RValidationError(f"{code}_NOT_SUCCESSFUL:{path}")
    return data


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _report_fingerprint(path: Path) -> tuple[int, int, str]:
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size, _file_sha256(path)


def _timestamped_reports(run_root: Path, filename: str) -> list[Path]:
    if not run_root.is_dir():
        return []
    return sorted(
        (path for path in run_root.glob(f"*/{filename}") if path.is_file()),
        key=lambda path: (path.stat().st_mtime_ns, str(path)),
    )


def _snapshot_reports(run_root: Path, filename: str) -> dict[str, tuple[int, int, str]]:
    snapshot: dict[str, tuple[int, int, str]] = {}
    for path in _timestamped_reports(run_root, filename):
        snapshot[str(path.resolve(strict=False))] = _report_fingerprint(path)
    return snapshot


def _find_new_report(
    run_root: Path,
    filename: str,
    before: Mapping[str, tuple[int, int, str]],
) -> Path:
    changed: list[Path] = []
    for path in _timestamped_reports(run_root, filename):
        key = str(path.resolve(strict=False))
        fingerprint = _report_fingerprint(path)
        if key not in before or before[key] != fingerprint:
            changed.append(path)
    if not changed:
        raise HD8RValidationError(f"HD8R_NEW_REPORT_NOT_FOUND:{run_root}:{filename}")
    changed.sort(key=lambda path: (path.stat().st_mtime_ns, str(path)), reverse=True)
    return changed[0].resolve(strict=False)


def _find_committed_report(
    *,
    project_root: Path,
    run_subdir: str,
    report_filename: str,
    predicate,
    code: str,
) -> Path:
    """Resolve one already-committed report by immutable provenance facts.

    This is used only by the HD8R recovery harness after an HD8C-side failure.
    It never manufactures or rewrites evidence; it scans the existing timestamped
    report directory and selects the newest report whose committed contents match
    the requested provenance exactly.
    """

    run_root = project_root / "runs" / "latest" / run_subdir
    matches: list[Path] = []
    for path in reversed(_timestamped_reports(run_root, report_filename)):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(raw, Mapping) or raw.get("ok") is not True:
            continue
        try:
            if predicate(raw):
                matches.append(path.resolve(strict=False))
        except Exception:
            continue
    if not matches:
        raise HD8RValidationError(f"{code}_NOT_FOUND:{run_root}:{report_filename}")
    return matches[0]


def _resume_chains_from_committed_hd8b(
    *,
    project_root: Path,
    hd8b_report_path: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, str]], Path, Path]:
    resolved_hd8b = (
        hd8b_report_path if hd8b_report_path.is_absolute() else project_root / hd8b_report_path
    ).resolve(strict=False)
    hd8b_report = _load_json(resolved_hd8b, code="HD8R_RESUME_HD8B_REPORT")
    hd8b_projection = validate_human_demonstration_cross_episode_recurrent_pattern_evidence(
        _mapping(hd8b_report.get("projection"), code="HD8R_RESUME_HD8B_PROJECTION_REQUIRED")
    )

    source_hd8a_raw = str(hd8b_report.get("source_hd8a_report", ""))
    if not source_hd8a_raw:
        raise HD8RValidationError("HD8R_RESUME_SOURCE_HD8A_REPORT_MISSING")
    source_hd8a_path = Path(source_hd8a_raw)
    if not source_hd8a_path.is_absolute():
        source_hd8a_path = project_root / source_hd8a_path
    source_hd8a_path = source_hd8a_path.resolve(strict=False)
    hd8a_report = _load_json(source_hd8a_path, code="HD8R_RESUME_HD8A_REPORT")
    hd8a_projection = validate_human_demonstration_cross_episode_alignment_evidence(
        _mapping(hd8a_report.get("projection"), code="HD8R_RESUME_HD8A_PROJECTION_REQUIRED")
    )
    if str(hd8a_projection.get("projection_hash", "")) != str(
        hd8b_report.get("source_hd8a_projection_hash", "")
    ):
        raise HD8RValidationError("HD8R_RESUME_HD8A_HD8B_HASH_LINK_MISMATCH")

    refs = [dict(item) for item in hd8b_projection["source_episode_refs"]]
    refs.sort(key=lambda item: str(item.get("source_episode_id", "")))
    chains: list[dict[str, Any]] = []
    chain_paths: list[dict[str, str]] = []

    for index, ref in enumerate(refs, start=1):
        episode_id = str(ref.get("source_episode_id", ""))
        episode_hash = str(ref.get("source_episode_content_hash", ""))
        hd6_hash = str(ref.get("source_hd6_visual_transition_projection_hash", ""))
        hd7_hash = str(ref.get("source_hd7_projection_hash", ""))
        if not all((episode_id, episode_hash, hd6_hash, hd7_hash)):
            raise HD8RValidationError(f"HD8R_RESUME_SOURCE_REF_INCOMPLETE:{index}")

        hd5_path = _find_committed_report(
            project_root=project_root,
            run_subdir="hd5_real_visual_anchor_evidence_smoke",
            report_filename="hd5_real_visual_anchor_evidence_report.json",
            code=f"HD8R_RESUME_HD5_{index}",
            predicate=lambda report, eid=episode_id, eh=episode_hash: (
                isinstance(report.get("episode"), Mapping)
                and str(report["episode"].get("episode_id", "")) == eid
                and str(report["episode"].get("content_hash", "")) == eh
            ),
        )
        hd6_path = _find_committed_report(
            project_root=project_root,
            run_subdir="hd6_human_demonstration_segment_visual_transition_evidence",
            report_filename="hd6_segment_visual_transition_evidence_report.json",
            code=f"HD8R_RESUME_HD6_{index}",
            predicate=lambda report, eid=episode_id, ph=hd6_hash: (
                str(report.get("source_hd5_episode_id", "")) == eid
                and isinstance(report.get("projection"), Mapping)
                and str(report["projection"].get("projection_hash", "")) == ph
            ),
        )
        hd7_path = _find_committed_report(
            project_root=project_root,
            run_subdir="hd7_human_demonstration_semantic_transition_hypothesis",
            report_filename="hd7_semantic_transition_hypothesis_report.json",
            code=f"HD8R_RESUME_HD7_{index}",
            predicate=lambda report, eid=episode_id, ph=hd7_hash: (
                str(report.get("source_episode_id", "")) == eid
                and isinstance(report.get("projection"), Mapping)
                and str(report["projection"].get("projection_hash", "")) == ph
            ),
        )
        chains.append({
            "hd5": _load_json(hd5_path, code=f"HD8R_RESUME_HD5_REPORT_{index}"),
            "hd6": _load_json(hd6_path, code=f"HD8R_RESUME_HD6_REPORT_{index}"),
            "hd7": _load_json(hd7_path, code=f"HD8R_RESUME_HD7_REPORT_{index}"),
        })
        chain_paths.append({"hd5": str(hd5_path), "hd6": str(hd6_path), "hd7": str(hd7_path)})

    print(
        f"[RESUME] Recovered {len(chains)} exact committed HD5->HD6->HD7 chains "
        f"from HD8B provenance; no new demonstration will be recorded."
    )
    return chains, chain_paths, source_hd8a_path, resolved_hd8b


def _run_committing_step(
    *,
    project_root: Path,
    label: str,
    command: Sequence[str],
    run_subdir: str,
    report_filename: str,
) -> Path:
    run_root = project_root / "runs" / "latest" / run_subdir
    before = _snapshot_reports(run_root, report_filename)
    print(f"\n[STEP] {label}")
    print("[CMD] " + " ".join(str(item) for item in command))
    completed = subprocess.run(list(command), cwd=project_root, check=False)
    if completed.returncode != 0:
        raise HD8RValidationError(f"HD8R_SUBSTEP_FAILED:{label}:exit={completed.returncode}")
    report = _find_new_report(run_root, report_filename, before)
    print(f"[COMMITTED] {label}: {report}")
    return report


def _require_false(authority: Mapping[str, Any], fields: Sequence[str], *, code: str) -> None:
    for field in fields:
        if authority.get(field) is not False:
            raise HD8RValidationError(f"{code}:{field}")


def validate_real_multi_episode_bundle(
    *,
    episode_chains: Sequence[Mapping[str, Any]],
    hd8a_report: Mapping[str, Any],
    hd8b_report: Mapping[str, Any],
    hd8c_report: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate the final HD8R proof boundary without promoting semantics."""

    if len(episode_chains) < MIN_EPISODE_COUNT:
        raise HD8RValidationError("HD8R_AT_LEAST_THREE_INDEPENDENT_EPISODES_REQUIRED")

    episode_ids: list[str] = []
    episode_hashes: list[str] = []
    hd7_projection_hashes: list[str] = []
    episode_summaries: list[dict[str, Any]] = []

    for index, raw_chain in enumerate(episode_chains):
        chain = _mapping(raw_chain, code=f"HD8R_EPISODE_CHAIN_{index}_REQUIRED")
        hd5 = _mapping(chain.get("hd5"), code=f"HD8R_HD5_{index}_REQUIRED")
        hd6 = _mapping(chain.get("hd6"), code=f"HD8R_HD6_{index}_REQUIRED")
        hd7 = _mapping(chain.get("hd7"), code=f"HD8R_HD7_{index}_REQUIRED")
        if hd5.get("ok") is not True or hd6.get("ok") is not True or hd7.get("ok") is not True:
            raise HD8RValidationError(f"HD8R_SOURCE_CHAIN_NOT_SUCCESSFUL:{index}")

        episode = _mapping(hd5.get("episode"), code=f"HD8R_HD5_EPISODE_{index}_REQUIRED")
        visual_validation = _mapping(
            hd5.get("visual_validation"),
            code=f"HD8R_HD5_VISUAL_VALIDATION_{index}_REQUIRED",
        )
        episode_id = str(episode.get("episode_id", ""))
        episode_hash = str(episode.get("content_hash", ""))
        if not episode_id or not episode_hash:
            raise HD8RValidationError(f"HD8R_EPISODE_IDENTITY_MISSING:{index}")
        if visual_validation.get("all_scene_visual_identity_proven") is not True:
            raise HD8RValidationError(f"HD8R_SCENE_VISUAL_IDENTITY_UNPROVEN:{index}")
        if visual_validation.get("durable_artifacts_exist") is not True:
            raise HD8RValidationError(f"HD8R_DURABLE_VISUAL_ARTIFACT_MISSING:{index}")
        if int(visual_validation.get("distinct_artifact_hash_count", 0)) < 2:
            raise HD8RValidationError(f"HD8R_VISUAL_CHANGE_NOT_OBSERVED:{index}")
        if visual_validation.get("second_capture_producer") is not False:
            raise HD8RValidationError(f"HD8R_SECOND_CAPTURE_PRODUCER_FORBIDDEN:{index}")

        hd6_projection = validate_human_demonstration_segment_visual_transition_projection(
            _mapping(hd6.get("projection"), code=f"HD8R_HD6_PROJECTION_{index}_REQUIRED")
        )
        hd7_projection = validate_human_demonstration_semantic_transition_hypothesis_projection(
            _mapping(hd7.get("projection"), code=f"HD8R_HD7_PROJECTION_{index}_REQUIRED")
        )
        if str(hd6.get("source_hd5_episode_id", "")) != episode_id:
            raise HD8RValidationError(f"HD8R_HD5_HD6_EPISODE_LINK_MISMATCH:{index}")
        if str(hd7.get("source_episode_id", "")) != episode_id:
            raise HD8RValidationError(f"HD8R_HD6_HD7_EPISODE_LINK_MISMATCH:{index}")
        if str(hd7.get("source_hd6_projection_hash", "")) != str(hd6_projection.get("projection_hash", "")):
            raise HD8RValidationError(f"HD8R_HD6_HD7_PROJECTION_LINK_MISMATCH:{index}")
        if str(hd7_projection.get("source_episode_id", "")) != episode_id:
            raise HD8RValidationError(f"HD8R_HD7_PROJECTION_EPISODE_LINK_MISMATCH:{index}")
        if int(hd7_projection.get("semantic_transition_hypothesis_count", 0)) <= 0:
            raise HD8RValidationError(f"HD8R_HD7_HYPOTHESIS_REQUIRED:{index}")

        episode_ids.append(episode_id)
        episode_hashes.append(episode_hash)
        hd7_projection_hashes.append(str(hd7_projection.get("projection_hash", "")))
        episode_summaries.append({
            "episode_index": index + 1,
            "episode_id": episode_id,
            "episode_content_hash": episode_hash,
            "input_event_count": len(list(episode.get("input_events", []) or [])),
            "scene_anchor_count": len(list(episode.get("scene_anchors", []) or [])),
            "visual_anchor_count": int(visual_validation.get("visual_anchor_count", 0)),
            "distinct_visual_hash_count": int(visual_validation.get("distinct_artifact_hash_count", 0)),
            "hd6_segment_count": int(hd6_projection.get("segment_visual_transition_evidence_count", 0)),
            "hd6_visual_change_segment_count": int(hd6_projection.get("segments_with_visual_change", 0)),
            "hd7_hypothesis_count": int(hd7_projection.get("semantic_transition_hypothesis_count", 0)),
            "hd7_distinct_support_signature_count": len({
                str(item.get("transition_support_signature_hash", ""))
                for item in list(hd7_projection.get("semantic_transition_hypotheses", []) or [])
                if isinstance(item, Mapping)
            }),
        })

    if len(set(episode_ids)) != len(episode_ids):
        raise HD8RValidationError("HD8R_DUPLICATE_EPISODE_ID_FORBIDDEN")
    if len(set(episode_hashes)) != len(episode_hashes):
        raise HD8RValidationError("HD8R_DUPLICATE_EPISODE_CONTENT_FORBIDDEN")
    if len(set(hd7_projection_hashes)) != len(hd7_projection_hashes):
        raise HD8RValidationError("HD8R_DUPLICATE_HD7_PROJECTION_FORBIDDEN")

    a_report = _mapping(hd8a_report, code="HD8R_HD8A_REPORT_REQUIRED")
    b_report = _mapping(hd8b_report, code="HD8R_HD8B_REPORT_REQUIRED")
    c_report = _mapping(hd8c_report, code="HD8R_HD8C_REPORT_REQUIRED")
    if a_report.get("ok") is not True or b_report.get("ok") is not True or c_report.get("ok") is not True:
        raise HD8RValidationError("HD8R_CROSS_EPISODE_REPORT_NOT_SUCCESSFUL")

    hd8a = validate_human_demonstration_cross_episode_alignment_evidence(
        _mapping(a_report.get("projection"), code="HD8R_HD8A_PROJECTION_REQUIRED")
    )
    hd8b = validate_human_demonstration_cross_episode_recurrent_pattern_evidence(
        _mapping(b_report.get("projection"), code="HD8R_HD8B_PROJECTION_REQUIRED")
    )
    hd8c = validate_human_demonstration_cross_episode_recurrence_consolidation_evidence(
        _mapping(c_report.get("projection"), code="HD8R_HD8C_PROJECTION_REQUIRED")
    )

    source_set = set(episode_ids)
    if {str(item.get("source_episode_id", "")) for item in hd8a["source_episode_refs"]} != source_set:
        raise HD8RValidationError("HD8R_HD8A_SOURCE_EPISODES_MISMATCH")
    if {str(item.get("source_episode_id", "")) for item in hd8b["source_episode_refs"]} != source_set:
        raise HD8RValidationError("HD8R_HD8B_SOURCE_EPISODES_MISMATCH")
    if {str(item.get("source_episode_id", "")) for item in hd8c["source_episode_refs"]} != source_set:
        raise HD8RValidationError("HD8R_HD8C_SOURCE_EPISODES_MISMATCH")

    supported_pair_count = int(hd8a["pair_class_counts"][PAIR_CLASS_EXACT]) + int(
        hd8a["pair_class_counts"][PAIR_CLASS_COMPATIBLE]
    )
    if supported_pair_count <= 0 or int(hd8a.get("alignment_candidate_count", 0)) <= 0:
        raise HD8RValidationError("HD8R_REAL_CROSS_EPISODE_ALIGNMENT_NOT_OBSERVED")
    if int(hd8b.get("recurrent_pattern_candidate_count", 0)) <= 0:
        raise HD8RValidationError("HD8R_REAL_THREE_EPISODE_RECURRENCE_EVIDENCE_NOT_OBSERVED")
    if int(hd8c.get("consolidated_recurrence_set_candidate_count", 0)) <= 0:
        raise HD8RValidationError("HD8R_REAL_RECURRENCE_CONSOLIDATION_EVIDENCE_NOT_OBSERVED")
    if not any(
        int(item.get("member_count", 0)) >= MIN_EPISODE_COUNT
        and int(item.get("supporting_pair_count", 0)) == int(item.get("required_complete_pair_count", -1))
        for item in hd8c["consolidated_recurrence_set_candidates"]
    ):
        raise HD8RValidationError("HD8R_REAL_COMPLETE_PAIR_RECURRENCE_SET_REQUIRED")

    authority_fields = (
        "semantic_identity_inferred",
        "semantic_label_inferred",
        "causal_attribution_claimed",
        "capability_boundary_inferred",
        "capability_candidate_formed",
        "capability_induction_performed",
        "registry_mutated",
        "blueprint_materialized",
        "runtime_plan_constructed",
        "runner_invoked",
        "capture_owned",
        "second_capture_producer",
        "input_dispatched",
    )
    _require_false(_mapping(a_report.get("authority"), code="HD8R_HD8A_AUTHORITY_REQUIRED"), authority_fields, code="HD8R_HD8A_AUTHORITY_ESCALATION")
    _require_false(_mapping(b_report.get("authority"), code="HD8R_HD8B_AUTHORITY_REQUIRED"), authority_fields, code="HD8R_HD8B_AUTHORITY_ESCALATION")
    _require_false(_mapping(c_report.get("authority"), code="HD8R_HD8C_AUTHORITY_REQUIRED"), authority_fields, code="HD8R_HD8C_AUTHORITY_ESCALATION")
    if hd8b.get("recurrence_verified") is not False or hd8c.get("recurrence_verified") is not False:
        raise HD8RValidationError("HD8R_RECURRENCE_TRUTH_PROMOTION_FORBIDDEN")

    return {
        "episode_count": len(episode_ids),
        "episode_ids": episode_ids,
        "episode_content_hashes": episode_hashes,
        "episode_summaries": episode_summaries,
        "hd8a_pair_count": int(hd8a["pairwise_alignment_evidence_count"]),
        "hd8a_supported_pair_count": supported_pair_count,
        "hd8a_pair_class_counts": dict(hd8a["pair_class_counts"]),
        "hd8a_alignment_candidate_count": int(hd8a["alignment_candidate_count"]),
        "hd8a_unmatched_hypothesis_count": int(hd8a["unmatched_hypothesis_count"]),
        "hd8a_ambiguous_membership_count": int(hd8a["ambiguous_membership_count"]),
        "hd8b_recurrent_pattern_candidate_count": int(hd8b["recurrent_pattern_candidate_count"]),
        "hd8b_pair_only_residual_count": int(hd8b["pair_only_alignment_residual_count"]),
        "hd8b_transitive_bridge_warning_count": int(hd8b["transitive_bridge_warning_count"]),
        "hd8c_consolidated_recurrence_set_count": int(hd8c["consolidated_recurrence_set_candidate_count"]),
        "hd8c_multi_episode_set_count": int(hd8c["multi_episode_consolidated_recurrence_set_count"]),
        "hd8c_non_mergeable_overlap_residual_count": int(hd8c["non_mergeable_overlap_residual_count"]),
        "real_independent_episode_identity_proven": True,
        "real_cross_episode_alignment_evidence_observed": True,
        "real_three_episode_recurrence_evidence_observed": True,
        "real_recurrence_consolidation_evidence_observed": True,
        "semantic_recurrence_truth_claimed": False,
    }


def _run(
    project_root: Path,
    episode_count: int,
    resume_hd8b_report: Path | None = None,
) -> int:  # pragma: no cover - interactive Windows validation.
    if episode_count < MIN_EPISODE_COUNT or episode_count > MAX_EPISODE_COUNT:
        raise HD8RValidationError(
            f"HD8R_EPISODE_COUNT_OUT_OF_RANGE:{episode_count}:expected={MIN_EPISODE_COUNT}..{MAX_EPISODE_COUNT}"
        )

    python = sys.executable
    print("Automation Studio / Koyori HD8R REAL Multi-Episode Recurrence Evidence Validation")
    print("=" * 94)
    if resume_hd8b_report is None:
        print(f"[INFO] This gate will record {episode_count} genuinely independent supervised HD5 demonstrations.")
        print("[INFO] Perform the SAME broad demonstration intent each time, but allow natural timing and mouse-path variation.")
        print("[INFO] Each Episode is separately committed, then reprojected through the accepted HD6 -> HD7 evidence chain.")
        print("[INFO] Only after all Episodes exist will HD8A -> HD8B -> HD8C compare them.")
    else:
        print("[INFO] Resume mode: reuse exact already-committed HD5/HD6/HD7/HD8A/HD8B evidence by provenance.")
        print("[INFO] No new human demonstration is recorded; only the failed/later HD8C step is re-run.")
    print("[BOUNDARY] Real recurrence EVIDENCE may be observed; semantic recurrence truth remains unknown.")
    print("[BOUNDARY] No new Capture/input authority, semantic naming, causality, Capability, Registry, Blueprint, RuntimePlan, or Runner.\n")

    if resume_hd8b_report is not None:
        chains, chain_paths, hd8a_path, hd8b_path = _resume_chains_from_committed_hd8b(
            project_root=project_root,
            hd8b_report_path=resume_hd8b_report,
        )
        if len(chains) != episode_count:
            raise HD8RValidationError(
                f"HD8R_RESUME_EPISODE_COUNT_MISMATCH:{len(chains)}:expected={episode_count}"
            )
    else:
        chains = []
        chain_paths = []

        for index in range(episode_count):
            print("\n" + "#" * 94)
            print(f"# REAL INDEPENDENT EPISODE {index + 1}/{episode_count}")
            print("# Repeat: A -> D -> SPACE -> ESCAPE -> left click -> mouse move in the target window.")
            if index == 0:
                print("# First pass: natural pace.")
            elif index == 1:
                print("# Second pass: use slightly different pauses and mouse path; do not try to copy timing exactly.")
            else:
                print("# Later pass: keep the same broad intent while varying timing/path naturally again.")
            print("#" * 94)

            hd5_path = _run_committing_step(
                project_root=project_root,
                label=f"HD5 REAL visual evidence episode {index + 1}",
                command=[python, str(project_root / "tools" / "hd5_real_visual_anchor_evidence_smoke.py"), "--project-root", str(project_root)],
                run_subdir="hd5_real_visual_anchor_evidence_smoke",
                report_filename="hd5_real_visual_anchor_evidence_report.json",
            )
            hd6_path = _run_committing_step(
                project_root=project_root,
                label=f"HD6 read-only visual transition episode {index + 1}",
                command=[python, str(project_root / "tools" / "hd6_human_demonstration_segment_visual_transition_evidence.py"), "--project-root", str(project_root), "--report", str(hd5_path)],
                run_subdir="hd6_human_demonstration_segment_visual_transition_evidence",
                report_filename="hd6_segment_visual_transition_evidence_report.json",
            )
            hd7_path = _run_committing_step(
                project_root=project_root,
                label=f"HD7 anonymous transition hypotheses episode {index + 1}",
                command=[python, str(project_root / "tools" / "hd7_human_demonstration_semantic_transition_hypothesis.py"), "--project-root", str(project_root), "--report", str(hd6_path)],
                run_subdir="hd7_human_demonstration_semantic_transition_hypothesis",
                report_filename="hd7_semantic_transition_hypothesis_report.json",
            )
            chains.append({
                "hd5": _load_json(hd5_path, code=f"HD8R_HD5_REPORT_{index + 1}"),
                "hd6": _load_json(hd6_path, code=f"HD8R_HD6_REPORT_{index + 1}"),
                "hd7": _load_json(hd7_path, code=f"HD8R_HD7_REPORT_{index + 1}"),
            })
            chain_paths.append({"hd5": str(hd5_path), "hd6": str(hd6_path), "hd7": str(hd7_path)})

        hd8a_command = [python, str(project_root / "tools" / "hd8_cross_episode_alignment_evidence.py"), "--project-root", str(project_root)]
        for item in chain_paths:
            hd8a_command.extend(["--report", item["hd7"]])
        hd8a_path = _run_committing_step(
            project_root=project_root,
            label="HD8A real cross-Episode pairwise alignment",
            command=hd8a_command,
            run_subdir="hd8_cross_episode_alignment_evidence",
            report_filename="hd8_cross_episode_alignment_evidence_report.json",
        )
        hd8b_path = _run_committing_step(
            project_root=project_root,
            label="HD8B real complete-pair recurrent pattern evidence",
            command=[python, str(project_root / "tools" / "hd8b_human_demonstration_cross_episode_recurrent_pattern.py"), "--project-root", str(project_root), "--report", str(hd8a_path)],
            run_subdir="hd8b_cross_episode_recurrent_pattern_evidence",
            report_filename="hd8b_cross_episode_recurrent_pattern_evidence_report.json",
        )
    hd8c_path = _run_committing_step(
        project_root=project_root,
        label="HD8C real recurrence consolidation evidence",
        command=[python, str(project_root / "tools" / "hd8c_human_demonstration_cross_episode_recurrence_consolidation.py"), "--project-root", str(project_root), "--report", str(hd8b_path)],
        run_subdir="hd8c_cross_episode_recurrence_consolidation_evidence",
        report_filename="hd8c_cross_episode_recurrence_consolidation_evidence_report.json",
    )

    hd8a_report = _load_json(hd8a_path, code="HD8R_HD8A_REPORT")
    hd8b_report = _load_json(hd8b_path, code="HD8R_HD8B_REPORT")
    hd8c_report = _load_json(hd8c_path, code="HD8R_HD8C_REPORT")
    validation = validate_real_multi_episode_bundle(
        episode_chains=chains,
        hd8a_report=hd8a_report,
        hd8b_report=hd8b_report,
        hd8c_report=hd8c_report,
    )

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    run_root = project_root / "runs" / "latest" / "hd8r_real_multi_episode_recurrence_validation"
    run_dir = run_root / timestamp
    run_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "schema": HD8R_SCHEMA,
        "contract": HD8R_CONTRACT,
        "ok": True,
        "source_episode_chains": chain_paths,
        "source_hd8a_report": str(hd8a_path),
        "source_hd8b_report": str(hd8b_path),
        "source_hd8c_report": str(hd8c_path),
        "validation": validation,
        "authority": {
            "real_multi_episode_pipeline_validated": True,
            "real_recurrence_evidence_observed": True,
            "semantic_recurrence_verified": False,
            "semantic_pattern_truth_inferred": False,
            "semantic_identity_inferred": False,
            "semantic_label_inferred": False,
            "causal_attribution_claimed": False,
            "capability_boundary_inferred": False,
            "capability_candidate_formed": False,
            "capability_induction_performed": False,
            "registry_mutated": False,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_owned_by_hd8r": False,
            "second_capture_producer": False,
            "input_observed_by_hd8r": False,
            "input_dispatched": False,
        },
    }
    output = run_dir / "hd8r_real_multi_episode_recurrence_validation_report.json"
    latest = run_root / "latest_report.json"
    text = json.dumps(report, ensure_ascii=False, indent=2)
    output.write_text(text, encoding="utf-8")
    latest.write_text(text, encoding="utf-8")

    print("\nAutomation Studio / Koyori HD8R REAL Multi-Episode Recurrence Evidence Validation")
    print("=" * 94)
    print(f"[OK] independent_real_episodes={validation['episode_count']}")
    for item in validation["episode_summaries"]:
        print(
            "[EPISODE {0}] id={1} input_events={2} scene_anchors={3} visual_hashes={4} "
            "hd6_segments={5} hd6_visual_change={6} hd7_hypotheses={7} hd7_signatures={8}".format(
                item["episode_index"], item["episode_id"], item["input_event_count"], item["scene_anchor_count"],
                item["distinct_visual_hash_count"], item["hd6_segment_count"], item["hd6_visual_change_segment_count"],
                item["hd7_hypothesis_count"], item["hd7_distinct_support_signature_count"],
            )
        )
    print(
        f"[HD8A] pairs={validation['hd8a_pair_count']} supported={validation['hd8a_supported_pair_count']} "
        f"classes={validation['hd8a_pair_class_counts']} candidates={validation['hd8a_alignment_candidate_count']} "
        f"unmatched={validation['hd8a_unmatched_hypothesis_count']} ambiguous={validation['hd8a_ambiguous_membership_count']}"
    )
    print(
        f"[HD8B] recurrent_candidates={validation['hd8b_recurrent_pattern_candidate_count']} "
        f"pair_only_residuals={validation['hd8b_pair_only_residual_count']} "
        f"transitive_bridges={validation['hd8b_transitive_bridge_warning_count']}"
    )
    print(
        f"[HD8C] consolidated_sets={validation['hd8c_consolidated_recurrence_set_count']} "
        f"multi_episode_sets={validation['hd8c_multi_episode_set_count']} "
        f"non_mergeable_overlaps={validation['hd8c_non_mergeable_overlap_residual_count']}"
    )
    print("[BOUNDARY] real_multi_episode_pipeline_validated=True real_recurrence_evidence_observed=True")
    print("[BOUNDARY] semantic_recurrence_verified=False semantic_identity=False semantic_label=False causal_attribution=False")
    print("[BOUNDARY] capability_boundary=False capability_candidate=False registry=False blueprint=False runtime_plan=False runner=False")
    print("[BOUNDARY] hd8r_capture=False second_capture=False hd8r_input_observation=False input_dispatch=False")
    print(f"[INFO] Report: {output}")
    print("[OK] HD8R REAL multi-Episode recurrence-evidence validation passed")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD8R REAL multi-Episode recurrence evidence validation")
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--episode-count", type=int, default=DEFAULT_EPISODE_COUNT)
    parser.add_argument(
        "--resume-hd8b-report",
        default=None,
        help=(
            "Reuse an already-committed HD8B harness report and recover its exact HD5/HD6/HD7 chains by provenance; "
            "no new human demonstrations are recorded."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    try:
        resume = Path(args.resume_hd8b_report).expanduser() if args.resume_hd8b_report else None
        return _run(project_root, int(args.episode_count), resume)
    except KeyboardInterrupt:
        print("\n[ABORT] User cancelled HD8R REAL multi-Episode validation.")
        return 130
    except Exception as exc:
        print(f"\n[FAIL] HD8R REAL multi-Episode validation failed: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
