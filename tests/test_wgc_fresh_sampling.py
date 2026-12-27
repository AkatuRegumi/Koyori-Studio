"""Fresh demand samples use SDK producer time; no OS capture or input."""
import time
import threading
from types import SimpleNamespace

import pytest

from automation_studio.explicit_wgc_readonly_product_bridge_v4242 import _FakeWgcFrame, _FakeWindowService
from automation_studio.wgc_window_capture import ExplicitWgcCaptureProfile, WgcWindowCaptureProvider


@pytest.mark.parametrize("family,rgb", [("static-text", bytes([240, 240, 240]) * 48),
                                       ("static-number", bytes([30, 40, 50]) * 48)])
def test_static_demand_reopens_native_sample_without_changing_source_identity(family, rgb):
    captures = []

    class Control:
        stopped = False
        waited = False

        def stop(self):
            self.stopped = True

        def is_finished(self):
            return self.stopped

        def wait(self):
            assert self.stopped
            self.waited = True

    class Capture:
        def __init__(self, **kwargs):
            self.handlers, self.control = {}, Control()
            captures.append(self)

        def event(self, fn):
            self.handlers[fn.__name__] = fn
            return fn

        def start_free_threaded(self):
            stale = _FakeWgcFrame(rgb, 8, 6)
            stale.timespan -= 10_000_000
            self.handlers["on_frame_arrived"](stale, self.control)
            frame = _FakeWgcFrame(rgb, 8, 6)
            self.handlers["on_frame_arrived"](frame, self.control)
            return self.control

    provider = WgcWindowCaptureProvider(window_title=family,
        profile=ExplicitWgcCaptureProfile(enabled=True, allow_real_capture=True, require_fresh_frame=True),
        window_service=_FakeWindowService(family, width=8, height=6),
        windows_capture_module=SimpleNamespace(WindowsCapture=Capture))
    try:
        first_request_qpc = time.perf_counter()
        first = provider.capture_frame(frame_id=1)
        second_request_qpc = time.perf_counter()
        second = provider.capture_frame(frame_id=2)
        assert len(captures) == 2
        assert captures[0].control.stopped and captures[0].control.waited
        assert first.data == second.data == rgb
        assert first.metadata["window_generation"] == second.metadata["window_generation"] == 1
        assert provider.summary()["backend_generation"] == 1
        assert provider.summary()["converted_count"] == 2  # Stale SDK frames were not copied.
        assert second.metadata["system_relative_time_100ns"] >= first.metadata["system_relative_time_100ns"] > 0
        assert first.metadata["system_relative_time_100ns"] / 10_000_000 > first_request_qpc
        assert second.metadata["system_relative_time_100ns"] / 10_000_000 > second_request_qpc
        assert second.captured_at_monotonic <= time.monotonic()
        assert second.metadata["captured_at_monotonic"] == second.captured_at_monotonic
        # A retired sample's delayed close/frame cannot close the new source.
        captures[0].handlers["on_closed"]()
        captures[0].handlers["on_frame_arrived"](_FakeWgcFrame(rgb, 8, 6), captures[0].control)
        assert not provider.summary()["closed"]
    finally:
        provider.close()
    assert captures[-1].control.stopped and captures[-1].control.waited
    assert provider.summary()["quiescent"]


