"""Calculator Saved Blueprint through canonical owners, with recording I/O only.

The sensor supplies values, never verdicts or episodes. The registered dry-run
input backend applies ordinary digit-editing effects. Actual product owners
perform candidate selection, effect verification, cleanup and durable CAS.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

import pytest

from automation_studio.action_effect_verification import terminal_receipt_truth
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.services.input_service import DryRunInputBackend, InputService
from automation_studio.strategy_memory_repository import DurableStrategyRepository
from tests.ic5_fixtures import scene
from tests.test_s1_strategy_memory_product_loop import isolated_product_data

ROOT = Path(__file__).resolve().parents[1]
BLUEPRINT = ROOT / "examples/s1_calculator_strategy_learning/calculator_strategy_learning.blueprint_v2.json"
ESC_DIAGNOSTIC = BLUEPRINT.with_name("esc_delivery_diagnostic.blueprint_v2.json")
SCOPE = "saved_blueprint:s1_calculator_digit_clear:v1"
SET_REVISION = "calculator-digit-clear-strategies:v1"
REGRESSION_META = {
    "tiers": ("focused", "integration_closure"), "area": "s1_calculator_strategy_learning",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",),
    "source_chain": True, "materializes_shared_artifact": False,
}


def _recording_copy(folder, *, set_revision=SET_REVISION, duplicate=False, hold=False, source=BLUEPRINT):
    project = load_blueprint_v2(source)
    project.settings.update(real_input=False, dry_run=True)
    for resource in project.resources:
        if resource.resource_type == "output_transport":
            resource.value.update(backend_id="dry_run", settings={})
        if resource.resource_type == "game_control_profile" and hold:
            for binding in resource.value["bindings"]:
                binding.update(action_mode="hold", release_policy="explicit")
    nodes = {node.id: node for node in project.nodes}
    for rule in nodes["rules_source"].params["value"]:
        if "strategy_decision_context" in rule["candidate"]:
            rule["candidate"]["strategy_decision_context"]["strategy_set_revision"] = set_revision
    if duplicate:
        original = "commit_candidate_episode"
        node = deepcopy(nodes[original])
        node.id = "repeat_same_candidate_commit"
        project.nodes.append(node)
        for edge in tuple(project.edges):
            if edge.dst_node == original and edge.kind != "exec":
                repeated = deepcopy(edge)
                repeated.id += ":repeated"
                repeated.dst_node = node.id
                project.edges.append(repeated)
        first = next(edge for edge in project.edges if edge.kind == "exec"
                     and edge.src_node == original and edge.src_port == "success")
        repeated = deepcopy(first)
        repeated.id += ":repeated"
        repeated.src_node = node.id
        first.dst_node = node.id
        project.edges.append(repeated)
    path = folder / "calculator.blueprint_v2.json"
    save_blueprint_v2(project, path)
    compiled = compile_saved_blueprint_product(path)
    assert compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    return path


class _RecordingCalculator:
    def __init__(self, condition):
        self.condition, self.value, self.frames = condition, "12", 0
        self.actions = []
        self.owner = None

    def apply(self, request):
        if request.action not in {"key_press", "key_down"}:
            return
        self.actions.append(request.key)
        if self.condition == "no_effect":
            return
        if request.key == "backspace":
            self.value = self.value[:-1] or "0"
        elif request.key == "esc":
            self.value = "0"
        else:
            raise AssertionError(f"unexpected configured input: {request.key}")
        if self.condition in {"cancel", "stop"}:
            self.owner.command(self.owner.active_run_ids()[0], self.condition,
                               reason="recording explicit interruption")

    def observe(self, phase="", **_):
        self.frames += 1
        observed = scene(False, frame=f"calculator-recording-{self.frames}")
        observed["perception"]["frame_manifest"]["device_generation"] = 1
        observed["text"] = {"display": {"value": self.value, "confidence": .99,
                                          "evidence_ids": [f"recording-text:{self.frames}"]}}
        if self.condition == "expired_initial" and self.frames == 1:
            observed["expires_at_ms"] = int(time.monotonic() * 1000) - 1
        if phase == "before_action":
            if self.condition == "stale_before":
                observed["expires_at_ms"] = int(time.monotonic() * 1000) - 1
            if self.condition == "generation_before":
                observed["perception"]["frame_manifest"]["source_generation"] += 1
        if phase == "after_action":
            if self.condition == "unknown":
                observed["text"] = {}
            if self.condition == "generation_after":
                observed["perception"]["frame_manifest"]["source_generation"] += 1
            if self.condition == "source_lost":
                raise RuntimeError("recording capture source lost after input")
        return {"ok": True, "scene_state": observed}


class _RecordingBackend(DryRunInputBackend):
    def __init__(self, world):
        self.world = world

    def execute(self, request):
        result = super().execute(request)
        self.world.apply(request)
        if self.world.condition == "release_unconfirmed" and request.action == "key_up":
            result.ok = False
            result.error = "recording key-up transport refusal"
        return result


def _run_case(path, repository_path, condition="normal", *, before_run=None):
    repository_path = Path(repository_path)
    owner = CanonicalApplicationRunService(
        strategy_memory_repository=DurableStrategyRepository(repository_path),
        post_p_environment_provider=lambda *_: {"schema": "desktop_operator_environment_v0_1",
            "environment_identity": "recording:editable-number-12", "windows": [], "bindings": [], "resources": []})
    host = ResidentApplicationHost(application_service=owner,
        journal_path=repository_path.parent / ("journal-" + uuid.uuid4().hex + ".json"),
        unresolved_work_path=repository_path.parent / "unresolved.json",
        window_target_profile_path=repository_path.parent / "window-target.json")
    world = _RecordingCalculator(condition)
    world.owner = owner
    inputs = InputService()
    inputs.register_backend(_RecordingBackend(world))
    if condition == "not_issued":
        inputs = inputs.with_dispatch_validator(lambda *_: {
            "ok": False, "admitted": False, "reason": "recording exact-issue refusal"})
    before = owner.strategy_memory_context_snapshot()
    if before_run:
        before_run()
    try:
        outcome = host.run(CanonicalApplicationRunRequest(path, max_steps=180, skip_wait=True),
            services=RuntimeServiceBundle(scene_state_provider=world.observe, input_service=inputs,
                                          input_sleep_fn=lambda _: None))
        receipt = host.revalidate_terminal_evidence(outcome.run_id, expected_receipt=outcome.receipt)
        result = outcome.result
        assert result is not None, outcome.receipt
        summary = {
            "evidence_level": "RECORDING_ONLY_CANONICAL_CALCULATOR_CONFIG",
            "pid": os.getpid(), "host_epoch": host.health().host_epoch, "run_id": outcome.run_id,
            "before": before, "after": owner.strategy_memory_context_snapshot(),
            "receipt": receipt, "truth": terminal_receipt_truth(receipt),
            "actions": world.actions, "selected": result.data_outputs.get("arbiter", {}).get("active_intent", {}),
            "candidates": result.data_outputs.get("candidate_eval", {}).get("candidates", []),
            "candidate_evaluation": result.data_outputs.get("candidate_eval", {}).get("result", {}),
            "dispatch": result.goal_dispatch_results.get("dispatch", {}),
            "episodes": result.strategy_episode_receipts, "commits": result.strategy_memory_commit_receipts,
            "diagnostics": outcome.service_diagnostics.get("generic_input_product", {}),
        }
        original = repository_path.read_bytes() if repository_path.exists() else None
        # Repeated terminal observation is not another execution/commit.
        assert host.revalidate_terminal_evidence(outcome.run_id, expected_receipt=outcome.receipt) == receipt
        assert host.revalidate_terminal_evidence(outcome.run_id, expected_receipt=outcome.receipt) == receipt
        assert (repository_path.read_bytes() if repository_path.exists() else None) == original
    finally:
        host.shutdown()
    return summary


def test_real_saved_calculator_resources_compile_without_input_authority():
    compiled = compile_saved_blueprint_product(BLUEPRINT)
    project = compiled.project
    resources = {resource.resource_type: resource for resource in project.resources}
    assert resources["observer_profile"].value["observers"][0]["output"]["scene_path"] == "text.display"
    assert project.meta["strategy_memory_scope_id"] == SCOPE
    assert project.meta["strategy_set_revision"] == SET_REVISION
    nodes = compiled.plan.node_map()
    assert nodes["dispatch"].op == "active_goal_dispatch"
    assert nodes["commit_candidate_episode"].op == "strategy_commit_candidate_dispatch_episode"
    assert compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"


def test_esc_delivery_diagnostic_uses_one_formal_action_and_never_learns(tmp_path):
    compiled = compile_saved_blueprint_product(ESC_DIAGNOSTIC)
    assert not any(node.op.startswith("strategy_") for node in compiled.plan.nodes)
    repository = tmp_path / "diagnostic-memory.json"
    learning = _recording_copy(tmp_path)
    _run_case(learning, repository)  # Backspace reaches 1: a formal negative episode.
    no_effect = _run_case(learning, repository, "no_effect")
    assert no_effect["selected"]["strategy_id"] == "clear_entry"
    assert no_effect["truth"]["effect_state"] == "REJECTED"
    assert no_effect["after"]["revision"] == 2
    original = repository.read_bytes()
    folder = tmp_path / "diagnostic"
    folder.mkdir()
    path = _recording_copy(folder, source=ESC_DIAGNOSTIC)
    run = _run_case(path, repository)
    assert run["actions"] == ["esc"]
    assert len(run["candidates"]) == 1
    assert run["selected"]["strategy_id"] == ""
    assert run["truth"]["effect_state"] == "VERIFIED"
    semantic = run["dispatch"]["dispatch_receipt"]["payload"]["semantic_action_result"]
    assert (semantic["before_value"], semantic["after_value"]) == ("12", "0")
    assert not run["episodes"] and not run["commits"]
    assert run["after"]["revision"] == 2 and repository.read_bytes() == original
    assert run["receipt"]["terminal_cleanup_receipt"]["terminal_input_release_confirmed"]


def test_negative_then_success_and_process_restart_reuse_one_calculator_repository(tmp_path):
    path = _recording_copy(tmp_path)
    repository = tmp_path / "calculator-strategy.json"
    negative = _run_case(path, repository)
    assert negative["selected"]["strategy_id"] == "delete_last_digit"
    assert negative["actions"] == ["backspace"]
    assert negative["truth"]["effect_state"] == "REJECTED"
    semantic = negative["dispatch"]["dispatch_receipt"]["payload"]["semantic_action_result"]
    assert (semantic["before_value"], semantic["after_value"]) == ("12", "1")
    assert negative["after"]["revision"] == 1 and negative["commits"][-1]["durable_persisted"]
    positive = _run_case(path, repository)
    assert positive["selected"]["strategy_id"] == "clear_entry"
    assert positive["actions"] == ["esc"] and positive["truth"]["effect_state"] == "VERIFIED"
    assert positive["after"]["revision"] == 2 and positive["commits"][-1]["durable_persisted"]
    program = ("import json,sys; from tests.test_s1_calculator_strategy_learning import _run_case; "
               "print(json.dumps(_run_case(sys.argv[1],sys.argv[2])))")
    process = subprocess.run([sys.executable, "-B", "-c", program, str(path), str(repository)],
        cwd=ROOT, env=dict(os.environ), text=True, encoding="utf-8", capture_output=True, timeout=30)
    assert process.returncode == 0, process.stderr
    restored = json.loads(process.stdout)
    assert restored["pid"] != os.getpid() and restored["host_epoch"] != positive["host_epoch"]
    assert restored["before"]["revision"] == 2 and restored["after"]["revision"] == 3
    assert restored["before"]["performance"] == positive["after"]["performance"]
    assert restored["selected"]["strategy_id"] == "clear_entry"
    candidates = {candidate["strategy_id"]: candidate for candidate in restored["candidates"]}
    assert candidates["delete_last_digit"]["utility"] == 25
    assert candidates["clear_entry"]["utility"] == 65
    for run in (negative, positive, restored):
        assert {candidate["priority"] for candidate in run["candidates"]} == {50}
        assert run["selected"]["memory_scope_id"] == SCOPE
        assert run["truth"]["body_clean"]
        assert run["dispatch"]["diagnostics"]["executor_invoked"]
        episode = run["episodes"][-1]
        proof = run["receipt"]["semantic_verification"]["causal_verification"]
        assert episode["strategy_snapshot_hash"] == run["selected"]["strategy_snapshot_hash"]
        assert episode["dispatch_id"] == proof["action_id"]
        assert proof["run_id"] == run["run_id"] and proof["physical_causality_proven"] is False
    durable = json.loads(repository.read_text(encoding="utf-8"))
    assert durable["episode_count"] == 3 and len({e["episode_id"] for e in durable["episodes"]}) == 3


@pytest.mark.parametrize("condition", ["expired_initial", "stale_before", "generation_before", "unknown", "generation_after",
                                       "source_lost", "not_issued", "cancel", "stop", "release_unconfirmed"])
def test_ineligible_calculator_runs_never_write_verified_memory(tmp_path, condition):
    path = _recording_copy(tmp_path, hold=condition == "release_unconfirmed")
    repository = tmp_path / "calculator-strategy.json"
    run = _run_case(path, repository, condition)
    assert run["after"]["revision"] == 0 and not repository.exists()
    assert not run["episodes"] and not any(c.get("committed") for c in run["commits"])
    assert run["truth"]["effect_state"] == "EFFECT_UNKNOWN"
    if condition in {"expired_initial", "stale_before", "generation_before", "not_issued"}:
        assert run["actions"] == []
    else:
        assert len(run["actions"]) == 1
    if condition == "release_unconfirmed":
        assert not run["receipt"]["terminal_cleanup_receipt"]["terminal_input_release_confirmed"]
    else:
        assert run["receipt"]["terminal_cleanup_receipt"]["terminal_input_release_confirmed"]
    if condition == "expired_initial":
        assert run["candidate_evaluation"]["detail"] == "scene_state_expired"
        assert run["candidate_evaluation"]["scene_fresh"] is False
        assert not run["candidates"] and not run["dispatch"]


def test_cas_conflict_preserves_the_other_formal_run_episode(tmp_path):
    path = _recording_copy(tmp_path)
    repository = tmp_path / "calculator-strategy.json"
    concurrent = []
    stale = _run_case(path, repository, before_run=lambda: concurrent.append(_run_case(path, repository)))
    durable = json.loads(repository.read_text(encoding="utf-8"))
    assert concurrent[0]["after"]["revision"] == 1
    assert durable["revision"] == durable["episode_count"] == 1
    assert durable["episodes"][0]["run_id"] == concurrent[0]["run_id"]
    assert not any(c.get("committed") for c in stale["commits"])


def test_duplicate_commit_node_is_rejected_without_duplicate_learning(tmp_path):
    path = _recording_copy(tmp_path, duplicate=True)
    repository = tmp_path / "calculator-strategy.json"
    run = _run_case(path, repository)
    assert run["after"]["revision"] == 0 and not repository.exists()
    assert not any(c.get("committed") for c in run["commits"])


def test_strategy_set_revision_and_repository_are_independent(tmp_path):
    path = _recording_copy(tmp_path)
    repository = tmp_path / "calculator-strategy.json"
    first = _run_case(path, repository)
    other_path = _recording_copy(tmp_path, set_revision="calculator-digit-clear-strategies:v2")
    other = _run_case(other_path, repository)
    assert other["selected"]["strategy_id"] == "delete_last_digit"
    assert {c["memory_utility_delta"] for c in other["candidates"]} == {0}
    assert other["after"]["revision"] == 2
    other_repository = tmp_path / "separate-data-root" / "calculator-strategy.json"
    separate = _run_case(path, other_repository)
    assert separate["before"]["revision"] == 0 and separate["selected"]["strategy_id"] == "delete_last_digit"
    assert first["before"]["revision"] == 0
