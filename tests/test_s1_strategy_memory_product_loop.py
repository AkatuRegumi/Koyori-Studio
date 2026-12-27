"""S1 recording-only proof through Saved Blueprint, Resident and unique Runner.

Only the sensor and input I/O are simulated. Selection, dispatch, causal verifier,
terminal cleanup, CAS commit and durable restore are their actual product owners.
No episode, verification verdict or terminal receipt is supplied by the fixture.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from automation_studio.action_effect_verification import terminal_receipt_truth
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
from automation_studio.game_control_profile import default_wasd_game_control_profile
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.semantic_action_executor import SemanticActionExecutor
from automation_studio.semantic_real_toy_moveto_v4209 import SemanticInputDriver
from automation_studio.strategy_memory_repository import DurableStrategyRepository
from tests.ic5_fixtures import scene

ROOT = Path(__file__).resolve().parents[1]
ARENA = ROOT / "examples/phase10_strategy_arena_v4332/strategy_arena.blueprint_v2.json"
REGRESSION_META = {
    "tiers": ("focused", "integration_closure"), "area": "s1_strategy_memory_product_loop",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",),
    "source_chain": True, "materializes_shared_artifact": False,
}
FAMILIES = {
    "panel_open": ("ui.panel_open", False, True, "open_menu", "interact"),
    "scalar_increase": ("player.hp", 1.0, 2.5, "attack", "use_potion"),
}


@pytest.fixture(autouse=True)
def isolated_product_data(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOMATION_STUDIO_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    for name in ("STRATEGY_MEMORY", "BEHAVIOR_LEARNING"):
        for suffix in ("PATH", "ROOT"):
            monkeypatch.delenv(f"AUTOMATION_STUDIO_{name}_{suffix}", raising=False)


def _saved_task(folder, family):
    field, _, expected, direct, alternate = FAMILIES[family]
    project = load_blueprint_v2(ARENA)
    project.name = "Two approved actions for " + family
    scope = "saved_blueprint:s1:" + family + ":v1"
    project.meta["strategy_memory_scope_id"] = scope
    nodes = {n.id: n for n in project.nodes}
    prototype = nodes["rules_source"].params["value"][0]
    rules, bindings = [], []
    for strategy_id, semantic, utility in (("direct", direct, 50), ("alternate", alternate, 40)):
        rule = deepcopy(prototype)
        rule["rule_id"] = family + "." + strategy_id
        candidate = rule["candidate"]
        candidate.update(intent_kind=family + "." + strategy_id, semantic_kind=semantic,
            utility=utility, dedupe_key=family + ":" + strategy_id,
            payload={"semantic_action": semantic, "verification": {"path": field,
                "operator": "eq", "expected": expected, "required_fresh": True},
                "max_verify_attempts": 1, "verify_interval_ms": 0})
        candidate["strategy_decision_context"].update(memory_scope_id=scope,
            strategy_id=strategy_id, strategy_set_revision="two-approved-actions:v1",
            approved_strategy_ids=["direct", "alternate"],
            scope_source={"kind": "saved_blueprint", "source_id": "s1." + family, "revision": "1"})
        rules.append(rule)
        bindings.append({"binding_id": family + ".binding." + strategy_id,
            "intent_kind": candidate["intent_kind"], "executor_ref": "semantic-action",
            "executor_kind": "atomic_executor", "task_type": "action", "enabled": True,
            "dry_run_only": True, "priority": 100, "payload_defaults": {}})
    nodes["rules_source"].params["value"] = rules
    nodes["binding_source"].params["value"] = bindings
    path = folder / (family + ".blueprint_v2.json")
    save_blueprint_v2(project, path)
    compiled = compile_saved_blueprint_product(path)
    assert compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert compiled.plan.node_map()["commit_candidate_episode"].op == "strategy_commit_candidate_dispatch_episode"
    return path


class _RecordingWorld:
    def __init__(self, family, condition):
        self.field, self.initial, self.expected, self.direct, self.alternate = FAMILIES[family]
        self.condition, self.value, self.frames = condition, self.initial, 0
        self.actions = []

    def pulse(self, action, _duration_ms):
        self.actions.append(action.value)
        if self.condition == "exception":
            raise RuntimeError("recording transport interruption")
        if action.value == self.alternate:
            self.value = self.expected

    def observe(self, phase="", envelope=None, **_):
        self.frames += 1
        observed = scene(False, frame=f"recording-{self.frames}")
        observed["policy"] = {"enabled": True}
        parent, key = self.field.split(".")
        observed[parent] = {key: self.value}
        if phase == "after_action":
            if self.condition == "unknown":
                observed[parent].pop(key)
            if self.condition == "stale":
                observed["fresh"] = False
            if self.condition == "foreign_run":
                observed["application_run_id"] = "another-run"
            if self.condition == "foreign_dispatch":
                observed["action_id"] = "another-dispatch"
            if self.condition == "generation":
                observed["perception"]["frame_manifest"]["source_generation"] += 1
        return {"ok": True, "scene_state": observed}


def _run_once(path, repository_path, family, condition="normal"):
    """Invoke the real synchronous Host entry; never call a memory writer."""
    repository_path = Path(repository_path)
    repository_before = json.loads(repository_path.read_text(encoding="utf-8")) if repository_path.exists() else None
    service = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(repository_path),
        post_p_environment_provider=lambda *_: {"schema": "desktop_operator_environment_v0_1",
            "environment_identity": "recording:" + family, "windows": [], "bindings": [], "resources": []})
    host = ResidentApplicationHost(application_service=service,
        journal_path=repository_path.parent / "journal.json",
        unresolved_work_path=repository_path.parent / "unresolved.json",
        window_target_profile_path=repository_path.parent / "window-target.json")
    world = _RecordingWorld(family, condition)
    profile = default_wasd_game_control_profile()
    driver = SemanticInputDriver(profile=profile, owner="recording-s1", real_input=False,
        sleep_fn=lambda _: None, after_pulse=world.pulse)
    executor = SemanticActionExecutor(profile=profile, input_sink=driver,
        scene_state_provider=world.observe, sleep_fn=lambda _: None)
    before = service.strategy_memory_context_snapshot()
    try:
        outcome = host.run(CanonicalApplicationRunRequest(path, max_steps=180, skip_wait=True),
            services=RuntimeServiceBundle(scene_state_provider=world.observe, goal_dispatch_executor=executor))
        receipt = host.revalidate_terminal_evidence(outcome.run_id, expected_receipt=outcome.receipt)
        result = outcome.result
        after = service.strategy_memory_context_snapshot()
        summary = {"evidence_level": "RECORDING_ONLY_CANONICAL_HOST_FRESH_PROCESS",
            "pid": os.getpid(), "host_epoch": host.health().host_epoch,
            "run_id": outcome.run_id, "receipt": receipt,
            "before": before, "after": after, "repository_before": repository_before,
            "actions": world.actions, "environment_identity": "recording:" + family,
            "source_blueprint_path": str(path),
            "driver_clean": driver.input_clean,
            "memory_identity_contract": "generic Saved Blueprint scope/set/strategy; not legacy P6 goal/environment signatures",
            "goal_id": receipt["semantic_verification"]["goal_id"],
            "selected": result.data_outputs.get("arbiter", {}).get("active_intent", {}),
            "candidates": result.data_outputs.get("candidate_eval", {}).get("candidates", []),
            "dispatch": result.goal_dispatch_results,
            "episodes": result.strategy_episode_receipts,
            "commits": result.strategy_memory_commit_receipts,
            "truth": terminal_receipt_truth(receipt)}
    finally:
        shutdown = host.shutdown()
    summary["shutdown"] = shutdown.to_dict()
    return summary


def _restarted(path, repository, family):
    program = ("import json,sys; from tests.test_s1_strategy_memory_product_loop import _run_once; "
        "print(json.dumps(_run_once(sys.argv[1],sys.argv[2],sys.argv[3])))")
    completed = subprocess.run([sys.executable, "-B", "-c", program, str(path), str(repository), family],
        cwd=ROOT, env=dict(os.environ), text=True, encoding="utf-8", capture_output=True, timeout=30)
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


@pytest.mark.parametrize("family", FAMILIES)
def test_formal_negative_then_positive_experience_survives_host_process_restart_and_changes_selection(tmp_path, family):
    path = _saved_task(tmp_path, family)
    repository = tmp_path / "strategy.json"
    negative = _run_once(path, repository, family)
    assert negative["selected"]["strategy_id"] == "direct"
    assert negative["before"]["revision"] == 0
    assert negative["after"]["revision"] == 1, negative
    assert negative["truth"]["effect_state"] == "REJECTED"
    assert negative["commits"][-1]["committed"]
    positive = _run_once(path, repository, family)
    assert positive["selected"]["strategy_id"] == "alternate"
    assert positive["after"]["revision"] == 2
    assert positive["truth"]["effect_state"] == "VERIFIED"
    assert positive["commits"][-1]["committed"]
    repository_before_restart = json.loads(repository.read_text(encoding="utf-8"))
    restored = _restarted(path, repository, family)
    assert restored["pid"] != os.getpid()
    assert restored["host_epoch"] != positive["host_epoch"]
    # Each immutable snapshot has its own capture timestamp/identity. Durable
    # revision and performance survive restart; process-local snapshot IDs do not.
    assert restored["before"]["performance"] == positive["after"]["performance"]
    assert restored["repository_before"] == repository_before_restart
    assert restored["repository_before"]["state_hash"] == repository_before_restart["state_hash"]
    assert restored["before"]["revision"] == 2
    assert restored["selected"]["strategy_id"] == "alternate"
    candidates = {item["strategy_id"]: item for item in restored["candidates"]}
    assert set(candidates) == {"direct", "alternate"}
    assert candidates["direct"]["base_utility"] == 50
    assert candidates["alternate"]["base_utility"] == 40
    assert candidates["direct"]["memory_utility_delta"] == -25
    assert candidates["alternate"]["memory_utility_delta"] == 25
    for run in (negative, positive, restored):
        selected, episode = run["selected"], run["episodes"][-1]
        dispatch = run["dispatch"]["dispatch"]
        envelope, dispatch_receipt = dispatch["dispatch_envelope"], dispatch["dispatch_receipt"]
        verification = run["receipt"]["semantic_verification"]
        proof = verification["causal_verification"]
        assert run["truth"]["body_clean"] and run["driver_clean"]
        assert run["receipt"]["terminal_cleanup_receipt"]["terminal_input_release_confirmed"]
        assert selected["strategy_snapshot_revision"] == run["before"]["revision"]
        assert episode["snapshot_revision"] == selected["strategy_snapshot_revision"]
        assert episode["strategy_snapshot_hash"] == selected["strategy_snapshot_hash"]
        assert episode["active_intent_id"] == selected["intent_id"]
        assert episode["dispatch_id"] == envelope["dispatch_id"] == dispatch_receipt["dispatch_id"] == proof["action_id"]
        assert episode["dispatch_receipt_id"] == dispatch_receipt["receipt_id"]
        assert proof["run_id"] == run["run_id"]
        assert envelope["goal_id"] == run["goal_id"] == dispatch_receipt["goal_id"] == verification["goal_id"]
        assert proof["before_timing"]["is_current"] and proof["after_timing"]["is_current"]
        assert proof["physical_causality_proven"] is False
        assert not dispatch_receipt["real_input"]
        assert selected["memory_scope_id"] == "saved_blueprint:s1:" + family + ":v1"
        assert selected["utility_provenance"]["scope_source_id"] == "s1." + family
        assert run["commits"][-1]["durable_persisted"] and run["commits"][-1]["cas_applied"]
        assert all(candidate["strategy_snapshot_hash"] == selected["strategy_snapshot_hash"]
            for candidate in run["candidates"])
        assert all(candidate["priority"] == 50 for candidate in run["candidates"])
        assert {candidate["strategy_id"] for candidate in run["candidates"]} == {"direct", "alternate"}
        assert run["shutdown"]["stopped"] and run["shutdown"]["durable_shutdown_confirmed"]
        assert run["after"]["revision"] == run["before"]["revision"] + 1
    (tmp_path / "s1-evidence.json").write_text(json.dumps({"negative": negative, "positive": positive,
        "repository_before_restart": repository_before_restart, "restored": restored,
        "repository_after_restart": json.loads(repository.read_text(encoding="utf-8"))}, indent=2), encoding="utf-8")


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("condition", ("unknown", "stale", "foreign_run", "foreign_dispatch", "generation", "exception"))
def test_unverified_or_interrupted_effect_never_enters_verified_strategy_memory(tmp_path, family, condition):
    path = _saved_task(tmp_path, family)
    repository = tmp_path / "strategy.json"
    run = _run_once(path, repository, family, condition)
    assert run["after"]["revision"] == 0, run
    assert not run["after"]["performance"]
    assert not repository.exists()
    assert not any(item.get("committed") for item in run["commits"])


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("lost_at", ("before_action", "after_action"))
def test_observation_loss_preserves_execution_facts_without_learning(tmp_path, monkeypatch, family, lost_at):
    observe = _RecordingWorld.observe
    phases = []
    capture_error = (
        "unified perception capture failed: CAPTURE_SOURCE_TARGET_DESTROYED: "
        "bound HWND no longer exists; same-run rebind is forbidden"
    )

    def sensor(self, phase="", **kwargs):
        phases.append(phase)
        if phase == lost_at:
            raise RuntimeError(capture_error)
        return observe(self, phase=phase, **kwargs)

    monkeypatch.setattr(_RecordingWorld, "observe", sensor)
    path = _saved_task(tmp_path, family)
    project = load_blueprint_v2(path)
    rules = next(n for n in project.nodes if n.id == "rules_source").params["value"]
    for rule in rules:
        rule["candidate"]["payload"]["max_verify_attempts"] = 3
    save_blueprint_v2(project, path)
    repository = tmp_path / "strategy.json"
    run = _run_once(path, repository, family)
    dispatch = run["dispatch"]["dispatch"]

    assert run["after"]["revision"] == run["before"]["revision"] == 0
    assert not repository.exists()
    assert not run["episodes"] and not any(c.get("committed") for c in run["commits"])
    assert run["truth"]["effect_state"] == "EFFECT_UNKNOWN"
    assert run["driver_clean"]
    assert run["receipt"]["terminal_cleanup_receipt"]["terminal_input_release_confirmed"]
    if lost_at == "before_action":
        assert dispatch["diagnostics"].get("executor_invoked") is True
        assert run["actions"] == []
        assert dispatch["dispatch_receipt"] is None and dispatch["goal_result_feedback"] is None
        assert capture_error in dispatch["detail"]
        assert "after_action" not in phases
    else:
        assert len(run["actions"]) == 1 and phases.count("after_action") == 1
        receipt = dispatch["dispatch_receipt"]
        assert receipt is not None and receipt["status"] == "FAILED"
        assert dispatch["diagnostics"].get("executor_invoked") is True
        assert receipt["dispatch_id"] == dispatch["dispatch_envelope"]["dispatch_id"]
        semantic = receipt["payload"]["semantic_action_result"]
        assert semantic["input_ok"] and semantic["input_clean"] and not semantic["verification_ok"]
        assert semantic["after_scene"] == {}  # No After sample was obtained.
        assert semantic["before_scene"]["perception"]["frame_manifest"]["source_generation"] == 1
        assert semantic["causal_verification"]["outcome"] == "UNKNOWN"
        error = semantic["diagnostics"]["observation_error"]
        assert error == {"phase": "after_action", "exception_type": "RuntimeError", "detail": capture_error}
        assert capture_error in receipt["detail"]
        receipts = receipt["payload"]["input_receipts"]
        assert any(r["phase"] == "key_down" and r["ok"] for r in receipts)
        assert any(r["phase"] == "key_up" and r["ok"] for r in receipts)
        releases = [r for r in receipts if r["phase"] == "terminal_release"]
        assert releases and all(r["ok"] for r in releases)
        feedback = dispatch["goal_result_feedback"]
        assert feedback["receipt_id"] == receipt["receipt_id"] and feedback["status"] == "failed"
