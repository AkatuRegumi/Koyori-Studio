from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from automation_studio.gpu_frame_contract import (
    GpuSurfaceDescriptor,
    frame_representation_kind,
)

from .models import RuntimeNode, RuntimePlan


def project_region_to_capture_space(
    region: dict[str, Any], *, capture_space: str,
    frame_origin: tuple[int, int] = (0, 0), client_rect: Any = None,
) -> tuple[int, int, int, int]:
    """Project a saved pixel Region into the authoritative capture space."""
    x, y, width, height = (int(region[key]) for key in ("x", "y", "width", "height"))
    if width <= 0 or height <= 0:
        raise ValueError("CAPTURE_REGION_INVALID_SIZE")
    space = region["coordinate_space"]
    if space == "window":
        space = "window_client"
    if space in {"capture", "region"}:
        return x + frame_origin[0], y + frame_origin[1], width, height
    if space == capture_space:
        return x, y, width, height
    if {space, capture_space} != {"screen", "window_client"}:
        raise ValueError(f"CAPTURE_REGION_SPACE_MISMATCH:{space}:{capture_space}")
    if client_rect is None or client_rect.width <= 0 or client_rect.height <= 0:
        raise ValueError("CAPTURE_REGION_WINDOW_GEOMETRY_REQUIRED")
    if space == "window_client":
        if x < 0 or y < 0 or x + width > client_rect.width or y + height > client_rect.height:
            raise ValueError("CAPTURE_REGION_OUTSIDE_WINDOW_CLIENT")
        return x + client_rect.left, y + client_rect.top, width, height
    return x - client_rect.left, y - client_rect.top, width, height

CAPTURE_PROVIDER_AUDIT_SCHEMA = "capture_provider_audit_v0_1"
CAPTURE_PROVIDER_SPLIT_CONTRACT = "capture_provider_split_headless_frame_contract_v0_1"
HEADLESS_FRAME_SCHEMA = "headless_frame_snapshot_v0_1"
CAPTURE_PROVIDER_FOCUS_SCHEMA = "capture_provider_focus_v0_1"
TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE = "template_match_headless_probe_prototype_v0_1"

RegionXYWH = tuple[int, int, int, int]


class CaptureProviderTransientIdle(RuntimeError):
    """Typed non-fault signal for event-driven providers with no newer frame.

    Idle alone proves neither capture health nor failure. It must not advance source generations,
    publish a synthetic frame, or authorize reuse of a prior ActionTarget.
    """

    def __init__(
        self,
        reason: str = "capture_provider_transient_idle",
        detail: str = "",
        *,
        provider_id: str = "",
        wait_timeout_ms: float = 0.0,
        capture_health: dict[str, Any] | None = None,
    ) -> None:
        self.reason = str(reason or "capture_provider_transient_idle")
        self.detail = str(detail or "")
        self.provider_id = str(provider_id or "")
        self.wait_timeout_ms = max(0.0, float(wait_timeout_ms or 0.0))
        self.capture_health = dict(capture_health or {"status": "UNKNOWN", "fresh_capture": False})
        super().__init__(f"{self.reason}: {self.detail}".rstrip(": "))


