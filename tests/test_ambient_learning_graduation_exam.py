from __future__ import annotations

from pathlib import Path

from tools.ambient_learning_graduation_exam import (
    EXAM_CONTRACT,
    EXAM_SCHEMA,
    HOST_TITLE,
    OBSERVATION_BLUEPRINT,
    evaluate_al1_pause_resume,
    evaluate_current_ambient_recurrence,
    find_current_ambient_recurrence_request,
    evaluate_realization_admission_progress,
    _latest_grounding_resume_report,
    _validate_grounded_resume_receipt,
    find_approved_g2_realization_review,
    find_matching_g2_verification_arm,
)

ROOT = Path(__file__).resolve().parents[1]


def test_g2_al1_product_gate_requires_exact_idle_active_and_nonallowlisted_pause_reasons() -> None:
    idle = {"learning_mode": "autonomous_ambient", "learning_state": "ARMED_PAUSED", "eligibility_reason": "AMBIENT_IDLE_THRESHOLD_NOT_MET"}
    active = {"learning_mode": "autonomous_ambient", "learning_state": "ACTIVE", "eligibility_reason": "AMBIENT_IDLE_AND_SCOPE_ALLOWED"}
    scope = {"learning_mode": "autonomous_ambient", "learning_state": "ARMED_PAUSED", "eligibility_reason": "AMBIENT_FOREGROUND_APPLICATION_NOT_ALLOWED"}
    assert evaluate_al1_pause_resume(idle, active, scope)["ok"] is True
    assert evaluate_al1_pause_resume(idle, active, {**scope, "eligibility_reason": "OTHER"})["ok"] is False


def _ambient_pending_for_sessions(session_ids: list[str], *, created_at_ms: int = 100) -> dict:
    return {
        "pending_request_count": 1,
        "pending_requests": [
            {
                "request_id": "gr2.ambient.request.current",
                "review_source_kind": "ambient_stable_recurrence_pattern",
                "review_subject_id": "ls4.ambient.pattern.current",
                "source_pattern_hash": "sha256:" + "a" * 64,
                "created_at_ms": created_at_ms,
                "review_context": {
                    "transition_support_signature_hash": "sha256:" + "b" * 64,
                    "distinct_learning_session_count": len(session_ids),
                    "source_learning_session_ids": list(session_ids),
                },
            }
        ],
    }


def test_g2_recurrence_is_current_session_provenance_based_not_new_count_delta_based() -> None:
    sessions = ["desktop.ambient.current.1", "desktop.ambient.current.2", "desktop.ambient.current.3"]
    before = {
        "ambient_stable_pattern_count": 4,
        "ambient_grounding_review_submitted_pattern_count": 4,
        "ambient_visual_change_transition_count": 9,
    }
    # Durable LS4 identity may already exist from a previous interrupted graduation run.
    # The same stable pattern can be updated in place, so count deltas are not a valid rerun gate.
    after = {
        "ambient_stable_pattern_count": 4,
        "ambient_grounding_review_submitted_pattern_count": 4,
        "ambient_visual_change_transition_count": 12,
    }
    pending = _ambient_pending_for_sessions(sessions)
    result = evaluate_current_ambient_recurrence(before, after, pending, sessions)
    assert result["ok"] is True
    assert result["visual_change_transition_delta"] == 3
    assert result["matching_request_id"] == "gr2.ambient.request.current"
    assert evaluate_current_ambient_recurrence(
        before, {**after, "ambient_visual_change_transition_count": 11}, pending, sessions
    )["ok"] is False


def test_g2_recurrence_rejects_unrelated_historical_ambient_request_even_when_counts_exist() -> None:
    current = ["desktop.ambient.current.1", "desktop.ambient.current.2", "desktop.ambient.current.3"]
    old = ["desktop.ambient.old.1", "desktop.ambient.old.2", "desktop.ambient.old.3"]
    before = {"ambient_visual_change_transition_count": 9}
    after = {"ambient_visual_change_transition_count": 12, "ambient_stable_pattern_count": 7}
    pending = _ambient_pending_for_sessions(old)
    assert find_current_ambient_recurrence_request(pending, current) == {}
    assert evaluate_current_ambient_recurrence(before, after, pending, current)["ok"] is False


