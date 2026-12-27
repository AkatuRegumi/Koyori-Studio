from dataclasses import replace
from pathlib import Path
import json

from PIL import Image
import pytest
from PySide6.QtWidgets import QFileDialog

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.bandit_parameter_tuning import (
    export_winning_bandit_variant, load_l2_bandit_arm_pool, run_bandit_parameter_trial, select_next_bandit_arm,
)
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.computer_use_action import ComputerUsePolicy, DesktopAction, WindowRule, compose_verified_desktop_blueprint
from automation_studio.l2_replay_variant_comparison import (
    blueprint_file_sha256, compare_replay_variants, generate_safe_tuning_variants, replay_variant_prescreen_reason,
)
from automation_studio.player1_physical_activity import Player1PhysicalActivityService
from automation_studio.strategy_decision_projection import derive_partitioned_memory_scope_id, project_contextual_bandit
from automation_studio.strategy_memory import (
    BANDIT_EPISODE_KIND, STRATEGY_EPISODE_SCHEMA, VerifiedStrategyMemoryStore, compute_verifiable_proxy_reward,
)
from automation_studio.strategy_memory_repository import DurableStrategyRepository
from automation_studio.ui_qt import main_window, runtime_worker
from automation_studio.ui_qt.dialogs import l2_replay_dialog
from dev_harness.recorded_desktop import CrossAppDesktop
from tests.test_b2_computer_use_workbench_ui import wait_until
from tests.test_blueprint_debug_navigation import app, isolated, shell  # noqa: F401
from tests.test_last_dance_ui_and_adventure_template import _record_adventure


def test_safe_generation_and_l2_prescreen_follow_saved_owners(tmp_path):
    dnf = Path("examples/dnf_universal_adventure_runner.blueprint_v2.json")
    before = dnf.read_bytes()
    config = generate_safe_tuning_variants(dnf, max_variants=8,
        health_summary={"metrics": {"move_branches": {"target_lost": 2}}})
    assert 1 <= len(config["variants"]) <= 8 and dnf.read_bytes() == before
    safe = {"pulse_ms", "stop_radius", "axis_deadzone", "unstick_max_attempts", "reacquire_timeout_ms",
            "hold_ms", "tap_hold_ms", "tap_gap_ms"}
    assert all(set(params) <= safe for row in config["variants"] for params in row.get("node_params", {}).values())
    assert all(set(row.get("action_pool_params", ())) <= {"weight_overrides", "enabled_action_ids"}
               for row in config["variants"])

    example = Path("examples/adventure_waypoints_pickup_unstick.blueprint_v2.json")
    project = load_blueprint_v2(example)
    source = tmp_path / example.name
    save_blueprint_v2(project, source)
    recorded = tmp_path / "frames"
    _record_adventure(recorded)
    output = tmp_path / "comparison"
    report = compare_replay_variants(source, recorded, {
        "same": {"node_params": {"move_door": {"stop_radius": project.node_map()["move_door"].params["stop_radius"]}}},
        "forbidden": {"node_params": {"move_door": {"max_duration_ms": 120000}}},
    }, output=output)
    baseline, same, forbidden = report["variants"]
    assert baseline["ok"] and baseline["minimap_hits"] > 0 and baseline["arrived"] > 0, baseline
    assert baseline["move_branches"] and baseline["target_lost"] == baseline["move_branches"].get("target_lost", 0)
    assert baseline["prescreen_verdict"] == same["prescreen_verdict"] == "admitted"
    assert same["blueprint_sha256"] == blueprint_file_sha256(same["blueprint"])
    assert forbidden["prescreen_reason"] == "compile_failed" and "PARAM_NOT_TUNABLE" in forbidden["error"]
    assert [row["id"] for row in report["admitted_variants"]] == ["baseline", "same"]
    assert replay_variant_prescreen_reason({**same, "target_lost": baseline["target_lost"] + 1}, baseline) == "target_lost_regressed"
    assert replay_variant_prescreen_reason({**same, "recognition_hits": baseline["recognition_hits"] - 1}, baseline) == "recognition_hits_regressed"
    assert replay_variant_prescreen_reason({**same, "repeat_equal": False}, baseline) == "repeat_not_equal"

    project.node_map()["move_door"].params["unstick_max_attempts"] = 0
    save_blueprint_v2(project, source)
    hinted = generate_safe_tuning_variants(source, health_summary={
        "metrics": {"move_branches": {"target_lost": 2}, "orthogonal_recovery_nodes": ["move_door"]},
    })
    assert [row["node_params"]["move_door"] for row in hinted["variants"][:2]] == [
        {"unstick_max_attempts": 1}, {"unstick_max_attempts": 2},
    ]