@dataclass(frozen=True)
class FrameSnapshot:
    """Pure-data frame contract for future worker-safe capture paths.

    V4.20.1 intentionally does not capture real pixels in worker threads.  This
    dataclass defines the shape later headless providers must return: bytes or
    array-like data plus metadata, without QPixmap/QImage/QObject ownership.
    """

    width: int
    height: int
    pixel_format: str = "bgra8"
    data: bytes = b""
    bytes_per_line: int = 0
    frame_id: int = 0
    timestamp: str = ""
    source: str = ""
    provider_id: str = ""
    coordinate_space: str = "screen"
    region: RegionXYWH | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    gpu_surface: GpuSurfaceDescriptor | None = None
    # Same clock domain as time.monotonic() used by exact-issue output admission.
    # UTC/wall-clock timestamp is diagnostic only and must never be converted
    # into a dispatch freshness fact.
    captured_at_monotonic: float = 0.0

    @property
    def representation_kind(self) -> str:
        return frame_representation_kind(cpu_payload=bytes(self.data or b""), gpu_surface=self.gpu_surface)

    def to_manifest(self, *, include_data: bool = False) -> dict[str, Any]:
        manifest = {
            "schema_version": HEADLESS_FRAME_SCHEMA,
            "width": int(self.width),
            "height": int(self.height),
            "pixel_format": self.pixel_format,
            "bytes_per_line": int(self.bytes_per_line or self.width * 4),
            "frame_id": int(self.frame_id),
            "timestamp": self.timestamp,
            "captured_at_monotonic": float(self.captured_at_monotonic or 0.0),
            "source": self.source,
            "provider_id": self.provider_id,
            "coordinate_space": self.coordinate_space,
            "region": list(self.region) if self.region is not None else None,
            "data_size": len(self.data or b""),
            "data_included": bool(include_data),
            "data": self.data.hex() if include_data else "",
            "metadata": _jsonable(dict(self.metadata or {})),
        }
        if self.gpu_surface is not None:
            manifest.update(
                {
                    "representation_kind": self.representation_kind,
                    "has_cpu_payload": bool(self.data),
                    "has_gpu_surface": True,
                    "gpu_surface": self.gpu_surface.to_manifest(),
                }
            )
        return manifest


class HeadlessCaptureProvider(Protocol):
    """Protocol for future worker-safe frame providers.

    Implementations must avoid QPixmap/QImage/QObject ownership.  Returning a
    FrameSnapshot does not imply the provider is already wired into RuntimePlan;
    V4.20.1 is a boundary contract only.
    """

    provider_id: str
    worker_safe: bool

    def capture_frame(self, request: dict[str, Any]) -> FrameSnapshot:
        ...


@dataclass(frozen=True)
class CaptureProviderDescriptor:
    provider_id: str
    source_aliases: tuple[str, ...]
    provider_kind: str
    current_frame_surface: str
    current_capture_path_worker_safe: bool
    headless_frame_candidate: bool
    proposed_headless_provider: str = ""
    proposed_headless_frame_surface: str = ""
    requires_qt_gui_thread: bool = False
    requires_qpixmap_preview: bool = False
    requires_window_binding: bool = False
    occlusion_risk: str = ""
    boundary_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(asdict(self))


DEFAULT_CAPTURE_PROVIDER = CaptureProviderDescriptor(
    provider_id="screen_qt",
    source_aliases=("screen", "screen_qt", ""),
    provider_kind="qt_capture_provider",
    current_frame_surface="QPixmap",
    current_capture_path_worker_safe=False,
    headless_frame_candidate=True,
    proposed_headless_provider="screen_mss_headless",
    proposed_headless_frame_surface="FrameSnapshot(bgra8)",
    requires_qt_gui_thread=True,
    requires_qpixmap_preview=True,
    occlusion_risk="visible_screen",
    boundary_note="Current UI path uses QGuiApplication.primaryScreen().grabWindow(0) and QPixmap preview; future worker path should use pure frame bytes.",
)

