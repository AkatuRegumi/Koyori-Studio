"""Real shared memory / Resident / codec / Store; recorded OS boundaries.

These interleavings and accelerated lease clocks are deterministic regression,
never a Windows three-minute recording acceptance claim.
"""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace
import time

import pytest

import automation_studio.authoritative_visual_data_plane as plane_module
import automation_studio.authoritative_video_recording as video_module
from automation_studio.authoritative_visual_data_plane import (
    SharedLatestFrameDataPlane, SharedLatestFrameReader, SharedFramePayloadRef,
    SharedFrameReadContention, DATA_PLANE_SLOT_INVALID, DATA_PLANE_REF_PLANE_MISMATCH,
)
from automation_studio.authoritative_visual_live_client import AuthoritativeVisualLiveClient
from automation_studio.authoritative_visual_recording import inspect_recording_location
from automation_studio.authoritative_video_recording import AuthoritativeVideoRecording
from automation_studio.gameplay_video import read_index, video_assets, file_hash
from automation_studio.replay_review_workbench import ReplayReviewSession
from tests.test_gameplay_live_canvas_a03_shared_frame_data_plane import _frame
from tests.test_gtw11_windows_live_target_recovery import resident_live
from tests.test_gtw1_gameplay_replay_timeline import qapp
from tests.test_vf1_continuous_visual_capture import _start_resident, wait_until, capture_owner
from tests.test_vf2_authorized_video_recording import fresh_anchor, options

