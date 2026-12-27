"""Real Resident capture adapter / shared-plane / dataset / Qt integration.

Only native window discovery and MSS grab use recorded boundaries. This gate
does not claim Windows live acceptance, FPS, MP4 or actual input execution.
"""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from shiboken6 import isValid
import threading
import time

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QFileDialog, QLabel, QMessageBox, QPushButton

from automation_studio.authoritative_visual_live_client import AuthoritativeVisualLiveClient
from automation_studio.authoritative_visual_recording import (
    AuthoritativeVisualRecording, AuthoritativeVisualRecordingError,
    inspect_recording_location, recording_subdirectory,
)
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.capture_backend_product import materialize_capture_backend_product
from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench
from automation_studio.koyori_project_context import ROLE_TRAINING_DATASET, ROLE_WINDOW_TARGET
from automation_studio.live_capture_label_mode import LIVE_CAPTURE_SEQUENCE_STAGING_DIR
from automation_studio.training_dataset_project import AnnotationProjectStore, TrainingDatasetProjectError
from automation_studio.ui_qt.authoritative_live_canvas import AuthoritativeLiveCanvasWidget
from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
from tests.test_gtw1_gameplay_replay_timeline import qapp, _button, _pixels, _recorded_project, _select_product_roles
from tests.test_gtw11_windows_live_target_recovery import resident_live
from tests.test_product_window_target_binding_wb2 import _write_target_role_project

