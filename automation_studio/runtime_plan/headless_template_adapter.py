from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .capture_contract import (
    HEADLESS_FRAME_SCHEMA,
    TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE,
    capture_provider_for_node,
)
from .headless_template_probe import HEADLESS_TEMPLATE_PROBE_SCHEMA
from .models import RuntimeInputBinding, RuntimeNode, RuntimePlan

HEADLESS_TEMPLATE_NODE_ADAPTER_SCHEMA = "headless_template_node_adapter_v0_1"
HEADLESS_TEMPLATE_PROBE_REQUEST_SCHEMA = "headless_template_probe_request_v0_1"
TEMPLATE_MATCH_HEADLESS_NODE_ADAPTER = "template_match_headless_node_adapter_v0_1"
HEADLESS_TEMPLATE_CANDIDATES_JSON = "headless_template_candidates.json"
HEADLESS_TEMPLATE_CANDIDATES_TXT = "headless_template_candidates.txt"

SINGLE_TEMPLATE_OPS = {"template_match", "wait_template_match"}
MULTI_TEMPLATE_OPS = {"multi_template_match", "wait_multi_template_match"}
SUPPORTED_TEMPLATE_OPS = SINGLE_TEMPLATE_OPS | MULTI_TEMPLATE_OPS
SUPPORTED_HEADLESS_PROVIDERS = {"screen_mss_headless"}
SUPPORTED_COORDINATE_SPACES = {"screen", "capture", "region", "source", "window_client"}


