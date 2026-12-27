from contextlib import contextmanager
from threading import Event, get_ident
from types import SimpleNamespace

import pytest

from automation_studio.activity_ledger import overlap_observation_writes, project_observation_event
from automation_studio.runtime_plan.headless_screen_capture import ScreenMssHeadlessCaptureProvider, reuse_region_capture


def test_targeted_key_delivery_records_ack_and_issue_time():
    from automation_studio.services.input_service import TargetedWin32MessageInputBackend
    backend = TargetedWin32MessageInputBackend()
    trace = []
    user = SimpleNamespace(SendMessageTimeoutW=lambda *args: 1)
    for message in (0x100, 0x101):
        backend._send(user, hwnd=72, message=message, wparam=71, lparam=0, timeout_ms=100, trace=trace)
    assert [row["message"] for row in trace] == [0x100, 0x101]
    assert all(row["hwnd"] == 72 and row["delivery_acknowledged"] and
               row["issued_ms"] <= row["returned_ms"] for row in trace)


def test_alarm_latency_counts_every_wave_including_slow_outliers():
    from tools.rescue_deck_exam import first_alarm_stats

    assert first_alarm_stats([900, 501, 500] + [310] * 17) == dict(
        waves=20, median_ms=310, p95_ms=501, within_500=18)


def test_region_handle_reuse_never_reuses_a_frame_or_region():
    calls = []

    class Backend:
        @contextmanager
        def mss(self):
            calls.append("open")
            try:
                yield self
            finally:
                calls.append("close")

        def grab(self, region):
            calls.append(region["left"])
            return SimpleNamespace(width=1, height=1, bgra=bytes([region["left"]]) * 4)

    backend = Backend()

    def read(x):
        provider = ScreenMssHeadlessCaptureProvider()
        provider._mss_module = backend
        result = provider.capture_frame(region=(x, 0, 1, 1))
        assert result.ok, result.error
        return result.frame.data

    with pytest.raises(RuntimeError, match="cancel"):
        with reuse_region_capture():
            assert read(1) != read(2)
            raise RuntimeError("cancel")
    read(3)
    assert calls == ["open", 1, 2, "close", "open", 3, "close"]


def test_observation_append_overlaps_and_drains_in_order():
    entered, release = Event(), Event()
    written = []
    owner = get_ident()

    def append(*, index):
        entered.set()
        assert release.wait(3)
        written.append((index, get_ident()))

    with overlap_observation_writes():
        project_observation_event(append, index=1)
        assert entered.wait(2) and not written
        release.set()
        project_observation_event(append, index=2)
    project_observation_event(append, index=3)
    assert [i for i, _ in written] == [1, 2, 3]
    assert written[0][1] == written[1][1] != owner
    assert written[2][1] == owner


def test_t7a2_cross_thread_observation_writer_drains_before_exit():
    from threading import Thread
    from automation_studio.activity_ledger import use_observation_writer

    entered, release = Event(), Event()
    written = []

    def append(*, index):
        if index == 1:
            entered.set()
            assert release.wait(3)
        written.append((index, get_ident()))

    with overlap_observation_writes() as writer:
        project_observation_event(append, index=1)
        assert entered.wait(2)

        def worker():
            with use_observation_writer(writer):
                project_observation_event(append, index=2)

        t = Thread(target=worker)
        t.start()
        release.set()
        t.join(timeout=3)
        assert not t.is_alive()
    assert [i for i, _ in written] == [1, 2]
    assert written[0][1] == written[1][1]


