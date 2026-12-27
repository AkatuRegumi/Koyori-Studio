from __future__ import annotations

import inspect
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Protocol

from automation_studio.gpu_frame_contract import GpuSurfaceDescriptor

NATIVE_GPU_COLOR_OBSERVER_CONTRACT = "native_gpu_color_region_scalar_reduction_v0_2"
NATIVE_GPU_MULTI_INSTANCE_OBSERVER_CONTRACT = "adaptive_gpu_roi_component_extraction_v0_1"
NATIVE_GPU_COLOR_OBSERVER_CORE_CONTRACT = "native_gpu_color_observer_core_v0_2"
NATIVE_GPU_COLOR_OBSERVER_TYPES = frozenset({"rgb_color_region", "rgb_region_coverage"})
NATIVE_GPU_REDUCTION_ELEMENT_COUNT = 9
NATIVE_GPU_REDUCTION_READBACK_BYTES = 36
NATIVE_GPU_REQUIRED_CAPABILITIES = (
    "gpu_color_region_observer",
    "gpu_region_coverage_observer",
    "gpu_roi_preprocess",
    "scalar_reduction_readback_only",
    "backend_neutral_gpu_observer",
    "gpu_observer_timing_opt_in",
)


class NativeGpuObserverErrorFactory(Protocol):
    def __call__(self, code: str, detail: str) -> BaseException: ...


@dataclass(frozen=True)
class NativeGpuObserverDispatchContext:
    protocol: str
    host_session_id: str
    capabilities: Mapping[str, Any]
    transport: Any
    error_factory: NativeGpuObserverErrorFactory
    require_ok: Callable[[Mapping[str, Any]], dict[str, Any]]


def _raise(error_factory: NativeGpuObserverErrorFactory, code: str, detail: str) -> None:
    raise error_factory(code, detail)


def _accepts_collect_timing(callback: Any) -> bool:
    try:
        parameters = inspect.signature(callback).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(
        parameter.name == "collect_timing"
        or parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters
    )


def required_capability_for_observer(observer_type: str) -> str:
    if observer_type == "rgb_color_region":
        return "gpu_color_region_observer"
    if observer_type == "rgb_region_coverage":
        return "gpu_region_coverage_observer"
    raise ValueError(f"unsupported native GPU observer type: {observer_type}")


def validate_native_gpu_observer_capabilities(
    capabilities: Mapping[str, Any],
    *,
    observer_type: str,
    error_factory: NativeGpuObserverErrorFactory,
) -> None:
    try:
        required = required_capability_for_observer(observer_type)
    except ValueError as exc:
        _raise(error_factory, "NATIVE_GPU_OBSERVER_TYPE_UNSUPPORTED", str(exc))
    for capability in (
        required,
        "gpu_roi_preprocess",
        "scalar_reduction_readback_only",
        "backend_neutral_gpu_observer",
        "gpu_observer_timing_opt_in",
    ):
        if capabilities.get(capability) is not True:
            _raise(
                error_factory,
                "NATIVE_CAPTURE_HOST_CAPABILITY_MISMATCH",
                f"native host does not advertise {capability}",
            )
    core_contract = str(capabilities.get("gpu_observer_core_contract", "") or "")
    if core_contract and core_contract != NATIVE_GPU_COLOR_OBSERVER_CORE_CONTRACT:
        _raise(
            error_factory,
            "NATIVE_GPU_OBSERVER_CORE_CONTRACT_MISMATCH",
            f"expected {NATIVE_GPU_COLOR_OBSERVER_CORE_CONTRACT}, got {core_contract!r}",
        )