def _jsonable(value: Any) -> Any:
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except TypeError:
        if isinstance(value, dict):
            return {str(k): _jsonable(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_jsonable(v) for v in value]
        if isinstance(value, Path):
            return str(value)
        return str(value)


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except Exception:
        return float(default)


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(round(float(value)))
    except Exception:
        return int(default)


def _normalize_coordinate_space(value: Any, default: str = "screen") -> str:
    space = str(value or default or "screen").strip()
    if space == "window":
        space = "window_client"
    if space not in SUPPORTED_COORDINATE_SPACES:
        fallback = str(default or "screen").strip()
        if fallback == "window":
            fallback = "window_client"
        return fallback if fallback in SUPPORTED_COORDINATE_SPACES else "screen"
    return space


def _binding_list_for_port(node: RuntimeNode, port: str) -> list[RuntimeInputBinding]:
    binding = getattr(node, "input_bindings", {}).get(port) if isinstance(getattr(node, "input_bindings", {}), dict) else None
    if binding is None:
        return []
    if isinstance(binding, list):
        return [item for item in binding if isinstance(item, RuntimeInputBinding)]
    if isinstance(binding, RuntimeInputBinding):
        return [binding]
    return []


def _resource_map(plan: RuntimePlan | None) -> dict[str, Any]:
    if plan is None:
        return {}
    return {str(getattr(item, "id", "")): item for item in getattr(plan, "resources", []) or []}


def _resource_value_for_binding(plan: RuntimePlan | None, node: RuntimeNode, port: str) -> tuple[dict[str, Any] | None, str, RuntimeInputBinding | None]:
    bindings = _binding_list_for_port(node, port)
    if not bindings:
        return None, "", None
    binding = bindings[0]
    resource_id = str(binding.resource_id or binding.source_node or "")
    resource = _resource_map(plan).get(resource_id) if plan is not None and resource_id else None
    if resource is None:
        return None, resource_id, binding
    return dict(getattr(resource, "value", {}) or {}), resource_id, binding


def _resource_values_for_binding(
    plan: RuntimePlan | None,
    node: RuntimeNode,
    port: str,
) -> list[tuple[dict[str, Any] | None, str, RuntimeInputBinding]]:
    resources = _resource_map(plan)
    rows: list[tuple[dict[str, Any] | None, str, RuntimeInputBinding]] = []
    for binding in _binding_list_for_port(node, port):
        resource_id = str(binding.resource_id or binding.source_node or "")
        resource = resources.get(resource_id) if resource_id else None
        value = dict(getattr(resource, "value", {}) or {}) if resource is not None else None
        rows.append((value, resource_id, binding))
    return rows


def _normalize_region(value: Any, default_space: str = "screen") -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    width = max(0, _as_int(value.get("width", value.get("w", 0))))
    height = max(0, _as_int(value.get("height", value.get("h", 0))))
    if width <= 0 or height <= 0:
        return None
    return {
        "x": _as_int(value.get("x", 0)),
        "y": _as_int(value.get("y", 0)),
        "width": width,
        "height": height,
        "coordinate_space": _normalize_coordinate_space(value.get("coordinate_space", value.get("space", default_space)), default_space),
    }


def _resolve_path(path_text: Any, *, project_root: str | Path | None = None) -> tuple[str, str, bool]:
    raw = str(path_text or "").strip()
    if not raw:
        return "", "", False
    path = Path(raw)
    if not path.is_absolute() and project_root:
        path = Path(project_root) / path
    try:
        resolved = path.resolve()
    except Exception:
        resolved = path
    return raw, str(resolved), resolved.exists()


@dataclass(frozen=True)
class HeadlessTemplateProbeRequest:
    node_id: str
    op: str
    template_path: str
    threshold: float = 0.85
    coordinate_space: str = "screen"
    capture_provider_id: str = "screen_qt"
    proposed_headless_provider: str = "screen_mss_headless"
    source_region: dict[str, Any] | None = None
    template_resource_id: str = ""
    capture_source_resource_id: str = ""
    provider_source: str = "screen"
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return _jsonable({
            "schema_version": HEADLESS_TEMPLATE_PROBE_REQUEST_SCHEMA,
            "adapter": TEMPLATE_MATCH_HEADLESS_NODE_ADAPTER,
            "headless_template_probe_schema": HEADLESS_TEMPLATE_PROBE_SCHEMA,
            "headless_template_probe_prototype": TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE,
            "headless_frame_schema": HEADLESS_FRAME_SCHEMA,
            **asdict(self),
        })


def _multi_template_candidate_requests(
    plan: RuntimePlan,
    node: RuntimeNode,
    *,
    project_root: str | Path | None,
    default_threshold: float,
) -> list[dict[str, Any]]:
    params = dict(getattr(node, "params", {}) or {})
    raw_candidates: list[dict[str, Any]] = []
    for binding_index, (value, resource_id, binding) in enumerate(
        _resource_values_for_binding(plan, node, "templates")
    ):
        binding_options = dict(getattr(binding, "options", {}) or {})
        candidate = dict(value or {})
        # Priority is consumer/binding context, never a template asset fact.
        candidate.pop("priority", None)
        candidate["priority"] = binding_options.get("priority", 0)
        raw_candidates.append(
            {
                **candidate,
                "__resource_id": resource_id,
                "__binding": binding.to_dict(),
                "__binding_options": binding_options,
                "__binding_index": binding_index,
                "__candidate_source": "resource_binding",
            }
        )
    inline = params.get("templates", [])
    if isinstance(inline, list):
        for inline_index, raw in enumerate(inline):
            if isinstance(raw, dict):
                raw_candidates.append(
                    {
                        **dict(raw),
                        "__binding_index": inline_index,
                        "__candidate_source": "node_params",
                    }
                )

    candidates: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_candidates):
        raw_path = raw.get("path", raw.get("template", raw.get("template_path", "")))
        path_raw, path_resolved, path_exists = _resolve_path(
            raw_path,
            project_root=project_root,
        )
        enabled = bool(raw.get("enabled", True))
        name = str(
            raw.get("name")
            or raw.get("__resource_name")
            or raw.get("id")
            or raw.get("__resource_id")
            or f"template_{index}"
        )
        candidates.append(
            {
                "index": index,
                "name": name,
                "path": path_resolved or path_raw,
                "path_raw": path_raw,
                "path_resolved": path_resolved,
                "path_exists": bool(path_exists),
                "enabled": enabled,
                "threshold": _as_float(
                    raw.get("threshold", default_threshold),
                    default_threshold,
                ),
                "priority": _as_int(raw.get("priority", 0), 0),
                "resource_id": str(raw.get("__resource_id", "") or ""),
                "candidate_source": str(raw.get("__candidate_source", "") or ""),
                "binding": dict(raw.get("__binding", {}) or {}),
                "request_ready": bool(enabled and path_raw and path_exists),
            }
        )
    return candidates


