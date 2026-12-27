"""Isolated approved assets, real AP1, SC3/4, Resident, compiler and Runner."""
from dataclasses import replace
import json
from pathlib import Path
import time
from random import Random

import pytest
from PIL import Image

from automation_studio.blueprint_v2 import (BlueprintV2Node, BlueprintV2Edge, load_blueprint_v2, save_blueprint_v2)
from automation_studio.canonical_blueprint_interface import BlueprintInterfaceBinding
from automation_studio.learned_capability_manifest import (
    LearnedCapabilityManifest, compute_learned_capability_content_hash,
    save_learned_capability_manifest, load_learned_capability_manifest,
)
from automation_studio.learned_capability_dependency_closure import (
    build_learned_capability_dependency_closure, write_dependency_closure_manifest,
)
from automation_studio.supervised_autonomous_practice import PracticeSessionRequest, PracticeSessionError
from tests.ic5_fixtures import recording_observation_port
from tests.test_a1_single_window_semantic_mouse import (
    BACKEND, InputBackend, InputService, _saved_project, _success_result, CanonicalApplicationRunService,
)
from tests.test_canonical_yolo_action_target_product import FrameProvider, _project, _services
from tests.test_s6_1a_input_release_truth_reproduction import _WindowService, _lease
from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse
from tests.test_i_goal_reuse import (
    _permit, _capability_asset, _predicate, WindowCapture,
    BEHAVIOR_PROMOTION_METADATA_SCHEMA, BEHAVIOR_PROMOTION_CONTRACT,
)
from tests.test_sc4_proposal_existing_composition_product_closure import _file_sha
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryManifestAsset


def test_stepwise_requires_one_goal(reuse):
    request = reuse.request
    request["goals"].append(dict(request["goals"][0], goal_spec_id="another"))
    assert len(PracticeSessionRequest.from_dict(request).goals) == 2
    request["completion_policy"] = "stepwise_verified_goal"
    with pytest.raises(PracticeSessionError, match="exactly one goal"):
        PracticeSessionRequest.from_dict(request)


BUTTONS = {"click.prepare": 26, "click.a": 39, "click.b": 53}


def _icon(name):
    return Image.frombytes("RGB", (8, 6), Random(name).randbytes(144))


