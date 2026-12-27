from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

import tools.hd8r_real_multi_episode_recurrence_validation as hd8r


def _projection_hash(ch: str) -> str:
    return "sha256:" + ch * 64


def _episode_chain(index: int) -> dict:
    episode_id = f"hd8r.real.fixture.{index}"
    episode_hash = _projection_hash(str(index))
    hd6_hash = _projection_hash(chr(ord("a") + index))
    hd7_hash = _projection_hash(chr(ord("d") + index))
    episode = {
        "episode_id": episode_id,
        "content_hash": episode_hash,
        "input_events": [{"sequence": n} for n in range(10 + index)],
        "scene_anchors": [{"sequence": n} for n in range(3 + index)],
    }
    hd6_projection = {
        "projection_hash": hd6_hash,
        "segment_visual_transition_evidence_count": 4 + index,
        "segments_with_visual_change": 3 + index,
    }
    hd7_projection = {
        "projection_hash": hd7_hash,
        "source_episode_id": episode_id,
        "semantic_transition_hypothesis_count": 2 + index,
        "semantic_transition_hypotheses": [
            {"transition_support_signature_hash": _projection_hash(chr(ord("g") + index))},
            {"transition_support_signature_hash": _projection_hash(chr(ord("j") + index))},
        ],
    }
    return {
        "hd5": {
            "ok": True,
            "episode": episode,
            "visual_validation": {
                "all_scene_visual_identity_proven": True,
                "durable_artifacts_exist": True,
                "distinct_artifact_hash_count": 3 + index,
                "visual_anchor_count": 3 + index,
                "second_capture_producer": False,
            },
        },
        "hd6": {
            "ok": True,
            "source_hd5_episode_id": episode_id,
            "projection": hd6_projection,
        },
        "hd7": {
            "ok": True,
            "source_episode_id": episode_id,
            "source_hd6_projection_hash": hd6_hash,
            "projection": hd7_projection,
        },
    }


def _reports(chains: list[dict]) -> tuple[dict, dict, dict]:
    episode_ids = [chain["hd5"]["episode"]["episode_id"] for chain in chains]
    refs = [{"source_episode_id": episode_id} for episode_id in episode_ids]
    hd8a_projection = {
        "source_episode_refs": refs,
        "pairwise_alignment_evidence_count": 3,
        "pair_class_counts": {
            hd8r.PAIR_CLASS_EXACT: 2,
            hd8r.PAIR_CLASS_COMPATIBLE: 1,
            "incompatible_support": 0,
        },
        "alignment_candidate_count": 3,
        "unmatched_hypothesis_count": 0,
        "ambiguous_membership_count": 1,
    }
    hd8b_projection = {
        "source_episode_refs": refs,
        "recurrent_pattern_candidate_count": 1,
        "pair_only_alignment_residual_count": 0,
        "transitive_bridge_warning_count": 0,
        "recurrence_verified": False,
    }
    hd8c_projection = {
        "source_episode_refs": refs,
        "consolidated_recurrence_set_candidate_count": 1,
        "multi_episode_consolidated_recurrence_set_count": 1,
        "non_mergeable_overlap_residual_count": 0,
        "recurrence_verified": False,
        "consolidated_recurrence_set_candidates": [
            {"member_count": 3, "supporting_pair_count": 3, "required_complete_pair_count": 3}
        ],
    }
    authority = {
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
        "capture_owned": False,
        "second_capture_producer": False,
        "input_dispatched": False,
    }
    return (
        {"ok": True, "projection": hd8a_projection, "authority": deepcopy(authority)},
        {"ok": True, "projection": hd8b_projection, "authority": deepcopy(authority)},
        {"ok": True, "projection": hd8c_projection, "authority": deepcopy(authority)},
    )


def _identity_validators(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hd8r, "validate_human_demonstration_segment_visual_transition_projection", lambda value: value)
    monkeypatch.setattr(hd8r, "validate_human_demonstration_semantic_transition_hypothesis_projection", lambda value: value)
    monkeypatch.setattr(hd8r, "validate_human_demonstration_cross_episode_alignment_evidence", lambda value: value)
    monkeypatch.setattr(hd8r, "validate_human_demonstration_cross_episode_recurrent_pattern_evidence", lambda value: value)
    monkeypatch.setattr(hd8r, "validate_human_demonstration_cross_episode_recurrence_consolidation_evidence", lambda value: value)