def request_native_gpu_color_observation(
    context: NativeGpuObserverDispatchContext,
    *,
    surface_token: str,
    observer_type: str,
    target_rgb: tuple[int, int, int],
    tolerance: int,
    region: tuple[int, int, int, int],
    min_pixels: int,
    timeout_ms: float,
    collect_timing: bool = False,
) -> dict[str, Any]:
    if not context.host_session_id:
        _raise(
            context.error_factory,
            "NATIVE_CAPTURE_HOST_SESSION_MISSING",
            "capture session has not completed",
        )
    validate_native_gpu_observer_capabilities(
        context.capabilities,
        observer_type=observer_type,
        error_factory=context.error_factory,
    )
    token = str(surface_token or "")
    if not token:
        _raise(
            context.error_factory,
            "NATIVE_GPU_OBSERVER_SURFACE_TOKEN_MISSING",
            "leased GPU surface token is empty",
        )
    x, y, width, height = (int(value) for value in region)
    if width <= 0 or height <= 0:
        _raise(
            context.error_factory,
            "NATIVE_GPU_OBSERVER_REGION_EMPTY",
            f"region must be non-empty, got {(x, y, width, height)!r}",
        )
    tr, tg, tb = (max(0, min(255, int(value))) for value in target_rgb)
    response = context.require_ok(
        context.transport.request(
            {
                "command": "observe_color_region",
                "protocol": context.protocol,
                "host_session_id": context.host_session_id,
                "surface_token": token,
                "observer_type": observer_type,
                "region_x": x,
                "region_y": y,
                "region_width": width,
                "region_height": height,
                "target_r": tr,
                "target_g": tg,
                "target_b": tb,
                "tolerance": max(0, int(tolerance)),
                "min_pixels": max(1, int(min_pixels)),
                "collect_timing": bool(collect_timing),
            },
            timeout_ms=max(100.0, float(timeout_ms)),
        )
    )
    if str(response.get("host_session_id", "") or "") != context.host_session_id:
        _raise(
            context.error_factory,
            "NATIVE_GPU_OBSERVER_SESSION_ID_MISMATCH",
            "GPU observer response session does not match the active capture session",
        )
    if str(response.get("surface_token", "") or "") != token:
        _raise(
            context.error_factory,
            "NATIVE_GPU_OBSERVER_SURFACE_MISMATCH",
            "GPU observer response surface token does not match the leased frame",
        )
    if response.get("whole_frame_cpu_readback") is not False:
        _raise(
            context.error_factory,
            "NATIVE_GPU_OBSERVER_CPU_READBACK_UNPROVEN",
            "GPU observer must explicitly report whole_frame_cpu_readback=false",
        )
    if bool(response.get("native_pointer_exposed", False)):
        _raise(
            context.error_factory,
            "NATIVE_GPU_OBSERVER_POINTER_EXPOSURE_FORBIDDEN",
            "native GPU pointers must not cross the host protocol",
        )
    if bool(response.get("gpu_roi_executed", False)) is not True:
        _raise(
            context.error_factory,
            "NATIVE_GPU_OBSERVER_ROI_EXECUTION_UNPROVEN",
            "native host did not prove bounded GPU ROI execution",
        )
    readback_bytes = int(response.get("result_readback_bytes", -1) or 0)
    if readback_bytes != NATIVE_GPU_REDUCTION_READBACK_BYTES:
        _raise(
            context.error_factory,
            "NATIVE_GPU_OBSERVER_READBACK_BUDGET_MISMATCH",
            f"expected {NATIVE_GPU_REDUCTION_READBACK_BYTES} bytes, got {readback_bytes}",
        )
    return response



NATIVE_GPU_COLOR_OBSERVER_BATCH_CONTRACT = "native_gpu_color_observer_batch_single_surface_sync_v0_1"


def request_native_gpu_color_observations_batch(
    context: NativeGpuObserverDispatchContext,
    *,
    surface_token: str,
    requests: list[Mapping[str, Any]],
    timeout_ms: float,
    collect_timing: bool = False,
) -> list[dict[str, Any]]:
    if not context.host_session_id:
        _raise(context.error_factory, "NATIVE_CAPTURE_HOST_SESSION_MISSING", "capture session has not completed")
    if context.capabilities.get("gpu_color_observer_batch") is not True:
        _raise(
            context.error_factory,
            "NATIVE_CAPTURE_HOST_CAPABILITY_MISMATCH",
            "native host does not advertise gpu_color_observer_batch",
        )
    token = str(surface_token or "")
    if not token:
        _raise(context.error_factory, "NATIVE_GPU_OBSERVER_SURFACE_TOKEN_MISSING", "leased GPU surface token is empty")
    if not requests or len(requests) > 512:
        _raise(context.error_factory, "NATIVE_GPU_OBSERVER_BATCH_SIZE_INVALID", f"batch size must be within [1, 512], got {len(requests)}")
    serialized: list[dict[str, Any]] = []
    for index, raw in enumerate(requests):
        observer_type = str(raw.get("observer_type", "") or "")
        validate_native_gpu_observer_capabilities(
            context.capabilities, observer_type=observer_type, error_factory=context.error_factory
        )
        region = tuple(int(value) for value in raw.get("region", (0, 0, 0, 0)))
        if len(region) != 4 or region[2] <= 0 or region[3] <= 0:
            _raise(context.error_factory, "NATIVE_GPU_OBSERVER_REGION_EMPTY", f"batch request {index} region invalid: {region!r}")
        target = tuple(max(0, min(255, int(value))) for value in raw.get("target_rgb", (0, 0, 0)))
        if len(target) != 3:
            _raise(context.error_factory, "NATIVE_GPU_OBSERVER_TARGET_RGB_INVALID", f"batch request {index} target_rgb invalid")
        serialized.append({
            "observer_type": observer_type,
            "region_x": region[0],
            "region_y": region[1],
            "region_width": region[2],
            "region_height": region[3],
            "target_r": target[0],
            "target_g": target[1],
            "target_b": target[2],
            "tolerance": max(0, int(raw.get("tolerance", 12) or 0)),
            "min_pixels": max(1, int(raw.get("min_pixels", 1) or 1)),
        })
    response = context.require_ok(context.transport.request({
        "command": "observe_color_regions_batch",
        "protocol": context.protocol,
        "host_session_id": context.host_session_id,
        "surface_token": token,
        "requests": serialized,
        "collect_timing": bool(collect_timing),
    }, timeout_ms=max(100.0, float(timeout_ms))))
    if str(response.get("host_session_id", "") or "") != context.host_session_id:
        _raise(context.error_factory, "NATIVE_GPU_OBSERVER_SESSION_ID_MISMATCH", "GPU observer batch response session mismatch")
    if str(response.get("surface_token", "") or "") != token:
        _raise(context.error_factory, "NATIVE_GPU_OBSERVER_SURFACE_MISMATCH", "GPU observer batch response surface mismatch")
    if response.get("whole_frame_cpu_readback") is not False or bool(response.get("native_pointer_exposed", False)):
        _raise(context.error_factory, "NATIVE_GPU_OBSERVER_BATCH_SAFETY_UNPROVEN", "batch must remain GPU-only and opaque")
    if response.get("single_surface_sync_lease") is not True:
        _raise(context.error_factory, "NATIVE_GPU_OBSERVER_BATCH_SYNC_UNPROVEN", "batch did not prove one surface sync lease")
    raw_results = list(response.get("results", []) or [])
    if len(raw_results) != len(serialized):
        _raise(context.error_factory, "NATIVE_GPU_OBSERVER_BATCH_RESULT_COUNT_MISMATCH", f"expected {len(serialized)}, got {len(raw_results)}")
    results: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_results):
        result = dict(raw or {})
        if int(result.get("request_index", -1)) != index:
            _raise(context.error_factory, "NATIVE_GPU_OBSERVER_BATCH_ORDER_MISMATCH", f"expected request_index={index}")
        if int(result.get("result_readback_bytes", -1) or 0) != NATIVE_GPU_REDUCTION_READBACK_BYTES:
            _raise(context.error_factory, "NATIVE_GPU_OBSERVER_READBACK_BUDGET_MISMATCH", f"batch result {index} readback mismatch")
        result.update({
            "ok": True,
            "host_session_id": context.host_session_id,
            "surface_token": token,
            "whole_frame_cpu_readback": False,
            "gpu_roi_executed": True,
            "native_pointer_exposed": False,
            "batch_contract": NATIVE_GPU_COLOR_OBSERVER_BATCH_CONTRACT,
        })
        results.append(result)
    return results


