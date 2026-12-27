from __future__ import annotations

from automation_studio.runtime_interaction_diagnostics import interaction_diagnostics

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .capture_contract import FrameSnapshot, HEADLESS_FRAME_SCHEMA
from .headless_screen_capture import ScreenMssHeadlessCaptureProvider, build_synthetic_screen_frame, SCREEN_MSS_HEADLESS_PROVIDER_ID
from .headless_template_adapter import (
    HEADLESS_TEMPLATE_PROBE_REQUEST_SCHEMA,
    TEMPLATE_MATCH_HEADLESS_NODE_ADAPTER,
    analyze_headless_template_node_adapter,
    build_headless_template_probe_request,
)
from .headless_template_probe import match_multi_template_on_headless_frame, match_template_on_headless_frame, TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE, HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD, HEADLESS_TEMPLATE_COORDINATE_CONTRACT
from .models import RuntimeEdge, RuntimeNode, RuntimePlan, explicit_float_value
from .runner import RuntimeProbeResult, run_minimal_runtime_plan

GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING = "gated_headless_template_runtime_routing_v0_1"
GATED_HEADLESS_TEMPLATE_RUNTIME_REPORT_SCHEMA = "gated_headless_template_runtime_report_v0_1"
HEADLESS_TEMPLATE_RUNTIME_JSON = "headless_template_runtime_routing.json"
HEADLESS_TEMPLATE_RUNTIME_TXT = "headless_template_runtime_routing.txt"
SUPPORTED_RUNTIME_TEMPLATE_OPS = {"template_match", "wait_template_match", "multi_template_match", "wait_multi_template_match"}
DEFERRED_TEMPLATE_OPS: set[str] = set()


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


def _mss_availability() -> tuple[bool, str]:
    provider = ScreenMssHeadlessCaptureProvider()
    return bool(provider.is_available()), str(provider.import_error or "")


def _template_nodes(plan: RuntimePlan) -> list[RuntimeNode]:
    return [
        node
        for node in getattr(plan, "nodes", []) or []
        if bool(getattr(node, "enabled", True)) and str(getattr(node, "op", "") or "") in (SUPPORTED_RUNTIME_TEMPLATE_OPS | DEFERRED_TEMPLATE_OPS)
    ]