def test_proxy_reward_cas_compatibility_and_contextual_selection(tmp_path):
    receipt = {"ok": True, "run_state": "completed", "terminal_cleanup_receipt": {
        "terminal_input_release_confirmed": True, "cleanup_complete": True,
    }}
    trace = [{"node_id": "move", "outcome": "target_lost"},
             {"node_id": "move", "outcome": "failure", "detail": "CONTINUOUS_MOVE_TO_STUCK_WITHOUT_PROGRESS"},
             {"node_id": "minimap_route", "outcome": "route_ready"}, {"node_id": "minimap_route", "outcome": "failure"}]
    scored = compute_verifiable_proxy_reward(receipt, {"run_elapsed_ms": 100, "trace": trace}, baseline_duration_ms=100)
    assert scored["reward"] == 0.73
    assert scored["reward_breakdown"]["efficiency"] == pytest.approx(0.14)
    assert scored["reward_breakdown"]["navigation_penalty"] == pytest.approx(0.13)
    assert compute_verifiable_proxy_reward({**receipt, "run_state": "cancelled"}, {}) is None
    assert compute_verifiable_proxy_reward({**receipt, "terminal_cleanup_receipt": {}}, {}) is None
    assert compute_verifiable_proxy_reward({**receipt, "ok": False, "run_state": "timeout"}, {})["reward"] == 0.1

    repository = DurableStrategyRepository(tmp_path / "verified_strategy_memory_v1.json")
    store = VerifiedStrategyMemoryStore(durable_repository=repository)
    scope, complete = derive_partitioned_memory_scope_id("suite", ["role_slot"], {"role_slot": "A"})
    assert complete

    def commit(arm, index, success, reward=None, *, storage=None, bucket=scope):
        storage = store if storage is None else storage
        episode = {"schema": STRATEGY_EPISODE_SCHEMA, "episode_id": f"{arm}.{index}", "memory_scope_id": bucket,
                   "strategy_set_revision": "arm-set", "strategy_id": arm, "verified": True,
                   "success": success, "duration_ms": 100 if arm == "baseline" else 60, "completed_at_ns": index}
        if reward is not None:
            episode.update(episode_kind=BANDIT_EPISODE_KIND, reward=reward)
        return storage.compare_and_swap_commit(episode, expected_revision=storage.immutable_snapshot()["revision"],
                                               max_history_per_signature=32)

    assert commit("old", 1, True, bucket="legacy")["committed"]
    legacy = repository.path.read_bytes()
    store = VerifiedStrategyMemoryStore(durable_repository=repository)
    assert "reward_count" not in store.immutable_snapshot()["performance"][0] and repository.path.read_bytes() == legacy

    def select(part=None, **policy):
        return project_contextual_bandit(["baseline", "fast", "stuck"], store.immutable_snapshot(),
            memory_scope_id="suite", strategy_set_revision="arm-set", context_partition=part or {"role_slot": "A"},
            **policy)

    assert select()["strategy_id"] == "baseline"
    assert commit("baseline", 2, True, .86)["committed"]
    assert select()["strategy_id"] == "fast"
    for index in range(3, 6):
        assert commit("fast", index, True, .96)["committed"]
    assert select()["strategy_id"] == "stuck"
    for index in range(6, 8):
        assert commit("stuck", index, False, .1)["committed"]
    chosen = select()
    assert chosen == select() and chosen["recommended_winner"] == "fast"
    assert chosen["strategy_id"] != "stuck" and chosen["arms"]["stuck"]["optimization_state"] == "demoted"
    assert chosen["arms"]["fast"]["reward_beta_alpha"] == pytest.approx(3.88)
    assert chosen["arms"]["fast"]["reward_beta_beta"] == pytest.approx(1.12)
    assert select(policy="thompson_beta", seed=73) == select(policy="thompson_beta", seed=73)
    new_role = select({"role_slot": "B"})
    assert new_role["strategy_id"] == "baseline" and not any(row["trials"] for row in new_role["arms"].values())


def _comparison(desktop, tmp_path):
    project = compose_verified_desktop_blueprint(
        [DesktopAction("type_text", desktop.windows[202], {"text": "42"}), DesktopAction("wait", None, {"seconds": .01})],
        ComputerUsePolicy((WindowRule("Notepad.exe"),), confirmed_real_input=True),
    )
    source = tmp_path / "tuning.blueprint_v2.json"
    save_blueprint_v2(project, source)
    frames = tmp_path / "frames"
    frames.mkdir()
    Image.new("RGB", (1280, 450)).save(frames / "scene.png")
    output = tmp_path / "comparison"
    report = compare_replay_variants(source, frames, {
        "quick": {"node_params": {"step_002_wait": {"seconds": .001}}},
    }, output=output, windows=(desktop.windows[202],), exhaust="hold_last")
    return source, output, report


def _application(desktop, repository):
    return CanonicalApplicationRunService(strategy_memory_repository=repository,
        player1_physical_activity_factory=lambda **kw: Player1PhysicalActivityService(
            backend=desktop.activity, quiet_period_ms=0, **kw))