def test_g2_recurrence_prefers_newest_matching_current_session_request() -> None:
    sessions = ["s1", "s2", "s3"]
    older = _ambient_pending_for_sessions(sessions, created_at_ms=100)["pending_requests"][0]
    newer = dict(older)
    newer["request_id"] = "gr2.ambient.request.newer"
    newer["created_at_ms"] = 200
    pending = {"pending_requests": [older, newer]}
    assert find_current_ambient_recurrence_request(pending, sessions)["request_id"] == "gr2.ambient.request.newer"


def test_g2_final_closure_requires_review_verification_admission_and_library_install_deltas() -> None:
    before = {
        "realization_review_record_count": 1,
        "realization_review_approved_count": 1,
        "evidence_complete_arm_count": 2,
        "approved_admission_count": 3,
        "library_membership_install_count": 3,
    }
    after = {
        "realization_review_record_count": 2,
        "realization_review_approved_count": 2,
        "evidence_complete_arm_count": 3,
        "approved_admission_count": 4,
        "library_membership_install_count": 4,
    }
    assert evaluate_realization_admission_progress(before, after)["ok"] is True
    assert evaluate_realization_admission_progress(before, {**after, "evidence_complete_arm_count": 2})["ok"] is False
    assert evaluate_realization_admission_progress(before, {**after, "library_membership_install_count": 3})["ok"] is False


def test_g2_examiner_is_readonly_toward_koyori_authorities_and_private_messages_only_mutate_own_target() -> None:
    source = (ROOT / "tools" / "ambient_learning_graduation_exam.py").read_text(encoding="utf-8")
    assert EXAM_SCHEMA in source
    assert EXAM_CONTRACT.startswith("independent_self_owned_external_target_examiner_")
    assert "HOST_TITLE" in source
    for token in (
        "CONTROL_HEALTH",
        "CONTROL_LEARNING_STATUS",
        "CONTROL_LEARNING_AMBIENT_CONSOLIDATION_STATUS",
        "CONTROL_GROUNDING_REVIEW_STATUS",
        "CONTROL_GROUNDING_REVIEW_PENDING",
        "CONTROL_GROUNDING_REVIEW_RECEIPT",
        "CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS",
        "CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS",
        "CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS",
    ):
        assert token in source
    forbidden = (
        "CONTROL_LEARNING_AMBIENT_BEGIN",
        "CONTROL_LEARNING_STOP",
        "CONTROL_GROUNDING_REVIEW_SUBMIT",
        "CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT",
        "CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT",
        "CONTROL_AMBIENT_REALIZATION_AUTHOR_DRAFT",
        "CONTROL_DEMONSTRATION_REALIZATION_REVIEW_SUBMIT",
        "CONTROL_DEMONSTRATION_REALIZATION_VERIFICATION_ARM",
        "CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT",
        "CONTROL_SUBMIT_SAVED_BLUEPRINT",
        "RuntimePlanRunner",
        "run_minimal_runtime_plan",
        "InputService(",
        "pyautogui",
    )
    for token in forbidden:
        assert token not in source
    assert "SendMessageTimeoutW" in source
    assert "HOST_EXAMINER_ACK_ACTIVE" in source
    assert "HOST_EXAMINER_ACK_INACTIVE" in source
    assert "HOST_EXAMINER_SET_ACTIVE_MESSAGE" in source
    assert "HOST_EXAMINER_SET_INACTIVE_MESSAGE" in source
    target = (ROOT / "tools" / "ambient_learning_graduation_target.py").read_text(encoding="utf-8")
    assert "automation_studio" not in target
    assert "Normal target behavior: L activates the lamp" in target
    assert "WM_KEYDOWN" in target


def test_g2_semantic_observation_asset_is_generic_readonly_and_matches_exam_semantics() -> None:
    path = ROOT / OBSERVATION_BLUEPRINT.replace("\\", "/")
    text = path.read_text(encoding="utf-8")
    assert '"ui.ambient_lamp.active"' in text
    assert '"env.ui.ambient_lamp_control.v1"' in text
    assert '"target_rgb"' in text
    assert '"core_target_specific_branch": false' in text
    assert '"real_input": false' in text