def _asset(root, name, effect, requires, env, *, mode):
    row = _capability_asset(root, name, effect_path=effect, admission_state="approved",
        required_predicates=[_predicate(requires, True)] if requires else [],
        promotion_metadata=dict(schema=BEHAVIOR_PROMOTION_METADATA_SCHEMA,
                                contract=BEHAVIOR_PROMOTION_CONTRACT, behavior_revision_id=name))
    path = root / row.blueprint_relative_path
    manifest_path = root / row.manifest_relative_path
    shell = load_blueprint_v2(path)
    p = _project("vision.template_match")
    p.entry_node = ""
    p.node_map()["target"].params.update(max_issue_source_frame_age_ms=0 if mode == "unbounded" else 1500,
                                        allow_fallback=mode == "fallback")
    p.node_map()["asset"].params["path"] = name + ".png"
    p.nodes = [n for n in p.nodes if n.id != "start"]
    p.edges = [e for e in p.edges if e.id not in ("start", "target_missing")]
    p.nodes.append(BlueprintV2Node("report", "core.log", params={"message": "no button"}))
    if name == "click.a":
        p.edges = [e for e in p.edges if e.id != "miss"]
        p.edges.append(BlueprintV2Edge("miss", "exec", "observe", "failure", "report", "exec_in"))
    p.nodes.append(BlueprintV2Node("delay", "core.wait", params={"seconds": .001}))
    p.edges.extend([BlueprintV2Edge("report", "exec", "target", "failure", "report", "exec_in"),
                    BlueprintV2Edge("delay", "exec", "report", "success", "delay", "exec_in"),
                    BlueprintV2Edge("fail", "exec", "delay", "success", "missing", "exec_in")])
    a1 = _saved_project()
    p.resources.extend(r for r in a1.resources if r.id in ("policy", "transport", "window"))
    p.nodes.extend(n for n in a1.nodes if n.id in ("policy", "transport", "window"))
    p.edges.extend(e for e in a1.edges if e.id in ("transport_click", "policy_click"))
    if mode == "channel":
        p.nodes.append(BlueprintV2Node("channel", "core.wait", params={"seconds": 1.6}))
        p.edges = [e for e in p.edges if e.id != "clicked"]
        p.edges.extend([BlueprintV2Edge("clicked", "exec", "click", "success", "channel", "exec_in"),
                        BlueprintV2Edge("finish", "exec", "channel", "success", "done", "exec_in")])
    p.blueprint_interface = replace(shell.blueprint_interface, bindings=[
        BlueprintInterfaceBinding("start", "observe", "exec_in"),
        BlueprintInterfaceBinding("completed", "done", "success")])
    p.project_capability_exports = shell.project_capability_exports
    p.project_capability_exports[0].metadata["side_effect_policy"] = "SEND_INPUT"
    p.meta = shell.meta
    save_blueprint_v2(p, path)
    raw = load_learned_capability_manifest(manifest_path).to_dict()
    raw["executable_blueprint_ref"]["blueprint_sha256"] = _file_sha(path)
    raw["side_effect_policy"] = "SEND_INPUT"
    raw["applicability"].update(learning_scope_id="scope.reuse", environment_contract_id=env,
                                allowed_side_effect_policies=["SEND_INPUT"], composition_family="verified_visual_click")
    raw["intent_signature"]["environment_contract_id"] = env
    raw["preconditions"][0]["contract_id"] = env
    raw["preconditions"][1]["one_of"] = ["SEND_INPUT"]
    raw["content_hash"] = compute_learned_capability_content_hash(raw)
    save_learned_capability_manifest(LearnedCapabilityManifest.from_dict(raw), manifest_path, overwrite=True)
    _icon(name).save(path.parent / (name + ".png"))
    closure = write_dependency_closure_manifest(build_learned_capability_dependency_closure(path),
                                                path.with_suffix(".dependencies.json"))
    return LearnedBehaviorLibraryManifestAsset(
        name, name, row.revision, raw["content_hash"], str(path), str(manifest_path),
        _file_sha(path), _file_sha(manifest_path), source_kind="authored_saved_blueprint",
        source_reference=name, evidence_ids=("fixture",), membership_policy_id="policy.fixture",
        dependency_closure_path=str(closure), dependency_closure_sha256=_file_sha(closure))


