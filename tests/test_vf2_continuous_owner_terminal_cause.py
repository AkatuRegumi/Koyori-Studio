"""Owner lifecycle + actual shared plane/codec; recorded native OS boundaries.

The 30s boundary tests use real monotonic time. They are not Windows acceptance.
"""
from copy import deepcopy
import json
from pathlib import Path
import threading
import time

import pytest

from automation_studio.authoritative_video_recording import AuthoritativeVideoRecording
from automation_studio.authoritative_visual_live_client import AuthoritativeVisualLiveClient
from automation_studio.authoritative_visual_recording import inspect_recording_location
from automation_studio.gameplay_video import read_index, video_assets
from automation_studio.replay_review_workbench import ReplayReviewSession
from tests.test_vf1_continuous_visual_capture import capture_owner, _start_resident, wait_until
from tests.test_gtw11_windows_live_target_recovery import resident_live
from tests.test_vf2_authorized_video_recording import options, fresh_anchor

REGRESSION_META = {"tiers": ("focused",), "area": "authorized_video", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def test_expired_consumer_does_not_leave_its_guard_or_callback_on_other_demand(capture_owner):
    session, producer, _ = capture_owner
    revoked = []
    short_guard_calls = []
    session.request_continuous("long", fps=30, duration_s=120, session_duration_s=180,
        admission_guard=lambda: {"admitted": True}, on_revoke=lambda cid: revoked.append(("long", cid)))
    def short_guard():
        short_guard_calls.append(time.monotonic())
        # Its own scope is valid while registered, never after expiry.
        return {"admitted": "short" in session._continuous_demands, "reason": "SHORT_SCOPE_REVOKED"}
    session.request_continuous("short", fps=10, duration_s=.12,
        admission_guard=short_guard, on_revoke=lambda cid: revoked.append(("short", cid)))
    wait_until(lambda: ("short", "short") in revoked)
    frames = session.continuous_snapshot()["unique_frames"]
    calls = len(short_guard_calls)
    wait_until(lambda: session.continuous_snapshot()["unique_frames"] >= frames + 3)
    snapshot = session.continuous_snapshot()
    assert snapshot["active"] and set(snapshot["demands"]) == {"long"}
    assert len(short_guard_calls) == calls and not snapshot["first_terminal_cause"]
    assert revoked == [("short", "short")]
    session.release_continuous("long")
    assert revoked == [("short", "short"), ("long", "long")]
    assert producer.max_active == 1


def test_latest_admitted_consumer_cannot_hide_existing_guard_revocation(capture_owner):
    session, producer, _ = capture_owner
    health = {"admitted": True}
    session.request_continuous("first", fps=30, duration_s=120, admission_guard=lambda: health)
    session.request_continuous("second", fps=20, duration_s=120, admission_guard=lambda: {"admitted": True})
    wait_until(lambda: session.continuous_snapshot()["unique_frames"] >= 3)
    health.update(admitted=False, reason="HEALTH_STATE_HOT")
    wait_until(lambda: not session.continuous_snapshot()["worker_alive"])
    ended = session.continuous_snapshot()
    cause = ended["first_terminal_cause"]
    assert cause["reason"] == ended["reason"] == "HEALTH_STATE_HOT"
    assert cause["guard"]["consumer_id"] == "first" and cause["guard"]["decision"] == health
    assert set(cause["demands"]) == {"first", "second"}
    assert producer.max_active == 1


def test_last_release_atomically_fences_concurrent_request_until_join(capture_owner, monkeypatch):
    session, _, _ = capture_owner
    session.request_continuous("old", fps=30, duration_s=120, admission_guard=lambda: {"admitted": True})
    wait_until(lambda: session.continuous_snapshot()["unique_frames"] >= 2)
    original_stop = session.stop_continuous
    joining, resume = threading.Event(), threading.Event()
    def paused_join(reason):
        joining.set()
        assert resume.wait(3)
        return original_stop(reason)
    monkeypatch.setattr(session, "stop_continuous", paused_join)
    release = threading.Thread(target=lambda: session.release_continuous("old"))
    release.start()
    try:
        assert joining.wait(2)
        wait_until(lambda: not session.continuous_snapshot()["worker_alive"])
        with pytest.raises(RuntimeError, match="SCOPE_CLOSING"):
            session.request_continuous("new", fps=30, duration_s=120, admission_guard=lambda: {"admitted": True})
    finally: resume.set(); release.join(3)
    assert not release.is_alive()
    # Windows monotonic can have a 15ms tick. Let a truly new timestamp become
    # possible before the next scope; do not alter/fabricate producer evidence.
    wait_until(lambda: time.monotonic() > session.continuous_snapshot()["last_captured_at_monotonic"])
    session.request_continuous("new", fps=30, duration_s=120, admission_guard=lambda: {"admitted": True})
    assert session.continuous_snapshot()["active"]
    assert set(session.continuous_snapshot()["demands"]) == {"new"}, session.continuous_snapshot()
    assert not session.continuous_snapshot()["first_terminal_cause"]


@pytest.mark.parametrize("failure", ["expiry", "health", "provider"])
def test_first_owner_cause_survives_release_and_subsequent_low_frequency_frames(capture_owner, failure):
    session, producer, _ = capture_owner
    guard = {"admitted": True}
    session.request_continuous("video", fps=30, duration_s=.14 if failure == "expiry" else 120,
        admission_guard=lambda: guard)
    wait_until(lambda: session.continuous_snapshot()["unique_frames"] >= 2)
    if failure == "health": guard.update(admitted=False, reason="HEALTH_SENSOR_STALE", age_ms=8001)
    if failure == "provider": producer.fault = True
    wait_until(lambda: not session.continuous_snapshot()["worker_alive"])
    first = session.continuous_snapshot()["first_terminal_cause"]
    assert first["owner"] == "CaptureBackendV2Session" and "video" in first["demands"]
    if failure == "expiry":
        assert first["reason"] == "CONTINUOUS_VISUAL_EXPIRED"
        assert first["at_monotonic"] >= first["demands"]["video"]["expires_at_monotonic"]
    if failure == "health": assert first["guard"]["decision"] == guard
    if failure == "provider":
        assert not first["capture_event"]["ok"]
        assert "recorded_device_lost" in first["capture_event"]["detail"]
    producer.fault = False
    assert session.capture_once().ok
    session.release_continuous("unrelated-live")
    session.release_continuous("video")
    session.stop_continuous("later_cleanup")
    assert session.continuous_snapshot()["first_terminal_cause"] == first
    changed = session.continuous_snapshot(); changed["first_terminal_cause"]["reason"] = "external forged cause"
    assert session.continuous_snapshot()["first_terminal_cause"] == first
    assert len(session.continuous_snapshot()["demand_history"]) <= 64


@pytest.mark.parametrize("window", [0, 1])
def test_real_30_second_segment_boundary_does_not_revoke_capture(resident_live, tmp_path, window):
    f = resident_live; _start_resident(f, (f.first, f.second)[window])
    client = AuthoritativeVisualLiveClient(f.controller); client.start()
    target = f.controller.window_target_status(); anchor = fresh_anchor(client, target)
    root = tmp_path / "explicit-dataset"
    job = AuthoritativeVideoRecording(root, controller=f.controller, target=target, anchor=anchor,
        location=inspect_recording_location(root), options=options(segment_s=30, duration_s=180))
    try:
        wait_until(lambda: any(t["operation"] == "segment_close_completed"
            for t in job.snapshot().get("segment_timings", [])) or job.snapshot()["done"], timeout=38)
        snap = job.snapshot()
        assert snap["state"] == "RECORDING", snap
        capture = f.controller.authoritative_visual_demand_snapshot()["continuous_visual"]
        assert capture["active"] and job.sequence_id in capture["demands"]
        assert not capture["first_terminal_cause"] and snap["renewals"] == 0
        rows = json.loads((Path(snap["recovery_directory"]) / "recovery.json").read_text())["segments"][0]["frames"]
        assert rows[-1][1] - rows[0][1] >= 29
        assert time.monotonic() - job._started_at >= 30
        operations = {t["operation"] for t in snap["segment_timings"]}
        assert {"segment_open", "segment_validate", "segment_hash", "segment_fsync",
            "journal_fsync_and_commit", "encode_flush_and_container_close"} <= operations
        count = snap["successful_reads"]
        wait_until(lambda: job.snapshot()["successful_reads"] > count + 3)
        job.stop_and_save(target=f.controller.window_target_status())
        wait_until(lambda: job.snapshot()["done"], timeout=8)
        saved = job.snapshot(); assert saved["state"] == "SAVED", saved
        asset = video_assets(job.store.load())[0]
        assert asset["duration_us"] >= 30_000_000 and asset["stats"]["segment_count"] >= 2
        assert asset["stats"]["completion"] == "user_stopped_or_duration_limit"
        index = read_index(root / asset["index_path"], frame_count=asset["frame_count"])
        assert all(b[0] > a[0] for a,b in zip(index,index[1:]))
        replay = ReplayReviewSession(root)
        try:
            for position in (0, len(index)-1, len(index)//2):
                replay.seek_index(position); assert replay.current_image_bytes()[:2] == b"BM"
        finally: replay.close()
    finally: job.abort("test cleanup"); job._worker.join(6); client.stop()


@pytest.mark.parametrize("window", [0, 1])
@pytest.mark.parametrize("revoke", ["health", "target", "resident"])
def test_terminal_capture_evidence_reaches_recorder_and_recovery_journal(resident_live, tmp_path, window, revoke):
    f = resident_live; _start_resident(f, (f.first, f.second)[window])
    health = {"admitted": True, "reason": "HEALTH_ADMITTED", "health_generation": 1}
    f.host.set_continuous_visual_admission_provider(lambda: dict(health))
    client = AuthoritativeVisualLiveClient(f.controller); client.start()
    target = f.controller.window_target_status(); anchor = fresh_anchor(client, target)
    root = tmp_path / "not-committed"
    job = AuthoritativeVideoRecording(root, controller=f.controller, target=target, anchor=anchor,
        location=inspect_recording_location(root), options=options())
    try:
        wait_until(lambda: job.snapshot()["written_frames"] >= 8 or job.snapshot()["done"])
        assert job.snapshot()["state"] == "RECORDING", job.snapshot()
        session = f.environment._capture_session_for_runtime(f.environment._session)
        if revoke == "health": health.update(admitted=False, reason="HEALTH_STATE_HOT", health_generation=2)
        if revoke == "target": f.authority.invalidate_runtime_continuity(reason="test_target_revoked", block_resolution=True)
        if revoke == "resident": f.environment.enter_active_task()
        wait_until(lambda: job.snapshot()["done"])
        snap = job.snapshot()
        assert snap["state"] != "SAVED" and not job.store.path.exists()
        cause = snap["capture_owner_first_terminal"]
        assert cause == session.continuous_snapshot()["first_terminal_cause"]
        assert job.sequence_id in cause["demands"]
        decision = cause["guard"]["decision"]
        assert decision["window_target_lease"] == target["runtime_lease"]
        assert decision["resident_lifecycle"]["scene_session_id"]
        if revoke == "health": assert cause["reason"] == "HEALTH_STATE_HOT" and decision["health_generation"] == 2
        if revoke == "target":
            if cause["reason"] == "CONTINUOUS_VISUAL_RELEASED":
                # Recorder can fence the target before the next Owner capture.
                # Preserve this real ordering, never relabel cleanup as the
                # original failure. Both paths must stop and cannot publish.
                first = snap["recorder_first_terminal"]
                assert first["reason"] == "VIDEO_TARGET_CHANGED"
                assert first["at_monotonic"] <= cause["at_monotonic"]
            else: assert "TARGET_REVOKED" in cause["reason"] or "resident_window_target" in cause["reason"]
        if revoke == "resident":
            assert cause["reason"] in {"CONTINUOUS_VISUAL_RESIDENT_UNAVAILABLE", "resident_observation_yield_to_active_task"}
            closed = f.environment.continuous_visual_snapshot()["last_closed_session"]
            assert closed["capture"]["first_terminal_cause"] == cause
        journal = json.loads((Path(snap["recovery_directory"]) / "recovery.json").read_text())
        assert journal["diagnostics"]["capture_owner_first_terminal"] == cause
        assert journal["diagnostics"]["reason"] == snap["reason"] and journal["segments"]
        if revoke == "health":
            original = deepcopy(cause)
            health.update(admitted=True, reason="HEALTH_ADMITTED")
            job.recover_confirmed_segments(); wait_until(lambda: job.snapshot()["done"])
            assert job.snapshot()["state"] == "SAVED", job.snapshot()
            asset = video_assets(job.store.load())[0]
            assert asset["stats"]["completion"] == "recovered_partial"
            assert asset["stats"]["capture_owner_first_terminal"] == original
    finally: job.abort("test cleanup"); job._worker.join(6); client.stop()
