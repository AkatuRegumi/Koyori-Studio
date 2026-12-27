"""Use recorded pixels through canonical capture and dry-run actuation."""
from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import Counter
from contextlib import ExitStack, closing
from dataclasses import asdict, replace
from hashlib import sha256
from io import BytesIO
from itertools import islice
import json
from math import inf, nextafter
from pathlib import Path
from random import Random
import re
from threading import Event
from time import monotonic

from PIL import Image

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_READONLY_LIVE_PERCEPTION, CanonicalApplicationRunRequest, CanonicalApplicationRunService,
)
from automation_studio.capture_source_registry import CaptureSourceRegistry
from automation_studio.io_transport_resources import CaptureProviderRegistry
from automation_studio.minimap_grid_navigation import MINIMAP_ROUTE_OP
from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.headless_screen_capture import ScreenHeadlessCaptureResult
from automation_studio.services.input_service import InputService
from automation_studio.services.window_service import RectInfo, WindowInfo


_REPLAY_ACTION_POOL_SEED = 0


class ReplayFramesExhausted(RuntimeError):
    pass


class _ReplayCancellation(Event):
    """Run-local stop conditions must not cancel the caller's comparison."""

    def __init__(self, requested):
        super().__init__()
        self.requested = requested

    def is_set(self):
        return super().is_set() or (self.requested is not None and self.requested.is_set())


class _ReplayClock:
    def __init__(self, stride: int):
        self.nanoseconds = 1_000_000_000_000
        self.frame_interval = stride / 30

    def monotonic(self) -> float:
        return self.nanoseconds / 1_000_000_000

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            self.nanoseconds += max(1, round(seconds * 1_000_000_000))


def _open_frames(stack, source, start, stop, stride):
    from automation_studio.gameplay_video import VideoDecoder, VideoFrames, video_assets, video_dependency
    from automation_studio.training_dataset_project import AnnotationProjectStore

    def image(path):
        with Image.open(path) as data:
            return data.convert("RGB")

    if source.is_dir() and (source / "annotation_project.json").is_file():
        store = AnnotationProjectStore(source, read_only=True)
        project = store.load(verify_frame_files=False)
        assets = video_assets(project)
        image_count = len(project.frames)
        count = image_count + sum(asset["frame_count"] for asset in assets)
        selected = range(*slice(start, stop, stride).indices(count))

        def tagged(pixels, frame_id, index, *, persisted):
            pixels.info["recorded_dataset_frame"] = {
                "frame_id": frame_id, "source_index": index, "revision": project.revision,
                "project_hash": project.project_hash, "persisted": persisted,
            }
            return pixels

        def dataset_frames():
            for index in selected[:bisect_left(selected, image_count)]:
                frame_id = project.frames[index].frame_id
                pixels = image(BytesIO(store.read_frame_bytes(frame_id, expected_project_hash=project.project_hash)))
                yield tagged(pixels, frame_id, index, persisted=True)
            offset = image_count
            for asset in assets:
                end = offset + asset["frame_count"]
                indexes = selected[bisect_left(selected, offset):bisect_left(selected, end)]
                if indexes:
                    frames = VideoFrames(asset)
                    with closing(VideoDecoder(store.root, asset)) as decoder:
                        for index in indexes:
                            row = decoder.decode_rgb(index - offset)
                            pixels = Image.frombytes("RGB", (row.width, row.height), row.rgb)
                            yield tagged(pixels, frames[index - offset].frame_id, index, persisted=False)
                offset = end

        return stack.enter_context(closing(dataset_frames()))
    if source.is_dir():
        paths = sorted((file for file in source.iterdir() if file.suffix.lower() in {".png", ".jpg", ".jpeg"}),
                       key=lambda file: (tuple(int(token) if i % 2 else token.casefold()
                                               for i, token in enumerate(re.split(r"(\d+)", file.name))), file.name))

        def directory_frames():
            for path in paths[start:stop:stride]:
                pixels = image(path)
                pixels.info["recorded_file_name"] = path.name
                yield pixels

        return directory_frames()
    if source.is_file() and source.suffix.lower() == ".mp4":
        recording = stack.enter_context(source.open("rb"))
        container = stack.enter_context(video_dependency().open(recording, format="mov"))

        def video_frames():
            for frame in islice(container.decode(video=0), start, stop, stride):
                pixels = frame.to_image()
                if frame.pts is not None:
                    pixels.info["recorded_video_pts"] = frame.pts
                yield pixels

        return video_frames()
    raise ValueError("REPLAY_SOURCE_UNSUPPORTED: expected PNG/JPG directory, AnnotationProject or MP4")