def test_g2_launcher_runs_al2_preflight_then_interactive_exam() -> None:
    path = ROOT / "scripts" / "run_ambient_learning_graduation_exam_keep_open.bat"
    raw = path.read_bytes()
    assert raw.isascii()
    assert b"\r\n" in raw
    assert b"\n" not in raw.replace(b"\r\n", b"")
    text = raw.decode("ascii")
    assert ".venv\\Scripts\\python.exe" in text
    assert "run_al2_ambient_realization_bridge_focused_keep_open.bat" not in text
    assert "tests\\test_al2_ambient_realization_bridge.py" in text
    assert "tests\\test_ambient_learning_graduation_exam.py" in text
    assert "tools\\ambient_learning_graduation_exam.py" in text


def test_g2_interactive_exam_does_not_grade_human_ui_speed_and_reports_arm_timeout_context() -> None:
    source = (ROOT / "tools" / "ambient_learning_graduation_exam.py").read_text(encoding="utf-8")
    assert "HUMAN_ARM_TIMEOUT_S = 300.0" in source
    assert "HUMAN_SHORT_ACTION_TIMEOUT_S = 180.0" in source
    assert "HUMAN_LONG_ACTION_TIMEOUT_S = 600.0" in source
    assert "_human_ready_gate" in source
    assert "does NOT grade how quickly you operate the UI" in source
    assert "Last learning snapshot before arm timeout" in source
    assert "G2_SESSION_{session_index}_NOT_ARMED:{_snapshot_brief(armed)}" in source


def test_g2_scope_pause_instruction_disambiguates_shared_python_host_from_true_nonallowlisted_app() -> None:
    source = (ROOT / "tools" / "ambient_learning_graduation_exam.py").read_text(encoding="utf-8")
    assert "Switch specifically to File Explorer (explorer.exe)" in source
    assert "Do NOT switch to Koyori/Desktop Shell for this check" in source
    assert "it is also hosted by python.exe" in source
    assert "Koyori/Desktop Shell is not a valid pause target" in source


def test_g2_session_idle_wait_is_human_pacing_safe_and_sample_count_is_session_local() -> None:
    source = (ROOT / "tools" / "ambient_learning_graduation_exam.py").read_text(encoding="utf-8")
    session_source = source.split("def _run_ambient_session(", 1)[1].split("\ndef _run_exam(", 1)[0]
    learning_source = source.split("def _learning_snapshot(", 1)[1].split("\ndef _resident_snapshot(", 1)[0]

    # ACTIVE still requires the product's exact eligibility reason, but the examiner
    # no longer gives the human only ~35 seconds of setup slack beyond the real 60s gate.
    assert "IDLE_ACTIVE_TIMEOUT_S = 300.0" in source
    assert "only Koyori's real >=60-second idle eligibility gate is graded" in session_source
    assert "AMBIENT_REASON_IDLE_AND_SCOPE_ALLOWED" in session_source

    # Timing-sensitive session polling must not depend on unrelated lifecycle status endpoints.
    assert "_wait_learning_snapshot(" in session_source
    assert "_wait_snapshot(" not in session_source
    assert "CONTROL_LEARNING_STATUS" in learning_source
    for unrelated in (
        "CONTROL_GROUNDING_REVIEW_STATUS",
        "CONTROL_GROUNDING_REVIEW_PENDING",
        "CONTROL_GROUNDING_REVIEW_RECEIPT",
        "CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS",
        "CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS",
        "CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS",
    ):
        assert unrelated not in learning_source

    # ambient_sample_count is per-session.  Session 2/3 must measure growth from the
    # current ACTIVE snapshot, never carry Session 1's count forward.
    assert "active_sample_count = int(active.get(\"ambient_sample_count\"" in session_source
    assert "active_sample_count + 2" in session_source
    assert "baseline_sample_count" not in source