@pytest.mark.parametrize("case", [
    "attack", "reverse", "clear", "takeover", "handoff_takeover", "revoke", "drift", "missing", "no_effect",
])
def test_t8_starport(reuse, monkeypatch, case):
    """A click starts a 1.6 s channel. The isolated window publishes an attack mid-channel."""
    env = reuse.host.begin_fresh_cognition_applicability_context().environment_contract_id
    effects = dict(zip(BUTTONS, ("front", "right", "left")))
    assets = [_asset(reuse.library.root, key, "ui." + effect, "", env,
                     mode="channel" if effect == "front" else "normal")
              for key, effect in effects.items() if case != "missing" or effect != "right"]
    assert reuse.library.register_manifest_assets(assets).ok
    ids = list(BUTTONS) if case != "missing" else ["click.prepare", "click.b"]
    _permit(reuse, *ids, max_actions=6)
    main = reuse.request["goals"][0]
    main.update(goal_intent="generic_action", composition_family="verified_visual_click", capability_ids=ids)
    def goal(name, priority):
        return dict(main, goal_spec_id=name, watch_priority=priority, watch_preempt=bool(priority),
                    urgent_path="ui.urgent" if name == "left" else "",
                    goal_predicate=dict(kind="scene_state_predicate", scene_path="ui."+name,
                                        operator="eq", expected=True, require_fresh=True))
    reuse.request.update(completion_policy="stepwise_verified_goal",
                         goals=[goal("front", 0), goal("right", 2), goal("left", 1)])
    board = dict(front=False, right=True, left=True, urgent=False)
    actions, alarms, admitted = [], [], []
    original = reuse.host._environment_context.observe_fresh_once
    def observe():
        sample = original()
        if alarms and case == "clear":
            board["right"] = True
        if actions and actions[-1] == "front":
            board["front"] = time.monotonic() - admitted[-1] >= 1.5
        sample.scene_state["ui"] = board.copy()
        return sample
    recording_observation_port(reuse.host, observe)

    class Backend(InputBackend):
        name = BACKEND
        def execute(self, request):
            if request.dispatch_preparation_completed:
                assert request.dispatch_preparation_completed(time.monotonic())["admitted"]
            assert request.dispatch_final_admission(time.monotonic())["admitted"]
            x = request.metadata["action_target"]["x"]
            action = effects[next(k for k in BUTTONS if BUTTONS[k] == x)]
            actions.append(action)
            admitted.append(time.monotonic())
            if action != "front" and case != "no_effect":
                board[action] = True
            return _success_result(request, foreground_activated=True)

    class Windows(_WindowService):
        def list_windows(self, **kwargs):
            return [_lease().to_window_info()]
        def get_window_info(self, hwnd):
            return _lease().to_window_info()

    def services(request):
        provider = WindowCapture()
        provider.image.paste("black", (0, 0, 80, 60))
        for name, x in BUTTONS.items():
            provider.image.paste(_icon(name), (x-4, 24))
        inputs = InputService()
        inputs.register_backend(Backend())
        return replace(_services(provider), input_window_service=Windows(), input_service=inputs,
                       scene_state_provider=advance)
    monkeypatch.setattr(CanonicalApplicationRunService, "_build_application_services", staticmethod(services))

    def advance(**kwargs):
        run_id = reuse.host.health().active_run_id
        if admitted and not alarms and time.monotonic() - admitted[0] >= .6:
            alarms.append(run_id)
            board.update(right=False, left=case != "reverse", urgent=case == "reverse")
            if case == "takeover":
                reuse.session.takeover(session_id=reuse.session.status()["session_id"])
            if case == "revoke":
                reuse.permission.set_enabled(reuse.profile.profile_id, enabled=False,
                    expected_profile_revision=reuse.request["expected_permission_revision"])
            if case == "drift":
                reuse.target["window_generation"] += 1
        now = time.monotonic()
        frame = str(time.perf_counter_ns())
        scene = dict(frame_id=frame, observed_at_ms=int(now*1000), fresh=True, ui=board.copy(),
                     perception={"frame_manifest": dict(frame_id=frame, captured_at_monotonic=now,
                        window_generation=reuse.target["window_generation"],
                        source_generation=reuse.target["binding_generation"])})
        assert reuse.host._authoritative_visual_handoff.publish_active_run_scene_state(run_id, scene)
        return scene
    if case == "handoff_takeover":
        command = reuse.host.command
        def take_over(run_id, op, *, reason):
            result = command(run_id, op, reason=reason)
            if reason.startswith("STEPWISE_WATCH_PREEMPTED:"):
                reuse.session.takeover(session_id=reuse.session.status()["session_id"])
            return result
        monkeypatch.setattr(reuse.host, "command", take_over)
    result = reuse.session.start(reuse.request)
    assert result.accepted, result.reason
    end = reuse.session.wait_terminal(timeout_s=14)
    rows = reuse.episodes.query(session_id=end["session_id"])["records"]
    assert alarms and actions, (end["reason"], actions, [o.receipt.error for o in reuse.outcomes])
    expected = {"attack": ["right", "front"], "clear": ["front"], "reverse": ["left", "right", "front"]}
    state = "COMPLETED" if case in expected else "TAKEN_OVER" if case.endswith("takeover") else "FAILED"
    assert end["state"] == state, (end["reason"], actions, [r["outcome"] for r in rows])
    if case == "missing":
        assert len(rows) == 2 and end["reason"] == "NO_SEMANTIC_COMPOSITION_WITHIN_BOUNDS"
    assert actions == ["front", *expected.get(case, ["right"] if case == "no_effect" else [])], end["reason"]
    assert len(reuse.outcomes) == len(actions)
    assert all(o.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] for o in reuse.outcomes)
    assert len({o.run_id for o in reuse.outcomes}) == len(actions)
    assert reuse.outcomes[0].receipt.run_state == "cancelled"
    assert 500 <= reuse.outcomes[0].result.run_elapsed_ms < 1600
    assert alarms == [reuse.outcomes[0].run_id]
    runs = [r for r in rows if r["canonical_run"]["run_id"]]
    assert [r["canonical_run"]["run_id"] for r in runs] == [o.run_id for o in reuse.outcomes]
    if case == "no_effect":
        assert runs[-1]["outcome"]["class"] == "failure"
        assert not runs[-1]["postcondition"]["verification"]["observed"]
        return
    assert all(r["outcome"]["class"] == "success" and r["postcondition"]["verification"]["outcome"] == "CONFIRMED"
               for r in runs[1:])
    if case in expected:
        assert runs[0]["outcome"]["class"] == "cancelled"
        assert runs[0]["postcondition"]["verification"]["interruption"]["watch"] == (
            "left" if case == "reverse" else "right")
    if len(actions) > 1:
        assert admitted[1] - admitted[0] < 1.6