def _response_bbox(response: Mapping[str, Any]) -> tuple[int, int, int, int] | None:
    if response.get("matched") is not True or response.get("bbox_present") is not True:
        return None
    bbox = (
        int(response.get("bbox_x", 0) or 0),
        int(response.get("bbox_y", 0) or 0),
        max(0, int(response.get("bbox_width", 0) or 0)),
        max(0, int(response.get("bbox_height", 0) or 0)),
    )
    return bbox if bbox[2] > 0 and bbox[3] > 0 else None


def _split_bbox(bbox: tuple[int, int, int, int]) -> tuple[tuple[int, int, int, int], ...]:
    x, y, width, height = bbox
    if width <= 1 and height <= 1:
        return ()
    if width >= height and width > 1:
        first_width = width // 2
        return (
            (x, y, first_width, height),
            (x + first_width, y, width - first_width, height),
        )
    first_height = height // 2
    return (
        (x, y, width, first_height),
        (x, y + first_height, width, height - first_height),
    )


def _boxes_connected(
    left: tuple[int, int, int, int],
    right: tuple[int, int, int, int],
    *,
    gap: int,
    connectivity: int,
) -> bool:
    lx, ly, lw, lh = left
    rx, ry, rw, rh = right
    l_right = lx + lw - 1
    l_bottom = ly + lh - 1
    r_right = rx + rw - 1
    r_bottom = ry + rh - 1
    horizontal_gap = max(0, max(lx, rx) - min(l_right, r_right) - 1)
    vertical_gap = max(0, max(ly, ry) - min(l_bottom, r_bottom) - 1)
    if connectivity == 4:
        horizontal_overlap = min(l_right, r_right) >= max(lx, rx)
        vertical_overlap = min(l_bottom, r_bottom) >= max(ly, ry)
        return (
            horizontal_overlap and vertical_gap <= gap
        ) or (
            vertical_overlap and horizontal_gap <= gap
        ) or (
            horizontal_gap == 0 and vertical_gap == 0
        )
    return horizontal_gap <= gap and vertical_gap <= gap


def _merge_gpu_component_fragments(
    fragments: list[dict[str, Any]],
    *,
    gap: int,
    connectivity: int,
) -> list[dict[str, Any]]:
    pending = [dict(item) for item in fragments]
    merged: list[dict[str, Any]] = []
    while pending:
        group = [pending.pop(0)]
        changed = True
        while changed:
            changed = False
            for candidate in list(pending):
                if any(
                    _boxes_connected(
                        tuple(member["bbox"]),
                        tuple(candidate["bbox"]),
                        gap=gap,
                        connectivity=connectivity,
                    )
                    for member in group
                ):
                    pending.remove(candidate)
                    group.append(candidate)
                    changed = True
        count = sum(max(0, int(item.get("match_count", 0) or 0)) for item in group)
        x0 = min(int(item["bbox"][0]) for item in group)
        y0 = min(int(item["bbox"][1]) for item in group)
        x1 = max(int(item["bbox"][0]) + int(item["bbox"][2]) for item in group)
        y1 = max(int(item["bbox"][1]) + int(item["bbox"][3]) for item in group)
        if count > 0:
            point_x = sum(float(item["point_x"]) * int(item["match_count"]) for item in group) / count
            point_y = sum(float(item["point_y"]) * int(item["match_count"]) for item in group) / count
            confidence = sum(float(item.get("confidence", 0.0)) * int(item["match_count"]) for item in group) / count
        else:
            point_x = x0 + (x1 - x0 - 1) / 2.0
            point_y = y0 + (y1 - y0 - 1) / 2.0
            confidence = 0.0
        merged.append({
            "bbox": (x0, y0, x1 - x0, y1 - y0),
            "point_x": point_x,
            "point_y": point_y,
            "match_count": count,
            "confidence": max(0.0, min(1.0, confidence)),
        })
    return sorted(merged, key=lambda item: (item["bbox"][1], item["bbox"][0], -item["match_count"]))