REGRESSION_META = {"tiers": ("focused",), "area": "authorized_video", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def _slot(plane, ref):
    return ref.slot_index * (plane_module.SLOT_HEADER_SIZE + plane.slot_capacity_bytes)


@pytest.mark.parametrize("window", [0, 1])
@pytest.mark.parametrize("mode,count", [("busy", 1), ("overwritten", 3)])
def test_real_slot_contention_recovers_and_commits_exact_vfr(resident_live, tmp_path, monkeypatch, window, mode, count):
    f = resident_live
    _start_resident(f, (f.first, f.second)[window])
    client = AuthoritativeVisualLiveClient(f.controller); client.start()
    target = f.controller.window_target_status(); anchor = fresh_anchor(client, target)
    original = SharedLatestFrameReader.read_latest_into
    evidence = []
    successful_before_race = []

    def interleave(reader, payload_ref, buffer):
        if len(successful_before_race) < 3:
            result = original(reader, payload_ref, buffer)
            if result.ok: successful_before_race.append(result)
            return result
        if len(evidence) >= count: return original(reader, payload_ref, buffer)
        ref = SharedFramePayloadRef.decode(payload_ref)
        base = _slot(f.plane, ref)
        if mode == "busy":
            # Pause a real slot in its odd-commit phase. No fake read result,
            # pixel injection, extra capture call or replacement producer.
            with f.plane._lock:
                header = plane_module.SLOT_HEADER_STRUCT.unpack_from(f.plane._shm.buf, base)
                plane_module.SLOT_HEADER_STRUCT.pack_into(f.plane._shm.buf, base, header[0] | 1, header[1])
                try: result = original(reader, payload_ref, buffer)
                finally: plane_module.SLOT_HEADER_STRUCT.pack_into(f.plane._shm.buf, base, *header)
        else:
            # The SAME actual Resident producer overwrites this double-buffer
            # slot while the consumer retains only an old control response.
            def overwritten():
                with f.plane._lock:
                    commit, _size = plane_module.SLOT_HEADER_STRUCT.unpack_from(f.plane._shm.buf, base)
                    return commit > ref.commit_sequence and not commit % 2
            wait_until(overwritten)
            result = original(reader, payload_ref, buffer)
        assert not result.ok and result.transient
        expected = SharedFrameReadContention.BUSY if mode == "busy" else SharedFrameReadContention.OVERWRITTEN
        assert result.contention == expected
        evidence.append(result)
        return result

    monkeypatch.setattr(SharedLatestFrameReader, "read_latest_into", interleave)
    root = tmp_path / "explicit-video"
    job = AuthoritativeVideoRecording(root, controller=f.controller, target=target, anchor=anchor,
        location=inspect_recording_location(root), options=options())
    try:
        wait_until(lambda: job.snapshot()["written_frames"] >= 9 or job.snapshot()["done"])
        before = job.snapshot()
        assert before["state"] == "RECORDING", before
        assert len(evidence) == count
        assert before["shared_slot_contentions"] >= count
        assert before["successful_reads"] == before["accepted_frames"] + before["queue_dropped_frames"]
        if mode == "overwritten":
            assert before["shared_slot_overwrites"] >= count
            assert before["publication_gaps"] > 0
        job.stop_and_save(target=f.controller.window_target_status())
        wait_until(lambda: job.snapshot()["done"])
        saved = job.snapshot(); assert saved["state"] == "SAVED", saved
        asset = video_assets(job.store.load())[0]
        rows = read_index(job.store.root / asset["index_path"], frame_count=asset["frame_count"], expected_sha256=asset["index_sha256"])
        assert all(b[0] > a[0] and b[1] > a[1] and b[3] > a[3] for a, b in zip(rows, rows[1:]))
        assert len({r[2] for r in rows}) == len(rows) == saved["written_frames"]
        assert asset["stats"]["shared_slot_contentions"] == saved["shared_slot_contentions"]
        assert asset["source"]["window_target"]["runtime_lease"] == target["runtime_lease"]
        with_replay = ReplayReviewSession(root)
        try:
            for i in (0, len(rows) - 1, 1, 0):
                with_replay.seek_index(i)
                assert with_replay.current_image_bytes()[:2] == b"BM"
                assert with_replay.current_video_time_us() == rows[i][0]
        finally: with_replay.close()
        assert not f.environment.continuous_visual_snapshot()["active"]
        assert f.windows.foreground_calls == 0
    finally:
        job.abort("test cleanup"); job._worker.join(6); client.stop()
        assert not job._reader.is_alive() and not job._worker.is_alive()


def test_real_torn_copy_is_discarded_before_live_exposes_pixels(monkeypatch):
    from tests.test_gameplay_live_canvas_a04_readonly_subscriber import _CoordinatorController, _publish_resident_frame, _frame as rgb_frame
    from automation_studio.authoritative_visual_handoff import AuthoritativeVisualHandoffCoordinator
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    owner = AuthoritativeVisualHandoffCoordinator(data_plane=plane)
    client = AuthoritativeVisualLiveClient(_CoordinatorController(owner)); client.start()
    first = _publish_resident_frame(owner, "source", rgb_frame(1))
    projection = owner.snapshot()["latest_projection"]
    ref = SharedFramePayloadRef.decode(projection["frame"]["payload_ref"])
    struct = plane_module.SLOT_HEADER_STRUCT
    calls = []

    class InterleavingHeader:
        def unpack_from(self, buffer, offset):
            result = struct.unpack_from(buffer, offset)
            calls.append(result)
            if len(calls) == 1:
                # Begin a slot overwrite BETWEEN the reader's two checks.
                struct.pack_into(buffer, offset, ref.commit_sequence + 1, ref.payload_size)
                start = offset + plane_module.SLOT_HEADER_SIZE
                buffer[start:start + ref.payload_size] = b"x" * ref.payload_size
            return result
        def pack_into(self, *args): return struct.pack_into(*args)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(plane_module, "SLOT_HEADER_STRUCT", InterleavingHeader())
            rejected = client.poll_latest()
        assert not rejected.updated and rejected.buffer is None and rejected.transient_read
        assert rejected.read_contention == SharedFrameReadContention.CHANGED_DURING_COPY
        assert client.snapshot()["last_frame_id"] == ""  # failed read never advances cursor
        _publish_resident_frame(owner, "source", rgb_frame(2))
        good = client.poll_latest()
        assert good.updated and bytes(good.buffer[:good.payload_byte_size]) != b"x" * good.payload_byte_size
        assert first["data"]["accepted"]
    finally: client.stop(); owner.close()


@pytest.mark.parametrize("fault", ["size", "regressed_commit", "invalid_ref", "generation", "closed_plane",
    "oversized_new_slot", "empty_new_slot"])
def test_real_structural_errors_are_not_transient(fault):
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=4096)
    plane.subscribe("reader"); token = plane.activate_writer(authority_epoch=1, writer_id="owner")
    reader = SharedLatestFrameReader()
    try:
        published = plane.publish_frame(token, _frame(1, b"a" * 128))
        ref = SharedFramePayloadRef.decode(published.payload_ref); base = _slot(plane, ref)
        if fault == "size": plane_module.SLOT_HEADER_STRUCT.pack_into(plane._shm.buf, base, ref.commit_sequence, 127)
        if fault == "regressed_commit": plane_module.SLOT_HEADER_STRUCT.pack_into(plane._shm.buf, base, 0, 128)
        if fault in {"oversized_new_slot", "empty_new_slot"}:
            plane_module.SLOT_HEADER_STRUCT.pack_into(plane._shm.buf, base, ref.commit_sequence + 2,
                plane.slot_capacity_bytes + 1 if fault == "oversized_new_slot" else 0)
        if fault == "invalid_ref": ref = replace(ref, slot_header_size=999)
        if fault == "generation":
            assert reader.read_latest_into(ref.encode(), bytearray(4096)).ok
            ref = replace(ref, plane_generation="foreign-generation")
        if fault == "closed_plane": plane.close()
        rejected = reader.read_latest_into(ref.encode(), bytearray(4096))
        assert not rejected.ok and not rejected.transient
        if fault in {"size", "regressed_commit", "oversized_new_slot", "empty_new_slot"}:
            assert rejected.reason == DATA_PLANE_SLOT_INVALID
        if fault in {"closed_plane", "generation"}: assert rejected.reason == DATA_PLANE_REF_PLANE_MISMATCH
    finally: reader.close(); plane.close()