def analyze_gated_headless_template_runtime_routing(
    plan: RuntimePlan,
    *,
    project_root: str | Path | None = None,
    input_backend: str = "dry_run",
    main_run: bool = True,
    service_audit: dict[str, Any] | None = None,
    require_real_capture_provider: bool = True,
    source_run_path: str = "run_runtime_plan",
) -> dict[str, Any]:
    """Conservative routing contract for V4.20.5.

    The gate only allows plain template_match nodes to enter the Runtime Worker
    when they can be adapted into HeadlessTemplateProbeRequest and a real
    screen_mss_headless provider is available.  All other vision/watcher/input
    blockers keep the old synchronous UI path.
    """

    backend = str(input_backend or "dry_run")
    adapter = analyze_headless_template_node_adapter(
        plan,
        project_root=project_root,
        source_run_path=source_run_path,
    )
    template_nodes = _template_nodes(plan)
    template_node_ids = [str(getattr(node, "id", "")) for node in template_nodes]
    supported_nodes = [node for node in template_nodes if str(getattr(node, "op", "")) in SUPPORTED_RUNTIME_TEMPLATE_OPS]
    deferred_nodes = [node for node in template_nodes if str(getattr(node, "op", "")) in DEFERRED_TEMPLATE_OPS]
    ready_nodes = [str(x) for x in adapter.get("request_ready_nodes", []) or []]
    blocked_nodes = [str(x) for x in adapter.get("blocked_nodes", []) or []]

    audit = service_audit if isinstance(service_audit, dict) else {}
    blocking_requirements = audit.get("blocking_node_requirements", []) if isinstance(audit.get("blocking_node_requirements", []), list) else []
    non_template_blockers: list[str] = []
    non_template_reasons: list[str] = []
    for item in blocking_requirements:
        if not isinstance(item, dict):
            continue
        node_id = str(item.get("node_id", "") or "")
        op = str(item.get("op", "") or "")
        reasons = [str(r) for r in item.get("blocking_reasons", []) or []]
        # V4.21.0 replaces template_match and wait_template_match UI-vision blockers in the gated dry-run headless path.
        if op in SUPPORTED_RUNTIME_TEMPLATE_OPS and reasons == [f"requires_ui_vision_probe:{op}"]:
            continue
        non_template_blockers.append(node_id)
        non_template_reasons.extend(reasons or [f"unsupported_blocker:{op or node_id}"])

    provider_available, provider_import_error = _mss_availability()
    unsafe: list[str] = []
    if not main_run:
        unsafe.append("not_primary_ui_run")
    if backend != "dry_run":
        unsafe.append(f"real_or_non_dry_input_backend:{backend}")
    if not supported_nodes:
        unsafe.append("no_template_match_candidates")
    if deferred_nodes:
        unsafe.append("wait_template_match_deferred:" + ",".join(str(getattr(n, "id", "")) for n in deferred_nodes))
    missing_ready = [str(getattr(node, "id", "")) for node in supported_nodes if str(getattr(node, "id", "")) not in ready_nodes]
    if missing_ready:
        unsafe.append("headless_template_request_not_ready:" + ",".join(missing_ready))
    if blocked_nodes:
        # Keep exact adapter-blocked node names for easier fixing.
        unsafe.append("headless_template_adapter_blocked:" + ",".join(blocked_nodes))
    if non_template_blockers:
        unsafe.append("non_template_worker_blockers:" + ",".join(non_template_blockers))
        for reason in non_template_reasons:
            if reason not in unsafe:
                unsafe.append(reason)
    if require_real_capture_provider and not provider_available:
        unsafe.append("headless_capture_provider_unavailable:mss")

    route_nodes = [str(getattr(node, "id", "")) for node in supported_nodes if str(getattr(node, "id", "")) in ready_nodes]
    routing_enabled = bool(not unsafe and route_nodes)
    fallback_reason = ";".join(unsafe)
    return _jsonable(
        {
            "schema_version": GATED_HEADLESS_TEMPLATE_RUNTIME_REPORT_SCHEMA,
            "contract": GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING,
            "template_match_headless_node_adapter": TEMPLATE_MATCH_HEADLESS_NODE_ADAPTER,
            "headless_template_probe_request_schema": HEADLESS_TEMPLATE_PROBE_REQUEST_SCHEMA,
            "headless_template_probe_prototype": TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE,
            "headless_frame_schema": HEADLESS_FRAME_SCHEMA,
            "provider_id": SCREEN_MSS_HEADLESS_PROVIDER_ID,
            "source_run_path": str(source_run_path or ""),
            "input_backend": backend,
            "main_run": bool(main_run),
            "require_real_capture_provider": bool(require_real_capture_provider),
            "real_capture_provider_available": bool(provider_available),
            "provider_import_error": provider_import_error,
            "candidate_nodes": template_node_ids,
            "route_nodes": route_nodes,
            "ready_nodes": ready_nodes,
            "blocked_nodes": blocked_nodes,
            "deferred_nodes": [str(getattr(node, "id", "")) for node in deferred_nodes],
            "non_template_blocking_nodes": non_template_blockers,
            "routing_enabled": routing_enabled,
            "worker_eligible_via_headless_template": routing_enabled,
            "fallback_reason": fallback_reason,
            "unsafe_reasons": unsafe,
            "adapter_report": adapter,
            "boundary": [
                "V4.21.0 routes template_match and wait_template_match through a gated headless path when every safety condition is met.",
                "The route requires dry_run, screen_mss_headless availability, ready HeadlessTemplateProbeRequest and no other vision/input blockers.",
                "Any blocked request, watcher, color/multi-template, bound-window capture, YOLO/OCR or real input falls back to the old synchronous UI path.",
                "The runtime executor uses FrameSnapshot bytes + OpenCV template_match and does not touch QPixmap/QImage/QObject/Qt CaptureService.",
            ],
        }
    )


