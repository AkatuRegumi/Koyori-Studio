"""Phase 2C tests: bounded controller_params variants + StrategyMemory RL loop."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from automation_studio.action_effect_verification import canonical_result_verification
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Resource,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
)
from automation_studio.controller_product import ControllerProductError
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.strategy_memory import VerifiedStrategyMemoryStore
from automation_studio.strategy_memory_repository import DurableStrategyRepository
from tests.test_continuous_move_to_2d import planar_plan
from tests.test_moveto_relative_camera_coordinates import FollowCameraPlanarWorld
from tests.test_random_target_moveto_acceptance import PaintedProduct, app, fixture_plan
from tests.test_world_space_navigation import setup as setup_world
from tools.random_target_tracking_host import World

ROOT = Path(__file__).resolve().parents[1]


class _FixedLaneWorld(World):
    """Deterministic external 1D RGB world with fixed start/target coordinates."""

    def __init__(self, *, speed: float = 520.0):
        super().__init__(rounds=1, width=900, height=420)
        self.speed = float(speed)
        self.y = 231.0

    def _new_target(self, now):
        self.player_x = 120.0
        self.target_x = 460.0
        self.current = dict(
            round=len(self.rounds) + 1,
            started_at=now,
            initial_distance=abs(self.target_x - self.player_x),
            target_side="right",
            collision=False,
            overshoot=False,
            key_downs=0,
            key_ups=0,
            direction_changes=0,
        )
        self.previous_direction = ""
        self.hit_time = None


class _StrategyPaintedProduct(PaintedProduct):
    """Real PaintedProduct wired to a durable StrategyMemory repository."""

    def __init__(self, world, repository_path: Path):
        super().__init__(world)
        self._strategy_memory_store = VerifiedStrategyMemoryStore(
            durable_repository=DurableStrategyRepository(repository_path)
        )


def _saved_moveto_strategy_blueprint(
    folder: Path,
    *,
    max_ticks: int = 10,
    base_path: Path | None = None,
    scope: str = "saved_blueprint:moveto_controller_rl:v1",
    target_mode: str = "action_target",
    movement_plane: str = "horizontal",
    require_entity_evidence: bool = False,
    coordinate_space: str = "window_client",
    target_point: tuple[float, float] = (460.0, 231.0),
    default_candidate_ttl_ms: int = 1500,
    minimum_progress: float = 1.0,
    variant_a_ctrl: dict | None = None,
    variant_b_ctrl: dict | None = None,
    extra_danger_rule: bool = False,
    out_path: Path | None = None,
) -> tuple[Path, str]:
    resolved_base = base_path or fixture_plan(folder / "_base", 1)
    bp = load_blueprint_v2(resolved_base)
    bp.name = "MoveTo Strategy Variant Learning Loop"
    bp.meta["strategy_memory_scope_id"] = scope

    # Keep all capture/input/temporal/model resource nodes & resource edges; drop
    # legacy direct-control edges and terminal stubs that conflict with the RL graph.
    drop_node_ids = {"done", "failed", "between_rounds", "after_arrival", "action_failed"}
    bp.nodes = [n for n in bp.nodes if n.id not in drop_node_ids]
    keep_node_ids = {n.id for n in bp.nodes}
    bp.edges = [
        e
        for e in bp.edges
        if e.src_node in keep_node_ids
        and e.dst_node in keep_node_ids
        and not (e.src_node == "check" and e.src_port == "true")
        and not (e.src_node == "check" and e.src_port == "false")
        and not (e.src_node == "check" and e.src_port == "failure")
        and not (e.src_node == "move")
        and not (e.src_node == "round_gate" and e.dst_node == "move")
    ]

    move_node = next(n for n in bp.nodes if n.id == "move")
    move_node.params.update(
        target_mode=target_mode,
        movement_plane=movement_plane,
        require_entity_evidence=bool(require_entity_evidence),
        max_ticks=int(max_ticks),
        max_duration_ms=15000,
        minimum_progress=float(minimum_progress),
        stuck_tick_limit=3,
        stop_radius=18.0,
        pulse_ms=70,
        axis_deadzone=6.0 if movement_plane == "horizontal" else float(move_node.params.get("axis_deadzone", 6.0)),
    )
    next(n for n in bp.nodes if n.id == "round_gate").params.update(
        max_cycles=1, max_dispatches=64
    )

    strategy_ctx_base = {
        "schema": "strategy_decision_context_v0_1",
        "memory_scope_id": scope,
        "strategy_set_revision": "moveto-variants:v1",
        "approved_strategy_ids": ["variant_short_pulse", "variant_full_pulse"],
        "scope_source": {
            "kind": "saved_blueprint",
            "source_id": "moveto.controller.rl",
            "revision": "1",
        },
    }
    utility_policy = {
        "policy_id": "strategy.utility.moveto.rl",
        "max_abs_delta": 25,
        "min_verified_episodes": 1,
        "evidence_saturation_episodes": 1,
        "state_bias": 0,
    }
    ctrl_a = dict(variant_a_ctrl or {"pulse_ms": 24, "stop_radius": 18.0, "axis_deadzone": 4.0})
    ctrl_b = dict(variant_b_ctrl or {"pulse_ms": 75, "stop_radius": 24.0, "axis_deadzone": 6.0})
    rules = [
        {
            "rule_id": "variant_short_pulse",
            "conditions": [{"path": "navigation.control_readiness.ok", "operator": "truthy"}],
            "candidate": {
                "intent_kind": "semantic.move_to",
                "semantic_kind": "navigation",
                "priority": 30,
                "utility": 50,
                "dedupe_key": "moveto:variant_short_pulse",
                "target_ref": {
                    "position": {"x": float(target_point[0]), "y": float(target_point[1])},
                    "coordinate_space": coordinate_space,
                },
                "payload": {"controller_params": ctrl_a},
                "strategy_decision_context": {**strategy_ctx_base, "strategy_id": "variant_short_pulse"},
                "strategy_utility_policy": dict(utility_policy),
            },
        },
        {
            "rule_id": "variant_full_pulse",
            "conditions": [{"path": "navigation.control_readiness.ok", "operator": "truthy"}],
            "candidate": {
                "intent_kind": "semantic.move_to",
                "semantic_kind": "navigation",
                "priority": 30,
                "utility": 40,
                "dedupe_key": "moveto:variant_full_pulse",
                "target_ref": {
                    "position": {"x": float(target_point[0]), "y": float(target_point[1])},
                    "coordinate_space": coordinate_space,
                },
                "payload": {"controller_params": ctrl_b},
                "strategy_decision_context": {**strategy_ctx_base, "strategy_id": "variant_full_pulse"},
                "strategy_utility_policy": dict(utility_policy),
            },
        },
    ]
    if extra_danger_rule:
        rules.append(
            {
                "rule_id": "danger_preempt",
                "conditions": [{"path": "facts.danger", "operator": "truthy"}],
                "candidate": {
                    "intent_kind": "semantic.evade",
                    "semantic_kind": "safety",
                    "priority": 100,
                    "utility": 0,
                    "dedupe_key": "moveto:danger_preempt",
                    "payload": {"semantic_action": "interact"},
                },
            }
        )
    bp.resources.extend(
        [
            BlueprintV2Resource(
                id="behavior_moveto_rl",
                resource_type="behavior_profile",
                name="MoveTo parameterized variants",
                value={
                    "schema_version": "behavior_profile_v0_1",
                    "profile_id": "behavior:moveto_rl",
                    "display_name": "MoveTo RL Variants",
                    "scope": {},
                    "default_candidate_ttl_ms": int(default_candidate_ttl_ms),
                    "candidate_rules": rules,
                },
            ),
            BlueprintV2Resource(
                id="decision_stack_moveto_rl",
                resource_type="decision_profile_stack",
                name="MoveTo RL decision stack",
                value={
                    "schema_version": "decision_profile_stack_v0_1",
                    "stack_id": "decision_profile_stack:moveto_rl",
                    "display_name": "MoveTo RL Stack",
                    "scope": {},
                    "selection_mode": "most_specific_per_kind",
                    "profile_bindings": [
                        {
                            "binding_id": "behavior:moveto_rl",
                            "profile_kind": "behavior_profile",
                            "profile_resource_id": "behavior_moveto_rl",
                            "scope": {},
                            "priority": 10,
                            "enabled": True,
                        }
                    ],
                },
            ),
        ]
    )

    bp.nodes.extend(
        [
            BlueprintV2Node(
                id="behavior_resource",
                spec="resource.behavior_profile",
                title="Behavior Resource",
                params={"resource_id": "behavior_moveto_rl"},
            ),
            BlueprintV2Node(
                id="stack_resource",
                spec="resource.decision_profile_stack",
                title="Decision Stack Resource",
                params={"resource_id": "decision_stack_moveto_rl"},
            ),
            BlueprintV2Node(
                id="strategy_policy",
                spec="resource.strategy_optimization_policy",
                title="Strategy Optimization Policy",
                params={
                    "schema": "strategy_optimization_policy_v0_1",
                    "policy_id": "strategy.utility.moveto.rl",
                    "min_verified_episodes": 1,
                    "minimum_stable_window_ms": 0,
                    "max_history_per_signature": 64,
                    "reliability_first": True,
                    "reject_user_correction": True,
                    "require_downstream_consumption": True,
                    "require_binding_verified": True,
                    "cas_commit_required": True,
                    "bounded_promotion_demotion": True,
                    "recent_window_size": 4,
                    "promotion_min_recent_successes": 2,
                    "promotion_recent_reliability_floor": 0.75,
                    "demotion_consecutive_failures": 2,
                    "rehabilitation_consecutive_successes": 2,
                },
            ),
            BlueprintV2Node(
                id="decision_stack",
                spec="orchestrator.contextual_decision_profile_stack",
                title="Evaluate MoveTo Variants",
                params={},
            ),
            BlueprintV2Node(
                id="arbiter",
                spec="orchestrator.intent_arbiter",
                title="Arbitrate MoveTo Variant",
                params={},
            ),
            BlueprintV2Node(
                id="admission",
                spec="orchestrator.intent_dispatch_admission",
                title="Admit MoveTo ActionTarget",
                params={
                    "require_latest_priority_revalidation": True,
                    "max_source_frame_age_ms": 0.0,
                    "max_issue_source_frame_age_ms": 0.0,
                    "max_revalidated_source_frame_age_ms": 0.0,
                    "max_scene_observation_age_ms": 0.0,
                    "max_target_revalidation_delta_px": 2.0,
                },
            ),
            BlueprintV2Node(
                id="commit_candidate_episode",
                spec="strategy.commit_candidate_dispatch_episode",
                title="Stage Episode Attribution",
                params={},
            ),
            BlueprintV2Node(
                id="confirm_candidate_commit",
                spec="strategy.confirm_memory_commit",
                title="Confirm Durable Commit",
                params={},
            ),
            BlueprintV2Node(
                id="learned_done",
                spec="core.log",
                title="Learned MoveTo Complete",
                params={"message": "MoveTo strategy episode committed"},
            ),
            BlueprintV2Node(
                id="failed",
                spec="core.fail",
                title="MoveTo Precheck Failed",
                params={"reason": "MOVETO_STRATEGY_PRECHECK_FAILED"},
            ),
            BlueprintV2Node(
                id="commit_failed",
                spec="core.fail",
                title="Strategy Commit Rejected",
                params={"reason": "MOVETO_STRATEGY_COMMIT_REJECTED"},
            ),
        ]
    )

    bp.edges.extend(
        [
            BlueprintV2Edge(id="e_check_stack", kind="exec", src_node="check", src_port="true", dst_node="decision_stack", dst_port="exec_in"),
            BlueprintV2Edge(id="e_check_fail", kind="exec", src_node="check", src_port="false", dst_node="failed", dst_port="exec_in"),
            BlueprintV2Edge(id="e_stack_arbiter", kind="exec", src_node="decision_stack", src_port="success", dst_node="arbiter", dst_port="exec_in"),
            BlueprintV2Edge(id="e_stack_fail", kind="exec", src_node="decision_stack", src_port="failure", dst_node="failed", dst_port="exec_in"),
            BlueprintV2Edge(id="e_arbiter_admit", kind="exec", src_node="arbiter", src_port="selected", dst_node="admission", dst_port="exec_in"),
            BlueprintV2Edge(id="e_arbiter_kept", kind="exec", src_node="arbiter", src_port="kept_active", dst_node="admission", dst_port="exec_in"),
            BlueprintV2Edge(id="e_arbiter_none", kind="exec", src_node="arbiter", src_port="no_candidate", dst_node="failed", dst_port="exec_in"),
            BlueprintV2Edge(id="e_arbiter_fail", kind="exec", src_node="arbiter", src_port="failure", dst_node="failed", dst_port="exec_in"),
            BlueprintV2Edge(id="e_admit_move", kind="exec", src_node="admission", src_port="admitted", dst_node="move", dst_port="exec_in"),
            BlueprintV2Edge(id="e_admit_reject", kind="exec", src_node="admission", src_port="rejected", dst_node="failed", dst_port="exec_in"),
            BlueprintV2Edge(id="e_admit_fail", kind="exec", src_node="admission", src_port="failure", dst_node="failed", dst_port="exec_in"),
            BlueprintV2Edge(id="e_move_ok_commit", kind="exec", src_node="move", src_port="success", dst_node="commit_candidate_episode", dst_port="exec_in"),
            BlueprintV2Edge(id="e_move_fail_commit", kind="exec", src_node="move", src_port="failure", dst_node="commit_candidate_episode", dst_port="exec_in"),
            BlueprintV2Edge(id="e_move_cancel", kind="exec", src_node="move", src_port="cancelled", dst_node="cancelled", dst_port="exec_in"),
            BlueprintV2Edge(id="e_move_timeout", kind="exec", src_node="move", src_port="timeout", dst_node="timeout", dst_port="exec_in"),
            BlueprintV2Edge(id="e_commit_confirm", kind="exec", src_node="commit_candidate_episode", src_port="success", dst_node="confirm_candidate_commit", dst_port="exec_in"),
            BlueprintV2Edge(id="e_commit_fail", kind="exec", src_node="commit_candidate_episode", src_port="failure", dst_node="commit_failed", dst_port="exec_in"),
            BlueprintV2Edge(id="e_confirm_done", kind="exec", src_node="confirm_candidate_commit", src_port="success", dst_node="learned_done", dst_port="exec_in"),
            BlueprintV2Edge(id="e_confirm_fail", kind="exec", src_node="confirm_candidate_commit", src_port="failure", dst_node="commit_failed", dst_port="exec_in"),
            # Resource & Data bindings
            BlueprintV2Edge(id="d_scene_stack", kind="data", src_node="observe", src_port="scene_state", dst_node="decision_stack", dst_port="scene_state"),
            BlueprintV2Edge(id="r_stack", kind="resource", src_node="stack_resource", src_port="decision_profile_stack", dst_node="decision_stack", dst_port="decision_profile_stack"),
            BlueprintV2Edge(id="d_cands_arb", kind="data", src_node="decision_stack", src_port="candidates", dst_node="arbiter", dst_port="candidates"),
            BlueprintV2Edge(id="d_fresh_arb", kind="data", src_node="decision_stack", src_port="scene_fresh", dst_node="arbiter", dst_port="scene_fresh"),
            BlueprintV2Edge(id="d_scene_arb", kind="data", src_node="observe", src_port="scene_state", dst_node="arbiter", dst_port="scene_state"),
            BlueprintV2Edge(id="d_intent_admit", kind="data", src_node="arbiter", src_port="active_intent", dst_node="admission", dst_port="active_intent"),
            BlueprintV2Edge(id="d_rev_admit", kind="data", src_node="arbiter", src_port="arbitration_revision", dst_node="admission", dst_port="arbitration_revision"),
            BlueprintV2Edge(id="d_scene_admit", kind="data", src_node="observe", src_port="scene_state", dst_node="admission", dst_port="scene_state"),
            BlueprintV2Edge(id="d_ctx_admit", kind="data", src_node="decision_stack", src_port="revalidation_context", dst_node="admission", dst_port="decision_profile_revalidation_context"),
            BlueprintV2Edge(id="d_target_move", kind="data", src_node="admission", src_port="action_target", dst_node="move", dst_port="action_target"),
            BlueprintV2Edge(id="d_intent_commit", kind="data", src_node="arbiter", src_port="active_intent", dst_node="commit_candidate_episode", dst_port="active_intent"),
            BlueprintV2Edge(id="d_ev_commit", kind="data", src_node="move", src_port="strategy_dispatch_evidence", dst_node="commit_candidate_episode", dst_port="dispatch_evidence"),
            BlueprintV2Edge(id="r_policy_commit", kind="resource", src_node="strategy_policy", src_port="strategy_optimization_policy", dst_node="commit_candidate_episode", dst_port="optimization_policy"),
            BlueprintV2Edge(id="d_ep_confirm", kind="data", src_node="commit_candidate_episode", src_port="episode_receipt", dst_node="confirm_candidate_commit", dst_port="episode_receipt"),
            BlueprintV2Edge(id="d_cm_confirm", kind="data", src_node="commit_candidate_episode", src_port="commit_receipt", dst_node="confirm_candidate_commit", dst_port="commit_receipt"),
        ]
    )

    path = out_path or (folder / "moveto_strategy_learning.blueprint_v2.json")
    save_blueprint_v2(bp, path)
    compiled = compile_saved_blueprint_product(path)
    assert compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    return path, scope


def _run_service_once(path: Path, service, world, folder: Path, *, max_steps: int = 4000):
    host = ResidentApplicationHost(
        application_service=service,
        journal_path=folder / "journal.json",
        unresolved_work_path=folder / "unresolved.json",
        window_target_profile_path=folder / "window-target.json",
    )
    try:
        outcome = host.run(
            CanonicalApplicationRunRequest(
                project_path=path,
                execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
                operator_confirmed_real_input=True,
                max_steps=max_steps,
                run_timeout_ms=20000,
                skip_wait=False,
            ),
            detailed_view_projection=False,
        )
    finally:
        world.advance(time.monotonic())
        service.capture_provider.close()
    return outcome, world, service


def _run_once(path: Path, repo_path: Path, folder: Path, *, max_steps: int = 4000, world_factory=None):
    world = world_factory() if callable(world_factory) else _FixedLaneWorld(speed=520.0)
    service = _StrategyPaintedProduct(world, repo_path)
    return _run_service_once(path, service, world, folder, max_steps=max_steps)


def test_moveto_strategy_learning_shifts_variants_and_persists_across_subprocess(app, tmp_path):
    bp_path, scope = _saved_moveto_strategy_blueprint(tmp_path)
    repo_path = tmp_path / "strategy_memory.json"

    # Run 1: variant_short_pulse (base 50 > 40) selected, hits max_ticks cleanly -> REJECTED -> rev 1
    out1, world1, _ = _run_once(bp_path, repo_path, tmp_path / "run1")
    assert out1.receipt.ok, out1.receipt.error
    ctrl1 = out1.result.data_outputs["move"]["controller_result"]
    assert ctrl1["applied_controller_params"]["pulse_ms"] == 24
    assert ctrl1["reason"] == "CONTINUOUS_MOVE_TO_TICK_BUDGET_EXHAUSTED"
    assert ctrl1["terminal_causal_verification"]["outcome"] == "REJECTED"
    assert out1.receipt.semantic_verification["state"] == "REJECTED"
    repo_after_1 = DurableStrategyRepository(repo_path).load().state
    assert repo_after_1["revision"] == 1

    # Run 2: StrategyUtilityProjectionService penalized variant_short_pulse (-25 -> 25 < 40),
    # so variant_full_pulse (pulse_ms=75) is automatically chosen and arrives cleanly -> VERIFIED -> rev 2
    out2, world2, _ = _run_once(bp_path, repo_path, tmp_path / "run2")
    assert out2.receipt.ok, out2.receipt.error
    ctrl2 = out2.result.data_outputs["move"]["controller_result"]
    assert ctrl2["applied_controller_params"]["pulse_ms"] == 75
    assert ctrl2["reason"] == "continuous_move_to_arrived"
    assert ctrl2["terminal_causal_verification"]["outcome"] == "CONFIRMED"
    assert out2.receipt.semantic_verification["state"] == "VERIFIED"
    assert world2.current["collision"] is True
    repo_after_2 = DurableStrategyRepository(repo_path).load().state
    assert repo_after_2["revision"] == 2

    # Run 3: Cold subprocess reloads durable repository from disk and selects variant_full_pulse (+25 -> 65)
    script = f"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path({str(ROOT / 'tests')!r})))
from PySide6.QtWidgets import QApplication
from tests.test_moveto_strategy_learning_loop import _run_once

qt_app = QApplication.instance() or QApplication([])
out, world, _ = _run_once(Path({str(bp_path)!r}), Path({str(repo_path)!r}), Path({str(tmp_path / 'run3')!r}))
assert out.receipt.ok, out.receipt.error
ctrl = out.result.data_outputs["move"]["controller_result"]
arb = out.result.data_outputs["arbiter"]["active_intent"]
assert ctrl["applied_controller_params"]["pulse_ms"] == 75, ctrl
assert ctrl["reason"] == "continuous_move_to_arrived", ctrl
assert arb["memory_utility_delta"] == 25, arb
assert out.receipt.semantic_verification["state"] == "VERIFIED", out.receipt.semantic_verification
"""
    proc = subprocess.run(
        [sys.executable, "-B", "-c", script],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    repo_after_3 = DurableStrategyRepository(repo_path).load().state
    assert repo_after_3["revision"] == 3


@pytest.mark.parametrize("fault", ["cancel", "scene_lost", "dirty_release"])
def test_moveto_strategy_memory_never_commits_unverified_cancel_or_dirty_runs(app, tmp_path, fault):
    bp_path, scope = _saved_moveto_strategy_blueprint(tmp_path, max_ticks=10)
    repo_path = tmp_path / "strategy_memory.json"

    # Seed one verified episode so repository starts at revision=1 with real stored history.
    seed_out, _, _ = _run_once(bp_path, repo_path, tmp_path / "seed")
    assert seed_out.receipt.ok
    before_bytes = repo_path.read_text(encoding="utf-8")
    before_rev = json.loads(before_bytes)["revision"]
    assert before_rev == 1

    world = _FixedLaneWorld(speed=520.0)
    service = _StrategyPaintedProduct(world, repo_path)
    if fault == "dirty_release":
        orig_exec = service.input_service.execute

        def bad_release(req):
            res = orig_exec(req)
            if req.action == "key_up":
                from dataclasses import replace

                return replace(res, ok=False, error="simulated_dirty_release")
            return res

        service.input_service.execute = bad_release
    elif fault == "scene_lost":
        orig_cap = service.capture_provider.capture_frame

        def hide_after_first(**kwargs):
            if service.capture_provider.count >= 2:
                world.hidden_target = True
                # Move blue player off-screen so player observation becomes missing after pulse 1.
                world.player_x = -200.0
            return orig_cap(**kwargs)

        service.capture_provider.capture_frame = hide_after_first

    host = ResidentApplicationHost(
        application_service=service,
        journal_path=tmp_path / fault / "journal.json",
        unresolved_work_path=tmp_path / fault / "unresolved.json",
        window_target_profile_path=tmp_path / fault / "window-target.json",
    )
    if fault == "cancel":
        orig_exec = service.input_service.execute

        def cancel_on_down(req):
            res = orig_exec(req)
            if req.action == "key_down":
                host.cancel_run(f"fault-{fault}")
            return res

        service.input_service.execute = cancel_on_down

    try:
        outcome = host.run(
            CanonicalApplicationRunRequest(
                project_path=bp_path,
                execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
                operator_confirmed_real_input=True,
                max_steps=4000,
                run_timeout_ms=15000,
                skip_wait=False,
            ),
            detailed_view_projection=False,
        )
    finally:
        world.advance(time.monotonic())
        service.capture_provider.close()

    assert not outcome.receipt.ok
    ctrl = outcome.result.data_outputs["move"]["controller_result"]
    assert ctrl["terminal_causal_verification"] == {}
    assert canonical_result_verification(outcome.result, run_id=outcome.run_id)[0] == "UNVERIFIED"
    assert outcome.receipt.semantic_verification["state"] == "UNVERIFIED"
    after_bytes = repo_path.read_text(encoding="utf-8")
    assert json.loads(after_bytes)["revision"] == before_rev


def test_moveto_follow_camera_xy_strategy_learning_loop(app, tmp_path):
    """Follow-camera 2D XY in scene_path mode receives admission.action_target RL params & attribution."""
    base_path = planar_plan(tmp_path / "_planar", rounds=1)
    bp_path, _scope = _saved_moveto_strategy_blueprint(
        tmp_path,
        base_path=base_path,
        scope="saved_blueprint:moveto_follow_xy_rl:v1",
        target_mode="scene_path",
        movement_plane="xy",
        require_entity_evidence=True,
        coordinate_space="window_client",
        target_point=(0.0, 0.0),
        default_candidate_ttl_ms=15000,
        max_ticks=14,
        variant_a_ctrl={"pulse_ms": 22, "stop_radius": 16.0, "axis_deadzone": 4.0},
        variant_b_ctrl={"pulse_ms": 90, "stop_radius": 24.0, "axis_deadzone": 6.0},
        out_path=tmp_path / "follow_xy_rl.blueprint_v2.json",
    )
    repo_path = tmp_path / "follow_xy_memory.json"

    def make_follow():
        return FollowCameraPlanarWorld(rel_x=200.0, rel_y=-95.0)

    # Run 1: variant_short_pulse (pulse_ms=22) runs out of 14 ticks -> REJECTED -> rev 1
    out1, world1, svc1 = _run_once(
        bp_path, repo_path, tmp_path / "r1", world_factory=make_follow
    )
    assert out1.receipt.ok, out1.receipt.error
    ctrl1 = out1.result.data_outputs["move"]["controller_result"]
    assert ctrl1["target_mode"] == "scene_path"
    assert ctrl1["applied_controller_params"]["pulse_ms"] == 22
    assert ctrl1["final_admission_check_count"] >= 1
    assert ctrl1["reason"] == "CONTINUOUS_MOVE_TO_TICK_BUDGET_EXHAUSTED"
    assert ctrl1["terminal_causal_verification"]["outcome"] == "REJECTED"
    assert out1.receipt.semantic_verification["state"] == "REJECTED"
    assert DurableStrategyRepository(repo_path).load().state["revision"] == 1
    # Player stayed screen-centered throughout follow-camera moves (minor centroid shift near sprite overlap).
    for s in svc1.scenes:
        pos = s.get("player", {}).get("position")
        if isinstance(pos, dict):
            assert abs(float(pos["x"]) - world1.width / 2.0) <= 5.0
            assert abs(float(pos["y"]) - world1.height / 2.0) <= 5.0

    # Run 2: StrategyMemory automatically shifts to variant_full_pulse (pulse_ms=90) and converges in 2D!
    out2, world2, _ = _run_once(
        bp_path, repo_path, tmp_path / "r2", world_factory=make_follow
    )
    assert out2.receipt.ok, out2.receipt.error
    ctrl2 = out2.result.data_outputs["move"]["controller_result"]
    assert ctrl2["target_mode"] == "scene_path"
    assert ctrl2["movement_plane"] == "xy"
    assert ctrl2["applied_controller_params"]["pulse_ms"] == 90
    assert ctrl2["reason"] == "continuous_move_to_arrived"
    assert ctrl2["terminal_causal_verification"]["outcome"] == "CONFIRMED"
    assert out2.receipt.semantic_verification["state"] == "VERIFIED"
    assert world2.current["collision"] is True
    assert DurableStrategyRepository(repo_path).load().state["revision"] == 2


def test_moveto_world_space_strategy_learning_loop(app, tmp_path):
    """3D/world-space coordinates in scene_path mode compose cleanly with StrategyMemory RL."""
    repo_path = tmp_path / "world_strategy_memory.json"

    def run_world(idx: int):
        base_path, product, provider, world, _recorder = setup_world(tmp_path / f"w{idx}", 0)
        try:
            bp_path, _ = _saved_moveto_strategy_blueprint(
                tmp_path / f"w{idx}",
                base_path=base_path,
                scope="saved_blueprint:moveto_world_rl:v1",
                target_mode="scene_path",
                movement_plane="xy",
                require_entity_evidence=True,
                coordinate_space="world",
                target_point=(1055.0, -470.0),
                default_candidate_ttl_ms=15000,
                minimum_progress=0.1,
                max_ticks=12,
                variant_a_ctrl={"pulse_ms": 20, "stop_radius": 3.0, "axis_deadzone": 0.5},
                variant_b_ctrl={"pulse_ms": 80, "stop_radius": 12.0, "axis_deadzone": 2.0},
                out_path=base_path,
            )
            product._strategy_memory_store = VerifiedStrategyMemoryStore(
                durable_repository=DurableStrategyRepository(repo_path)
            )
            return _run_service_once(bp_path, product, world, tmp_path / f"w_run{idx}")
        finally:
            provider.close()

    # Run 1: pulse_ms=20 stops short of target -> REJECTED -> rev 1
    out1, _, _ = run_world(1)
    assert out1.receipt.ok, out1.receipt.error
    ctrl1 = out1.result.data_outputs["move"]["controller_result"]
    assert ctrl1["target_mode"] == "scene_path"
    assert ctrl1["applied_controller_params"]["pulse_ms"] == 20
    assert ctrl1["reason"] == "CONTINUOUS_MOVE_TO_TICK_BUDGET_EXHAUSTED"
    assert out1.receipt.semantic_verification["state"] == "REJECTED"
    assert DurableStrategyRepository(repo_path).load().state["revision"] == 1

    # Run 2: shifts to pulse_ms=80, arrives cleanly in world space -> VERIFIED -> rev 2
    out2, world2, _ = run_world(2)
    assert out2.receipt.ok, out2.receipt.error
    ctrl2 = out2.result.data_outputs["move"]["controller_result"]
    assert ctrl2["applied_controller_params"]["pulse_ms"] == 80
    assert ctrl2["reason"] == "continuous_move_to_arrived"
    assert out2.receipt.semantic_verification["state"] == "VERIFIED"
    assert ((world2.target_x - world2.player_x) ** 2 + (world2.target_y - world2.player_y) ** 2) ** 0.5 <= 12.0
    assert DurableStrategyRepository(repo_path).load().state["revision"] == 2


def test_scene_path_with_untrusted_action_target_binding_rejected(app, tmp_path):
    base_path = planar_plan(tmp_path / "_planar_guard", rounds=1)
    bp = load_blueprint_v2(base_path)
    bp.nodes.append(
        BlueprintV2Node(
            id="spoof_target",
            spec="data.literal",
            title="Untrusted Target",
            params={
                "value": {
                    "schema_version": "action_target_v1",
                    "ok": True,
                    "x": 100.0,
                    "y": 100.0,
                    "coordinate_space": "window_client",
                }
            },
        )
    )
    bp.edges.append(
        BlueprintV2Edge(
            id="e_spoof_target",
            kind="data",
            src_node="spoof_target",
            src_port="value",
            dst_node="move",
            dst_port="action_target",
        )
    )
    spoof_path = tmp_path / "spoof_scene_path.blueprint_v2.json"
    save_blueprint_v2(bp, spoof_path)
    world = FollowCameraPlanarWorld(rel_x=150.0, rel_y=-60.0)
    service = PaintedProduct(world)
    try:
        outcome = service.run(
            CanonicalApplicationRunRequest(
                project_path=spoof_path,
                execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
                operator_confirmed_real_input=True,
                max_steps=500,
                run_timeout_ms=5000,
                skip_wait=False,
            ),
            detailed_view_projection=False,
        )
    finally:
        service.capture_provider.close()
    assert not outcome.receipt.ok
    assert "CONTINUOUS_MOVE_TO_ACTION_TARGET_MUST_COME_FROM_INTENT_ADMISSION" in outcome.receipt.error
