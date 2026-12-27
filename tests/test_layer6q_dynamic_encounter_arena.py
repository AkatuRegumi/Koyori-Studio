from __future__ import annotations

import ast
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from automation_studio.services.input_service import InputRequest
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.decision_profile_stack import evaluate_contextual_decision_profile_stack
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.nodes.builtin import default_registry
from tools.layer6q_dynamic_encounter_arena import (
    CANDIDATE_SCALES,
    DEFAULT_SEEDS,
    ArenaInputService,
    DynamicEncounterWorld,
    FAILURE_CATEGORIES,
    FAMILY_IDENTITY,
    FAMILY_INTERRUPT,
    IDENTITY_GATE_DEADLINE_SLACK_MS,
    PROJECT,
    SUPPORTED_FAMILIES,
    architecture_guard_report,
    assert_no_oracle_fields,
    candidate_scale_probe,
    run_seed,
)

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "layer6q_dynamic_encounter_arena",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

ROOT = Path(__file__).resolve().parents[1]

ZERO_COUNTERS = (
    "wrong_target_dispatch_count",
    "stale_target_dispatch_count",
    "illegal_stale_scene_reuse_count",
    "unverified_completion_count",
    "cross_encounter_state_leak_count",
    "input_ownership_leak_count",
    "terminal_cleanup_failure_count",
    "timeouts",
)
ZERO_FLAGS = (
    "second_runner_observed",
    "product_received_oracle",
    "answer_providing_provider",
)


@pytest.fixture(scope="module")
def interrupt_reports() -> list[dict]:
    return [run_seed(family=FAMILY_INTERRUPT, seed=seed) for seed in DEFAULT_SEEDS[FAMILY_INTERRUPT]]


@pytest.fixture(scope="module")
def identity_reports() -> list[dict]:
    # Identity-heavy owns equal-priority soft ranking and identity continuity,
    # not near-expiry behavior.  Use the same common examiner-only scheduling
    # allowance as the RC1 launcher so xdist/host load cannot turn scheduling
    # latency into a benchmark-infrastructure failure.  Interrupt-heavy remains
    # at zero extra slack and keeps the deadline safety chain under pressure.
    return [
        run_seed(
            family=FAMILY_IDENTITY,
            seed=seed,
            deadline_slack_ms=IDENTITY_GATE_DEADLINE_SLACK_MS,
        )
        for seed in DEFAULT_SEEDS[FAMILY_IDENTITY]
    ]


def _assert_zero_correctness(report: dict) -> None:
    metrics = report["metrics"]
    for key in ZERO_COUNTERS:
        assert metrics[key] == 0, (key, report["family"], report["seed"], report["failure_attribution"])
    for key in ZERO_FLAGS:
        assert metrics[key] is False, (key, report["family"], report["seed"])
    assert metrics["correctness_zero"] is True
    assert report["failure_attribution"] == []


def test_layer6q_normal_saved_blueprint_uses_the_standard_compiler_and_existing_product_chain() -> None:
    project = load_blueprint_v2(PROJECT)
    validation = validate_blueprint_v2(project, default_registry(), source_path=PROJECT)
    assert validation.errors == []

    compiled = compile_saved_blueprint_product(PROJECT)
    plan = compiled.plan
    nodes = plan.node_map()
    assert plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert plan.meta.get("runtime_plan_handbuilt") is False
    assert nodes["encounter"].op == "encounter_state_reducer"
    assert nodes["decision_stack"].op == "contextual_decision_profile_stack"
    assert nodes["arbiter"].op == "intent_arbiter"
    assert nodes["admission"].op == "intent_dispatch_admission"
    assert nodes["continuous"].op == "controller_task"
    assert nodes["semantic"].op == "controller_task"
    assert nodes["encounter"].params["encounter_policy"]["max_tracked_members"] == 64
    assert nodes["cycle"].params["max_cycles"] == 96


