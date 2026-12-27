"""Isolated input and scene feed, real teaching, AP1 and canonical execution."""
import pytest

from tests import test_s0_s1_audit_fixes_and_autonomous_search as s
from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse  # noqa: F401
from tools.rescue_deck_exam import RescueDeck, window_type


class DeckFeed(RescueDeck):
    def on_release(self, key):
        self.release(key, stage=1)

    def project_into_scene(self, scene):
        scene["facts"] = {p.split(".")[1]: i in self.lit for i, p in enumerate(self.paths)}
        scene["entity_counts"] = {"loot": 3 - self.completed}
        scene["entities"] = []
        scene["coordinate_space"] = "window_client"
        for role, pos in (("player", self.player), ("interactable", self.target)):
            if pos is not None:
                scene["entities"].append(dict(
                    entity_id=role, role=role, class_name=role, visible=True,
                    confidence=1., last_seen_frame_id=scene["frame_id"],
                    position=dict(x=200 + pos[0]*80 + (12 if role == "interactable" else 0), y=200 + pos[1]*80)))
        scene["player"] = {"position": scene["entities"][0]["position"]}


@pytest.mark.parametrize("seed, mode", [
    (71, 0), (88, 0), (72, 1), (71, 2), (71, 3), (88, 4), (72, 5), (71, -2),
    (102, 2), (103, 3), (201, 4), (202, 4), (203, 6), (204, 4),
    (205, 7), (206, 7), (207, 2), (208, 2),
    (209, 8), (210, 9), (211, 9), (212, 10), (221, 9),
])
def test_rescue(tmp_path, reuse, seed, mode, monkeypatch):
    b = DeckFeed(seed)
    ids = {k: f"blind.{k}" for k in b.keys}
    for k in b.keys:
        b.teach(k)
        service, ref, _, host, *_ = s._services(tmp_path, key=k)
        s._attach_s1_observer(host, b, lambda: [ord(k.upper())] if host._terminal is not None else [])
        post = b.lesson(k)["expected_postcondition"]
        post["settle_seconds"] = 0
        r = service.verify(body_action_ref=ref, backend_id="targeted_win32_message", capability_id=ids[k],
                           display_name=ids[k], goal_intent=b.intent, operator_confirmed_real_input=True,
                           expected_postcondition=post)
        assert r["ok"], (k, b.wiring[k], r["reason"])
        c = r["candidate"]
        service.approve_and_admit(candidate_id=c["candidate_id"], expected_candidate_hash=c["candidate_hash"])
    b.reset(abs(mode))
    if seed == 204:
        # The movement lamp fires, but the character is blocked.
        def blocked(key):
            before = b.player
            b.release(key, stage=1)
            b.player = before
        b.on_release = blocked
    if seed in (201, 202):
        # Mirror the two live failures. Only the world knows the coordinates.
        y = 1 if seed == 201 else -1
        b.stops = [(-1, y), (0, y), (0, 0)]
        b.trigger_move = 2
    if seed in (102, 103):
        project = b.project_into_scene
        samples = 0

        def interrupt(scene):
            nonlocal samples
            samples += 1
            if samples == seed - 100:
                b.trigger_incident()
            project(scene)

        b.project_into_scene = interrupt
    if seed == 207:
        # The first post-action sample requests right. By SA2 the urgency
        # lamp has gone out, so acting on that planning frame would be wrong.
        project = b.project_into_scene
        pending_samples = 0

        def reverse_priority(scene):
            nonlocal pending_samples
            if b.incident and not b.responses:
                pending_samples += 1
                if pending_samples == 2:
                    b.lit.discard(7)
                    b.incident.reverse()
            project(scene)

        b.project_into_scene = reverse_priority
    reuse.released_keys.clear()
    s._attach_s1_observer(reuse.host, b, lambda: reuse.released_keys)
    s._permit(reuse, *ids.values(), max_actions=14)
    reuse.request["requested_budget"].update(max_actions=14, max_failures=1)
    goal = s.build_practice_goal_spec(goal_spec_id="deck", goal_predicate=b.goal,
                                      goal_intent=b.intent, composition_family="verified_atomic_side_effect",
                                      side_effect_policy="SEND_INPUT", capability_ids=list(ids.values()))
    if seed == 88:
        goal.update(goal_intent="reach_destination", composition_family="navigation")
    reuse.request.update(completion_policy=s.PRACTICE_COMPLETION_STEPWISE,
                         goals=[dict(goal, remaining_path=b.remaining_path)] + (b.watch_goals(goal) if mode >= 0 else []))
    if seed == 208:
        reuse.request["inter_goal_delay_ms"] = 25
    if mode == 7:
        from automation_studio import generalized_multi_stage_authoring as authoring
        from automation_studio import canonical_product_run_service as product
        from automation_studio import blueprint_draft_authoring as drafts
        previews = []
        preview = drafts.compile_blueprint_authoring_preview

        def count_previews(project, *args, **kwargs):
            if "semantic_composition_product_closure" in project.meta:
                previews.append(kwargs["source_path"])
            return preview(project, *args, **kwargs)

        monkeypatch.setattr(drafts, "compile_blueprint_authoring_preview", count_previews)
        compiles = []
        compile_source = product._compile_canonical_product_source

        def count_compile(path, **kwargs):
            compiles.append(path)
            return compile_source(path, **kwargs)

        monkeypatch.setattr(product, "_compile_canonical_product_source", count_compile)
        catalogs = []
        build = authoring.build_capability_catalog_snapshot

        def count_catalog(*args, **kwargs):
            catalogs.append(kwargs["blueprint_paths"])
            return build(*args, **kwargs)

        monkeypatch.setattr(authoring, "build_capability_catalog_snapshot", count_catalog)
    started = reuse.session.start(reuse.request)
    assert started.accepted, started.reason
    end = reuse.session.wait_terminal(timeout_s=25)
    rows = reuse.episodes.query(session_id=end["session_id"])["records"]
    result = b.grade(end, rows, ids)
    if mode >= 8:
        assert result["passed"], (end["reason"], b.responses, result["incident"], b.invalid, b.events)
        assert result["linked"] and not b.invalid
    if mode == 8:
        assert result["watch_timing"][2]["deferred"] == 2
    if mode in (9, 10):
        assert b.responses == result["incident"]
        assert len(result["watch_timing"][0]["attention"]) == 2
        assert len(set(b.responses)) == len(b.responses)
    if seed == 221:
        # The less uncertain but cheaper side resolves the question immediately.
        assert len(b.responses) == 1 and b.scan_prior[b.responses[0]] < 0.5
    compact = reuse.episodes.query(session_id=end["session_id"], summary_only=True)
    assert b.grade(end, compact["records"], ids) == result
    if seed == 204:
        assert not result["passed"] and b.completed == 0
        assert len(b.events) == 1 and b.wiring[b.events[0]] in b.lit
        assert rows[0]["postcondition"]["observed"] is False
        return
    if mode in (6, 7):
        assert len(b.responses) == 4 and b.responses[:2] == b.responses[2:][::-1]
        assert result["first_releases_ms"] == b.response_ms[::2]
        for item in result["watch_timing"]:
            assert item["verified_frame_reused"]
            assert item["segments_ms"]["planning_sample"] == 0
            assert min(item["segments_ms"].values()) >= 0
    if mode in (8, 9, 10):
        assert result["first_releases_ms"] == b.response_ms[:1]
        assert all(item["planning_started_ms"] <= item["dispatch_check_ms"] for item in result["watch_timing"])
    if mode == 7:
        assert len(compiles) == len(set(compiles)) == len(set(b.events)) < len(b.events)
        assert len(set(result["run_ids"])) == len(b.events)
        assert len(previews) == len(compiles)
        token = product._AtomicCompileHandoff()
        source = compiles[0]
        assert product.probe_exact_atomic_keypress_compatibility_product(source, _handoff=token)[0]
        (_, _), (child, _) = token.fingerprint(source)
        original_read = type(child).read_bytes
        with monkeypatch.context() as change:
            change.setattr(type(child), "read_bytes", lambda p: original_read(p) + (b" " if p == child else b""))
            with pytest.raises(ValueError, match="CANONICAL_COMPILE_SOURCE_CHANGED"):
                token.take(source)
        assert 0 < len(catalogs) == len(set(catalogs)) < len(b.events)
        actions = [b.wiring[k] for k in b.events]
        assert any(a == b and a in (2, 3) for a, b in zip(actions, actions[1:]))
    if seed == 207:
        assert b.responses == [1, 0] and not b.invalid
        assert "STEPWISE_FOCUS_CHANGED" in result["no_action_reasons"]
    if seed == 208:
        assert not any(item["verified_frame_reused"] for item in result["watch_timing"])
    if mode < 0:  # Negative control: the old single objective cannot authorize incident handling.
        assert b.incident and b.invalid and not b.responses and not result["passed"]
        return
    if seed in (102, 103):
        assert b.wiring[b.events[0]] == b.incident[0], (end["reason"], b.events)
        assert "STEPWISE_FOCUS_CHANGED" in [r["outcome"]["reason"] for r in rows]
    if mode == 10:
        assert b.completed == 0 and len(b.events) == 2
        return
    if mode >= 2:
        assert end["watch"]["pending"] == []
        assert end["watch"]["selected"] == "deck"
        assert [t["goal"] for t in result["watch_timing"]] == [f"monitor.{i}" for i in result["incident"]]
        for trigger, t in zip(b.trigger_times_ms, result["watch_timing"]):
            assert trigger <= t["first_seen_ms"] <= t["prepared_ms"] <= t["dispatch_check_ms"]
            assert sum(t["segments_ms"].values()) == t["dispatch_check_ms"] - t["first_seen_ms"]
        if seed == 103:
            assert len(result["withdrawn_run_ids"]) == 1
            withdrawn = next(r for r in rows if r["outcome"]["reason"] == "STEPWISE_FOCUS_CHANGED")
            withdrawn["canonical_run"]["terminal_receipt"]["runner_started"] = True
            assert not b.grade(end, rows, ids)["passed"]
    assert result["passed"], (end["reason"], b.events, b.completed, result["linked"], [r["outcome"]["reason"] for r in rows])


