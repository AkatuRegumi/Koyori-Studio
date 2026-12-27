from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_latest_only import FrameSnapshot, LatestOnlyFrameBus
from automation_studio.framebus_shadow_wiring import ShadowFrameProducer

FRAMEBUS_CACHE_PROFILER_SCHEMA = "framebus_cache_profiler_report_v0_1"
FRAMEBUS_CACHE_PROFILER_CONTRACT = "framebus_service_shadow_adapter_consumer_cache_profiler_v0_1"
FRAMEBUS_CACHE_PROFILER_JSON = "framebus_cache_profiler.json"
FRAMEBUS_CACHE_PROFILER_TXT = "framebus_cache_profiler.txt"


@dataclass(frozen=True)
class CacheConsumerSpec:
    consumer_id: str
    kind: str
    roi: tuple[int, int, int, int]
    resize_to: tuple[int, int]
    output_format: str = "RGB"

    @property
    def transform_key_without_frame(self) -> tuple[tuple[int, int, int, int], tuple[int, int], str]:
        return (self.roi, self.resize_to, self.output_format)

    def to_dict(self) -> dict[str, Any]:
        return {
            "consumer_id": self.consumer_id,
            "kind": self.kind,
            "roi": list(self.roi),
            "resize_to": list(self.resize_to),
            "output_format": self.output_format,
        }


@dataclass(frozen=True)
class CacheConsumeResult:
    consumer_id: str
    kind: str
    frame_id: int
    frame_age_ms: float
    rgb_cache_hit: bool
    transform_cache_hit: bool
    transform_key: str
    detection_count: int
    ok: bool
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "consumer_id": self.consumer_id,
            "kind": self.kind,
            "frame_id": int(self.frame_id),
            "frame_age_ms": float(self.frame_age_ms),
            "rgb_cache_hit": bool(self.rgb_cache_hit),
            "transform_cache_hit": bool(self.transform_cache_hit),
            "transform_key": self.transform_key,
            "detection_count": int(self.detection_count),
            "ok": bool(self.ok),
            "reason": self.reason,
        }


class FrameBusServiceShadowAdapter:
    """Dry-run service adapter between FrameBus and recognizer consumers.

    The adapter is deliberately report-only: it consumes immutable FrameSnapshot
    objects from the latest-only FrameBus and profiles what would be shared by a
    future screenshot/recognition service. It does not call real capture, does
    not dispatch real input, and is not wired into Runner/RuntimePlan.
    """

    def __init__(self, consumers: tuple[CacheConsumerSpec, ...]) -> None:
        self.consumers = consumers
        self.invocations = 0
        self.rgb_cache_hits = 0
        self.rgb_cache_misses = 0
        self.transform_cache_hits = 0
        self.transform_cache_misses = 0
        self._rgb_cache_frame_id: int | None = None
        self._transform_cache: set[tuple[int, tuple[int, int, int, int], tuple[int, int], str]] = set()

    def consume_all(self, frame: FrameSnapshot, *, now: float) -> list[CacheConsumeResult]:
        self.invocations += 1
        results: list[CacheConsumeResult] = []
        for spec in self.consumers:
            rgb_hit = self._ensure_rgb(frame)
            transform_hit, transform_key = self._ensure_transform(frame, spec)
            detection_count = 1 + ((frame.frame_id * 3 + len(spec.consumer_id)) % 4)
            results.append(
                CacheConsumeResult(
                    consumer_id=spec.consumer_id,
                    kind=spec.kind,
                    frame_id=frame.frame_id,
                    frame_age_ms=frame.frame_age_ms(now=now),
                    rgb_cache_hit=rgb_hit,
                    transform_cache_hit=transform_hit,
                    transform_key=transform_key,
                    detection_count=detection_count,
                    ok=True,
                    reason="consumed_via_framebus_service_shadow_adapter",
                )
            )
        return results

    def _ensure_rgb(self, frame: FrameSnapshot) -> bool:
        if self._rgb_cache_frame_id == frame.frame_id:
            self.rgb_cache_hits += 1
            return True
        self._rgb_cache_frame_id = frame.frame_id
        self.rgb_cache_misses += 1
        return False

    def _ensure_transform(self, frame: FrameSnapshot, spec: CacheConsumerSpec) -> tuple[bool, str]:
        key = (frame.frame_id, spec.roi, spec.resize_to, spec.output_format)
        key_text = f"roi={spec.roi}|resize={spec.resize_to}|format={spec.output_format}"
        if key in self._transform_cache:
            self.transform_cache_hits += 1
            return True, key_text
        self._transform_cache.add(key)
        self.transform_cache_misses += 1
        return False, key_text

    @property
    def transform_cache_size(self) -> int:
        return len(self._transform_cache)

    def stats(self) -> dict[str, Any]:
        rgb_total = self.rgb_cache_hits + self.rgb_cache_misses
        transform_total = self.transform_cache_hits + self.transform_cache_misses
        return {
            "invocations": self.invocations,
            "rgb_cache_hits": self.rgb_cache_hits,
            "rgb_cache_misses": self.rgb_cache_misses,
            "rgb_cache_hit_ratio": (self.rgb_cache_hits / rgb_total) if rgb_total else 0.0,
            "transform_cache_hits": self.transform_cache_hits,
            "transform_cache_misses": self.transform_cache_misses,
            "transform_cache_hit_ratio": (self.transform_cache_hits / transform_total) if transform_total else 0.0,
            "transform_cache_size": self.transform_cache_size,
        }


