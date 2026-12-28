from __future__ import annotations

from tests.support.source_contracts import runner_source_text

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path

import pytest

from automation_studio.active_goal_dispatch import (
    ActiveGoalDispatchEnvelope,
    ActiveGoalDispatchResult,
    GoalDispatchReceipt,
    goal_result_feedback_from_dispatch_receipt,
)
from automation_studio.blueprint_runtime_product import (
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.models import BlueprintV2Node, Position
from automation_studio.canonical_post_p_services import build_canonical_post_p_services
from automation_studio.intent_arbiter import ActiveIntent
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.run_control import create_run_control
from automation_studio.strategy_candidate_episode import (
    GENERIC_STRATEGY_EPISODE_ATTRIBUTION_SCHEMA,
    STRATEGY_DISPATCH_EVIDENCE_SCHEMA,
    attribute_candidate_dispatch_episode,
    build_strategy_dispatch_evidence,
)
from automation_studio.strategy_memory import (
    STRATEGY_MEMORY_SNAPSHOT_SCHEMA,
    STRATEGY_OPTIMIZATION_POLICY_SCHEMA,
    StrategyEpisodeCommitService,
    VerifiedStrategyMemoryStore,
)

ROOT = Path(__file__).resolve().parents[1]
ARENA = ROOT / "examples/phase10_strategy_arena_v4332/strategy_arena.blueprint_v2.json"
SCOPE = "saved_blueprint:phase10_strategy_arena:v1"
SET_REVISION = "arena-strategies:v1"

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "phase10c_generic_strategy_episode_attribution",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _policy() -> dict:
    return {
        "schema": STRATEGY_OPTIMIZATION_POLICY_SCHEMA,
        "policy_id": "strategy.memory.phase10c.test",
        "minimum_stable_window_ms": 0,
        "min_verified_episodes": 1,
        "max_history_per_signature": 64,
        "reject_user_correction": True,
        "cas_commit_required": True,
    }


def _active(*, snapshot_revision: int = 0, snapshot_hash: str = "sha256:phase10c") -> ActiveIntent:
    scene_identity = {
        "materialization_id": "mat.phase10c",
        "source_generation": 2,
        "backend_generation": 3,
        "device_generation": 4,
        "window_generation": 5,
        "coordinate_space": "window_content",
        "frame_id": "frame.phase10c.1",
    }
    return ActiveIntent(
        candidate_id="candidate.phase10c.harvest",
        intent_id="intent.phase10c.harvest",
        intent_kind="arena.harvest",
        priority=50,
        utility=50,
        strategy_id="harvest",
        memory_scope_id=SCOPE,
        strategy_set_revision=SET_REVISION,
        base_utility=50,
        memory_utility_delta=0,
        utility_provenance={
            "source": "verified_strategy_memory_immutable_snapshot",
            "projection_reason": "no_matching_verified_history",
            "snapshot_revision": snapshot_revision,
            "snapshot_hash": snapshot_hash,
        },
        strategy_snapshot_revision=snapshot_revision,
        strategy_snapshot_hash=snapshot_hash,
        payload={"strategy": "harvest"},
        source_evidence_ids=("evidence.phase10c.1",),
        dedupe_key="arena:harvest",
        selected_at_ms=1000,
        expires_at_ms=9000,
        interruptible=True,
        semantic_kind="harvest",
        scene_identity=scene_identity,
        observed_at_ms=900,
        confidence=0.8,
        arbitration_revision="arbitration.phase10c.1",
    )


def _dispatch_result(active: ActiveIntent, *, status: str = "SUCCEEDED", executor_invoked: bool = True) -> dict:
    envelope = ActiveGoalDispatchEnvelope(
        dispatch_id="dispatch.phase10c.1",
        goal_id="goal.phase10c.1",
        intent_id=active.intent_id,
        candidate_id=active.candidate_id,
        intent_kind=active.intent_kind,
        binding_id="binding.phase10c.1",
        executor_ref="executor.phase10c.generic",
        executor_kind="atomic_executor",
        task_type="action",
        payload={"strategy": active.strategy_id},
        source_evidence_ids=active.source_evidence_ids,
        priority=active.priority,
        created_at_ms=1100,
        expires_at_ms=9000,
        dry_run_only=True,
        semantic_kind=active.semantic_kind,
        scene_identity=deepcopy(active.scene_identity),
        observed_at_ms=active.observed_at_ms,
        confidence=active.confidence,
        arbitration_revision=active.arbitration_revision,
    )
    receipt = GoalDispatchReceipt(
        receipt_id="receipt.phase10c.1",
        dispatch_id=envelope.dispatch_id,
        goal_id=envelope.goal_id,
        intent_id=envelope.intent_id,
        binding_id=envelope.binding_id,
        executor_ref=envelope.executor_ref,
        status=status,
        detail=f"phase10c {status.lower()}",
        started_at_ms=1100,
        finished_at_ms=1117,
        real_input=False,
        controller_started=False,
        payload={"input_clean": True},
    )
    return ActiveGoalDispatchResult(
        ok=True,
        outcome="dispatched" if status == "SUCCEEDED" else "rejected",
        dispatch_envelope=envelope,
        dispatch_receipt=receipt,
        goal_result_feedback=goal_result_feedback_from_dispatch_receipt(receipt),
        diagnostics={
            "executor_invoked": executor_invoked,
            "runner_owned": True,
        },
    ).to_dict()


def test_phase10c_exact_candidate_arbitration_dispatch_result_attribution_accepts_verified_success() -> None:
    active = _active()
    evidence = build_strategy_dispatch_evidence(_dispatch_result(active))

    assert evidence["schema"] == STRATEGY_DISPATCH_EVIDENCE_SCHEMA
    result = attribute_candidate_dispatch_episode(active.to_dict(), evidence)

    assert result.ok is True, result.detail
    assert result.attribution["schema"] == GENERIC_STRATEGY_EPISODE_ATTRIBUTION_SCHEMA
    assert result.attribution["memory_scope_id"] == SCOPE
    assert result.attribution["strategy_id"] == "harvest"
    assert result.attribution["candidate_id"] == active.candidate_id
    assert result.attribution["arbitration_revision"] == active.arbitration_revision
    assert result.attribution["dispatch_id"] == "dispatch.phase10c.1"
    assert result.attribution["dispatch_receipt_id"] == "receipt.phase10c.1"
    assert result.attribution["dispatch_status"] == "SUCCEEDED"
    assert result.attribution["verified"] is True
    assert result.attribution["success"] is True
    assert result.attribution["dispatch_issued"] is True
    assert result.attribution["runner_memory_write"] is False


@pytest.mark.parametrize("status", ["CANCELLED", "TIMEOUT", "REJECTED", "DISPATCHED"])
def test_phase10c_cancel_timeout_rejected_or_nonterminal_dispatch_never_becomes_learning_episode(status: str) -> None:
    active = _active()
    evidence = build_strategy_dispatch_evidence(_dispatch_result(active, status=status))
    result = attribute_candidate_dispatch_episode(active.to_dict(), evidence)
    assert result.ok is False
    assert result.error_code == "GENERIC_STRATEGY_EPISODE_DISPATCH_NOT_MEANINGFUL_TERMINAL"


@pytest.mark.parametrize("input_ok", [False, True])
def test_semantic_failure_without_causal_rejection_is_not_verified_experience(input_ok):
    active = _active()
    evidence = build_strategy_dispatch_evidence(_dispatch_result(active, status="FAILED"))
    evidence["dispatch_receipt"]["payload"]["semantic_action_result"] = {
        "schema_version": "semantic_action_executor_result_v0_1",
        "input_ok": input_ok, "input_clean": True, "causal_verification": {},
    }
    result = attribute_candidate_dispatch_episode(active.to_dict(), evidence, run_id="run.preissue")
    assert not result.ok
    assert not result.attribution
    assert result.error_code == "GENERIC_STRATEGY_EPISODE_EFFECT_NOT_VERIFIED"


def test_phase10c_preissue_or_identity_generation_mismatch_fails_closed() -> None:
    active = _active()
    preissue = build_strategy_dispatch_evidence(_dispatch_result(active, executor_invoked=False))
    result = attribute_candidate_dispatch_episode(active.to_dict(), preissue)
    assert result.ok is False
    assert result.error_code == "GENERIC_STRATEGY_EPISODE_DISPATCH_NOT_ISSUED"

    mismatched = build_strategy_dispatch_evidence(_dispatch_result(active))
    mismatched["dispatch_envelope"]["arbitration_revision"] = "arbitration.other"
    result = attribute_candidate_dispatch_episode(active.to_dict(), mismatched)
    assert result.ok is False
    assert result.error_code == "GENERIC_STRATEGY_EPISODE_ATTRIBUTION_MISMATCH"

    mismatched = build_strategy_dispatch_evidence(_dispatch_result(active))
    mismatched["dispatch_envelope"]["scene_identity"]["source_generation"] += 1
    result = attribute_candidate_dispatch_episode(active.to_dict(), mismatched)
    assert result.ok is False
    assert result.error_code == "GENERIC_STRATEGY_EPISODE_SCENE_IDENTITY_MISMATCH"


class _ArenaWorld:
    def __init__(self) -> None:
        self.calls = 0

    def provider(self, **_kwargs):
        self.calls += 1
        return {
            "ok": True,
            "scene_state": {
                "frame_id": f"phase10c:arena:{self.calls}",
                "fresh": True,
                "observed_at_ms": 1,
                "expires_at_ms": 10**12,
                "policy": {"enabled": True},
            },
            "detail": "phase10c strategy arena fresh scene",
        }


class _ArenaExecutor:
    def __init__(self) -> None:
        self.intent_calls: list[str] = []

    def __call__(self, *, envelope: dict, **_kwargs):
        intent_kind = str(envelope.get("intent_kind", "") or "")
        self.intent_calls.append(intent_kind)
        status = "FAILED" if intent_kind == "arena.harvest" else "SUCCEEDED"
        return GoalDispatchReceipt(
            receipt_id=f"receipt.phase10c.arena.{len(self.intent_calls)}",
            dispatch_id=str(envelope.get("dispatch_id", "") or ""),
            goal_id=str(envelope.get("goal_id", "") or ""),
            intent_id=str(envelope.get("intent_id", "") or ""),
            binding_id=str(envelope.get("binding_id", "") or ""),
            executor_ref=str(envelope.get("executor_ref", "") or ""),
            status=status,
            detail=f"{intent_kind}:{status}",
            started_at_ms=1000,
            finished_at_ms=1010,
            real_input=False,
            controller_started=False,
            payload={"input_clean": True, "phase10c": True},
        )


def _environment(_project, _window) -> dict:
    return {
        "schema": "desktop_operator_environment_v0_1",
        "environment_identity": "phase10c.strategy.arena",
        "windows": [],
        "bindings": [],
        "resources": [],
    }


def _run_arena(
    memory: VerifiedStrategyMemoryStore,
    *,
    run_id: str,
    world: _ArenaWorld,
    executor: _ArenaExecutor,
    path: Path = ARENA,
):
    project = load_blueprint_v2(path)
    services = build_canonical_post_p_services(
        project=project,
        run_id=run_id,
        window_service=None,
        strategy_memory=memory,
        environment_provider=_environment,
    )
    assert services.strategy_candidate_episode_committer is not None
    assert services.strategy_utility_projector is not None
    outcome = run_saved_blueprint_product(
        path,
        services=replace(
            services,
            scene_state_provider=world.provider,
            goal_dispatch_executor=executor,
        ),
        run_control=create_run_control(run_id=run_id),
        skip_wait=True,
        max_steps=160,
    )
    finalizer = services.strategy_terminal_finalizer
    committer = getattr(finalizer, "__self__", None) or getattr(getattr(finalizer, "func", None), "__self__", None)
    return outcome, committer


def test_phase10c_dispatch_feedback_without_causal_proof_cannot_reorder_later_runs() -> None:
    compiled = compile_saved_blueprint_product(ARENA)
    assert compiled.plan.meta["compiler"] == "blueprint_v2_to_runtime_plan"
    assert compiled.plan.meta["runtime_plan_handbuilt"] is False
    assert compiled.plan.node_map()["commit_candidate_episode"].op == "strategy_commit_candidate_dispatch_episode"
    memory = VerifiedStrategyMemoryStore()
    world, executor = _ArenaWorld(), _ArenaExecutor()
    for index in range(3):
        outcome, committer = _run_arena(memory, run_id=f"run.phase10c.arena.{index}", world=world, executor=executor)
        assert outcome.result.ok, outcome.result.error
        assert executor.intent_calls[-1] == "arena.harvest"
        assert outcome.result.data_outputs["arbiter"]["active_intent"]["memory_utility_delta"] == 0
        assert outcome.result.strategy_episode_receipts[-1]["success"] is False
        assert outcome.result.strategy_episode_receipts[-1]["dispatch_status"] == "FAILED"
        assert outcome.result.strategy_memory_commit_receipts[-1]["committed"] is False
        assert memory.immutable_snapshot()["revision"] == 0
        assert committer.snapshot()["episodes"][-1]["episode_kind"] == "behavior_candidate_dispatch"
    assert not memory.immutable_snapshot()["performance"]


def test_phase10c_candidate_episode_exact_snapshot_and_attribution_are_preserved_to_terminal_commit() -> None:
    memory = VerifiedStrategyMemoryStore()
    world = _ArenaWorld()
    executor = _ArenaExecutor()
    outcome, committer = _run_arena(
        memory, run_id="run.phase10c.provenance", world=world, executor=executor
    )

    assert outcome.result.ok is True
    active = outcome.result.data_outputs["arbiter"]["active_intent"]
    evidence = outcome.result.data_outputs["dispatch"]["strategy_dispatch_evidence"]
    episode = committer.snapshot()["episodes"][-1]
    final_receipt = outcome.result.strategy_memory_commit_receipts[-1]

    assert episode["candidate_id"] == active["candidate_id"]
    assert episode["active_intent_id"] == active["intent_id"]
    assert episode["arbitration_revision"] == active["arbitration_revision"]
    assert episode["dispatch_id"] == evidence["dispatch_envelope"]["dispatch_id"]
    assert episode["dispatch_receipt_id"] == evidence["dispatch_receipt"]["receipt_id"]
    assert episode["snapshot_revision"] == active["strategy_snapshot_revision"] == 0
    assert episode["strategy_snapshot_hash"] == active["strategy_snapshot_hash"]
    assert final_receipt["expected_revision"] == 0
    assert final_receipt["committed_revision"] == 0
    assert final_receipt["aborted_by_run_terminal"] is True


def test_phase10c_overall_run_failure_aborts_staged_generic_episode(tmp_path: Path) -> None:
    project = load_blueprint_v2(ARENA)
    project.nodes.append(
        BlueprintV2Node(
            id="phase10c_post_commit_failure",
            spec="state.assert",
            title="Fail after generic strategy episode staging",
            position=Position(1600, 500),
            params={"expected_state": "never_reached_phase10c"},
        )
    )
    for edge in project.edges:
        if edge.kind == "exec" and edge.src_node == "confirm_candidate_commit" and edge.dst_node == "goal_close":
            edge.dst_node = "phase10c_post_commit_failure"
            edge.dst_port = "exec_in"
            break
    path = tmp_path / "phase10c_run_failure_after_stage.blueprint_v2.json"
    save_blueprint_v2(project, path)

    memory = VerifiedStrategyMemoryStore()
    world = _ArenaWorld()
    executor = _ArenaExecutor()
    outcome, committer = _run_arena(
        memory,
        run_id="run.phase10c.abort",
        world=world,
        executor=executor,
        path=path,
    )

    assert outcome.result.ok is False
    assert memory.immutable_snapshot()["revision"] == 0
    terminal = outcome.service_diagnostics["strategy_terminal_finalization"]
    assert terminal["aborted"] is True
    assert terminal["final_receipts"][0]["error_code"] == "STRATEGY_COMMIT_ABORTED_BY_RUN_FAILURE"
    assert committer.snapshot()["episodes"][-1]["episode_kind"] == "behavior_candidate_dispatch"


def test_phase10c_generic_commit_cas_conflict_fails_closed_without_overwriting_later_revision(tmp_path) -> None:
    memory = VerifiedStrategyMemoryStore()
    snapshot = memory.immutable_snapshot()
    active = _active(snapshot_revision=snapshot["revision"], snapshot_hash=snapshot["snapshot_hash"])
    from tests.test_ic5_terminal_durable_learning_truth import _scenario
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest
    path, owner, services, _ = _scenario(tmp_path, "panel_open")
    reservation = owner.reserve(CanonicalApplicationRunRequest(path, requested_run_id="run.phase10c.cas", max_steps=100))
    control = owner._active[reservation.run_id].control
    outcome = owner.execute(reservation, services=services)
    terminal = outcome.receipt.to_dict()
    verification = terminal["semantic_verification"]
    dispatch = _dispatch_result(active)
    for key in ("dispatch_envelope", "dispatch_receipt"):
        dispatch[key].update(dispatch_id=verification["causal_verification"]["action_id"], goal_id=verification["goal_id"])
    dispatch["goal_result_feedback"]["goal_id"] = verification["goal_id"]
    evidence = build_strategy_dispatch_evidence(dispatch)
    committer = StrategyEpisodeCommitService(
        memory,
        defer_until_run_terminal=True,
        run_snapshot=snapshot,
        clock_ns=lambda: 123456789,
    )

    staged = committer.commit_candidate_dispatch(
        active.to_dict(), evidence, _policy(), run_id="run.phase10c.cas"
    )
    assert staged.ok is True
    assert staged.commit_receipt["staged"] is True

    external_episode = {
        "schema": "strategy_episode_v0_1",
        "episode_id": "episode.phase10c.external",
        "memory_scope_id": "saved_blueprint:phase10c:other:v1",
        "strategy_set_revision": "other:v1",
        "strategy_id": "other",
        "verified": True,
        "success": True,
        "duration_ms": 1,
        "dispatch_issued": True,
    }
    external = memory.compare_and_swap_commit(
        external_episode,
        expected_revision=0,
        max_history_per_signature=64,
        optimization_policy=_policy(),
    )
    assert external["committed"] is True
    assert memory.immutable_snapshot()["revision"] == 1

    final = committer.finalize_run_terminal(True, terminal_evidence=terminal, run_control=control,
        canonical_result=outcome.result, canonical_project=load_blueprint_v2(path))
    assert final["ok"] is False
    assert final["final_receipts"][0]["error_code"] == "STRATEGY_MEMORY_CAS_REVISION_MISMATCH"
    assert memory.immutable_snapshot()["revision"] == 1


def test_phase10c_legacy_p6_and_generic_behavior_memory_use_disjoint_keys() -> None:
    memory = VerifiedStrategyMemoryStore()
    generic = {
        "schema": "strategy_episode_v0_1",
        "episode_id": "episode.phase10c.generic.same_name",
        "memory_scope_id": SCOPE,
        "strategy_set_revision": SET_REVISION,
        "strategy_id": "harvest",
        "verified": True,
        "success": True,
        "duration_ms": 5,
        "dispatch_issued": True,
    }
    legacy = {
        "schema": "strategy_episode_v0_1",
        "episode_id": "episode.phase10c.legacy.same_name",
        "goal_signature_id": "goal.signature.phase10c",
        "environment_context_signature_id": "environment.signature.phase10c",
        "strategy_id": "harvest",
        "verified": True,
        "success": False,
        "duration_ms": 9,
    }
    assert memory.compare_and_swap_commit(generic, expected_revision=0, max_history_per_signature=64)["committed"] is True
    assert memory.compare_and_swap_commit(legacy, expected_revision=1, max_history_per_signature=64)["committed"] is True

    performance = memory.immutable_snapshot()["performance"]
    assert len(performance) == 2
    by_key = {item["performance_key"]: item for item in performance}
    assert f"generic|{SCOPE}|{SET_REVISION}|harvest" in by_key
    assert "goal.signature.phase10c|environment.signature.phase10c|harvest" in by_key
    assert by_key[f"generic|{SCOPE}|{SET_REVISION}|harvest"]["verified_successes"] == 1
    assert by_key["goal.signature.phase10c|environment.signature.phase10c|harvest"]["verified_failures"] == 1


def test_phase10c_nodespec_and_architecture_guards_keep_attribution_explicit_and_store_host_owned() -> None:
    specs = {spec.spec_id: spec for spec in default_registry().all()}
    dispatch = specs["orchestrator.active_goal_dispatch"]
    commit = specs["strategy.commit_candidate_dispatch_episode"]
    dispatch_out = next(port for port in dispatch.outputs if port.name == "strategy_dispatch_evidence")
    commit_in = next(port for port in commit.inputs if port.name == "dispatch_evidence")
    assert dispatch_out.port_type == commit_in.port_type == "strategy_dispatch_evidence"
    assert commit.runtime.op == "strategy_commit_candidate_dispatch_episode"
    assert "no_runner_memory_write" in commit.capabilities

    runner = runner_source_text()
    arbiter = (ROOT / "automation_studio/intent_arbiter.py").read_text(encoding="utf-8")
    attribution = (ROOT / "automation_studio/strategy_candidate_episode.py").read_text(encoding="utf-8")
    evaluator = (ROOT / "automation_studio/declarative_candidate_evaluator.py").read_text(encoding="utf-8")

    assert "VerifiedStrategyMemoryStore" not in runner
    assert "compare_and_swap_commit" not in runner
    assert "VerifiedStrategyMemoryStore" not in arbiter
    assert "compare_and_swap_commit" not in attribution
    assert "compare_and_swap_commit" not in evaluator
    assert "strategy_commit_candidate_dispatch_episode" in runner
    assert "wait_strategy_executor" not in runner
    assert "farm_strategy_executor" not in runner
    assert "harvest_strategy_executor" not in runner