def test_episode_summary_crosses_control_boundary(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from automation_studio.autonomous_practice_episode import AutonomousPracticeEpisodeProjectionService
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.resident_local_control import ResidentLocalControlServer

    service = AutonomousPracticeEpisodeProjectionService(tmp_path / "episodes")
    rows = [dict(session_id="blind", attempt_sequence=i+1, goal_spec_id="rescue",
                 outcome={"class": "success", "reason": "observed"},
                 canonical_run=dict(run_id=str(i), terminal_receipt=dict(
                     run_id=str(i), terminal_cleanup_receipt=dict(
                         cleanup_complete=True, terminal_input_release_confirmed=True))),
                 proposal=dict(capability_ids=["one"]),
                 postcondition=dict(verification=dict(scene_state={"payload": "x"*100000}),
                                    observed=True, fresh_observation=True, source_run_id=str(i)))
            for i in range(14)]
    monkeypatch.setattr(service.store, "select", lambda **kwargs: (14, rows))
    state = tmp_path / "resident"
    server = ResidentLocalControlServer(SimpleNamespace(), SimpleNamespace(), state_dir=state,
        request_process_stop=lambda reason: None, started_at_ms=123, practice_episode_service=service)
    server.start()
    try:
        controller = KoyoriDesktopShellController(state_dir=state)
        with pytest.raises(RuntimeError, match="CONTROL_RESPONSE_TOO_LARGE"):
            controller.query_practice_episodes(session_id="blind")
        result = controller.query_practice_episodes(session_id="blind", summary_only=True)
        assert result["record_count"] == 14 and result["read_only"]
        for i, row in enumerate(result["records"]):
            receipt = row["canonical_run"]["terminal_receipt"]
            assert receipt["run_id"] == row["postcondition"]["source_run_id"] == str(i)
            assert receipt["terminal_cleanup_receipt"]["terminal_input_release_confirmed"]
            assert "scene_state" not in row["postcondition"]["verification"]
    finally:
        server.close()


def test_watch_publications_during_atomic_run(reuse, monkeypatch):
    from types import SimpleNamespace
    from automation_studio.supervised_autonomous_practice import PracticeSessionRequest

    b = DeckFeed(71)
    b.reset(2)
    primary = reuse.request["goals"][0]
    request = PracticeSessionRequest.from_dict(dict(
        reuse.request, goals=[primary, *b.watch_goals(primary)], completion_policy=s.PRACTICE_COMPLETION_STEPWISE))
    assert PracticeSessionRequest.from_dict(request.to_dict()) == request
    session = reuse.session
    session._started_at_ms = session._now_ms()
    b.trigger_incident()
    scene = reuse.host.observe_environment_fresh_once().scene_state
    b.project_into_scene(scene)
    frames = iter([("other", 1), ("owned", 2), ("owned", 2)])
    seen = []

    def publication():
        owner, revision = next(frames)
        return dict(owner_id=owner, revision=revision, scene_state=scene)

    def snapshot(run_id):
        seen.append(session.status().get("watch"))
        return SimpleNamespace(terminal=len(seen) == 4)

    monkeypatch.setattr(reuse.host, "current_committed_scene_state", publication)
    monkeypatch.setattr(reuse.host, "snapshot", snapshot)
    monkeypatch.setattr(session, "_sleep", lambda seconds: None)
    assert session._wait_canonical_terminal(request, "owned")[1] == ""
    assert seen[:2] == [None, None] and seen[2] == seen[3]
    assert seen[2]["phase"] == "executing" and seen[2]["selected"] == "monitor.0"
    assert seen[2]["pending"] == ["monitor.0", "monitor.1"]
    assert seen[2]["suspended"] == primary["goal_spec_id"]
    del scene["facts"]["beacon"]
    assert session._observe_watches(request, scene, "planning") == (
        None, "STEPWISE_GOAL_FACT_MISSING:facts.beacon")
    assert not reuse.released_keys


def test_watch_scope_cannot_extend_pp1(reuse):
    board = DeckFeed(71)
    board.reset(2)
    primary = reuse.request["goals"][0]
    watches = board.watch_goals(primary)
    watches[-1]["capability_ids"] = ["outside"]
    result = reuse.session.start(dict(reuse.request, goals=[primary, *watches],
                                      completion_policy=s.PRACTICE_COMPLETION_STEPWISE))
    assert not result.accepted and "PERMISSION" in result.reason
    assert not reuse.released_keys


def test_watch_deadlines_and_ambiguity():
    from automation_studio.supervised_autonomous_practice import (
        PracticeGoalSpec, PracticeSessionError, _watch_selection,
    )

    def spec(key, **kwargs):
        return PracticeGoalSpec.from_dict(dict(
            goal_spec_id=key, goal_intent="maintain", composition_family="verified_atomic_side_effect",
            side_effect_policy="SEND_INPUT", capability_ids=["one", "two"],
            goal_predicate=dict(scene_path=f"facts.{key}", operator="eq", expected=True), **kwargs))

    primary = spec("main")
    a = spec("a", watch_priority=1, watch_deadline_ms=500)
    b = spec("b", watch_priority=1, watch_deadline_ms=100)
    scene = dict(fresh=True, facts=dict(a=False, b=False))
    for goals in ((primary, a, b), (primary, b, a)):
        assert _watch_selection(goals, scene, {}, 1000)[0] == b
        assert _watch_selection(goals, scene, {"b": 900}, 1000)[1] == "STEPWISE_WATCH_DEADLINE_EXCEEDED:b"
        assert _watch_selection(goals, dict(scene, fresh=False), {}, 1000)[0] is None
    scene["facts"]["b"] = True
    assert _watch_selection(goals, scene, {}, 1000)[0] == a
    scene["facts"]["a"] = True
    assert _watch_selection(goals, scene, {}, 1000)[0] == primary
    for priority in (True, -1, 101):
        with pytest.raises(PracticeSessionError):
            spec("a", watch_priority=priority)


def test_watch_fairness_counts_actions_not_duplicate_publications(reuse):
    from automation_studio.supervised_autonomous_practice import PracticeSessionRequest

    b = DeckFeed(42)
    b.reset(8)
    primary = reuse.request["goals"][0]
    goals = b.watch_goals(primary)
    goals[1]["urgent_path"] = "facts.emergency"
    request = PracticeSessionRequest.from_dict(dict(
        reuse.request, goals=[primary, *goals], completion_policy=s.PRACTICE_COMPLETION_STEPWISE))
    b.trigger_incident()
    scene = reuse.host.observe_environment_fresh_once().scene_state
    b.project_into_scene(scene)
    scene["facts"]["emergency"] = False
    session = reuse.session
    for _ in range(10000):
        selected, error = session._observe_watches(request, scene, "executing")
        assert not error and selected.goal_spec_id == "monitor.1"
    watch = session.status()["watch"]
    assert watch["deferrals"]["monitor.0"] == 0
    assert len(watch["pending"]) == 2
    from automation_studio.supervised_autonomous_practice import _watch_selection
    for emergency in (False, True):
        scene["facts"]["emergency"] = emergency
        selected, _, _ = _watch_selection(request.goals, scene, {}, 1000, deferred={"monitor.0": 2})
        assert selected.goal_spec_id == ("monitor.1" if emergency else "monitor.0")
    assert not reuse.released_keys


def test_fog_contract_does_not_disclose_target_or_absence():
    boards = [DeckFeed(95), DeckFeed(95)]
    boards[0].reset(9)
    boards[1].reset(10)
    assert boards[0].watch_goals({}) == boards[1].watch_goals({})
    scenes = [{"frame_id": "blind"}, {"frame_id": "blind"}]
    for b, scene in zip(boards, scenes):
        b.project_into_scene(scene)
    assert scenes[0] == scenes[1]
    assert all(b.target is None for b in boards)


def test_scout_tradeoff_missing_expired_and_scope(reuse):
    import time
    from automation_studio.supervised_autonomous_practice import (
        PracticeSessionError, PracticeSessionRequest, _watch_selection,
    )

    b = DeckFeed(95)
    b.reset(9)
    main = reuse.request["goals"][0]
    b.scan_prior = [0.05, 0.5]
    scene = reuse.host.observe_environment_fresh_once().scene_state
    b.project_into_scene(scene)
    now = int(time.monotonic()*1000)
    for cost, expected in ((2, "monitor.1"), (5, "monitor.0")):
        b.scan_cost = [1, cost]
        watches = b.watch_goals(main)
        raw = dict(reuse.request, completion_policy=s.PRACTICE_COMPLETION_STEPWISE,
                   goals=[main, *reversed(watches)])
        request = PracticeSessionRequest.from_dict(raw)
        assert PracticeSessionRequest.from_dict(request.to_dict()) == request
        assert _watch_selection(request.goals, scene, {}, now)[0].goal_spec_id == expected
    assert _watch_selection(request.goals, scene, {}, now + 60000)[1] == "STEPWISE_SCOUT_SCENE_NOT_CURRENT"
    scene["facts"]["explored_right"] = True
    del scene["facts"]["moved_right"]
    assert _watch_selection(request.goals, scene, {}, now)[1] == "STEPWISE_GOAL_FACT_MISSING:facts.moved_right"
    for field, invalid in (("cost", 0), ("prior", 1), ("prior", False), ("cost", float("nan"))):
        with pytest.raises(PracticeSessionError):
            PracticeSessionRequest.from_dict(dict(raw, goals=[main, dict(watches[0],
                scout={**watches[0]["scout"], field: invalid})]))
    watches[0]["capability_ids"] = ["unapproved"]
    assert not reuse.session.start(raw).accepted
    assert not reuse.released_keys


def test_index_preparation_after_last_approval(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from types import SimpleNamespace
    app = QApplication.instance() or QApplication([])
    calls = []

    def catalog(*, max_results):
        calls.append(max_results)
        return {"semantic_index_available": True}

    window = window_type()(controller=SimpleNamespace(learned_capability_catalog=catalog), folder=tmp_path, seed=11)
    monkeypatch.setattr(window, "_call", lambda fn, done: done(fn()))
    for key in window.board.keys:
        assert not calls
        window._admitted({"candidate": {"capability_id": key}})
    assert calls == [1] and window.action.isEnabled()
    assert "能力索引已就绪" in window.log.toPlainText()
    window.close()


def test_concurrent_exam_window_identity(tmp_path):
    import os
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    target = dict(status="BOUND_TARGET_AMBIGUOUS", matched_window_count=2)
    controller = SimpleNamespace(window_target_status=lambda: target)
    cls = window_type()
    a, b = [cls(controller=controller, folder=tmp_path / name) for name in ("a" * 32, "b" * 32)]
    try:
        assert a.windowTitle() != b.windowTitle()
        assert a.windowTitle().endswith("a" * 12)
        with pytest.raises(ValueError, match="2 个同名窗口"):
            a._check_target()
        a.hwnd = int(a.winId())
        target.update(status="BOUND", active_profile_id=a.tag,
                      runtime_lease=dict(runtime_hwnd=a.hwnd, runtime_pid=os.getpid()))
        assert a._check_target() == target
        with pytest.raises(ValueError, match="拒绝派发"):
            b._check_target()
    finally:
        a.close()
        b.close()


def test_empty_text_child_focus_key_delivery(tmp_path):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    app = QApplication.instance() or QApplication([])
    w = window_type()(controller=object(), folder=tmp_path)
    try:
        for kind in (QEvent.KeyPress, QEvent.KeyRelease):
            app.sendEvent(w.mode, QKeyEvent(kind, Qt.Key_G, Qt.NoModifier, ""))
        assert w.key_events == [("g", True), ("g", False)]
        assert len(w.key_times) == 2
    finally:
        w.close()


def test_window(tmp_path):
    from PySide6.QtWidgets import QApplication
    from automation_studio.unified_perception import UnifiedPerceptionProfile
    from tools.goal_switch_exam import observation_asset
    import json

    app = QApplication.instance() or QApplication([])
    window = window_type()(controller=object(), folder=tmp_path, seed=11)
    window.show()
    app.processEvents()
    b = window.board
    asset = observation_asset(tmp_path, b.paths, b.colors, markers=b.markers)
    data = json.loads(asset.read_text(encoding="utf-8"))
    profile = UnifiedPerceptionProfile.from_dict(next(r["value"] for r in data["resources"] if r["resource_type"] == "observer_profile"))
    assert window.map.isVisible()
    assert window.mode.count() == len(b.modes)
    from PySide6.QtGui import QImage
    from automation_studio.framebus_latest_only import FrameSnapshot
    from automation_studio.unified_perception import ObserverRuntimeRegistry
    import time

    b.lit.add(b.sector)
    window._render_lamps()
    img = window.grab().toImage().convertToFormat(QImage.Format_RGB888)
    w, h = img.width(), img.height()
    data = bytes(img.constBits())
    frame = FrameSnapshot(frame_id=1, captured_at_monotonic=time.monotonic(), backend_id="cpu",
                          backend_generation=1, source_generation=1, device_generation=1, window_generation=1,
                          materialization_id="deck", coordinate_space="window_client",
                          capture_region=(0, 0, w, h), content_size=(w, h), pixel_format="RGB",
                          payload=b"".join(data[i:i+w*3] for i in range(0, len(data), img.bytesPerLine())))
    registry = ObserverRuntimeRegistry()
    results = [registry.observe(frame, obs) for obs in profile.observers]
    assert [r.matched for r in results[:8]] == [i == b.sector for i in range(8)]
    assert all(r.matched for r in results[8:])
    assert len(results[-1].instances) == 3
    # Two isolated lamp pixels in the marker colour used to expand a 10x10
    # player into a single low-confidence box spanning the window.
    from dataclasses import replace
    payload = bytearray(frame.payload)
    payload[0:6] = bytes(b.markers[0][1]) * 2
    player = registry.observe(replace(frame, payload=bytes(payload)), profile.observers[8])
    assert player.aggregate_match_count == 102
    assert player.match_count == 100 and player.confidence == 1.0
    assert player.bbox == results[8].bbox
    for mode, right in ((2, True), (3, False)):
        b.reset(mode)
        b.trigger_incident()
        window._render_lamps()
        app.processEvents()
        img = window.grab().toImage().convertToFormat(QImage.Format_RGB888)
        pixels = bytes(img.constBits())
        new_frame = replace(frame, frame_id=mode, payload=b"".join(
            pixels[i:i+w*3] for i in range(0, len(pixels), img.bytesPerLine())))
        assert [registry.observe(new_frame, profile.observers[i]).matched for i in (0, 1, 7)] == [False, False, right]
    b.reset(9)
    for index, direction in enumerate((None, 1-b.sector, b.sector)):
        if direction is not None:
            b.release(next(k for k in b.keys if b.wiring[k] == direction), stage=1)
        window._render_lamps()
        app.processEvents()
        img = window.grab().toImage().convertToFormat(QImage.Format_RGB888)
        pixels = bytes(img.constBits())
        fog_frame = replace(frame, frame_id=10 + index, payload=b"".join(
            pixels[i:i+w*3] for i in range(0, len(pixels), img.bytesPerLine())))
        assert [registry.observe(fog_frame, profile.observers[i]).matched for i in (7, 9)] == [index == 2]*2
    window.close()


@pytest.mark.parametrize("installed", [("enemy.present", False)], indirect=True)
def test_permission_batch_checks_all_ids_and_rechecks_on_next_gate(reuse, monkeypatch):
    from dataclasses import replace
    from automation_studio.supervised_autonomous_practice import PracticeSessionRequest

    request = PracticeSessionRequest.from_dict(reuse.request)
    goal = request.goals[0]
    reads = []
    load = reuse.permission._repository.load

    def counted():
        reads.append(1)
        return load()

    monkeypatch.setattr(reuse.permission._repository, "load", counted)
    denied = replace(goal, capability_ids=(*goal.capability_ids, "outside"))
    assert "CAPABILITY_NOT_ALLOWED" in reuse.session._permission_check(request, denied)
    assert len(reads) == 1
    assert not reuse.session._permission_check(request, goal)
    reuse.permission.set_enabled(request.permission_profile_id,
        expected_profile_revision=request.expected_permission_revision, enabled=False)
    assert "STALE_REVISION" in reuse.session._permission_check(request, goal)


@pytest.mark.parametrize("change", ["sector", "lost"])
def test_pre_dispatch_change(tmp_path, reuse, change):
    class World(s._S1SearchWorld):
        def project_into_scene(self, scene):
            super().project_into_scene(scene)
            if change == "sector" and self.obs_count >= 2:
                scene["navigation"]["explored_sectors"]["right"] = True
            if change == "lost" and self.obs_count >= 3:
                self.target_visible = False
                scene["entities"] = scene["entities"][:1]

    ids = s._install_s1_skills(tmp_path, reuse, skill_specs=[
        ("search.right", "d", "search_sector", "navigation.explored_sectors.right"),
        ("search.left", "a", "search_sector", "navigation.explored_sectors.left"),
        ("rescue", "e", "rescue_survivor", "facts.survivor_rescued"),
    ])
    world = World(target_sector="left")
    world.target_visible = change == "lost"
    reuse.released_keys.clear()
    s._attach_s1_observer(reuse.host, world, lambda: reuse.released_keys)
    end, _ = s._run_s1_nav_session(reuse, capability_ids=list(ids.values()), nav_goal=s._survivor_nav_goal())
    if change == "sector":
        assert end["state"] == "COMPLETED" and world.rescued and world.events == ["a", "e"]
    else:
        assert end["state"] != "COMPLETED" and "e" not in world.events