def test_bandit_trials_run_once_score_cas_and_preserve_blueprints(tmp_path, monkeypatch):
    desktop = CrossAppDesktop(monkeypatch)
    source, output, report = _comparison(desktop, tmp_path)
    original = source.read_bytes()
    assert len(report["admitted_variants"]) == 2, report["variants"]
    report_path = output / "comparison_report.json"
    repository = DurableStrategyRepository(tmp_path / "memory.json")
    owner = _application(desktop, repository)
    pool = load_l2_bandit_arm_pool(report_path)
    with pytest.raises(ValueError, match="EXPLICIT_REAL_INPUT"):
        run_bandit_parameter_trial(owner, report_path, operator_confirmed_real_input=False)
    trial = run_bandit_parameter_trial(owner, report_path, services=desktop.services(), operator_confirmed_real_input=True)
    outcome = trial["outcome"]
    assert outcome.receipt.ok and outcome.receipt.unique_runner and not outcome.second_runner, outcome.receipt.error
    assert trial["commit"]["committed"] and trial["next"]["strategy_id"] == "quick"
    assert desktop.note == "42" and owner.physical_hid_input_ownership.clean
    revision = _application(desktop, repository).strategy_memory_context_snapshot()["revision"]
    assert revision == 1
    interrupted = replace(outcome, receipt=replace(outcome.receipt, terminal_cleanup_receipt={
        **outcome.receipt.terminal_cleanup_receipt, "terminal_input_release_confirmed": False,
    }))
    assert trial["trial"].record(owner, interrupted, expected_run_id=outcome.run_id) is None
    desktop.foreground = None
    desktop.takeover_at_activation = True
    cancelled = run_bandit_parameter_trial(owner, report_path, services=desktop.services(), operator_confirmed_real_input=True)
    assert not cancelled["outcome"].receipt.ok and cancelled["commit"] is None
    assert owner.strategy_memory_context_snapshot()["revision"] == revision

    with pytest.raises(ValueError, match="BASELINE_OVERWRITE"):
        export_winning_bandit_variant(pool, "quick", source)
    new = export_winning_bandit_variant(pool, "quick", tmp_path / "selected.blueprint_v2.json")
    assert compile_saved_blueprint_product(new).project.node_map()["step_002_wait"].params["seconds"] == .001
    assert source.read_bytes() == original
    candidate = pool.arms[1].blueprint
    candidate.write_bytes(candidate.read_bytes() + b" ")
    with pytest.raises(ValueError, match="BLUEPRINT_HASH_MISMATCH"):
        load_l2_bandit_arm_pool(report_path)


def test_workbench_bandit_uses_the_regular_live_run_and_refreshes_cas_summary(shell, tmp_path, monkeypatch):
    desktop = CrossAppDesktop(monkeypatch)
    source, output, report = _comparison(desktop, tmp_path)
    owner = _application(desktop, DurableStrategyRepository(tmp_path / "memory.json"))
    for module in (l2_replay_dialog, main_window, runtime_worker):
        monkeypatch.setattr(module, "get_canonical_application_run_service", lambda: owner)
    monkeypatch.setattr(main_window, "reserve_canonical_application_run", owner.reserve)
    monkeypatch.setattr(runtime_worker, "execute_canonical_application_run",
                        lambda ticket, **options: owner.execute(ticket, services=desktop.services(), **options))
    shell.open_l2_replay_dialog()
    dialog = shell._l2_replay_dialog
    dialog.blueprint.setText(str(Path("examples/dnf_universal_adventure_runner.blueprint_v2.json").resolve()))
    dialog.generate_variants_button.click()
    assert json.loads(Path(dialog.variants.text()).read_text(encoding="utf-8"))["variants"]
    dialog.output = output
    dialog.show_result({}, report)
    baseline = dialog.variant_table.topLevelItem(0)
    candidate = dialog.variant_table.topLevelItem(1)
    assert baseline.text(7) == "通过预筛" and "0 次" in baseline.text(9)
    dialog.variant_table.setCurrentItem(candidate)
    destination = tmp_path / "exported.blueprint_v2.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destination), ""))
    dialog.export_variant_button.click()
    assert destination.is_file()
    dialog.open_bandit_button.click()
    assert getattr(shell, "_pending_bandit_trial", None), dialog.bandit_status.text()
    assert shell.project_path == source and shell._pending_bandit_trial[1].arm.strategy_id == "baseline"
    monkeypatch.setattr(shell.runtime_command_island, "live_test_enabled", lambda: True)
    shell.run_runtime_plan()
    wait_until(lambda: not shell._runtime_worker_is_running())
    assert shell._pending_bandit_trial is None
    assert owner.strategy_memory_context_snapshot()["revision"] == 1
    assert "1 次" in baseline.text(9) and "推荐试跑" in candidate.text(9)
    assert desktop.note == "42"
