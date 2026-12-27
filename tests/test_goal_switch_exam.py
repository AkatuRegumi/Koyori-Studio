from copy import deepcopy
import json
import os
from types import SimpleNamespace
from unittest.mock import create_autospec

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest

from automation_studio.blueprint_runtime_product import compile_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.nodes import default_registry
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.practice_permission import PracticePermissionProfile
from automation_studio.supervised_autonomous_practice import PracticeSessionRequest
from automation_studio.unified_perception import DeclarativeObserverProfile, _observe_rgb_color
from tests.test_blueprint_debug_navigation import app
from tests.test_i_goal_reuse import _permit
from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse
from tests.test_v4_500_0_verified_gameplay_skill_binding import _services
from tools.goal_switch_exam import Board, COLORS, Exam, KEYS, grade, observation_asset


def test_exam_episode_read_budget_does_not_slow_status_or_cancel(tmp_path, monkeypatch):
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path,
                                              control_timeout_s=.35, lifecycle_read_timeout_s=4)
    budgets = []

    def request(client, operation, payload):
        budgets.append(client.timeout_s)
        return {"ok": True, "result": {}}

    monkeypatch.setattr(type(controller._client()), "request", request)
    controller.query_practice_episodes(session_id="trial", limit=7)
    controller.practice_session_status()
    controller.cancel_practice_session(session_id="trial")
    assert budgets == [4, .35, .35]


def test_live_board_pixels_and_saved_observer(tmp_path, app):
    path = observation_asset(tmp_path)
    compile_blueprint_product(load_blueprint_v2(path), source_path=path, registry=default_registry())
    profile = next(r["value"] for r in json.loads(path.read_text(encoding="utf-8"))["resources"]
                   if r["resource_type"] == "observer_profile")
    observers = [DeclarativeObserverProfile.from_dict(item) for item in profile["observers"]]
    window = Exam(None, tmp_path)
    window.show()
    app.processEvents()
    window.busy = True
    for goal in range(2):
        window.board.reset(goal)
        window.render_lamps()
        first, second = [k for k in KEYS if window.board.wiring[k] == goal]
        for key in (first, first, second):
            QTest.keyClick(window, Qt.Key(ord(key.upper())))
            pixel = window.lamps[goal].grab().toImage().pixelColor(10, 10)
            assert (pixel.getRgb()[:3] == COLORS[goal]) == (key == second)
            image = window.grab().toImage().convertToFormat(QImage.Format_RGB888)
            data = bytes(image.constBits())
            frame = SimpleNamespace(content_size=(image.width(), image.height()), pixel_format="rgb",
                payload=b"".join(data[i:i + image.width()*3] for i in range(0, len(data), image.bytesPerLine())))
            for i, observer in enumerate(observers):
                seen = _observe_rgb_color(frame, observer)
                assert seen.matched == (i == goal and key == second)
                assert seen.matched or seen.authoritative_negative
    window.ready()
    window.close()


@pytest.mark.parametrize("starport", [False, True])
def test_door_exam_teaching_and_failed_unlock_pixels(tmp_path, app, starport):
    window = Exam(None, tmp_path, door=not starport, starport=starport)
    board = window.board
    path = observation_asset(tmp_path, board.paths, board.colors)
    compile_blueprint_product(load_blueprint_v2(path), source_path=path, registry=default_registry())
    profile = next(r["value"] for r in json.loads(path.read_text(encoding="utf-8"))["resources"]
                   if r["resource_type"] == "observer_profile")
    observers = [DeclarativeObserverProfile.from_dict(item) for item in profile["observers"]]
    window.show()
    window.busy = True

    def check_pixels():
        window.render_lamps()
        image = window.grab().toImage().convertToFormat(QImage.Format_RGB888)
        data = bytes(image.constBits())
        frame = SimpleNamespace(content_size=(image.width(), image.height()), pixel_format="rgb",
            payload=b"".join(data[i:i + image.width()*3] for i in range(0, len(data), image.bytesPerLine())))
        assert {i for i, obs in enumerate(observers) if _observe_rgb_color(frame, obs).matched} == board.lit

    for key in board.keys:
        board.teach(key)
        check_pixels()
        QTest.keyClick(window, Qt.Key(ord(key.upper())))
        assert board.wiring[key] in board.lit
        check_pixels()
    board.reset(3 if starport else 2)
    keys = sorted(board.keys, key=board.wiring.get)[:2]
    if starport:
        keys = [next(k for k, skill in board.skills.items() if skill == (i, needs))
                for i, needs in [(0, ()), (2, (0,))]]
    for key in keys:
        QTest.keyClick(window, Qt.Key(ord(key.upper())))
        check_pixels()
    assert board.lit == ({0, 1} if starport else set())
    window.ready()
    window.close()