def test_g2_target_transition_uses_confirmed_self_owned_hwnd_handshake_not_fire_and_forget_queueing() -> None:
    source = (ROOT / "tools" / "ambient_learning_graduation_exam.py").read_text(encoding="utf-8")
    target = (ROOT / "tools" / "ambient_learning_graduation_target.py").read_text(encoding="utf-8")

    assert "def _send_host_message_confirmed(" in source
    assert "GetWindowThreadProcessId" in source
    assert "G2_HOST_PID_MISMATCH" in source
    assert "SendMessageTimeoutW" in source
    assert "SMTO_ABORTIFHUNG" in source
    assert "G2_HOST_MESSAGE_ACK_MISMATCH" in source
    assert "_post_host_message(" not in source
    assert "return HOST_EXAMINER_ACK_ACTIVE" in target
    assert "return HOST_EXAMINER_ACK_INACTIVE" in target


def test_g2_target_state_file_write_retries_transient_windows_replace_contention() -> None:
    target = (ROOT / "tools" / "ambient_learning_graduation_target.py").read_text(encoding="utf-8")
    assert "deadline = time.monotonic() + 1.5" in target
    assert "except OSError as exc:" in target
    assert "time.sleep(0.025)" in target


def test_g2_target_atomic_state_retry_is_behaviorally_bounded(tmp_path, monkeypatch) -> None:
    import tools.ambient_learning_graduation_target as target_module

    destination = tmp_path / "state.json"
    original_replace = target_module.os.replace
    attempts = {"count": 0}

    def flaky_replace(src, dst):
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise PermissionError("transient Windows-style replace contention")
        return original_replace(src, dst)

    monkeypatch.setattr(target_module.os, "replace", flaky_replace)
    target_module._atomic_json(destination, {"lamp_active": True})

    assert attempts["count"] == 3
    assert '"lamp_active": true' in destination.read_text(encoding="utf-8")


def test_g2_target_ack_commits_full_visual_paint_before_examiner_can_sample_transition() -> None:
    target = (ROOT / "tools" / "ambient_learning_graduation_target.py").read_text(encoding="utf-8")
    commit = target.split("    def commit_state() -> None:", 1)[1].split("\n    def set_active", 1)[0]
    assert "InvalidateRect(target_hwnd, None, False)" in commit
    assert "UpdateWindow(target_hwnd)" in commit
    # The old erase-then-later-paint sequence could expose a transient blank frame
    # and make identical logical transitions hash to different LS4 support shapes.
    assert 'InvalidateRect(wintypes.HWND(hwnd_holder["hwnd"]), None, True)' not in commit


def test_g2_recurrence_gate_is_rerun_safe_and_specific_to_current_three_sessions() -> None:
    source = (ROOT / "tools" / "ambient_learning_graduation_exam.py").read_text(encoding="utf-8")
    assert "THIS run's three Ambient session ids" in source
    assert "historical stable-pattern count deltas are not used" in source
    assert "G2_THREE_DISTINCT_CURRENT_SESSION_IDS_NOT_PROVEN" in source
    assert "matching_request_id" in source
    assert "_wait_grounding_receipt" in source
    assert "G2_GR2_HUMAN_REVIEW_NOT_COMPLETED_FOR_CURRENT_REQUEST" in source


def test_g2_post_grounding_reads_use_bounded_aggregate_timeout_and_retry_surface() -> None:
    source = (ROOT / "tools" / "ambient_learning_graduation_exam.py").read_text(encoding="utf-8")
    assert "AGGREGATE_CONTROL_TIMEOUT_S = 8.0" in source
    assert "POST_HUMAN_MUTATION_SNAPSHOT_TIMEOUT_S = 30.0" in source
    resident_snapshot = source.split("def _resident_snapshot(", 1)[1].split("\ndef evaluate_al1_pause_resume", 1)[0]
    assert "timeout_s=AGGREGATE_CONTROL_TIMEOUT_S" in resident_snapshot
    human_section = source.split("[HUMAN REVIEW]", 1)[1].split("[REALIZATION]", 1)[0]
    assert "_wait_snapshot(" in human_section
    assert "review_before = grounded" in human_section