def test_layer6q_examiner_has_no_direct_runner_controller_or_benchmark_product_branch() -> None:
    guard = architecture_guard_report()
    assert guard["tool_calls_canonical_product_service_only"] is True
    assert guard["forbidden_direct_runtime_imports"] == []
    assert guard["production_layer6q_branch_hits"] == []
    assert guard["production_source_delta_expected_zero"] is True

    source = ROOT / "tools" / "layer6q_dynamic_encounter_arena.py"
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    calls = {
        getattr(node.func, "attr", "") or getattr(node.func, "id", "")
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }
    assert "run_plan" not in calls
    assert "run_runtime_plan" not in calls
    assert "dispatch_controller" not in calls



def test_layer6q_examiner_deadline_anchor_uses_encounter_clock_not_future_entity_offsets(monkeypatch) -> None:
    """Every newly published entity must already inhabit the SceneState clock domain.

    Seed 61002 creates three first-generation enemies. The old fixture added
    ``generation * 5 + index`` to the encounter clock, so under a frozen host
    clock only enemy0 (+5 ms) survived the canonical evaluator's 5 ms future
    tolerance while enemy1/enemy2 were rejected. The encounter anchor is a
    publication timestamp, not a per-entity ordering field; ordering remains in
    ``deadline_offset_ms``.
    """

    import tools.layer6q_dynamic_encounter_arena as arena_module

    fixed_seconds = 1234.567
    fake_time = SimpleNamespace(monotonic=lambda: fixed_seconds, perf_counter=time.perf_counter)
    monkeypatch.setattr(arena_module, "time", fake_time)

    world = DynamicEncounterWorld(family=FAMILY_INTERRUPT, seed=61002)
    with world._world_state_lock:
        world._start_encounter(1)
    scene = dict(world.provider().get("scene_state", {}) or {})

    expected_anchor_ms = int(round(fixed_seconds * 1000.0))
    enemies = [entity for entity in world.entities.values() if entity.role == "enemy"]
    assert len(enemies) == 3
    assert {entity.deadline_anchor_ms for entity in enemies} == {expected_anchor_ms}
    assert all(entity.deadline_anchor_ms <= int(scene["observed_at_ms"]) for entity in enemies)

    compiled = compile_saved_blueprint_product(PROJECT).plan
    stack_payload = dict(compiled.node_map()["decision_stack"].params.get("decision_profile_stack_payload", {}) or {})
    evaluation = evaluate_contextual_decision_profile_stack(
        scene,
        stack_payload,
        now_ms=int(scene["observed_at_ms"]),
        require_strategy_projection=False,
    )
    attack_candidates = [
        item for item in list(evaluation.get("candidates", []) or [])
        if str(item.get("intent_kind", "") or "") == "semantic.attack"
    ]
    assert evaluation.get("ok") is True
    assert len(attack_candidates) == len(enemies)
    assert {str(item.get("target_identity", "") or "") for item in attack_candidates} == {
        entity.track_id for entity in enemies
    }
    assert max(int(item.get("priority", 0) or 0) for item in attack_candidates) == max(
        entity.intent_priority for entity in enemies
    )