def build_headless_template_probe_request(
    plan: RuntimePlan,
    node: RuntimeNode,
    *,
    project_root: str | Path | None = None,
) -> dict[str, Any]:
    """Translate one single- or multi-template RuntimeNode into a headless request."""

    op = str(getattr(node, "op", "") or "")
    params = dict(getattr(node, "params", {}) or {})
    supported = True
    unsupported: list[str] = []
    missing: list[str] = []

    if op not in SUPPORTED_TEMPLATE_OPS:
        supported = False
        unsupported.append(f"unsupported_op:{op or '-'}")

    capture_value, capture_resource_id, capture_binding = _resource_value_for_binding(
        plan, node, "capture_source"
    )
    capture_source_raw = dict(capture_value or {})
    provider_item = capture_provider_for_node(plan, node)
    provider_id = str(
        provider_item.get("resolved_provider_id", provider_item.get("provider_id", ""))
        or ""
    )
    proposed = str(provider_item.get("proposed_headless_provider", "") or "")
    provider_source = str(
        (
            provider_item.get("capture_source")
            if isinstance(provider_item.get("capture_source"), dict)
            else {}
        ).get("source", capture_source_raw.get("source", "screen"))
        or "screen"
    )
    if proposed not in SUPPORTED_HEADLESS_PROVIDERS:
        supported = False
        unsupported.append(f"unsupported_headless_provider:{proposed or '-'}")
    if not bool(provider_item.get("headless_frame_candidate", False)):
        supported = False
        unsupported.append("provider_not_headless_frame_candidate")

    region_value, region_resource_id, region_binding = _resource_value_for_binding(
        plan, node, "region"
    )
    source_region = _normalize_region(region_value, "screen")
    if region_value is None:
        source_region = _normalize_region(
            params.get("source_region", params.get("region")), "screen"
        )

    default_threshold = _as_float(params.get("threshold", 0.85), 0.85)
    selection_mode = str(
        params.get("selection_mode", "priority_then_score") or "priority_then_score"
    )
    if selection_mode not in {"first_hit", "best_score", "priority_then_score"}:
        supported = False
        unsupported.append(f"unsupported_selection_mode:{selection_mode}")

    if op in MULTI_TEMPLATE_OPS:
        template_candidates = _multi_template_candidate_requests(
            plan,
            node,
            project_root=project_root,
            default_threshold=default_threshold,
        )
        ready_candidates = [
            item for item in template_candidates if bool(item.get("request_ready", False))
        ]
        if not template_candidates:
            supported = False
            missing.append("template_candidates")
        elif not any(bool(item.get("enabled", True)) for item in template_candidates):
            supported = False
            missing.append("enabled_template_candidates")
        elif not ready_candidates:
            supported = False
            missing.append("template_files")

        first_ready = ready_candidates[0] if ready_candidates else (
            template_candidates[0] if template_candidates else {}
        )
        coordinate_space = _normalize_coordinate_space(
            params.get("coordinate_space", "screen"), "screen"
        )
        request = HeadlessTemplateProbeRequest(
            node_id=str(getattr(node, "id", "")),
            op=op,
            template_path=str(first_ready.get("path", "") or ""),
            threshold=default_threshold,
            coordinate_space=coordinate_space,
            capture_provider_id=provider_id,
            proposed_headless_provider=proposed,
            source_region=source_region,
            template_resource_id=str(first_ready.get("resource_id", "") or ""),
            capture_source_resource_id=capture_resource_id,
            provider_source=provider_source,
            metadata={
                "multi_template": True,
                "selection_mode": selection_mode,
                "candidate_count": len(template_candidates),
                "ready_candidate_count": len(ready_candidates),
                "capture_source": provider_item.get("capture_source", {}),
                "capture_binding": (
                    capture_binding.to_dict() if capture_binding is not None else {}
                ),
                "region_resource_id": region_resource_id,
                "region_binding": (
                    region_binding.to_dict() if region_binding is not None else {}
                ),
                "provider_item": provider_item,
                "project_root": str(project_root or ""),
            },
        ).to_dict()
        request["template_candidates"] = template_candidates
        request["selection_mode"] = selection_mode
        return _jsonable(
            {
                "schema_version": "headless_template_candidate_v0_1",
                "adapter": TEMPLATE_MATCH_HEADLESS_NODE_ADAPTER,
                "node_id": str(getattr(node, "id", "")),
                "op": op,
                "supported": bool(supported),
                "request_ready": bool(supported),
                "unsupported_reasons": unsupported,
                "missing_requirements": missing,
                "template_candidates": template_candidates,
                "candidate_count": len(template_candidates),
                "ready_candidate_count": len(ready_candidates),
                "capture_source_resource_id": capture_resource_id,
                "capture_provider_id": provider_id,
                "proposed_headless_provider": proposed,
                "coordinate_space": coordinate_space,
                "threshold": default_threshold,
                "selection_mode": selection_mode,
                "source_region": source_region,
                "request": request,
                "boundary": [
                    "Multi-template adapter preserves every explicit templates resource binding.",
                    "One executor attempt evaluates all enabled candidates against the same FrameSnapshot.",
                ],
            }
        )

    template_value, template_resource_id, template_binding = _resource_value_for_binding(
        plan, node, "template"
    )
    template_path_source = "resource_binding"
    if template_value is not None:
        template_raw_path = template_value.get(
            "path",
            template_value.get("template", template_value.get("template_path", "")),
        )
    else:
        template_raw_path = params.get(
            "path",
            params.get("template", params.get("template_path", "")),
        )
        template_path_source = "node_params"
    raw_template_path, resolved_template_path, template_exists = _resolve_path(
        template_raw_path, project_root=project_root
    )
    if not raw_template_path:
        supported = False
        missing.append("template_path")
    elif not template_exists:
        supported = False
        missing.append("template_file")

    coordinate_space = _normalize_coordinate_space(
        params.get(
            "coordinate_space",
            (template_value or {}).get("coordinate_space", "screen"),
        ),
        "screen",
    )
    threshold = _as_float(
        params.get("threshold", (template_value or {}).get("threshold", 0.85)),
        0.85,
    )
    request = HeadlessTemplateProbeRequest(
        node_id=str(getattr(node, "id", "")),
        op=op,
        template_path=resolved_template_path or raw_template_path,
        threshold=threshold,
        coordinate_space=coordinate_space,
        capture_provider_id=provider_id,
        proposed_headless_provider=proposed,
        source_region=source_region,
        template_resource_id=template_resource_id,
        capture_source_resource_id=capture_resource_id,
        provider_source=provider_source,
        metadata={
            "template_path_raw": raw_template_path,
            "template_path_source": template_path_source,
            "template_path_exists": bool(template_exists),
            "template_binding": (
                template_binding.to_dict() if template_binding is not None else {}
            ),
            "capture_source": provider_item.get("capture_source", {}),
            "capture_binding": (
                capture_binding.to_dict() if capture_binding is not None else {}
            ),
            "region_resource_id": region_resource_id,
            "region_binding": (
                region_binding.to_dict() if region_binding is not None else {}
            ),
            "provider_item": provider_item,
            "project_root": str(project_root or ""),
        },
    ).to_dict()
    return _jsonable(
        {
            "schema_version": "headless_template_candidate_v0_1",
            "adapter": TEMPLATE_MATCH_HEADLESS_NODE_ADAPTER,
            "node_id": str(getattr(node, "id", "")),
            "op": op,
            "supported": bool(supported),
            "request_ready": bool(supported),
            "unsupported_reasons": unsupported,
            "missing_requirements": missing,
            "template_path_raw": raw_template_path,
            "template_path_resolved": resolved_template_path,
            "template_path_exists": bool(template_exists),
            "template_resource_id": template_resource_id,
            "capture_source_resource_id": capture_resource_id,
            "capture_provider_id": provider_id,
            "proposed_headless_provider": proposed,
            "coordinate_space": coordinate_space,
            "threshold": threshold,
            "source_region": source_region,
            "request": request,
            "boundary": [
                "Single-template request shape remains compatible with the established real TemplateMatch executor.",
            ],
        }
    )


