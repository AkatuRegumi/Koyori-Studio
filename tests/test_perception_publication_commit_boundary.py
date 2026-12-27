"""Real perception/Bus/Resolver chain; isolated SDK/model boundaries, no GPU."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from test_game_observation_g02 import saved_recognition, _author, _runtime, _scene
from automation_studio.vision_model_deployment_admission_product import submit_vision_model_admissions


@pytest.mark.parametrize("failure", ["model", "blueprint", "window", "device", "none"])
def test_final_guard_hides_failed_cycle_from_downstream_consumers(saved_recognition, tmp_path, monkeypatch, failure):
    _, model, source, _ = saved_recognition
    derived = Path(_author(source)["blueprint_path"])
    submit_vision_model_admissions(derived, human_confirmed=True)
    runtime, coordinator, windows, authority = _runtime(derived, tmp_path, monkeypatch, [[30], [46]])
    reader_started, reader_done = Event(), Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            first = _scene(runtime)
            owner = runtime.scene_source
            bus = owner.detection_bus
            initial = bus.snapshot()
            revision = owner.temporal_scene_tracker.snapshot()["revision"]
            validator = owner.observation_commit_validator
            calls, downstream, cycle_ids = [], [], []

            def read():
                reader_started.set()
                snapshot = bus.snapshot()
                query = bus.query(run_id=owner.run_id, active_only=False, unclaimed_only=False)
                claims = [bus.claim(eid, consumer_id="independent_reader", run_id=owner.run_id, scope="perception") for eid in cycle_ids]
                reader_done.set()
                return snapshot, query, claims

            def final_guard():
                calls.append(1)
                if len(calls) == 2:  # after resolution/build, immediately before commit
                    cycle_ids.extend(x["event_id"] for x in bus.snapshot()["events"]
                        if x["frame_id"] != str(first["frame_id"]))
                    downstream.append(pool.submit(read))
                    assert reader_started.wait(1)
                    assert not reader_done.wait(.03), "failed-cycle evidence leaked before final validation"
                    if failure == "model":
                        artifact = runtime.model_runtime.model.artifact_path
                        artifact.write_bytes(artifact.read_bytes() + b"\n")
                    if failure == "blueprint": derived.write_bytes(derived.read_bytes() + b"\n")
                    if failure == "window":
                        from test_product_window_target_binding_wb4 import _window
                        target = _window(913, title="another isolated app", class_name="Other", executable=r"C:\Synthetic\Other.exe")
                        windows.windows.append(target)
                        authority.bind_selected_window(target, profile_id="other", display_name="Other")
                    if failure == "device":
                        owner.capture_session.reset_device_generation("isolated-final-guard")
                        raise RuntimeError("CAPTURE_SOURCE_GENERATION_MISMATCH")
                validator()

            owner.observation_commit_validator = final_guard
            if failure == "none":
                second = _scene(runtime)
                assert second["frame_id"] != first["frame_id"]
            else:
                with pytest.raises(Exception): _scene(runtime)
                assert owner.temporal_scene_tracker.snapshot()["revision"] == revision
                assert owner.last_scene_state["frame_id"] == first["frame_id"]
                assert owner.last_cycle["published"] == []
            assert len(downstream) == 1
            visible, query, claims = downstream[0].result(timeout=2)
            assert cycle_ids
            if failure == "none":
                assert visible["total_published_event_count"] > initial["total_published_event_count"]
            else:
                assert visible["total_published_event_count"] == initial["total_published_event_count"]
                assert {x["event_id"] for x in visible["events"]} == {x["event_id"] for x in initial["events"]}
                assert all(x["frame_id"] == str(first["frame_id"]) for x in query["candidates"])
                assert all(not claim["ok"] and claim["reason"] == "event_not_found" for claim in claims)
        finally:
            runtime.close()
            coordinator.data_plane.close()
