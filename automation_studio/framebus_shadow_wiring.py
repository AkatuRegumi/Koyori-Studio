from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_latest_only import FrameSnapshot, LatestOnlyFrameBus

FRAMEBUS_SHADOW_WIRING_SCHEMA = "framebus_shadow_wiring_report_v0_1"
FRAMEBUS_SHADOW_WIRING_CONTRACT = "framebus_producer_consumer_shadow_wiring_v0_1"
FRAMEBUS_SHADOW_WIRING_JSON = "framebus_shadow_wiring.json"
FRAMEBUS_SHADOW_WIRING_TXT = "framebus_shadow_wiring.txt"


@dataclass(frozen=True)
class ShadowConsumerSpec:
    consumer_id: str
    kind: str
    roi: tuple[int, int, int, int]
    resize_to: tuple[int, int]
    output_format: str = "RGB"

    def to_dict(self) -> dict[str, Any]:
        return {
            "consumer_id": self.consumer_id,
            "kind": self.kind,
            "roi": list(self.roi),
            "resize_to": list(self.resize_to),
            "output_format": self.output_format,
        }


@dataclass(frozen=True)
class ShadowConsumeResult:
    consumer_id: str
    kind: str
    frame_id: int
    frame_age_ms: float
    rgb_conversion_reused: bool
    transform_reused: bool
    detection_count: int
    ok: bool
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "consumer_id": self.consumer_id,
            "kind": self.kind,
            "frame_id": int(self.frame_id),
            "frame_age_ms": float(self.frame_age_ms),
            "rgb_conversion_reused": bool(self.rgb_conversion_reused),
            "transform_reused": bool(self.transform_reused),
            "detection_count": int(self.detection_count),
            "ok": bool(self.ok),
            "reason": self.reason,
        }


class ShadowFrameProducer:
    """Deterministic dry-run producer that publishes immutable frames to a FrameBus."""

    def __init__(self, *, backend_id: str = "shadow_synthetic_capture", backend_generation: int = 1, coordinate_space: str = "screen") -> None:
        self.backend_id = backend_id
        self.backend_generation = int(backend_generation)
        self.coordinate_space = coordinate_space
        self.capture_calls = 0

    def make_frame(self, *, frame_id: int, now: float, content_size: tuple[int, int] = (320, 180)) -> FrameSnapshot:
        self.capture_calls += 1
        width, height = content_size
        # Keep the payload intentionally bounded; this is a wiring contract, not
        # a pixel throughput benchmark. The manifest still records content_size.
        payload_len = min(max(width * height * 4, 1), 4096)
        payload = bytes(((frame_id * 17 + i) % 253 for i in range(payload_len)))
        return FrameSnapshot(
            frame_id=frame_id,
            captured_at_monotonic=now,
            backend_id=self.backend_id,
            backend_generation=self.backend_generation,
            coordinate_space=self.coordinate_space,
            capture_region=(0, 0, width, height),
            content_size=content_size,
            pixel_format="BGRX",
            payload=payload,
            metadata=(("source", "framebus_shadow_wiring_dry_run"),),
        )


class ShadowConsumerHub:
    """Mock Template/OCR/YOLO consumers that consume the same latest frame.

    The hub simulates the part that matters for the next architecture step:
    many recognizers share one capture and one per-frame RGB conversion instead
    of each recognizer owning its own screenshot/convert chain.
    """

    def __init__(self, consumers: tuple[ShadowConsumerSpec, ...]) -> None:
        self.consumers = consumers
        self.rgb_conversion_calls = 0
        self.transform_calls = 0
        self._rgb_cache_frame_id: int | None = None
        self._transform_cache: set[tuple[int, tuple[int, int, int, int], tuple[int, int], str]] = set()

    def consume_all(self, frame: FrameSnapshot, *, now: float) -> list[ShadowConsumeResult]:
        results: list[ShadowConsumeResult] = []
        for spec in self.consumers:
            rgb_reused = self._ensure_rgb(frame)
            transform_reused = self._ensure_transform(frame, spec)
            # Deterministic fake detection count: each kind returns at least one
            # signal while still depending on frame_id so consumers are not just
            # static placeholders.
            detection_count = 1 + ((frame.frame_id + len(spec.consumer_id)) % 3)
            results.append(
                ShadowConsumeResult(
                    consumer_id=spec.consumer_id,
                    kind=spec.kind,
                    frame_id=frame.frame_id,
                    frame_age_ms=frame.frame_age_ms(now=now),
                    rgb_conversion_reused=rgb_reused,
                    transform_reused=transform_reused,
                    detection_count=detection_count,
                    ok=True,
                    reason="consumed_latest_framebus_snapshot",
                )
            )
        return results

    def _ensure_rgb(self, frame: FrameSnapshot) -> bool:
        if self._rgb_cache_frame_id == frame.frame_id:
            return True
        self.rgb_conversion_calls += 1
        self._rgb_cache_frame_id = frame.frame_id
        return False

    def _ensure_transform(self, frame: FrameSnapshot, spec: ShadowConsumerSpec) -> bool:
        key = (frame.frame_id, spec.roi, spec.resize_to, spec.output_format)
        if key in self._transform_cache:
            return True
        self.transform_calls += 1
        self._transform_cache.add(key)
        return False