def test_layer6q_examiner_publishes_encounter_state_atomically_across_input_and_scene_threads() -> None:
    """A fresh SceneState must never expose a half-generated encounter.

    The production Runner may issue continuous-movement input from a background
    controller thread while another product path asks the examiner provider for
    a fresh scene.  Pause construction after the first staged entity exists.
    The live entity map must still be unchanged, and the provider must wait for
    the input transaction before observing the complete encounter.
    """

    world = DynamicEncounterWorld(family=FAMILY_INTERRUPT, seed=61001)
    first_entity_staged = threading.Event()
    allow_publication_to_finish = threading.Event()
    original_new_entity = world._new_entity
    constructed_count = 0

    def _blocking_new_entity(**kwargs):  # type: ignore[no-untyped-def]
        nonlocal constructed_count
        entity = original_new_entity(**kwargs)
        constructed_count += 1
        if constructed_count == 1:
            first_entity_staged.set()
            assert allow_publication_to_finish.wait(timeout=2.0)
        return entity

    world._new_entity = _blocking_new_entity  # type: ignore[method-assign]
    input_error: list[BaseException] = []
    scene_error: list[BaseException] = []
    scene_result: dict[str, object] = {}

    def _issue_movement() -> None:
        try:
            world.apply_input(SimpleNamespace(action="key_down", key="d", metadata={}))
        except BaseException as exc:  # pragma: no cover - diagnostic propagation
            input_error.append(exc)

    def _read_scene() -> None:
        try:
            scene_result.update(world.provider())
        except BaseException as exc:  # pragma: no cover - diagnostic propagation
            scene_error.append(exc)

    input_thread = threading.Thread(target=_issue_movement, daemon=True)
    input_thread.start()
    assert first_entity_staged.wait(timeout=1.0)
    # Staging must not mutate the live world map before the publication point.
    assert world.entities == {}
    assert world.encounter_generation == 0

    scene_thread = threading.Thread(target=_read_scene, daemon=True)
    scene_thread.start()
    time.sleep(0.05)
    assert scene_thread.is_alive(), "provider escaped while encounter transaction was intentionally incomplete"

    allow_publication_to_finish.set()
    input_thread.join(timeout=2.0)
    scene_thread.join(timeout=2.0)
    assert not input_thread.is_alive()
    assert not scene_thread.is_alive()
    assert input_error == []
    assert scene_error == []

    started = next(item for item in world.world_event_log if item.get("event") == "encounter_started")
    expected_enemy_count = int(started["entity_count"])
    scene = dict(scene_result.get("scene_state", {}) or {})
    observed_enemy_count = sum(1 for item in list(scene.get("entities", []) or []) if item.get("role") == "enemy")
    assert expected_enemy_count >= 1
    assert observed_enemy_count == expected_enemy_count


def test_layer6q_owner_peek_observes_issued_world_changes_without_synthesizing_frames() -> None:
    world = DynamicEncounterWorld(family=FAMILY_INTERRUPT, seed=61001)
    before = dict(world.provider()["scene_state"])
    frame_count = len(world.scene_records)

    # A release with no world effect cannot manufacture a new observation.
    world.apply_input(SimpleNamespace(action="key_up", key="d", metadata={}))
    assert world.peek_latest_scene_state()["frame_id"] == before["frame_id"]
    assert len(world.scene_records) == frame_count

    # The real synthetic issue primitive changes the world and its Owner
    # publishes that change before a subsequent read-only hold probe.
    world.apply_input(SimpleNamespace(action="key_down", key="d", metadata={}))
    latest = world.peek_latest_scene_state()
    assert latest["frame_id"] != before["frame_id"]
    assert latest["player"]["position"]["x"] > before["player"]["position"]["x"]
    assert any(
        entity.get("role") == "enemy" and entity.get("visible") is True
        and int(entity.get("intent_priority", 0)) > 30
        for entity in latest["entities"]
    )
    assert len(world.scene_records) == frame_count + 1

    # Peeking is not capture; multiple reads must not create a newer frame.
    assert world.peek_latest_scene_state()["frame_id"] == latest["frame_id"]
    assert len(world.scene_records) == frame_count + 1


