"""AP1 with an isolated Resident sensor port and real profile/pixel evaluation."""
from dataclasses import replace

import pytest

from automation_studio.unified_perception import UnifiedPerceptionSceneSource, resident_fact_demand
from tests.ic5_fixtures import recording_observation_port
from tests.test_door_exam import DoorBoard, _permit, _services, observe_board, prepared_door
from tests.test_layer6f_scene_room_state_classifier_product_closure import _frame_provider
from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse


def interrupt(reuse, case):
    if case == "revoke":
        reuse.permission.set_enabled(reuse.request["permission_profile_id"], enabled=False,
            expected_profile_revision=reuse.request["expected_permission_revision"])
    elif case == "drift":
        reuse.target["window_generation"] += 1


def teach_switch(tmp_path, board, key):
    service, ref, _, host, *_ = _services(tmp_path, key=key)
    board.teach(key)
    observe_board(host, board, lambda: [ord(key.upper())] if host._terminal is not None else [])
    result = service.verify(body_action_ref=ref, backend_id="targeted_win32_message",
        capability_id="switch." + key, display_name=key, goal_intent=board.intent,
        operator_confirmed_real_input=True, **board.lesson(key))
    assert result["ok"], result
    candidate = result["candidate"]
    service.approve_and_admit(candidate_id=candidate["candidate_id"],
                              expected_candidate_hash=candidate["candidate_hash"])


def switch_source(reuse, board, allowed):
    observers = [dict(observer_id=f"sensor{i}", observer_type="rgb_color_region",
        params=dict(target_rgb=list(color), tolerance=0, min_pixels=1),
        output=dict(kind="presence_flag", scene_path=board.paths[i]))
        for i, color in enumerate(board.colors)]
    reuse.request.update(completion_policy="stepwise_verified_goal",
        observer_ids=[o["observer_id"] for i, o in enumerate(observers) if i in allowed])

    def capture(*, frame_id, region=None):
        for vk in reuse.released_keys[len(board.events):]:
            board.release(chr(vk).lower())
        pixels = bytearray(8 * 8 * 3)
        for i in board.lit:
            pixels[3*i:3*i+3] = bytes(board.colors[i])
        return replace(_frame_provider(frame_id=frame_id), data=bytes(pixels))

    return UnifiedPerceptionSceneSource(profile=dict(source_id="panel", coordinate_space="window_client",
        observers=observers, minimum_confidence=0.1), capture_provider=capture, run_id="isolated")


@pytest.mark.parametrize("available, fault", [
    (0, "unlisted"), (1, "unlisted"), (None, "unlisted"), (None, "null"),
    (0, "none"), (1, "none"), (1, "stale"), (1, "missing"), (1, "revoke"),
])
def test_alternative_requirements_are_not_conjunctive(tmp_path, reuse, available, fault):
    board = DoorBoard()
    board.wiring = dict(f=2, g=2, h=3, j=4)
    board.requires = lambda key: {"f": 0, "g": 1}.get(key)
    for key in board.wiring:
        teach_switch(tmp_path, board, key)
    ids = ["switch." + k for k in reversed(board.wiring)]
    _permit(reuse, *ids)
    board.reset()
    if available is not None:
        board.lit.add(available)
    reuse.request["goals"][0].update(goal_intent=board.intent, capability_ids=ids,
        goal_predicate=dict(kind="scene_state_predicate", **board.predicate(board.goal)))
    source = switch_source(reuse, board, {available, 2, 3, 4} if fault == "unlisted" else range(5))
    original = reuse.host._environment_context.observe_fresh_once

    samples = []

    def observe():
        item = original()
        item.scene_state["ui"] = source.observe_scene_state(require_fresh_frame=True)["ui"]
        selected = set(resident_fact_demand.get().selected.values())
        samples.append(selected)
        if fault == "null":
            for field in ("badge", "lock"):
                if field in item.scene_state["ui"]:
                    item.scene_state["ui"][field]["active"] = None
        if "sensor0" in selected:
            if fault == "stale":
                item.scene_state["fresh"] = False
            elif fault == "missing":
                item.scene_state["ui"].pop("badge")
            elif fault == "revoke":
                interrupt(reuse, fault)
        return item

    recording_observation_port(reuse.host, observe)
    assert reuse.session.start(reuse.request).accepted
    end = reuse.session.wait_terminal(timeout_s=15)
    assert all(not (s & {"sensor3", "sensor4"}) for s in samples)
    if fault == "revoke":
        assert end["state"] == "FAILED" and not reuse.native_calls
        assert "PERMISSION_REJECTED" in end["reason"]
    elif available is None:
        assert end["state"] == "OBSERVATION_UNCERTAIN" and not reuse.native_calls
        assert all(path in end["reason"] for path in board.paths[:2])
    else:
        assert end["state"] == "COMPLETED", end["reason"]
        assert board.events == ["fg"[available]] and board.goal in board.lit
        assert reuse.native_calls == [False, True]
        assert reuse.outcomes[0].receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]


