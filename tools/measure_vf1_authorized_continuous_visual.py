"""Authorized consumer of the Resident shared plane, never a capture producer.

Run with Koyori from this checkout, LOW_FREQUENCY Live and a resolved target.
Two explicitly selected windows are measured for 60 seconds each by default.
Only identities, timestamps and resource counters are written; no pixels/input.
"""
from __future__ import annotations

import argparse
from collections import Counter
import ctypes
from ctypes import wintypes
from datetime import datetime
import json
import os
from pathlib import Path
import statistics
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from automation_studio.authoritative_visual_live_client import AuthoritativeVisualLiveClient, window_target_visual_identity
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController


class ProcessCounters:
    """Read-only OS process accounting, not a sampler or health authority."""
    def __init__(self, pid):
        self.handle = None
        if os.name == "nt":
            self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            self.kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            self.kernel.OpenProcess.restype = wintypes.HANDLE
            self.kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
            self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            self.handle = self.kernel.OpenProcess(0x1000, False, pid)

    def read(self):
        if not self.handle:
            return {"available": False}
        values = [wintypes.FILETIME() for _ in range(4)]
        if not self.kernel.GetProcessTimes(self.handle, *(ctypes.byref(v) for v in values)):
            return {"available": False, "win_error": ctypes.get_last_error()}
        seconds = sum(((v.dwHighDateTime << 32) + v.dwLowDateTime) / 1e7 for v in values[2:])
        return {"available": True, "cpu_seconds": seconds, "read_at_monotonic": time.monotonic()}

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


def summarize_frames(frames, elapsed):
    times = [f["captured_at_monotonic"] for f in frames]
    intervals = [(b-a)*1000 for a, b in zip(times, times[1:])]
    sequences = [f["publication_sequence"] for f in frames]
    return {
        "unique_received_frames": len(frames), "elapsed_seconds": elapsed,
        "received_fps": len(frames)/elapsed if elapsed > 0 else None,
        "timestamp_fps": (len(times)-1)/(times[-1]-times[0]) if len(times)>1 and times[-1]>times[0] else None,
        "timestamps_strictly_increasing": all(a < b for a, b in zip(times, times[1:])),
        "interval_min_ms": min(intervals) if intervals else None,
        "interval_median_ms": statistics.median(intervals) if intervals else None,
        "interval_max_ms": max(intervals) if intervals else None,
        "publication_gaps_at_consumer": sum(max(0, b-a-1) for a, b in zip(sequences, sequences[1:])),
    }


def continuous_frame_exclusion_reason(descriptor, started):
    """The typed owner field and its serialized metadata must agree exactly."""
    if (descriptor.get("continuous_visual") is not True
            or dict(descriptor.get("metadata", {})).get("continuous_visual") is not True):
        return "NOT_OWNER_CONFIRMED_CONTINUOUS_VISUAL"
    if descriptor["captured_at_monotonic"] <= started:
        return "CAPTURE_PRECEDES_MEASUREMENT"
    return ""


def visual_publication_stats(controller):
    """Read existing projection/plane counters, without retaining pixel refs."""
    snapshot = controller.authoritative_visual_snapshot()
    plane = dict(snapshot.get("data_plane", {}))
    latest = dict(dict(snapshot.get("latest_projection", {})).get("frame", {}))
    return {"authority_epoch": snapshot.get("authority_epoch"),
        "publication_sequence": snapshot.get("publication_sequence"),
        "projection": dict(snapshot.get("projection_stats", {})),
        "shared_plane": {key: plane.get(key) for key in ("publish_count", "rejected_count",
            "no_subscriber_skip_count", "publication_sequence", "subscriber_count", "plane_generation")},
        "latest_frame": {key: latest.get(key) for key in ("frame_id", "captured_at_monotonic", "continuous_visual")},
        "latest_payload_ref_present": bool(latest.get("payload_ref"))}