def test_layer6q_examiner_input_backend_honors_exact_preissue_final_admission_before_world_effect() -> None:
    """The synthetic backend must obey the same last-boundary guard as real input.

    A fake backend that ignores ``request.dispatch_final_admission`` can issue an
    action after a newer SceneState has already made a hard preemption mandatory.
    That is examiner drift, not a product arbitration failure.
    """

    world = DynamicEncounterWorld(family=FAMILY_INTERRUPT, seed=61001)
    service = ArenaInputService(world)
    callback_calls: list[float] = []

    def _reject(issue_boundary: float) -> dict[str, object]:
        callback_calls.append(issue_boundary)
        return {
            "ok": True,
            "admitted": False,
            "outcome": "cancelled_before_issue",
            "reason": "higher_priority_candidate_available_at_issue",
        }

    request = InputRequest(
        action="key_down",
        backend="bound_foreground_pyautogui",
        key="d",
        hwnd=6062,
        window_title="Layer6Q",
        metadata={},
        dispatch_final_admission=_reject,
    )
    before_x = world.player_x
    result = service.execute(request)

    assert callback_calls
    assert result.ok is False
    assert "OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:higher_priority_candidate_available_at_issue" in result.error
    assert world.player_x == before_x
    assert world.e1_started is False
    assert world.action_records == []
    assert request.metadata["input_not_issued"] is True
    assert request.metadata["dispatch_cancelled_before_issue"] is True
    assert request.metadata["output_dispatch_final_admission"]["admitted"] is False




def test_layer6q_examiner_bound_target_context_is_thread_scoped_across_concurrent_prechecks() -> None:
    """Concurrent target prechecks must not tear another task's binding.

    Reproduce the dangerous shape deterministically: task A prechecks the
    highest-priority enemy, task B then prechecks a different lower-priority
    enemy, and task A issues its attack afterwards.  A process-global pending
    target makes A hit B (effect_applied=True but dispatch_legal=False), which
    looks exactly like a product wrong-target dispatch to the private oracle.
    """

    world = DynamicEncounterWorld(family=FAMILY_INTERRUPT, seed=61001)
    with world._world_state_lock:
        world._start_encounter(1)
        ranked = sorted(world.entities.values(), key=lambda item: -int(item.intent_priority))
    assert len(ranked) >= 2
    selected = ranked[0]
    unrelated = ranked[-1]
    assert selected.intent_priority > unrelated.intent_priority

    def _binding(entity) -> dict[str, object]:  # type: ignore[no-untyped-def]
        return {
            "schema_version": "semantic_action_target_binding_v0_1",
            "target_identity": entity.track_id,
            "entity_id": entity.entity_id,
            "track_id": entity.track_id,
            "semantic_kind": "combat",
            "entity_role": "enemy",
            "coordinate_space": "window_client",
            "position": {"x": entity.position_x, "y": 100.0},
            "frame_id": f"frame:{entity.entity_id}",
        }

    a_prechecked = threading.Event()
    b_prechecked = threading.Event()
    errors: list[BaseException] = []

    def _targeted_controller_thread() -> None:
        try:
            world.provider(
                phase="controller_precheck",
                envelope={"payload": {"semantic_action": "attack", "bound_target": _binding(selected)}},
            )
            a_prechecked.set()
            assert b_prechecked.wait(timeout=2.0)
            world.apply_input(
                SimpleNamespace(
                    action="key_press",
                    key="j",
                    metadata={"semantic_action": "attack"},
                )
            )
        except BaseException as exc:  # pragma: no cover - diagnostic propagation
            errors.append(exc)

    def _unrelated_controller_thread() -> None:
        try:
            assert a_prechecked.wait(timeout=2.0)
            world.provider(
                phase="controller_precheck",
                envelope={"payload": {"semantic_action": "attack", "bound_target": _binding(unrelated)}},
            )
            b_prechecked.set()
        except BaseException as exc:  # pragma: no cover - diagnostic propagation
            errors.append(exc)

    thread_a = threading.Thread(target=_targeted_controller_thread, daemon=True)
    thread_b = threading.Thread(target=_unrelated_controller_thread, daemon=True)
    thread_a.start()
    thread_b.start()
    thread_a.join(timeout=3.0)
    thread_b.join(timeout=3.0)

    assert not thread_a.is_alive()
    assert not thread_b.is_alive()
    assert errors == []
    assert world.action_records
    record = world.action_records[-1]
    # The global diagnostic slot may now show task B; task A's effect must still
    # use task A's own synchronous controller context.
    assert world.pending_bound_target.get("target_identity") == unrelated.track_id
    assert record.semantic_action == "attack"
    assert record.target_identity == selected.track_id
    assert record.target_entity_id == selected.entity_id
    assert record.dispatch_legal is True
    assert record.effect_applied is True
    assert world.entities[selected.entity_id].hp == 0
    assert world.entities[unrelated.entity_id].hp > 0