def _sampling_provider(*, on_sample=None):
    captures = []

    class Control:
        stopped = False
        fail_wait = False
        on_stop = None

        def stop(self):
            self.stopped = True
            if self.on_stop:
                self.on_stop()

        def is_finished(self):
            return self.stopped

        def wait(self):
            assert self.stopped
            if self.fail_wait:
                raise RuntimeError("current sample wait failed")

    class Capture:
        def __init__(self, **kwargs):
            self.handlers, self.control = {}, Control()
            captures.append(self)

        def event(self, fn):
            self.handlers[fn.__name__] = fn
            return fn

        def start_free_threaded(self):
            frame = _FakeWgcFrame(bytes([40, 50, 60]) * 48, 8, 6)
            if on_sample:
                on_sample(frame)
            self.handlers["on_frame_arrived"](frame, self.control)
            return self.control

    provider = WgcWindowCaptureProvider(window_title="sampling lifecycle",
        profile=ExplicitWgcCaptureProfile(enabled=True, allow_real_capture=True, require_fresh_frame=True),
        window_service=_FakeWindowService("sampling lifecycle", width=8, height=6),
        windows_capture_module=SimpleNamespace(WindowsCapture=Capture))
    return provider, captures


def test_clock_pair_delay_cannot_move_capture_time_forward(monkeypatch):
    from automation_studio import wgc_window_capture as wgc

    clock = SimpleNamespace(offset=0.0, inject=False, sample_monotonic=0.0)

    def qpc():
        value = time.perf_counter() + clock.offset
        if clock.inject:
            # Model scheduling delay between the two clock reads, not new pixels.
            clock.offset += 0.1
            clock.inject = False
        return value

    def sample(_frame):
        clock.sample_monotonic = time.monotonic()
        clock.inject = True

    monkeypatch.setattr(wgc, "time", SimpleNamespace(
        monotonic=lambda: time.monotonic() + clock.offset,
        perf_counter=qpc, perf_counter_ns=time.perf_counter_ns,
        get_clock_info=time.get_clock_info, sleep=time.sleep,
    ))
    provider, _ = _sampling_provider(on_sample=sample)
    try:
        frame = provider.capture_frame(frame_id=1)
        assert frame.captured_at_monotonic <= clock.sample_monotonic
    finally:
        provider.close()


def test_final_close_during_sample_teardown_cannot_reopen_provider():
    provider, captures = _sampling_provider()
    entered, release = threading.Event(), threading.Event()
    result = {}

    def resample():
        try:
            result["frame"] = provider.capture_frame(frame_id=2)
        except RuntimeError as exc:
            result["error"] = str(exc)

    thread = threading.Thread(target=resample)
    try:
        provider.capture_frame(frame_id=1)

        def block_recycle():
            if threading.current_thread() is thread:
                entered.set()
                assert release.wait(2)

        captures[0].control.on_stop = block_recycle
        thread.start()
        assert entered.wait(2)
        provider.close()
        release.set()
        thread.join(2)
        assert not thread.is_alive()
        assert "error" in result and "frame" not in result
        assert len(captures) == 1
        assert provider.summary()["closed"]
    finally:
        release.set()
        if thread.is_alive():
            thread.join(2)
        provider.close()


def test_each_sample_requires_its_own_successful_wait_barrier():
    provider, captures = _sampling_provider()
    try:
        provider.capture_frame(frame_id=1)
        provider.capture_frame(frame_id=2)
        captures[1].control.fail_wait = True
        provider.close()
        summary = provider.summary()
        assert not summary["quiescent"]
        assert not summary["control_wait_completed"]
        assert "current sample wait failed" in summary["close_error"]
    finally:
        for capture in captures:
            capture.control.fail_wait = False
        provider.close()


def test_sdk_clock_within_existing_clock_resolution_preserves_original_time():
    # Real SDK callbacks were observed ~1ms behind SystemRelativeTime. The
    # existing conservative clock mapping must remain non-future; no clamp or
    # re-stamping of the original SDK sample is permitted.
    observed = {}

    def sample(frame):
        frame.timespan = int((time.perf_counter() + .001) * 10_000_000)
        observed['sdk_time'] = frame.timespan

    provider, _ = _sampling_provider(on_sample=sample)
    try:
        frame = provider.capture_frame(frame_id=1)
        assert frame.metadata['system_relative_time_100ns'] == observed['sdk_time']
        assert 0 < frame.captured_at_monotonic <= time.monotonic()
    finally:
        provider.close()