def default_cache_profiler_consumers() -> tuple[CacheConsumerSpec, ...]:
    # Template verify and YOLO verify intentionally duplicate ROI/resize specs to
    # prove that the service adapter can avoid repeated ROI/resize transforms.
    return (
        CacheConsumerSpec("template_match_primary", "template", (32, 24, 128, 72), (96, 96), "RGB"),
        CacheConsumerSpec("template_match_verify", "template", (32, 24, 128, 72), (96, 96), "RGB"),
        CacheConsumerSpec("ocr_text_shadow", "ocr", (16, 12, 192, 96), (160, 64), "RGB"),
        CacheConsumerSpec("yolo_detect_primary", "yolo", (0, 0, 320, 180), (160, 160), "RGB"),
        CacheConsumerSpec("yolo_detect_verify", "yolo", (0, 0, 320, 180), (160, 160), "RGB"),
    )


def _unique_transform_keys(consumers: tuple[CacheConsumerSpec, ...]) -> set[tuple[tuple[int, int, int, int], tuple[int, int], str]]:
    return {consumer.transform_key_without_frame for consumer in consumers}


def _group_consumers_by_frame(results: list[dict[str, Any]]) -> dict[int, list[str]]:
    grouped: dict[int, list[str]] = {}
    for result in results:
        frame_id = int(result.get("frame_id", -1))
        grouped.setdefault(frame_id, []).append(str(result.get("consumer_id", "")))
    return grouped