def measure(controller, target, *, seconds, fps):
    identity = window_target_visual_identity(target)
    if identity[0] != "BOUND_RESOLVED":
        raise RuntimeError("Bind an authorized window in Home before measurement")
    environment = controller.environment_snapshot()
    if environment.get("effective_mode") != "LOW_FREQUENCY":
        raise RuntimeError("Open the existing authorized Live observation first (LOW_FREQUENCY required)")
    demand_before = controller.authoritative_visual_demand_snapshot()
    if "continuous_visual" not in demand_before:
        raise RuntimeError(
            f'VF1_CONTINUOUS_VISUAL_UNAVAILABLE: Resident PID {target.get("resident_pid")} '
            f'has no VF1 capability. Start Koyori from {ROOT}, click Home "Restart Resident / 重启 Resident", '
            'then bind the window and open Live again (closing only the UI is insufficient).')
    capture_before = demand_before["continuous_visual"]
    if capture_before.get("active"):
        raise RuntimeError("Another continuous visual scope is active; stop it before measurement")
    client = AuthoritativeVisualLiveClient(controller, consumer_id="vf1-measure-"+uuid.uuid4().hex)
    process = ProcessCounters(int(target["resident_pid"]))
    frames, samples, seen, reasons, exclusions = [], [], set(), Counter(), Counter()
    result = {"target": target, "environment_before": environment, "input_sent": False,
        "pixels_saved": False, "new_capture_session_created": False, "requested_fps": fps,
        "requested_seconds": seconds, "frames": frames, "samples": samples}
    cpu_before = process.read()
    started = time.monotonic()
    error = ""
    try:
        result["visual_before"] = visual_publication_stats(controller)
        client.start()
        result["subscription"] = controller.authoritative_visual_subscribe(
            consumer_id=client.consumer_id, continuous_fps=fps, duration_s=min(120, seconds+5))
        started = time.monotonic()
        next_sample = next_target_check = started
        last_epoch = 0
        while time.monotonic()-started < seconds:
            now = time.monotonic()
            if now >= next_target_check:
                current = controller.window_target_status()
                if window_target_visual_identity(current) != identity:
                    raise RuntimeError("WindowTarget/lease/Resident changed: scope terminated")
                next_target_check = now+.25
            frame = client.poll_latest(window_target=target)
            reasons[frame.reason] += 1
            if frame.updated:
                if last_epoch and frame.authority_epoch != last_epoch:
                    raise RuntimeError("Visual authority changed: scope terminated")
                last_epoch = frame.authority_epoch
                descriptor = dict(frame.projection["frame"])
                exclusion = continuous_frame_exclusion_reason(descriptor, started)
                if exclusion:
                    exclusions[exclusion] += 1
                else:
                    key = (frame.authority_epoch, frame.frame_id, descriptor["captured_at_monotonic"])
                    if key in seen:
                        raise RuntimeError("Duplicate capture identity cannot count towards FPS")
                    seen.add(key)
                    frames.append({"received_at_monotonic": time.monotonic(), "captured_at_monotonic": descriptor["captured_at_monotonic"],
                        "authority_epoch": frame.authority_epoch, "publication_sequence": frame.publication_sequence,
                        "frame_id": frame.frame_id, "width": frame.width, "height": frame.height,
                        "payload_byte_size": frame.payload_byte_size,
                        "backend_id": descriptor["backend_id"], "source_generation": descriptor["source_generation"],
                        "device_generation": descriptor["device_generation"], "window_generation": descriptor["window_generation"],
                        "materialization_id": descriptor["materialization_id"], "metadata": descriptor.get("metadata", {})})
            if now >= next_sample:
                demand = controller.authoritative_visual_demand_snapshot()
                continuous = demand["continuous_visual"]
                try:
                    health_facts = dict(controller.body_proprioception()
                        .get("capabilities", {}).get("device_health", {}).get("facts", {}))
                except Exception as exc:
                    # This read is diagnostic. Capture admission remains solely
                    # with the Resident's existing continuous health guard.
                    health_facts = {"available": False, "reason": f"{type(exc).__name__}:{exc}"}
                samples.append({"read_at_monotonic": time.monotonic(), "capture": continuous,
                    "visual": visual_publication_stats(controller),
                    "observation_count": demand["environment"].get("observation_count"),
                    "process": process.read(), "device_health": health_facts})
                if not continuous.get("active"):
                    raise RuntimeError(str(continuous.get("reason", "Continuous scope unavailable")))
                live = summarize_frames(frames, time.monotonic()-started)
                print(f'{time.monotonic()-started:5.1f}s | unique={len(frames)} | timestamp FPS={live["timestamp_fps"]} | '
                    f'AI cycles={samples[-1]["observation_count"]} | dropped={continuous["shared_dropped"]} | '
                    f'poll reasons={dict(reasons)} | read but ineligible={dict(exclusions)} | '
                    f'publication={continuous.get("shared_latest", {}).get("descriptor_reason")}', flush=True)
                next_sample = now+1
            time.sleep(.003)
        result["capture_before_release"] = controller.authoritative_visual_demand_snapshot()["continuous_visual"]
        if not frames:
            raise RuntimeError(f"NO_ELIGIBLE_CONTINUOUS_FRAMES: poll_reasons={dict(reasons)}; exclusions={dict(exclusions)}")
    except (Exception, KeyboardInterrupt) as exc:
        error = f"{type(exc).__name__}:{exc}"
    finally:
        elapsed = time.monotonic()-started
        cpu_after = process.read()
        if client.started and "capture_before_release" not in result:
            try:
                result["capture_before_release"] = controller.authoritative_visual_demand_snapshot().get("continuous_visual", {})
            except Exception as exc:
                error += f"; capture_summary:{type(exc).__name__}:{exc}"
        if client.started:
            try:
                result["visual_before_release"] = visual_publication_stats(controller)
            except Exception as exc:
                error += f"; visual_summary:{type(exc).__name__}:{exc}"
        try:
            result["release"] = client.stop()
        except Exception as exc:
            error += f"; cleanup:{type(exc).__name__}:{exc}"
        try:
            result["after_release"] = controller.authoritative_visual_demand_snapshot()
        except Exception as exc:
            error += f"; after_release:{type(exc).__name__}:{exc}"
        finally:
            process.close()
    try:
        after = controller.environment_snapshot()
    except Exception as exc:
        after = None
        error += f"; environment_after:{type(exc).__name__}:{exc}"
    result.update(summarize_frames(frames, elapsed), error=error,
        completed_duration=not error and elapsed >= seconds)
    result["poll_reason_counts"] = dict(reasons)
    result["read_but_ineligible_counts"] = dict(exclusions)
    result["successfully_read_frames"] = len(frames)+sum(exclusions.values())
    result["read_but_ineligible_frames"] = sum(exclusions.values())
    result["environment_after"] = after
    before_count = environment.get("observation_count")
    after_count = after.get("observation_count") if after is not None else None
    result["scene_state_cycles"] = after_count-before_count if before_count is not None and after_count is not None else None
    result["scene_state_cycles_per_second"] = (result["scene_state_cycles"]/elapsed
        if elapsed > 0 and result["scene_state_cycles"] is not None else None)
    result["resident_cpu_percent_one_core"] = ((cpu_after["cpu_seconds"]-cpu_before["cpu_seconds"])*100/elapsed
        if elapsed > 0 and cpu_before.get("available") and cpu_after.get("available") else None)
    capture = result.get("capture_before_release", {})
    result["producer_capture_timestamp_fps"] = capture.get("capture_timestamp_fps")
    result["producer_fps_scope"] = capture.get("counters_scope")
    delta_keys = ("unique_frames", "payload_bytes", "capture_total_ms", "shared_publish_total_ms",
                  "idle_count", "cadence_overruns", "framebus_published", "framebus_rejected",
                  "shared_published", "shared_dropped")
    capture = {key: capture[key]-capture_before[key] if key in capture and key in capture_before else None
        for key in delta_keys}
    result["capture_delta"] = capture
    visual_before, visual_after = result.get("visual_before", {}), result.get("visual_before_release", {})
    visual_deltas = {}
    for layer, keys in (("projection", ("publish_count", "rejected_publish_count")),
                        ("shared_plane", ("publish_count", "rejected_count", "no_subscriber_skip_count"))):
        old, new = visual_before.get(layer, {}), visual_after.get(layer, {})
        visual_deltas[layer] = {key: new[key]-old[key] if old.get(key) is not None and new.get(key) is not None else None
            for key in keys}
    result["publication_layers"] = {"scope": "measurement_counter_deltas_before_release",
        "producer": {key: capture.get(key) for key in ("unique_frames", "framebus_published", "framebus_rejected",
            "shared_published", "shared_dropped")}, **visual_deltas,
        "consumer": {"polls": sum(reasons.values()), "successfully_read": result["successfully_read_frames"],
            "eligible_unique": len(frames), "ineligible": sum(exclusions.values())}}
    count = capture.get("unique_frames", 0)
    result["capture_average_ms"] = capture["capture_total_ms"]/count if count and capture["capture_total_ms"] is not None else None
    result["shared_publish_average_ms"] = capture["shared_publish_total_ms"]/count if count and capture["shared_publish_total_ms"] is not None else None
    result["raw_payload_mib_per_second"] = (capture["payload_bytes"]/elapsed/(1024*1024)
        if elapsed > 0 and capture["payload_bytes"] is not None else None)
    result["raw_bandwidth_is_payload_not_measured_memory_bus_bandwidth"] = True
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--fps", type=float, default=30)
    parser.add_argument("--scenarios", type=int, choices=(1, 2), default=2)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 115 or not 1 <= args.fps <= 30:
        parser.error("seconds must be 1..115 and fps 1..30")
    output = ROOT/"runs"/"vf1_continuous_visual"/(datetime.now().strftime("%Y%m%d_%H%M%S")+"_"+uuid.uuid4().hex[:8]+".json")
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {"schema": "vf1_authorized_capture_measurement_v1", "source_directory": str(ROOT),
        "windows_live_acceptance_automatic": False, "scenarios": []}
    controller = KoyoriDesktopShellController(project_root=ROOT)
    previous = None
    for i in range(args.scenarios):
        if i:
            input("In Home explicitly bind a DIFFERENT window and open Live. Press Enter when ready: ")
        target = {}
        try:
            target = controller.window_target_status()
            if i and previous == dict(target.get("runtime_lease", {})).get("runtime_hwnd"):
                raise RuntimeError("Second scenario requires a different explicitly bound window")
            previous = dict(target.get("runtime_lease", {})).get("runtime_hwnd")
            print(f'Scenario {i+1}: authorized target {target.get("active_profile_id")}, {args.seconds}s', flush=True)
            result = measure(controller, target, seconds=args.seconds, fps=args.fps)
        except (Exception, KeyboardInterrupt) as exc:
            result = {"target": target, "error": f"{type(exc).__name__}:{exc}", "completed_duration": False}
        report["scenarios"].append(result)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({k: result.get(k) for k in ("error", "unique_received_frames", "timestamp_fps", "producer_capture_timestamp_fps", "interval_median_ms",
            "publication_gaps_at_consumer", "scene_state_cycles_per_second", "resident_cpu_percent_one_core",
            "capture_average_ms", "shared_publish_average_ms", "raw_payload_mib_per_second", "poll_reason_counts",
            "read_but_ineligible_counts", "publication_layers")}, indent=2), flush=True)
        print(f"Raw evidence: {output}", flush=True)
        if result["error"]:
            return 1
    print("Measurement complete. FPS/resource results require review; this is not a VF1 graduation declaration.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