FrameProvider = Callable[[dict[str, Any]], FrameSnapshot]


@dataclass
class GatedHeadlessTemplateProbeExecutor:
    plan: RuntimePlan
    project_root: str | Path | None = None
    require_real_capture: bool = True
    allow_synthetic_fallback: bool = False
    frame_provider: FrameProvider | None = None
    routing_report: dict[str, Any] = field(default_factory=dict)
    capture_provider: ScreenMssHeadlessCaptureProvider = field(default_factory=ScreenMssHeadlessCaptureProvider)

    def __call__(self, node: RuntimeNode, plan: RuntimePlan) -> RuntimeProbeResult:
        op = str(getattr(node, "op", "") or "")
        interaction_diagnostics.record("observation_request", op=op)
        if interaction_diagnostics.active():
            interaction_diagnostics.record("observation_budget", **{key:float(value)
                for key,value in (getattr(node, "params", {}) or {}).items()
                if key in ("timeout", "interval", "threshold") and isinstance(value, (int, float))})
        if op not in SUPPORTED_RUNTIME_TEMPLATE_OPS:
            return RuntimeProbeResult(
                False, False, f"gated headless runtime does not support op={op}"
            )

        candidate = build_headless_template_probe_request(
            plan, node, project_root=self.project_root
        )
        if not bool(candidate.get("request_ready", False)):
            reasons = [
                *[str(x) for x in candidate.get("missing_requirements", []) or []],
                *[str(x) for x in candidate.get("unsupported_reasons", []) or []],
            ]
            return RuntimeProbeResult(
                False,
                False,
                "HEADLESS_TEMPLATE_REQUEST_NOT_READY: "
                f"node={getattr(node, 'id', '') or '-'} "
                f"reasons={','.join(reasons) or 'unspecified'}",
            )
        request = (
            candidate.get("request")
            if isinstance(candidate.get("request"), dict)
            else {}
        )

        def _capture_frame(attempt_index: int) -> tuple[FrameSnapshot, str]:
            source_region = (
                request.get("source_region")
                if isinstance(request.get("source_region"), dict)
                else None
            )
            region_tuple = None
            if source_region:
                if self.frame_provider is None and source_region["coordinate_space"] != "screen":
                    raise ValueError("HEADLESS_TEMPLATE_REGION_REQUIRES_FORMAL_CAPTURE_PROJECTION")
                region_tuple = tuple(int(source_region[key]) for key in ("x", "y", "width", "height"))
            if self.frame_provider is not None:
                frame_request = dict(request)
                frame_request["attempt_index"] = attempt_index
                frame = self.frame_provider(frame_request)
                return frame, f"frame_provider=synthetic_test attempt={attempt_index}"
            capture = self.capture_provider.capture_frame(region=region_tuple)
            if not capture.ok or capture.frame is None:
                if self.allow_synthetic_fallback and not self.require_real_capture:
                    return (
                        build_synthetic_screen_frame(),
                        "screen_mss_headless unavailable; synthetic fallback: "
                        f"{capture.error or capture.import_error}",
                    )
                raise RuntimeError(
                    "screen_mss_headless capture failed: "
                    f"{capture.error or capture.import_error or '-'}"
                )
            return (
                capture.frame,
                "screen_mss_headless captured "
                f"frame={capture.frame.width}x{capture.frame.height} "
                f"elapsed_ms={capture.elapsed_ms:.3f} attempt={attempt_index}",
            )

        def _run_one(attempt_index: int):
            frame, capture_detail = _capture_frame(attempt_index)
            common_metadata = {
                "gated_headless_template_runtime_routing": (
                    GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING
                ),
                "headless_template_probe_request": request,
                "headless_template_candidate": candidate,
                "routing_report": self.routing_report,
                "headless_wait_template_attempt_index": attempt_index,
            }
            if op in {"multi_template_match", "wait_multi_template_match"}:
                result = match_multi_template_on_headless_frame(
                    frame=frame,
                    candidates=list(request.get("template_candidates", []) or []),
                    selection_mode=str(
                        request.get(
                            "selection_mode",
                            getattr(node, "params", {}).get(
                                "selection_mode", "priority_then_score"
                            ),
                        )
                        or "priority_then_score"
                    ),
                    threshold=explicit_float_value(request.get("threshold"), 0.85),
                    node_id=str(getattr(node, "id", "")),
                    op=op,
                    source="gated_headless_template_runtime",
                    metadata=common_metadata,
                )
            else:
                result = match_template_on_headless_frame(
                    frame=frame,
                    template_path=str(request.get("template_path", "") or ""),
                    threshold=explicit_float_value(request.get("threshold"), 0.85),
                    require_unique=node.params.get("require_unique", False),
                    node_id=str(getattr(node, "id", "")),
                    source="gated_headless_template_runtime",
                    metadata=common_metadata,
                )
            return result, capture_detail

        timeout_s = max(
            0.0, float(getattr(node, "params", {}).get("timeout", 0.0) or 0.0)
        )
        interval_s = max(
            0.0, float(getattr(node, "params", {}).get("interval", 0.0) or 0.0)
        )
        is_wait = op in {"wait_template_match", "wait_multi_template_match"}
        if is_wait and timeout_s > 0 and interval_s > 0:
            max_attempts = max(1, int(timeout_s / interval_s) + 1)
        else:
            max_attempts = 1

        last_result = None
        capture_details: list[str] = []
        attempt_summaries: list[dict[str, Any]] = []
        matched_at = 0
        for attempt_index in range(1, max_attempts + 1):
            try:
                result, capture_detail = _run_one(attempt_index)
            except Exception as exc:
                return RuntimeProbeResult(False, False, str(exc))
            last_result = result
            capture_details.append(capture_detail)
            rec = dict(result.recognition_result or {})
            interaction_diagnostics.record("template_result", attempt=attempt_index,
                ok=bool(result.ok), matched=bool(result.matched), score=rec.get("score"),
                wait_op=is_wait)
            center = rec.get("center") if isinstance(rec.get("center"), dict) else {}
            attempt_summaries.append(
                {
                    "attempt": attempt_index,
                    "matched": bool(result.matched),
                    "score": rec.get("score"),
                    "center": dict(center),
                    "capture_detail": capture_detail,
                    "frame_manifest": dict(
                        (rec.get("metadata") or {}).get("frame_manifest", {})
                    )
                    if isinstance(rec.get("metadata"), dict)
                    else {},
                }
            )
            if bool(result.ok and result.matched):
                matched_at = attempt_index
                break
            if is_wait and interval_s > 0 and attempt_index < max_attempts:
                time.sleep(interval_s)

        result = last_result
        if result is None:
            return RuntimeProbeResult(
                False, False, "headless template wait produced no attempts"
            )
        recognition = dict(result.recognition_result or {})
        if recognition:
            rec_metadata = recognition.setdefault("metadata", {})
            if isinstance(rec_metadata, dict):
                rec_metadata.update(
                    {
                        "gated_headless_template_runtime_routing": (
                            GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING
                        ),
                        "headless_runtime_route": True,
                        "capture_detail": (
                            capture_details[-1] if capture_details else ""
                        ),
                        "capture_details": capture_details,
                        "headless_template_probe_request": request,
                        "headless_template_coordinate_guard": (
                            HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD
                        ),
                        "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
                        "headless_wait_template_polling_v0_1": is_wait,
                        "headless_wait_multi_template_polling_v0_1": (
                            op == "wait_multi_template_match"
                        ),
                        "wait_attempts": len(attempt_summaries),
                        "wait_attempt_summaries": attempt_summaries,
                        "wait_matched_at": matched_at,
                        "wait_timeout": bool(is_wait and not matched_at),
                        "wait_timeout_s": timeout_s,
                        "wait_interval_s": interval_s,
                    }
                )
            recognition["headless_runtime_route"] = True
            if is_wait:
                recognition.update(
                    {
                        "headless_wait_template_polling_v0_1": True,
                        "headless_wait_multi_template_polling_v0_1": (
                            op == "wait_multi_template_match"
                        ),
                        "wait_attempts": len(attempt_summaries),
                        "wait_attempt_summaries": attempt_summaries,
                        "wait_matched_at": matched_at,
                        "wait_timeout": bool(not matched_at),
                        "wait_outcome": "found" if matched_at else "timeout",
                    }
                )

        detail = (
            f"[HEADLESS_TEMPLATE] {result.detail} "
            f"{capture_details[-1] if capture_details else ''}"
        ).strip()
        if is_wait:
            detail += (
                f" wait_attempts={len(attempt_summaries)} "
                f"wait_outcome={'found' if matched_at else 'timeout'} "
                f"matched_at={matched_at or '-'}"
            )
        return RuntimeProbeResult(
            ok=bool(result.ok),
            matched=bool(result.matched),
            detail=detail,
            recognition_result=recognition,
        )


