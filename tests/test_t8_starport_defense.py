import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from tools.starport_defense import DefenseBoard, front_asset
from tools.goal_switch_exam import observation_asset
from tests.test_v4_500_0_verified_gameplay_skill_binding import _services, TARGET_PROFILE_ID
from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse
from tests.test_s0_s1_audit_fixes_and_autonomous_search import _permit, build_practice_goal_spec
from tests.ic5_fixtures import recording_observation_port
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.mss_window_capture import ScreenMssHeadlessCaptureProvider, FrameSnapshot
from tests.test_s6_1a_input_release_truth_reproduction import _WindowService, _lease


def lamps(board):
    return {name: {"active": i in board.lit} for i, name in enumerate(("front", "safe"))}


def teach(tmp_path, board, key, cap):
    board.teach(key)
    service, ref, _, host, *_ = _services(tmp_path, key=key)
    run = host.run
    # Exercise live admission with the fixture's isolated native message sink.
    def train(request, *, services, **kw):
        return run(replace(request, execution_mode="live_auto", operator_confirmed_real_input=True),
            services=replace(services, input_executor=None,
                window_target_lease_provider=lambda role: _lease(),
                window_target_lease_validator=lambda lease: lease.to_window_info()), **kw)
    host.run = train
    if key == "f":
        ref = service._body_vocabulary.import_blueprint(blueprint_path=front_asset(tmp_path, "front"),
            target_profile_id=TARGET_PROFILE_ID)["entry"]["body_action_ref"]
    original = host._environment_context.observe_fresh_once
    def observe():
        sample = original()
        sample.scene_state["ui"] = lamps(board)
        return sample
    recording_observation_port(host, observe)
    result = service.verify(body_action_ref=ref, backend_id="targeted_win32_message",
        capability_id=cap, display_name=cap, goal_intent=board.intent,
        operator_confirmed_real_input=True, **board.lesson(key))
    assert result["ok"], str(result.get("run", {}).get("canonical_owner_receipt", result))[:1300]
    c = result["candidate"]
    service.approve_and_admit(candidate_id=c["candidate_id"], expected_candidate_hash=c["candidate_hash"])


