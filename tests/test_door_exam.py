import json

import pytest

from tests.ic5_fixtures import recording_observation_port
from tests.test_i_goal_reuse import _permit
from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse
from tests.test_v4_500_0_verified_gameplay_skill_binding import _services
from tools.door_exam import DoorBoard, score


def observe_board(host, board, released):
    original = host._environment_context.observe_fresh_once

    def observe():
        sample = original()
        for vk in released()[len(board.events):]:
            board.release(chr(vk).lower())
        sample.scene_state["ui"] = {path.split(".")[1]: {"active": i in board.lit}
                                    for i, path in enumerate(board.paths)}
        return sample

    recording_observation_port(host, observe)


def test_first_unlock_failure_consumes_key_and_does_not_open_door():
    board = DoorBoard()
    acquire, a, b, push, bell, light = sorted(board.keys, key=board.wiring.get)
    for mode in (2, 3):
        board.reset(mode)
        for key in (bell, light, acquire, a, push):
            board.release(key)
        assert board.lit == {3, 4} and board.blocked == [push]
        for key in (acquire, a, acquire, b, push):
            board.release(key)
        assert (board.goal in board.lit) == (mode == 2)


@pytest.fixture
def prepared_door(tmp_path, reuse):
    return prepare_board(tmp_path, reuse, DoorBoard(), "door")


def prepare_board(tmp_path, reuse, board, prefix):
    ids = {k: prefix + "." + k for k in board.keys}
    for key in board.keys:
        service, ref, _, host, *_ = _services(tmp_path, key=key)
        board.teach(key)
        observe_board(host, board, lambda: [ord(key.upper())] if host._terminal is not None else [])
        result = service.verify(body_action_ref=ref, backend_id="targeted_win32_message",
            capability_id=ids[key], display_name=key, goal_intent=board.intent,
            operator_confirmed_real_input=True, **board.lesson(key))
        assert result["ok"], result
        c = result["candidate"]
        service.approve_and_admit(candidate_id=c["candidate_id"], expected_candidate_hash=c["candidate_hash"])

    _permit(reuse, *ids.values(), max_actions=6)
    reuse.request["completion_policy"] = "stepwise_verified_goal"
    goal = reuse.request["goals"][0]
    goal.update(goal_intent=board.intent, capability_ids=list(ids.values()),
                goal_predicate=dict(kind="scene_state_predicate", **board.predicate(board.goal)))
    observe_board(reuse.host, board, lambda: reuse.released_keys)
    return board, ids


@pytest.mark.parametrize("mode", range(len(DoorBoard.modes)))
def test_ap1_door(tmp_path, reuse, prepared_door, mode, monkeypatch):
    board, ids = prepared_door
    board.reset(mode)
    routes = []
    activate = reuse.activation.activate

    def record_plan(**kwargs):
        result = activate(**kwargs)
        if result.activated:
            route = result.proposal["planned_route"]
            assert result.proposal["steps"] == route[:1]
            routes.append([step["capability_id"] for step in route])
        return result

    monkeypatch.setattr(reuse.activation, "activate", record_plan)
    assert reuse.session.start(reuse.request).accepted
    end = reuse.session.wait_terminal(timeout_s=15)
    records = reuse.episodes.query(session_id=end["session_id"])["records"]
    assert reuse.admissions and reuse.admissions[0].materialized, end["reason"]
    plans = [a.materialization for a in reuse.admissions if a.materialized]
    calls = [[step.capability_id for step in plan.resolved_steps] for plan in plans]
    report = score(board, end, calls, records, ids)
    report["routes_before_dispatch"] = routes
    report["planned"] = [board.wiring[k[-1]] for k in routes[0]] == {1: [1, 2], 4: [2]}.get(mode, [0, 1, 2])
    report["native_calls"] = reuse.native_calls
    (tmp_path / "door-result.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    assert report["planned"], report
    assert report["passed"], (end["reason"], board.events, [r["outcome"] for r in records])
    assert reuse.native_calls == [False, True] * len(board.events)
    goal_id = reuse.request["goals"][0]["goal_spec_id"]
    for row, key in zip(records, board.events):
        assert (row["goal_spec_id"] == goal_id) == (board.wiring[key] == board.goal)


@pytest.mark.parametrize("stop", ["legacy", "budget", "takeover", "revoke"])
def test_stepwise_does_not_extend_authority(reuse, prepared_door, stop, monkeypatch):
    check_stepwise_stop(reuse, prepared_door[0], stop, monkeypatch, {0})


def check_stepwise_stop(reuse, board, stop, monkeypatch, initial_effects):
    board.reset(0)
    if stop == "legacy":
        reuse.request["completion_policy"] = "first_observed_success"
    elif stop == "budget":
        reuse.request["requested_budget"]["max_actions"] = 1
    else:
        pace = reuse.session._pace_before_next_attempt

        def interrupt(request):
            if stop == "takeover":
                reuse.session.takeover(session_id=reuse.session.status()["session_id"])
            else:
                reuse.permission.set_enabled(request.permission_profile_id, enabled=False,
                    expected_profile_revision=request.expected_permission_revision)
            return pace(request)
        monkeypatch.setattr(reuse.session, "_pace_before_next_attempt", interrupt)
    assert reuse.session.start(reuse.request).accepted
    end = reuse.session.wait_terminal(timeout_s=15)
    if stop == "legacy":
        assert "LIVE_EXECUTION_POLICY_REQUIRED" in end["reason"]
        assert not reuse.native_calls
        return
    assert reuse.native_calls == [False, True]
    assert len(board.lit) == 1 and board.lit <= initial_effects
    assert reuse.outcomes[0].receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    if stop == "budget":
        assert end["reason"] == "PRACTICE_SESSION_ACTION_BUDGET_EXHAUSTED"
    elif stop == "takeover":
        assert end["state"] == "TAKEN_OVER"
    else:
        assert "PERMISSION_REJECTED" in end["reason"]