@pytest.mark.parametrize("case", ["revoke", "drift"])
def test_polling_hard_stop(reuse, prepared_door, case):
    original = reuse.host._environment_context.observe_fresh_once
    calls = []

    def observe():
        item = original()
        calls.append(1)
        item.scene_state.pop("ui")
        if len(calls) == 2:
            interrupt(reuse, case)
        return item

    recording_observation_port(reuse.host, observe)
    assert reuse.session.start(reuse.request).accepted
    end = reuse.session.wait_terminal(timeout_s=10)
    assert end["state"] == "FAILED" and len(calls) == 2 and not reuse.native_calls, end["reason"]
    records = reuse.episodes.query(session_id=end["session_id"])["records"]
    assert len(records) == 1 and end["reason"] in str(records[0]["outcome"])


@pytest.mark.parametrize("case", ["normal", "stale", "empty", "failure", "none", "all_bad", "revoke", "drift", "after"])
def test_fact_selection(reuse, prepared_door, case):
    board, _ = prepared_door
    board.reset()
    observed = []

    def lamp(name, index, **kwargs):
        return dict(observer_id=name, observer_type="rgb_color_region",
                    params=dict(target_rgb=list(board.colors[index]), tolerance=0, min_pixels=1),
                    output=dict(kind="presence_flag", scene_path=board.paths[index]), **kwargs)

    observers = [lamp("foreign", 1, activation_scope="other"), lamp("disabled", 1, enabled=False),
                 lamp("unlisted", 1), lamp("bell", 3), lamp("light", 4), lamp("a", 1),
                 lamp("b", 1), lamp("c", 2), lamp("d", 0)]
    reuse.request["observer_ids"] = [o["observer_id"] for o in observers if o["observer_id"] != "unlisted"
                                     and not (case == "none" and o["observer_id"] in ("a", "b"))]

    def capture(*, frame_id, region=None):
        for vk in reuse.released_keys[len(board.events):]:
            board.release(chr(vk).lower())
        pixels = bytearray(8 * 8 * 3)
        for i in board.lit:
            pixels[3*i:3*i+3] = bytes(board.colors[i])
        return replace(_frame_provider(frame_id=frame_id), data=bytes(pixels))

    source = UnifiedPerceptionSceneSource(profile=dict(source_id="panel", coordinate_space="window_client",
        observers=observers, minimum_confidence=0.1), capture_provider=capture, run_id="isolated")
    original = reuse.host._environment_context.observe_fresh_once

    def observe():
        item = original()
        scene = source.observe_scene_state(require_fresh_frame=True)
        item.scene_state["ui"] = scene.get("ui", {})
        chosen = set(resident_fact_demand.get().selected.values())
        observed.append(chosen)
        if "a" in chosen:
            interrupt(reuse, case)
            if case == "stale":
                item.scene_state["fresh"] = False
            elif case == "failure":
                return dict(ok=False, reason="sensor unavailable")
        if "a" in chosen and case == "after" and 1 in board.lit:
            item.scene_state["ui"].pop("lock")
        if ("a" in chosen and case == "empty") or case == "all_bad":
            item.scene_state["ui"].pop("lock", None)
        return item

    recording_observation_port(reuse.host, observe)
    assert reuse.session.start(reuse.request).accepted
    end = reuse.session.wait_terminal(timeout_s=15)
    assert observed and observed[0] == {"c"}, (end["reason"], observed)
    assert all(s <= {"a", "b", "c", "d"} for s in observed)
    if case in ("none", "all_bad"):
        assert end["state"] == "OBSERVATION_UNCERTAIN" and not reuse.native_calls
        assert board.paths[1] in end["reason"] and "attempted=" in end["reason"], end["reason"]
        if case == "all_bad":
            assert "a,b" in end["reason"]
    elif case in ("revoke", "drift"):
        assert end["state"] == "FAILED" and not reuse.native_calls, end["reason"]
        assert len(observed) == 2
    else:
        assert end["state"] == "COMPLETED", (end["reason"], observed)
        assert board.goal in board.lit and reuse.native_calls == [False, True] * 3
        if case == "after":
            assert "b" in observed[-1]
        elif case != "normal":
            assert sum("a" in s for s in observed) == 1 and "b" in observed[-1]
        assert all(o.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] for o in reuse.outcomes)