def test_t7a2_cross_thread_practice_observation_reuses_mss_session_and_closes_on_drift(tmp_path):
    from threading import Thread
    from automation_studio.resident_environment_context import (
        OBSERVATION_MODE_ON_DEMAND,
        ResidentEnvironmentContext,
        practice_observation_session,
        use_practice_observation_session,
    )

    source_bp = tmp_path / "obs.blueprint_v2.json"
    source_bp.write_text('{"schema":"blueprint_v2","name":"obs"}', encoding="utf-8")
    created, closed = [], []

    class _FakeRuntime:
        def __init__(self, sid):
            self.sid = sid
            self.frame = 0
            self.closed = False

        def scene_state_provider(self):
            self.frame += 1
            return {
                "ok": True,
                "scene_state": {
                    "fresh": True,
                    "frame_id": str(self.frame),
                    "observed_at_ms": 1000 + self.frame,
                    "perception": {
                        "frame_manifest": {
                            "frame_id": str(self.frame),
                            "backend_id": "mss_window_client",
                            "source_generation": 1,
                            "backend_generation": 1,
                            "device_generation": 1,
                            "window_generation": 1,
                        }
                    },
                },
            }

        def close(self, reason=""):
            self.closed = True
            closed.append((self.sid, reason))

    def _factory(path, sid):
        rt = _FakeRuntime(sid)
        created.append(sid)
        return rt

    ctx = ResidentEnvironmentContext(session_factory=_factory)
    ctx.configure(mode=OBSERVATION_MODE_ON_DEMAND, source_blueprint_path=source_bp)
    try:
        with practice_observation_session() as obs_scope:
            first = ctx.observe_fresh_once()
            assert first.ok and first.scene_state["frame_id"] == "1"
            assert first.session_summary.get("practice_session_retained") is True

            cross_results = []

            def worker():
                with use_practice_observation_session(obs_scope):
                    cross_results.append(ctx.observe_fresh_once())

            t = Thread(target=worker)
            t.start()
            t.join(timeout=3)
            assert not t.is_alive() and len(cross_results) == 1
            second = cross_results[0]
            assert second.ok
            assert second.scene_state["frame_id"] == "2", "cross-thread final_before must reuse active MSS runtime"
            assert second.observation_session_id == first.observation_session_id
            assert len(created) == 1 and len(closed) == 0

            # Source byte change must immediately invalidate and close the retained runtime.
            source_bp.write_text('{"schema":"blueprint_v2","name":"obs_v2"}', encoding="utf-8")
            third = ctx.observe_fresh_once()
            assert third.ok and third.scene_state["frame_id"] == "1"
            assert third.observation_session_id != first.observation_session_id
            assert len(created) == 2 and len(closed) == 1

        # Scope exit must close the latest retained runtime; late use must not retain.
        assert len(closed) == 2
        with use_practice_observation_session(obs_scope):
            fourth = ctx.observe_fresh_once()
        assert fourth.ok and fourth.scene_state["frame_id"] == "1"
        assert not fourth.session_summary.get("practice_session_retained")
        assert len(created) == 3 and len(closed) == 3
    finally:
        ctx.close()


def test_t7a2_clean_terminal_run_avoids_redundant_host_state_writes(tmp_path, monkeypatch):
    from automation_studio.blueprint_v2 import BlueprintV2Node, BlueprintV2Project, save_blueprint_v2
    from automation_studio.canonical_application_run_service import (
        CanonicalApplicationRunRequest,
        CanonicalApplicationRunService,
    )
    from automation_studio.resident_application_host import ResidentApplicationHost

    bp_path = tmp_path / "noop.blueprint_v2.json"
    save_blueprint_v2(
        BlueprintV2Project(
            name="noop",
            entry_node="log",
            nodes=[BlueprintV2Node(id="log", spec="core.log", params={"message": "ok"})],
        ),
        bp_path,
    )
    host = ResidentApplicationHost(
        application_service=CanonicalApplicationRunService(),
        journal_path=tmp_path / "journal.json",
        unresolved_work_path=tmp_path / "unresolved.json",
        window_target_profile_path=tmp_path / "window_profiles.json",
    )
    journal_calls = {"admit": 0, "terminal": 0, "host_state": []}
    orig_admit = host._journal.mark_run_admitted
    orig_terminal = host._journal.mark_run_terminal
    orig_host_state = host._journal.mark_host_state

    def _admit(**kwargs):
        journal_calls["admit"] += 1
        return orig_admit(**kwargs)

    def _terminal(**kwargs):
        journal_calls["terminal"] += 1
        return orig_terminal(**kwargs)

    def _host_state(**kwargs):
        journal_calls["host_state"].append((kwargs.get("state"), kwargs.get("shutdown_confirmed")))
        return orig_host_state(**kwargs)

    monkeypatch.setattr(host._journal, "mark_run_admitted", _admit)
    monkeypatch.setattr(host._journal, "mark_run_terminal", _terminal)
    monkeypatch.setattr(host._journal, "mark_host_state", _host_state)
    try:
        outcome = host.run(
            CanonicalApplicationRunRequest(project_path=str(bp_path), execution_mode="dry_run")
        )
        assert outcome.receipt.ok is True
        assert journal_calls["admit"] == 1
        assert journal_calls["terminal"] == 1
        assert journal_calls["host_state"] == [], (
            f"clean terminal run must not ping-pong redundant mark_host_state: {journal_calls['host_state']}"
        )
        persisted = host._journal.read()
        assert persisted["active_run"] == {}
        assert persisted["current_host"]["state"] == "IDLE"
    finally:
        host.shutdown()