_PROVIDER_DESCRIPTORS: tuple[CaptureProviderDescriptor, ...] = (
    DEFAULT_CAPTURE_PROVIDER,
    CaptureProviderDescriptor(
        provider_id="screen_mss",
        source_aliases=("screen_mss",),
        provider_kind="screen_capture_provider_qt_adapter",
        current_frame_surface="QPixmap(from MSS BGRA)",
        current_capture_path_worker_safe=False,
        headless_frame_candidate=True,
        proposed_headless_provider="screen_mss_headless",
        proposed_headless_frame_surface="FrameSnapshot(bgra8)",
        requires_qt_gui_thread=True,
        requires_qpixmap_preview=True,
        occlusion_risk="visible_screen",
        boundary_note="MSS can produce raw BGRA data, but the current CaptureService converts it to QImage/QPixmap for Qt preview.",
    ),
    CaptureProviderDescriptor(
        provider_id="bound_mss",
        source_aliases=("bound_mss",),
        provider_kind="bound_window_screen_capture_provider_qt_adapter",
        current_frame_surface="QPixmap(from MSS BGRA)",
        current_capture_path_worker_safe=False,
        headless_frame_candidate=True,
        proposed_headless_provider="bound_mss_headless",
        proposed_headless_frame_surface="FrameSnapshot(bgra8)",
        requires_qt_gui_thread=True,
        requires_qpixmap_preview=True,
        requires_window_binding=True,
        occlusion_risk="visible_screen_occlusion",
        boundary_note="Current bound_mss still returns QPixmap. A future headless provider can keep raw BGRA bytes and window/client metadata.",
    ),
    CaptureProviderDescriptor(
        provider_id="bound_printwindow",
        source_aliases=("bound_printwindow",),
        provider_kind="native_window_capture_provider_qt_adapter",
        current_frame_surface="QPixmap(from Win32 BGRA)",
        current_capture_path_worker_safe=False,
        headless_frame_candidate=True,
        proposed_headless_provider="bound_printwindow_headless",
        proposed_headless_frame_surface="FrameSnapshot(bgra8)",
        requires_qt_gui_thread=True,
        requires_qpixmap_preview=True,
        requires_window_binding=True,
        occlusion_risk="low_when_supported",
        boundary_note="PrintWindow already produces native bytes, but current code converts them into QImage/QPixmap; worker use is deferred until a pure FrameSnapshot adapter exists.",
    ),
    CaptureProviderDescriptor(
        provider_id="bound_client_crop",
        source_aliases=("bound_client", "bound_client_crop"),
        provider_kind="qt_screen_crop_provider",
        current_frame_surface="QPixmap(screen crop)",
        current_capture_path_worker_safe=False,
        headless_frame_candidate=False,
        proposed_headless_provider="",
        proposed_headless_frame_surface="",
        requires_qt_gui_thread=True,
        requires_qpixmap_preview=True,
        requires_window_binding=True,
        occlusion_risk="visible_screen_occlusion",
        boundary_note="This provider crops a Qt screen grab, so it remains a UI-thread capture path.",
    ),
    CaptureProviderDescriptor(
        provider_id="bound_auto",
        source_aliases=("bound", "bound_auto", "auto"),
        provider_kind="policy_capture_provider_qt_adapter",
        current_frame_surface="QPixmap(policy result)",
        current_capture_path_worker_safe=False,
        headless_frame_candidate=False,
        proposed_headless_provider="bound_auto_headless_deferred",
        proposed_headless_frame_surface="FrameSnapshot(policy result)",
        requires_qt_gui_thread=True,
        requires_qpixmap_preview=True,
        requires_window_binding=False,
        occlusion_risk="policy_dependent",
        boundary_note="Auto may choose Qt/MSS/PrintWindow paths depending on window binding; split it only after concrete providers have headless adapters.",
    ),
    CaptureProviderDescriptor(
        provider_id="bound_auto_fast",
        source_aliases=("auto_fast", "bound_auto_fast"),
        provider_kind="policy_capture_provider_qt_adapter",
        current_frame_surface="QPixmap(policy result)",
        current_capture_path_worker_safe=False,
        headless_frame_candidate=False,
        proposed_headless_provider="bound_auto_fast_headless_deferred",
        proposed_headless_frame_surface="FrameSnapshot(policy result)",
        requires_qt_gui_thread=True,
        requires_qpixmap_preview=True,
        requires_window_binding=False,
        occlusion_risk="policy_dependent",
        boundary_note="Fast auto currently prioritizes visible-screen capture and still returns QPixmap.",
    ),
    CaptureProviderDescriptor(
        provider_id="node_frame",
        source_aliases=("node",),
        provider_kind="runtime_node_frame_provider_deferred",
        current_frame_surface="runtime_node_output",
        current_capture_path_worker_safe=False,
        headless_frame_candidate=True,
        proposed_headless_provider="runtime_node_frame_headless",
        proposed_headless_frame_surface="FrameSnapshot(upstream)",
        requires_qt_gui_thread=False,
        requires_qpixmap_preview=False,
        requires_window_binding=False,
        occlusion_risk="upstream_dependent",
        boundary_note="Node frame sources need an explicit upstream FrameSnapshot contract before worker routing.",
    ),
)

