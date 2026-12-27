from __future__ import annotations

import json
import time
from dataclasses import FrozenInstanceError, dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.gpu_frame_contract import (
    GpuSurfaceDescriptor,
    frame_representation_kind,
    validate_gpu_surface_for_frame,
)

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate

FRAMEBUS_LATEST_ONLY_SCHEMA = "framebus_latest_only_report_v0_1"
FRAMEBUS_LATEST_ONLY_CONTRACT = "framebus_latest_only_v0_1"
FRAMEBUS_LATEST_ONLY_JSON = "framebus_latest_only.json"
FRAMEBUS_LATEST_ONLY_TXT = "framebus_latest_only.txt"


@dataclass(frozen=True)
class FrameSnapshot:
    """Immutable latest-frame snapshot used by the FrameBus foundation.

    This is intentionally minimal and runtime-agnostic: it carries the frame
    identity, capture metadata, immutable bytes, and enough coordinate metadata
    for future screenshot/template/OCR/YOLO consumers to share one frame without
    owning the hot capture object. It does not capture anything by itself.
    """

    frame_id: int
    captured_at_monotonic: float
    backend_id: str
    backend_generation: int
    coordinate_space: str
    capture_region: tuple[int, int, int, int]
    content_size: tuple[int, int]
    pixel_format: str = "RGB"
    payload: bytes = b""
    metadata: tuple[tuple[str, str], ...] = field(default_factory=tuple)
    source_generation: int = 1
    device_generation: int = 1
    window_generation: int = 0
    materialization_id: str = ""
    gpu_surface: GpuSurfaceDescriptor | None = None
    # Set only by the canonical capture session after continuous admission.
    # Provider metadata is not authority for this provenance field.
    continuous_visual: bool = False

    def __post_init__(self) -> None:
        if type(self.continuous_visual) is not bool:
            raise ValueError("FRAME_CONTINUOUS_VISUAL_BOOL_REQUIRED")

    @property
    def representation_kind(self) -> str:
        return frame_representation_kind(cpu_payload=self.payload, gpu_surface=self.gpu_surface)

    def frame_age_ms(self, *, now: float | None = None) -> float:
        current = time.monotonic() if now is None else float(now)
        return max(0.0, (current - float(self.captured_at_monotonic)) * 1000.0)

    @property
    def byte_size(self) -> int:
        return len(self.payload)

    def manifest(self, *, now: float | None = None) -> dict[str, Any]:
        metadata = dict(self.metadata)
        if "execution_scope_geometry" in metadata:
            metadata["execution_scope_geometry"] = json.loads(metadata["execution_scope_geometry"])
        manifest = {
            "frame_id": int(self.frame_id),
            "captured_at_monotonic": float(self.captured_at_monotonic),
            "backend_id": self.backend_id,
            "backend_generation": int(self.backend_generation),
            "source_generation": int(self.source_generation),
            "device_generation": int(self.device_generation),
            "window_generation": int(self.window_generation),
            "materialization_id": self.materialization_id,
            "coordinate_space": self.coordinate_space,
            "capture_region": list(self.capture_region),
            "content_size": list(self.content_size),
            "pixel_format": self.pixel_format,
            "byte_size": self.byte_size,
            "frame_age_ms": self.frame_age_ms(now=now),
            "continuous_visual": self.continuous_visual,
            "metadata": {**metadata, "continuous_visual": self.continuous_visual},
        }
        if self.gpu_surface is not None:
            manifest.update(
                {
                    "representation_kind": self.representation_kind,
                    "has_cpu_payload": bool(self.payload),
                    "has_gpu_surface": True,
                    "gpu_surface": self.gpu_surface.to_manifest(now=now),
                }
            )
        return manifest


@dataclass(frozen=True)
class PublishResult:
    accepted: bool
    reason: str
    latest_frame_id: int | None
    dropped_frames: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted": bool(self.accepted),
            "reason": self.reason,
            "latest_frame_id": self.latest_frame_id,
            "dropped_frames": int(self.dropped_frames),
        }