def test_publication_wakes_waiter_and_does_not_lose_early_publication(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from automation_studio.authoritative_visual_handoff import AuthoritativeVisualHandoffCoordinator

    owner = AuthoritativeVisualHandoffCoordinator()
    owner.handoff_to_active_run("front")
    revision = owner.latest_scene_state_snapshot()["revision"]
    waiting = Event()
    wait = owner._scene_changed.wait

    def entered(timeout):
        waiting.set()
        return wait(timeout)

    monkeypatch.setattr(owner._scene_changed, "wait", entered)
    scene = dict(frame_id="7", perception={"frame_manifest": {"frame_id": "7"}})
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(owner.wait_for_run_scene, "front", revision, 5)
        assert waiting.wait(1)
        assert not owner.publish_active_run_scene_state("other", scene)
        assert not task.done()
        assert owner.publish_active_run_scene_state("front", scene)
        task.result(timeout=1)
        waiting.clear()
        pool.submit(owner.wait_for_run_scene, "front", revision, 5).result(timeout=1)
        assert not waiting.is_set()
        current = owner.latest_scene_state_snapshot()["revision"]
        task = pool.submit(owner.wait_for_run_scene, "front", current, 5)
        assert waiting.wait(1)
        owner.complete_active_run("front")
        task.result(timeout=1)


@pytest.mark.parametrize("mode", [0, 1, 2])
def test_front(tmp_path, reuse, monkeypatch, mode):
    board = DefenseBoard()
    observation_asset(tmp_path, board.paths, board.colors)
    ids = {key: "exam.t8."+key for key in board.keys}
    original = reuse.host._environment_context.observe_fresh_once
    def observe():
        sample = original()
        sample.scene_state["ui"] = lamps(board)
        return sample
    recording_observation_port(reuse.host, observe)
    service = CanonicalApplicationRunService._build_application_services(None).input_service
    backend = service._backends["targeted_win32_message"]
    send = backend._send
    def deliver(*args, **kw):
        send(*args, **kw)
        board.receive(chr(kw["wparam"]).lower(), kw["message"] == 256)
    monkeypatch.setattr(backend, "_send", deliver)
    def capture(self, *, region, frame_id):
        if board.mode is not None and board.down_at and time.perf_counter()-board.down_at > .6:
            board.attack()
        data = b"".join(bytes(board.colors[i] if i in board.lit else (0,0,0))*320 for i in range(2))*480
        return SimpleNamespace(ok=True, captured=True, frame=FrameSnapshot(width=640, height=480,
            pixel_format="RGB", data=data, bytes_per_line=1920, frame_id=frame_id))
    monkeypatch.setattr(ScreenMssHeadlessCaptureProvider, "capture_frame", capture)
    monkeypatch.setattr(_WindowService, "get_window_info", lambda self, hwnd: _lease().to_window_info(), raising=False)
    monkeypatch.setattr(_WindowService, "list_windows", lambda self, **kw: [_lease().to_window_info()], raising=False)
    for key, cap in ids.items():
        teach(tmp_path, board, key, cap)
        assert board.events == [key]
    board.reset(mode)
    _permit(reuse, *ids.values(), max_actions=6)
    if mode == 0:
        reuse.session.prewarm_permitted_atoms(list(ids.values()))
        assert reuse.session.prewarm_permitted_atoms(list(ids.values())) == 0
        assert len(reuse.session._saved_atoms) == 2
    goal = build_practice_goal_spec(goal_spec_id="signal", scene_path=board.paths[0], operator="eq", expected=True,
        goal_intent=board.intent, composition_family="verified_atomic_side_effect",
        side_effect_policy="SEND_INPUT", capability_ids=list(ids.values()))
    reuse.request.update(completion_policy="stepwise_verified_goal", goals=[goal, *board.watches(goal)])
    start = reuse.session.start(reuse.request)
    assert start.accepted, start.reason
    end = reuse.session.wait_terminal(timeout_s=18)
    rows = reuse.episodes.query(session_id=end["session_id"])["records"]
    assert board.grade(end, rows, ids), (end["reason"], board.timeline, [o.receipt.error for o in reuse.outcomes])
    assert .5 < reuse.outcomes[0].result.run_elapsed_ms / 1000 < board.hold
    assert reuse.outcomes[0].receipt.run_state == "cancelled"
    proof = rows[0]["postcondition"]["verification"]
    prep = proof["baseline_admission"]["preparation"]
    interrupt = proof["interruption"]
    assert prep["first_watch_samples"]["rear"]["frame_id"]
    assert interrupt["poll"]["permission_ms"] >= 0
    assert interrupt["poll"]["read_perf_s"] <= interrupt["cancel_requested_perf_s"] <= interrupt["cancel_accepted_perf_s"]
    delivery = rows[0]["canonical_run"]["terminal_receipt"]["key_delivery"]
    assert delivery["last_observe_start_perf_s"] <= delivery["last_observe_end_perf_s"]
    assert interrupt["cancel_requested_perf_s"] <= delivery["interrupt_seen_perf_s"]
    assert delivery["interrupt_seen_perf_s"] <= delivery["keyup_issue_perf_s"] <= delivery["keyup_return_perf_s"]
    if mode == 0:
        assert prep["saved_atom_reused"] is True
        from automation_studio.canonical_product_run_service import _AtomicCompileHandoff
        path, _, source = next(row for row in reuse.session._saved_atoms.values()
                               if row[1].capability_id == ids["f"])
        assert source.compiled is not None
        assert _AtomicCompileHandoff(source).probe(path)[1] is False
    board.timeline[2]["ms"] = board.timeline[0]["ms"] + 2400
    assert not board.grade(end, rows, ids)


def test_defense_window(tmp_path):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from tools.goal_switch_exam import Exam
    app = QApplication.instance() or QApplication([])
    window = Exam(None, tmp_path, defense=True)
    window.show()
    window.board.reset(0)
    window.busy = True
    QTest.keyPress(window, Qt.Key_F)
    QTest.qWait(820)
    assert window.board.alarm and not window.board.lit
    QTest.keyRelease(window, Qt.Key_F)
    assert window.key_events == [("f", True), ("f", False)]
    assert not window.board.lit
    window.busy = False
    window.close()
    app.processEvents()
