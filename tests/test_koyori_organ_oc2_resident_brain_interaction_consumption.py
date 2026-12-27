from __future__ import annotations

import ast
import json
from pathlib import Path
import time

from automation_studio.brain_context_projection import (
    create_brain_context_source_fact,
    project_brain_context,
)
from automation_studio.brain_embodiment_contract import validate_brain_provider_candidate
from automation_studio.brain_episodic_self_model import (
    BrainMemoryReviewOwner,
    BrainTaskEpisodeStore,
)
from automation_studio.brain_intent_admission_routing import (
    BrainIntentAdmissionRouter,
    BrainIntentAdmissionScope,
)
from automation_studio.brain_task_session import BrainTaskKernel, BrainTaskPolicy
from automation_studio.resident_brain_interaction import ResidentBrainInteractionService
from automation_studio.resident_brain_lifecycle import (
    LIFECYCLE_COMPLETED,
    LIFECYCLE_PAUSED,
    ResidentBrainLifecycleConfig,
    ResidentBrainLifecycleService,
)
from automation_studio.resident_local_control import (
    CONTROL_RESIDENT_BRAIN_INTERACTION_SNAPSHOT,
    CONTROL_RESIDENT_BRAIN_USER_REPLY,
    RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
    ResidentLocalControlClient,
    ResidentLocalControlServer,
)
from automation_studio.self_knowledge import SelfKnowledgeStore


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tools" / "be2_brain_provider_worker_fixture.py"


def _admitted_work(
    kernel: BrainTaskKernel,
    *,
    intent_kind: str,
    suffix: str,
    arguments: dict | None = None,
    policy: BrainTaskPolicy | None = None,
):
    session = kernel.create_session(
        goal_ref=f"goal.oc2.{suffix}",
        goal_summary=f"OC2 bounded interaction {suffix}",
        session_id=f"brain.task.oc2.{suffix}",
        policy=policy,
        now_ms=1_000,
    )
    evidence_ref = f"evidence.oc2.{suffix}"
    fact = create_brain_context_source_fact(
        kind="FRESH_EVIDENCE",
        ref=evidence_ref,
        source_schema="oc2_interaction_fixture_v0_1",
        payload={"suffix": suffix, "observed": True},
        summary=f"Fresh evidence for OC2 {suffix}.",
        observed_at_ms=1_000,
        expires_at_ms=60_000,
        freshness="FRESH",
        priority=95,
        provenance_refs=(f"receipt.oc2.{suffix}",),
        relevance_terms=("oc2", suffix),
    )
    projection = project_brain_context(
        goal_ref=session.goal_ref,
        goal_summary=session.goal_summary,
        source_facts=(fact,),
        now_ms=1_000,
        projection_id=f"brain.context.oc2.{suffix}",
    )
    request = kernel.begin_turn(session.session_id, projection, now_ms=1_000)
    response = validate_brain_provider_candidate(
        request,
        {
            "schema": "brain_provider_candidate_v0_1",
            "request_id": request.request_id,
            "session_id": request.session_id,
            "turn_id": request.turn_id,
            "goal_ref": request.goal_ref,
            "context_digest": request.context_digest,
            "disposition": "CANDIDATE",
            "summary": f"OC2 {intent_kind} candidate",
            "intent": {
                "schema": "brain_intent_candidate_v0_1",
                "intent_kind": intent_kind,
                "summary": f"OC2 {intent_kind} work",
                "subject_ref": evidence_ref,
                "candidate_ref": f"candidate.oc2.{suffix}",
                "evidence_refs": [evidence_ref],
                "constraint_refs": [],
                "confidence": 0.9,
                "arguments": dict(arguments or {}),
            },
            "error_code": "",
        },
        provider_id="brain.provider.oc2",
        model_id="model.oc2",
        received_at_ms=1_001,
    )
    route = BrainIntentAdmissionRouter().admit(
        request,
        response,
        current_scope=BrainIntentAdmissionScope.from_request(request),
        now_ms=1_001,
    )
    assert route.admitted is True and route.ticket is not None
    kernel.accept_route_ticket(
        session.session_id,
        request,
        route.ticket,
        now_ms=1_002,
    )
    work = next(
        item
        for item in session.outstanding_work.values()
        if item.route_ticket_id == route.ticket.route_ticket_id
    )
    return session, work