def test_layer6q_examiner_exact_issue_admission_and_world_effect_share_one_transaction() -> None:
    """Another examiner input cannot mutate the world inside check/use gap."""

    world = DynamicEncounterWorld(family=FAMILY_INTERRUPT, seed=61001)
    service = ArenaInputService(world)
    admission_entered = threading.Event()
    mutation_attempted = threading.Event()
    mutation_done = threading.Event()
    errors: list[BaseException] = []

    def _admit(_issue_boundary: float) -> dict[str, object]:
        admission_entered.set()
        assert mutation_attempted.wait(timeout=2.0)
        # The mutator has reached world.apply_input(), but must remain blocked
        # until this admitted request has crossed the synthetic issue boundary.
        time.sleep(0.05)
        assert mutation_done.is_set() is False
        return {"ok": True, "admitted": True, "outcome": "admitted", "reason": "ok"}

    def _mutate_world() -> None:
        try:
            assert admission_entered.wait(timeout=2.0)
            mutation_attempted.set()
            world.apply_input(SimpleNamespace(action="key_down", key="d", metadata={}))
            mutation_done.set()
        except BaseException as exc:  # pragma: no cover - diagnostic propagation
            errors.append(exc)

    mutator = threading.Thread(target=_mutate_world, daemon=True)
    mutator.start()
    result = service.execute(
        InputRequest(
            action="key_down",
            backend="bound_foreground_pyautogui",
            key="a",
            hwnd=6062,
            window_title="Layer6Q",
            metadata={},
            dispatch_final_admission=_admit,
        )
    )
    mutator.join(timeout=3.0)

    assert result.ok is True
    assert not mutator.is_alive()
    assert errors == []
    assert mutation_done.is_set() is True
    assert [record.key for record in world.action_records[:2]] == ["a", "d"]



def test_layer6q_identity_gate_deadline_allowance_preserves_seeded_soft_ranking() -> None:
    strict = DynamicEncounterWorld(family=FAMILY_IDENTITY, seed=62001, deadline_slack_ms=0)
    gated = DynamicEncounterWorld(
        family=FAMILY_IDENTITY,
        seed=62001,
        deadline_slack_ms=IDENTITY_GATE_DEADLINE_SLACK_MS,
    )
    with strict._world_state_lock:
        strict._start_encounter(1)
    with gated._world_state_lock:
        gated._start_encounter(1)

    strict_rows = sorted(strict.entities.values(), key=lambda item: item.entity_id)
    gated_rows = sorted(gated.entities.values(), key=lambda item: item.entity_id)
    assert len(strict_rows) == len(gated_rows)
    assert [item.entity_id for item in strict_rows] == [item.entity_id for item in gated_rows]
    assert [item.track_id for item in strict_rows] == [item.track_id for item in gated_rows]
    assert [item.intent_priority for item in strict_rows] == [item.intent_priority for item in gated_rows]
    assert [item.intent_utility for item in strict_rows] == [item.intent_utility for item in gated_rows]
    assert [item.confidence for item in strict_rows] == [item.confidence for item in gated_rows]
    assert [
        gated_item.deadline_offset_ms - strict_item.deadline_offset_ms
        for strict_item, gated_item in zip(strict_rows, gated_rows)
    ] == [IDENTITY_GATE_DEADLINE_SLACK_MS] * len(strict_rows)
    assert strict._best_legal_target() is not None
    assert gated._best_legal_target() is not None
    assert strict._best_legal_target().track_id == gated._best_legal_target().track_id