from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse  # noqa: E402, F401


def test_t7a2_first_alarm_hits_prewarmed_atoms_and_tamper_fails_closed(tmp_path, reuse):
    from pathlib import Path
    from automation_studio.canonical_product_run_service import _AtomicCompileHandoff
    from tests import test_s0_s1_audit_fixes_and_autonomous_search as s
    from tests.test_rescue_deck_exam import DeckFeed

    b = DeckFeed(71)
    ids = {k: f"t7a2.{k}" for k in b.keys}
    for k in b.keys:
        b.teach(k)
        service, ref, _, host, *_ = s._services(tmp_path, key=k)
        s._attach_s1_observer(host, b, lambda: [ord(k.upper())] if host._terminal is not None else [])
        post = b.lesson(k)["expected_postcondition"]
        post["settle_seconds"] = 0
        r = service.verify(
            body_action_ref=ref,
            backend_id="targeted_win32_message",
            capability_id=ids[k],
            display_name=ids[k],
            goal_intent=b.intent,
            operator_confirmed_real_input=True,
            expected_postcondition=post,
        )
        assert r["ok"], r
        c = r["candidate"]
        service.approve_and_admit(candidate_id=c["candidate_id"], expected_candidate_hash=c["candidate_hash"])

    b.reset(2)
    reuse.released_keys.clear()
    s._attach_s1_observer(reuse.host, b, lambda: reuse.released_keys)
    s._permit(reuse, *ids.values(), max_actions=14)
    reuse.request["requested_budget"].update(max_actions=14, max_failures=1)
    goal = s.build_practice_goal_spec(
        goal_spec_id="deck",
        goal_predicate=b.goal,
        goal_intent=b.intent,
        composition_family="verified_atomic_side_effect",
        side_effect_policy="SEND_INPUT",
        capability_ids=list(ids.values()),
    )
    reuse.request.update(
        completion_policy=s.PRACTICE_COMPLETION_STEPWISE,
        goals=[dict(goal, remaining_path=b.remaining_path), *b.watch_goals(goal)],
    )

    # Pre-warm explicitly (same as PP1 profile upsert) and verify idempotency + 100% Wave-1 cache hits.
    warmed = reuse.session.prewarm_permitted_atoms(list(ids.values()))
    assert warmed == len(ids)
    assert reuse.session.prewarm_permitted_atoms(list(ids.values())) == 0

    started = reuse.session.start(reuse.request)
    assert started.accepted, started.reason
    end = reuse.session.wait_terminal(timeout_s=25)
    records = reuse.episodes.query(session_id=end["session_id"])["records"]
    grade = b.grade(end, records, ids)
    assert grade["passed"], grade
    executed = [r for r in records if (r.get("canonical_run") or {}).get("run_id")]
    assert executed
    assert all(
        r["postcondition"]["verification"]["baseline_admission"]["preparation"].get("saved_atom_reused") is True
        for r in executed
    ), "every Wave-1 action including first alarm must hit pre-warmed static atom cache"
    assert all(
        r["postcondition"]["verification"]["baseline_admission"]["preparation"].get("decision_sample_ms", 0) == 0
        for r in executed
    ), "pre-warmed hits must skip redundant decision_sample"

    # Tampering 1 byte of a cached pinned atom file must fail closed!
    first_saved_path, _, first_source = next(iter(reuse.session._saved_atoms.values()))
    p = Path(first_saved_path)
    original_bytes = p.read_bytes()
    try:
        p.write_bytes(original_bytes + b" ")
        with pytest.raises(ValueError, match="CANONICAL_COMPILE_SOURCE_CHANGED"):
            _AtomicCompileHandoff(first_source).probe(p)
    finally:
        p.write_bytes(original_bytes)