class ReplayCaptureProvider:
    """One forward-only frame cursor shared by the run's capture consumers."""

    def __init__(self, frames, *, origin=(0, 0), exhaust="stop", cancellation=None, clock=None):
        if exhaust not in {"stop", "hold_last"}:
            raise ValueError("REPLAY_EXHAUST_POLICY_INVALID")
        self._frames = iter(frames)
        self._pending = next(self._frames, None)
        if self._pending is None:
            raise ValueError("REPLAY_NO_FRAMES")
        self.region = (*origin, *self._pending.size)
        self.exhaust = exhaust
        self.cancellation = cancellation
        self.exhausted = False
        self.delivered = 0
        self.source_frames = 0
        self._last = None
        self._captured_at = 0.0
        self.clock = clock

    def scope_geometry(self, monitor_index):
        region = list(self.region)
        return {"scope": "DISPLAY" if monitor_index else "DESKTOP", "monitor_index": monitor_index,
                "region": region, "topology_generation": "replay:" + ",".join(map(str, region)),
                "displays": [{"region": region, "device": "replay-recording", "handle": monitor_index or 1, "dpi": [96, 96]}]}

    def capture_frame(self, *, frame_id=1, region=None, coordinate_space="screen", provider_id="replay_frames",
                      window=None, monitor_index=0, **_options):
        image, self._pending = self._pending, None
        if image is None:
            image = next(self._frames, None)
        if image is None:
            self.exhausted = True
            if self.exhaust == "stop":
                if self.cancellation is not None:
                    self.cancellation.set()
                raise ReplayFramesExhausted("REPLAY_FRAMES_EXHAUSTED")
            image = self._last
        else:
            self.source_frames += 1
            if image.mode != "RGB":
                image = image.convert("RGB")
            self._last = image
        if image.size != self.region[2:]:
            raise ValueError("REPLAY_FRAME_SIZE_CHANGED")
        dataset_frame = image.info.get("recorded_dataset_frame")
        if not isinstance(dataset_frame, dict):
            dataset_frame = None
        file_name = image.info.get("recorded_file_name")
        video_pts = image.info.get("recorded_video_pts")
        left, top, width, height = self.region
        if coordinate_space == "window_client":
            if window is not None:
                x, y, w, h = window.client_rect.to_xywh()
                image = self._crop(image, (x - left, y - top, w, h))
                width, height = image.size
            left = top = 0
        if region is not None:
            x, y, w, h = region
            image = self._crop(image, (x - left, y - top, w, h))
            left, top, width, height = x, y, w, h
        self.delivered += 1
        if self.clock is None:
            self._captured_at = max(monotonic(), nextafter(self._captured_at, inf))
        else:
            self.clock.sleep(self.clock.frame_interval)
            self._captured_at = self.clock.monotonic()
        return FrameSnapshot(width=width, height=height, pixel_format="RGB", data=image.tobytes(),
            bytes_per_line=width * 3, frame_id=frame_id, source="recorded_pixels", provider_id=provider_id,
            coordinate_space=coordinate_space, region=(left, top, width, height), captured_at_monotonic=self._captured_at,
            metadata={"backend_generation": 1, "device_generation": 1, "source_generation": 1,
                      "recorded_frame_index": self.source_frames - 1,
                       **({"recorded_dataset_frame": json.dumps(dataset_frame)} if dataset_frame else {}),
                       **({"recorded_file_name": file_name} if file_name else {}),
                      **({"recorded_video_pts": video_pts} if video_pts is not None else {}),
                      **({"execution_scope_geometry": self.scope_geometry(monitor_index)} if coordinate_space == "screen" else {})})

    @staticmethod
    def _crop(image, rect):
        x, y, width, height = rect
        if min(x, y) < 0 or min(width, height) <= 0 or x + width > image.width or y + height > image.height:
            raise ValueError("REPLAY_ROI_OUTSIDE_RECORDING")
        return image.crop((x, y, x + width, y + height))