def test_oc2_respond_consumes_existing_be4_work_and_projects_same_session_publication() -> None:
    kernel = BrainTaskKernel()
    session, work = _admitted_work(
        kernel,
        intent_kind="RESPOND",
        suffix="respond",
        arguments={"text": "我已经能正式开口了。"},
    )
    service = ResidentBrainInteractionService(kernel, now_ms=lambda: 2_000)

    result = service.consume_response(
        session_id=session.session_id,
        work_ref=work.work_ref,
        now_ms=2_000,
    )

    assert result["ok"] is True
    assert result["event"]["event_kind"] == "RESPOND"
    assert result["event"]["text"] == "我已经能正式开口了。"
    assert kernel.session(session.session_id).outstanding_work[work.work_ref].status == "RESOLVED"
    facts = service.source_facts(session.session_id)
    assert len(facts) == 1
    assert facts[0].kind == "COGNITIVE_STATE"
    assert facts[0].source_schema == "resident_brain_response_publication_v0_1"
    assert facts[0].payload["response_published_to_product_interaction"] is True
    assert service.snapshot()["memory_write_authority"] is False
    assert service.snapshot()["execution_authority"] is False


def test_oc2_final_turn_response_drains_after_be4_exhaustion_without_reopening_session() -> None:
    kernel = BrainTaskKernel()
    session, work = _admitted_work(
        kernel,
        intent_kind="RESPOND",
        suffix="final-budget-response",
        arguments={"text": "这是最后一个合法 Brain turn 的回复。"},
        policy=BrainTaskPolicy(max_turns=1),
    )
    assert session.status == "EXHAUSTED"

    service = ResidentBrainInteractionService(kernel, now_ms=lambda: 2_000)
    result = service.consume_response(
        session_id=session.session_id,
        work_ref=work.work_ref,
        now_ms=2_000,
    )

    assert result["ok"] is True
    assert result["event"]["text"] == "这是最后一个合法 Brain turn 的回复。"
    assert kernel.session(session.session_id).status == "EXHAUSTED"
    assert kernel.session(session.session_id).outstanding_work[work.work_ref].status == "RESOLVED"
    assert service.source_facts(session.session_id)[0].source_schema == "resident_brain_response_publication_v0_1"


def test_oc2_ask_user_waits_for_exact_reply_and_returns_reply_as_process_local_user_context() -> None:
    kernel = BrainTaskKernel()
    session, work = _admitted_work(
        kernel,
        intent_kind="ASK_USER",
        suffix="ask",
        arguments={"question": "你希望我接下来先做哪一步？"},
    )
    service = ResidentBrainInteractionService(kernel, now_ms=lambda: 2_000)

    presented = service.consume_user_query(
        session_id=session.session_id,
        work_ref=work.work_ref,
        now_ms=2_000,
    )
    event = presented["event"]
    assert event["pending_user_reply"] is True
    assert kernel.session(session.session_id).outstanding_work[work.work_ref].status == "PENDING"

    reply = service.submit_user_reply(
        session_id=session.session_id,
        work_ref=work.work_ref,
        event_id=event["event_id"],
        reply_text="先把审核入口接好。",
        now_ms=2_100,
    )
    assert reply["ok"] is True
    assert reply["reply_text_persisted"] is False
    assert reply["memory_written"] is False
    assert kernel.session(session.session_id).outstanding_work[work.work_ref].status == "RESOLVED"
    facts = service.source_facts(session.session_id)
    assert len(facts) == 1
    assert facts[0].kind == "USER_CONTEXT"
    assert facts[0].payload["reply_text"] == "先把审核入口接好。"
    assert service.snapshot()["pending_user_query"] == {}


def test_oc2_propose_memory_reuses_existing_ec4_candidate_owner_and_writes_nothing(tmp_path: Path) -> None:
    kernel = BrainTaskKernel()
    session, work = _admitted_work(
        kernel,
        intent_kind="PROPOSE_MEMORY",
        suffix="memory",
    )
    episode_store = BrainTaskEpisodeStore(tmp_path / "episodes.json")
    self_store = SelfKnowledgeStore(tmp_path / "identity")
    review_owner = BrainMemoryReviewOwner(kernel, episode_store, self_store)
    service = ResidentBrainInteractionService(
        kernel,
        memory_review_owner=review_owner,
        now_ms=lambda: 2_000,
    )

    result = service.consume_memory_proposal(
        session_id=session.session_id,
        work_ref=work.work_ref,
        now_ms=2_000,
    )

    candidate = result["event"]["memory_review_candidate"]
    assert candidate["candidate_only"] is True
    assert candidate["durable_truth_admitted"] is False
    assert result["explicit_memory_review_required"] is True
    assert result["memory_written"] is False
    assert kernel.session(session.session_id).outstanding_work[work.work_ref].status == "PENDING"
    assert episode_store.load()["revision"] == 0
    assert self_store.snapshot().repository_revision == 0