def analyze_headless_template_node_adapter(
    plan: RuntimePlan,
    *,
    project_root: str | Path | None = None,
    source_run_path: str = "headless_template_candidates",
) -> dict[str, Any]:
    candidates: list[dict[str, Any]] = []
    for node in getattr(plan, "nodes", []) or []:
        if not bool(getattr(node, "enabled", True)):
            continue
        if str(getattr(node, "op", "") or "") not in SUPPORTED_TEMPLATE_OPS:
            continue
        candidates.append(build_headless_template_probe_request(plan, node, project_root=project_root))

    ready = [item for item in candidates if bool(item.get("request_ready", False))]
    blocked = [item for item in candidates if not bool(item.get("request_ready", False))]
    missing_paths = [str(item.get("node_id", "")) for item in blocked if "template_file" in (item.get("missing_requirements", []) or []) or "template_path" in (item.get("missing_requirements", []) or [])]
    unsupported_nodes = [str(item.get("node_id", "")) for item in blocked if item.get("unsupported_reasons")]

    return _jsonable({
        "schema_version": HEADLESS_TEMPLATE_NODE_ADAPTER_SCHEMA,
        "adapter": TEMPLATE_MATCH_HEADLESS_NODE_ADAPTER,
        "request_schema": HEADLESS_TEMPLATE_PROBE_REQUEST_SCHEMA,
        "headless_template_probe_schema": HEADLESS_TEMPLATE_PROBE_SCHEMA,
        "headless_template_probe_prototype": TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE,
        "headless_frame_schema": HEADLESS_FRAME_SCHEMA,
        "project_name": getattr(plan, "project_name", ""),
        "entry_node": getattr(plan, "entry_node", ""),
        "project_root": str(project_root or ""),
        "source_run_path": str(source_run_path or ""),
        "candidate_count": len(candidates),
        "request_ready_count": len(ready),
        "blocked_count": len(blocked),
        "candidate_nodes": [str(item.get("node_id", "")) for item in candidates],
        "request_ready_nodes": [str(item.get("node_id", "")) for item in ready],
        "blocked_nodes": [str(item.get("node_id", "")) for item in blocked],
        "missing_template_nodes": missing_paths,
        "unsupported_nodes": unsupported_nodes,
        "candidates": candidates,
        "boundary": [
            "V4.20.3 is a TemplateMatch Headless Node Adapter only.",
            "It resolves template path/resource binding, threshold, coordinate_space, region and proposed headless provider into request objects.",
            "It does not capture real screen frames, does not use QPixmap/QImage/QObject and does not wire Runtime Worker routing yet.",
            "Real screen capture, bound window capture, YOLO/OCR, Watcher scheduler and real input remain deferred.",
        ],
    })