_DESCRIPTOR_BY_ALIAS: dict[str, CaptureProviderDescriptor] = {}
for descriptor in _PROVIDER_DESCRIPTORS:
    for alias in descriptor.source_aliases:
        _DESCRIPTOR_BY_ALIAS[str(alias or "screen")] = descriptor


def _jsonable(value: Any) -> Any:
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except TypeError:
        if isinstance(value, dict):
            return {str(k): _jsonable(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_jsonable(v) for v in value]
        if isinstance(value, bytes):
            return {"bytes": len(value)}
        return str(value)


def now_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def describe_capture_provider(source: str | None) -> dict[str, Any]:
    key = str(source or "screen").strip() or "screen"
    descriptor = _DESCRIPTOR_BY_ALIAS.get(key, DEFAULT_CAPTURE_PROVIDER)
    data = descriptor.to_dict()
    data["schema_version"] = "capture_provider_descriptor_v0_1"
    data["requested_source"] = key
    data["resolved_provider_id"] = descriptor.provider_id
    return data


def _resource_map(plan: RuntimePlan | None) -> dict[str, Any]:
    if plan is None:
        return {}
    return {str(getattr(item, "id", "")): item for item in getattr(plan, "resources", []) or []}


def capture_source_for_node(plan: RuntimePlan | None, node: RuntimeNode) -> dict[str, Any]:
    binding = getattr(node, "input_bindings", {}).get("capture_source") if isinstance(getattr(node, "input_bindings", {}), dict) else None
    resource_id = str(getattr(binding, "resource_id", "") or "") if binding is not None else ""
    value: dict[str, Any] = {}
    if resource_id:
        resource = _resource_map(plan).get(resource_id)
        raw_value = getattr(resource, "value", {}) if resource is not None else {}
        if isinstance(raw_value, dict):
            value = dict(raw_value)
    source = str(value.get("source", value.get("source_type", value.get("capture_source", "screen"))) or "screen")
    return {
        "schema_version": "capture_source_ref_v1",
        "source": source,
        "resource_id": resource_id,
        "raw": _jsonable(value),
    }


def capture_provider_for_node(plan: RuntimePlan | None, node: RuntimeNode) -> dict[str, Any]:
    capture_source = capture_source_for_node(plan, node)
    provider = describe_capture_provider(str(capture_source.get("source", "screen") or "screen"))
    provider["capture_source"] = capture_source
    provider["node_id"] = getattr(node, "id", "")
    provider["op"] = getattr(node, "op", "")
    return _jsonable(provider)


def _is_headless_template_probe_candidate(item: dict[str, Any]) -> bool:
    op = str(item.get("op", "") or "")
    provider = str(item.get("proposed_headless_provider", "") or "")
    return bool(
        op in {"template_match", "wait_template_match"}
        and provider in {"screen_mss_headless"}
        and bool(item.get("headless_frame_candidate", False))
    )


def analyze_capture_provider_contract(
    plan: RuntimePlan,
    *,
    service_audit: dict[str, Any] | None = None,
    input_backend: str = "dry_run",
    source_run_path: str = "capture_provider_audit",
) -> dict[str, Any]:
    service_audit = service_audit if isinstance(service_audit, dict) else {}
    node_reqs = service_audit.get("node_requirements", []) if isinstance(service_audit.get("node_requirements", []), list) else []
    vision_node_ids = {
        str(item.get("node_id", ""))
        for item in node_reqs
        if isinstance(item, dict)
        and (
            bool(item.get("requires_ui_vision_probe", False))
            or bool(item.get("requires_watcher_vision_probe", False))
        )
    }
    if not vision_node_ids:
        # Fall back to conservative op names so the contract is useful even when
        # called without the service audit.
        vision_ops = {
            "template_match",
            "wait_template_match",
            "color_match",
            "wait_color_match",
            "multi_color_match",
            "wait_multi_color_match",
            "multi_template_match",
            "wait_multi_template_match",
            "watcher_template_match",
            "watcher_multi_template_match",
            "watcher_color_match",
            "watcher_multi_color_match",
        }
        vision_node_ids = {
            str(getattr(node, "id", ""))
            for node in getattr(plan, "nodes", []) or []
            if bool(getattr(node, "enabled", True)) and str(getattr(node, "op", "")) in vision_ops
        }

    provider_items: list[dict[str, Any]] = []
    for node in getattr(plan, "nodes", []) or []:
        node_id = str(getattr(node, "id", ""))
        if node_id not in vision_node_ids:
            continue
        item = capture_provider_for_node(plan, node)
        item["schema_version"] = "capture_provider_node_focus_v0_1"
        item["blocks_worker_current_capture_path"] = not bool(item.get("current_capture_path_worker_safe", False))
        item["headless_template_probe_prototype"] = TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE if _is_headless_template_probe_candidate(item) else ""
        item["headless_template_probe_candidate"] = bool(item["headless_template_probe_prototype"])
        item["headless_template_probe_worker_safe_conditions"] = [
            "FrameSnapshot input is available",
            "provider is screen_mss_headless",
            "template path resolves to a local image",
            "OpenCV/numpy are available",
            "no QPixmap/QImage/QObject is touched",
        ] if item["headless_template_probe_candidate"] else []
        provider_items.append(_jsonable(item))

    provider_counts: dict[str, int] = {}
    for item in provider_items:
        provider_id = str(item.get("resolved_provider_id", item.get("provider_id", "")) or "")
        provider_counts[provider_id] = provider_counts.get(provider_id, 0) + 1

    blocking_nodes = [str(item.get("node_id", "")) for item in provider_items if item.get("blocks_worker_current_capture_path")]
    headless_candidates = [str(item.get("node_id", "")) for item in provider_items if item.get("headless_frame_candidate")]
    required_current_surfaces = sorted({str(item.get("current_frame_surface", "")) for item in provider_items if item.get("current_frame_surface")})
    proposed_headless = sorted({str(item.get("proposed_headless_provider", "")) for item in provider_items if item.get("proposed_headless_provider")})
    headless_template_probe_candidates = [str(item.get("node_id", "")) for item in provider_items if bool(item.get("headless_template_probe_candidate", False))]
    current_worker_safe = bool(provider_items) and not blocking_nodes
    if not provider_items:
        current_worker_safe = True

    return _jsonable({
        "schema_version": CAPTURE_PROVIDER_AUDIT_SCHEMA,
        "capture_provider_split_contract": CAPTURE_PROVIDER_SPLIT_CONTRACT,
        "headless_frame_schema": HEADLESS_FRAME_SCHEMA,
        "headless_template_probe_prototype": TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE,
        "project_name": getattr(plan, "project_name", ""),
        "entry_node": getattr(plan, "entry_node", ""),
        "source_run_path": str(source_run_path or ""),
        "input_backend": str(input_backend or "dry_run"),
        "vision_node_count": len(provider_items),
        "provider_counts": provider_counts,
        "required_current_surfaces": required_current_surfaces,
        "proposed_headless_providers": proposed_headless,
        "current_capture_path_worker_safe": current_worker_safe,
        "all_current_capture_paths_worker_safe": current_worker_safe,
        "blocking_node_count": len(blocking_nodes),
        "blocking_nodes": blocking_nodes,
        "headless_candidate_count": len(headless_candidates),
        "headless_candidate_nodes": headless_candidates,
        "headless_template_probe_candidate_count": len(headless_template_probe_candidates),
        "headless_template_probe_candidate_nodes": headless_template_probe_candidates,
        "provider_items": provider_items,
        "boundary": [
            "V4.20.2 adds TemplateMatch Headless Probe Prototype markers for screen_mss_headless candidates.",
            "V4.20.1 only splits Capture Provider / Headless Frame contracts for audit and reporting.",
            "Qt/QPixmap preview and UI CaptureService paths remain on the synchronous UI path.",
            "FrameSnapshot is a pure-data contract for future worker-safe capture providers; no real template_match migration is performed in this version.",
            "Current screen_mss/bound_mss/bound_printwindow adapters may have raw byte sources, but they still convert to QImage/QPixmap today.",
            "Real input, YOLO/OCR and background Watcher scheduler remain deferred.",
        ],
    })


def render_capture_provider_audit_text(audit: dict[str, Any]) -> str:
    lines = [
        "Automation Studio Capture Provider Audit v0.1",
        "================================================",
        f"Schema: {audit.get('schema_version', '')}",
        f"Contract: {audit.get('capture_provider_split_contract', '')}",
        f"Headless frame: {audit.get('headless_frame_schema', '')}",
        f"Headless template probe: {audit.get('headless_template_probe_prototype', '') or '-'}",
        f"Project: {audit.get('project_name', '')}",
        f"Entry: {audit.get('entry_node', '')}",
        f"Source run path: {audit.get('source_run_path', '') or '-'}",
        f"Current capture path worker-safe: {audit.get('current_capture_path_worker_safe')}",
        f"Vision nodes: {audit.get('vision_node_count', 0)} blocking={audit.get('blocking_node_count', 0)} headless_candidates={audit.get('headless_candidate_count', 0)} headless_template_probe_candidates={audit.get('headless_template_probe_candidate_count', 0)}",
        f"Blocking nodes: {','.join(str(x) for x in audit.get('blocking_nodes', []) or []) or '-'}",
        f"Current surfaces: {','.join(str(x) for x in audit.get('required_current_surfaces', []) or []) or '-'}",
        f"Proposed headless providers: {','.join(str(x) for x in audit.get('proposed_headless_providers', []) or []) or '-'}",
        f"Headless template probe candidate nodes: {','.join(str(x) for x in audit.get('headless_template_probe_candidate_nodes', []) or []) or '-'}",
        f"Headless node adapter: {(audit.get('headless_template_node_adapter') if isinstance(audit.get('headless_template_node_adapter'), dict) else {}).get('adapter', audit.get('template_match_headless_node_adapter', '')) or '-'} request_schema={audit.get('headless_template_probe_request_schema') or '-'} ready={','.join(str(x) for x in audit.get('headless_template_request_ready_nodes', []) or []) or '-'} blocked={','.join(str(x) for x in audit.get('headless_template_blocked_nodes', []) or []) or '-'}",
        "",
        "Provider items:",
    ]
    items = audit.get("provider_items", []) if isinstance(audit.get("provider_items"), list) else []
    if not items:
        lines.append("  - none")
    for item in items:
        if not isinstance(item, dict):
            continue
        lines.append(
            "  - "
            f"node={item.get('node_id')} op={item.get('op')} source={(item.get('capture_source') or {}).get('source') if isinstance(item.get('capture_source'), dict) else '-'} "
            f"provider={item.get('resolved_provider_id') or item.get('provider_id')} kind={item.get('provider_kind')} "
            f"surface={item.get('current_frame_surface')} current_worker_safe={item.get('current_capture_path_worker_safe')} "
            f"headless_candidate={item.get('headless_frame_candidate')} proposed={item.get('proposed_headless_provider') or '-'} "
            f"headless_template_probe={item.get('headless_template_probe_prototype') or '-'}"
        )
    lines.extend(["", "Boundary:"])
    for item in audit.get("boundary", []) or []:
        lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def write_capture_provider_audit(audit: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "capture_provider_audit.json"
    txt_path = out / "capture_provider_audit.txt"
    json_path.write_text(json.dumps(_jsonable(audit), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_capture_provider_audit_text(audit), encoding="utf-8")
    return {"capture_provider_audit.json": json_path, "capture_provider_audit.txt": txt_path}