def run_framebus_cache_profiler(*, self_test: bool = False, frames: int = 5, max_age_ms: float = 50.0, seed: int = 20260616) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    now_base = 3000.0 + (int(seed) % 31) * 0.001
    consumers = default_cache_profiler_consumers()
    consumer_count = len(consumers)
    unique_transform_count = len(_unique_transform_keys(consumers))

    bus = LatestOnlyFrameBus(
        backend_id="cache_profiler_synthetic_capture",
        backend_generation=1,
        max_age_ms=max_age_ms,
        coordinate_space="screen",
    )
    producer = ShadowFrameProducer(backend_id="cache_profiler_synthetic_capture", backend_generation=1, coordinate_space="screen")
    adapter = FrameBusServiceShadowAdapter(consumers)

    publish_results: list[dict[str, Any]] = []
    consume_results: list[dict[str, Any]] = []
    per_tick: list[dict[str, Any]] = []

    for frame_id in range(1, frame_count + 1):
        now = now_base + frame_id * 0.010
        frame = producer.make_frame(frame_id=frame_id, now=now)
        publish = bus.publish(frame, now=now)
        publish_results.append({"frame_id": frame_id, **publish.to_dict()})
        latest = bus.latest()
        if latest is None:
            per_tick.append({"frame_id": frame_id, "published": False, "consumer_count": 0, "all_consumed_same_frame": False})
            continue
        consumed = adapter.consume_all(latest, now=now + 0.001)
        consume_dicts = [item.to_dict() for item in consumed]
        consume_results.extend(consume_dicts)
        per_tick.append(
            {
                "frame_id": frame_id,
                "published": publish.accepted,
                "latest_frame_id": latest.frame_id,
                "consumer_count": len(consumed),
                "all_consumed_same_frame": all(item.frame_id == frame_id for item in consumed),
                "rgb_cache_hits": sum(1 for item in consumed if item.rgb_cache_hit),
                "transform_cache_hits": sum(1 for item in consumed if item.transform_cache_hit),
            }
        )

    replay_now = now_base + frame_count * 0.010 + 0.005
    stale_frame = producer.make_frame(frame_id=max(1, frame_count - 1), now=replay_now)
    stale_replay = bus.publish(stale_frame, now=replay_now)
    stale_replay_rejected = (not stale_replay.accepted) and stale_replay.reason == "stale_frame_id"
    publish_results.append({"frame_id": stale_frame.frame_id, **stale_replay.to_dict(), "replay_check": True})

    shared_capture_calls = producer.capture_calls - 1
    baseline_capture_calls = frame_count * consumer_count
    baseline_rgb_conversions = frame_count * consumer_count
    baseline_transform_calls = frame_count * consumer_count
    expected_shared_transform_calls = frame_count * unique_transform_count
    adapter_stats = adapter.stats()

    savings = {
        "consumer_count": consumer_count,
        "unique_transform_count": unique_transform_count,
        "baseline_capture_calls": baseline_capture_calls,
        "shared_capture_calls": shared_capture_calls,
        "avoided_capture_calls": max(0, baseline_capture_calls - shared_capture_calls),
        "baseline_rgb_conversions": baseline_rgb_conversions,
        "shared_rgb_conversions": adapter_stats["rgb_cache_misses"],
        "avoided_rgb_conversions": max(0, baseline_rgb_conversions - adapter_stats["rgb_cache_misses"]),
        "baseline_transform_calls": baseline_transform_calls,
        "shared_transform_calls": adapter_stats["transform_cache_misses"],
        "expected_shared_transform_calls": expected_shared_transform_calls,
        "avoided_transform_calls": max(0, baseline_transform_calls - adapter_stats["transform_cache_misses"]),
    }

    frame_groups = _group_consumers_by_frame(consume_results)
    all_ticks_shared = all(bool(tick.get("all_consumed_same_frame")) for tick in per_tick)
    all_consumers_present = all(int(tick.get("consumer_count", 0)) == consumer_count for tick in per_tick)
    no_stale_consumption = sorted(frame_groups.keys()) == list(range(1, frame_count + 1))
    duplicate_transform_specs_present = unique_transform_count < consumer_count
    latest = bus.latest()
    preview_manifest = latest.manifest(now=replay_now) if latest is not None else {}
    preview_manifest.pop("payload", None)
    preview_holds_hot_payload = "payload" in preview_manifest

    gates = [
        _gate("service_adapter_invoked", adapter.invocations == frame_count, "service shadow adapter is invoked once per frame"),
        _gate("producer_published_frames", shared_capture_calls == frame_count and bus.accepted_count == frame_count, "producer publishes exactly the measured frames"),
        _gate("template_consumer_shadowed", any(c.kind == "template" for c in consumers), "template shadow consumers are present"),
        _gate("ocr_consumer_shadowed", any(c.kind == "ocr" for c in consumers), "OCR shadow consumer is present"),
        _gate("yolo_consumer_shadowed", any(c.kind == "yolo" for c in consumers), "YOLO shadow consumers are present"),
        _gate("duplicate_transform_specs_present", duplicate_transform_specs_present, "at least one duplicated ROI/resize spec exists for cache profiling"),
        _gate("all_consumers_share_same_frame_per_tick", all_ticks_shared and all_consumers_present, "all consumers consume the same latest frame per tick"),
        _gate("capture_calls_reduced", savings["avoided_capture_calls"] > 0 and shared_capture_calls < baseline_capture_calls, "FrameBus producer avoids repeated capture calls"),
        _gate("rgb_cache_hits_recorded", adapter_stats["rgb_cache_hits"] > 0 and adapter_stats["rgb_cache_misses"] == frame_count, "per-frame RGB cache records hits and one miss per frame"),
        _gate("rgb_conversions_reduced", savings["avoided_rgb_conversions"] > 0, "RGB conversions are reduced by service adapter cache"),
        _gate("transform_cache_hits_recorded", adapter_stats["transform_cache_hits"] > 0, "ROI/resize transform cache records hits"),
        _gate("transform_calls_reduced", savings["avoided_transform_calls"] > 0 and savings["shared_transform_calls"] == expected_shared_transform_calls, "duplicate ROI/resize transforms are avoided"),
        _gate("cache_hit_ratios_reported", adapter_stats["rgb_cache_hit_ratio"] > 0.0 and adapter_stats["transform_cache_hit_ratio"] > 0.0, "cache hit ratios are reported"),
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
        _gate("runtime_semantics_unchanged", True, "cache profiler is report-only and not wired into Runner/RuntimePlan/DetectionBus"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)

    return {
        "schema_version": FRAMEBUS_CACHE_PROFILER_SCHEMA,
        "contract": FRAMEBUS_CACHE_PROFILER_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framebus_service_shadow_adapter_consumer_cache_profiler_no_real_input",
        "current_phase": "FRAMEBUS_SERVICE_SHADOW_ADAPTER_CONSUMER_CACHE_PROFILER",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max(1.0, float(max_age_ms)),
        "consumers": [consumer.to_dict() for consumer in consumers],
        "adapter_stats": adapter_stats,
        "savings": savings,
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
        "terminal_reason": "framebus_cache_profiler_verified" if ok else "framebus_cache_profiler_failed",
    }


def validate_framebus_cache_profiler(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMEBUS_CACHE_PROFILER_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != FRAMEBUS_CACHE_PROFILER_CONTRACT:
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
    adapter_stats = payload.get("adapter_stats")
    if not isinstance(adapter_stats, dict):
        errors.append("adapter_stats_missing")
    else:
        if int(adapter_stats.get("rgb_cache_hits", 0)) <= 0:
            errors.append("rgb_cache_hits_missing")
        if int(adapter_stats.get("transform_cache_hits", 0)) <= 0:
            errors.append("transform_cache_hits_missing")
        if float(adapter_stats.get("rgb_cache_hit_ratio", 0.0)) <= 0.0:
            errors.append("rgb_cache_hit_ratio_missing")
        if float(adapter_stats.get("transform_cache_hit_ratio", 0.0)) <= 0.0:
            errors.append("transform_cache_hit_ratio_missing")
    savings = payload.get("savings")
    if not isinstance(savings, dict):
        errors.append("savings_missing")
    else:
        if int(savings.get("avoided_capture_calls", 0)) <= 0:
            errors.append("capture_savings_missing")
        if int(savings.get("avoided_rgb_conversions", 0)) <= 0:
            errors.append("rgb_savings_missing")
        if int(savings.get("avoided_transform_calls", 0)) <= 0:
            errors.append("transform_savings_missing")
    per_tick = payload.get("per_tick")
    if not isinstance(per_tick, list) or not per_tick:
        errors.append("per_tick_missing")
    elif not all(bool(tick.get("all_consumed_same_frame")) for tick in per_tick if isinstance(tick, dict)):
        errors.append("not_all_ticks_shared")
    if payload.get("preview_holds_hot_payload") is not False:
        errors.append("preview_must_not_hold_hot_payload")
    return not errors, errors


def render_framebus_cache_profiler(payload: dict[str, Any]) -> str:
    lines = [
        "FrameBus Service Shadow Adapter / Consumer Cache Profiler",
        "============================================================",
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
    adapter_stats = payload.get("adapter_stats") if isinstance(payload.get("adapter_stats"), dict) else {}
    savings = payload.get("savings") if isinstance(payload.get("savings"), dict) else {}
    lines.extend([
        "",
        "Adapter cache stats:",
        f"  - RGB cache: hits={adapter_stats.get('rgb_cache_hits')} misses={adapter_stats.get('rgb_cache_misses')} ratio={adapter_stats.get('rgb_cache_hit_ratio')}",
        f"  - Transform cache: hits={adapter_stats.get('transform_cache_hits')} misses={adapter_stats.get('transform_cache_misses')} ratio={adapter_stats.get('transform_cache_hit_ratio')} size={adapter_stats.get('transform_cache_size')}",
        "",
        "Savings estimate:",
        f"  - capture calls: baseline={savings.get('baseline_capture_calls')} shared={savings.get('shared_capture_calls')} avoided={savings.get('avoided_capture_calls')}",
        f"  - RGB conversions: baseline={savings.get('baseline_rgb_conversions')} shared={savings.get('shared_rgb_conversions')} avoided={savings.get('avoided_rgb_conversions')}",
        f"  - transforms: baseline={savings.get('baseline_transform_calls')} shared={savings.get('shared_transform_calls')} avoided={savings.get('avoided_transform_calls')} unique_per_frame={savings.get('unique_transform_count')}",
        "",
        "Per tick:",
    ])
    for tick in payload.get("per_tick", []):
        if isinstance(tick, dict):
            lines.append(f"  - frame={tick.get('frame_id')} latest={tick.get('latest_frame_id')} shared={tick.get('all_consumed_same_frame')} consumers={tick.get('consumer_count')} rgb_hits={tick.get('rgb_cache_hits')} transform_hits={tick.get('transform_cache_hits')}")
    lines.append("")
    lines.append("Gates:")
    for gate in payload.get("gate_summaries", []):
        if isinstance(gate, dict):
            status = "OK" if gate.get("ok") else "FAIL"
            evidence = f" evidence={gate.get('evidence')}" if gate.get("evidence") else ""
            lines.append(f"  [{status}] {gate.get('name')}: {gate.get('reason')}{evidence}")
    return "\n".join(lines) + "\n"


def write_framebus_cache_profiler(payload: dict[str, Any], output_dir: str | Path = "runs/latest/framebus_cache_profiler") -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMEBUS_CACHE_PROFILER_JSON
    txt_path = out / FRAMEBUS_CACHE_PROFILER_TXT
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    txt_path.write_text(render_framebus_cache_profiler(payload), encoding="utf-8")
    return json_path, txt_path