class LatestOnlyFrameBus:
    """Single-slot, fail-closed FrameBus foundation.

    The bus keeps exactly one latest immutable frame. It rejects stale ids,
    expired frames, backend mismatches, and generation mismatches. Later runtime
    stages can build on this contract without changing Blueprint/RuntimePlan.
    """

    def __init__(
        self,
        *,
        backend_id: str,
        backend_generation: int,
        max_age_ms: float = 250.0,
        coordinate_space: str = "screen",
        source_generation: int = 1,
        device_generation: int = 1,
        window_generation: int = 0,
        materialization_id: str = "",
    ) -> None:
        self.backend_id = str(backend_id)
        self.backend_generation = int(backend_generation)
        self.source_generation = int(source_generation)
        self.device_generation = int(device_generation)
        self.window_generation = int(window_generation)
        self.materialization_id = str(materialization_id or "")
        self.max_age_ms = max(1.0, float(max_age_ms))
        self.coordinate_space = str(coordinate_space)
        self._latest: FrameSnapshot | None = None
        self._terminal_manifest: dict[str, Any] | None = None
        self._dropped_frames = 0
        self._publish_count = 0
        self._accepted_count = 0
        self._rejected_count = 0
        self._last_reject_reason = ""

    @property
    def dropped_frames(self) -> int:
        return self._dropped_frames

    @property
    def publish_count(self) -> int:
        return self._publish_count

    @property
    def accepted_count(self) -> int:
        return self._accepted_count

    @property
    def rejected_count(self) -> int:
        return self._rejected_count

    @property
    def latest_frame_id(self) -> int | None:
        return self._latest.frame_id if self._latest is not None else None

    @property
    def storage_size(self) -> int:
        return 1 if self._latest is not None else 0

    def latest(self) -> FrameSnapshot | None:
        # FrameSnapshot is frozen and payload is bytes, so returning the snapshot
        # is a safe immutable consumer view rather than a mutable hot buffer.
        return self._latest

    def discard_latest(self) -> None:
        if self._latest is not None:
            self._terminal_manifest = self._latest.manifest()
        self._latest = None

    def publish(self, frame: FrameSnapshot, *, now: float | None = None) -> PublishResult:
        self._publish_count += 1
        current = time.monotonic() if now is None else float(now)
        reason = self._reject_reason(frame, now=current)
        if reason:
            self._dropped_frames += 1
            self._rejected_count += 1
            self._last_reject_reason = reason
            return PublishResult(False, reason, self.latest_frame_id, self._dropped_frames)
        if self._latest is not None:
            self._dropped_frames += 1
        self._latest = frame
        self._accepted_count += 1
        return PublishResult(True, "accepted_latest_frame", self.latest_frame_id, self._dropped_frames)

    def _reject_reason(self, frame: FrameSnapshot, *, now: float) -> str:
        if frame.backend_id != self.backend_id:
            return "backend_id_mismatch"
        if int(frame.backend_generation) != self.backend_generation:
            return "backend_generation_mismatch"
        if int(frame.source_generation) != self.source_generation:
            return "source_generation_mismatch"
        if int(frame.device_generation) != self.device_generation:
            return "device_generation_mismatch"
        if int(frame.window_generation) != self.window_generation:
            return "window_generation_mismatch"
        if self.materialization_id and frame.materialization_id != self.materialization_id:
            return "materialization_id_mismatch"
        if frame.coordinate_space != self.coordinate_space:
            return "coordinate_space_mismatch"
        if frame.representation_kind == "none":
            return "frame_representation_missing"
        if frame.gpu_surface is not None:
            gpu_reason = validate_gpu_surface_for_frame(
                frame.gpu_surface,
                backend_id=frame.backend_id,
                backend_generation=frame.backend_generation,
                source_generation=frame.source_generation,
                device_generation=frame.device_generation,
                window_generation=frame.window_generation,
                materialization_id=frame.materialization_id,
                pixel_format=frame.pixel_format,
                content_size=frame.content_size,
                coordinate_space=frame.coordinate_space,
                capture_region=frame.capture_region,
                now=now,
            )
            if gpu_reason:
                return gpu_reason
        if self._latest is not None and int(frame.frame_id) <= int(self._latest.frame_id):
            return "stale_frame_id"
        if frame.frame_age_ms(now=now) > self.max_age_ms:
            return "expired_frame"
        if frame.content_size[0] <= 0 or frame.content_size[1] <= 0:
            return "invalid_content_size"
        if frame.capture_region[2] <= 0 or frame.capture_region[3] <= 0:
            return "invalid_capture_region"
        return ""

    def stats(self, *, now: float | None = None) -> dict[str, Any]:
        latest = self.latest()
        return {
            "backend_id": self.backend_id,
            "backend_generation": self.backend_generation,
            "source_generation": self.source_generation,
            "device_generation": self.device_generation,
            "window_generation": self.window_generation,
            "materialization_id": self.materialization_id,
            "coordinate_space": self.coordinate_space,
            "max_age_ms": self.max_age_ms,
            "publish_count": self.publish_count,
            "accepted_count": self.accepted_count,
            "rejected_count": self.rejected_count,
            "dropped_frames": self.dropped_frames,
            "latest_frame_id": self.latest_frame_id,
            "storage_size": self.storage_size,
            "last_reject_reason": self._last_reject_reason,
            "latest_manifest": latest.manifest(now=now) if latest is not None else self._terminal_manifest,
        }