def test_g2_resume_latest_requires_prior_three_session_proof(tmp_path: Path) -> None:
    run_dir = tmp_path / "runs" / "latest" / "ambient_learning_graduation_exam" / "20260903-222218"
    run_dir.mkdir(parents=True)
    report = {
        "schema": EXAM_SCHEMA,
        "contract": EXAM_CONTRACT,
        "ok": False,
        "al1_product_gate": {"ok": True},
        "sessions": [
            {"active": {"learning_session_id": "s1"}},
            {"active": {"learning_session_id": "s2"}},
            {"active": {"learning_session_id": "s3"}},
        ],
        "ambient_recurrence": {
            "evaluation": {"ok": True, "matching_request_id": "gr2.ambient.request.current"}
        },
    }
    import json
    (run_dir / "latest_report.json").write_text(json.dumps(report), encoding="utf-8")
    path, loaded = _latest_grounding_resume_report(tmp_path)
    assert path == run_dir / "latest_report.json"
    assert loaded["ambient_recurrence"]["evaluation"]["matching_request_id"] == "gr2.ambient.request.current"


def test_g2_resume_receipt_must_be_grounded_and_cover_exact_prior_sessions(monkeypatch, tmp_path: Path) -> None:
    report = {
        "sessions": [
            {"active": {"learning_session_id": "s1"}},
            {"active": {"learning_session_id": "s2"}},
            {"active": {"learning_session_id": "s3"}},
        ],
        "ambient_recurrence": {
            "evaluation": {"ok": True, "matching_request_id": "gr2.ambient.request.current"}
        },
    }
    good = {
        "request_id": "gr2.ambient.request.current",
        "ambient_semantic_grounding_evidence": {
            "review_disposition": "grounded",
            "source_learning_session_ids": ["old", "s1", "s2", "s3"],
        },
    }
    import tools.ambient_learning_graduation_exam as exam
    monkeypatch.setattr(exam, "_ambient_review_receipt", lambda *_args, **_kwargs: good)
    assert _validate_grounded_resume_receipt(tmp_path, report)["request_id"] == "gr2.ambient.request.current"
    bad = {**good, "ambient_semantic_grounding_evidence": {"review_disposition": "reject", "source_learning_session_ids": ["s1", "s2", "s3"]}}
    monkeypatch.setattr(exam, "_ambient_review_receipt", lambda *_args, **_kwargs: bad)
    import pytest
    with pytest.raises(RuntimeError, match="G2_RESUME_RECEIPT_NOT_GROUNDED"):
        _validate_grounded_resume_receipt(tmp_path, report)


def test_g2_resume_launcher_is_readonly_and_skips_only_proven_grounded_prefix() -> None:
    resume = (ROOT / "scripts" / "run_ambient_learning_graduation_resume_latest_after_grounding_keep_open.bat").read_text(encoding="ascii")
    assert "--resume-latest-after-grounding" in resume
    assert "run_ambient_learning_graduation_exam_keep_open.bat" in resume
    source = (ROOT / "tools" / "ambient_learning_graduation_exam.py").read_text(encoding="utf-8")
    assert "prior_three_session_proof_preserved" in source
    assert "_validate_grounded_resume_receipt" in source
    assert "Skipping repeated 3 x 60-second Ambient sessions" in source