def _dispatch_multi_instance_gpu_color(
    *,
    client: Any,
    surface_token: str,
    observer_type: str,
    target_rgb: tuple[int, int, int],
    tolerance: int,
    root_region: tuple[int, int, int, int],
    current_host_frame_id: int,
    command_timeout_ms: float,
    params: Mapping[str, Any],
    collect_timing: bool = False,
) -> dict[str, Any]:
    max_queries = max(1, min(512, int(params.get("component_max_queries", 96) or 96)))
    max_depth = max(1, min(16, int(params.get("component_max_depth", 10) or 10)))
    max_instances = max(1, min(256, int(params.get("component_max_instances", 64) or 64)))
    min_component_pixels = max(1, int(params.get("component_min_pixels", params.get("min_pixels", 1)) or 1))
    raw_density = params.get("component_density_threshold")
    density_threshold = max(0.05, min(1.0, 0.65 if raw_density is None or raw_density == "" else float(raw_density)))
    raw_merge_gap = params.get("component_merge_gap_px")
    merge_gap = max(0, min(8, 1 if raw_merge_gap is None or raw_merge_gap == "" else int(raw_merge_gap)))
    connectivity = 8 if int(params.get("component_connectivity", 8) or 8) == 8 else 4
    deadline = time.perf_counter() + max(0.1, float(command_timeout_ms) / 1000.0)
    query_count = 0
    timing_totals: dict[str, float] | None = {} if collect_timing else None
    root_response: dict[str, Any] | None = None
    fragments: list[dict[str, Any]] = []
    stack: list[tuple[tuple[int, int, int, int], int]] = [(root_region, 0)]

    while stack:
        if query_count >= max_queries:
            raise client.error_type(
                "NATIVE_GPU_COMPONENT_QUERY_BUDGET_EXHAUSTED",
                f"component extraction exceeded {max_queries} bounded ROI queries",
            )
        remaining_ms = (deadline - time.perf_counter()) * 1000.0
        if remaining_ms < 100.0:
            raise client.error_type(
                "NATIVE_GPU_COMPONENT_DEADLINE_EXCEEDED",
                "component extraction exceeded its bounded command deadline",
            )
        region, depth = stack.pop()
        request_kwargs = {
            "surface_token": surface_token,
            "observer_type": observer_type,
            "target_rgb": target_rgb,
            "tolerance": tolerance,
            "region": region,
            "min_pixels": 1,
            "timeout_ms": remaining_ms,
        }
        if _accepts_collect_timing(client.observe_color_region):
            request_kwargs["collect_timing"] = collect_timing
        response = client.observe_color_region(**request_kwargs)
        query_count += 1
        if int(response.get("frame_id", 0) or 0) != int(current_host_frame_id):
            raise client.error_type(
                "NATIVE_GPU_OBSERVER_FRAME_MISMATCH",
                "GPU component query does not belong to the leased host frame",
            )
        if root_response is None:
            root_response = dict(response)
        if timing_totals is not None:
            for key, value in dict(response.get("timing_ms", {}) or {}).items():
                try:
                    timing_totals[str(key)] = timing_totals.get(str(key), 0.0) + float(value or 0.0)
                except (TypeError, ValueError):
                    continue
        bbox = _response_bbox(response)
        if bbox is None:
            continue
        match_count = max(0, int(response.get("match_count", 0) or 0))
        bbox_area = max(1, bbox[2] * bbox[3])
        density = float(match_count) / float(bbox_area)
        can_split = bool(_split_bbox(bbox))
        if density >= density_threshold or not can_split:
            fragments.append({
                "bbox": bbox,
                "point_x": float(response.get("point_x", bbox[0] + (bbox[2] - 1) / 2.0) or 0.0),
                "point_y": float(response.get("point_y", bbox[1] + (bbox[3] - 1) / 2.0) or 0.0),
                "match_count": match_count,
                "confidence": float(response.get("confidence", 0.0) or 0.0),
            })
            continue
        if depth >= max_depth:
            raise client.error_type(
                "NATIVE_GPU_COMPONENT_DEPTH_BUDGET_EXHAUSTED",
                f"component extraction remained ambiguous at bounded depth {max_depth}",
            )
        children = _split_bbox(bbox)
        # LIFO stack: push reverse so deterministic top/left child executes first.
        for child in reversed(children):
            stack.append((child, depth + 1))

    if root_response is None:
        raise client.error_type(
            "NATIVE_GPU_COMPONENT_ROOT_QUERY_MISSING",
            "component extraction produced no root GPU observation",
        )
    merged = _merge_gpu_component_fragments(
        fragments,
        gap=merge_gap,
        connectivity=connectivity,
    )
    merged = [item for item in merged if int(item["match_count"]) >= min_component_pixels]
    if len(merged) > max_instances:
        raise client.error_type(
            "NATIVE_GPU_COMPONENT_INSTANCE_BUDGET_EXHAUSTED",
            f"component extraction produced {len(merged)} instances, limit is {max_instances}",
        )
    instances: list[dict[str, Any]] = []
    for index, item in enumerate(merged):
        x, y, width, height = item["bbox"]
        instances.append({
            "instance_id": f"component_{x}_{y}_{width}_{height}_{int(item.get('match_count', 0) or 0)}",
            "point_x": float(item["point_x"]),
            "point_y": float(item["point_y"]),
            "bbox_x": int(x),
            "bbox_y": int(y),
            "bbox_width": int(width),
            "bbox_height": int(height),
            "match_count": int(item["match_count"]),
            "confidence": float(item["confidence"]),
            "reason": "gpu_component",
        })
    result = dict(root_response)
    first = instances[0] if instances else None
    result.update({
        "ok": True,
        "matched": bool(instances),
        "point_present": bool(first),
        "bbox_present": bool(first),
        "point_x": (first["point_x"] if first else 0.0),
        "point_y": (first["point_y"] if first else 0.0),
        "bbox_x": (first["bbox_x"] if first else 0),
        "bbox_y": (first["bbox_y"] if first else 0),
        "bbox_width": (first["bbox_width"] if first else 0),
        "bbox_height": (first["bbox_height"] if first else 0),
        "match_count": (first["match_count"] if first else 0),
        "aggregate_match_count": max(0, int(root_response.get("match_count", 0) or 0)),
        "confidence": (first["confidence"] if first else 0.0),
        "reason": "gpu_multi_instance_matched" if instances else "gpu_multi_instance_missing",
        "instances": instances,
        "instance_count": len(instances),
        "component_extraction_complete": True,
        "component_query_count": query_count,
        "component_fragment_count": len(fragments),
        "component_extraction_mode": NATIVE_GPU_MULTI_INSTANCE_OBSERVER_CONTRACT,
        "result_readback_bytes": query_count * NATIVE_GPU_REDUCTION_READBACK_BYTES,
        "whole_frame_cpu_readback": False,
        "gpu_roi_executed": True,
        "native_pointer_exposed": False,
    })
    if timing_totals is not None:
        result["timing_ms"] = timing_totals
    return result