@pytest.mark.parametrize("mode", [
    "miss", "unchanged", "blocked", "unavailable", "stale", "synthetic", "cycle", "fallback", "unbounded",
    "mixed", "mixed_return", "mixed_revoke",
])
def test_click_stepwise(reuse, monkeypatch, mode, tmp_path):
    root = reuse.library.root
    env = reuse.host.begin_fresh_cognition_applicability_context().environment_contract_id
    ids = list(BUTTONS)
    mixed = mode.startswith("mixed")
    ready_path = "ui.ready.active" if mixed else "ui.ready"
    done_path = "ui.done.active" if mixed else "ui.done"
    assets = [_asset(root, name, done_path if i else ready_path, ready_path if i else "", env,
                     mode=mode)
              for i, name in enumerate(ids) if i or not mixed]
    if mixed:
        assets.append(_asset(root, "click.alternate", done_path, "ui.aux.active", env, mode=mode))
    result = reuse.library.register_manifest_assets(assets)
    assert result.ok, result
    keyboard_services = CanonicalApplicationRunService._build_application_services
    if mixed:
        from tests.test_k_autonomous_observation import DoorBoard, switch_source, teach_switch
        switches = DoorBoard()
        switches.intent = "generic_action"
        switches.paths = (ready_path, done_path, *switches.paths[2:])
        switches.wiring = dict(f=0, g=2, h=3, j=4)
        for key in switches.wiring:
            teach_switch(tmp_path, switches, key)
        switches.reset()
        source = switch_source(reuse, switches, range(5))
        ids[0] = "switch.f"
    allowed = ["switch.j", "click.b", "switch.g", "click.alternate", "switch.h", "click.a", "switch.f"] if mixed else ids
    _permit(reuse, *allowed, max_actions=5)
    reuse.request["completion_policy"] = "stepwise_verified_goal"
    reuse.request["goals"][0].update(goal_intent="generic_action", composition_family="verified_visual_click",
        capability_ids=allowed, goal_predicate=dict(kind="scene_state_predicate", scene_path=done_path,
                                              operator="eq", expected=True, require_fresh=True))
    if mode == "mixed_return":
        goal = reuse.request["goals"][0]
        goal["composition_family"] = "verified_atomic_side_effect"
        goal["goal_predicate"]["scene_path"] = switches.paths[2]
    calls, plans = [], []
    board = {"ready": False, "done": False}
    original = reuse.host._environment_context.observe_fresh_once
    if mode == "cycle":
        # Lose the verified prerequisite before replanning, with both suffixes still available.
        pace = reuse.session._pace_before_next_attempt

        def reset(request):
            board["ready"] = False
            return pace(request)
        monkeypatch.setattr(reuse.session, "_pace_before_next_attempt", reset)

    def observe():
        time.sleep(.02)
        sample = original()
        if mixed:
            sample.scene_state["ui"] = source.observe_scene_state(require_fresh_frame=True)["ui"]
            board["ready"] = 0 in switches.lit
            if mode == "mixed_revoke" and board["ready"] and reuse.permission.get_profile(reuse.profile.profile_id).enabled:
                reuse.permission.set_enabled(reuse.profile.profile_id, enabled=False,
                    expected_profile_revision=reuse.request["expected_permission_revision"])
            return sample
        sample.scene_state["ui"] = board.copy()
        return sample

    recording_observation_port(reuse.host, observe)

    class Backend(InputBackend):
        name = BACKEND

        def execute(self, request):
            assert request.action == "mouse_click" and request.hwnd == 4242
            if request.dispatch_preparation_completed:
                assert request.dispatch_preparation_completed(time.monotonic())["admitted"]
            assert request.dispatch_final_admission(time.monotonic())["admitted"]
            target = request.metadata["action_target"]
            assert target["coordinate_space"] == "window_client" and target["y"] == 27
            button = next(key for key, x in BUTTONS.items() if x == target["x"])
            calls.append(button)
            if button == "click.prepare":
                board["ready"] = True
            elif button == "click.b" and board["ready"]:
                board["done"] = True
                if mixed:
                    switches.lit.add(1)
            return _success_result(request, foreground_activated=True)

    class Windows(_WindowService):
        def list_windows(self, **kwargs):
            return [_lease().to_window_info()]

        def get_window_info(self, hwnd):
            assert hwnd == 4242
            return _lease().to_window_info()

    class Unavailable(WindowCapture):
        def capture_frame(self, **kwargs):
            raise RuntimeError("observer unavailable")

    def services(request):
        meta = json.loads(Path(request.project_path).read_text(encoding="utf-8"))["meta"]
        name = meta["semantic_composition_product_closure"]["exact_capability_refs"][0].split("@")[0]
        plans.append(name)
        if name.startswith("switch."):
            return keyboard_services(request)
        provider = FrameProvider() if mode == "synthetic" else WindowCapture()
        if mode == "unavailable":
            provider = Unavailable()
        if mode == "stale":
            provider.stale = True
        # Render the same board whichever plan was selected.
        provider.image.paste("black", (0, 0, 80, 60))
        visible = ids[1:] if board["ready"] else ([] if mixed else ids[:1])
        if mode == "synthetic" or (board["ready"] and mode == "blocked"):
            visible = []
        for button in visible:
            if mode != "miss" or button != "click.a":
                provider.image.paste(_icon(button), (BUTTONS[button] - 4, 24))
        inputs = InputService()
        inputs.register_backend(Backend())
        return replace(_services(provider), input_window_service=Windows(), input_service=inputs)

    monkeypatch.setattr(CanonicalApplicationRunService, "_build_application_services", staticmethod(services))
    assert reuse.session.start(reuse.request).accepted
    end = reuse.session.wait_terminal(timeout_s=15)
    if mode == "mixed_revoke":
        assert end["state"] == "FAILED" and "PERMISSION_REJECTED" in end["reason"], end["reason"]
        assert plans == ["switch.f"] and not calls and reuse.native_calls == [False, True]
        assert reuse.outcomes[0].receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        return
    if mixed:
        assert end["state"] == "COMPLETED", end["reason"]
        assert plans == ids + (["switch.g"] if mode == "mixed_return" else [])
        assert calls == ids[1:] and reuse.native_calls == [False, True] * (2 if mode == "mixed_return" else 1)
        assert all(o.receipt.unique_runner and o.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
                   for o in reuse.outcomes)
        return
    if mode in {"fallback", "unbounded"}:
        assert not plans and not calls
        code = "SC4_MATCHED_CLICK_TARGET_REQUIRED" if mode == "fallback" else "SC4_CLICK_FRAME_AGE_LIMIT_REQUIRED"
        assert len(reuse.admissions) == 1 and end["reason"].endswith(code)
        return
    if mode == "cycle":
        assert plans == calls == ids[:1] and end["reason"] == "STEPWISE_STATE_CYCLE"
        assert reuse.outcomes[0].receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        return
    if mode in {"unavailable", "stale", "synthetic"}:
        assert end["state"] == "FAILED" and plans == ids[:1] and not calls
        assert not reuse.outcomes[0].receipt.failure_provenance.get("evaluated_recognition_miss")
        assert reuse.outcomes[0].receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        return
    assert plans == ids, (end["reason"], [a.materialization.detail for a in reuse.admissions],
                          [o.receipt.error for o in reuse.outcomes])
    assert all(o.receipt.unique_runner and o.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
               for o in reuse.outcomes)
    assert len(reuse.outcomes) == 3
    if mode != "unchanged":
        cause = reuse.outcomes[1].receipt.failure_provenance
        assert cause["runner_owned"] and cause["evaluated_recognition_miss"]
        assert cause["cause_node_id"].endswith("/observe")
        assert not reuse.outcomes[1].result.input_results
    if mode == "blocked":
        assert reuse.outcomes[2].receipt.failure_provenance["cause_node_id"].endswith("/target")
        assert end["reason"] == "NO_ALTERNATIVE_AFTER_UNOBSERVED_EFFECT"
        assert calls == ids[:1]
    else:
        assert end["last_postcondition_verification"]["observed"], end["reason"]
        assert calls == (ids if mode == "unchanged" else ids[::2])