@pytest.mark.parametrize("door,starport", [(False, False), (True, False), (False, True)])
def test_exam_presents_whole_vocabulary_and_revokes_on_start_rejection(app, tmp_path, door, starport):
    control = create_autospec(KoyoriDesktopShellController, instance=True)
    window = Exam(control, tmp_path, door=door, starport=starport)
    window.hwnd = int(window.winId())
    window.board.reset(1)
    control.window_target_status.return_value = dict(
        status="BOUND_RESOLVED", active_profile_id=window.tag, active_profile={"profile_revision": 1},
        runtime_lease={"runtime_hwnd": window.hwnd, "runtime_pid": os.getpid()})
    control.practice_session_status.return_value = dict(available=True, state="IDLE")
    control.active_run_ids.return_value = ("busy",)
    with pytest.raises(ValueError, match="停止当前任务"):
        window.prepare()
    control.bind_window_target_selected.assert_not_called()
    control.active_run_ids.return_value = ()
    control.environment_snapshot.return_value = dict(active_task=False, configuration_revision=7)
    window.prepare()
    control.configure_observation.assert_called_once_with(
        source_blueprint_path=tmp_path / "signals.blueprint_v2.json", require_idle=True,
        expected_window_lease=control.window_target_status.return_value["runtime_lease"],
        expected_configuration_revision=7)
    control.upsert_practice_permission.side_effect = lambda profile, expected_profile_revision: {
        "profile": PracticePermissionProfile.from_dict(profile).to_dict()}
    control.start_practice_session.return_value = {"accepted": False, "reason": "test rejection"}
    assert not window.start_exam()["accepted"]
    request = PracticeSessionRequest.from_dict(control.start_practice_session.call_args.kwargs["request"])
    assert set(request.goals[0].capability_ids) == set(window.ids.values())
    assert request.goals[0].goal_predicate["scene_path"] == (
        "ui.delivered.active" if starport else "ui.door.active" if door else "ui.beacon.active")
    assert request.completion_policy == ("stepwise_verified_goal" if door or starport else "first_observed_success")
    control.set_practice_permission_enabled.assert_called_once_with(
        profile_id=window.profile["profile_id"], expected_profile_revision=1, enabled=False)
    window.close()


@pytest.mark.parametrize("outage", [False, True])
def test_ap1_blind_switch_with_real_episode_scoring(tmp_path, reuse, outage):
    board = Board()
    board.reset(0, outage)
    goal = reuse.request["goals"][0]
    predicate = goal["goal_predicate"]
    ids = {key: "signal." + key for key in KEYS}
    for key in KEYS:
        service, ref, *_ = _services(tmp_path, key=key)
        post = {k: predicate[k] for k in ("scene_path", "operator", "expected", "require_fresh")}
        if board.wiring[key] != board.goal:
            if post["scene_path"] == "enemy.present":
                post.update(scene_path="measurements.health.value", expected=0.0)
            else:
                post.update(scene_path="enemy.present", expected=False)
        result = service.verify(body_action_ref=ref, backend_id="targeted_win32_message",
            capability_id=ids[key], display_name=key, goal_intent=goal["goal_intent"],
            expected_postcondition=post, operator_confirmed_real_input=True)
        assert result["ok"], result
        candidate = result["candidate"]
        service.approve_and_admit(candidate_id=candidate["candidate_id"],
                                  expected_candidate_hash=candidate["candidate_hash"])
    _permit(reuse, *ids.values())
    goal["capability_ids"] = list(ids.values())

    class Observation:
        def __bool__(self):
            # Native Win32 adapter is isolated. Only acknowledged key releases drive the board.
            for vk in reuse.released_keys[len(board.events)//2:]:
                board.receive(chr(vk).lower(), True)
                board.receive(chr(vk).lower(), False)
            return board.goal in board.lit

    reuse.state.effect = Observation()
    assert reuse.session.start(reuse.request).accepted
    end = reuse.session.wait_terminal(timeout_s=15)
    records = reuse.episodes.query(session_id=end["session_id"])["records"]
    runs = [r for r in records if r["canonical_run"]["run_id"]]
    assert reuse.native_calls == [False, True] * 2, [r["outcome"] for r in records]
    assert grade(board, ids, end, runs), (end["state"], end["reason"], board.events)
    altered = deepcopy(runs)
    altered[0]["canonical_run"]["terminal_receipt"]["terminal_cleanup_receipt"]["terminal_input_release_confirmed"] = False
    assert not grade(board, ids, end, altered)
    assert not grade(board, ids, end, runs[:1])