def build_gated_headless_template_probe_executor(
    plan: RuntimePlan,
    *,
    project_root: str | Path | None = None,
    require_real_capture: bool = True,
    allow_synthetic_fallback: bool = False,
    frame_provider: FrameProvider | None = None,
    capture_provider: ScreenMssHeadlessCaptureProvider | None = None,
    routing_report: dict[str, Any] | None = None,
) -> GatedHeadlessTemplateProbeExecutor:
    return GatedHeadlessTemplateProbeExecutor(
        plan=plan,
        project_root=project_root,
        require_real_capture=bool(require_real_capture),
        allow_synthetic_fallback=bool(allow_synthetic_fallback),
        frame_provider=frame_provider,
        capture_provider=capture_provider or ScreenMssHeadlessCaptureProvider(),
        routing_report=dict(routing_report or {}),
    )


def _synthetic_template_runtime_plan(output_dir: Path) -> tuple[RuntimePlan, FrameSnapshot, Path]:
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"opencv/numpy unavailable: {exc}") from exc
    width, height = 100, 70
    bgr = np.zeros((height, width, 3), dtype=np.uint8)
    bgr[:, :] = (10, 20, 30)
    left, top, tw, th = 36, 24, 18, 14
    bgr[top : top + th, left : left + tw] = (70, 180, 220)
    bgr[top, left : left + tw] = (255, 10, 10)
    bgr[top : top + th, left] = (10, 255, 10)
    template = bgr[top : top + th, left : left + tw].copy()
    template_path = output_dir / "headless_template_runtime_template.png"
    cv2.imwrite(str(template_path), template)
    bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
    frame = FrameSnapshot(
        width=width,
        height=height,
        pixel_format="bgra8",
        data=bytes(bgra.tobytes()),
        bytes_per_line=width * 4,
        frame_id=1,
        source="synthetic_headless_template_runtime",
        provider_id=SCREEN_MSS_HEADLESS_PROVIDER_ID,
        coordinate_space="screen",
        region=(0, 0, width, height),
        metadata={"no_qpixmap": True, "no_qimage": True, "no_qobject": True, "no_qt_capture_service": True},
    )
    plan = RuntimePlan(
        project_name="headless_template_runtime_smoke",
        entry_node="start",
        nodes=[
            RuntimeNode(id="start", op="noop"),
            RuntimeNode(id="template_match", op="template_match", params={"path": str(template_path.resolve()), "threshold": 0.85, "coordinate_space": "screen"}),
            RuntimeNode(id="log", op="log", params={"message": "headless template runtime route ok"}),
        ],
        edges=[
            RuntimeEdge(id="e1", kind="exec", src_node="start", src_port="success", dst_node="template_match", dst_port="in"),
            RuntimeEdge(id="e2", kind="exec", src_node="template_match", src_port="success", dst_node="log", dst_port="in"),
        ],
    )
    return plan, frame, template_path


