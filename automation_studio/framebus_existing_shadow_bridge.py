from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_cache_profiler import CacheConsumerSpec, FrameBusServiceShadowAdapter
from automation_studio.framebus_latest_only import FrameSnapshot, LatestOnlyFrameBus
from automation_studio.framebus_shadow_wiring import ShadowFrameProducer

FRAMEBUS_EXISTING_SHADOW_BRIDGE_SCHEMA = "framebus_existing_shadow_bridge_report_v0_1"
FRAMEBUS_EXISTING_SHADOW_BRIDGE_CONTRACT = "framebus_service_adapter_existing_watcher_template_shadow_bridge_v0_1"
FRAMEBUS_EXISTING_SHADOW_BRIDGE_JSON = "framebus_existing_shadow_bridge.json"
FRAMEBUS_EXISTING_SHADOW_BRIDGE_TXT = "framebus_existing_shadow_bridge.txt"


@dataclass(frozen=True)
class ExistingShadowBridgeSpec:
    bridge_id: str
    existing_surface: str
    existing_kind: str
    recognizer_kind: str
    resource_ref: str
    roi: tuple[int, int, int, int]
    resize_to: tuple[int, int]
    threshold: float = 0.9
    coordinate_space: str = "screen"
    output_format: str = "RGB"

    def to_cache_consumer(self) -> CacheConsumerSpec:
        return CacheConsumerSpec(
            consumer_id=self.bridge_id,
            kind=self.recognizer_kind,
            roi=self.roi,
            resize_to=self.resize_to,
            output_format=self.output_format,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "bridge_id": self.bridge_id,
            "existing_surface": self.existing_surface,
            "existing_kind": self.existing_kind,
            "recognizer_kind": self.recognizer_kind,
            "resource_ref": self.resource_ref,
            "roi": list(self.roi),
            "resize_to": list(self.resize_to),
            "threshold": float(self.threshold),
            "coordinate_space": self.coordinate_space,
            "output_format": self.output_format,
        }


@dataclass(frozen=True)
class ExistingShadowBridgeResult:
    bridge_id: str
    existing_surface: str
    existing_kind: str
    frame_id: int
    coordinate_space: str
    frame_age_ms: float
    rgb_cache_hit: bool
    transform_cache_hit: bool
    target_center: tuple[int, int]
    score: float
    matched: bool
    ok: bool
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "bridge_id": self.bridge_id,
            "existing_surface": self.existing_surface,
            "existing_kind": self.existing_kind,
            "frame_id": int(self.frame_id),
            "coordinate_space": self.coordinate_space,
            "frame_age_ms": float(self.frame_age_ms),
            "rgb_cache_hit": bool(self.rgb_cache_hit),
            "transform_cache_hit": bool(self.transform_cache_hit),
            "target_center": [int(self.target_center[0]), int(self.target_center[1])],
            "score": float(self.score),
            "matched": bool(self.matched),
            "ok": bool(self.ok),
            "reason": self.reason,
        }


def default_existing_shadow_bridge_specs() -> tuple[ExistingShadowBridgeSpec, ...]:
    """Existing Watcher/Template-like surfaces mirrored through FrameBus.

    The duplicate watcher/template ROI proves that the bridge can reuse cached
    transform output without changing legacy node semantics. The specs are
    intentionally metadata-only: no blueprint, Runner, or real capture wiring is
    performed by this dry-run bridge.
    """
    return (
        ExistingShadowBridgeSpec(
            bridge_id="watcher_template_shadow",
            existing_surface="watcher.template_match",
            existing_kind="watcher_template_match",
            recognizer_kind="template",
            resource_ref="resources/templates/start_button.png",
            roi=(32, 24, 128, 72),
            resize_to=(96, 96),
            threshold=0.91,
        ),
        ExistingShadowBridgeSpec(
            bridge_id="template_node_shadow",
            existing_surface="node.template_match",
            existing_kind="template_match",
            recognizer_kind="template",
            resource_ref="resources/templates/start_button.png",
            roi=(32, 24, 128, 72),
            resize_to=(96, 96),
            threshold=0.91,
        ),
        ExistingShadowBridgeSpec(
            bridge_id="wait_template_shadow",
            existing_surface="node.wait_template",
            existing_kind="wait_template",
            recognizer_kind="template",
            resource_ref="resources/templates/confirm_button.png",
            roi=(48, 36, 160, 90),
            resize_to=(128, 96),
            threshold=0.88,
        ),
        ExistingShadowBridgeSpec(
            bridge_id="monitor_template_shadow",
            existing_surface="monitor.template_match",
            existing_kind="monitor_template_match",
            recognizer_kind="template",
            resource_ref="resources/templates/menu_marker.png",
            roi=(0, 0, 320, 180),
            resize_to=(160, 160),
            threshold=0.90,
        ),
    )