def test_t7a3_pp1_upsert_and_start_prewarm_asynchronously_without_blocking_ipc(tmp_path):
    import threading
    import time
    from types import SimpleNamespace
    from automation_studio.practice_permission import (
        PracticePermissionRepository,
        PracticePermissionService,
    )
    from automation_studio.resident_control.practice_and_ledger_handlers import (
        dispatch_practice_and_ledger_operation,
    )
    from automation_studio.resident_local_control import CONTROL_PRACTICE_PERMISSION_UPSERT
    from automation_studio.resident_request_inbox import ResidentRequestInbox
    from automation_studio.supervised_autonomous_practice import (
        SupervisedAutonomousPracticeSessionService,
    )

    started_evt = threading.Event()
    release_evt = threading.Event()
    warmed_ids: list[str] = []

    class _SlowFinalAdmission:
        _semantic_index = None

        def prewarm_atomic_capability(self, *, capability_id: str, target_dir):
            warmed_ids.append(capability_id)
            started_evt.set()
            release_evt.wait(timeout=2.0)
            return None

    perm_repo = PracticePermissionRepository(tmp_path / "permissions.json")
    target_snap = {
        "status": "BOUND_RESOLVED",
        "active_profile_id": "target.test",
        "active_profile": {"profile_id": "target.test", "profile_revision": 1},
        "binding_generation": 1,
        "window_generation": 1,
    }
    perm_service = PracticePermissionService(
        perm_repo,
        window_target_snapshot_provider=lambda: target_snap,
        window_target_reresolve=lambda reason="": target_snap,
    )
    session_service = SupervisedAutonomousPracticeSessionService(
        permission_service=perm_service,
        host=SimpleNamespace(),
        semantic_activation=SimpleNamespace(),
        semantic_final_admission=_SlowFinalAdmission(),
        request_inbox=ResidentRequestInbox(SimpleNamespace()),
        materialization_root=tmp_path / "practice",
    )
    fake_server = SimpleNamespace(
        _practice_permission_service=perm_service,
        _practice_session_service=session_service,
    )
    profile = {
        "profile_id": "trial.t7a3.async",
        "enabled": True,
        "target_profile_id": "target.test",
        "target_profile_revision": 1,
        "target_window_binding_generation": 1,
        "capability_ids": ["cap.one", "cap.two"],
        "allowed_side_effect_policies": ["SEND_INPUT"],
        "budget": {"max_actions": 4, "max_failures": 1, "max_session_duration_ms": 10000},
    }
    try:
        t0 = time.perf_counter()
        resp = dispatch_practice_and_ledger_operation(
            fake_server,
            CONTROL_PRACTICE_PERMISSION_UPSERT,
            {"profile": profile, "expected_profile_revision": 0},
        )
        elapsed = time.perf_counter() - t0
        assert resp["committed"] is True
        assert elapsed < 0.25, f"PP1 upsert must not block on skill prewarm ({elapsed:.3f}s)"
        assert started_evt.wait(timeout=2.0), "background prewarm worker should start"
        release_evt.set()
        prewarm_thread = session_service._prewarm_thread
        if prewarm_thread is not None:
            prewarm_thread.join(timeout=2.0)
            assert not prewarm_thread.is_alive()
    finally:
        release_evt.set()
        session_service.close(timeout_s=2.0)
    assert warmed_ids == ["cap.one", "cap.two"]


def test_t7a3_exam_timeout_cleanup_disables_committed_profile(tmp_path):
    from tools.lost_station_exam import _build_lost_station_window_class, LostStationBoard

    class _TimeoutController:
        def __init__(self):
            self.profiles: dict[str, dict] = {}
            self.disabled: list[tuple[str, int]] = []

        def window_target_status(self):
            return {
                "status": "BOUND_RESOLVED",
                "active_profile_id": "tag-timeout",
                "active_profile": {"profile_id": "tag-timeout", "profile_revision": 1},
                "binding_generation": 1,
                "window_generation": 1,
                "runtime_lease": {"runtime_hwnd": 101, "runtime_pid": os.getpid()},
            }

        def upsert_practice_permission(self, *, profile, expected_profile_revision):
            committed = dict(profile, profile_revision=expected_profile_revision + 1, enabled=True)
            self.profiles[committed["profile_id"]] = committed
            raise TimeoutError("timed out")

        def practice_permission_profiles(self):
            return list(self.profiles.values())

        def set_practice_permission_enabled(self, *, profile_id, expected_profile_revision, enabled):
            self.disabled.append((profile_id, expected_profile_revision))
            if profile_id in self.profiles:
                self.profiles[profile_id]["enabled"] = bool(enabled)
            return {"committed": True}

    import os
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    win_cls = _build_lost_station_window_class(LostStationBoard)
    win = win_cls.__new__(win_cls)
    win.controller = _TimeoutController()
    win.hwnd = 101
    win.tag = "tag-timeout"
    win.profile = None
    win.board = LostStationBoard(seed=71)
    win.ids = {k: f"exam.t7a3.{k}" for k in win.board.keys}
    with pytest.raises(TimeoutError, match="timed out"):
        win._start_ap1(
            {"scene_path": "facts.rescued", "operator": "eq", "expected": True},
            stepwise=True,
            max_actions=6,
            max_failures=1,
        )
    assert len(win.controller.profiles) == 1
    assert all(not p["enabled"] for p in win.controller.profiles.values())
    assert len(win.controller.disabled) == 1
    def unavailable():
        raise TimeoutError("permission query timed out")
    win.controller.practice_permission_profiles = unavailable
    with pytest.raises(RuntimeError, match="未能确认撤销 PP1 trial.station"):
        win._start_ap1(
            {"scene_path": "facts.rescued", "operator": "eq", "expected": True},
            stepwise=True, max_actions=6, max_failures=1,
        )
    assert app is not None