def test_g2_stage_resume_matches_exact_approved_ambient_realization_review() -> None:
    realization = {
        "source_set_hash": "sha256:set",
        "candidates": [
            {
                "candidate_id": "action.realization.g2",
                "source_kind": "ambient_learning",
                "semantic_action_role": "activate_ambient_lamp",
                "environment_contract_id": "env.ui.ambient_lamp_control.v1",
            },
            {
                "candidate_id": "action.realization.other",
                "source_kind": "ambient_learning",
                "semantic_action_role": "other",
                "environment_contract_id": "env.other",
            },
        ],
    }
    review_status = {
        "records": [
            {
                "review_id": "dr4.review.old",
                "status": "APPROVED",
                "review_decision": "approve",
                "source_set_hash": "sha256:set",
                "source_candidate_id": "action.realization.g2",
                "source_capability_candidate_grounding_resolution_id": "hd10c.resolution.g2",
                "final_blueprint_sha256": "sha256:abc",
                "target_path": "C:/tmp/g2.blueprint_v2.json",
                "reviewed_at_ms": 10,
            },
            {
                "review_id": "dr4.review.new",
                "status": "APPROVED",
                "review_decision": "approve",
                "source_set_hash": "sha256:set",
                "source_candidate_id": "action.realization.g2",
                "source_capability_candidate_grounding_resolution_id": "hd10c.resolution.g2",
                "final_blueprint_sha256": "sha256:def",
                "target_path": "C:/tmp/g2-new.blueprint_v2.json",
                "reviewed_at_ms": 20,
            },
            {
                "review_id": "dr4.review.unrelated",
                "status": "APPROVED",
                "review_decision": "approve",
                "source_set_hash": "sha256:set",
                "source_candidate_id": "action.realization.other",
                "source_capability_candidate_grounding_resolution_id": "hd10c.resolution.other",
                "final_blueprint_sha256": "sha256:zzz",
                "target_path": "C:/tmp/other.blueprint_v2.json",
                "reviewed_at_ms": 30,
            },
        ]
    }
    matched = find_approved_g2_realization_review(realization, review_status)
    assert matched["review_id"] == "dr4.review.new"


def test_g2_stage_resume_matches_arm_by_durable_review_identity_not_counter_delta() -> None:
    review = {
        "source_set_hash": "sha256:set",
        "source_capability_candidate_grounding_resolution_id": "hd10c.resolution.g2",
        "final_blueprint_sha256": "sha256:def",
        "target_path": "C:/tmp/g2.blueprint_v2.json",
    }
    status = {
        "armed_verifications": [
            {
                "arm_id": "hd12b.arm.other",
                "source_set_hash": "sha256:set",
                "source_capability_candidate_grounding_resolution_id": "hd10c.resolution.g2",
                "blueprint_sha256": "sha256:wrong",
                "blueprint_path": "C:/tmp/g2.blueprint_v2.json",
            },
            {
                "arm_id": "hd12b.arm.g2",
                "source_set_hash": "sha256:set",
                "source_capability_candidate_grounding_resolution_id": "hd10c.resolution.g2",
                "blueprint_sha256": "sha256:def",
                "blueprint_path": "C:\\tmp\\g2.blueprint_v2.json",
            },
        ]
    }
    matched = find_matching_g2_verification_arm(status, review)
    assert matched["arm_id"] == "hd12b.arm.g2"


def test_g2_latest_progress_launcher_is_readonly_stage_aware() -> None:
    resume = (ROOT / "scripts" / "run_ambient_learning_graduation_resume_latest_progress_keep_open.bat").read_text(encoding="ascii")
    assert "--resume-latest-progress" in resume
    assert "run_ambient_learning_graduation_exam_keep_open.bat" in resume
    source = (ROOT / "tools" / "ambient_learning_graduation_exam.py").read_text(encoding="utf-8")
    assert "accepted_approved_dr4_review" in source
    assert "accepted_existing_hd12b_arm" in source
    assert "Skipping repeated HD10C / HD10D / AL2 authoring / DR4 approval" in source
    assert "G2_VERIFICATION_ARM_NOT_OBSERVED_FOR_APPROVED_REVIEW" in source


def test_g2_final_progress_can_accept_preexisting_exact_approved_review() -> None:
    before = {
        "realization_review_record_count": 10,
        "realization_review_approved_count": 4,
        "evidence_complete_arm_count": 1,
        "approved_admission_count": 1,
        "library_membership_install_count": 1,
    }
    after = {
        "realization_review_record_count": 10,
        "realization_review_approved_count": 4,
        "evidence_complete_arm_count": 2,
        "approved_admission_count": 2,
        "library_membership_install_count": 2,
    }
    from tools.ambient_learning_graduation_exam import evaluate_realization_admission_progress
    result = evaluate_realization_admission_progress(before, after, realization_review_already_proven=True)
    assert result["ok"] is True
    assert result["realization_review_already_proven"] is True
