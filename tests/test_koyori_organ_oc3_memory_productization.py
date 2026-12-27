from __future__ import annotations

import ast
from pathlib import Path
from typing import Mapping

from automation_studio.brain_context_projection import (
    brain_source_facts_from_user_memory_snapshot,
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
from automation_studio.brain_task_session import BrainTaskKernel
from automation_studio.resident_brain_interaction import (
    MEMORY_TARGET_TASK_EXPERIENCE,
    MEMORY_TARGET_USER,
    ResidentBrainInteractionService,
)
from automation_studio.resident_brain_lifecycle import (
    ResidentBrainLifecycleConfig,
    ResidentBrainLifecycleService,
)
from automation_studio.resident_local_control import (
    CONTROL_RESIDENT_BRAIN_MEMORY_REVIEW,
    RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
    ResidentLocalControlClient,
    ResidentLocalControlServer,
)
from automation_studio.self_knowledge import SelfKnowledgeStore
from automation_studio.user_memory import UserMemoryStore


ROOT = Path(__file__).resolve().parents[1]


def _admitted_memory_work(kernel: BrainTaskKernel, *, suffix: str):
    session = kernel.create_session(
        goal_ref=f"goal.oc3.{suffix}",
        goal_summary=f"OC3 memory productization {suffix}",
        session_id=f"brain.task.oc3.{suffix}",
        now_ms=1_000,
    )
    evidence_ref = f"evidence.oc3.{suffix}"
    fact = create_brain_context_source_fact(
        kind="FRESH_EVIDENCE",
        ref=evidence_ref,
        source_schema="oc3_memory_fixture_v0_1",
        payload={"suffix": suffix, "observed": True},
        summary=f"Fresh evidence for OC3 {suffix}.",
        observed_at_ms=1_000,
        expires_at_ms=60_000,
        freshness="FRESH",
        priority=95,
        provenance_refs=(f"receipt.oc3.{suffix}",),
        relevance_terms=("oc3", suffix),
    )
    projection = project_brain_context(
        goal_ref=session.goal_ref,
        goal_summary=session.goal_summary,
        source_facts=(fact,),
        now_ms=1_000,
        projection_id=f"brain.context.oc3.{suffix}",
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
            "summary": "OC3 memory candidate",
            "intent": {
                "schema": "brain_intent_candidate_v0_1",
                "intent_kind": "PROPOSE_MEMORY",
                "summary": f"记住 OC3 {suffix} 这件事",
                "subject_ref": evidence_ref,
                "candidate_ref": f"candidate.oc3.{suffix}",
                "evidence_refs": [evidence_ref],
                "constraint_refs": [],
                "confidence": 0.9,
                "arguments": {},
            },
            "error_code": "",
        },
        provider_id="brain.provider.oc3",
        model_id="model.oc3",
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


def _memory_interaction(tmp_path: Path, *, suffix: str):
    kernel = BrainTaskKernel()
    session, work = _admitted_memory_work(kernel, suffix=suffix)
    user_store = UserMemoryStore(tmp_path / "identity")
    episode_store = BrainTaskEpisodeStore(tmp_path / "episodes.json")
    review_owner = BrainMemoryReviewOwner(
        kernel,
        episode_store,
        SelfKnowledgeStore(tmp_path / "identity"),
    )
    interaction = ResidentBrainInteractionService(
        kernel,
        memory_review_owner=review_owner,
        user_memory_store=user_store,
        task_episode_store=episode_store,
        now_ms=lambda: 2_000,
    )
    presented = interaction.consume_memory_proposal(
        session_id=session.session_id,
        work_ref=work.work_ref,
        now_ms=2_000,
    )
    return kernel, session, work, user_store, episode_store, interaction, presented


def test_oc3_explicit_user_review_can_admit_candidate_only_to_existing_usermemory(tmp_path: Path) -> None:
    kernel, session, work, user_store, episode_store, interaction, presented = _memory_interaction(
        tmp_path, suffix="user-memory"
    )
    event = dict(presented["event"])

    receipt = interaction.review_memory_candidate(
        session_id=session.session_id,
        work_ref=work.work_ref,
        event_id=event["event_id"],
        decision="APPROVE",
        target_kind=MEMORY_TARGET_USER,
        review_text="用户明确希望 Koyori 以后使用中文引导。",
        now_ms=2_100,
    )

    assert receipt["ok"] is True
    assert receipt["memory_authority"] == "UserMemoryStore"
    assert receipt["provider_memory_write_authority"] is False
    assert receipt["strategy_memory_write_attempted"] is False
    assert kernel.session(session.session_id).outstanding_work[work.work_ref].status == "RESOLVED"
    snapshot = user_store.snapshot()
    assert len(snapshot.facts) == 1
    fact = dict(snapshot.facts[0])
    assert fact["value"] == {"text": "用户明确希望 Koyori 以后使用中文引导。"}
    assert fact["provenance"]["source_kind"] == "explicit_user"
    assert episode_store.load()["revision"] == 0
    assert interaction.snapshot()["pending_memory_review"] == {}


def test_oc3_explicit_user_review_can_admit_candidate_only_to_existing_ec4_task_episode(tmp_path: Path) -> None:
    kernel, session, work, user_store, episode_store, interaction, presented = _memory_interaction(
        tmp_path, suffix="task-experience"
    )
    event = dict(presented["event"])

    receipt = interaction.review_memory_candidate(
        session_id=session.session_id,
        work_ref=work.work_ref,
        event_id=event["event_id"],
        decision="APPROVE",
        target_kind=MEMORY_TARGET_TASK_EXPERIENCE,
        review_text="Koyori 完成了一次用户确认后的记忆审核。",
        now_ms=2_100,
    )

    assert receipt["ok"] is True
    assert receipt["memory_authority"] == "BrainTaskEpisodeStore"
    assert receipt["provider_memory_write_authority"] is False
    assert user_store.snapshot().facts == ()
    state = episode_store.load()
    assert state["revision"] == 1
    assert len(state["records"]) == 1
    assert state["records"][0]["event_kind"] == "MEMORY_REVIEW"
    assert state["records"][0]["summary"] == "Koyori 完成了一次用户确认后的记忆审核。"
    assert kernel.session(session.session_id).outstanding_work[work.work_ref].status == "RESOLVED"


def test_oc3_reject_resolves_candidate_without_writing_any_memory_authority(tmp_path: Path) -> None:
    kernel, session, work, user_store, episode_store, interaction, presented = _memory_interaction(
        tmp_path, suffix="reject"
    )
    event = dict(presented["event"])

    receipt = interaction.review_memory_candidate(
        session_id=session.session_id,
        work_ref=work.work_ref,
        event_id=event["event_id"],
        decision="REJECT",
        now_ms=2_100,
    )

    assert receipt["ok"] is True
    assert receipt["memory_written"] is False
    assert receipt["memory_authority"] == "none"
    assert user_store.snapshot().facts == ()
    assert episode_store.load()["revision"] == 0
    assert kernel.session(session.session_id).outstanding_work[work.work_ref].status == "RESOLVED"


def test_oc3_usermemory_adapter_projects_only_detached_approved_user_context(tmp_path: Path) -> None:
    store = UserMemoryStore(tmp_path / "identity")
    snapshot = store.snapshot()
    store.admit_fact(
        user_scope_id="local_owner",
        fact_id="fact.oc3.preference",
        category="preference",
        predicate="language",
        value={"text": "中文"},
        provenance={
            "source_kind": "explicit_user",
            "source_id": "decision.oc3.preference",
            "evidence_refs": [],
            "note": "OC3 fixture",
        },
        expected_repository_revision=snapshot.repository_revision,
        expected_fact_revision=0,
        now_ms=5_000,
    )

    facts = brain_source_facts_from_user_memory_snapshot(
        store.snapshot(),
        now_ms=6_000,
    )

    assert len(facts) == 1
    fact = facts[0]
    assert fact.kind == "USER_CONTEXT"
    assert fact.source_schema == "user_memory_fact_v0_1"
    assert fact.payload["explicitly_admitted"] is True
    assert fact.payload["value"] == {"text": "中文"}
    assert fact.to_dict()["execution_authority"] is False


class _ContextService:
    def current(self, *, refresh_observation: bool = False):
        assert refresh_observation is False
        return {
            "schema": "resident_context_ring_v0_1",
            "sample": {
                "schema": "resident_context_sample_v0_1",
                "sample_id": "resident.context.oc3",
                "sampled_at_ms": 10_000,
                "projection": {
                    "schema": "resident_state_projection_v0_1",
                    "state": "IDLE",
                    "observation_mode": "ON_DEMAND",
                    "observation_count": 1,
                    "revision_signature": "oc3",
                },
                "observation": {},
            },
        }


class _VisualContextService:
    pass


def test_oc3_resident_formal_be1_projection_consumes_user_task_and_strategy_snapshots(tmp_path: Path) -> None:
    user_store = UserMemoryStore(tmp_path / "identity")
    user_snapshot = user_store.snapshot()
    user_store.admit_fact(
        user_scope_id="local_owner",
        fact_id="fact.oc3.context",
        category="preference",
        predicate="response_style",
        value={"text": "简洁"},
        provenance={
            "source_kind": "explicit_user",
            "source_id": "decision.oc3.context",
            "evidence_refs": [],
            "note": "",
        },
        expected_repository_revision=user_snapshot.repository_revision,
        expected_fact_revision=0,
        now_ms=9_000,
    )

    episode_store = BrainTaskEpisodeStore(tmp_path / "episodes.json")
    episode_store.append(
        episode_id="episode.oc3.context",
        session_id="brain.task.oc3.context",
        goal_ref="goal.oc3.context",
        event_kind="TASK_COMPLETION",
        outcome="COMPLETED",
        summary="Koyori 完成了 OC3 上下文接线。",
        subject_ref="subject.oc3.context",
        evidence_refs=(),
        result_refs=("result.oc3.context",),
        capability_refs=(),
        body_state_ref="",
        source_kind="manual_import",
        source_ref="source.oc3.context",
        admission_decision_ref="decision.oc3.context",
        occurred_at_ms=9_100,
        expected_repository_revision=0,
    )

    strategy_snapshot = {
        "schema": "strategy_memory_snapshot_v0_1",
        "revision": 3,
        "snapshot_hash": "sha256:" + "a" * 64,
        "snapshot_id": "strategy.memory.snapshot.oc3",
        "performance": [
            {
                "schema": "strategy_performance_v0_1",
                "performance_key": "strategy.performance.oc3",
                "memory_scope_id": "scope.oc3",
                "strategy_set_revision": 2,
                "goal_signature_id": "goal.signature.oc3",
                "environment_context_signature_id": "environment.signature.oc3",
                "strategy_id": "strategy.oc3",
                "verified_successes": 4,
                "verified_failures": 1,
                "verified_episode_count": 5,
                "reliability": 0.8,
                "recent_reliability": 1.0,
                "recent_successes": 3,
                "recent_failures": 0,
                "average_duration_ms": 50.0,
                "p95_duration_ms": 70.0,
                "optimization_state": "STABLE",
                "current_success_streak": 3,
                "current_failure_streak": 0,
                "last_optimization_transition": "",
            }
        ],
    }

    lifecycle = ResidentBrainLifecycleService(
        config=ResidentBrainLifecycleConfig(enabled=False),
        project_root=ROOT,
        context_service=_ContextService(),
        visual_context_service=_VisualContextService(),
        strategy_memory_snapshot_supplier=lambda: strategy_snapshot,
        user_memory_store=user_store,
        task_episode_store=episode_store,
        self_knowledge_store=SelfKnowledgeStore(tmp_path / "identity"),
        now_ms=lambda: 10_000,
    )
    projection = lifecycle._projection()
    sources = [item.source for item in projection.selected]

    assert any(
        item.kind == "USER_CONTEXT" and item.source_schema == "user_memory_fact_v0_1"
        for item in sources
    )
    relevant_schemas = {item.source_schema for item in sources if item.kind == "RELEVANT_MEMORY"}
    assert "brain_task_episode_v0_1" in relevant_schemas
    assert "strategy_performance_v0_1" in relevant_schemas

    product = lifecycle.memory_product_snapshot()
    assert product["about_user"]["label"] == "关于我的长期记忆"
    assert product["about_user"]["count"] == 1
    assert product["koyori_task_experience"]["label"] == "Koyori 的任务经历"
    assert product["koyori_task_experience"]["count"] == 1
    assert product["strategy_experience"]["label"] == "策略经验"
    assert product["strategy_experience"]["count"] == 1
    assert product["strategy_experience"]["chat_memory_proposal_target"] is False
    assert product["three_authorities_remain_separate"] is True
    assert product["provider_memory_write_authority"] is False


class _Health:
    def to_dict(self):
        return {"state": "IDLE"}


class _Host:
    def health(self):
        return _Health()


class _Inbox:
    def health(self):
        return _Health()


def test_oc3_typed_local_control_review_is_mutating_and_exactly_delegated(tmp_path: Path) -> None:
    calls: list[dict] = []

    def review_provider(**kwargs):
        calls.append(dict(kwargs))
        return {
            "ok": True,
            "decision": "APPROVE",
            "target_kind": "USER_MEMORY",
            "provider_memory_write_authority": False,
        }

    server = ResidentLocalControlServer(
        _Host(),
        _Inbox(),
        state_dir=tmp_path / "resident",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        resident_brain_memory_review_provider=review_provider,
    )
    server.start()
    try:
        client = ResidentLocalControlClient(tmp_path / "resident", timeout_s=2.0)
        response = client.request(
            CONTROL_RESIDENT_BRAIN_MEMORY_REVIEW,
            {
                "session_id": "brain.task.oc3",
                "work_ref": "brain.work.oc3",
                "event_id": "resident.brain.interaction.oc3",
                "decision": "APPROVE",
                "target_kind": "USER_MEMORY",
                "review_text": "记住这件事。",
                "user_scope_id": "local_owner",
            },
        )
        assert response["ok"] is True
        assert response["result"]["provider_memory_write_authority"] is False
        assert calls == [
            {
                "session_id": "brain.task.oc3",
                "work_ref": "brain.work.oc3",
                "event_id": "resident.brain.interaction.oc3",
                "decision": "APPROVE",
                "target_kind": "USER_MEMORY",
                "review_text": "记住这件事。",
                "user_scope_id": "local_owner",
            }
        ]
    finally:
        server.close()

    assert CONTROL_RESIDENT_BRAIN_MEMORY_REVIEW not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS


def test_oc3_conversation_is_human_review_surface_not_memory_authority() -> None:
    source = (ROOT / "automation_studio" / "resident_conversation_window.py").read_text(encoding="utf-8")
    tree = ast.parse(source)

    assert "CONTROL_RESIDENT_BRAIN_MEMORY_REVIEW" in source
    assert "关于我的长期记忆" in source
    assert "Koyori 的任务经历" in source
    assert "策略经验" in source
    assert "记为关于我的长期记忆" in source
    assert "记为 Koyori 的任务经历" in source
    assert "这次不记" in source
    assert "聊天提议不会直接写入" in source

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    for forbidden in (
        "automation_studio.user_memory",
        "automation_studio.brain_episodic_self_model",
        "automation_studio.strategy_memory",
        "automation_studio.strategy_memory_repository",
        "automation_studio.runtime_plan.runner",
        "automation_studio.input_service",
    ):
        assert forbidden not in imported
    for forbidden_text in (
        "UserMemoryStore(",
        "BrainMemoryReviewOwner(",
        "VerifiedStrategyMemoryStore(",
        "MemoryAdmissionDecision(",
        ".admit_fact(",
        ".admit_task_episode(",
    ):
        assert forbidden_text not in source


def test_oc3_strategy_memory_remains_existing_canonical_authority_and_not_chat_review_target() -> None:
    canonical = (ROOT / "automation_studio" / "canonical_application_run_service.py").read_text(encoding="utf-8")
    host = (ROOT / "automation_studio" / "resident_application_host.py").read_text(encoding="utf-8")
    lifecycle = (ROOT / "automation_studio" / "resident_brain_lifecycle.py").read_text(encoding="utf-8")
    interaction = (ROOT / "automation_studio" / "resident_brain_interaction.py").read_text(encoding="utf-8")
    process = (ROOT / "automation_studio" / "resident_product_process.py").read_text(encoding="utf-8")

    for source in (canonical, host, lifecycle, interaction, process):
        ast.parse(source)

    assert "def strategy_memory_context_snapshot" in canonical
    assert "self._strategy_memory_store.immutable_snapshot()" in canonical
    assert "def strategy_memory_context_snapshot" in host
    assert "self._application_service.strategy_memory_context_snapshot()" in host
    assert "strategy_memory_snapshot_supplier=self._host.strategy_memory_context_snapshot" in process
    assert "brain_source_facts_from_strategy_memory_snapshot" in lifecycle
    assert "VerifiedStrategyMemoryStore(" not in lifecycle
    assert 'MEMORY_TARGET_USER = "USER_MEMORY"' in interaction
    assert 'MEMORY_TARGET_TASK_EXPERIENCE = "TASK_EXPERIENCE"' in interaction
    assert "STRATEGY_MEMORY" not in interaction


def test_oc3_living_checklist_has_oc2_and_oc3_sealed_once() -> None:
    checklist = (ROOT / "TEMP_KOYORI_ORGAN_MATURITY_COMPLETION_CHECKLIST.md").read_text(encoding="utf-8")
    active, ledger = checklist.split("# Completed Ledger", 1)

    assert "## OC2 — Resident Brain Interaction Consumption" not in active
    assert "## OC3 — Memory Organ Productization" not in active
    assert ledger.count("OC2 Resident Brain Interaction Consumption — SEALED") == 1
    assert ledger.count("OC3 Memory Organ Productization — SEALED") == 1
