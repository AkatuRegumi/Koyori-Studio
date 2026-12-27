"""Actual Full Regression roots, using the existing canonical owners and I/O ports."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

import pytest

from automation_studio.action_effect_verification import causal_scene_boundary, causal_effect_verdict, terminal_receipt_truth
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
from automation_studio.canonical_post_p_services import build_canonical_post_p_services
from automation_studio.scene_state_postcondition_verification import SceneStatePostconditionVerifier
from automation_studio.strategy_memory import VerifiedStrategyMemoryStore
from tests.ic5_fixtures import effect_services, owned_run, recorded_verification, recording_observation_port, scene, with_effect_boundary
from tests.test_ic4_effect_freshness_causal_truth import scene as timed_scene
from automation_studio.verified_strategy_memory_foundation_p6a_v4328 import _environment, _project_path

ROOT = Path(__file__).resolve().parents[1]
REGRESSION_META = {
    "tiers": ("focused", "integration_closure"), "area": "final_regression_roots",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",),
    "source_chain": True, "materializes_shared_artifact": False,
}


def test_declared_resources_are_byte_pinned_and_small():
    contract = json.loads((ROOT / "tests/support/full_regression_resource_contract.json").read_text(encoding="utf-8"))
    assert contract["contract"] == "declared_small_historical_regression_resources_v1"
    assert len(contract["files"]) == 28
    assert sum(item["size"] for item in contract["files"].values()) < 400_000
    ignores = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    for relative, identity in contract["files"].items():
        assert not Path(relative).is_absolute() and ".." not in Path(relative).parts
        payload = (ROOT / relative).read_bytes()
        if relative.endswith(".bat"):
            payload = payload.replace(b"\r\n", b"\n")  # Git text eol=crlf
        assert len(payload) == identity["size"]
        assert sha256(payload).hexdigest() == identity["sha256"]
        assert f"!/{relative}" in ignores
    assert (ROOT / "examples/models/layer6a_fake_yolo.pt").read_bytes() == b"AUTOMATION_STUDIO_LAYER6A_FAKE_YOLO_ARTIFACT\n"


@pytest.mark.parametrize("family", ("ui", "player"))
@pytest.mark.parametrize("fault", ("none", "same_frame", "stale", "foreign_run", "foreign_action", "generation", "interrupted"))
def test_quantized_clock_requires_distinct_compatible_exact_observations(family, fault):
    before, after = timed_scene(False, at=100), timed_scene(True, frame="post", at=100)
    if fault == "same_frame": after["frame_id"] = after["perception"]["frame_manifest"]["frame_id"] = "pre"
    if fault == "stale": after["fresh"] = False
    if fault == "foreign_run": after["application_run_id"] = "other"
    if fault == "foreign_action": after["action_id"] = "other"
    if fault == "generation": after["perception"]["frame_manifest"]["window_generation"] = 2
    boundary = causal_scene_boundary(before, after, run_id="exact", action_id="action",
        action_started_monotonic=100, now_monotonic=100.2, interrupted=fault == "interrupted")
    pre, post = (before["ui"]["done"], after["ui"]["done"]) if family == "ui" else (before["player"]["meter"], after["player"]["meter"])
    proof = causal_effect_verdict(boundary, before_satisfied=bool(pre), after_satisfied=bool(post), values_observed=True)
    assert proof["outcome"] == ("CONFIRMED" if fault == "none" else "UNKNOWN")
    assert proof["physical_causality_proven"] is False


@pytest.mark.parametrize("operator,expected", (("truthy", True), ("falsy", False)))
@pytest.mark.parametrize("fault", ("none", "missing", "nonfinite", "type_change", "stale", "foreign_action"))
def test_truthiness_uses_owned_observed_types_without_a_literal(tmp_path, operator, expected, fault):
    contract = {"scene_path": "facts.done", "operator": operator, "expected": expected, "require_fresh": True}
    project = with_effect_boundary(BlueprintV2Project(name="Typed predicate", entry_node="done",
        nodes=[BlueprintV2Node("done", "core.log", params={"message": "done"})],
        meta={"self_authoring_environment_contract": {"verification": contract}}, settings={"dry_run": True}))
    path = tmp_path / "skill.blueprint_v2.json"
    save_blueprint_v2(project, path)
    owner, outcome = owned_run(path, "typed." + operator)
    assert outcome.receipt.ok
    receipt = owner.revalidate_terminal_evidence(outcome.run_id)
    host = owner._recording_verification_host
    if fault == "none":
        post = recorded_verification(owner, receipt, contract=contract)
    else:
        def observe():
            value = scene(expected, frame="post")
            if fault == "missing": value["facts"]["done"] = None
            if fault == "nonfinite": value["facts"]["done"] = float("nan")
            if fault == "type_change": value["facts"]["done"] = "yes" if expected else ""
            if fault == "stale": value["fresh"] = False
            if fault == "foreign_action": value["action_id"] = "other"
            return {"ok": True, "scene_state": value}
        recording_observation_port(host, observe)
        post = SceneStatePostconditionVerifier(host).verify({"run": {"run_id": outcome.run_id},
            "expected_postcondition": contract, "before_scene_state": owner._recording_verification_baseline})
    assert post["observed"] is (fault == "none")
    assert terminal_receipt_truth(receipt, postcondition_verification=post)["verified_learning_eligible"] is (fault == "none")
    host.shutdown()


@pytest.mark.parametrize("family,path,expected", (("panel", "ui.panel_open", True), ("meter", "measurements.level", 7.5)))
@pytest.mark.parametrize("fault", ("none", "stale", "foreign_action", "generation", "intervening_action"))
def test_saved_blueprint_post_barrier_keeps_exact_action_pre_state(tmp_path, family, path, expected, fault):
    project = with_effect_boundary(BlueprintV2Project(name=family, entry_node="done",
        nodes=[BlueprintV2Node("done", "core.log", params={"message": "done"})],
        meta={"self_authoring_environment_contract": {"verification": {"scene_path": path, "operator": "eq", "expected": expected}}},
        settings={"dry_run": True}))
    project.nodes.append(BlueprintV2Node("post", "perception.await_fresh_observation", params={"timeout_ms": 80}))
    for edge in project.edges:
        if edge.id == "ic5_e_action": edge.dst_node = "post"
        if edge.id == "ic5_d_scene": edge.src_node = "post"
    project.edges.extend([
        BlueprintV2Edge("post_exec", "exec", "post", "success", "ic5_verify", "exec_in"),
        BlueprintV2Edge("post_receipt", "data", "ic5_action", "action_receipt", "post", "action_receipt"),
        BlueprintV2Edge("post_pre", "data", "ic5_before", "scene_state", "post", "reference_scene_state"),
    ])
    if fault == "intervening_action":
        project.nodes.append(BlueprintV2Node("other", "input.key_press", params={"key": "b", "duration": 0}))
        next(e for e in project.edges if e.id == "ic5_e_action").dst_node = "other"
        project.edges.append(BlueprintV2Edge("other_exec", "exec", "other", "success", "post", "exec_in"))
    file = tmp_path / "barrier.blueprint_v2.json"
    save_blueprint_v2(project, file)
    services = effect_services(project=project)
    awaiter = services.observation_barrier_awaiter
    calls = []
    def observe(**kwargs):
        result = awaiter(**kwargs)
        calls.append(result)
        observed = result["scene_state"]
        if fault == "stale": observed["fresh"] = False
        if fault == "foreign_action": observed["action_id"] = "other"
        if fault == "generation": observed["perception"]["frame_manifest"]["window_generation"] = 2
        return result
    services = replace(services, observation_barrier_awaiter=observe)
    owner = CanonicalApplicationRunService()
    outcome = owner.run(CanonicalApplicationRunRequest(file, max_steps=100), services=services)
    receipt = owner.revalidate_terminal_evidence(outcome.run_id)
    assert receipt["semantic_verification"]["state"] == ("VERIFIED" if fault == "none" else "UNKNOWN")
    assert outcome.receipt.ok is (fault == "none")
    assert receipt["terminal_cleanup_receipt"]["terminal_input_release_confirmed"]
    if fault == "none": assert len(calls) == 1


@pytest.mark.parametrize("fault", ("none", "missing_fact", "foreign_fact", "raw_result", "input_run", "cancel", "uncertain_up"))
def test_binding_memory_requires_canonical_readonly_consumption_and_safe_terminal(fault):
    path = _project_path(ROOT)
    memory = VerifiedStrategyMemoryStore()
    services = build_canonical_post_p_services(project=load_blueprint_v2(path), run_id="binding-proof",
        window_service=None, strategy_memory=memory, environment_provider=lambda *_: _environment())
    finalizer = services.strategy_terminal_finalizer
    def finalize(ok, **kwargs):
        result = kwargs["canonical_result"]
        if fault == "missing_fact": kwargs["canonical_result"] = replace(result, target_consumption_receipts=[])
        if fault == "foreign_fact":
            values = deepcopy(result.target_consumption_receipts)
            values[0]["run_id"] = "foreign"
            kwargs["canonical_result"] = replace(result, target_consumption_receipts=values)
        if fault == "raw_result": kwargs["canonical_result"] = {"ok": True, "run_id": result.run_id}
        if fault == "input_run": kwargs["canonical_result"] = replace(result, input_results={"foreign": {"ok": True}})
        if fault == "uncertain_up": kwargs["terminal_evidence"]["terminal_cleanup_receipt"]["terminal_input_release_confirmed"] = False
        return finalizer(ok, **kwargs)
    owner = CanonicalApplicationRunService()
    if fault == "cancel":
        commit = services.strategy_episode_committer
        def cancel_after_stage(*args):
            staged = commit(*args)
            owner._active["binding-proof"].control.request_cancel("takeover after staged learning")
            return staged
        services = replace(services, strategy_episode_committer=cancel_after_stage)
    outcome = owner.run(CanonicalApplicationRunRequest(path, requested_run_id="binding-proof", max_steps=120),
        services=replace(services, strategy_terminal_finalizer=finalize))
    commits = memory.snapshot()["commit_receipts"]
    assert bool(commits) is (fault == "none")
    if fault == "none":
        episode = memory.snapshot()["episodes"][-1]
        assert episode["verification_domain"] == "canonical_binding_consumption"
        assert episode["causal_scene_effect_verified"] is False
        assert episode["capability_promotion_eligible"] is False
        assert episode["run_id"] == outcome.run_id
    else:
        assert memory.immutable_snapshot()["revision"] == 0


@pytest.mark.parametrize("family", ("open_menu", "use_potion"))
@pytest.mark.parametrize("fault", ("none", "missing_post", "foreign_run", "foreign_action"))
def test_bounded_timeout_stages_only_exact_known_negative_experience(family, fault):
    from automation_studio.active_goal_dispatch import goal_result_feedback_from_dispatch_receipt
    from automation_studio.runtime_plan.run_control import RunControl
    from automation_studio.semantic_action_product_path_v4224 import SimulatedSemanticActionWorld, _make_executor
    from automation_studio.strategy_candidate_episode import attribute_candidate_dispatch_episode, build_strategy_dispatch_evidence
    from tests.test_v4332_phase10c_generic_strategy_episode_attribution import _active, _dispatch_result
    active = _active()
    dispatch = _dispatch_result(active)
    world = SimulatedSemanticActionWorld(mode=family, mutate=False)
    executor, driver = _make_executor(world, owner="negative-recording")
    provider = executor.scene_state_provider
    def with_identity(**kwargs):
        result = provider(**kwargs)
        result["scene_state"]["perception"] = {"frame_manifest": dict(active.scene_identity)}
        if fault == "missing_post" and kwargs.get("phase") == "after_action":
            result["scene_state"]["fresh"] = False
        return result
    executor.scene_state_provider = with_identity
    control = RunControl(run_id="negative-run")
    control.start()
    contract = {"path": "ui.menu_open", "operator": "eq", "expected": True} if family == "open_menu" else {
        "path": "player.hp_ratio", "operator": "gt_before", "expected": None}
    envelope = {**dispatch["dispatch_envelope"], "payload": {"semantic_action": family,
        "verification": contract, "max_verify_attempts": 1, "verify_interval_ms": 0}}
    receipt = executor(envelope=envelope, node=None, plan=None, run_control=control)
    assert receipt.status == "TIMEOUT" and driver.input_clean
    dispatch["dispatch_receipt"] = receipt.to_dict()
    dispatch["goal_result_feedback"] = goal_result_feedback_from_dispatch_receipt(receipt)
    if fault == "foreign_action":
        dispatch["dispatch_envelope"]["dispatch_id"] = "other-action"
        dispatch["dispatch_receipt"]["dispatch_id"] = "other-action"
    attributed = attribute_candidate_dispatch_episode(active.to_dict(), build_strategy_dispatch_evidence(dispatch),
        run_id="other-run" if fault == "foreign_run" else control.run_id)
    assert attributed.ok is (fault == "none")
    if fault == "none":
        assert attributed.attribution["success"] is False
        assert attributed.attribution["dispatch_status"] == "TIMEOUT"
        from automation_studio.strategy_memory import StrategyEpisodeCommitService
        from tests.test_v4332_phase10c_generic_strategy_episode_attribution import _policy
        memory = VerifiedStrategyMemoryStore()
        immediate = StrategyEpisodeCommitService(memory).commit_candidate_dispatch(
            active.to_dict(), build_strategy_dispatch_evidence(dispatch), _policy(), run_id=control.run_id)
        assert not immediate.ok and memory.immutable_snapshot()["revision"] == 0