@pytest.mark.parametrize("window", [0, 1])
@pytest.mark.parametrize("stall", ["frozen_projection", "stale_frames"])
def test_no_progress_deadline_preserves_verified_segments_for_explicit_store_recovery(resident_live, tmp_path, monkeypatch, window, stall):
    import automation_studio.authoritative_visual_live_client as live_module
    f = resident_live; _start_resident(f, (f.first, f.second)[window])
    client = AuthoritativeVisualLiveClient(f.controller); client.start()
    target = f.controller.window_target_status(); anchor = fresh_anchor(client, target)
    root = tmp_path / "not-yet-saved"
    clock = {"offset": 0.}
    monkeypatch.setattr(video_module, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + clock["offset"],
        perf_counter=time.perf_counter, process_time=time.process_time))
    job = AuthoritativeVideoRecording(root, controller=f.controller, target=target, anchor=anchor,
        location=inspect_recording_location(root), options=options())
    try:
        wait_until(lambda: job.snapshot()["written_frames"] >= 8 or job.snapshot()["done"])
        assert job.snapshot()["state"] == "RECORDING", job.snapshot()
        if stall == "frozen_projection":
            frozen = deepcopy(f.controller.authoritative_visual_snapshot())
            monkeypatch.setattr(f.controller, "authoritative_visual_snapshot", lambda: deepcopy(frozen))
        else:
            # Advance only the formal consumer age clock; stale pixels never
            # reach the encoder although the authorized owner stays active.
            monkeypatch.setattr(live_module, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + 2.1))
        wait_until(lambda: job.snapshot()["no_progress_s"] > .01)
        assert not job.snapshot()["done"]  # one missed read never ends recording
        clock["offset"] += 3.1
        wait_until(lambda: job.snapshot()["done"])
        failed = job.snapshot()
        assert failed["state"] == "ABORTED" and "VIDEO_NO_FRESH_PROGRESS" in failed["reason"], failed
        assert not job.store.path.exists() and failed["recoverable_segments"] > 0
        assert "3 秒" in failed["reason_message"]
        scratch = Path(failed["recovery_directory"])
        closed = {p: file_hash(p) for p in scratch.glob("segment-*.mp4")}
        journal = json.loads((scratch / "recovery.json").read_text(encoding="utf-8"))
        assert journal["source"]["window_target"]["runtime_lease"] == target["runtime_lease"]
        assert all(file_hash(p) == h for p, h in closed.items())
        user_file = scratch / "user-note.txt"; user_file.write_bytes(b"private unchanged")
        job.recover_confirmed_segments()
        wait_until(lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "SAVED", job.snapshot()
        asset = video_assets(job.store.load())[0]
        assert asset["stats"]["completion"] == "recovered_partial"
        assert "VIDEO_NO_FRESH_PROGRESS" in asset["stats"]["interruption_reason"]
        assert user_file.read_bytes() == b"private unchanged"
        replay = ReplayReviewSession(root)
        try: assert replay.current_image_bytes()[:2] == b"BM"
        finally: replay.close()
        assert not f.environment.continuous_visual_snapshot()["active"]
    finally: job.abort("test cleanup"); job._worker.join(6); client.stop()


@pytest.mark.parametrize("window", [0, 1])
def test_gameplay_live_read_race_cannot_abort_healthy_video_consumer(resident_live, tmp_path, qapp, monkeypatch, window):
    from PySide6.QtWidgets import QFileDialog, QPushButton, QLabel
    from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench
    from automation_studio.ui_qt.authoritative_live_canvas import AuthoritativeLiveCanvasWidget
    from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
    from tests.test_gtw12_live_recording_replay import _wait
    f = resident_live; _start_resident(f, (f.first, f.second)[window])
    destination = tmp_path / "chosen-dataset"; destination.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(destination))
    original_options = video_module.VideoRecordingOptions
    monkeypatch.setattr(video_module, "VideoRecordingOptions", lambda **kw: original_options(**{
        **kw, "prefer_nvenc": False, "min_free_bytes": 0}))
    dialog = open_gameplay_trial_workbench(None, f.controller)
    try:
        canvas = dialog.findChild(AuthoritativeLiveCanvasWidget)
        _wait(qapp, lambda: canvas._image is not None)
        dialog.findChild(QPushButton, "gameplayRecordingLocation").click()
        dialog.findChild(QPushButton, "gameplayVideoRecordingStart").click()
        job = dialog._gtw12_recording_state["job"]
        assert isinstance(job, AuthoritativeVideoRecording)
        _wait(qapp, lambda: job.snapshot()["written_frames"] >= 6 or job.snapshot()["done"])
        assert job.snapshot()["state"] == "RECORDING", job.snapshot()
        ui_client = dialog._a04_live_canvas_client
        original_read = ui_client._reader.read_latest_into; reads = []
        original_clear = canvas.clear_frame; clears = []
        def clear_old_pixels(message):
            original_clear(message)
            clears.append(canvas._image is None)
        monkeypatch.setattr(canvas, "clear_frame", clear_old_pixels)

        def busy_once(ref_string, buffer):
            if reads: return original_read(ref_string, buffer)
            ref = SharedFramePayloadRef.decode(ref_string); base = _slot(f.plane, ref)
            with f.plane._lock:
                header = plane_module.SLOT_HEADER_STRUCT.unpack_from(f.plane._shm.buf, base)
                plane_module.SLOT_HEADER_STRUCT.pack_into(f.plane._shm.buf, base, header[0] | 1, header[1])
                try: result = original_read(ref_string, buffer)
                finally: plane_module.SLOT_HEADER_STRUCT.pack_into(f.plane._shm.buf, base, *header)
            assert result.transient
            reads.append(result)
            return result

        monkeypatch.setattr(ui_client._reader, "read_latest_into", busy_once)
        _wait(qapp, lambda: bool(reads))
        assert clears and all(clears)
        assert not job.snapshot()["done"] and job.snapshot()["state"] == "RECORDING", job.snapshot()
        _wait(qapp, lambda: canvas._image is not None and job.snapshot()["written_frames"] >= 9)
        dialog.findChild(QPushButton, "gameplayRecordingSave").click()
        _wait(qapp, lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "SAVED", job.snapshot()
        dialog._v490_poll_timer.timeout.emit()
        status = dialog.findChild(QLabel, "gameplayRecordingStatus")
        assert "已保存" in status.text() and "H.264" in status.text()
        assert "共享槽竞争" not in status.text()
        assert all(field in status.toolTip() for field in ("共享槽竞争", "续期", "PTS FPS"))
        replay = dialog.findChild(ProjectReplayReviewWidget)
        assert replay.session and replay.session.current_image_bytes()[:2] == b"BM"
    finally: dialog.close(); qapp.processEvents()


@pytest.mark.parametrize("generation", ["source_generation", "device_generation", "authority_epoch",
    "plane_generation", "stale_plane_generation"])
def test_foreign_projection_generation_is_terminal_even_without_pixels(resident_live, tmp_path, monkeypatch, generation):
    f = resident_live; _start_resident(f, f.first)
    client = AuthoritativeVisualLiveClient(f.controller); client.start()
    target = f.controller.window_target_status(); anchor = fresh_anchor(client, target)
    root = tmp_path / "uncommitted"
    job = AuthoritativeVideoRecording(root, controller=f.controller, target=target, anchor=anchor,
        location=inspect_recording_location(root), options=options())
    try:
        wait_until(lambda: job.snapshot()["written_frames"] >= 4 or job.snapshot()["done"])
        assert job.snapshot()["state"] == "RECORDING", job.snapshot()
        snapshot = deepcopy(f.controller.authoritative_visual_snapshot())
        projection = snapshot["latest_projection"]
        if generation == "authority_epoch": projection[generation] += 1
        elif generation in {"plane_generation", "stale_plane_generation"}:
            ref = SharedFramePayloadRef.decode(projection["frame"]["payload_ref"])
            projection["frame"]["payload_ref"] = replace(ref, plane_generation="foreign-generation").encode()
            if generation == "stale_plane_generation": projection["frame"]["captured_at_monotonic"] = time.monotonic() - 3
        else: projection["frame"][generation] += 1
        monkeypatch.setattr(f.controller, "authoritative_visual_snapshot", lambda: deepcopy(snapshot))
        wait_until(lambda: job.snapshot()["done"])
        expected = DATA_PLANE_REF_PLANE_MISMATCH if generation in {"plane_generation", "stale_plane_generation"} else "VIDEO_SOURCE_CHANGED"
        assert expected in job.snapshot()["reason"]
        assert not job.store.path.exists() and job.snapshot()["state"] != "SAVED"
    finally: job.abort("test cleanup"); job._worker.join(6); client.stop()


@pytest.mark.parametrize("window", [0, 1])
def test_new_authorization_lease_for_same_window_still_terminates_recording(resident_live, tmp_path, window):
    f = resident_live; selected = (f.first, f.second)[window]
    _start_resident(f, selected)
    client = AuthoritativeVisualLiveClient(f.controller); client.start()
    target = f.controller.window_target_status(); anchor = fresh_anchor(client, target)
    root = tmp_path / "revoked-lease"
    job = AuthoritativeVideoRecording(root, controller=f.controller, target=target, anchor=anchor,
        location=inspect_recording_location(root), options=options())
    try:
        wait_until(lambda: job.snapshot()["written_frames"] >= 4 or job.snapshot()["done"])
        assert job.snapshot()["state"] == "RECORDING", job.snapshot()
        f.controller.bind_window_target_selected(hwnd=selected.hwnd)
        renewed = f.controller.window_target_status()
        assert renewed["runtime_lease"]["runtime_hwnd"] == target["runtime_lease"]["runtime_hwnd"]
        assert renewed["runtime_lease"]["lease_id"] != target["runtime_lease"]["lease_id"]
        wait_until(lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] != "SAVED" and not job.store.path.exists()
        assert job.snapshot()["reason"]
        assert not f.environment.continuous_visual_snapshot()["active"]
    finally: job.abort("test cleanup"); job._worker.join(6); client.stop()


def test_existing_owner_renewal_crosses_120_and_clamps_final_session_deadline(capture_owner, monkeypatch):
    import automation_studio.capture_backend_v2_runtime as capture_module
    session, producer, _ = capture_owner
    health = {"admitted": True}; guard_calls = []
    def guard(): guard_calls.append(True); return health
    session.request_continuous("same-video", fps=30, duration_s=120, session_duration_s=180, admission_guard=guard)
    wait_until(lambda: session.continuous_snapshot()["unique_frames"] >= 2)
    worker = session._continuous_worker
    with session._capture_condition, monkeypatch.context() as patch:
        original = session.continuous_snapshot()["demands"]["same-video"]
        start = original["session_deadline_monotonic"] - 180
        patch.setattr(capture_module, "monotonic", lambda: start + 60)
        calls = len(guard_calls)
        first = session.renew_continuous("same-video")["demands"]["same-video"]
        assert len(guard_calls) == calls + 1
        assert first["expires_at_monotonic"] == original["session_deadline_monotonic"]
        patch.setattr(capture_module, "monotonic", lambda: start + 121)
        second = session.renew_continuous("same-video")["demands"]["same-video"]
        assert second["renewals"] == 2 and second["expires_at_monotonic"] == original["session_deadline_monotonic"]
        assert session._continuous_worker is worker
        patch.setattr(capture_module, "monotonic", lambda: original["session_deadline_monotonic"])
        with pytest.raises(RuntimeError, match="EXPIRED_OR_REVOKED"): session.renew_continuous("same-video")
    session.release_continuous("same-video")
    assert producer.max_active == 1 and not session.continuous_snapshot()["active"]


def test_recording_consumer_renews_via_existing_resident_rpc_and_stops_same_owner(resident_live, tmp_path, monkeypatch):
    import automation_studio.capture_backend_v2_runtime as capture_module
    f = resident_live; _start_resident(f, f.first)
    client = AuthoritativeVisualLiveClient(f.controller); client.start()
    target = f.controller.window_target_status(); anchor = fresh_anchor(client, target)
    root = tmp_path / "renewed-recording"
    job = AuthoritativeVideoRecording(root, controller=f.controller, target=target, anchor=anchor,
        location=inspect_recording_location(root), options=options(duration_s=180))
    try:
        wait_until(lambda: job.snapshot()["written_frames"] >= 4 or job.snapshot()["done"])
        assert job.snapshot()["state"] == "RECORDING", job.snapshot()
        session = f.environment._capture_session_for_runtime(f.environment._session)
        original = session.continuous_snapshot()["demands"][job.sequence_id]
        worker = session._continuous_worker; renew = session.renew_continuous; calls = []
        start = original["session_deadline_monotonic"] - 180

        def owner_renew(consumer_id, *, duration_s):
            # Called by the REAL Resident RPC handler, with the existing source
            # guard. Hold its capture lock so no producer uses the lease clock.
            with session._capture_condition, monkeypatch.context() as patch:
                patch.setattr(capture_module, "monotonic", lambda: start + (61 if not calls else 121))
                result = renew(consumer_id, duration_s=duration_s)
                calls.append((consumer_id, duration_s, result["demands"][consumer_id]))
                return result

        monkeypatch.setattr(session, "renew_continuous", owner_renew)
        # Make the consumer's renewal timer due without advancing its separate
        # no-progress clock while a read is in flight. Only the locked Owner
        # lease clock is accelerated to 61/121s; capture timestamps stay real.
        job._next_renewal_at = 0
        wait_until(lambda: job.snapshot()["renewals"] == 1 or job.snapshot()["done"])
        assert job.snapshot()["state"] == "RECORDING", job.snapshot()
        assert job._next_renewal_at > time.monotonic()
        job._next_renewal_at = 0
        wait_until(lambda: job.snapshot()["renewals"] == 2 or job.snapshot()["done"])
        assert job.snapshot()["state"] == "RECORDING", job.snapshot()
        assert all(c[:2] == (job.sequence_id, 120) for c in calls)
        assert all(c[2]["expires_at_monotonic"] == original["session_deadline_monotonic"] for c in calls)
        assert session._continuous_worker is worker
        # The final hard Session deadline is checked separately under the Owner
        # lock above. Stop this real VFR recording explicitly; do not turn a
        # consumer clock jump into fabricated 181-second capture timestamps.
        job.stop_and_save(target=f.controller.window_target_status())
        wait_until(lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "SAVED", job.snapshot()
        assert len(calls) == 2 and not session.continuous_snapshot()["active"]
        assert video_assets(job.store.load())[0]["stats"]["completion"] == "user_stopped_or_duration_limit"
        assert video_assets(job.store.load())[0]["stats"]["renewals"] == 2
    finally: job.abort("test cleanup"); job._worker.join(6); client.stop()