def test_hd8r_bundle_accepts_three_independent_real_chains_and_keeps_semantic_truth_false(monkeypatch: pytest.MonkeyPatch) -> None:
    _identity_validators(monkeypatch)
    chains = [_episode_chain(1), _episode_chain(2), _episode_chain(3)]
    hd8a, hd8b, hd8c = _reports(chains)
    result = hd8r.validate_real_multi_episode_bundle(
        episode_chains=chains,
        hd8a_report=hd8a,
        hd8b_report=hd8b,
        hd8c_report=hd8c,
    )
    assert result["episode_count"] == 3
    assert len(set(result["episode_ids"])) == 3
    assert result["hd8a_supported_pair_count"] == 3
    assert result["hd8b_recurrent_pattern_candidate_count"] == 1
    assert result["hd8c_consolidated_recurrence_set_count"] == 1
    assert result["real_independent_episode_identity_proven"] is True
    assert result["real_recurrence_consolidation_evidence_observed"] is True
    assert result["semantic_recurrence_truth_claimed"] is False


def test_hd8r_rejects_duplicate_episode_content_even_when_ids_differ(monkeypatch: pytest.MonkeyPatch) -> None:
    _identity_validators(monkeypatch)
    chains = [_episode_chain(1), _episode_chain(2), _episode_chain(3)]
    chains[2]["hd5"]["episode"]["content_hash"] = chains[1]["hd5"]["episode"]["content_hash"]
    hd8a, hd8b, hd8c = _reports(chains)
    with pytest.raises(hd8r.HD8RValidationError, match="DUPLICATE_EPISODE_CONTENT"):
        hd8r.validate_real_multi_episode_bundle(
            episode_chains=chains,
            hd8a_report=hd8a,
            hd8b_report=hd8b,
            hd8c_report=hd8c,
        )


def test_hd8r_rejects_real_gate_when_no_three_episode_recurrence_is_observed(monkeypatch: pytest.MonkeyPatch) -> None:
    _identity_validators(monkeypatch)
    chains = [_episode_chain(1), _episode_chain(2), _episode_chain(3)]
    hd8a, hd8b, hd8c = _reports(chains)
    hd8b["projection"]["recurrent_pattern_candidate_count"] = 0
    with pytest.raises(hd8r.HD8RValidationError, match="THREE_EPISODE_RECURRENCE_EVIDENCE_NOT_OBSERVED"):
        hd8r.validate_real_multi_episode_bundle(
            episode_chains=chains,
            hd8a_report=hd8a,
            hd8b_report=hd8b,
            hd8c_report=hd8c,
        )


def test_hd8r_rejects_cross_episode_authority_escalation(monkeypatch: pytest.MonkeyPatch) -> None:
    _identity_validators(monkeypatch)
    chains = [_episode_chain(1), _episode_chain(2), _episode_chain(3)]
    hd8a, hd8b, hd8c = _reports(chains)
    hd8c["authority"]["capability_candidate_formed"] = True
    with pytest.raises(hd8r.HD8RValidationError, match="AUTHORITY_ESCALATION"):
        hd8r.validate_real_multi_episode_bundle(
            episode_chains=chains,
            hd8a_report=hd8a,
            hd8b_report=hd8b,
            hd8c_report=hd8c,
        )


def test_hd8r_new_report_detection_requires_a_new_or_changed_timestamped_commit(tmp_path: Path) -> None:
    run_root = tmp_path / "runs" / "latest" / "gate"
    old_dir = run_root / "20260825-100000"
    old_dir.mkdir(parents=True)
    old = old_dir / "report.json"
    old.write_text('{"ok": true, "n": 1}', encoding="utf-8")
    before = hd8r._snapshot_reports(run_root, "report.json")
    with pytest.raises(hd8r.HD8RValidationError, match="NEW_REPORT_NOT_FOUND"):
        hd8r._find_new_report(run_root, "report.json", before)

    new_dir = run_root / "20260825-100100"
    new_dir.mkdir(parents=True)
    new = new_dir / "report.json"
    new.write_text('{"ok": true, "n": 2}', encoding="utf-8")
    assert hd8r._find_new_report(run_root, "report.json", before) == new.resolve(strict=False)


def test_hd8r_harness_only_orchestrates_accepted_tools_and_has_no_direct_runtime_capture_or_input_authority() -> None:
    source = Path(hd8r.__file__).read_text(encoding="utf-8")
    for token in (
        "runtime_plan.runner",
        "canonical_application_run_service",
        "learned_capability_registry",
        "learned_capability_semantic_contract",
        "SendInput",
        "pyautogui",
        "pynput",
        "SetWindowsHookEx",
        "WindowsGraphicsCapture",
        "FrameLease",
    ):
        assert token not in source
    assert "hd5_real_visual_anchor_evidence_smoke.py" in source
    assert "hd6_human_demonstration_segment_visual_transition_evidence.py" in source
    assert "hd7_human_demonstration_semantic_transition_hypothesis.py" in source
    assert "hd8_cross_episode_alignment_evidence.py" in source
    assert "hd8b_human_demonstration_cross_episode_recurrent_pattern.py" in source
    assert "hd8c_human_demonstration_cross_episode_recurrence_consolidation.py" in source
    assert "semantic_recurrence_verified\": False" in source