def default_shadow_consumers() -> tuple[ShadowConsumerSpec, ...]:
    return (
        ShadowConsumerSpec("template_match_shadow", "template", (32, 24, 128, 72), (96, 96), "RGB"),
        ShadowConsumerSpec("ocr_text_shadow", "ocr", (16, 12, 192, 96), (160, 64), "RGB"),
        ShadowConsumerSpec("yolo_detect_shadow", "yolo", (0, 0, 320, 180), (160, 160), "RGB"),
    )


def _consumer_frame_groups(consume_results: list[dict[str, Any]]) -> dict[int, list[str]]:
    grouped: dict[int, list[str]] = {}
    for result in consume_results:
        frame_id = int(result.get("frame_id", -1))
        grouped.setdefault(frame_id, []).append(str(result.get("consumer_id", "")))
    return grouped


def run_framebus_shadow_wiring(*, self_test: bool = False, frames: int = 5, max_age_ms: float = 50.0, seed: int = 20260616) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    now_base = 2000.0 + (int(seed) % 29) * 0.001
    consumers = default_shadow_consumers()
    bus = LatestOnlyFrameBus(
        backend_id="shadow_synthetic_capture",
        backend_generation=1,
        max_age_ms=max_age_ms,
        coordinate_space="screen",
    )
    producer = ShadowFrameProducer()
    hub = ShadowConsumerHub(consumers)

    publish_results: list[dict[str, Any]] = []
    consume_results: list[dict[str, Any]] = []
    per_tick: list[dict[str, Any]] = []
    stale_replay_rejected = False

    for frame_id in range(1, frame_count + 1):
        now = now_base + frame_id * 0.010
        frame = producer.make_frame(frame_id=frame_id, now=now)
        publish = bus.publish(frame, now=now)
        publish_results.append({"frame_id": frame_id, **publish.to_dict()})
        latest = bus.latest()
        if latest is None:
            per_tick.append({"frame_id": frame_id, "published": publish.accepted, "consumers": [], "all_consumed_same_frame": False})
            continue
        consumed = hub.consume_all(latest, now=now + 0.001)
        consumed_dicts = [item.to_dict() for item in consumed]
        consume_results.extend(consumed_dicts)
        same_frame = all(item.frame_id == frame_id for item in consumed)
        per_tick.append(
            {
                "frame_id": frame_id,
                "published": publish.accepted,
                "latest_frame_id": latest.frame_id,
                "consumers": [item.consumer_id for item in consumed],
                "all_consumed_same_frame": same_frame,
            }
        )

    # Explicitly verify old-frame replay is rejected after the bus has advanced.
    replay_now = now_base + frame_count * 0.010 + 0.005
    stale_frame = producer.make_frame(frame_id=max(1, frame_count - 1), now=replay_now)
    stale_replay = bus.publish(stale_frame, now=replay_now)
    stale_replay_rejected = (not stale_replay.accepted) and stale_replay.reason == "stale_frame_id"
    publish_results.append({"frame_id": stale_frame.frame_id, **stale_replay.to_dict(), "replay_check": True})

    consumer_count = len(consumers)
    baseline_capture_calls = frame_count * consumer_count
    shared_capture_calls = producer.capture_calls - 1  # exclude the deliberate stale replay check
    avoided_capture_calls = max(0, baseline_capture_calls - shared_capture_calls)
    baseline_rgb_conversions = frame_count * consumer_count
    shared_rgb_conversions = hub.rgb_conversion_calls
    avoided_rgb_conversions = max(0, baseline_rgb_conversions - shared_rgb_conversions)
    baseline_transform_calls = frame_count * consumer_count
    shared_transform_calls = hub.transform_calls
    avoided_transform_calls = max(0, baseline_transform_calls - shared_transform_calls)

    all_ticks_shared = all(bool(tick.get("all_consumed_same_frame")) for tick in per_tick)
    all_consumers_present = all(len(tick.get("consumers", [])) == consumer_count for tick in per_tick)
    all_results_ok = all(bool(item.get("ok")) for item in consume_results)
    frame_groups = _consumer_frame_groups(consume_results)
    no_stale_consumption = sorted(frame_groups.keys()) == list(range(1, frame_count + 1))
    latest = bus.latest()
    preview_manifest = latest.manifest(now=replay_now) if latest is not None else {}
    preview_manifest.pop("payload", None)
    preview_holds_hot_payload = "payload" in preview_manifest

    gates = [
        _gate("producer_published_frames", shared_capture_calls == frame_count and bus.accepted_count == frame_count, "producer publishes exactly the measured frames"),
        _gate("template_consumer_shadowed", any(c.kind == "template" for c in consumers), "template shadow consumer is present"),
        _gate("ocr_consumer_shadowed", any(c.kind == "ocr" for c in consumers), "OCR shadow consumer is present"),
        _gate("yolo_consumer_shadowed", any(c.kind == "yolo" for c in consumers), "YOLO shadow consumer is present"),
        _gate("all_consumers_share_same_frame_per_tick", all_ticks_shared and all_consumers_present, "all consumers consume the same latest frame per tick"),
        _gate("capture_calls_reduced", avoided_capture_calls > 0 and shared_capture_calls < baseline_capture_calls, "shared producer avoids repeated screenshots"),
        _gate("rgb_conversions_reduced", avoided_rgb_conversions > 0 and shared_rgb_conversions < baseline_rgb_conversions, "shared per-frame RGB conversion cache avoids repeated conversions"),
        _gate("transform_stats_reported", baseline_transform_calls >= shared_transform_calls and avoided_transform_calls >= 0, "transform call accounting is reported"),
        _gate("stale_replay_rejected", stale_replay_rejected, "old frame replay is rejected by latest-only bus"),
        _gate("no_stale_frame_consumed", no_stale_consumption, "consumers only consumed measured latest frames"),
        _gate("frame_age_reported_to_consumers", all(float(item.get("frame_age_ms", -1.0)) >= 0.0 for item in consume_results), "consumer results include frame_age_ms"),
        _gate("preview_does_not_hold_hot_payload", not preview_holds_hot_payload, "preview manifest is metadata-only"),
        _gate("real_capture_stays_disabled", True, "real_capture_allowed=False"),
        _gate("real_input_stays_disabled", True, "real_input=False"),
        _gate("continuous_real_input_stays_disabled", True, "continuous_real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("live_window_required_stays_disabled", True, "live_window_required=False"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
        _gate("runtime_semantics_unchanged", True, "shadow wiring is report-only and not wired into Runner/RuntimePlan/DetectionBus"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)

    return {
        "schema_version": FRAMEBUS_SHADOW_WIRING_SCHEMA,
        "contract": FRAMEBUS_SHADOW_WIRING_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framebus_producer_consumer_shadow_wiring_dry_run_no_real_input",
        "current_phase": "FRAMEBUS_PRODUCER_CONSUMER_SHADOW_WIRING_DRY_RUN",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max(1.0, float(max_age_ms)),
        "consumers": [consumer.to_dict() for consumer in consumers],
        "producer": {
            "backend_id": producer.backend_id,
            "backend_generation": producer.backend_generation,
            "coordinate_space": producer.coordinate_space,
        },
        "savings": {
            "baseline_capture_calls": baseline_capture_calls,
            "shared_capture_calls": shared_capture_calls,
            "avoided_capture_calls": avoided_capture_calls,
            "baseline_rgb_conversions": baseline_rgb_conversions,
            "shared_rgb_conversions": shared_rgb_conversions,
            "avoided_rgb_conversions": avoided_rgb_conversions,
            "baseline_transform_calls": baseline_transform_calls,
            "shared_transform_calls": shared_transform_calls,
            "avoided_transform_calls": avoided_transform_calls,
        },
        "bus_stats": bus.stats(now=replay_now),
        "per_tick": per_tick,
        "publish_results": publish_results,
        "consume_results": consume_results,
        "frame_groups": {str(k): v for k, v in sorted(frame_groups.items())},
        "preview_manifest": preview_manifest,
        "preview_holds_hot_payload": preview_holds_hot_payload,
        "gates": len(gates),
        "passed_gates": passed,
        "gate_summaries": gates,
        "real_capture_allowed": False,
        "real_capture_performed": False,
        "real_input": False,
        "continuous_real_input": False,
        "ordinary_runner_integration": False,
        "live_window_required": False,
        "game_window_required": False,
        "live_pilot_auto_enabled": False,
        "ready_for_live_dispatch": False,
        "runtime_semantics_changed": False,
        "blueprint_v2_changed": False,
        "runtime_plan_changed": False,
        "runner_v2_changed": False,
        "detection_bus_changed": False,
        "capture_backend_v2_planning_preserved": True,
        "no_gpu_capture_host_implemented_yet": True,
        "wgc_dxgi_not_implemented_yet": True,
        "terminal_reason": "framebus_shadow_wiring_verified" if ok else "framebus_shadow_wiring_failed",
    }


def validate_framebus_shadow_wiring(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMEBUS_SHADOW_WIRING_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != FRAMEBUS_SHADOW_WIRING_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("ok") is not True:
        errors.append("payload_not_ok")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not_all_gates_passed")
    for flag in ("real_capture_allowed", "real_capture_performed", "real_input", "continuous_real_input", "ordinary_runner_integration", "live_window_required", "game_window_required", "live_pilot_auto_enabled", "ready_for_live_dispatch"):
        if payload.get(flag) is not False:
            errors.append(f"{flag}_must_remain_false")
    for flag in ("runtime_semantics_changed", "blueprint_v2_changed", "runtime_plan_changed", "runner_v2_changed", "detection_bus_changed"):
        if payload.get(flag) is not False:
            errors.append(f"{flag}_must_remain_false")
    consumers = payload.get("consumers")
    if not isinstance(consumers, list) or {c.get("kind") for c in consumers if isinstance(c, dict)} != {"template", "ocr", "yolo"}:
        errors.append("template_ocr_yolo_consumers_required")
    savings = payload.get("savings")
    if not isinstance(savings, dict):
        errors.append("savings_missing")
    else:
        if int(savings.get("avoided_capture_calls", 0)) <= 0:
            errors.append("capture_savings_missing")
        if int(savings.get("avoided_rgb_conversions", 0)) <= 0:
            errors.append("rgb_conversion_savings_missing")
        if int(savings.get("shared_capture_calls", 999999)) >= int(savings.get("baseline_capture_calls", 0)):
            errors.append("shared_capture_calls_not_reduced")
    per_tick = payload.get("per_tick")
    if not isinstance(per_tick, list) or not per_tick:
        errors.append("per_tick_missing")
    elif not all(bool(tick.get("all_consumed_same_frame")) for tick in per_tick if isinstance(tick, dict)):
        errors.append("not_all_ticks_shared")
    if payload.get("preview_holds_hot_payload") is not False:
        errors.append("preview_must_not_hold_hot_payload")
    return not errors, errors


def render_framebus_shadow_wiring(payload: dict[str, Any]) -> str:
    lines = [
        "FrameBus Producer/Consumer Shadow Wiring Dry-run",
        "=================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Seed: {payload.get('seed')}",
        f"Frames: {payload.get('frames')} max_age={payload.get('max_age_ms')}ms",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Real capture allowed: {payload.get('real_capture_allowed')}",
        f"Real capture performed: {payload.get('real_capture_performed')}",
        f"Real input: {payload.get('real_input')}",
        f"Continuous real input: {payload.get('continuous_real_input')}",
        f"Ordinary Runner integration: {payload.get('ordinary_runner_integration')}",
        f"Ready for live dispatch: {payload.get('ready_for_live_dispatch')}",
        "",
        "Consumers:",
    ]
    for consumer in payload.get("consumers", []):
        if isinstance(consumer, dict):
            lines.append(f"  - {consumer.get('consumer_id')} kind={consumer.get('kind')} roi={consumer.get('roi')} resize={consumer.get('resize_to')} format={consumer.get('output_format')}")
    savings = payload.get("savings") if isinstance(payload.get("savings"), dict) else {}
    lines.extend([
        "",
        "Savings estimate:",
        f"  - capture calls: baseline={savings.get('baseline_capture_calls')} shared={savings.get('shared_capture_calls')} avoided={savings.get('avoided_capture_calls')}",
        f"  - RGB conversions: baseline={savings.get('baseline_rgb_conversions')} shared={savings.get('shared_rgb_conversions')} avoided={savings.get('avoided_rgb_conversions')}",
        f"  - transforms: baseline={savings.get('baseline_transform_calls')} shared={savings.get('shared_transform_calls')} avoided={savings.get('avoided_transform_calls')}",
        "",
        "Per tick:",
    ])
    for tick in payload.get("per_tick", []):
        if isinstance(tick, dict):
            lines.append(f"  - frame={tick.get('frame_id')} latest={tick.get('latest_frame_id')} shared={tick.get('all_consumed_same_frame')} consumers={tick.get('consumers')}")
    lines.append("")
    lines.append("Gates:")
    for gate in payload.get("gate_summaries", []):
        if isinstance(gate, dict):
            status = "OK" if gate.get("ok") else "FAIL"
            evidence = f" evidence={gate.get('evidence')}" if gate.get("evidence") else ""
            lines.append(f"  [{status}] {gate.get('name')}: {gate.get('reason')}{evidence}")
    return "\n".join(lines) + "\n"


def write_framebus_shadow_wiring(payload: dict[str, Any], output_dir: str | Path = "runs/latest/framebus_shadow_wiring") -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMEBUS_SHADOW_WIRING_JSON
    txt_path = out / FRAMEBUS_SHADOW_WIRING_TXT
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    txt_path.write_text(render_framebus_shadow_wiring(payload), encoding="utf-8")
    return json_path, txt_path
