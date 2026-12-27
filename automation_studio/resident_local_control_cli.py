from __future__ import annotations

"""Thin command-line client for the Koyori Resident local control plane."""

import argparse
import json
from pathlib import Path
import sys
import time
from typing import Any, Mapping

from automation_studio.resident_local_control import (
    CONTROL_CAPABILITIES, CONTROL_AUTHORING_SEARCH, CONTROL_BLUEPRINT_PREFLIGHT,
    CONTROL_GOAL_PROVIDER_STATUS, CONTROL_HEALTH_SUMMARY, CONTROL_WINDOW_TARGET_CANDIDATES,
    CONTROL_TASK_CONTINUITY,
    CONTROL_AUTHORED_SKILL_PROPOSE, CONTROL_AUTHORED_SKILL_CANDIDATE, CONTROL_AUTHORED_SKILL_APPROVE,
    CONTROL_TEMPORAL_WAKE_STATUS, CONTROL_TEMPORAL_WAKE_SCHEDULE,
    CONTROL_TEMPORAL_WAKE_CANCEL, CONTROL_TEMPORAL_WAKE_REASSESS,
    CONTROL_SAFETY_STATUS, CONTROL_RECOVER_SAFETY_QUARANTINE,
    CONTROL_WINDOW_TARGET_SNAPSHOT, CONTROL_WINDOW_TARGET_PROFILES,
    CONTROL_WINDOW_TARGET_BIND_SELECTED, CONTROL_WINDOW_TARGET_BIND_PROFILE,
    CONTROL_WINDOW_TARGET_RERESOLVE, CONTROL_WINDOW_TARGET_UNBIND,
    CONTROL_WINDOW_TARGET_RESOLVE_LEASE,
    CONTROL_CONFIGURE_OBSERVATION,
    CONTROL_CONTEXT_CURRENT,
    CONTROL_CONTEXT_RECENT,
    CONTROL_ATTENTION_BEGIN,
    CONTROL_ATTENTION_END,
    CONTROL_VISUAL_CURRENT,
    CONTROL_CONSULTATION_CONTEXT,
    CONTROL_CONSULT,
    CONTROL_CONSULTATION_HEALTH,
    CONTROL_FOREGROUND_CONTEXT,
    CONTROL_HUMAN_DEMONSTRATION_BEGIN,
    CONTROL_HUMAN_DEMONSTRATION_STATUS,
    CONTROL_HUMAN_DEMONSTRATION_END,
    CONTROL_HUMAN_DEMONSTRATION_ABORT,
    CONTROL_LEARNING_MANUAL_BEGIN,
    CONTROL_LEARNING_AMBIENT_BEGIN,
    CONTROL_LEARNING_STATUS,
    CONTROL_LEARNING_STOP,
    CONTROL_LEARNING_PROJECTION_STATUS,
    CONTROL_LEARNING_AMBIENT_CONSOLIDATION_STATUS,
    CONTROL_GROUNDING_REVIEW_STATUS,
    CONTROL_GROUNDING_REVIEW_PENDING,
    CONTROL_GROUNDING_REVIEW_SUBMIT,
    CONTROL_GROUNDING_REVIEW_RECEIPT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING,
    CONTROL_AMBIENT_REALIZATION_CANDIDATES,
    CONTROL_AMBIENT_REALIZATION_AUTHOR_DRAFT,
    CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_PENDING,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_SUBMIT,
    CONTROL_DEMONSTRATION_REALIZATION_VERIFICATION_ARM,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_DISARM,
    CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS,
    CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION,
    CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT,
    CONTROL_ENVIRONMENT_SNAPSHOT,
    CONTROL_HEALTH,
    CONTROL_BACKGROUND_WORK_DIAGNOSTICS,
    CONTROL_STATE_PROJECTION,
    CONTROL_OBSERVE_ONCE,
    CONTROL_PENDING_CLARIFICATIONS,
    CONTROL_REPLY_CLARIFICATION,
    CONTROL_PENDING_RESOLUTION_ESCALATIONS,
    CONTROL_RECENT_REQUESTS,
    CONTROL_REQUEST_SNAPSHOT,
    CONTROL_RUN_COMMAND,
    CONTROL_RUN_SNAPSHOT,
    CONTROL_SHUTDOWN,
    CONTROL_ENDPOINT_UNAVAILABLE,
    CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL,
    CONTROL_SUBMIT_SAVED_BLUEPRINT,
    CONTROL_TEACHING_CONVERSATION_STATUS,
    CONTROL_DEVICE_HEALTH_ADMISSION,
    ResidentLocalControlClient,
)
from automation_studio.resident_product_process import (
    PROCESS_STOPPED,
    default_resident_state_dir,
    wait_for_resident_stopped,
    request_resident_shutdown,
)


def _json_mapping(text: str | None) -> dict[str, Any]:
    if not text:
        return {}
    payload = json.loads(text)
    if not isinstance(payload, Mapping):
        raise ValueError("--run-json must be a JSON object")
    return dict(payload)


def _history_list(text: str | None) -> list[dict[str, str]]:
    if not text:
        return []
    payload = json.loads(text)
    if not isinstance(payload, list):
        raise ValueError("--history-json must be a JSON array")
    result: list[dict[str, str]] = []
    for item in payload:
        if not isinstance(item, Mapping):
            raise ValueError("--history-json items must be objects")
        result.append({"role": str(item.get("role", "") or ""), "content": str(item.get("content", "") or "")})
    return result