class _CapturePort:
    def __init__(self, source, provider_id, *, window=None, screen_envelope=False, monitor_index=0):
        self.source, self.provider_id = source, provider_id
        self.window, self.screen_envelope = window, screen_envelope
        self.monitor_index = monitor_index
        self.closed = False

    def is_available(self):
        return not self.closed

    def scope_geometry(self, monitor_index):
        return self.source.scope_geometry(monitor_index)

    def capture_frame(self, **kwargs):
        if self.closed:
            raise RuntimeError("REPLAY_PORT_CLOSED")
        kwargs.setdefault("monitor_index", self.monitor_index)
        kwargs.setdefault("coordinate_space", "window_client" if self.window else "screen")
        frame = self.source.capture_frame(provider_id=self.provider_id, window=self.window, **kwargs)
        return ScreenHeadlessCaptureResult(ok=True, captured=True, frame=frame) if self.screen_envelope else frame

    def close(self, _reason=""):
        self.closed = True

    def summary(self):
        return {"provider_id": self.provider_id, "recorded_pixels": True, "closed": self.closed}


class ReplayWindowService:
    """Recording geometry with run-local identities and leases. No window API calls."""

    def __init__(self, project, region, windows=()):
        rect = RectInfo(region[0], region[1], region[0] + region[2], region[1] + region[3])
        self._windows = tuple(windows)
        if not self._windows:
            bindings = {binding.binding_id: binding for binding in CaptureSourceRegistry.from_project(project).window_bindings.values()}
            self._windows = tuple(WindowInfo(i, binding.title_value, rect, rect, binding.window_class,
                    process_id=i, process_executable=binding.process_executable)
                for i, binding in enumerate(bindings.values(), 1)) or (WindowInfo(1, "Recorded window", rect, rect, "Replay", process_id=1),)
        self._leases = {}

    def list_windows(self, *, include_noise=False):
        return list(self._windows)

    def window_info(self, hwnd):
        return next((window for window in self._windows if window.hwnd == hwnd), None)

    def is_window_minimized(self, _hwnd):
        return False

    def foreground_window(self):
        return self._windows[0]

    def lease(self, role):
        if role not in self._leases:
            window = self._windows[0]
            self._leases[role] = ResolvedRuntimeWindowLease(f"replay:{role}", f"replay:{role}", "replay", 1, 1, 1,
                window.hwnd, window.process_id, window.title, window.class_name, window.process_executable,
                asdict(window.client_rect), asdict(window.rect), window.dpi)
        return self._leases[role]

    def validate(self, lease):
        if not any(lease is current for current in self._leases.values()):
            raise ValueError("REPLAY_LEASE_INVALID")
        return self.window_info(lease.resolved_hwnd)


class _ReplayInputService(InputService):
    def __init__(self):
        super().__init__()
        self.actions = []

    def execute(self, request):
        if request.real_input_enabled or request.backend != "dry_run":
            raise RuntimeError("REPLAY_PHYSICAL_INPUT_FORBIDDEN")
        result = super().execute(request)
        parameters = {name: request.metadata[name] for name in (
            "keys", "text", "to_xy", "to_coordinate_space", "click_count", "clicks", "hold_ms", "duration_ms", "interval_ms",
        ) if name in request.metadata}
        self.actions.append({"node_id": request.metadata.get("node_id", ""), "action": request.action,
            "key": result.key, "button": result.button, "position": result.resolved_xy, "hwnd": request.hwnd,
            "duration": request.duration, "parameters": parameters,
            "coordinate_space": result.coordinate_space, "ok": result.ok, "dry_run": result.dry_run})
        return result


def _recognition(result):
    summary = {key: result[key] for key in ("ok", "matched", "confidence", "score", "box", "boxes", "text", "reason",
                                           "measurement", "class_id", "label") if key in result}
    if result.get("instances"):
        summary["instances"] = [_recognition(item) for item in result["instances"]]
    return summary