def dispatch_provider_gpu_color_batch(
    *,
    client: Any,
    frame: Any,
    profile_regions: list[tuple[Any, tuple[int, int, int, int] | None]],
    current_surface_token: str,
    current_host_frame_id: int,
    command_timeout_ms: float,
    collect_timing: bool = False,
) -> list[dict[str, Any]]:
    """Evaluate compatible GPU color observers through bounded batch waves.

    One host request acquires one keyed-mutex lease for every wave. Multi-instance
    component extraction remains bounded per authored observer profile, but ROI
    queries from independent observers are coalesced without changing observer
    semantics or introducing provider-side behavior policy.
    """
    surface: GpuSurfaceDescriptor | None = getattr(frame, "gpu_surface", None)
    payload = getattr(frame, "payload", getattr(frame, "data", b""))
    if surface is None or bool(payload):
        raise client.error_type("NATIVE_GPU_OBSERVER_FRAME_INVALID", "GPU-only FrameLease required")
    surface.validate()
    if surface.native_host_session_id != client.host_session_id:
        raise client.error_type("NATIVE_GPU_OBSERVER_SESSION_ID_MISMATCH", "leased surface belongs to a different native host session")
    if surface.surface_token != str(current_surface_token or ""):
        raise client.error_type("NATIVE_GPU_OBSERVER_SURFACE_NOT_CURRENT", "only the currently leased latest surface may be observed")
    if not profile_regions:
        return []
    batch_method = getattr(client, "observe_color_regions_batch", None)
    raw_capabilities = getattr(client, "capabilities", None)
    batch_capability_missing = (
        isinstance(raw_capabilities, Mapping)
        and raw_capabilities.get("gpu_color_observer_batch") is not True
    )
    if not callable(batch_method) or batch_capability_missing:
        fallback_reason = (
            "native_host_capability_missing"
            if batch_capability_missing
            else "batch_method_unavailable"
        )
        results = [
            dispatch_provider_gpu_color(
                client=client,
                frame=frame,
                profile=profile,
                native_region=native_region,
                current_surface_token=current_surface_token,
                current_host_frame_id=current_host_frame_id,
                command_timeout_ms=command_timeout_ms,
                collect_timing=collect_timing,
            )
            for profile, native_region in profile_regions
        ]
        for result in results:
            result["execution_backend"] = "native_gpu"
            result["gpu_dispatch_mode"] = "sequential_compat"
            result["batch_fallback_reason"] = fallback_reason
            result["batch_capability_advertised"] = False
            result["batch_observer_count"] = 0
            result["batch_round_count"] = 0
            result["batch_total_query_count"] = 0
        return results

    content_size = getattr(frame, "content_size", None)
    if not isinstance(content_size, (list, tuple)) or len(content_size) != 2:
        content_size = (getattr(frame, "width", 0), getattr(frame, "height", 0))
    content_width, content_height = (int(value) for value in content_size)
    deadline = time.perf_counter() + max(0.1, float(command_timeout_ms) / 1000.0)
    jobs: list[dict[str, Any]] = []
    for order, (profile, native_region) in enumerate(profile_regions):
        observer_type = str(getattr(profile, "observer_type", "") or "")
        params = dict(getattr(profile, "params", {}) or {})
        if native_region is None:
            if observer_type == "rgb_region_coverage":
                region_value = dict(params.get("sample_region", {}) or {})
                left = max(0, min(content_width, int(region_value.get("x", 0) or 0)))
                top = max(0, min(content_height, int(region_value.get("y", 0) or 0)))
                right = max(left, min(content_width, left + int(region_value.get("width", 1) or 1)))
                bottom = max(top, min(content_height, top + int(region_value.get("height", 1) or 1)))
                native_region = (left, top, right - left, bottom - top)
            else:
                native_region = (0, 0, content_width, content_height)
        target_rgb = tuple(int(value) for value in params.get("target_rgb", (0, 0, 0)))
        multi = observer_type == "rgb_color_region" and bool(params.get("multi_instance", False))
        jobs.append({
            "order": order,
            "profile": profile,
            "observer_type": observer_type,
            "params": params,
            "target_rgb": target_rgb,
            "tolerance": int(params.get("tolerance", 12) or 0),
            "root_region": tuple(int(value) for value in native_region),
            "multi": multi,
            "stack": [(tuple(int(value) for value in native_region), 0)],
            "fragments": [],
            "root_response": None,
            "query_count": 0,
            "round_count": 0,
            "timing_totals": {} if collect_timing else None,
            "max_queries": max(1, min(512, int(params.get("component_max_queries", 96) or 96))) if multi else 1,
            "max_depth": max(1, min(16, int(params.get("component_max_depth", 10) or 10))),
            "max_instances": max(1, min(256, int(params.get("component_max_instances", 64) or 64))),
            "min_component_pixels": max(1, int(params.get("component_min_pixels", params.get("min_pixels", 1)) or 1)),
            "density_threshold": max(0.05, min(1.0, 0.65 if params.get("component_density_threshold") is None or params.get("component_density_threshold") == "" else float(params.get("component_density_threshold")))),
            "merge_gap": max(0, min(8, 1 if params.get("component_merge_gap_px") is None or params.get("component_merge_gap_px") == "" else int(params.get("component_merge_gap_px")))),
            "connectivity": 8 if int(params.get("component_connectivity", 8) or 8) == 8 else 4,
            "done": False,
            "final": None,
        })

    batch_round_count = 0
    batch_host_roundtrip_ms = 0.0
    max_batch_queries = 128
    while any(not job["done"] for job in jobs):
        remaining_ms = (deadline - time.perf_counter()) * 1000.0
        if remaining_ms < 100.0:
            raise client.error_type("NATIVE_GPU_COMPONENT_DEADLINE_EXCEEDED", "batched component extraction exceeded its command deadline")
        wave: list[tuple[dict[str, Any], tuple[int, int, int, int], int]] = []
        # Round-robin one pending region per job, then continue filling. This
        # prevents one dense observer from monopolising the batch.
        while len(wave) < max_batch_queries:
            progressed = False
            for job in jobs:
                if job["done"] or not job["stack"]:
                    continue
                if job["query_count"] >= job["max_queries"]:
                    raise client.error_type(
                        "NATIVE_GPU_COMPONENT_QUERY_BUDGET_EXHAUSTED",
                        f"observer {getattr(job['profile'], 'observer_id', job['order'])} exceeded {job['max_queries']} ROI queries",
                    )
                region, depth = job["stack"].pop()
                wave.append((job, region, depth))
                progressed = True
                if len(wave) >= max_batch_queries:
                    break
            if not progressed:
                break
        if not wave:
            for job in jobs:
                if not job["done"] and not job["stack"]:
                    job["done"] = True
            continue
        requests = [{
            "observer_type": job["observer_type"],
            "target_rgb": job["target_rgb"],
            "tolerance": job["tolerance"],
            "region": region,
            "min_pixels": 1 if job["multi"] else max(1, int(job["params"].get("min_pixels", 1) or 1)),
        } for job, region, _depth in wave]
        started = time.perf_counter() if collect_timing else 0.0
        batch_kwargs = {
            "surface_token": surface.surface_token,
            "requests": requests,
            "timeout_ms": remaining_ms,
        }
        if _accepts_collect_timing(client.observe_color_regions_batch):
            batch_kwargs["collect_timing"] = collect_timing
        responses = client.observe_color_regions_batch(**batch_kwargs)
        if collect_timing:
            batch_host_roundtrip_ms += (time.perf_counter() - started) * 1000.0
        batch_round_count += 1
        if len(responses) != len(wave):
            raise client.error_type("NATIVE_GPU_OBSERVER_BATCH_RESULT_COUNT_MISMATCH", "batch wave result count mismatch")
        for (job, _region, depth), response in zip(wave, responses):
            job["query_count"] += 1
            job["round_count"] += 1
            if int(response.get("frame_id", 0) or 0) != int(current_host_frame_id):
                raise client.error_type("NATIVE_GPU_OBSERVER_FRAME_MISMATCH", "GPU batch query does not belong to leased frame")
            if job["root_response"] is None:
                job["root_response"] = dict(response)
            if job["timing_totals"] is not None:
                for key, value in dict(response.get("timing_ms", {}) or {}).items():
                    try:
                        job["timing_totals"][str(key)] = job["timing_totals"].get(str(key), 0.0) + float(value or 0.0)
                    except (TypeError, ValueError):
                        continue
            if not job["multi"]:
                job["final"] = dict(response)
                job["done"] = True
                job["stack"].clear()
                continue
            bbox = _response_bbox(response)
            if bbox is None:
                if not job["stack"]:
                    job["done"] = True
                continue
            match_count = max(0, int(response.get("match_count", 0) or 0))
            bbox_area = max(1, bbox[2] * bbox[3])
            density = float(match_count) / float(bbox_area)
            children = _split_bbox(bbox)
            if density >= job["density_threshold"] or not children:
                job["fragments"].append({
                    "bbox": bbox,
                    "point_x": float(response.get("point_x", bbox[0] + (bbox[2] - 1) / 2.0) or 0.0),
                    "point_y": float(response.get("point_y", bbox[1] + (bbox[3] - 1) / 2.0) or 0.0),
                    "match_count": match_count,
                    "confidence": float(response.get("confidence", 0.0) or 0.0),
                })
                if not job["stack"]:
                    job["done"] = True
                continue
            if depth >= job["max_depth"]:
                raise client.error_type(
                    "NATIVE_GPU_COMPONENT_DEPTH_BUDGET_EXHAUSTED",
                    f"observer {getattr(job['profile'], 'observer_id', job['order'])} remained ambiguous at depth {job['max_depth']}",
                )
            for child in reversed(children):
                job["stack"].append((child, depth + 1))
        for job in jobs:
            if not job["done"] and not job["stack"]:
                job["done"] = True

    results: list[dict[str, Any]] = []
    total_queries = sum(int(job["query_count"]) for job in jobs)
    for job in sorted(jobs, key=lambda item: item["order"]):
        if not job["multi"]:
            result = dict(job["final"] or job["root_response"] or {})
        else:
            root_response = dict(job["root_response"] or {})
            merged = _merge_gpu_component_fragments(
                list(job["fragments"]), gap=job["merge_gap"], connectivity=job["connectivity"]
            )
            merged = [item for item in merged if int(item["match_count"]) >= job["min_component_pixels"]]
            if len(merged) > job["max_instances"]:
                raise client.error_type(
                    "NATIVE_GPU_COMPONENT_INSTANCE_BUDGET_EXHAUSTED",
                    f"observer {getattr(job['profile'], 'observer_id', job['order'])} produced {len(merged)} instances",
                )
            instances = []
            for item in merged:
                x, y, width, height = item["bbox"]
                instances.append({
                    "instance_id": f"component_{x}_{y}_{width}_{height}_{int(item.get('match_count', 0) or 0)}",
                    "point_x": float(item["point_x"]), "point_y": float(item["point_y"]),
                    "bbox_x": int(x), "bbox_y": int(y), "bbox_width": int(width), "bbox_height": int(height),
                    "match_count": int(item["match_count"]), "confidence": float(item["confidence"]),
                    "reason": "gpu_component",
                })
            first = instances[0] if instances else None
            result = dict(root_response)
            result.update({
                "ok": True, "matched": bool(instances), "point_present": bool(first), "bbox_present": bool(first),
                "point_x": first["point_x"] if first else 0.0, "point_y": first["point_y"] if first else 0.0,
                "bbox_x": first["bbox_x"] if first else 0, "bbox_y": first["bbox_y"] if first else 0,
                "bbox_width": first["bbox_width"] if first else 0, "bbox_height": first["bbox_height"] if first else 0,
                "match_count": first["match_count"] if first else 0,
                "aggregate_match_count": max(0, int(root_response.get("match_count", 0) or 0)),
                "confidence": first["confidence"] if first else 0.0,
                "reason": "gpu_multi_instance_matched" if instances else "gpu_multi_instance_missing",
                "instances": instances, "instance_count": len(instances),
                "component_extraction_complete": True,
                "component_query_count": int(job["query_count"]),
                "component_fragment_count": len(job["fragments"]),
                "component_extraction_mode": NATIVE_GPU_MULTI_INSTANCE_OBSERVER_CONTRACT,
                "result_readback_bytes": int(job["query_count"]) * NATIVE_GPU_REDUCTION_READBACK_BYTES,
                "whole_frame_cpu_readback": False, "gpu_roi_executed": True, "native_pointer_exposed": False,
            })
            if job["timing_totals"] is not None:
                result["timing_ms"] = dict(job["timing_totals"])
        result.update({
            "ok": True,
            "execution_backend": "native_gpu_batch",
            "contract": NATIVE_GPU_COLOR_OBSERVER_BATCH_CONTRACT,
            "gpu_roi_executed": True,
            "whole_frame_cpu_readback": False,
            "batch_observer_count": len(jobs),
            "batch_round_count": batch_round_count,
            "batch_total_query_count": total_queries,
        })
        if collect_timing:
            timing = dict(result.get("timing_ms", {}) or {})
            timing.update({
                "gpu_batch_host_roundtrip_total_ms": batch_host_roundtrip_ms,
                "gpu_batch_host_roundtrip_share_ms": batch_host_roundtrip_ms * (float(job["query_count"]) / max(1.0, float(total_queries))),
                "gpu_batch_round_count": float(batch_round_count),
                "gpu_batch_total_query_count": float(total_queries),
            })
            result["timing_ms"] = timing
        else:
            result.pop("timing_ms", None)
        results.append(result)
    return results