def _print_response(response: Mapping[str, Any]) -> int:
    print(json.dumps(dict(response), ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if bool(response.get("ok", False)) else 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori Resident local control client")
    parser.add_argument("--state-dir", default=None)
    parser.add_argument("--timeout-s", type=float, default=5.0)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("health")
    sub.add_parser("safety-status", help="read HOST_RESTART_INPUT_SAFETY_UNCERTAIN / quarantine recovery state")
    recover_safety = sub.add_parser("recover-safety", help="explicitly confirm operator safety recovery; never resumes old run")
    recover_safety.add_argument("--confirm-operator-recovery", action="store_true")
    recover_safety.add_argument("--blocked-run-id", default="")
    recover_safety.add_argument("--host-epoch", default="")
    recover_safety.add_argument("--note", default="")
    continuity = sub.add_parser("task-continuity", help="read durable task receipts; never resume execution")
    continuity.add_argument("--task-id", default="")
    continuity.add_argument("--project-path", default="")
    continuity.add_argument("--goal-ref", default="")
    continuity.add_argument("--goal-revision", default="")
    sub.add_parser("capabilities")
    sub.add_parser("provider-status")
    sub.add_parser("health-summary")
    wake = sub.add_parser("temporal-wake")
    wake_commands = wake.add_subparsers(dest="wake_command", required=True)
    wake_status = wake_commands.add_parser("status")
    wake_status.add_argument("--after-cursor", type=int, default=0)
    wake_status.add_argument("--limit", type=int, default=64)
    wake_schedule = wake_commands.add_parser("schedule")
    wake_schedule.add_argument("intent_file")
    wake_cancel = wake_commands.add_parser("cancel")
    wake_cancel.add_argument("wake_id")
    wake_commands.add_parser("reassess")
    propose = sub.add_parser("propose-authored-skill")
    propose.add_argument("proposal_file")
    candidate = sub.add_parser("authored-skill-candidate")
    candidate.add_argument("candidate_id")
    review = sub.add_parser("review-authored-skill")
    review.add_argument("candidate_id")
    review.add_argument("--expected-hash", required=True)
    review.add_argument("--review-ref", required=True)
    review.add_argument("--confirm-human-review", action="store_true")
    search = sub.add_parser("authoring-search")
    search.add_argument("--search", default="")
    search.add_argument("--spec", action="append", default=[])
    search.add_argument("--context", default="canonical_live_product")
    search.add_argument("--limit", type=int, default=32)
    preflight = sub.add_parser("preflight-blueprint")
    preflight.add_argument("project_path")
    preflight.add_argument("--execution-mode", default="dry_run")
    target = sub.add_parser("window-target")
    target.add_argument("action", choices=["candidates", "snapshot", "profiles", "bind-selected", "bind-profile", "reresolve", "unbind", "lease"])
    target.add_argument("--hwnd", type=int)
    target.add_argument("--profile-id", default="")
    target.add_argument("--role", default="primary")
    sub.add_parser("background-work")
    sub.add_parser("state")
    sub.add_parser("teaching-conversation-status")
    brain_admission = sub.add_parser("brain-invoke-admission")
    brain_admission.add_argument("--device", default="")

    saved = sub.add_parser("submit-blueprint")
    saved.add_argument("project_path")
    saved.add_argument("--request-id", default="")
    saved.add_argument("--run-json", default="{}")

    goal = sub.add_parser("submit-goal")
    goal.add_argument("seed_blueprint_path")
    goal.add_argument("target_blueprint_path")
    goal.add_argument("raw_goal_text")
    goal.add_argument("--locale", default="zh-CN")
    goal.add_argument("--request-id", default="")
    goal.add_argument("--run-json", default="{}")
    goal.add_argument(
        "--authoring-mode",
        choices=("SINGLE_BEHAVIOR", "GENERALIZED_MULTI_STAGE"),
        default="SINGLE_BEHAVIOR",
    )
    goal.add_argument("--learned-behavior-path", action="append", default=None)
    goal.add_argument("--capability-blueprint-path", action="append", default=None)
    goal.add_argument("--project-name", default="Resident Generalized Multi-stage Goal")
    goal.add_argument("--provider-id", default="")
    goal.add_argument("--model-id", default="")
    goal.add_argument("--provider-timeout-ms", type=int, default=5000)
    goal.add_argument("--max-stages", type=int, default=12)
    goal.add_argument("--max-connections", type=int, default=24)
    goal.add_argument("--max-revisions", type=int, default=3)
    goal.add_argument("--enable-advisor-escalation", action="store_true")
    goal.add_argument("--disable-resident-advisor-policy", action="store_true")
    goal.add_argument("--advisor-provider-id", default="")
    goal.add_argument("--advisor-model-id", default="")
    goal.add_argument("--advisor-timeout-ms", type=int, default=5000)
    goal.add_argument("--max-consultations", type=int, choices=(1, 2, 3), default=1)

    req = sub.add_parser("request")
    req.add_argument("request_id")

    recent = sub.add_parser("recent")
    recent.add_argument("--limit", type=int, default=20)

    clarifications = sub.add_parser("clarifications")
    clarifications.add_argument("--limit", type=int, default=20)

    escalations = sub.add_parser("escalations")
    escalations.add_argument("--limit", type=int, default=20)

    reply_clarification = sub.add_parser("reply-clarification")
    reply_clarification.add_argument("clarification_id")
    reply_clarification.add_argument("reply_text")
    reply_clarification.add_argument("--request-id", default="")

    run = sub.add_parser("run")
    run.add_argument("run_id")

    for command in ("pause", "resume", "stop", "cancel"):
        item = sub.add_parser(command)
        item.add_argument("run_id")
        item.add_argument("--reason", default="")

    sub.add_parser("environment")
    sub.add_parser("observe-once")

    context = sub.add_parser("context")
    context.add_argument("--refresh-observation", action="store_true")

    context_recent = sub.add_parser("context-recent")
    context_recent.add_argument("--limit", type=int, default=30)
    context_recent.add_argument("--since-ms", type=int, default=0)

    attention = sub.add_parser("attention")
    attention.add_argument("reason")
    attention.add_argument("--focus", default="")
    attention.add_argument("--duration-ms", type=int, default=60000)

    attention_end = sub.add_parser("attention-end")
    attention_end.add_argument("--reason", default="attention_complete")

    visual = sub.add_parser("visual")
    visual.add_argument("--no-refresh", action="store_true")

    consultation = sub.add_parser("consult-context")
    consultation.add_argument("user_text", nargs="?", default="")
    consultation.add_argument("--recent-limit", type=int, default=6)
    consultation.add_argument("--no-visual", action="store_true")
    consultation.add_argument("--no-refresh-visual", action="store_true")

    sub.add_parser("consult-health")
    foreground = sub.add_parser("foreground")
    foreground.add_argument("--no-refresh", action="store_true")

    demo_begin = sub.add_parser("demo-begin")
    demo_begin.add_argument("episode_id")
    demo_begin.add_argument("session_id")
    demo_begin.add_argument("target_hwnd", type=int)
    demo_begin.add_argument("environment_ref")
    demo_begin.add_argument("window_binding_ref")
    demo_begin.add_argument("--scene-interval-ms", type=int, default=1000)
    demo_begin.add_argument("--correlation-ref", action="append", default=[])
    demo_begin.add_argument("--artifact-hash", action="append", default=[])
    sub.add_parser("demo-status")
    demo_end = sub.add_parser("demo-end")
    demo_end.add_argument("--operation-timeout-s", type=float, default=2.0)
    demo_abort = sub.add_parser("demo-abort")
    demo_abort.add_argument("--reason", default="explicit_abort")
    demo_abort.add_argument("--operation-timeout-s", type=float, default=2.0)

    learning_manual = sub.add_parser("learning-manual-begin")
    learning_manual.add_argument("session_id")
    learning_manual.add_argument("target_hwnd", type=int)
    learning_manual.add_argument("--target-process-id", type=int, default=0)
    learning_manual.add_argument("--target-process-executable", default="")
    learning_manual.add_argument("--window-binding-ref", default="")
    learning_manual.add_argument("--intent", default="")
    learning_manual.add_argument("--purpose", default="product_learning")
    learning_manual.add_argument("--policy-id", default="learning.manual.default")

    learning_ambient = sub.add_parser("learning-ambient-begin")
    learning_ambient.add_argument("session_id")
    learning_ambient.add_argument("--allow-app", action="append", required=True)
    learning_ambient.add_argument("--exclude-app", action="append", default=[])
    learning_ambient.add_argument("--exclude-scope-tag", action="append", default=[])
    learning_ambient.add_argument("--idle-threshold-ms", type=int, default=600000)
    learning_ambient.add_argument("--purpose", default="product_learning")
    learning_ambient.add_argument("--policy-id", default="learning.ambient.default")

    learning_status = sub.add_parser("learning-status")
    learning_status.add_argument("--no-refresh", action="store_true")
    learning_stop = sub.add_parser("learning-stop")
    learning_stop.add_argument("--reason", default="explicit_stop")
    sub.add_parser("learning-projection-status")
    sub.add_parser("learning-ambient-consolidation-status")

    sub.add_parser("grounding-review-status")
    grounding_pending = sub.add_parser("grounding-reviews")
    grounding_pending.add_argument("--limit", type=int, default=20)
    grounding_submit = sub.add_parser("grounding-review-submit")
    grounding_submit.add_argument("request_id")
    grounding_submit.add_argument("stable_recurrence_core_candidate_id")
    grounding_submit.add_argument("review_disposition", choices=("grounded", "reject", "defer"))
    grounding_submit.add_argument("--label", default="")
    grounding_submit.add_argument("--transition", default="")
    grounding_submit.add_argument("--before", default="")
    grounding_submit.add_argument("--after", default="")
    grounding_submit.add_argument("--notes", default="")
    grounding_receipt = sub.add_parser("grounding-review-receipt")
    grounding_receipt.add_argument("request_id")

    candidate_status = sub.add_parser("candidate-status")
    candidate_pending = sub.add_parser("candidate-pending")
    candidate_pending.add_argument("--source-set-hash", default="")
    ambient_realization = sub.add_parser("ambient-realization-candidates")
    ambient_realization.add_argument("--source-set-hash", default="")
    ambient_realization.add_argument("--resolution-id", default="")

    ambient_author = sub.add_parser("ambient-realization-author-draft")
    ambient_author.add_argument("source_capability_candidate_grounding_resolution_id")
    ambient_author.add_argument("target_path")
    ambient_author.add_argument("--source-set-hash", default="")
    ambient_author.add_argument("--project-name", default="")
    ambient_author.add_argument("--seed-blueprint-path", default="")
    ambient_author.add_argument("--primitive", required=True, choices=("keyboard_press", "mouse_button_click_exact_point"))
    ambient_author.add_argument("--key", default="")
    ambient_author.add_argument("--duration", type=float, default=0.0)
    ambient_author.add_argument("--button", default="left")
    ambient_author.add_argument("--x", type=int)
    ambient_author.add_argument("--y", type=int)
    ambient_author.add_argument("--coordinate-space", default="window_client", choices=("screen", "window_client"))
    ambient_author.add_argument("--human-reference", default="resident_local_control_cli.explicit_human_ambient_correction")
    ambient_author.add_argument("--human-notes", default="")

    realization_draft = sub.add_parser("demonstration-realization-author-draft")
    realization_draft.add_argument("source_capability_candidate_grounding_resolution_id")
    realization_draft.add_argument("target_path")
    realization_draft.add_argument("--source-set-hash", default="")
    realization_draft.add_argument("--project-name", default="")
    realization_draft.add_argument("--seed-blueprint-path", default="")

    sub.add_parser("demonstration-realization-review-status")
    sub.add_parser("demonstration-realization-reviews")
    realization_review = sub.add_parser("demonstration-realization-review-submit")
    realization_review.add_argument("review_id")
    realization_review.add_argument("decision", choices=("approve", "reject"))
    realization_review.add_argument("--human-notes", default="")

    realization_verify = sub.add_parser("demonstration-realization-verification-arm")
    realization_verify.add_argument("review_id")
    realization_verify.add_argument("--blueprint-root", default="")

    candidate_ground = sub.add_parser("candidate-ground")
    candidate_ground.add_argument("source_set_hash")
    candidate_ground.add_argument("source_capability_candidate_admission_assessment_id")
    candidate_ground.add_argument("source_capability_candidate_proposal_id")
    candidate_ground.add_argument("--authority-kind", default="explicit_human_authoring")
    candidate_ground.add_argument("--authority-reference", default="resident.user.explicit.grounding")
    candidate_ground.add_argument("--evidence-ref", action="append", default=[])
    candidate_ground.add_argument("--resolutions-json", required=True)

    candidate_review = sub.add_parser("candidate-review")
    candidate_review.add_argument("source_set_hash")
    candidate_review.add_argument("source_capability_candidate_grounding_resolution_id")
    candidate_review.add_argument("--authority-kind", default="explicit_human_review")
    candidate_review.add_argument("--authority-reference", default="resident.user.explicit.review")
    candidate_review.add_argument("--evidence-ref", action="append", default=[])
    candidate_review.add_argument("--reviews-json", required=True)

    candidate_arm = sub.add_parser("candidate-verification-arm")
    candidate_arm.add_argument("source_set_hash")
    candidate_arm.add_argument("source_capability_candidate_grounding_resolution_id")
    candidate_arm.add_argument("blueprint_path")
    candidate_arm.add_argument("--blueprint-root", default="")

    candidate_disarm = sub.add_parser("candidate-verification-disarm")
    candidate_disarm.add_argument("arm_id")

    sub.add_parser("admission-status")
    admission_pending = sub.add_parser("admission-pending")
    admission_pending.add_argument("--source-set-hash", default="")
    admission_submit = sub.add_parser("admission-submit")
    admission_submit.add_argument("source_set_hash")
    admission_submit.add_argument("source_hd10d_projection_hash")
    admission_submit.add_argument("source_capability_candidate_verified_evidence_binding_id")
    admission_submit.add_argument("decision", choices=("approve", "reject"))
    admission_submit.add_argument("--authority-kind", default="explicit_human_approval")
    admission_submit.add_argument("--authority-reference", default="resident.user.explicit.admission")
    admission_submit.add_argument("--evidence-ref", action="append", default=[])
    admission_submit.add_argument("--policy-id", default="")
    admission_submit.add_argument("--policy-revision-or-hash", default="")
    admission_submit.add_argument("--note", default="")

    consult = sub.add_parser("consult")
    consult.add_argument("user_text")
    consult.add_argument("--locale", default="zh-CN")
    consult.add_argument("--provider-id", default="")
    consult.add_argument("--model-id", default="")
    consult.add_argument("--timeout-ms", type=int, default=90000)
    consult.add_argument("--recent-limit", type=int, default=6)
    consult.add_argument("--history-json", default="[]")

    observe = sub.add_parser("configure-observation")
    observe.add_argument("mode")
    observe.add_argument("--source-blueprint-path", default="")
    observe.add_argument("--interval-ms", type=int, default=None)

    shutdown = sub.add_parser("shutdown")
    shutdown.add_argument("--reason", default="resident_local_control_cli")
    shutdown.add_argument("--wait", action="store_true")
    shutdown.add_argument("--wait-timeout-s", type=float, default=10.0)
    shutdown.add_argument("--fallback-lifecycle-request", action="store_true", help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    state_dir = Path(args.state_dir).expanduser().resolve(strict=False) if args.state_dir else default_resident_state_dir()
    client = ResidentLocalControlClient(state_dir, timeout_s=args.timeout_s)

    try:
        if args.command == "capabilities":
            response = client.request(CONTROL_CAPABILITIES)
        elif args.command == "task-continuity":
            response = client.request(CONTROL_TASK_CONTINUITY, {key: getattr(args, key)
                for key in ("task_id", "project_path", "goal_ref", "goal_revision")})
        elif args.command == "provider-status":
            response = client.request(CONTROL_GOAL_PROVIDER_STATUS)
        elif args.command == "health-summary":
            response = client.request(CONTROL_HEALTH_SUMMARY)
        elif args.command == "temporal-wake":
            if args.wake_command == "status":
                response = client.request(CONTROL_TEMPORAL_WAKE_STATUS,
                    {"after_cursor": args.after_cursor, "limit": args.limit})
            elif args.wake_command == "schedule":
                from automation_studio.learned_behavior_library import read_bounded_metadata_file
                intent = read_bounded_metadata_file(Path(args.intent_file))
                if not isinstance(intent, Mapping):
                    raise ValueError("temporal wake intent must be an object")
                response = client.request(CONTROL_TEMPORAL_WAKE_SCHEDULE, dict(intent))
            elif args.wake_command == "cancel":
                response = client.request(CONTROL_TEMPORAL_WAKE_CANCEL, {"wake_id": args.wake_id})
            else:
                response = client.request(CONTROL_TEMPORAL_WAKE_REASSESS)
        elif args.command == "propose-authored-skill":
            from automation_studio.learned_behavior_library import read_bounded_metadata_file
            proposal = read_bounded_metadata_file(Path(args.proposal_file))
            if not isinstance(proposal, Mapping):
                raise ValueError("authored skill proposal must be a JSON object")
            response = client.request(CONTROL_AUTHORED_SKILL_PROPOSE, dict(proposal))
        elif args.command == "authored-skill-candidate":
            response = client.request(CONTROL_AUTHORED_SKILL_CANDIDATE, {"candidate_id": args.candidate_id})
        elif args.command == "review-authored-skill":
            response = client.request(CONTROL_AUTHORED_SKILL_APPROVE, {"candidate_id": args.candidate_id,
                "expected_candidate_hash": args.expected_hash, "review_ref": args.review_ref,
                "human_review_confirmed": args.confirm_human_review})
        elif args.command == "authoring-search":
            response = client.request(CONTROL_AUTHORING_SEARCH, {"search": args.search,
                "spec_ids": args.spec, "execution_context": args.context, "limit": args.limit})
        elif args.command == "preflight-blueprint":
            response = client.request(CONTROL_BLUEPRINT_PREFLIGHT,
                {"project_path": args.project_path, "execution_mode": args.execution_mode})
        elif args.command == "window-target":
            operations = {"candidates": CONTROL_WINDOW_TARGET_CANDIDATES,
                "snapshot": CONTROL_WINDOW_TARGET_SNAPSHOT, "profiles": CONTROL_WINDOW_TARGET_PROFILES,
                "bind-selected": CONTROL_WINDOW_TARGET_BIND_SELECTED, "bind-profile": CONTROL_WINDOW_TARGET_BIND_PROFILE,
                "reresolve": CONTROL_WINDOW_TARGET_RERESOLVE, "unbind": CONTROL_WINDOW_TARGET_UNBIND,
                "lease": CONTROL_WINDOW_TARGET_RESOLVE_LEASE}
            payload = {}
            if args.action == "bind-selected":
                if args.hwnd is None or args.hwnd <= 0:
                    raise ValueError("window-target bind-selected requires --hwnd > 0")
                payload = {"hwnd": args.hwnd, "profile_id": args.profile_id}
            elif args.action == "bind-profile":
                if not args.profile_id:
                    raise ValueError("window-target bind-profile requires --profile-id")
                payload = {"profile_id": args.profile_id}
            elif args.action == "lease":
                payload = {"role": args.role}
            response = client.request(operations[args.action], payload)
        elif args.command == "health":
            response = client.request(CONTROL_HEALTH)
        elif args.command == "safety-status":
            response = client.request(CONTROL_SAFETY_STATUS)
        elif args.command == "recover-safety":
            response = client.request(
                CONTROL_RECOVER_SAFETY_QUARANTINE,
                {
                    "operator_confirmed": bool(args.confirm_operator_recovery),
                    "expected_blocked_run_id": str(args.blocked_run_id or ""),
                    "expected_host_epoch": str(args.host_epoch or ""),
                    "operator_note": str(args.note or ""),
                },
            )
        elif args.command == "background-work":
            response = client.request(CONTROL_BACKGROUND_WORK_DIAGNOSTICS)
        elif args.command == "state":
            response = client.request(CONTROL_STATE_PROJECTION)
        elif args.command == "teaching-conversation-status":
            response = client.request(CONTROL_TEACHING_CONVERSATION_STATUS)
        elif args.command == "brain-invoke-admission":
            response = client.request(
                CONTROL_DEVICE_HEALTH_ADMISSION,
                {"workload": "brain_invoke", "device": str(args.device or "")},
            )
        elif args.command == "submit-blueprint":
            response = client.request(
                CONTROL_SUBMIT_SAVED_BLUEPRINT,
                {
                    "project_path": args.project_path,
                    "request_id": args.request_id,
                    "run": _json_mapping(args.run_json),
                },
            )
        elif args.command == "submit-goal":
            response = client.request(
                CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL,
                {
                    "seed_blueprint_path": args.seed_blueprint_path,
                    "target_blueprint_path": args.target_blueprint_path,
                    "raw_goal_text": args.raw_goal_text,
                    "locale": args.locale,
                    "request_id": args.request_id,
                    "run": _json_mapping(args.run_json),
                    "authoring_mode": args.authoring_mode,
                    "learned_behavior_paths": args.learned_behavior_path,
                    "capability_blueprint_paths": args.capability_blueprint_path,
                    "project_name": args.project_name,
                    "provider_id": args.provider_id,
                    "model_id": args.model_id,
                    "provider_timeout_ms": args.provider_timeout_ms,
                    "max_stages": args.max_stages,
                    "max_connections": args.max_connections,
                    "max_revisions": args.max_revisions,
                    "enable_advisor_escalation": bool(args.enable_advisor_escalation),
                    "disable_resident_advisor_policy": bool(args.disable_resident_advisor_policy),
                    "advisor_provider_id": args.advisor_provider_id,
                    "advisor_model_id": args.advisor_model_id,
                    "advisor_timeout_ms": args.advisor_timeout_ms,
                    "max_consultations": args.max_consultations,
                },
            )
        elif args.command == "request":
            response = client.request(CONTROL_REQUEST_SNAPSHOT, {"request_id": args.request_id})
        elif args.command == "recent":
            response = client.request(CONTROL_RECENT_REQUESTS, {"limit": args.limit})
        elif args.command == "clarifications":
            response = client.request(CONTROL_PENDING_CLARIFICATIONS, {"limit": args.limit})
        elif args.command == "escalations":
            response = client.request(CONTROL_PENDING_RESOLUTION_ESCALATIONS, {"limit": args.limit})
        elif args.command == "reply-clarification":
            response = client.request(
                CONTROL_REPLY_CLARIFICATION,
    CONTROL_PENDING_RESOLUTION_ESCALATIONS,
                {
                    "clarification_id": args.clarification_id,
                    "reply_text": args.reply_text,
                    "request_id": args.request_id,
                },
            )
        elif args.command == "run":
            response = client.request(CONTROL_RUN_SNAPSHOT, {"run_id": args.run_id})
        elif args.command in {"pause", "resume", "stop", "cancel"}:
            response = client.request(
                CONTROL_RUN_COMMAND,
                {"run_id": args.run_id, "command": args.command, "reason": args.reason},
            )
        elif args.command == "environment":
            response = client.request(CONTROL_ENVIRONMENT_SNAPSHOT)
        elif args.command == "observe-once":
            response = client.request(CONTROL_OBSERVE_ONCE)
        elif args.command == "context":
            response = client.request(
                CONTROL_CONTEXT_CURRENT,
                {"refresh_observation": bool(args.refresh_observation)},
            )
        elif args.command == "context-recent":
            response = client.request(
                CONTROL_CONTEXT_RECENT,
                {"limit": int(args.limit), "since_ms": int(args.since_ms)},
            )
        elif args.command == "attention":
            response = client.request(
                CONTROL_ATTENTION_BEGIN,
                {
                    "reason": str(args.reason),
                    "focus": str(args.focus),
                    "duration_ms": int(args.duration_ms),
                },
            )
        elif args.command == "attention-end":
            response = client.request(
                CONTROL_ATTENTION_END,
                {"reason": str(args.reason)},
            )
        elif args.command == "visual":
            response = client.request(
                CONTROL_VISUAL_CURRENT,
                {"refresh_observation": not bool(args.no_refresh)},
            )
        elif args.command == "consult-context":
            response = client.request(
                CONTROL_CONSULTATION_CONTEXT,
                {
                    "user_text": str(args.user_text),
                    "recent_limit": int(args.recent_limit),
                    "include_visual": not bool(args.no_visual),
                    "refresh_visual": not bool(args.no_refresh_visual),
                },
            )
        elif args.command == "consult-health":
            response = client.request(CONTROL_CONSULTATION_HEALTH)
        elif args.command == "foreground":
            response = client.request(CONTROL_FOREGROUND_CONTEXT, {"refresh": not bool(args.no_refresh)})
        elif args.command == "demo-begin":
            response = client.request(
                CONTROL_HUMAN_DEMONSTRATION_BEGIN,
                {
                    "episode_id": str(args.episode_id),
                    "session_id": str(args.session_id),
                    "target_hwnd": int(args.target_hwnd),
                    "environment_ref": str(args.environment_ref),
                    "window_binding_ref": str(args.window_binding_ref),
                    "scene_sample_interval_ms": int(args.scene_interval_ms),
                    "correlation_refs": list(args.correlation_ref),
                    "artifact_hashes": list(args.artifact_hash),
                },
            )
        elif args.command == "demo-status":
            response = client.request(CONTROL_HUMAN_DEMONSTRATION_STATUS)
        elif args.command == "demo-end":
            response = client.request(CONTROL_HUMAN_DEMONSTRATION_END, {"timeout_s": float(args.operation_timeout_s)})
        elif args.command == "demo-abort":
            response = client.request(
                CONTROL_HUMAN_DEMONSTRATION_ABORT,
                {"reason": str(args.reason), "timeout_s": float(args.operation_timeout_s)},
            )
        elif args.command == "learning-manual-begin":
            response = client.request(
                CONTROL_LEARNING_MANUAL_BEGIN,
                {
                    "session_id": str(args.session_id),
                    "target_hwnd": int(args.target_hwnd),
                    "target_process_id": int(args.target_process_id),
                    "target_process_executable": str(args.target_process_executable),
                    "window_binding_ref": str(args.window_binding_ref),
                    "demonstration_intent": str(args.intent),
                    "purpose": str(args.purpose),
                    "policy_id": str(args.policy_id),
                },
            )
        elif args.command == "learning-ambient-begin":
            response = client.request(
                CONTROL_LEARNING_AMBIENT_BEGIN,
                {
                    "session_id": str(args.session_id),
                    "allowed_process_executables": list(args.allow_app),
                    "excluded_process_executables": list(args.exclude_app),
                    "excluded_scope_tags": list(args.exclude_scope_tag),
                    "idle_threshold_ms": int(args.idle_threshold_ms),
                    "purpose": str(args.purpose),
                    "policy_id": str(args.policy_id),
                },
            )
        elif args.command == "learning-status":
            response = client.request(
                CONTROL_LEARNING_STATUS, {"refresh": not bool(args.no_refresh)}
            )
        elif args.command == "learning-stop":
            response = client.request(CONTROL_LEARNING_STOP, {"reason": str(args.reason)})
        elif args.command == "learning-projection-status":
            response = client.request(CONTROL_LEARNING_PROJECTION_STATUS)
        elif args.command == "learning-ambient-consolidation-status":
            response = client.request(CONTROL_LEARNING_AMBIENT_CONSOLIDATION_STATUS)
        elif args.command == "grounding-review-status":
            response = client.request(CONTROL_GROUNDING_REVIEW_STATUS)
        elif args.command == "grounding-reviews":
            response = client.request(CONTROL_GROUNDING_REVIEW_PENDING, {"limit": int(args.limit)})
        elif args.command == "grounding-review-submit":
            response = client.request(
                CONTROL_GROUNDING_REVIEW_SUBMIT,
                {
                    "request_id": str(args.request_id),
                    "stable_recurrence_core_candidate_id": str(args.stable_recurrence_core_candidate_id),
                    "review_disposition": str(args.review_disposition),
                    "human_semantic_label": str(args.label),
                    "human_transition_description": str(args.transition),
                    "human_before_state_description": str(args.before),
                    "human_after_state_description": str(args.after),
                    "human_notes": str(args.notes),
                },
            )
        elif args.command == "grounding-review-receipt":
            response = client.request(CONTROL_GROUNDING_REVIEW_RECEIPT, {"request_id": str(args.request_id)})
        elif args.command == "candidate-status":
            response = client.request(CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS)
        elif args.command == "candidate-pending":
            payload = {}
            if str(args.source_set_hash).strip():
                payload["source_set_hash"] = str(args.source_set_hash).strip()
            response = client.request(CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING, payload)
        elif args.command == "ambient-realization-candidates":
            payload = {}
            if str(args.source_set_hash).strip():
                payload["source_set_hash"] = str(args.source_set_hash).strip()
            if str(args.resolution_id).strip():
                payload["resolution_id"] = str(args.resolution_id).strip()
            response = client.request(CONTROL_AMBIENT_REALIZATION_CANDIDATES, payload)
        elif args.command == "ambient-realization-author-draft":
            if str(args.primitive) == "keyboard_press":
                primitive_params = {"key": str(args.key or ""), "duration": float(args.duration)}
            else:
                if args.x is None or args.y is None:
                    parser.error("ambient-realization-author-draft mouse primitive requires --x and --y")
                primitive_params = {
                    "button": str(args.button or "left"),
                    "x": int(args.x),
                    "y": int(args.y),
                    "coordinate_space": str(args.coordinate_space),
                }
            payload = {
                "source_capability_candidate_grounding_resolution_id": str(
                    args.source_capability_candidate_grounding_resolution_id
                ),
                "target_path": str(args.target_path),
                "source_set_hash": str(args.source_set_hash or ""),
                "project_name": str(args.project_name or ""),
                "human_primitive_correction": {
                    "primitive_family": str(args.primitive),
                    "params": primitive_params,
                    "human_reference": str(args.human_reference or ""),
                    "human_notes": str(args.human_notes or ""),
                },
            }
            if str(args.seed_blueprint_path or "").strip():
                payload["seed_blueprint_path"] = str(args.seed_blueprint_path).strip()
            response = client.request(CONTROL_AMBIENT_REALIZATION_AUTHOR_DRAFT, payload)
        elif args.command == "demonstration-realization-author-draft":
            payload = {
                "source_capability_candidate_grounding_resolution_id": str(
                    args.source_capability_candidate_grounding_resolution_id
                ),
                "target_path": str(args.target_path),
                "source_set_hash": str(args.source_set_hash or ""),
                "project_name": str(args.project_name or ""),
            }
            if str(args.seed_blueprint_path or "").strip():
                payload["seed_blueprint_path"] = str(args.seed_blueprint_path).strip()
            response = client.request(CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT, payload)
        elif args.command == "demonstration-realization-review-status":
            response = client.request(CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS)
        elif args.command == "demonstration-realization-reviews":
            response = client.request(CONTROL_DEMONSTRATION_REALIZATION_REVIEW_PENDING)
        elif args.command == "demonstration-realization-review-submit":
            response = client.request(
                CONTROL_DEMONSTRATION_REALIZATION_REVIEW_SUBMIT,
                {
                    "review_id": str(args.review_id),
                    "decision": str(args.decision),
                    "human_notes": str(args.human_notes or ""),
                },
            )
        elif args.command == "demonstration-realization-verification-arm":
            payload = {"review_id": str(args.review_id)}
            if str(args.blueprint_root or "").strip():
                payload["blueprint_root"] = str(args.blueprint_root).strip()
            response = client.request(
                CONTROL_DEMONSTRATION_REALIZATION_VERIFICATION_ARM, payload
            )
        elif args.command == "candidate-ground":
            response = client.request(
                CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT,
                {
                    "source_set_hash": args.source_set_hash,
                    "source_capability_candidate_admission_assessment_id": args.source_capability_candidate_admission_assessment_id,
                    "source_capability_candidate_proposal_id": args.source_capability_candidate_proposal_id,
                    "authority_kind": args.authority_kind,
                    "authority_reference": args.authority_reference,
                    "evidence_refs": list(args.evidence_ref),
                    "resolutions": _json_mapping(args.resolutions_json),
                },
            )
        elif args.command == "candidate-review":
            response = client.request(
                CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT,
                {
                    "source_set_hash": args.source_set_hash,
                    "source_capability_candidate_grounding_resolution_id": args.source_capability_candidate_grounding_resolution_id,
                    "authority_kind": args.authority_kind,
                    "authority_reference": args.authority_reference,
                    "evidence_refs": list(args.evidence_ref),
                    "reviews": _json_mapping(args.reviews_json),
                },
            )
        elif args.command == "candidate-verification-arm":
            payload = {
                "source_set_hash": args.source_set_hash,
                "source_capability_candidate_grounding_resolution_id": args.source_capability_candidate_grounding_resolution_id,
                "blueprint_path": args.blueprint_path,
            }
            if str(args.blueprint_root).strip():
                payload["blueprint_root"] = str(args.blueprint_root).strip()
            response = client.request(CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM, payload)
        elif args.command == "candidate-verification-disarm":
            response = client.request(
                CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_DISARM,
                {"arm_id": args.arm_id},
            )
        elif args.command == "admission-status":
            response = client.request(CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS)
        elif args.command == "admission-pending":
            payload = {}
            if str(args.source_set_hash).strip():
                payload["source_set_hash"] = str(args.source_set_hash).strip()
            response = client.request(CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION, payload)
        elif args.command == "admission-submit":
            response = client.request(
                CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT,
                {
                    "source_set_hash": args.source_set_hash,
                    "source_hd10d_projection_hash": args.source_hd10d_projection_hash,
                    "source_capability_candidate_verified_evidence_binding_id": args.source_capability_candidate_verified_evidence_binding_id,
                    "decision": args.decision,
                    "authority_kind": args.authority_kind,
                    "authority_reference": args.authority_reference,
                    "evidence_refs": list(args.evidence_ref),
                    "policy_id": args.policy_id,
                    "policy_revision_or_hash": args.policy_revision_or_hash,
                    "note": args.note,
                },
            )
        elif args.command == "consult":
            consult_client = ResidentLocalControlClient(
                state_dir,
                timeout_s=max(float(args.timeout_ms) / 1000.0 + 5.0, float(args.timeout_s)),
            )
            response = consult_client.request(
                CONTROL_CONSULT,
                {
                    "user_text": str(args.user_text),
                    "locale": str(args.locale),
                    "provider_id": str(args.provider_id),
                    "model_id": str(args.model_id),
                    "timeout_ms": int(args.timeout_ms),
                    "recent_limit": int(args.recent_limit),
                    "conversation_history": _history_list(args.history_json),
                },
            )
        elif args.command == "configure-observation":
            response = client.request(
                CONTROL_CONFIGURE_OBSERVATION,
                {
                    "mode": args.mode,
                    "source_blueprint_path": args.source_blueprint_path,
                    "low_frequency_interval_ms": args.interval_ms,
                },
            )
        elif args.command == "shutdown":
            response = client.request(CONTROL_SHUTDOWN, {"reason": args.reason})
            rc = _print_response(response)
            if rc != 0 or not args.wait:
                return rc
            stopped = wait_for_resident_stopped(
                state_dir,
                timeout_s=args.wait_timeout_s,
                poll_interval_s=0.05,
            )
            if stopped.get("process_state") != PROCESS_STOPPED:
                print("[FAIL] Resident did not reach STOPPED", file=sys.stderr)
                return 3
            print(f"[OK] Resident orderly shutdown confirmed: pid={int(stopped.get('process_id', 0) or 0)}")
            return 0
        else:
            raise RuntimeError(f"unsupported command: {args.command}")
    except Exception as exc:
        if (
            args.command == "shutdown"
            and bool(getattr(args, "fallback_lifecycle_request", False))
            and isinstance(exc, RuntimeError)
            and str(exc).startswith(f"{CONTROL_ENDPOINT_UNAVAILABLE}:")
        ):
            print(
                f"[WARN] Resident local control endpoint unavailable; falling back to the existing lifecycle shutdown request: {exc}",
                file=sys.stderr,
            )
            try:
                path = request_resident_shutdown(state_dir)
                print(f"[INFO] Resident lifecycle shutdown requested: {path}")
                if not args.wait:
                    return 0
                stopped = wait_for_resident_stopped(
                    state_dir,
                    timeout_s=args.wait_timeout_s,
                    poll_interval_s=0.05,
                )
                if stopped.get("process_state") != PROCESS_STOPPED:
                    print("[FAIL] Resident did not reach STOPPED", file=sys.stderr)
                    return 3
                print(
                    f"[OK] Resident orderly shutdown confirmed through lifecycle fallback: "
                    f"pid={int(stopped.get('process_id', 0) or 0)}"
                )
                return 0
            except Exception as fallback_exc:
                print(
                    f"[FAIL] Resident lifecycle shutdown fallback failed: "
                    f"{type(fallback_exc).__name__}: {fallback_exc}",
                    file=sys.stderr,
                )
                return 3
        print(f"[FAIL] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    return _print_response(response)


if __name__ == "__main__":
    raise SystemExit(main())