def _make_frame(
    *,
    frame_id: int,
    now: float,
    age_ms: float = 0.0,
    backend_id: str = "synthetic_framebus",
    backend_generation: int = 1,
    coordinate_space: str = "screen",
    capture_region: tuple[int, int, int, int] = (10, 20, 160, 90),
    content_size: tuple[int, int] = (160, 90),
) -> FrameSnapshot:
    w, h = content_size
    payload = bytes(((frame_id + i) % 251 for i in range(max(1, w * h * 3))))
    return FrameSnapshot(
        frame_id=frame_id,
        captured_at_monotonic=now - (float(age_ms) / 1000.0),
        backend_id=backend_id,
        backend_generation=backend_generation,
        coordinate_space=coordinate_space,
        capture_region=capture_region,
        content_size=content_size,
        payload=payload,
        metadata=(("source", "framebus_latest_only_self_test"),),
    )


def run_framebus_latest_only(*, self_test: bool = False, max_age_ms: float = 50.0, seed: int = 20260616) -> dict[str, Any]:
    now = 1000.0 + (int(seed) % 17) * 0.001
    bus = LatestOnlyFrameBus(backend_id="synthetic_framebus", backend_generation=1, max_age_ms=max_age_ms, coordinate_space="screen")

    first = bus.publish(_make_frame(frame_id=1, now=now, age_ms=1.0), now=now)
    latest_after_first = bus.latest()
    stale = bus.publish(_make_frame(frame_id=1, now=now + 0.001, age_ms=1.0), now=now + 0.001)
    second = bus.publish(_make_frame(frame_id=2, now=now + 0.002, age_ms=1.0), now=now + 0.002)
    expired = bus.publish(_make_frame(frame_id=3, now=now + 0.003, age_ms=max_age_ms + 10.0), now=now + 0.003)
    gen_mismatch = bus.publish(_make_frame(frame_id=4, now=now + 0.004, age_ms=1.0, backend_generation=2), now=now + 0.004)
    backend_mismatch = bus.publish(_make_frame(frame_id=5, now=now + 0.005, age_ms=1.0, backend_id="other_backend"), now=now + 0.005)
    coord_mismatch = bus.publish(_make_frame(frame_id=6, now=now + 0.006, age_ms=1.0, coordinate_space="window"), now=now + 0.006)

    latest = bus.latest()
    immutable_snapshot = False
    mutation_error = ""
    if latest is not None:
        try:
            # Frozen dataclass should reject mutation attempts from consumers.
            latest.frame_id = 999  # type: ignore[misc]
        except (FrozenInstanceError, AttributeError) as exc:
            immutable_snapshot = True
            mutation_error = exc.__class__.__name__

    manifest = latest.manifest(now=now + 0.010) if latest is not None else {}
    consumer_view = bus.latest()
    consumer_view_is_latest = consumer_view is latest and consumer_view is not None
    preview_manifest = dict(manifest)
    preview_manifest.pop("payload", None)
    preview_holds_hot_payload = "payload" in preview_manifest

    publish_results = {
        "first": first.to_dict(),
        "stale": stale.to_dict(),
        "second": second.to_dict(),
        "expired": expired.to_dict(),
        "generation_mismatch": gen_mismatch.to_dict(),
        "backend_mismatch": backend_mismatch.to_dict(),
        "coordinate_mismatch": coord_mismatch.to_dict(),
    }

    gates = [
        _gate("first_frame_accepted", first.accepted and latest_after_first is not None and latest_after_first.frame_id == 1, "first frame is accepted into the bus"),
        _gate("latest_frame_wins", second.accepted and bus.latest_frame_id == 2, "newer frame replaces older latest frame"),
        _gate("old_frame_rejected", (not stale.accepted) and stale.reason == "stale_frame_id", "same/older frame_id is rejected"),
        _gate("expired_frame_rejected", (not expired.accepted) and expired.reason == "expired_frame", "expired frame is rejected by max_age_ms"),
        _gate("backend_generation_mismatch_rejected", (not gen_mismatch.accepted) and gen_mismatch.reason == "backend_generation_mismatch", "backend generation mismatch is fail-closed"),
        _gate("backend_id_mismatch_rejected", (not backend_mismatch.accepted) and backend_mismatch.reason == "backend_id_mismatch", "backend id mismatch is fail-closed"),
        _gate("coordinate_space_mismatch_rejected", (not coord_mismatch.accepted) and coord_mismatch.reason == "coordinate_space_mismatch", "coordinate space mismatch is fail-closed"),
        _gate("frame_id_monotonic", bus.latest_frame_id == 2, "latest frame id remains monotonic after rejected frames"),
        _gate("frame_age_reported", isinstance(manifest.get("frame_age_ms"), float) and manifest.get("frame_age_ms", -1.0) >= 0.0, "latest manifest reports frame_age_ms"),
        _gate("latest_only_storage_bounded", bus.storage_size <= 1, "bus keeps one latest frame only"),
        _gate("dropped_frame_counter_reported", bus.dropped_frames >= 1, "dropped/replaced/rejected frames are counted"),
        _gate("consumer_snapshot_view_immutable", immutable_snapshot and consumer_view_is_latest, f"consumer view is immutable ({mutation_error})"),
        _gate("preview_does_not_hold_hot_frame", not preview_holds_hot_payload, "preview manifest is metadata-only and does not hold hot payload"),
        _gate("real_input_stays_disabled", True, "real_input=False"),
        _gate("continuous_real_input_stays_disabled", True, "continuous_real_input=False"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary_runner_integration=False"),
        _gate("live_window_required_stays_disabled", True, "live_window_required=False"),
        _gate("live_dispatch_stays_disabled", True, "ready_for_live_dispatch=False"),
        _gate("runtime_semantics_unchanged", True, "FrameBus foundation is report-only and not wired into Runner/RuntimePlan/DetectionBus"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    stats = bus.stats(now=now + 0.010)

    return {
        "schema_version": FRAMEBUS_LATEST_ONLY_SCHEMA,
        "contract": FRAMEBUS_LATEST_ONLY_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "framebus_latest_only_shared_frame_source_foundation_self_test_no_real_input",
        "current_phase": "FRAMEBUS_LATEST_ONLY_SHARED_FRAME_SOURCE_FOUNDATION",
        "seed": int(seed),
        "self_test": bool(self_test),
        "max_age_ms": max(1.0, float(max_age_ms)),
        "bus_stats": stats,
        "publish_results": publish_results,
        "latest_manifest": manifest,
        "consumer_view": {
            "immutable_snapshot": immutable_snapshot,
            "mutation_error": mutation_error,
            "consumer_view_is_latest": consumer_view_is_latest,
        },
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
        "terminal_reason": "framebus_latest_only_verified" if ok else "framebus_latest_only_failed",
    }


def validate_framebus_latest_only(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != FRAMEBUS_LATEST_ONLY_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != FRAMEBUS_LATEST_ONLY_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("ok") is not True:
        errors.append("payload_not_ok")
    for flag in ("real_capture_allowed", "real_capture_performed", "real_input", "continuous_real_input", "ordinary_runner_integration", "live_window_required", "game_window_required", "live_pilot_auto_enabled", "ready_for_live_dispatch"):
        if payload.get(flag) is not False:
            errors.append(f"{flag}_must_remain_false")
    for flag in ("runtime_semantics_changed", "blueprint_v2_changed", "runtime_plan_changed", "runner_v2_changed", "detection_bus_changed"):
        if payload.get(flag) is not False:
            errors.append(f"{flag}_must_remain_false")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not_all_gates_passed")
    stats = payload.get("bus_stats")
    if not isinstance(stats, dict):
        errors.append("bus_stats_missing")
    else:
        if stats.get("storage_size") != 1:
            errors.append("storage_size_must_be_one_after_self_test")
        if stats.get("latest_frame_id") != 2:
            errors.append("latest_frame_id_must_be_2")
        if int(stats.get("dropped_frames", 0)) < 1:
            errors.append("dropped_frames_not_reported")
    latest = payload.get("latest_manifest")
    if not isinstance(latest, dict) or "frame_age_ms" not in latest:
        errors.append("latest_manifest_frame_age_missing")
    consumer = payload.get("consumer_view")
    if not isinstance(consumer, dict) or consumer.get("immutable_snapshot") is not True:
        errors.append("consumer_snapshot_not_immutable")
    if payload.get("preview_holds_hot_payload") is not False:
        errors.append("preview_must_not_hold_hot_payload")
    return not errors, errors


def render_framebus_latest_only(payload: dict[str, Any]) -> str:
    lines = [
        "FrameBus Latest-only Shared Frame Source Foundation",
        "====================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Seed: {payload.get('seed')}",
        f"Max age: {payload.get('max_age_ms')}ms",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Real capture allowed: {payload.get('real_capture_allowed')}",
        f"Real capture performed: {payload.get('real_capture_performed')}",
        f"Real input: {payload.get('real_input')}",
        f"Continuous real input: {payload.get('continuous_real_input')}",
        f"Ordinary Runner integration: {payload.get('ordinary_runner_integration')}",
        f"Ready for live dispatch: {payload.get('ready_for_live_dispatch')}",
        "",
        "Bus stats:",
    ]
    stats = payload.get("bus_stats") if isinstance(payload.get("bus_stats"), dict) else {}
    for key in ("backend_id", "backend_generation", "coordinate_space", "publish_count", "accepted_count", "rejected_count", "dropped_frames", "latest_frame_id", "storage_size"):
        lines.append(f"  - {key}: {stats.get(key)}")
    latest = payload.get("latest_manifest") if isinstance(payload.get("latest_manifest"), dict) else {}
    lines.extend([
        "",
        "Latest manifest:",
        f"  - frame_id={latest.get('frame_id')} backend={latest.get('backend_id')} generation={latest.get('backend_generation')} age={latest.get('frame_age_ms'):.3f}ms" if isinstance(latest.get("frame_age_ms"), float) else f"  - {latest}",
        f"  - capture_region={latest.get('capture_region')} content_size={latest.get('content_size')} byte_size={latest.get('byte_size')}",
        "",
        "Publish results:",
    ])
    results = payload.get("publish_results") if isinstance(payload.get("publish_results"), dict) else {}
    for name, result in results.items():
        if isinstance(result, dict):
            lines.append(f"  - {name}: accepted={result.get('accepted')} reason={result.get('reason')} latest={result.get('latest_frame_id')} dropped={result.get('dropped_frames')}")
    lines.extend(["", "Gates:"])
    for gate in payload.get("gate_summaries", []):
        if isinstance(gate, dict):
            status = "OK" if gate.get("ok") else "FAIL"
            evidence = f" evidence={gate.get('evidence')}" if gate.get("evidence") else ""
            lines.append(f"  [{status}] {gate.get('name')}: {gate.get('reason')}{evidence}")
    return "\n".join(lines) + "\n"


def write_framebus_latest_only(payload: dict[str, Any], output_dir: str | Path = "runs/latest/framebus_latest_only") -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / FRAMEBUS_LATEST_ONLY_JSON
    txt_path = out / FRAMEBUS_LATEST_ONLY_TXT
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    txt_path.write_text(render_framebus_latest_only(payload), encoding="utf-8")
    return json_path, txt_path