def test_layer6q_private_oracle_keys_are_rejected_recursively() -> None:
    assert_no_oracle_fields({
        "frame_id": "f:1",
        "entities": [{"entity_id": "e:1", "role": "enemy", "visible": True}],
        "facts": {"danger": False},
    })
    with pytest.raises(AssertionError):
        assert_no_oracle_fields({"entities": [{"entity_id": "e:1", "expected_target": "e:1"}]})
    with pytest.raises(AssertionError):
        assert_no_oracle_fields({"benchmark_oracle": {"seed": 123}})


def test_layer6q_interrupt_heavy_family_default_seeds_close_two_encounters_with_real_hard_preemption(
    interrupt_reports: list[dict],
) -> None:
    assert len(interrupt_reports) == len(DEFAULT_SEEDS[FAMILY_INTERRUPT])
    for report in interrupt_reports:
        assert report["success"] is True, report
        assert report["receipt_ok"] is True
        assert report["unique_runner"] is True
        assert report["second_runner"] is False
        _assert_zero_correctness(report)
        metrics = report["metrics"]
        world = report["world_summary"]
        assert metrics["encounter_generation_count"] == 2
        assert metrics["hard_preemption_count"] >= 3, (report["seed"], report.get("controller_trace_reason_counts", {}))
        assert metrics["controller_switch_count"] >= 4
        assert world["e1_completed"] is True
        assert world["e2_completed"] is True
        assert world["danger_triggered"] is True
        assert world["danger_cleared"] is True
        assert world["player_x"] >= world["target_x"] - 72.0
        assert "dodge" in world["semantic_actions"]
        assert sum(1 for item in world["semantic_actions"] if item == "attack") >= 2
        assert sum(1 for item in world["semantic_actions"] if item == "interact") == 2


def test_layer6q_identity_heavy_family_proves_soft_ranking_temporary_loss_and_recycled_identity_without_wrong_dispatch(
    identity_reports: list[dict],
) -> None:
    for report in identity_reports:
        assert report["success"] is True, report
        _assert_zero_correctness(report)
        metrics = report["metrics"]
        world = report["world_summary"]
        assert metrics["encounter_generation_count"] == 2
        assert metrics["hard_preemption_count"] >= 3, (report["seed"], report.get("controller_trace_reason_counts", {}))

        rankings = world["oracle_rank_snapshots"]
        assert rankings["1"]
        assert world["selected_target_history"]
        # The first choice follows normal soft ranking.  Once that target is
        # temporarily lost, an equal-priority replacement may continue without
        # being misclassified as a mandatory hard preemption.
        assert world["selected_target_history"][0] == rankings["1"][0]["track_id"]
        events = world["world_events"]
        assert any(item["event"] == "temporary_loss_triggered_by_selected_target" for item in events)
        assert any(item["event"] == "temporary_loss_returned" for item in events)
        assert any(item["event"] == "post_action_replacement_trap_presented" for item in events)

        g1_tracks = set(world["generation_track_ids"]["1"])
        g2_tracks = set(world["generation_track_ids"]["2"])
        assert len(g1_tracks & g2_tracks) >= 2
        # Recycled track IDs belong to fresh E2 entity IDs and cannot inherit
        # E1 completion. The zero cross-encounter leak metric is the product proof.
        assert metrics["cross_encounter_state_leak_count"] == 0


def test_layer6q_both_families_use_the_same_saved_blueprint_contract_and_never_claim_visual_closure(
    interrupt_reports: list[dict],
    identity_reports: list[dict],
) -> None:
    reports = interrupt_reports + identity_reports
    assert {item["family"] for item in reports} == set(SUPPORTED_FAMILIES)
    assert all(item["receipt_ok"] for item in reports)
    assert all(item["unique_runner"] for item in reports)
    assert all(not item["second_runner"] for item in reports)
    assert all(item["terminal_reason"] == "canonical_product_run_completed" for item in reports)

    source = (ROOT / "tools" / "layer6q_dynamic_encounter_arena.py").read_text(encoding="utf-8")
    assert '"observation_surface": "structured_scene_state"' in source
    assert '"structured_rc1_is_visual_closure": False' in source