REGRESSION_META = {"tiers": ("focused",), "area": "gameplay_recording", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def _runtime(f, session="recording.source"):
    compiled = compile_saved_blueprint_product(_write_target_role_project(f.root))
    return materialize_capture_backend_product(compiled.plan, run_id=session,
        window_service=f.windows, mss_provider=f.provider,
        window_target_lease_provider=f.authority.resolve_role_lease,
        window_target_lease_validator=f.authority.validate_runtime_lease,
        frame_data_plane_publisher=f.owner.frame_data_plane_publisher_for_resident_session(session),
        scene_state_projection_observer=lambda scene: f.owner.publish_resident_scene_state(scene, session))


def _wait(qapp, predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return
        QTest.qWait(10)
    assert predicate(), "bounded recording worker did not reach expected state"


def _cleanup(job):
    job.abort("test cleanup")
    job._worker.join(timeout=5)
    assert not job._worker.is_alive()


@pytest.mark.parametrize("target_index,with_project", [(0, False), (1, True)])
@pytest.mark.parametrize("location_kind", ["empty", "existing", "ordinary"])
def test_capture_live_record_save_replay_navigation_and_back_to_live(
    resident_live, qapp, monkeypatch, tmp_path, target_index, with_project, location_kind,
):
    f = resident_live
    chosen = (f.first, f.second)[target_index]
    f.controller.bind_window_target_selected(hwnd=chosen.hwnd)
    project = _recorded_project(tmp_path / "project", record=False) if with_project else None
    if project:
        _select_product_roles(project, (ROLE_TRAINING_DATASET, ROLE_WINDOW_TARGET))
        f.controller.koyori_project_manifest_path = project["manifest"].manifest_path
    before_project = {p: p.read_bytes() for p in (project["store"].path, project["context"].path, project["index"].path)} if project else {}
    destination = tmp_path / "explicit-user-recording"
    destination.mkdir()
    originals = {}
    prior_frames = ()
    if location_kind == "existing":
        existing = _recorded_project(destination)
        destination = existing["store"].root
        prior_frames = existing["store"].load().frames
        originals = {destination / f.relative_path: (destination / f.relative_path).read_bytes() for f in prior_frames}
    elif location_kind == "ordinary":
        (destination / "ordinary.txt").write_bytes(b"user data\x00\xff")
        originals = {destination / "ordinary.txt": b"user data\x00\xff"}
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(destination))
    confirmations = []
    def confirm(_parent, title, text, *args):
        confirmations.append((title, text))
        return QMessageBox.Yes
    monkeypatch.setattr(QMessageBox, "question", confirm)
    dialog = open_gameplay_trial_workbench(None, f.controller)
    runtime = _runtime(f)
    try:
        qapp.processEvents()
        if with_project and location_kind == "existing":
            # A manual Replay source must not become a recording destination,
            # nor prevent a later completed recording's exact handoff.
            from tests.test_replay_explicit_recording_source import _choose
            manual = _recorded_project(tmp_path / "manual-replay")
            select = dialog.findChild(QComboBox, "gameplayViewMode")
            select.setCurrentIndex(select.findData("REPLAY"))
            replay = dialog.findChild(ProjectReplayReviewWidget)
            _choose(replay, manual["store"].root, monkeypatch)
            assert replay.session.store.root == manual["store"].root
            assert dialog._gtw12_recording_state["job"] is None
            select.setCurrentIndex(select.findData("LIVE"))
        runtime.scene_state_provider()
        dialog._a04_live_canvas_timer.timeout.emit()
        canvas = dialog.findChild(AuthoritativeLiveCanvasWidget)
        assert canvas._image is not None
        assert not dialog.findChild(QPushButton, "gameplayRecordingStart").isEnabled()
        dialog.findChild(QPushButton, "gameplayRecordingLocation").click()
        selected = dialog._gtw12_recording_state["dataset"]
        assert str(selected) in dialog.findChild(QLabel, "gameplayRecordingStatus").text()
        assert dialog._gtw12_recording_state["job"] is None
        if location_kind == "ordinary":
            assert selected.parent == destination.resolve() and not selected.exists()
            assert confirmations[0][0] == "使用独立录制子目录"
        elif location_kind == "existing":
            assert confirmations[0][0] == "追加新录制段"
        else:
            assert not confirmations and not AnnotationProjectStore(selected).path.exists()
        dialog.findChild(QPushButton, "gameplayRecordingStart").click()
        job = dialog._gtw12_recording_state["job"]
        assert job is not None
        for color in ((11, 71, 131), (27, 87, 147), (53, 113, 173)):
            QTest.qWait(5)  # CaptureManifest's monotonic clock has millisecond resolution.
            f.grab.color = color
            runtime.scene_state_provider()
            dialog._a04_live_canvas_timer.timeout.emit()
            _wait(qapp, lambda: job.snapshot()["written_frames"] == job.snapshot()["accepted_frames"])
        assert job.snapshot()["written_frames"] == 3
        dialog.findChild(QPushButton, "gameplayRecordingSave").click()
        _wait(qapp, lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "SAVED", job.snapshot()
        dialog._v490_poll_timer.timeout.emit()
        select = dialog.findChild(QComboBox, "gameplayViewMode")
        replay = dialog.findChild(ProjectReplayReviewWidget)
        assert select.currentData() == "REPLAY" and replay.session is not None
        assert replay._active_sequence_id == job.sequence_id
        assert replay.session.store.root == selected
        assert replay.timeline_slider.maximum() == 2
        first_pixels = _pixels(replay)
        replay.next_button.click()
        assert replay.timeline_slider.value() == 1 and _pixels(replay) != first_pixels
        replay.previous_button.click()
        assert replay.timeline_slider.value() == 0 and _pixels(replay) == first_pixels
        replay.timeline_slider.setValue(2)
        assert _pixels(replay) != first_pixels and replay.session.current_index == len(prior_frames) + 2
        assert "monotonic:" in replay.time_label.text()
        evidence = replay.session.current_view().frame.extras["authoritative_visual"]
        assert evidence["product_window_target_profile_id"] == f.authority.snapshot().active_profile_id
        assert evidence["product_window_target_lease_id"] == f.authority.current_lease().lease_id
        assert evidence["authority_epoch"] > 0 and evidence["publication_sequence"] > 0
        assert all(p.read_bytes() == content for p, content in before_project.items())
        assert all(p.read_bytes() == content for p, content in originals.items())
        saved_project = job.store.load()
        assert saved_project.frames[:len(prior_frames)] == prior_frames
        assert len(saved_project.frames) == len(prior_frames) + 3
        assert not (selected / LIVE_CAPTURE_SEQUENCE_STAGING_DIR).exists()
        select.setCurrentIndex(0)
        assert replay.session is None and replay.canvas._pixmap_item is None
        f.grab.color = (193, 83, 29)
        runtime.scene_state_provider()
        dialog._a04_live_canvas_timer.timeout.emit()
        assert canvas._image is not None and f.host.health().active_run_id == ""
        assert dialog._gtw12_recording_state["location"].kind == "EXISTING"
        assert dialog.findChild(QPushButton, "gameplayRecordingStart").isEnabled()
        dialog.findChild(QPushButton, "gameplayRecordingStart").click()
        again = dialog._gtw12_recording_state["job"]
        assert again is not job and again.store.root == selected
        QTest.qWait(5)
        runtime.scene_state_provider(); dialog._a04_live_canvas_timer.timeout.emit()
        _wait(qapp, lambda: again.snapshot()["written_frames"] == 1)
        dialog.findChild(QPushButton, "gameplayRecordingSave").click()
        _wait(qapp, lambda: again.snapshot()["done"])
        assert again.snapshot()["state"] == "SAVED", again.snapshot()
        dialog._v490_poll_timer.timeout.emit()
        assert replay._active_sequence_id == again.sequence_id and replay.timeline_slider.maximum() == 0
        assert again.store.load().frames[:len(saved_project.frames)] == saved_project.frames
        assert len(again.store.load().frames) == len(prior_frames) + 4
        assert all(p.read_bytes() == content for p, content in originals.items())
        assert f.windows.foreground_calls == 0
    finally:
        dialog.close(); qapp.processEvents()
        runtime.close("test done")
        if dialog._gtw12_recording_state["job"]: _cleanup(dialog._gtw12_recording_state["job"])


@pytest.fixture
def recording_source(resident_live):
    f = resident_live
    f.controller.bind_window_target_selected(hwnd=f.first.hwnd)
    client = AuthoritativeVisualLiveClient(f.controller)
    client.start()
    runtime = _runtime(f)
    runtime.scene_state_provider()
    target = f.controller.window_target_status()
    anchor = client.poll_latest(window_target=target)
    assert anchor.updated
    yield f, client, runtime, target, anchor
    client.stop()
    runtime.close("test done")


def _next(source):
    f, client, runtime, target, _ = source
    QTest.qWait(5)
    runtime.scene_state_provider()
    return client.poll_latest(window_target=target)


@pytest.mark.parametrize("fault", ["target", "epoch", "foreign_metadata", "stale", "regressed_sequence", "repeated_frame", "materialization"])
def test_wrong_or_stale_source_aborts_without_durable_frames(recording_source, qapp, tmp_path, fault):
    f, client, runtime, target, anchor = recording_source
    job = AuthoritativeVisualRecording(tmp_path / "recording", target=target, anchor=anchor)
    try:
        frame = _next(recording_source)
        assert job.offer(frame, target=target), job.snapshot()
        _wait(qapp, lambda: job.snapshot()["written_frames"] == 1)
        frame = _next(recording_source)
        projection = deepcopy(frame.projection)
        if fault == "target":
            target = deepcopy(target); target["runtime_lease"]["lease_id"] = "foreign"
        elif fault == "epoch":
            projection["authority_epoch"] += 1
            frame = replace(frame, authority_epoch=projection["authority_epoch"])
        elif fault == "foreign_metadata": projection["frame"]["metadata"]["product_window_target_profile_id"] = "foreign"
        elif fault == "stale": projection["frame"]["captured_at_monotonic"] = time.monotonic() - 10
        elif fault == "regressed_sequence":
            projection["publication_sequence"] = anchor.publication_sequence
            frame = replace(frame, publication_sequence=anchor.publication_sequence)
        elif fault == "repeated_frame":
            projection["frame"]["frame_id"] = anchor.frame_id
            frame = replace(frame, frame_id=anchor.frame_id)
        else: projection["frame"]["materialization_id"] = "foreign materialization"
        assert not job.offer(replace(frame, projection=projection), target=target)
        _wait(qapp, lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "ABORTED"
        assert not job.store.path.exists() and not job.store.root.exists()
        assert not (job.store.root / LIVE_CAPTURE_SEQUENCE_STAGING_DIR).exists()
    finally: _cleanup(job)


def test_duplicates_and_detached_bytes_keep_real_temporal_positions(recording_source, qapp, tmp_path):
    f, client, runtime, target, anchor = recording_source
    job = AuthoritativeVisualRecording(tmp_path / "sequence", target=target, anchor=anchor)
    try:
        frame = _next(recording_source)
        assert job.offer(frame, target=target)
        assert not job.offer(frame, target=target)
        assert not job.offer(client.poll_latest(window_target=target), target=target)
        original = bytes(frame.buffer[:frame.payload_byte_size])
        frame.buffer[:frame.payload_byte_size] = bytes(frame.payload_byte_size)
        _wait(qapp, lambda: job.snapshot()["written_frames"] == 1)
        second = _next(recording_source)  # identical native pixels, distinct acquisition
        assert bytes(second.buffer[:second.payload_byte_size]) == original
        assert job.offer(second, target=target)
        job.stop_and_save(target=target); job.stop_and_save(target=target)
        _wait(qapp, lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "SAVED"
        from automation_studio.replay_review_workbench import ReplayReviewSession
        session = ReplayReviewSession(job.store.root)
        assert session.frame_count == 2 and len(session.capture_sequences()) == 1
        first = session.current_image_bytes()
        session.seek_index(1)
        assert session.current_image_bytes() == first
    finally: _cleanup(job)


@pytest.mark.parametrize("fault", ["write_failure", "project_drift"])
def test_store_failure_or_same_revision_replacement_never_reports_saved(recording_source, qapp, tmp_path, monkeypatch, fault):
    f, client, runtime, target, anchor = recording_source
    store = AnnotationProjectStore(tmp_path / "sequence")
    if fault == "project_drift":
        store.create(project_id="original", display_name="Original", classes=[])
    job = AuthoritativeVisualRecording(store.root, target=target, anchor=anchor)
    try:
        assert job.offer(_next(recording_source), target=target)
        _wait(qapp, lambda: job.snapshot()["written_frames"] == 1)
        if fault == "write_failure":
            def fail(_): raise OSError("recorded disk failure")
            monkeypatch.setattr(job.store, "_atomic_write_unlocked", fail)
        else:
            other = AnnotationProjectStore(tmp_path / "foreign")
            other.create(project_id="foreign", display_name="Foreign", classes=[])
            job.store.path.write_bytes(other.path.read_bytes())
        job.stop_and_save(target=target)
        _wait(qapp, lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "FAILED" and job.snapshot()["saved"] is None
        if fault == "project_drift":
            assert job.store.path.read_bytes() == other.path.read_bytes()
            assert not job.store.load().frames
        else:
            assert not job.store.path.exists() and not job.store.frame_root.exists()
        assert not list(job.store.frame_root.glob("*.bmp"))
        assert not (job.store.root / LIVE_CAPTURE_SEQUENCE_STAGING_DIR).exists()
    finally: _cleanup(job)


def test_bounded_queue_does_not_wait_for_slow_disk(recording_source, qapp, tmp_path, monkeypatch):
    import automation_studio.authoritative_visual_recording as recording
    entered, release = threading.Event(), threading.Event()
    original = recording.stage_detached_sequence_frame
    def slow(*a, **k):
        entered.set()
        assert release.wait(5)
        return original(*a, **k)
    monkeypatch.setattr(recording, "stage_detached_sequence_frame", slow)
    f, client, runtime, target, anchor = recording_source
    job = AuthoritativeVisualRecording(tmp_path / "sequence", target=target, anchor=anchor, queue_frames=1)
    try:
        assert job.offer(_next(recording_source), target=target)
        assert entered.wait(2)
        assert job.offer(_next(recording_source), target=target)
        frame = _next(recording_source)
        start = time.monotonic()
        assert not job.offer(frame, target=target)
        assert time.monotonic() - start < 0.2
        assert job.snapshot()["queue_depth"] == 1 and job.snapshot()["dropped_frames"] == 1
        job.abort("window interrupted")
        release.set()
        _wait(qapp, lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "ABORTED" and not job.store.path.exists()
    finally:
        release.set(); _cleanup(job)


@pytest.mark.parametrize("budget", ["frames", "bytes", "duration"])
def test_recording_budget_requires_explicit_save(recording_source, qapp, tmp_path, budget):
    f, client, runtime, target, anchor = recording_source
    args = {"max_frames": 1} if budget == "frames" else ({"max_bytes": 1} if budget == "bytes" else {"max_duration_s": 0.01})
    job = AuthoritativeVisualRecording(tmp_path / "sequence", target=target, anchor=anchor, **args)
    try:
        if budget == "duration": QTest.qWait(30)
        job.offer(_next(recording_source), target=target)
        assert job.snapshot()["state"] == "LIMIT_REACHED"
        assert job.snapshot()["saved"] is None
        job.stop_and_save(target=target)
        _wait(qapp, lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == ("SAVED" if budget == "frames" else "ABORTED")
        if budget != "frames":
            assert not job.store.root.exists()
    finally: _cleanup(job)


@pytest.mark.parametrize("interruption", ["window", "project", "replay", "close"])
def test_gameplay_interruption_clears_unsaved_sequence(resident_live, qapp, tmp_path, monkeypatch, interruption):
    f = resident_live
    f.controller.bind_window_target_selected(hwnd=f.first.hwnd)
    destination = tmp_path / "explicit"
    destination.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(destination))
    dialog = open_gameplay_trial_workbench(None, f.controller)
    runtime = _runtime(f)
    job = None
    try:
        qapp.processEvents(); runtime.scene_state_provider(); dialog._a04_live_canvas_timer.timeout.emit()
        dialog.findChild(QPushButton, "gameplayRecordingLocation").click()
        dialog.findChild(QPushButton, "gameplayRecordingStart").click()
        job = dialog._gtw12_recording_state["job"]
        runtime.scene_state_provider(); dialog._a04_live_canvas_timer.timeout.emit()
        _wait(qapp, lambda: job.snapshot()["written_frames"] == 1)
        if interruption == "window": f.controller.bind_window_target_selected(hwnd=f.second.hwnd)
        elif interruption == "project": f.controller.koyori_project_manifest_path = tmp_path / "another" / "koyori.project.json"
        elif interruption == "replay": dialog.findChild(QComboBox, "gameplayViewMode").setCurrentIndex(1)
        else: dialog.close()
        if interruption in {"window", "project"}: dialog._a04_live_canvas_timer.timeout.emit()
        _wait(qapp, lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "ABORTED" and not job.store.path.exists()
        assert not list(destination.iterdir())
        assert not (destination / LIVE_CAPTURE_SEQUENCE_STAGING_DIR).exists()
        assert f.host.health().active_run_id == "" and f.windows.foreground_calls == 0
    finally:
        # A close already accepted by WA_DeleteOnClose destroys the Qt wrapper.
        # Keep the worker reference without dereferencing a deleted dialog.
        if isValid(dialog):
            dialog.close()
        qapp.processEvents(); runtime.close("test done")
        if job is not None:
            _cleanup(job)


def test_cancelled_location_picker_has_no_write_or_recording(resident_live, qapp, monkeypatch):
    f = resident_live
    f.controller.bind_window_target_selected(hwnd=f.first.hwnd)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_a, **_k: "")
    dialog = open_gameplay_trial_workbench(None, f.controller)
    runtime = _runtime(f)
    try:
        qapp.processEvents(); runtime.scene_state_provider(); dialog._a04_live_canvas_timer.timeout.emit()
        dialog.findChild(QPushButton, "gameplayRecordingLocation").click()
        assert not dialog.findChild(QPushButton, "gameplayRecordingStart").isEnabled()
        assert dialog._gtw12_recording_state["job"] is None
        assert dialog._gtw12_recording_state["dataset"] is None
        assert f.host.health().active_run_id == ""
    finally:
        dialog.close(); qapp.processEvents(); runtime.close("test done")


def test_private_non_dataset_directory_is_not_overwritten(recording_source, qapp, tmp_path):
    _, _, _, target, anchor = recording_source
    destination = tmp_path / "private"
    destination.mkdir()
    private = destination / "notes.txt"
    private.write_bytes(b"user file")
    job = AuthoritativeVisualRecording(destination, target=target, anchor=anchor)
    try:
        _wait(qapp, lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "FAILED"
        assert private.read_bytes() == b"user file"
        assert list(destination.iterdir()) == [private]
    finally: _cleanup(job)


@pytest.mark.parametrize("kind", ["empty", "existing", "ordinary", "invalid_manifest", "file"])
def test_location_inspection_uses_existing_store_without_creating_assets(tmp_path, kind):
    root = tmp_path / "chosen"
    root.mkdir()
    if kind == "existing":
        AnnotationProjectStore(root).create(project_id="saved", display_name="Saved", classes=[])
    elif kind == "ordinary":
        (root / "document.txt").write_bytes(b"ordinary\x00\xff")
    elif kind == "invalid_manifest":
        AnnotationProjectStore(root).path.write_bytes(b"not a valid manifest")
    elif kind == "file":
        root.rmdir(); root.write_bytes(b"user file")
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} if root.is_dir() else {root: root.read_bytes()}
    if kind in {"invalid_manifest", "file"}:
        with pytest.raises(TrainingDatasetProjectError if kind == "invalid_manifest" else AuthoritativeVisualRecordingError):
            inspect_recording_location(root)
    else:
        location = inspect_recording_location(root)
        assert location.kind == {"empty": "NEW", "existing": "EXISTING", "ordinary": "NONEMPTY"}[kind]
        if kind == "existing":
            assert location.project_hash == AnnotationProjectStore(root).load().project_hash
        else:
            child = recording_subdirectory(root)
            assert child.parent == root and not child.exists()
            assert inspect_recording_location(child).kind == "NEW" and not child.exists()
    assert all(p.read_bytes() == content for p, content in before.items())
    if kind in {"empty", "ordinary"}:
        assert set(root.iterdir()) == set(before)


@pytest.mark.parametrize("kind", ["existing", "ordinary"])
def test_declining_destination_confirmation_never_starts_or_creates_dataset(
    resident_live, qapp, tmp_path, monkeypatch, kind,
):
    f = resident_live
    f.controller.bind_window_target_selected(hwnd=f.first.hwnd)
    root = tmp_path / "chosen"
    root.mkdir()
    if kind == "existing":
        AnnotationProjectStore(root).create(project_id="saved", display_name="Saved", classes=[])
    else:
        (root / "user.txt").write_bytes(b"original data")
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(root))
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.No)
    dialog = open_gameplay_trial_workbench(None, f.controller)
    runtime = _runtime(f)
    try:
        qapp.processEvents(); runtime.scene_state_provider(); dialog._a04_live_canvas_timer.timeout.emit()
        dialog.findChild(QPushButton, "gameplayRecordingLocation").click()
        assert not dialog.findChild(QPushButton, "gameplayRecordingStart").isEnabled()
        assert dialog._gtw12_recording_state["dataset"] is None and dialog._gtw12_recording_state["job"] is None
        assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before
        assert f.windows.foreground_calls == 0 and f.host.health().active_run_id == ""
    finally:
        dialog.close(); qapp.processEvents(); runtime.close("test done")


@pytest.mark.parametrize("collision", ["ordinary_file", "foreign_dataset"])
def test_destination_changed_during_recording_is_never_overwritten(recording_source, qapp, tmp_path, collision):
    _, _, _, target, anchor = recording_source
    root = tmp_path / "new"
    job = AuthoritativeVisualRecording(root, target=target, anchor=anchor)
    try:
        assert job.offer(_next(recording_source), target=target)
        _wait(qapp, lambda: job.snapshot()["written_frames"] == 1)
        assert not root.exists()
        root.mkdir()
        if collision == "ordinary_file":
            (root / "user.txt").write_bytes(b"foreign ordinary file")
        else:
            AnnotationProjectStore(root).create(project_id="foreign", display_name="Foreign", classes=[])
        before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
        job.stop_and_save(target=target)
        _wait(qapp, lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "FAILED" and job.snapshot()["saved"] is None
        assert all(p.read_bytes() == content for p, content in before.items())
        assert not list(job.store.frame_root.glob("*"))
        if collision == "ordinary_file":
            assert not job.store.path.exists()
    finally: _cleanup(job)


def test_selection_revalidated_before_recording(recording_source, qapp, tmp_path):
    _, _, _, target, anchor = recording_source
    store = AnnotationProjectStore(tmp_path / "chosen")
    store.create(project_id="original", display_name="Original", classes=[])
    location = inspect_recording_location(store.root)
    foreign = AnnotationProjectStore(tmp_path / "foreign")
    foreign.create(project_id="foreign", display_name="Foreign", classes=[])
    store.path.write_bytes(foreign.path.read_bytes())
    job = AuthoritativeVisualRecording(store.root, target=target, anchor=anchor, location=location)
    try:
        _wait(qapp, lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "FAILED" and "RECORDING_DATASET_CHANGED" in job.snapshot()["reason"]
        assert store.path.read_bytes() == foreign.path.read_bytes()
        assert job.snapshot()["saved"] is None and not list(store.frame_root.iterdir())
    finally: _cleanup(job)


@pytest.mark.parametrize("stage", ["encoding", "import_fsync"])
def test_disk_failure_cleans_scratch_and_never_publishes_empty_dataset(
    recording_source, qapp, tmp_path, monkeypatch, stage,
):
    import automation_studio.authoritative_visual_recording as recording
    import automation_studio.training_dataset_project as dataset
    original = recording.stage_detached_sequence_frame
    scratch = []
    def stage_frame(*args, **kwargs):
        scratch.append(kwargs["stage_root"])
        spec = original(*args, **kwargs)
        if stage == "encoding":
            raise OSError("disk full during frame staging")
        return spec
    monkeypatch.setattr(recording, "stage_detached_sequence_frame", stage_frame)
    _, _, _, target, anchor = recording_source
    job = AuthoritativeVisualRecording(tmp_path / "new", target=target, anchor=anchor)
    try:
        assert job.offer(_next(recording_source), target=target)
        if stage == "import_fsync":
            _wait(qapp, lambda: job.snapshot()["written_frames"] == 1)
            def fail(_fd): raise OSError("disk full during import fsync")
            monkeypatch.setattr(dataset.os, "fsync", fail)
            job.stop_and_save(target=target)
        _wait(qapp, lambda: job.snapshot()["done"])
        assert job.snapshot()["state"] == "FAILED" and job.snapshot()["saved"] is None
        assert scratch and all(not p.exists() for p in scratch)
        assert not job.store.path.exists() and not job.store.frame_root.exists()
        assert inspect_recording_location(job.store.root).kind == "NEW"
    finally: _cleanup(job)


def test_new_dataset_first_publication_contains_frames_then_append_is_atomic(recording_source, qapp, tmp_path, monkeypatch):
    from automation_studio.replay_review_workbench import ReplayReviewSession
    original = AnnotationProjectStore._atomic_write_unlocked
    published = []
    def publish(store, project):
        assert project.frames  # recording must never publish an empty Dataset
        published.append(project)
        return original(store, project)
    monkeypatch.setattr(AnnotationProjectStore, "_atomic_write_unlocked", publish)
    _, _, _, target, anchor = recording_source
    root = tmp_path / "chosen"
    location = inspect_recording_location(root)
    abandoned = AuthoritativeVisualRecording(root, target=target, anchor=anchor, location=location)
    try:
        assert abandoned.offer(_next(recording_source), target=target)
        _wait(qapp, lambda: abandoned.snapshot()["written_frames"] == 1)
        abandoned.abort("user cancelled")
        _wait(qapp, lambda: abandoned.snapshot()["done"])
        assert abandoned.snapshot()["state"] == "ABORTED" and not published and not root.exists()
    finally: _cleanup(abandoned)
    frame_ids = []
    for attempt in range(2):
        job = AuthoritativeVisualRecording(root, target=target, anchor=_next(recording_source), location=location)
        try:
            assert job.offer(_next(recording_source), target=target)
            _wait(qapp, lambda: job.snapshot()["written_frames"] == 1)
            job.stop_and_save(target=target)
            _wait(qapp, lambda: job.snapshot()["done"])
            assert job.snapshot()["state"] == "SAVED", job.snapshot()
            location = job.snapshot()["location"]
            assert location.kind == "EXISTING" and location.project_hash == job.store.load().project_hash
            frame_ids.extend(job.snapshot()["saved"].frame_ids)
            assert len(published) == attempt + 1 and len(job.store.load().frames) == attempt + 1
        finally: _cleanup(job)
    session = ReplayReviewSession(root)
    assert session.frame_count == 2 and len(session.capture_sequences()) == 2
    assert [frame.frame_id for frame in session.project.frames] == frame_ids


def test_explicit_saved_selection_survives_inactive_view_and_is_retired_on_project_switch(qapp, tmp_path):
    f = _recorded_project(tmp_path / "existing")
    manifest = [None]
    panel = ProjectReplayReviewWidget(lambda: manifest[0])
    from automation_studio.replay_review_workbench import ReplayReviewSession
    first = ReplayReviewSession(f["store"].root).capture_sequences()[0]
    try:
        panel.open_saved_sequence(f["store"].root, first.sequence_id)
        assert panel.session is None
        panel.set_active(True)
        assert panel._active_sequence_id == first.sequence_id
        assert panel.timeline_slider.maximum() == 2
        manifest[0] = tmp_path / "new" / "koyori.project.json"
        panel.refresh_source()
        assert panel.session is None and panel.canvas._pixmap_item is None
        assert panel._standalone_dataset is None
    finally: panel.close()


def test_recording_consumer_has_no_capture_or_execution_ports():
    import ast
    import automation_studio.authoritative_visual_recording as recording
    tree = ast.parse(Path(recording.__file__).read_text(encoding="utf-8"))
    forbidden = {"capture_frame", "capture_once", "observe_once", "configure_observation",
        "materialize_capture_backend_product", "run_canonical_product", "Runner",
        "LiveCaptureLabelSession", "send_input", "dispatch_input", "subscribe"}
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    names.update(node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute))
    assert not forbidden.intersection(names)
    assert "import_detached_frame_sequence" in names
    assert "stage_detached_sequence_frame" in names