class _ContextService:
    def __init__(self) -> None:
        self.count = 0

    def current(self, *, refresh_observation: bool = False):
        assert refresh_observation is False
        self.count += 1
        now = int(time.time() * 1000)
        return {
            "schema": "resident_context_ring_v0_1",
            "sample": {
                "schema": "resident_context_sample_v0_1",
                "sample_id": f"resident.context.oc2.{self.count}",
                "sampled_at_ms": now,
                "projection": {
                    "schema": "resident_state_projection_v0_1",
                    "state": "IDLE",
                    "observation_mode": "ON_DEMAND",
                    "observation_count": self.count,
                    "revision_signature": f"oc2-{self.count}",
                },
                "observation": {},
            },
        }


class _VisualContextService:
    def materialize_cognition_evidence(self):
        now = time.monotonic()
        return {
            "ok": True,
            "reason": "COGNITION_EVIDENCE_READY",
            "scene_state": {
                "schema": "scene_state_v0_1",
                "fresh": True,
                "frame_id": "frame.oc2",
                "observed_at_ms": int(now * 1000),
                "coordinate_space": "virtual_desktop",
                "perception": {
                    "frame_manifest": {
                        "captured_at_monotonic": now,
                        "frame_id": "frame.oc2",
                    }
                },
            },
            "artifacts": [],
            "execution_authority": False,
            "input_authority": False,
        }


