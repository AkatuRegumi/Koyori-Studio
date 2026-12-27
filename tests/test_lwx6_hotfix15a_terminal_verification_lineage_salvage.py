from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from automation_studio.learning_workflow_projection import _arm_for_resolution
from automation_studio.resident_learned_capability_grounding_verification import (
    EVIDENCE_COMPLETE,
    RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_CONTRACT,
    RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_SCHEMA,
    STATE_FILENAME,
)
from tools import learning_workflow_ux_live_salvage as salvage


def test_projection_prefers_terminal_evidence_complete_arm_lineage() -> None:
    status = {
        "verification_arms": [
            {
                "arm_id": "hd12b.arm.complete",
                "state": EVIDENCE_COMPLETE,
                "source_capability_candidate_grounding_resolution_id": "hd10c.resolution.target",
                "blueprint_path": "target.blueprint_v2.json",
                "blueprint_sha256": "sha256:" + "a" * 64,
                "captured_successful_run_count": 2,
            }
        ],
        "armed_verifications": [],
    }
    arm = _arm_for_resolution(status, "hd10c.resolution.target")
    assert arm["arm_id"] == "hd12b.arm.complete"
    assert arm["state"] == EVIDENCE_COMPLETE


def test_projection_keeps_active_only_status_backward_compatibility() -> None:
    status = {
        "armed_verifications": [
            {
                "arm_id": "hd12b.arm.active",
                "state": "ARMED",
                "source_capability_candidate_grounding_resolution_id": "hd10c.resolution.target",
            }
        ]
    }
    arm = _arm_for_resolution(status, "hd10c.resolution.target")
    assert arm["arm_id"] == "hd12b.arm.active"


def test_live_salvage_recovers_terminal_arm_from_durable_hd12b_state(tmp_path: Path) -> None:
    state_dir = tmp_path / "resident_state"
    root = state_dir / "learned_capability_grounding_verification"
    root.mkdir(parents=True)
    reviewed_sha = "sha256:" + "b" * 64
    payload = {
        "schema": RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_SCHEMA,
        "contract": RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_CONTRACT,
        "revision": 7,
        "latest_source_set_hash": "sha256:" + "c" * 64,
        "sources": [
            {
                "source_set_hash": "sha256:" + "c" * 64,
                "verification_arms": [
                    {
                        "arm_id": "hd12b.arm.terminal",
                        "state": EVIDENCE_COMPLETE,
                        "source_set_hash": "sha256:" + "c" * 64,
                        "source_capability_candidate_grounding_resolution_id": "hd10c.resolution.target",
                        "blueprint_path": "target.blueprint_v2.json",
                        "blueprint_sha256": reviewed_sha,
                        "captured_successful_run_ids": ["run.1", "run.2"],
                    }
                ],
            }
        ],
        "pending_runs": [],
        "abandoned_inflight_run_count": 0,
        "last_error": "",
    }
    (root / STATE_FILENAME).write_text(json.dumps(payload), encoding="utf-8")
    workspace = SimpleNamespace(resident_state_dir=state_dir)
    subject = {
        "linked_durable_facts": {
            "source_set_hash": "sha256:" + "c" * 64,
            "resolution_id": "hd10c.resolution.target",
            "reviewed_blueprint_sha256": reviewed_sha,
            "verification_arm_id": "",
        }
    }
    arm = salvage._terminal_arm_from_durable_state(workspace, subject)
    assert arm["arm_id"] == "hd12b.arm.terminal"
    assert arm["state"] == EVIDENCE_COMPLETE
    assert arm["captured_successful_run_count"] == 2


def test_live_salvage_requires_exact_terminal_arm_match(tmp_path: Path) -> None:
    state_dir = tmp_path / "resident_state"
    root = state_dir / "learned_capability_grounding_verification"
    root.mkdir(parents=True)
    payload = {
        "schema": RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_SCHEMA,
        "contract": RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_CONTRACT,
        "revision": 1,
        "latest_source_set_hash": "sha256:" + "d" * 64,
        "sources": [],
        "pending_runs": [],
        "abandoned_inflight_run_count": 0,
        "last_error": "",
    }
    (root / STATE_FILENAME).write_text(json.dumps(payload), encoding="utf-8")
    workspace = SimpleNamespace(resident_state_dir=state_dir)
    subject = {
        "linked_durable_facts": {
            "source_set_hash": "sha256:" + "d" * 64,
            "resolution_id": "hd10c.resolution.target",
            "reviewed_blueprint_sha256": "sha256:" + "e" * 64,
        }
    }
    try:
        salvage._terminal_arm_from_durable_state(workspace, subject)
    except RuntimeError as exc:
        assert str(exc) == "LWX6_LIVE_SALVAGE_TERMINAL_ARM_COUNT:0"
    else:
        raise AssertionError("expected fail-closed terminal arm mismatch")