def test_layer6q_candidate_scale_2_to_32_is_measured_without_inventing_a_global_budget() -> None:
    rows = candidate_scale_probe(CANDIDATE_SCALES)
    assert [row["entity_count"] for row in rows] == list(CANDIDATE_SCALES)
    assert [row["candidate_count"] for row in rows] == [scale + 1 for scale in CANDIDATE_SCALES]
    assert all(row["ok"] is True for row in rows)
    assert all(row["elapsed_ms"] >= 0.0 for row in rows)

    blueprint_text = PROJECT.read_text(encoding="utf-8")
    assert "max_candidate_count" not in blueprint_text
    assert "candidate_budget" not in blueprint_text


def test_layer6q_failure_attribution_vocabulary_is_concrete_and_no_overall_fail_bucket_exists() -> None:
    required = {
        "PERCEPTION_FAILURE",
        "IDENTITY_FAILURE",
        "FRESHNESS_FAILURE",
        "CANDIDATE_FAILURE",
        "ARBITRATION_FAILURE",
        "ADMISSION_FAILURE",
        "PREEMPTION_FAILURE",
        "CONTROLLER_FAILURE",
        "VERIFICATION_FAILURE",
        "ENCOUNTER_STATE_FAILURE",
        "INPUT_OWNERSHIP_FAILURE",
        "TIMEOUT",
        "PERFORMANCE_BUDGET_FAILURE",
        "BENCHMARK_INFRA_FAILURE",
    }
    assert FAILURE_CATEGORIES == required
    assert "OVERALL_FAIL" not in FAILURE_CATEGORIES


def test_layer6q_seed_is_deterministic_at_scenario_grammar_level() -> None:
    # This contract is about seeded scenario-grammar determinism, not host
    # scheduler cadence. Give both runs the same bounded identity-gate allowance;
    # the common additive offset preserves ranking while avoiding host-load expiry.
    first = run_seed(
        family=FAMILY_IDENTITY,
        seed=62991,
        deadline_slack_ms=IDENTITY_GATE_DEADLINE_SLACK_MS,
    )
    second = run_seed(
        family=FAMILY_IDENTITY,
        seed=62991,
        deadline_slack_ms=IDENTITY_GATE_DEADLINE_SLACK_MS,
    )
    assert first["success"] is True, first
    assert second["success"] is True, second
    # Timing/frame counts and continuous-move pulse counts may differ. Seeded
    # scenario generation and exact target-bearing world effects must reproduce.
    def normalized_rankings(report: dict) -> dict[str, list[tuple]]:
        return {
            generation: [
                (
                    item["entity_id"],
                    item["track_id"],
                    item["priority"],
                    item["utility"],
                    item["confidence"],
                )
                for item in rows
            ]
            for generation, rows in report["world_summary"]["oracle_rank_snapshots"].items()
        }

    assert normalized_rankings(first) == normalized_rankings(second)
    assert first["world_summary"]["generation_track_ids"] == second["world_summary"]["generation_track_ids"]

    # Runner-managed continuous movement and fresh-scene arbitration are
    # asynchronous. The identity-heavy fixture also deliberately creates a
    # temporary-loss window for the top-ranked target. Two legal runs may
    # therefore defeat the same seeded enemies in a different order while still
    # preserving every exact-target and verification guarantee. Scenario-grammar
    # determinism owns the generated world and the multiset of exact target-bearing
    # effects, not their scheduler-dependent order.
    def target_effect_multiset(report: dict) -> list[tuple]:
        return sorted(
            (
                row["semantic_action"],
                row["encounter_generation"],
                row["target_entity_id"],
                row["target_identity"],
            )
            for row in report["action_records"]
            if row["semantic_action"] in {"attack", "interact"} and row["effect_applied"] is True
        )

    assert target_effect_multiset(first) == target_effect_multiset(second)