def run_blueprint_replay(blueprint, frames, *, max_steps=None, start=0, stop=None, stride=1,
                         exhaust="stop", origin=(0, 0), windows=(), cancellation=None, run_timeout_ms=None):
    if start < 0 or (stop is not None and stop <= start) or stride < 1:
        raise ValueError("REPLAY_FRAME_RANGE_INVALID")
    project = load_blueprint_v2(blueprint)
    requested_cancellation = cancellation
    cancellation = _ReplayCancellation(requested_cancellation)
    events = []
    scene_observations = []
    scene_recorded_frames = []
    ports = []
    inputs = _ReplayInputService()
    continuous_limit_reached = False
    completed_steps = 0

    def collect_branch(event):
        nonlocal continuous_limit_reached, completed_steps
        if event["event"] in {"node_enter", "node_exit"}:
            events.append([event["event"], event["node_id"], event.get("outcome", "")])
        if continuous_limit and event["event"] == "node_exit":
            completed_steps += 1
            if completed_steps >= continuous_limit:
                continuous_limit_reached = True
                cancellation.set()

    def collect_scene(scene):
        scene_observations.append({observer_id: _recognition(record)
                                   for observer_id, record in scene["observations"].items()})
        scene_recorded_frames.append(recorded_frame(scene["perception"].get("frame_manifest")))

    def recorded_frame(manifest):
        metadata = (manifest or {}).get("metadata", {})
        index = metadata.get("recorded_frame_index")
        if index is None:
            return None
        file_name = metadata.get("recorded_file_name")
        video_pts = metadata.get("recorded_video_pts")
        # SceneState's FrameBus manifest serializes metadata values as strings.
        return {"source_index": start + int(index) * stride, **json.loads(metadata.get("recorded_dataset_frame", "{}")),
                 **({"file_name": file_name} if file_name else {}),
                 **({"video_pts": int(video_pts)} if video_pts is not None else {})}

    clock = _ReplayClock(stride)
    with ExitStack() as stack:
        source = ReplayCaptureProvider(_open_frames(stack, Path(frames), start, stop, stride), origin=origin,
                                       exhaust=exhaust, cancellation=cancellation, clock=clock)
        window_service = ReplayWindowService(project, source.region, windows)
        stack.callback(window_service._leases.clear)
        registry = CaptureProviderRegistry()
        registered = CaptureProviderRegistry.default()
        monitor = next((int(item.value.get("monitor_index", 0)) for item in project.resources
                        if item.resource_type == "capture_source" and item.value.get("source_kind") == "display"), 0)

        def port(**kwargs):
            instance = _CapturePort(source, kwargs["transport"].provider_id,
                window=window_service.window_info(kwargs["binding"].window_hwnd), monitor_index=monitor)
            ports.append(instance)
            stack.callback(instance.close)
            return instance

        for item in registered.available():
            registry.register(replace(registered.descriptor(item["provider_id"]), factory=port))
        screen = _CapturePort(source, "screen_mss_headless", screen_envelope=True, monitor_index=monitor)
        stack.callback(screen.close)
        host = CanonicalApplicationRunService(scene_state_projection_observer_factory=lambda _run_id: collect_scene)
        ticket = host.reserve(CanonicalApplicationRunRequest(blueprint, max_steps=max_steps, run_timeout_ms=run_timeout_ms,
            execution_mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION, cancellation_event=cancellation,
            strategy_memory_commit_authorized=False, source_surface="replay_l2"))
        continuous_limit = ticket.request.max_steps if project.settings.get("run_budget_mode") == "continuous" else None
        outcome = host.execute(ticket, execution_evidence_sink=collect_branch,
            services=RuntimeServiceBundle(capture_provider_registry=registry,
                capture_window_service=window_service, input_window_service=window_service, mss_capture_provider=screen,
                window_target_lease_provider=window_service.lease, window_target_lease_validator=window_service.validate,
                input_service=inputs, dry_run_input_requested=True, input_sleep_fn=clock.sleep,
                replay_monotonic_fn=clock.monotonic,
                action_pool_chooser=Random(_REPLAY_ACTION_POOL_SEED).choices))
    result = outcome.result
    visits = [item[1] for item in events if item[0] == "node_enter"]
    recognition = {node_id: _recognition(item) for node_id, item in result.recognition_results.items()} if result else {}
    event_bus = result.event_bus if result else {}
    detections = []
    for row in event_bus.get("events", ()):
        payload = row["payload"]
        manifest = payload.get("frame_manifest") or (payload.get("metadata") or {}).get("frame_manifest")
        detections.append({"node_id": row["source_node"], **_recognition(payload), "recorded_frame": recorded_frame(manifest)})
    handoffs = [{"hwnd": row["hwnd"], "generation": row["target_handoff_generation"]}
                for row in result.target_consumption_receipts if "target_handoff_generation" in row] if result else []
    minimap = {node: {key: data["minimap_result"][key] for key in (
                        "current_cell", "target_cell", "next_direction", "status", "layout_id", "route_stage",
                    ) if key in data["minimap_result"]}
               for node, data in result.data_outputs.items() if "minimap_result" in data} if result else {}
    minimap_trace = [dict(node_id=row.node_id, outcome=row.outcome, detail=row.detail)
                     for row in result.trace if row.op == MINIMAP_ROUTE_OP] if result else []
    terminal_error = outcome.receipt.error
    failure = outcome.receipt.failure_provenance
    cancelled = bool(requested_cancellation is not None and requested_cancellation.is_set())
    if cancelled:
        terminal_error = "REPLAY_CANCELLED"
    elif source.exhausted and exhaust == "stop":
        terminal_error = "REPLAY_FRAMES_EXHAUSTED"
    elif continuous_limit_reached:
        terminal_error = "REPLAY_CONTINUOUS_STEP_LIMIT"
    recognition_hits = event_bus.get("matched_event_total", event_bus.get("matched_event_count", 0))
    recognition_hits += sum(record.get("matched") is True for cycle in scene_observations for record in cycle.values())
    return {"qualification": "REPLAY_L2_DRY_RUN", "real_input": False, "second_runner": outcome.second_runner,
            "ok": bool(outcome.receipt.ok and not terminal_error), "error": terminal_error,
            "error_code": failure.get("error_code", ""),
            "cancelled": cancelled,
            "first_fault_node": (failure.get("cause_node_id") or failure.get("node_id")
                                 or (visits[-1] if terminal_error and visits else "")),
            "node_visits": visits, "coverage": dict(sorted(Counter(visits).items())), "branch_trace": events,
            "recognition": recognition, "recognition_hits": recognition_hits,
            "detection_history": detections, "detection_history_retention": event_bus.get("history_retention"),
            "scene_observations": scene_observations, "minimap": minimap, "minimap_trace": minimap_trace, "target_handoffs": handoffs,
            "scene_recorded_frames": scene_recorded_frames,
            "dry_run_actions": inputs.actions,
            "frames_consumed": source.source_frames, "frames_delivered": source.delivered,
            "recording_exhausted": source.exhausted, "capture_providers": [port.provider_id for port in ports],
            "cleanup_complete": bool(outcome.receipt.terminal_cleanup_receipt.get("cleanup_complete")),
             "terminal_input_release_confirmed": outcome.receipt.terminal_cleanup_receipt.get("terminal_input_release_confirmed"),
            "replay_ports_closed": all(instance.closed for instance in ports) and screen.closed,
            "window_leases_remaining": len(window_service._leases)}