def dispatch_provider_gpu_color(
    *,
    client: Any,
    frame: Any,
    profile: Any,
    native_region: tuple[int, int, int, int] | None,
    current_surface_token: str,
    current_host_frame_id: int,
    command_timeout_ms: float,
    collect_timing: bool = False,
) -> dict[str, Any]:
    surface: GpuSurfaceDescriptor | None = getattr(frame, "gpu_surface", None)
    payload = getattr(frame, "payload", getattr(frame, "data", b""))
    if surface is None or bool(payload):
        raise client.error_type(
            "NATIVE_GPU_OBSERVER_FRAME_INVALID",
            "GPU-only FrameLease required",
        )
    surface.validate()
    if surface.native_host_session_id != client.host_session_id:
        raise client.error_type(
            "NATIVE_GPU_OBSERVER_SESSION_ID_MISMATCH",
            "leased surface belongs to a different native host session",
        )
    if surface.surface_token != str(current_surface_token or ""):
        raise client.error_type(
            "NATIVE_GPU_OBSERVER_SURFACE_NOT_CURRENT",
            "only the currently leased latest surface may be observed",
        )

    observer_type = str(getattr(profile, "observer_type", "") or "")
    params = dict(getattr(profile, "params", {}) or {})
    content_size = getattr(frame, "content_size", None)
    if not isinstance(content_size, (list, tuple)) or len(content_size) != 2:
        content_size = (getattr(frame, "width", 0), getattr(frame, "height", 0))
    content_width, content_height = (int(value) for value in content_size)
    if native_region is None:
        if observer_type == "rgb_region_coverage":
            region_value = dict(params.get("sample_region", {}) or {})
            left = max(0, min(content_width, int(region_value.get("x", 0) or 0)))
            top = max(0, min(content_height, int(region_value.get("y", 0) or 0)))
            right = max(
                left,
                min(content_width, left + int(region_value.get("width", 1) or 1)),
            )
            bottom = max(
                top,
                min(content_height, top + int(region_value.get("height", 1) or 1)),
            )
            native_region = (left, top, right - left, bottom - top)
        else:
            native_region = (0, 0, content_width, content_height)
    target_rgb = tuple(int(value) for value in params.get("target_rgb", (0, 0, 0)))
    started = time.perf_counter() if collect_timing else 0.0
    if observer_type == "rgb_color_region" and bool(params.get("multi_instance", False)):
        result = _dispatch_multi_instance_gpu_color(
            client=client,
            surface_token=surface.surface_token,
            observer_type=observer_type,
            target_rgb=target_rgb,
            tolerance=int(params.get("tolerance", 12) or 0),
            root_region=native_region,
            current_host_frame_id=int(current_host_frame_id),
            command_timeout_ms=float(command_timeout_ms),
            params=params,
            collect_timing=collect_timing,
        )
    else:
        request_kwargs = {
            "surface_token": surface.surface_token,
            "observer_type": observer_type,
            "target_rgb": target_rgb,
            "tolerance": int(params.get("tolerance", 12) or 0),
            "region": native_region,
            "min_pixels": int(params.get("min_pixels", 1) or 1),
            "timeout_ms": float(command_timeout_ms),
        }
        if _accepts_collect_timing(client.observe_color_region):
            request_kwargs["collect_timing"] = collect_timing
        response = client.observe_color_region(**request_kwargs)
        result = dict(response)
    transport_elapsed_ms = (time.perf_counter() - started) * 1000.0 if collect_timing else 0.0
    if int(result.get("frame_id", 0) or 0) != int(current_host_frame_id):
        raise client.error_type(
            "NATIVE_GPU_OBSERVER_FRAME_MISMATCH",
            "GPU observer result does not belong to the leased host frame",
        )
    if collect_timing:
        timing = dict(result.get("timing_ms", {}) or {})
        timing["gpu_host_roundtrip_ms"] = transport_elapsed_ms
        result["timing_ms"] = timing
    else:
        result.pop("timing_ms", None)
    result["ok"] = True
    result["execution_backend"] = "native_gpu"
    result["contract"] = NATIVE_GPU_COLOR_OBSERVER_CONTRACT
    result["gpu_roi_executed"] = True
    result["whole_frame_cpu_readback"] = False
    return result


__all__ = [
    "NATIVE_GPU_COLOR_OBSERVER_CONTRACT",
    "NATIVE_GPU_COLOR_OBSERVER_CORE_CONTRACT",
    "NATIVE_GPU_COLOR_OBSERVER_BATCH_CONTRACT",
    "NATIVE_GPU_MULTI_INSTANCE_OBSERVER_CONTRACT",
    "NATIVE_GPU_COLOR_OBSERVER_TYPES",
    "NATIVE_GPU_REDUCTION_ELEMENT_COUNT",
    "NATIVE_GPU_REDUCTION_READBACK_BYTES",
    "NATIVE_GPU_REQUIRED_CAPABILITIES",
    "NativeGpuObserverDispatchContext",
    "required_capability_for_observer",
    "validate_native_gpu_observer_capabilities",
    "request_native_gpu_color_observation",
    "request_native_gpu_color_observations_batch",
    "dispatch_provider_gpu_color",
    "dispatch_provider_gpu_color_batch",
]