def test_hd8r_launcher_runs_source_gate_then_real_multi_episode_harness() -> None:
    root = Path(hd8r.__file__).resolve().parents[1]
    launcher = (root / "scripts" / "run_hd8r_real_multi_episode_recurrence_validation_keep_open.bat").read_text(encoding="utf-8")
    assert "test_hd8r_real_multi_episode_recurrence_validation.py" in launcher
    assert "test_hd8c_cross_episode_recurrence_consolidation_evidence.py" in launcher
    assert "tools\\hd8r_real_multi_episode_recurrence_validation.py" in launcher
    assert "--episode-count 3" in launcher
    assert "do NOT copy an Episode or only change its id" in launcher


def test_hd8r_direct_script_entry_bootstraps_project_root_and_help_works() -> None:
    root = Path(hd8r.__file__).resolve().parents[1]
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [sys.executable, "tools/hd8r_real_multi_episode_recurrence_validation.py", "--help"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "Koyori HD8R REAL multi-Episode recurrence evidence validation" in completed.stdout


def test_hd8r_resume_recovers_exact_committed_chains_without_new_demonstration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        hd8r,
        "validate_human_demonstration_cross_episode_recurrent_pattern_evidence",
        lambda value: value,
    )
    monkeypatch.setattr(
        hd8r,
        "validate_human_demonstration_cross_episode_alignment_evidence",
        lambda value: value,
    )

    refs = []
    for index in range(1, 4):
        episode_id = f"resume.episode.{index}"
        episode_hash = _projection_hash(str(index))
        hd6_hash = _projection_hash(chr(ord("a") + index))
        hd7_hash = _projection_hash(chr(ord("d") + index))
        refs.append({
            "source_episode_id": episode_id,
            "source_episode_content_hash": episode_hash,
            "source_hd6_visual_transition_projection_hash": hd6_hash,
            "source_hd7_projection_hash": hd7_hash,
        })

        hd5_dir = tmp_path / "runs" / "latest" / "hd5_real_visual_anchor_evidence_smoke" / f"20260101-00000{index}"
        hd6_dir = tmp_path / "runs" / "latest" / "hd6_human_demonstration_segment_visual_transition_evidence" / f"20260101-00000{index}"
        hd7_dir = tmp_path / "runs" / "latest" / "hd7_human_demonstration_semantic_transition_hypothesis" / f"20260101-00000{index}"
        hd5_dir.mkdir(parents=True)
        hd6_dir.mkdir(parents=True)
        hd7_dir.mkdir(parents=True)
        (hd5_dir / "hd5_real_visual_anchor_evidence_report.json").write_text(
            json.dumps({"ok": True, "episode": {"episode_id": episode_id, "content_hash": episode_hash}}),
            encoding="utf-8",
        )
        (hd6_dir / "hd6_segment_visual_transition_evidence_report.json").write_text(
            json.dumps({"ok": True, "source_hd5_episode_id": episode_id, "projection": {"projection_hash": hd6_hash}}),
            encoding="utf-8",
        )
        (hd7_dir / "hd7_semantic_transition_hypothesis_report.json").write_text(
            json.dumps({"ok": True, "source_episode_id": episode_id, "projection": {"projection_hash": hd7_hash}}),
            encoding="utf-8",
        )

    hd8a_dir = tmp_path / "runs" / "latest" / "hd8_cross_episode_alignment_evidence" / "20260101-000010"
    hd8a_dir.mkdir(parents=True)
    hd8a_path = hd8a_dir / "hd8_cross_episode_alignment_evidence_report.json"
    hd8a_hash = _projection_hash("f")
    hd8a_path.write_text(
        json.dumps({"ok": True, "projection": {"projection_hash": hd8a_hash}}),
        encoding="utf-8",
    )

    hd8b_dir = tmp_path / "runs" / "latest" / "hd8b_cross_episode_recurrent_pattern_evidence" / "20260101-000011"
    hd8b_dir.mkdir(parents=True)
    hd8b_path = hd8b_dir / "hd8b_cross_episode_recurrent_pattern_evidence_report.json"
    hd8b_path.write_text(
        json.dumps({
            "ok": True,
            "source_hd8a_report": str(hd8a_path),
            "source_hd8a_projection_hash": hd8a_hash,
            "projection": {"source_episode_refs": refs},
        }),
        encoding="utf-8",
    )

    chains, chain_paths, recovered_hd8a, recovered_hd8b = hd8r._resume_chains_from_committed_hd8b(
        project_root=tmp_path,
        hd8b_report_path=hd8b_path,
    )

    assert len(chains) == 3
    assert len(chain_paths) == 3
    assert recovered_hd8a == hd8a_path.resolve(strict=False)
    assert recovered_hd8b == hd8b_path.resolve(strict=False)
    assert [chain["hd5"]["episode"]["episode_id"] for chain in chains] == [
        "resume.episode.1",
        "resume.episode.2",
        "resume.episode.3",
    ]