def test_t7a3_post_p_lazy_env_ocr_skip_and_hud_async(tmp_path, monkeypatch):
    from automation_studio.blueprint_runtime_product import (
        RuntimeServiceBundle,
        compile_saved_blueprint_product,
        run_compiled_blueprint_product,
    )
    from automation_studio.blueprint_v2 import BlueprintV2Node, BlueprintV2Project, save_blueprint_v2
    from automation_studio.canonical_post_p_services import build_canonical_post_p_services
    from automation_studio import hud_live_activity as hud
    from automation_studio.runtime_adapters import ocr_backend_registry
    from automation_studio.strategy_memory import VerifiedStrategyMemoryStore

    # 1. Post-P services must defer window_service.list_windows() until desktop_operator is actually invoked.
    list_calls = 0

    class _SpyWindowService:
        def list_windows(self, include_noise=True):
            nonlocal list_calls
            list_calls += 1
            return []

    project = BlueprintV2Project(
        name="key_only",
        entry_node="k",
        nodes=[BlueprintV2Node(id="k", spec="input.key_press", params={"key": "f"})],
    )
    services = build_canonical_post_p_services(
        project=project,
        run_id="t7a3-lazy",
        window_service=_SpyWindowService(),
        strategy_memory=VerifiedStrategyMemoryStore(),
    )
    assert list_calls == 0
    # Invoking desktop_operator_resolver triggers snapshot lazily once.
    services.desktop_operator_resolver(
        {"goal_id": "g1", "target_kind": "window", "window_title_contains": "nonexistent"},
        {"profile_id": "p1"},
        "t7a3-lazy",
        "inv-1",
        "n1",
    )
    assert list_calls == 1

    # 2. Atomic key_press blueprint must NOT instantiate OCRBackendRegistry / scan PATH for Tesseract.
    bp_path = tmp_path / "key_only.blueprint_v2.json"
    save_blueprint_v2(project, bp_path)
    compiled = compile_saved_blueprint_product(bp_path)
    monkeypatch.setattr(
        ocr_backend_registry,
        "OCRBackendRegistry",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("OCRBackendRegistry must not run for key-only plan")),
    )
    product_run = run_compiled_blueprint_product(
        compiled,
        services=RuntimeServiceBundle(dry_run_input_requested=True),
        execution_settings={"dry_run": True, "real_input": False},
    )
    assert product_run.result.ok is True

    # 3. Async HUD telemetry writer flushes cleanly for read_hud_live_activity without blocking emitters.
    state_dir = tmp_path / "hud_state"
    state_dir.mkdir()
    (state_dir / "koyori_resident_hud_status.json").write_text('{"process_state":"RUNNING"}', encoding="utf-8")
    monkeypatch.setenv("AUTOMATION_STUDIO_RESIDENT_STATE_DIR", str(state_dir))
    monkeypatch.delenv(hud.HUD_ACTIVITY_PATH_ENV, raising=False)
    hud.reset_hud_live_activity_cache()
    try:
        hud.record_hud_run_state(
            run_id="t7a3-hud",
            project_name="T7A3",
            active=True,
            real_input=False,
            dry_run=True,
            force=True,
        )
        snap = hud.read_hud_live_activity(state_dir)
        assert snap["run"]["run_id"] == "t7a3-hud"
        assert snap["run"]["active"] is True
    finally:
        hud.reset_hud_live_activity_cache()