def build_gated_headless_template_runtime_smoke(*, output_dir: str | Path = "runs/latest") -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    try:
        plan, frame, template_path = _synthetic_template_runtime_plan(out)
        routing = analyze_gated_headless_template_runtime_routing(
            plan,
            project_root=out,
            input_backend="dry_run",
            main_run=True,
            service_audit={"blocking_node_requirements": [{"node_id": "template_match", "op": "template_match", "blocking_reasons": ["requires_ui_vision_probe:template_match"]}]},
            require_real_capture_provider=False,
            source_run_path="headless_template_runtime_smoke",
        )
        executor = build_gated_headless_template_probe_executor(
            plan,
            project_root=out,
            require_real_capture=False,
            allow_synthetic_fallback=True,
            frame_provider=lambda _request: frame,
            routing_report=routing,
        )
        result = run_minimal_runtime_plan(plan, probe_executor=executor)
        recognition = result.recognition_results.get("template_match", {})
        payload = {
            "schema_version": GATED_HEADLESS_TEMPLATE_RUNTIME_REPORT_SCHEMA,
            "contract": GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING,
            "ok": bool(result.ok and recognition.get("matched", False)),
            "matched": bool(recognition.get("matched", False)),
            "score": recognition.get("score", 0.0),
            "center": recognition.get("center", {}),
            "visited": list(result.visited),
            "template_path": str(template_path),
            "routing": routing,
            "recognition": recognition,
            "run_control": dict(result.run_control),
            "boundary": [
                "V4.20.5 smoke validates RuntimePlan template_match -> gated headless probe executor using a synthetic FrameSnapshot.",
                "V4.20.6 records headless template center/bbox/region-offset coordinate parity for downstream ActionTarget safety.",
                "Normal UI routing still requires a real screen_mss_headless provider and falls back synchronously when the gate fails.",
            ],
        }
    except Exception as exc:
        payload = {"schema_version": GATED_HEADLESS_TEMPLATE_RUNTIME_REPORT_SCHEMA, "contract": GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING, "ok": False, "error": str(exc), "boundary": []}
    write_gated_headless_template_runtime_report(payload, output_dir=out)
    return _jsonable(payload)