def render_headless_template_candidates_text(report: dict[str, Any]) -> str:
    lines = [
        "Automation Studio TemplateMatch Headless Node Adapter v0.1",
        "============================================================",
        f"Schema: {report.get('schema_version', '')}",
        f"Adapter: {report.get('adapter', '')}",
        f"Request schema: {report.get('request_schema', '')}",
        f"Prototype: {report.get('headless_template_probe_prototype', '')}",
        f"Project: {report.get('project_name', '')}",
        f"Entry: {report.get('entry_node', '')}",
        f"Project root: {report.get('project_root', '') or '-'}",
        f"Candidates: {report.get('candidate_count', 0)} ready={report.get('request_ready_count', 0)} blocked={report.get('blocked_count', 0)}",
        f"Ready nodes: {','.join(str(x) for x in report.get('request_ready_nodes', []) or []) or '-'}",
        f"Blocked nodes: {','.join(str(x) for x in report.get('blocked_nodes', []) or []) or '-'}",
        "",
        "Candidate details:",
    ]
    candidates = report.get("candidates", []) if isinstance(report.get("candidates", []), list) else []
    if not candidates:
        lines.append("  - none")
    for item in candidates:
        if not isinstance(item, dict):
            continue
        req = item.get("request") if isinstance(item.get("request"), dict) else {}
        lines.append(
            "  - "
            f"node={item.get('node_id')} op={item.get('op')} ready={item.get('request_ready')} "
            f"threshold={item.get('threshold')} coordinate_space={item.get('coordinate_space')} "
            f"template_exists={item.get('template_path_exists')} provider={item.get('capture_provider_id')} proposed={item.get('proposed_headless_provider')}"
        )
        lines.append(f"    · template={item.get('template_path_raw') or '-'} -> {item.get('template_path_resolved') or '-'}")
        unsupported = ",".join(str(x) for x in item.get("unsupported_reasons", []) or []) or "-"
        missing = ",".join(str(x) for x in item.get("missing_requirements", []) or []) or "-"
        lines.append(f"    · missing={missing} unsupported={unsupported} request_schema={req.get('schema_version', '-')}")
    lines.extend(["", "Boundary:"])
    for item in report.get("boundary", []) or []:
        lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def write_headless_template_candidates_report(report: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / HEADLESS_TEMPLATE_CANDIDATES_JSON
    txt_path = out / HEADLESS_TEMPLATE_CANDIDATES_TXT
    json_path.write_text(json.dumps(_jsonable(report), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_headless_template_candidates_text(report), encoding="utf-8")
    return {HEADLESS_TEMPLATE_CANDIDATES_JSON: json_path, HEADLESS_TEMPLATE_CANDIDATES_TXT: txt_path}


def check_headless_template_node_adapter_report(report: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if report.get("schema_version") != HEADLESS_TEMPLATE_NODE_ADAPTER_SCHEMA:
        errors.append(f"schema_version must be {HEADLESS_TEMPLATE_NODE_ADAPTER_SCHEMA}")
    if report.get("adapter") != TEMPLATE_MATCH_HEADLESS_NODE_ADAPTER:
        errors.append(f"adapter must be {TEMPLATE_MATCH_HEADLESS_NODE_ADAPTER}")
    if report.get("request_schema") != HEADLESS_TEMPLATE_PROBE_REQUEST_SCHEMA:
        errors.append(f"request_schema must be {HEADLESS_TEMPLATE_PROBE_REQUEST_SCHEMA}")
    candidates = report.get("candidates")
    if not isinstance(candidates, list):
        errors.append("candidates must be a list")
    else:
        for index, item in enumerate(candidates):
            if not isinstance(item, dict):
                errors.append(f"candidates[{index}] must be an object")
                continue
            for key in ("node_id", "op", "request_ready", "request", "missing_requirements", "unsupported_reasons"):
                if key not in item:
                    errors.append(f"candidates[{index}] missing {key}")
            req = item.get("request") if isinstance(item.get("request"), dict) else {}
            if req.get("schema_version") != HEADLESS_TEMPLATE_PROBE_REQUEST_SCHEMA:
                errors.append(f"candidates[{index}].request schema mismatch")
    return errors