def verify_blueprint_replay(blueprint, frames, *, cancellation=None, **options):
    report = run_blueprint_replay(blueprint, frames, cancellation=cancellation, **options)
    repeat = None if report["cancelled"] else run_blueprint_replay(
        blueprint, frames, cancellation=cancellation, **options)
    if repeat is not None and repeat["cancelled"]:
        report = repeat
        repeat = None
    equal = repeat is not None and report == repeat
    report["repeat_equal"] = equal
    report["repeat_digest"] = sha256(json.dumps(repeat, sort_keys=True, ensure_ascii=False).encode()).hexdigest() if repeat else ""
    return report


def write_replay_report(report, directory, *, filename="replay_report.json"):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / filename
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blueprint", type=Path)
    parser.add_argument("--frames", type=Path, required=True)
    parser.add_argument("--max-steps", type=int, help="Total replay step limit, including Continuous Run Blueprints")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--variants", type=Path, help="G3 variant JSON (requires --output)")
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--stop", type=int)
    parser.add_argument("--stride", type=int, default=1)
    parser.add_argument("--origin", type=int, nargs=2, default=(0, 0), metavar=("X", "Y"))
    parser.add_argument("--window", action="append", nargs=7, default=[],
                        metavar=("HWND", "TITLE", "EXE", "X", "Y", "WIDTH", "HEIGHT"))
    parser.add_argument("--exhaust", choices=("stop", "hold_last"), default="stop")
    args = parser.parse_args(argv)
    windows = []
    for hwnd, title, executable, *geometry in args.window:
        x, y, width, height = map(int, geometry)
        identity = int(hwnd, 0)
        rect = RectInfo(x, y, x + width, y + height)
        windows.append(WindowInfo(identity, title, rect, rect, "Replay", process_id=identity, process_executable=executable))
    options = dict(max_steps=args.max_steps, start=args.start, stop=args.stop, stride=args.stride,
                   origin=tuple(args.origin), windows=windows, exhaust=args.exhaust)
    try:
        if args.variants:
            if args.output is None:
                parser.error("--variants requires --output")
            from automation_studio.l2_replay_variant_comparison import compare_replay_variants

            report = compare_replay_variants(args.blueprint, args.frames, args.variants, output=args.output, **options)
            return 0 if any(row["ok"] and row["repeat_equal"] for row in report["variants"]) else 1
        report = verify_blueprint_replay(args.blueprint, args.frames, **options)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.output:
        write_replay_report(report, args.output)
    else:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["ok"] and report["repeat_equal"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