def _registry(tmp_path: Path, mode: str) -> Path:
    path = tmp_path / f"{mode}.json"
    path.write_text(
        json.dumps(
            {
                "schema": "brain_provider_registry_v0_1",
                "providers": [
                    {
                        "provider_id": "fixture.oc2",
                        "model_id": "fixture.oc2",
                        "worker_argv": ["{python}", str(FIXTURE)],
                        "settings": {
                            "mode": mode,
                            "summary_prefix": "OC2",
                        },
                        "network_scope": "NONE",
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return path


def _lifecycle(tmp_path: Path, mode: str) -> ResidentBrainLifecycleService:
    return ResidentBrainLifecycleService(
        config=ResidentBrainLifecycleConfig(
            enabled=True,
            provider_registry_path=str(_registry(tmp_path, mode)),
            provider_id="fixture.oc2",
            model_id="fixture.oc2",
            provider_timeout_ms=8_000,
            max_turns=3,
            max_elapsed_ms=30_000,
            turn_ttl_ms=15_000,
            observation_deadline_ms=5_000,
        ),
        project_root=ROOT,
        context_service=_ContextService(),
        visual_context_service=_VisualContextService(),
    )


def test_oc2_resident_lifecycle_consumes_respond_then_continues_same_be4_session(tmp_path: Path) -> None:
    service = _lifecycle(tmp_path, "resident_lifecycle_respond_then_complete")
    service.start()
    assert service.wait(timeout_s=8.0) is True

    health = service.health()
    interactions = service.interaction_snapshot()
    assert health["state"] == LIFECYCLE_COMPLETED
    assert health["last_error"] == ""
    assert health["last_route_intent"] == "COMPLETE"
    assert health["respond_route_consumable"] is True
    assert interactions["event_count"] == 1
    assert interactions["events"][0]["event_kind"] == "RESPOND"
    assert interactions["events"][0]["text"] == "我已经可以从 Resident Brain 正式开口啦。"
    assert health["same_be4_session_across_turns"] is True
    assert health["runtime_plan_authority"] is False
    assert health["runner_authority"] is False
    assert health["input_authority"] is False
    service.close(timeout_s=1.0)


def test_oc2_resident_lifecycle_ask_user_pauses_then_exact_reply_resumes_same_session(tmp_path: Path) -> None:
    service = _lifecycle(tmp_path, "resident_lifecycle_ask_user_then_complete")
    service.start()
    assert service.wait(timeout_s=8.0) is True

    health = service.health()
    snapshot = service.interaction_snapshot()
    assert health["state"] == LIFECYCLE_PAUSED
    pending = snapshot["pending_user_query"]
    assert pending["event_kind"] == "ASK_USER"
    session_id = health["session_id"]

    receipt = service.submit_user_reply(
        session_id=session_id,
        work_ref=pending["work_ref"],
        event_id=pending["event_id"],
        reply_text="先完成这条正式接线。",
    )
    assert receipt["lifecycle_resumed"] is True
    assert receipt["same_be4_session"] is True
    assert receipt["new_brain_runtime_created"] is False
    assert service.wait(timeout_s=8.0) is True

    after = service.health()
    assert after["state"] == LIFECYCLE_COMPLETED
    assert after["session_id"] == session_id
    assert after["same_be4_session_across_turns"] is True
    assert service.interaction_snapshot()["pending_user_query"] == {}
    service.close(timeout_s=1.0)


class _Health:
    def to_dict(self):
        return {"state": "IDLE"}


class _Host:
    def health(self):
        return _Health()


class _Inbox:
    def health(self):
        return _Health()


def test_oc2_typed_local_control_keeps_snapshot_readonly_and_user_reply_mutating(tmp_path: Path) -> None:
    calls: list[tuple[str, dict]] = []

    def snapshot_provider(*, after_sequence: int = 0):
        calls.append(("snapshot", {"after_sequence": after_sequence}))
        return {"available": True, "latest_sequence": 7, "events": []}

    def reply_provider(**kwargs):
        calls.append(("reply", dict(kwargs)))
        return {"ok": True, "lifecycle_resumed": True}

    server = ResidentLocalControlServer(
        _Host(),
        _Inbox(),
        state_dir=tmp_path / "resident",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        resident_brain_interaction_snapshot_provider=snapshot_provider,
        resident_brain_user_reply_provider=reply_provider,
    )
    server.start()
    try:
        client = ResidentLocalControlClient(tmp_path / "resident", timeout_s=2.0)
        snap = client.request(
            CONTROL_RESIDENT_BRAIN_INTERACTION_SNAPSHOT,
            {"after_sequence": 5},
        )
        assert snap["ok"] is True
        assert snap["result"]["latest_sequence"] == 7

        reply = client.request(
            CONTROL_RESIDENT_BRAIN_USER_REPLY,
            {
                "session_id": "brain.task.oc2",
                "work_ref": "brain.work.oc2",
                "event_id": "resident.brain.interaction.oc2",
                "reply_text": "继续。",
            },
        )
        assert reply["ok"] is True
        assert reply["result"]["lifecycle_resumed"] is True
        assert calls == [
            ("snapshot", {"after_sequence": 5}),
            (
                "reply",
                {
                    "session_id": "brain.task.oc2",
                    "work_ref": "brain.work.oc2",
                    "event_id": "resident.brain.interaction.oc2",
                    "reply_text": "继续。",
                },
            ),
        ]
    finally:
        server.close()

    assert CONTROL_RESIDENT_BRAIN_INTERACTION_SNAPSHOT in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert CONTROL_RESIDENT_BRAIN_USER_REPLY not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS


def test_oc2_conversation_consumes_brain_events_without_becoming_memory_or_execution_owner() -> None:
    source = (
        ROOT / "automation_studio" / "resident_conversation_window.py"
    ).read_text(encoding="utf-8")
    ast.parse(source)

    assert "CONTROL_RESIDENT_BRAIN_INTERACTION_SNAPSHOT" in source
    assert "CONTROL_RESIDENT_BRAIN_USER_REPLY" in source
    assert "poll_resident_brain_interactions" in source
    assert '"pending_user_query": {}' in source
    assert 'current_request["mode"] = "brain_user_reply"' in source
    assert '"resident.brain.respond"' in source
    assert '"resident.brain.ask_user"' in source
    assert '"resident.brain.propose_memory"' in source
    assert "尚未写入长期记忆" in source

    for forbidden in (
        "BrainMemoryReviewOwner",
        "MemoryAdmissionDecision",
        "admit_task_episode(",
        "admit_self_fact(",
        "InputService(",
        "runtime_plan.runner",
    ):
        assert forbidden not in source


def test_oc2_lifecycle_source_consumes_three_interaction_routes_before_generic_unconsumed_fallback() -> None:
    source = (
        ROOT / "automation_studio" / "resident_brain_lifecycle.py"
    ).read_text(encoding="utf-8")
    ast.parse(source)
    fallback = source.index("RESIDENT_BRAIN_ROUTE_NOT_CONSUMED")
    for intent in ("RESPOND", "ASK_USER", "PROPOSE_MEMORY"):
        branch = source.index(f'if ticket.intent_kind == "{intent}"')
        assert branch < fallback
    assert '"RESPOND",' in source
    assert '"ASK_USER",' in source
    assert '"PROPOSE_MEMORY",' in source
    assert "ResidentBrainInteractionService(" in source