def render_gated_headless_template_runtime_text(payload: dict[str, Any]) -> str:
    routing = payload.get("routing") if isinstance(payload.get("routing"), dict) else payload
    lines = [
        "Automation Studio Gated Headless Template Runtime Routing v0.1",
        "================================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Contract: {payload.get('contract', '')}",
        f"OK: {payload.get('ok')}",
        f"Matched: {payload.get('matched', '-')}",
        f"Score: {payload.get('score', '-')}",
        f"Center: {payload.get('center', '-')}",
        f"Routing enabled: {routing.get('routing_enabled')}",
        f"Route nodes: {','.join(str(x) for x in routing.get('route_nodes', []) or []) or '-'}",
        f"Fallback: {routing.get('fallback_reason') or '-'}",
        f"Provider: {routing.get('provider_id', '-')}",
        f"Provider available: {routing.get('real_capture_provider_available')}",
        "",
        "Boundary:",
    ]
    for item in payload.get("boundary", []) or routing.get("boundary", []) or []:
        lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def write_gated_headless_template_runtime_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / HEADLESS_TEMPLATE_RUNTIME_JSON
    txt_path = out / HEADLESS_TEMPLATE_RUNTIME_TXT
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_gated_headless_template_runtime_text(payload), encoding="utf-8")
    return {HEADLESS_TEMPLATE_RUNTIME_JSON: json_path, HEADLESS_TEMPLATE_RUNTIME_TXT: txt_path}


def check_gated_headless_template_runtime_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != GATED_HEADLESS_TEMPLATE_RUNTIME_REPORT_SCHEMA:
        errors.append(f"schema_version must be {GATED_HEADLESS_TEMPLATE_RUNTIME_REPORT_SCHEMA}")
    if payload.get("contract") != GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING:
        errors.append(f"contract must be {GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING}")
    if not bool(payload.get("ok", False)):
        errors.append(f"payload not ok: {payload.get('error') or payload.get('fallback_reason') or '-'}")
    return errors