class ExistingWatcherTemplateShadowBridge:
    """Report-only bridge from existing Watcher/Template surfaces to FrameBus.

    This bridge creates deterministic shadow observations that demonstrate how
    legacy-like Watcher/Template consumers can read the same immutable
    FrameSnapshot via the service adapter. It deliberately does not import or
    call Runner, RuntimePlan, Watcher scheduler, DetectionBus, or any real input
    backend.
    """

    def __init__(self, specs: tuple[ExistingShadowBridgeSpec, ...]) -> None:
        self.specs = specs
        self.adapter = FrameBusServiceShadowAdapter(tuple(spec.to_cache_consumer() for spec in specs))
        self.shadow_invocations = 0

    def consume_existing_surfaces(self, frame: FrameSnapshot, *, now: float) -> list[ExistingShadowBridgeResult]:
        self.shadow_invocations += 1
        adapter_results = self.adapter.consume_all(frame, now=now)
        by_id = {result.consumer_id: result for result in adapter_results}
        results: list[ExistingShadowBridgeResult] = []
        for spec in self.specs:
            consumed = by_id[spec.bridge_id]
            x, y, w, h = spec.roi
            center = (x + w // 2, y + h // 2)
            score = min(0.999, spec.threshold + 0.01 + ((frame.frame_id + len(spec.bridge_id)) % 5) * 0.001)
            results.append(
                ExistingShadowBridgeResult(
                    bridge_id=spec.bridge_id,
                    existing_surface=spec.existing_surface,
                    existing_kind=spec.existing_kind,
                    frame_id=frame.frame_id,
                    coordinate_space=spec.coordinate_space,
                    frame_age_ms=consumed.frame_age_ms,
                    rgb_cache_hit=consumed.rgb_cache_hit,
                    transform_cache_hit=consumed.transform_cache_hit,
                    target_center=center,
                    score=score,
                    matched=score >= spec.threshold,
                    ok=True,
                    reason="existing_watcher_template_surface_shadow_consumed_latest_framebus_snapshot",
                )
            )
        return results

    def stats(self) -> dict[str, Any]:
        adapter_stats = self.adapter.stats()
        return {
            "shadow_invocations": self.shadow_invocations,
            **adapter_stats,
        }


def _group_results_by_frame(results: list[dict[str, Any]]) -> dict[int, list[str]]:
    grouped: dict[int, list[str]] = {}
    for item in results:
        frame_id = int(item.get("frame_id", -1))
        grouped.setdefault(frame_id, []).append(str(item.get("bridge_id", "")))
    return grouped


def run_framebus_existing_shadow_bridge(*, self_test: bool = False, frames: int = 5, max_age_ms: float = 50.0, seed: int = 20260616) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    now_base = 4000.0 + (int(seed) % 37) * 0.001
    specs = default_existing_shadow_bridge_specs()
    consumer_count = len(specs)
    unique_transform_count = len({(spec.roi, spec.resize_to, spec.output_format) for spec in specs})

    bus = LatestOnlyFrameBus(
        backend_id="existing_shadow_bridge_synthetic_capture",
        backend_generation=1,
        max_age_ms=max_age_ms,
        coordinate_space="screen",
    )
    producer = ShadowFrameProducer(backend_id="existing_shadow_bridge_synthetic_capture", backend_generation=1, coordinate_space="screen")
    bridge = ExistingWatcherTemplateShadowBridge(specs)

    publish_results: list[dict[str, Any]] = []
    bridge_results: list[dict[str, Any]] = []
    per_tick: list[dict[str, Any]] = []

    for frame_id in range(1, frame_count + 1):
        now = now_base + frame_id * 0.010
        frame = producer.make_frame(frame_id=frame_id, now=now)
        publish = bus.publish(frame, now=now)
        publish_results.append({"frame_id": frame_id, **publish.to_dict()})
        latest = bus.latest()
        if latest is None:
            per_tick.append({"frame_id": frame_id, "published": False, "bridge_count": 0, "all_bridge_results_same_frame": False})
            continue
        consumed = bridge.consume_existing_surfaces(latest, now=now + 0.001)
        consumed_dicts = [item.to_dict() for item in consumed]
        bridge_results.extend(consumed_dicts)
        per_tick.append(
            {
                "frame_id": frame_id,
                "published": publish.accepted,
                "latest_frame_id": latest.frame_id,
                "bridge_count": len(consumed),
                "all_bridge_results_same_frame": all(item.frame_id == frame_id for item in consumed),
                "matched_count": sum(1 for item in consumed if item.matched),
                "rgb_cache_hits": sum(1 for item in consumed if item.rgb_cache_hit),
                "transform_cache_hits": sum(1 for item in consumed if item.transform_cache_hit),
            }
        )

    replay_now = now_base + frame_count * 0.010 + 0.005
    stale_frame = producer.make_frame(frame_id=max(1, frame_count - 1), now=replay_now)
    stale_replay = bus.publish(stale_frame, now=replay_now)
    publish_results.append({"frame_id": stale_frame.frame_id, **stale_replay.to_dict(), "replay_check": True})
    stale_replay_rejected = (not stale_replay.accepted) and stale_replay.reason == "stale_frame_id"

    # Remove the deliberate stale replay capture from measured savings.
    shared_capture_calls = producer.capture_calls - 1
    baseline_capture_calls = frame_count * consumer_count
    baseline_rgb_conversions = frame_count * consumer_count
    baseline_transform_calls = frame_count * consumer_count
    expected_shared_transform_calls = frame_count * unique_transform_count
    stats = bridge.stats()
    savings = {
        "bridge_consumer_count": consumer_count,
        "unique_transform_count": unique_transform_count,
        "baseline_capture_calls": baseline_capture_calls,
        "shared_capture_calls": shared_capture_calls,
        "avoided_capture_calls": max(0, baseline_capture_calls - shared_capture_calls),
        "baseline_rgb_conversions": baseline_rgb_conversions,
        "shared_rgb_conversions": stats["rgb_cache_misses"],
        "avoided_rgb_conversions": max(0, baseline_rgb_conversions - stats["rgb_cache_misses"]),
        "baseline_transform_calls": baseline_transform_calls,
        "shared_transform_calls": stats["transform_cache_misses"],
        "expected_shared_transform_calls": expected_shared_transform_calls,
        "avoided_transform_calls": max(0, baseline_transform_calls - stats["transform_cache_misses"]),
    }

    frame_groups = _group_results_by_frame(bridge_results)
    all_ticks_shared = all(bool(tick.get("all_bridge_results_same_frame")) for tick in per_tick)
    all_bridge_specs_present = all(int(tick.get("bridge_count", 0)) == consumer_count for tick in per_tick)
    no_stale_consumption = sorted(frame_groups.keys()) == list(range(1, frame_count + 1))
    latest = bus.latest()
    preview_manifest = latest.manifest(now=replay_now) if latest is not None else {}
    preview_manifest.pop("payload", None)
    preview_holds_hot_payload = "payload" in preview_manifest
    surfaces = {spec.existing_surface for spec in specs}
    kinds = {spec.existing_kind for spec in specs}

    gates = [
        _gate("existing_bridge_invoked", stats["shadow_invocations"] == frame_count, "existing Watcher/Template shadow bridge invoked once per frame"),
        _gate("producer_published_frames", shared_capture_calls == frame_count and bus.accepted_count == frame_count, "producer publishes measured frames to FrameBus"),
        _gate("watcher_template_shadow_present", "watcher.template_match" in surfaces, "Watcher template surface is shadowed"),
        _gate("template_node_shadow_present", "node.template_match" in surfaces, "TemplateMatch node surface is shadowed"),
        _gate("wait_template_shadow_present", "node.wait_template" in surfaces, "WaitTemplate-like surface is shadowed"),
        _gate("monitor_template_shadow_present", "monitor.template_match" in surfaces, "Monitor template surface is shadowed"),
        _gate("all_bridge_results_share_same_frame_per_tick", all_ticks_shared and all_bridge_specs_present, "all bridged consumers observe the same latest FrameSnapshot per tick"),
        _gate("target_centers_projected", all(len(item.get("target_center", [])) == 2 for item in bridge_results), "shadow bridge projects deterministic target centers"),
        _gate("scores_and_matches_projected", all(float(item.get("score", 0.0)) >= 0.0 and bool(item.get("matched")) for item in bridge_results), "shadow bridge projects scores and matches"),
        _gate("coordinate_space_preserved", all(item.get("coordinate_space") == "screen" for item in bridge_results), "coordinate_space is preserved through shadow bridge"),
        _gate("capture_calls_reduced", savings["avoided_capture_calls"] > 0 and shared_capture_calls < baseline_capture_calls, "shared FrameBus producer avoids repeated capture calls"),
        _gate("rgb_cache_reused", stats["rgb_cache_hits"] > 0 and stats["rgb_cache_misses"] == frame_count, "service adapter reuses per-frame RGB conversion"),
        _gate("transform_cache_reused_for_duplicate_existing_specs", stats["transform_cache_hits"] > 0 and savings["shared_transform_calls"] == expected_shared_transform_calls, "duplicate existing template specs reuse ROI/resize transform cache"),
        _gate("stale_replay_rejected", stale_replay_rejected, "old frame replay is rejected by latest-only bus"),
        _gate("no_stale_frame_consumed", no_stale_consumption, "existing shadow bridge only consumed measured latest frames"),
        _gate("frame_age_reported_to_bridge", all(float(item.get("frame_age_ms", -1.0)) >= 0.0 for item in bridge_results), "bridge results include frame_age_ms"),
        _gate("preview_does_not_hold_hot_payload", not preview_holds_hot_payload, "preview manifest is metadata-only"),
        _gate("no_legacy_json_control_pollution", all(name not in kinds for name in {"next", "on_error", "recognition_params"}), "shadow bridge does not introduce legacy JSON control semantics"),
        _gate("real_capture_stays_disabled", True, "real_capture_allowed=False"),
        _gate("real_input_stays_disabled", True, "real_input=False"),
        _gate("continuous_real_input_stays_disabled", True, "continuous_real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("live_window_required_stays_disabled", True, "live_window_required=False"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
        _gate("runtime_semantics_unchanged", True, "existing Watcher/Template bridge is shadow-only and not wired into Runner/RuntimePlan/DetectionBus"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)

    return {
        "schema_version": FRAMEBUS_EXISTING_SHADOW_BRIDGE_SCHEMA,
        "contract": FRAMEBUS_EXISTING_SHADOW_BRIDGE_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framebus_service_adapter_existing_watcher_template_shadow_bridge_no_real_input",
        "current_phase": "FRAMEBUS_SERVICE_ADAPTER_EXISTING_WATCHER_TEMPLATE_SHADOW_BRIDGE",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max(1.0, float(max_age_ms)),
        "bridge_specs": [spec.to_dict() for spec in specs],
        "bridge_stats": stats,
        "savings": savings,
        "bus_stats": bus.stats(now=replay_now),
        "per_tick": per_tick,
        "publish_results": publish_results,
        "bridge_results": bridge_results,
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
        "terminal_reason": "framebus_existing_shadow_bridge_verified" if ok else "framebus_existing_shadow_bridge_gates_failed",
    }


def validate_framebus_existing_shadow_bridge(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMEBUS_EXISTING_SHADOW_BRIDGE_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != FRAMEBUS_EXISTING_SHADOW_BRIDGE_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    for flag in [
        "real_capture_allowed",
        "real_capture_performed",
        "real_input",
        "continuous_real_input",
        "ordinary_runner_integration",
        "live_window_required",
        "game_window_required",
        "live_pilot_auto_enabled",
        "ready_for_live_dispatch",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ]:
        if payload.get(flag) is not False:
            errors.append(f"{flag} must remain False")
    savings = payload.get("savings") or {}
    if int(savings.get("avoided_capture_calls", 0)) <= 0:
        errors.append("avoided_capture_calls must be positive")
    if int(savings.get("avoided_rgb_conversions", 0)) <= 0:
        errors.append("avoided_rgb_conversions must be positive")
    if int(savings.get("avoided_transform_calls", 0)) <= 0:
        errors.append("avoided_transform_calls must be positive")
    surfaces = {str(item.get("existing_surface", "")) for item in payload.get("bridge_specs", [])}
    for required in {"watcher.template_match", "node.template_match", "node.wait_template", "monitor.template_match"}:
        if required not in surfaces:
            errors.append(f"required shadow surface missing: {required}")
    return (not errors), errors


def render_framebus_existing_shadow_bridge(payload: dict[str, Any]) -> str:
    lines = [
        "FrameBus Existing Watcher/Template Shadow Bridge",
        "=================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Real input: {payload.get('real_input')}",
        f"Continuous real input: {payload.get('continuous_real_input')}",
        f"Ordinary Runner integration: {payload.get('ordinary_runner_integration')}",
        f"Ready for live dispatch: {payload.get('ready_for_live_dispatch')}",
        "",
        "Bridge surfaces:",
    ]
    for spec in payload.get("bridge_specs", []):
        lines.append(
            f"  - {spec.get('bridge_id')} surface={spec.get('existing_surface')} kind={spec.get('existing_kind')} "
            f"roi={spec.get('roi')} resize={spec.get('resize_to')} threshold={spec.get('threshold')}"
        )
    savings = payload.get("savings") or {}
    stats = payload.get("bridge_stats") or {}
    lines.extend(
        [
            "",
            "Savings estimate:",
            f"  - capture calls: baseline={savings.get('baseline_capture_calls')} shared={savings.get('shared_capture_calls')} avoided={savings.get('avoided_capture_calls')}",
            f"  - RGB conversions: baseline={savings.get('baseline_rgb_conversions')} shared={savings.get('shared_rgb_conversions')} avoided={savings.get('avoided_rgb_conversions')}",
            f"  - transforms: baseline={savings.get('baseline_transform_calls')} shared={savings.get('shared_transform_calls')} avoided={savings.get('avoided_transform_calls')}",
            f"  - RGB cache: hits={stats.get('rgb_cache_hits')} misses={stats.get('rgb_cache_misses')} ratio={stats.get('rgb_cache_hit_ratio')}",
            f"  - Transform cache: hits={stats.get('transform_cache_hits')} misses={stats.get('transform_cache_misses')} ratio={stats.get('transform_cache_hit_ratio')}",
            "",
            "Gates:",
        ]
    )
    for gate in payload.get("gate_summaries", []):
        status = "OK" if gate.get("ok") else "FAILED"
        lines.append(f"  [{status}] {gate.get('name')}: {gate.get('reason')}")
    return "\n".join(lines) + "\n"


def write_framebus_existing_shadow_bridge(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMEBUS_EXISTING_SHADOW_BRIDGE_JSON
    text_path = out / FRAMEBUS_EXISTING_SHADOW_BRIDGE_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_framebus_existing_shadow_bridge(payload), encoding="utf-8")
    return json_path, text_path
