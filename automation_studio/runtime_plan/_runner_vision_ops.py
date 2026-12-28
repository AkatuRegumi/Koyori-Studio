"""OCR, YOLO, watcher ticks and recognition event publication."""
from __future__ import annotations

import time
from copy import deepcopy
from dataclasses import replace
from typing import Any

from automation_studio.global_watcher_scheduler import (
    GLOBAL_WATCHER_HANDOFF_ACTION,
    GlobalWatcherObservation,
    GlobalWatcherTrigger,
)

from ._runner_probes import (
    _apply_scope_gate_to_recognition,
    _make_scope_mismatch_recognition,
    _probe_data_outputs,
    _run_mock_watcher_probe,
    _scope_gate_for_runtime_node,
)
from ._runner_state import _NodeOutcome, _RunnerContext, _StepResult, _Stop
from .detection_bus_watcher_color_publish_adapter import (
    build_watcher_color_detection_bus_publish_fields,
)
from .detection_bus_watcher_multi_color_publish_adapter import (
    build_watcher_multi_color_detection_bus_publish_fields,
)
from .diagnostics import bounded_failure_summary_text
from .models import RuntimeNode
from .ocr_runtime import (
    OCRBackendResult,
    OCR_RUNTIME_DIAGNOSTICS_SCHEMA,
    OCR_RUNTIME_FOUNDATION_CONTRACT,
    OCR_RUNTIME_OP,
    OCR_WATCHER_MONITOR_LIMITED_CONTRACT,
    OCR_WATCHER_MONITOR_STABILITY_CONTRACT,
    OCR_WATCHER_OP,
    build_ocr_backend_request,
    build_ocr_recognition_result,
    build_self_check_ocr_backend_result,
    normalize_ocr_backend_result,
)
from .yolo_runtime import (
    YOLOBackendResult,
    YOLO_RUNTIME_DIAGNOSTICS_SCHEMA,
    YOLO_RUNTIME_FOUNDATION_CONTRACT,
    YOLO_RUNTIME_OP,
    YOLO_WATCHER_MONITOR_LIMITED_CONTRACT,
    YOLO_WATCHER_MONITOR_STABILITY_CONTRACT,
    YOLO_WATCHER_OP,
    build_self_check_yolo_backend_result,
    build_yolo_backend_request,
    build_yolo_recognition_result,
    normalize_yolo_backend_result,
)


def _execute_ocr_node(ctx: _RunnerContext, runtime_node: RuntimeNode, *, frame_id: str = "") -> tuple[bool, str, dict[str, Any]]:
    request = build_ocr_backend_request(runtime_node, ctx.plan)
    backend_started = time.perf_counter()
    if ctx.self_check:
        backend_result = build_self_check_ocr_backend_result(runtime_node)
        detail_prefix = "structural self-check"
    else:
        ctx.ocr_backend_calls += 1
        detail_prefix = "host OCR"
        try:
            raw_backend_result = ctx.ocr_executor(request, runtime_node, ctx.plan) if ctx.ocr_executor is not None else OCRBackendResult(ok=False, detail="OCR backend missing")
            backend_result = normalize_ocr_backend_result(raw_backend_result)
        except Exception as exc:
            backend_result = OCRBackendResult(
                ok=False,
                text="",
                confidence=0.0,
                backend_id=str(request.backend_id or "host"),
                detail=f"{type(exc).__name__}: {exc}",
                raw={"exception_type": type(exc).__name__},
            )
    backend_elapsed_ms = max(0.0, (time.perf_counter() - backend_started) * 1000.0)
    if not backend_result.ok and not ctx.self_check:
        ctx.ocr_backend_failures += 1
    if not ctx.self_check:
        ctx.ocr_backend_elapsed_total_ms += backend_elapsed_ms
        ctx.ocr_backend_elapsed_max_ms = max(ctx.ocr_backend_elapsed_max_ms, backend_elapsed_ms)
    recognition = build_ocr_recognition_result(request, backend_result)
    metadata = recognition.setdefault("metadata", {})
    backend_raw = dict(getattr(backend_result, "raw", {}) or {})
    backend_status = backend_raw.get("backend_status") if isinstance(backend_raw.get("backend_status"), dict) else {}
    adapter_diagnostics = backend_raw.get("adapter_diagnostics") if isinstance(backend_raw.get("adapter_diagnostics"), dict) else {}
    error_code = str(backend_raw.get("error_code", "") or "")
    engine_state = ""
    if isinstance(backend_status, dict):
        environment = backend_status.get("environment") if isinstance(backend_status.get("environment"), dict) else {}
        if bool(environment.get("engine_ready", False)):
            engine_state = "ready"
        elif str(environment.get("engine_initialization", "") or ""):
            engine_state = "lazy"
    if not engine_state and adapter_diagnostics:
        engine_state = "ready" if bool(adapter_diagnostics.get("engine_ready", False)) else "lazy"
    if isinstance(metadata, dict):
        metadata.update({
            "ocr_diagnostics_contract": OCR_WATCHER_MONITOR_STABILITY_CONTRACT,
            "ocr_runtime_diagnostics_schema": OCR_RUNTIME_DIAGNOSTICS_SCHEMA,
            "backend_elapsed_ms": round(backend_elapsed_ms, 3),
            "backend_error_code": error_code,
            "backend_status_detail": str(backend_status.get("detail", "") or "") if isinstance(backend_status, dict) else "",
            "backend_engine_state": engine_state,
            "backend_adapter_diagnostics": dict(adapter_diagnostics),
        })
    if frame_id:
        recognition["frame_id"] = str(frame_id)
        metadata = recognition.setdefault("metadata", {})
        if isinstance(metadata, dict):
            metadata["frame_id"] = str(frame_id)
    if str(getattr(runtime_node, "op", "") or "") == OCR_WATCHER_OP:
        matched = bool(recognition.get("matched", False))
        watcher_name = str(runtime_node.params.get("watcher_name", runtime_node.id) or runtime_node.id)
        recognition.update({
            "result_type": "watcher_ocr_text",
            "source_type": "watcher",
            "op": OCR_WATCHER_OP,
            "source_node": runtime_node.id,
            "source_port": "result",
            "watcher_v2": True,
            "watcher_name": watcher_name,
            "watcher_outcome": "found" if matched else "timeout",
            "watcher_attempts": 1,
            "watcher_elapsed_ms": 0,
            "stable_hits_required": max(1, int(runtime_node.params.get("stable_hits", 1) or 1)),
            "stable_hits_current": 1 if matched else 0,
            "observed_present": matched,
            "read_only_result": True,
        })
        metadata = recognition.setdefault("metadata", {})
        if isinstance(metadata, dict):
            metadata.update({
                "ocr_watcher_monitor_contract": OCR_WATCHER_MONITOR_LIMITED_CONTRACT,
                "ocr_watcher_monitor_limited_enabled": bool(ctx.ocr_watcher_monitor_limited_enabled or ctx.self_check),
                "read_only_result": True,
                "real_input_enabled": False,
                "persistent_backend_task": False,
            })
    matched = bool(recognition.get("matched", False))
    text_value = str(recognition.get("text", "") or "")
    text_preview = text_value.replace("\r", " ").replace("\n", " ").strip()[:160]
    call_record = {
        "schema_version": OCR_RUNTIME_DIAGNOSTICS_SCHEMA,
        "contract": OCR_WATCHER_MONITOR_STABILITY_CONTRACT,
        "call_index": len(ctx.ocr_backend_call_records) + 1,
        "node_id": str(runtime_node.id),
        "node_op": str(getattr(runtime_node, "op", "") or ""),
        "frame_id": str(frame_id or recognition.get("frame_id", "") or ""),
        "backend": str(recognition.get("backend", request.backend_id) or request.backend_id),
        "backend_ok": bool(recognition.get("backend_ok", False)),
        "backend_error_code": error_code,
        "backend_engine_state": engine_state,
        "elapsed_ms": round(backend_elapsed_ms, 3),
        "matched": matched,
        "predicate_reason": str(recognition.get("predicate_reason", "") or ""),
        "confidence": float(recognition.get("confidence", 0.0) or 0.0),
        "text_length": len(text_value),
        "text_preview": text_preview,
        "line_count": len(recognition.get("lines", []) or []),
        "word_count": len(recognition.get("words", []) or []),
        "box_count": len(recognition.get("boxes", []) or []),
        "languages": list(request.languages),
        "match_mode": str(request.match_mode),
        "expected_text": str(request.expected_text),
        "read_only": True,
    }
    ctx.ocr_backend_call_records.append(call_record)
    if len(ctx.ocr_backend_call_records) > 256:
        del ctx.ocr_backend_call_records[:-256]
    detail = f"{detail_prefix} backend={recognition.get('backend', request.backend_id)} matched={matched} reason={recognition.get('predicate_reason', '') or '-'} confidence={float(recognition.get('confidence', 0.0) or 0.0):.3f} elapsed_ms={backend_elapsed_ms:.2f} text_len={len(text_value)}"
    if getattr(backend_result, "detail", ""):
        detail += f" detail={backend_result.detail}"
    ctx.emit_runtime_event(
        "ocr_observation",
        node_id=str(runtime_node.id),
        detail=detail,
        state=str(ctx.control.state),
        backend=str(recognition.get("backend", request.backend_id) or request.backend_id),
        backend_ok=bool(recognition.get("backend_ok", False)),
        matched=matched,
        predicate_reason=str(recognition.get("predicate_reason", "") or ""),
        confidence=float(recognition.get("confidence", 0.0) or 0.0),
        elapsed_ms=round(backend_elapsed_ms, 3),
        text_length=len(text_value),
        text_preview=text_preview,
        frame_id=str(frame_id or recognition.get("frame_id", "") or ""),
        read_only=True,
    )
    if not ctx.self_check:
        ctx.recognition_flight_recorder.record(runtime_node.id, runtime_node.op, ctx.visited.total, recognition, detail)
    return matched, detail, recognition


def _execute_yolo_node(ctx: _RunnerContext, runtime_node: RuntimeNode, *, frame_id: str = "") -> tuple[bool, str, dict[str, Any]]:
    request = build_yolo_backend_request(runtime_node, ctx.plan)
    backend_started = time.perf_counter()
    if ctx.self_check:
        backend_result = build_self_check_yolo_backend_result(runtime_node)
        detail_prefix = "structural self-check"
    else:
        ctx.yolo_backend_calls += 1
        detail_prefix = "host YOLO"
        try:
            raw_backend_result = ctx.yolo_executor(request, runtime_node, ctx.plan) if ctx.yolo_executor is not None else YOLOBackendResult(ok=False, detail="YOLO backend missing")
            backend_result = normalize_yolo_backend_result(raw_backend_result)
        except Exception as exc:
            backend_result = YOLOBackendResult(
                ok=False,
                detections=[],
                backend_id=str(request.backend_id or "host"),
                model_id=str(request.model.get("resource_id", request.model.get("path", "")) or ""),
                detail=f"{type(exc).__name__}: {exc}",
                raw={"exception_type": type(exc).__name__},
            )
    backend_elapsed_ms = max(0.0, (time.perf_counter() - backend_started) * 1000.0)
    backend_raw = dict(getattr(backend_result, "raw", {}) or {}) if isinstance(getattr(backend_result, "raw", {}), dict) else {}
    try:
        backend_timeout_ms = max(0, int(float(request.params.get("backend_timeout_ms", backend_raw.get("timeout_requested_ms", 0)) or 0)))
    except Exception:
        backend_timeout_ms = 0
    try:
        backend_budget_ms = max(0, int(float(request.params.get("performance_budget_ms", backend_timeout_ms) or 0)))
    except Exception:
        backend_budget_ms = backend_timeout_ms
    backend_budget_exceeded = bool(backend_budget_ms > 0 and backend_elapsed_ms > backend_budget_ms)
    cache_hit_value = backend_raw.get("model_cache_hit")
    try:
        model_load_count = max(0, int(backend_raw.get("model_load_count", 0) or 0))
    except Exception:
        model_load_count = 0
    try:
        detect_count = max(0, int(backend_raw.get("detect_count", 0) or 0))
    except Exception:
        detect_count = 0
    if not backend_result.ok and not ctx.self_check:
        ctx.yolo_backend_failures += 1
    if not ctx.self_check:
        current_backend_ok = bool(backend_result.ok)
        if ctx.yolo_backend_previous_ok is False and current_backend_ok:
            ctx.yolo_backend_recoveries += 1
        ctx.yolo_backend_previous_ok = current_backend_ok
        ctx.yolo_backend_elapsed_total_ms += backend_elapsed_ms
        ctx.yolo_backend_elapsed_max_ms = max(ctx.yolo_backend_elapsed_max_ms, backend_elapsed_ms)
        if backend_budget_ms > 0:
            ctx.yolo_backend_budget_record_count += 1
            if backend_budget_exceeded:
                ctx.yolo_backend_budget_exceeded_count += 1
        if cache_hit_value is True:
            ctx.yolo_model_cache_hits += 1
        elif cache_hit_value is False and "model_cache_hit" in backend_raw:
            ctx.yolo_model_cache_misses += 1
        ctx.yolo_model_load_count_max = max(ctx.yolo_model_load_count_max, model_load_count)
        ctx.yolo_detect_count_max = max(ctx.yolo_detect_count_max, detect_count)
    recognition = build_yolo_recognition_result(request, backend_result)
    metadata = recognition.setdefault("metadata", {})
    if isinstance(metadata, dict):
        metadata["backend_elapsed_ms"] = round(backend_elapsed_ms, 3)
    if frame_id and not recognition.get("frame_id"):
        recognition["frame_id"] = str(frame_id)
        if isinstance(metadata, dict):
            metadata["frame_id"] = str(frame_id)
    if str(getattr(runtime_node, "op", "") or "") == YOLO_WATCHER_OP:
        matched = bool(recognition.get("matched", False))
        watcher_name = str(runtime_node.params.get("watcher_name", runtime_node.id) or runtime_node.id)
        recognition.update({
            "result_type": "watcher_yolo_detect",
            "source_type": "watcher",
            "op": YOLO_WATCHER_OP,
            "source_node": runtime_node.id,
            "source_port": "result",
            "watcher_v2": True,
            "watcher_name": watcher_name,
            "watcher_outcome": "found" if matched else "timeout",
            "watcher_attempts": 1,
            "watcher_elapsed_ms": int(round(backend_elapsed_ms)),
            "stable_hits_required": max(1, int(runtime_node.params.get("stable_hits", 1) or 1)),
            "stable_hits_current": 1 if matched else 0,
            "observed_present": matched,
            "read_only_result": True,
        })
        if isinstance(metadata, dict):
            metadata.update({
                "yolo_watcher_monitor_contract": YOLO_WATCHER_MONITOR_LIMITED_CONTRACT,
                "yolo_watcher_monitor_limited_enabled": bool(ctx.yolo_watcher_monitor_limited_enabled or ctx.self_check),
                "read_only_result": True,
                "real_input_enabled": False,
                "persistent_backend_task": False,
            })
    call_record = {
        "schema_version": YOLO_RUNTIME_DIAGNOSTICS_SCHEMA,
        "contract": YOLO_WATCHER_MONITOR_STABILITY_CONTRACT if str(getattr(runtime_node, "op", "") or "") == YOLO_WATCHER_OP else YOLO_RUNTIME_FOUNDATION_CONTRACT,
        "call_index": len(ctx.yolo_backend_call_records) + 1,
        "node_id": str(runtime_node.id),
        "node_op": str(getattr(runtime_node, "op", "") or ""),
        "frame_id": str(recognition.get("frame_id") or frame_id or ""),
        "backend": str(recognition.get("backend", request.backend_id) or request.backend_id),
        "backend_ok": bool(recognition.get("backend_ok", False)),
        "elapsed_ms": round(backend_elapsed_ms, 3),
        "matched": bool(recognition.get("matched", False)),
        "detection_count": int(recognition.get("detection_count", 0) or 0),
        "label": str(recognition.get("label", "") or ""),
        "class_id": int(recognition.get("class_id")) if recognition.get("class_id") is not None else -1,
        "confidence": float(recognition.get("confidence", 0.0) or 0.0),
        "box": dict(recognition.get("box", {})) if isinstance(recognition.get("box"), dict) else {},
        "model_path": str(request.model.get("path", "") or ""),
        "model_id": str(getattr(backend_result, "model_id", "") or request.model.get("resource_id", request.model.get("path", "")) or ""),
        "backend_detail": metadata["backend_detail"],
        "backend_error_code": str(backend_raw.get("error_code", "") or ""),
        "backend_engine_state": str(backend_raw.get("engine_state", "") or ""),
        "performance_budget_ms": int(backend_budget_ms),
        "backend_timeout_ms": int(backend_timeout_ms),
        "performance_budget_exceeded": bool(backend_budget_exceeded),
        "hard_timeout_enforced": bool(backend_raw.get("hard_timeout_enforced", False)),
        "model_cache_hit": cache_hit_value if isinstance(cache_hit_value, bool) else None,
        "model_cache_entries": int(backend_raw.get("model_cache_entries", 0) or 0),
        "model_load_count": int(model_load_count),
        "detect_count": int(detect_count),
        "read_only": True,
    }
    ctx.yolo_backend_call_records.append(call_record)
    if len(ctx.yolo_backend_call_records) > 256:
        del ctx.yolo_backend_call_records[:-256]
    detail = (
        f"{detail_prefix} backend={recognition.get('backend', request.backend_id)} "
        f"matched={bool(recognition.get('matched', False))} detections={int(recognition.get('detection_count', 0) or 0)} "
        f"label={recognition.get('label', '') or '-'} confidence={float(recognition.get('confidence', 0.0) or 0.0):.3f} "
        f"elapsed_ms={backend_elapsed_ms:.2f}"
    )
    if metadata["backend_detail"]:
        detail += f" detail={metadata['backend_detail']}"
    ctx.emit_runtime_event(
        "yolo_observation",
        node_id=str(runtime_node.id),
        detail=detail,
        state=str(ctx.control.state),
        backend=str(recognition.get("backend", request.backend_id) or request.backend_id),
        backend_ok=bool(recognition.get("backend_ok", False)),
        matched=bool(recognition.get("matched", False)),
        label=str(recognition.get("label", "") or ""),
        class_id=int(recognition.get("class_id")) if recognition.get("class_id") is not None else -1,
        confidence=float(recognition.get("confidence", 0.0) or 0.0),
        detection_count=int(recognition.get("detection_count", 0) or 0),
        frame_id=str(recognition.get("frame_id") or frame_id or ""),
        read_only=True,
    )
    if not ctx.self_check:
        ctx.recognition_flight_recorder.record(
            runtime_node.id, runtime_node.op, ctx.visited.total, recognition, detail, backend_result.frame,
        )
    return bool(recognition.get("matched", False)), detail, recognition


def _publish_detection_event_for_recognition(ctx: _RunnerContext, node_id: str, recognition: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(recognition, dict):
        return {}
    event = ctx.event_bus.publish_detection(
        recognition,
        run_id=str(ctx.control.run_id or ""),
        source=str(recognition.get("op", recognition.get("result_type", "recognition")) or "recognition"),
        source_node=str(recognition.get("source_node", "") or node_id),
        source_port=str(recognition.get("source_port", "result") or "result"),
        source_type=(
            "watcher"
            if str(recognition.get("result_type", "")).startswith("watcher_")
            else (
                "ocr"
                if str(recognition.get("result_type", "")) == "ocr"
                else ("yolo" if str(recognition.get("result_type", "")) == "yolo" else "recognition")
            )
        ),
        scope=str(recognition.get("scope", "") or ctx.state_machine.active_scope or "inline"),
    )
    ctx.published_recognition_nodes.add(str(node_id))
    event_dict = event.to_dict()
    try:
        recognition.setdefault("metadata", {}) if isinstance(recognition.get("metadata"), dict) else recognition.__setitem__("metadata", {})
        if isinstance(recognition.get("metadata"), dict):
            recognition["metadata"]["detection_event_id"] = event.event_id
        recognition["detection_event_id"] = event.event_id
        recognition["event_id"] = event.event_id
    except Exception:
        pass
    ctx.emit_runtime_event("detection_event", node_id=node_id, detail=f"event_id={event.event_id} matched={event.matched} score={event.score:.3f}", state=str(ctx.control.state))

    # Opt-in producer dual-write. Existing EventBus remains the authoritative
    # runtime path; an explicitly supplied DetectionBus v2 mirrors supported
    # Watcher producers for parity inspection without migrating consumers.
    node_op = str(getattr(ctx.nodes.get(str(node_id)), "op", "") or "")
    if ctx.detection_bus_v2 is not None and node_op in {"watcher_template_match", "watcher_multi_template_match", "watcher_color_match", "watcher_multi_color_match", OCR_WATCHER_OP}:
        metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
        capture_source = recognition.get("capture_source") if isinstance(recognition.get("capture_source"), dict) else {}
        provider_id = str(
            recognition.get("headless_runtime_provider", "")
            or metadata.get("headless_runtime_provider", "")
            or metadata.get("provider_id", "")
            or capture_source.get("provider_id", "")
            or ""
        )
        ttl_override = int(event.ttl_ms or 0) or None
        if node_op == OCR_WATCHER_OP:
            point = dict(event.point) if isinstance(event.point, dict) else {}
            box = dict(event.box) if isinstance(event.box, dict) else {}
            publish_result = ctx.detection_bus_v2.publish(
                event_id=f"dbus_{event.event_id}",
                run_id=str(event.run_id or ctx.control.run_id or ""),
                frame_id=str(event.frame_id or ""),
                source="watcher.ocr_text",
                source_node=str(event.source_node or node_id),
                source_op=node_op,
                source_port=str(event.source_port or "result"),
                source_type="watcher",
                scope=str(event.scope or ctx.state_machine.active_scope or "inline"),
                state=str(ctx.state_machine.current_state or "default"),
                ttl_ms=ttl_override,
                timestamp_monotonic=float(event.timestamp_monotonic),
                timestamp_utc=str(event.timestamp or ""),
                coordinate_space=str(event.coordinate_space or "screen"),
                payload={
                    "matched": bool(event.matched),
                    "score": float(event.score or 0.0),
                    "confidence": float(recognition.get("confidence", event.score) or 0.0),
                    "threshold": float(event.threshold or 0.0),
                    "text": str(recognition.get("text", "") or ""),
                    "lines": list(recognition.get("lines", [])) if isinstance(recognition.get("lines"), list) else [],
                    "words": [dict(item) for item in recognition.get("words", []) if isinstance(item, dict)] if isinstance(recognition.get("words"), list) else [],
                    "boxes": [dict(item) for item in recognition.get("boxes", []) if isinstance(item, dict)] if isinstance(recognition.get("boxes"), list) else [],
                    "point": point,
                    "box": box,
                    "result_type": "watcher_ocr_text",
                    "watcher_outcome": str(recognition.get("watcher_outcome", "") or ""),
                    "backend": str(recognition.get("backend", metadata.get("backend_id", "")) or ""),
                    "predicate_reason": str(recognition.get("predicate_reason", metadata.get("predicate_reason", "")) or ""),
                    "read_only_result": True,
                    "legacy_event_id": str(event.event_id),
                },
                target_provenance={
                    "read_only": True,
                    "legacy_event_id": str(event.event_id),
                    "frame_id": str(event.frame_id or ""),
                    "coordinate_space": str(event.coordinate_space or "screen"),
                    "region": dict(recognition.get("source_region", {})) if isinstance(recognition.get("source_region"), dict) else {},
                    "point": point,
                    "box": box,
                },
            )
        elif node_op in {"watcher_color_match", "watcher_multi_color_match"}:
            color_fields = (
                build_watcher_multi_color_detection_bus_publish_fields(
                    recognition=recognition,
                    legacy_event=event,
                    legacy_event_dict=event_dict,
                    provider_id=provider_id,
                )
                if node_op == "watcher_multi_color_match"
                else build_watcher_color_detection_bus_publish_fields(
                    recognition=recognition,
                    legacy_event=event,
                    legacy_event_dict=event_dict,
                    provider_id=provider_id,
                )
            )
            publish_result = ctx.detection_bus_v2.publish(
                event_id=f"dbus_{event.event_id}",
                run_id=str(event.run_id or ctx.control.run_id or ""),
                frame_id=str(event.frame_id or ""),
                source=str(
                    color_fields.get(
                        "source",
                        "watcher.multi_color_match" if node_op == "watcher_multi_color_match" else "watcher.color_match",
                    )
                ),
                source_node=str(event.source_node or node_id),
                source_op=node_op,
                source_port=str(event.source_port or "result"),
                source_type="watcher",
                scope=str(event.scope or ctx.state_machine.active_scope or "inline"),
                state=str(ctx.state_machine.current_state or "default"),
                ttl_ms=ttl_override,
                timestamp_monotonic=float(event.timestamp_monotonic),
                timestamp_utc=str(event.timestamp or ""),
                coordinate_space=str(event.coordinate_space or "screen"),
                payload=dict(color_fields.get("payload", {})),
                target_provenance=dict(color_fields.get("target_provenance", {})),
            )
        else:
            point = dict(event.point) if isinstance(event.point, dict) else {}
            box = dict(event.box) if isinstance(event.box, dict) else {}
            multi_candidates = deepcopy(recognition.get("candidates", [])) if isinstance(recognition.get("candidates"), list) else []
            matched_index = int(recognition.get("matched_index", -1) if recognition.get("matched_index") is not None else -1)
            template_priority = int(recognition.get("template_priority", 0) or 0)
            if template_priority == 0 and 0 <= matched_index < len(multi_candidates):
                selected_candidate = multi_candidates[matched_index] if isinstance(multi_candidates[matched_index], dict) else {}
                template_priority = int(selected_candidate.get("priority", 0) or 0)
            publish_result = ctx.detection_bus_v2.publish(
                event_id=f"dbus_{event.event_id}",
                run_id=str(event.run_id or ctx.control.run_id or ""),
                frame_id=str(event.frame_id or ""),
                source=("watcher.multi_template_match" if node_op == "watcher_multi_template_match" else "watcher.template_match"),
                source_node=str(event.source_node or node_id),
                source_op=node_op,
                source_port=str(event.source_port or "result"),
                source_type="watcher",
                scope=str(event.scope or ctx.state_machine.active_scope or "inline"),
                state=str(ctx.state_machine.current_state or "default"),
                ttl_ms=ttl_override,
                timestamp_monotonic=float(event.timestamp_monotonic),
                timestamp_utc=str(event.timestamp or ""),
                coordinate_space=str(event.coordinate_space or "screen"),
                payload={
                    "matched": bool(event.matched),
                    "score": float(event.score or 0.0),
                    "threshold": float(event.threshold or 0.0),
                    "point": point,
                    "box": box,
                    "result_type": str(event.result_type or recognition.get("result_type", "")),
                    "watcher_outcome": str(recognition.get("watcher_outcome", "") or ""),
                    "matched_template": str(recognition.get("matched_template", "") or ""),
                    "matched_index": matched_index,
                    "selection_mode": str(recognition.get("selection_mode", "") or ""),
                    "template_priority": template_priority,
                    "candidate_count": len(multi_candidates) if multi_candidates else int((metadata.get("candidate_count", 0) or 0)),
                    "candidates": multi_candidates,
                    "legacy_event_id": str(event.event_id),
                    "legacy_schema_version": str(event_dict.get("schema_version", "")),
                },
                target_provenance={
                    "anchor": "box.center" if box else ("point" if point else ""),
                    "legacy_event_id": str(event.event_id),
                    "frame_id": str(event.frame_id or ""),
                    "capture_provider": provider_id,
                    "coordinate_space": str(event.coordinate_space or "screen"),
                    "point": point,
                    "box": box,
                    "matched_template": str(recognition.get("matched_template", "") or ""),
                    "matched_index": matched_index,
                },
            )
        publish_record = {
            "node_id": str(node_id),
            "node_op": node_op,
            "legacy_event": event_dict,
            "detection_bus_publish": publish_result,
        }
        ctx.detection_bus_v2_publish_results.append(publish_record)
        if bool(publish_result.get("ok", False)):
            envelope = publish_result.get("envelope") if isinstance(publish_result.get("envelope"), dict) else {}
            recognition.setdefault("metadata", {})
            if isinstance(recognition.get("metadata"), dict):
                recognition["metadata"]["detection_bus_v2_event_id"] = str(envelope.get("event_id", ""))
                recognition["metadata"]["detection_bus_v2_dual_write"] = True
            recognition["detection_bus_v2_event_id"] = str(envelope.get("event_id", ""))
            recognition["detection_bus_v2_dual_write"] = True
            ctx.emit_runtime_event(
                "detection_bus_v2_publish",
                node_id=node_id,
                detail=f"event_id={envelope.get('event_id', '')} legacy_event_id={event.event_id}",
                state=str(ctx.control.state),
            )
    if ctx.detection_bus_v2 is not None and node_op == OCR_RUNTIME_OP:
        metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
        point = dict(event.point) if isinstance(event.point, dict) else {}
        box = dict(event.box) if isinstance(event.box, dict) else {}
        publish_result = ctx.detection_bus_v2.publish(
            event_id=f"dbus_{event.event_id}",
            run_id=str(event.run_id or ctx.control.run_id or ""),
            frame_id=str(event.frame_id or ""),
            source="vision.ocr_read",
            source_node=str(event.source_node or node_id),
            source_op=OCR_RUNTIME_OP,
            source_port=str(event.source_port or "result"),
            source_type="ocr",
            scope=str(event.scope or ctx.state_machine.active_scope or "inline"),
            state=str(ctx.state_machine.current_state or "default"),
            ttl_ms=int(event.ttl_ms or ctx.ocr_detection_bus_ttl_ms or 1000),
            timestamp_monotonic=float(event.timestamp_monotonic),
            timestamp_utc=str(event.timestamp or ""),
            coordinate_space=str(event.coordinate_space or "screen"),
            payload={
                "matched": bool(event.matched),
                "score": float(event.score or 0.0),
                "confidence": float(recognition.get("confidence", event.score) or 0.0),
                "threshold": float(event.threshold or 0.0),
                "text": str(recognition.get("text", "") or ""),
                "lines": list(recognition.get("lines", [])) if isinstance(recognition.get("lines"), list) else [],
                "words": [dict(item) for item in recognition.get("words", []) if isinstance(item, dict)] if isinstance(recognition.get("words"), list) else [],
                "boxes": [dict(item) for item in recognition.get("boxes", []) if isinstance(item, dict)] if isinstance(recognition.get("boxes"), list) else [],
                "point": point,
                "box": box,
                "result_type": "ocr",
                "backend": str(recognition.get("backend", metadata.get("backend_id", "")) or ""),
                "predicate_reason": str(recognition.get("predicate_reason", metadata.get("predicate_reason", "")) or ""),
                "read_only_result": True,
                "legacy_event_id": str(event.event_id),
            },
            target_provenance={
                "read_only": True,
                "legacy_event_id": str(event.event_id),
                "frame_id": str(event.frame_id or ""),
                "coordinate_space": str(event.coordinate_space or "screen"),
                "region": dict(recognition.get("source_region", {})) if isinstance(recognition.get("source_region"), dict) else {},
                "point": point,
                "box": box,
            },
        )
        publish_record = {
            "node_id": str(node_id),
            "node_op": node_op,
            "legacy_event": event_dict,
            "detection_bus_publish": publish_result,
            "ocr_runtime_contract": OCR_RUNTIME_FOUNDATION_CONTRACT,
        }
        ctx.detection_bus_v2_publish_results.append(publish_record)
        if bool(publish_result.get("ok", False)):
            envelope = publish_result.get("envelope") if isinstance(publish_result.get("envelope"), dict) else {}
            recognition.setdefault("metadata", {})
            if isinstance(recognition.get("metadata"), dict):
                recognition["metadata"]["detection_bus_v2_event_id"] = str(envelope.get("event_id", ""))
                recognition["metadata"]["detection_bus_v2_dual_write"] = True
            recognition["detection_bus_v2_event_id"] = str(envelope.get("event_id", ""))
            recognition["detection_bus_v2_dual_write"] = True
            ctx.emit_runtime_event(
                "ocr_detection_bus_v2_publish",
                node_id=node_id,
                detail=f"event_id={envelope.get('event_id', '')} text_len={len(str(recognition.get('text', '') or ''))}",
                state=str(ctx.control.state),
            )
    if ctx.detection_bus_v2 is not None and node_op in {YOLO_RUNTIME_OP, YOLO_WATCHER_OP}:
        metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
        point = dict(event.point) if isinstance(event.point, dict) else {}
        box = dict(event.box) if isinstance(event.box, dict) else {}
        publish_result = ctx.detection_bus_v2.publish(
            event_id=f"dbus_{event.event_id}",
            run_id=str(event.run_id or ctx.control.run_id or ""),
            frame_id=str(event.frame_id or ""),
            source="watcher.yolo_detect" if node_op == YOLO_WATCHER_OP else "vision.yolo_detect",
            source_node=str(event.source_node or node_id),
            source_op=node_op,
            source_port=str(event.source_port or "result"),
            source_type="watcher" if node_op == YOLO_WATCHER_OP else "yolo",
            scope=str(event.scope or ctx.state_machine.active_scope or "inline"),
            state=str(ctx.state_machine.current_state or "default"),
            ttl_ms=int(event.ttl_ms or ctx.yolo_detection_bus_ttl_ms or 1000),
            timestamp_monotonic=float(event.timestamp_monotonic),
            timestamp_utc=str(event.timestamp or ""),
            coordinate_space=str(event.coordinate_space or "screen"),
            payload={
                "matched": bool(event.matched),
                "score": float(event.score or 0.0),
                "confidence": float(recognition.get("confidence", event.score) or 0.0),
                "threshold": float(event.threshold or 0.0),
                "label": str(recognition.get("label", "") or ""),
                "class_id": int(recognition.get("class_id")) if recognition.get("class_id") is not None else -1,
                "detection_count": int(recognition.get("detection_count", 0) or 0),
                "detections": [dict(item) for item in recognition.get("detections", []) if isinstance(item, dict)] if isinstance(recognition.get("detections"), list) else [],
                "boxes": [dict(item) for item in recognition.get("boxes", []) if isinstance(item, dict)] if isinstance(recognition.get("boxes"), list) else [],
                "point": point,
                "box": box,
                "result_type": "watcher_yolo_detect" if node_op == YOLO_WATCHER_OP else "yolo",
                "backend": str(recognition.get("backend", metadata.get("backend_id", "")) or ""),
                "predicate_reason": str(recognition.get("predicate_reason", "") or ""),
                "read_only_result": True,
                "legacy_event_id": str(event.event_id),
            },
            target_provenance={
                "read_only": True,
                "legacy_event_id": str(event.event_id),
                "frame_id": str(event.frame_id or ""),
                "coordinate_space": str(event.coordinate_space or "screen"),
                "region": dict(recognition.get("source_region", {})) if isinstance(recognition.get("source_region"), dict) else {},
                "point": point,
                "box": box,
                "label": str(recognition.get("label", "") or ""),
                "class_id": int(recognition.get("class_id")) if recognition.get("class_id") is not None else -1,
            },
        )
        publish_record = {
            "node_id": str(node_id),
            "node_op": node_op,
            "legacy_event": event_dict,
            "detection_bus_publish": publish_result,
            "yolo_runtime_contract": YOLO_RUNTIME_FOUNDATION_CONTRACT,
            "yolo_watcher_monitor_contract": YOLO_WATCHER_MONITOR_LIMITED_CONTRACT if node_op == YOLO_WATCHER_OP else "",
        }
        ctx.detection_bus_v2_publish_results.append(publish_record)
        if bool(publish_result.get("ok", False)):
            envelope = publish_result.get("envelope") if isinstance(publish_result.get("envelope"), dict) else {}
            recognition.setdefault("metadata", {})
            if isinstance(recognition.get("metadata"), dict):
                recognition["metadata"]["detection_bus_v2_event_id"] = str(envelope.get("event_id", ""))
                recognition["metadata"]["detection_bus_v2_dual_write"] = True
            recognition["detection_bus_v2_event_id"] = str(envelope.get("event_id", ""))
            recognition["detection_bus_v2_dual_write"] = True
            ctx.emit_runtime_event(
                "yolo_detection_bus_v2_publish",
                node_id=node_id,
                detail=f"event_id={envelope.get('event_id', '')} detections={int(recognition.get('detection_count', 0) or 0)}",
                state=str(ctx.control.state),
            )
    return event_dict


def _run_global_watcher_scheduler_tick(
    ctx: _RunnerContext,
    reason: str, handoff_targets: frozenset[str] = frozenset(),
) -> GlobalWatcherTrigger | None:
    if not ctx.global_watcher_scheduler.active:
        return None

    def _probe_global_watcher(watcher: Any, frame_id: str) -> GlobalWatcherObservation:
        watch_node = ctx.nodes[str(getattr(watcher, "watch_node", "") or "")]
        if str(getattr(watch_node, "op", "") or "") == OCR_WATCHER_OP:
            hit, detail, recognition = _execute_ocr_node(ctx, watch_node, frame_id=frame_id)
            return GlobalWatcherObservation(ok=True, matched=bool(hit), recognition=dict(recognition), detail=str(detail or ""))
        if str(getattr(watch_node, "op", "") or "") == YOLO_WATCHER_OP:
            hit, detail, recognition = _execute_yolo_node(ctx, watch_node, frame_id=frame_id)
            return GlobalWatcherObservation(ok=True, matched=bool(hit), recognition=dict(recognition), detail=str(detail or ""))
        if ctx.watcher_probe_executor is not None and not ctx.self_check:
            corridor_watch = None
            # Only interruptible movement needs forced WGC samples. A rearm-only probe
            # watches for disappearance while the child is settling its own confirmation.
            if (
                watcher.target_node in handoff_targets
                and ctx.active_stage_cycle is not None
                and watcher.target_node in ctx.default_handoff_nodes.get(ctx.active_stage_cycle["capability_node_id"], ())
            ):
                corridor_watch = ctx.active_stage_cycle.get("corridor_watch")
            if corridor_watch:
                watch_node = replace(watch_node, params={**watch_node.params, "_corridor_watch": corridor_watch})
            # Global cadence/stability/cooldown belong to the existing
            # scheduler; a shared product probe can supply one frame only.
            probe_global = getattr(ctx.watcher_probe_executor, 'observe_global', None)
            if callable(probe_global):
                probe_result = probe_global(watch_node, ctx.plan, cycle_id=frame_id)
            else:
                probe_once = getattr(ctx.watcher_probe_executor, 'observe_once', ctx.watcher_probe_executor)
                probe_result = probe_once(watch_node, ctx.plan)
            recognition = dict(probe_result.recognition_result or {})
            ctx.recognition_flight_recorder.record(
                watch_node.id, watch_node.op, ctx.visited.total, recognition, probe_result.detail, probe_result.frame,
            )
            corridor_observation = recognition.get("corridor_watch")
            if corridor_watch and corridor_observation:
                ctx.active_stage_cycle["corridor_last_observation"] = {
                    **corridor_observation,
                    "frame_id": recognition.get("frame_id"),
                    "captured_at_monotonic": recognition.get("captured_at_monotonic"),
                }
            if (
                bool(probe_result.ok)
                and ctx.active_stage_cycle is not None
                and ctx.active_stage_cycle.get("state") == "ACTIVE"
                and recognition.get("frame_id")
            ):
                wid = str(getattr(watcher, "id", "") or "")
                by_w = ctx.active_stage_cycle["before_observations_by_watcher"]
                latest_by_w = ctx.active_stage_cycle.setdefault("latest_observations_by_watcher", {})
                disarmed_carryover = bool(
                    getattr(watcher, "rearm_on_disappear", False)
                    and not ctx.global_watcher_scheduler.is_armed(wid)
                    and probe_result.matched
                )
                if wid and not disarmed_carryover:
                    rec_copy = deepcopy(recognition)
                    rec_copy["matched"] = bool(probe_result.matched)
                    rec_copy["hit"] = bool(probe_result.matched)
                    latest_by_w[wid] = deepcopy(rec_copy)
                    if wid not in by_w:
                        by_w[wid] = rec_copy
                        if ctx.active_stage_cycle.get("before_observation") is None:
                            ctx.active_stage_cycle["before_observation"] = deepcopy(rec_copy)
            return GlobalWatcherObservation(
                ok=bool(probe_result.ok),
                matched=bool(probe_result.matched),
                recognition=recognition,
                detail=str(probe_result.detail or ""),
            )
        hit, detail, recognition = ctx.mock_probe(watch_node, ctx.plan)
        if ctx.self_check:
            hit = True
            recognition["matched"] = True
            recognition["hit"] = True
            recognition["forced_success_by_self_check"] = True
        return GlobalWatcherObservation(ok=True, matched=bool(hit), recognition=dict(recognition), detail=str(detail or ""))

    phase_epoch = ctx.state_machine.transition_count
    rearm_target = (
        ctx.active_handoff_episode["handoff_node_id"]
        if ctx.active_handoff_episode is not None and ctx.active_handoff_episode["phase_identity"][2] == phase_epoch
        else ""
    )
    triggers = ctx.global_watcher_scheduler.tick(
        _probe_global_watcher,
        active_scope=ctx.state_machine.admitted_monitor_scope() if handoff_targets or rearm_target else "",
        phase_epoch=phase_epoch, phase_entered_at=ctx.state_machine.phase_entered_monotonic,
        handoff_targets=handoff_targets,
        rearm_handoff_target=rearm_target,
    )
    jump_target = ""
    winner = None
    for trigger in triggers:
        if trigger.action == GLOBAL_WATCHER_HANDOFF_ACTION:
            if not trigger.fresh(time.monotonic(), phase_epoch):
                status = "stale_observation"
                ctx.global_watcher_scheduler.release_unselected_handoff(trigger.watcher_id, reason=status)
            elif winner is not None:
                status = "competing_condition"
                ctx.global_watcher_scheduler.release_unselected_handoff(trigger.watcher_id, reason=status)
            else:
                winner = trigger
                status = "selected"
            ctx.emit_runtime_event("global_watcher_handoff_candidate", node_id=trigger.watch_node,
                detail=status, outcome=status, watcher_id=trigger.watcher_id, priority=trigger.priority,
                frame_id=trigger.frame_id, target_node=trigger.target_node, phase_epoch=phase_epoch)
            continue
        recognition = dict(trigger.recognition)
        recognition["matched"] = True
        recognition["hit"] = True
        recognition["watcher_outcome"] = "global_triggered"
        recognition["global_watcher_action"] = trigger.action
        recognition["global_watcher_target_node"] = trigger.target_node
        result_key = f"global_watcher:{trigger.watcher_id}"
        ctx.recognition_results[result_key] = recognition
        event_dict = _publish_detection_event_for_recognition(ctx, trigger.watch_node, recognition)
        ctx.published_recognition_nodes.add(result_key)
        ctx.data_outputs[result_key] = {
            **_probe_data_outputs(recognition),
            "global_watcher_id": trigger.watcher_id,
            "global_watcher_name": trigger.watcher_name,
            "action": trigger.action,
            "target_node": trigger.target_node,
            "frame_id": trigger.frame_id,
            "detection_event": event_dict,
        }
        detail = (
            f"watcher={trigger.watcher_id} action={trigger.action} "
            f"target={trigger.target_node or '-'} frame={trigger.frame_id} reason={reason}"
        )
        ctx.logs.append(f"[GLOBAL_WATCHER] {detail}")
        ctx.emit_runtime_event(
            "global_watcher_trigger",
            node_id=trigger.watch_node,
            detail=detail,
            state=str(ctx.control.state),
            watcher_id=trigger.watcher_id,
            watcher_name=trigger.watcher_name,
            action=trigger.action,
            target_node=trigger.target_node,
            frame_id=trigger.frame_id,
            priority=trigger.priority,
        )
        if trigger.action == "jump" and not jump_target:
            jump_target = trigger.target_node
    if jump_target:
        ctx.pending_global_watcher_jump = jump_target
    return winner


def watcher(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    gate = _scope_gate_for_runtime_node(
        node,
        active_scope=str(ctx.state_machine.active_scope or ctx.state_machine.scope_for_state() or "inline"),
    )
    if bool(gate.get("accepted", True)):
        if node.op == OCR_WATCHER_OP:
            hit, detail, recognition = _execute_ocr_node(ctx, node)
            recognition = _apply_scope_gate_to_recognition(recognition, gate)
            detail = f"[WATCHER_OCR] {detail}"
        elif node.op == YOLO_WATCHER_OP:
            hit, detail, recognition = _execute_yolo_node(ctx, node)
            recognition = _apply_scope_gate_to_recognition(recognition, gate)
            detail = f"[WATCHER_YOLO] {detail}"
        elif ctx.watcher_probe_executor is not None and not ctx.self_check:
            try:
                probe_result = ctx.watcher_probe_executor(node, ctx.plan)
            except Exception as exc:
                return _Stop(False, f"watcher probe exception at {ctx.current}: {exc}",
                )

            hit = bool(probe_result.ok and probe_result.matched)
            detail = probe_result.detail or f"matched={hit}"
            recognition = dict(probe_result.recognition_result or {})
            if recognition.get("watcher_outcome") not in {"cooldown", "disarmed_waiting_disappear", "cancelled"}:
                ctx.recognition_flight_recorder.record(
                    node.id, node.op, ctx.visited.total, recognition, detail, probe_result.frame,
                )
            if not recognition:
                if bool(ctx.plan.settings.get("real_input") or ctx.plan.settings.get("real_perception")):
                    return _Stop(False, f"WATCHER_REAL_RECOGNITION_REQUIRED at {ctx.current}")

                recognition = _make_scope_mismatch_recognition(node, gate) if not hit else ctx.mock_probe(node, ctx.plan)[2]
            if bool(ctx.plan.settings.get("real_input") or ctx.plan.settings.get("real_perception")):
                hit = bool(hit and recognition.get("ok", True) and recognition.get("matched", False))
            recognition = _apply_scope_gate_to_recognition(recognition, gate)
            detail = f"[WATCHER_HEADLESS] {detail}"
        else:
            if not ctx.self_check and bool(ctx.plan.settings.get("real_input") or ctx.plan.settings.get("real_perception")):
                return _Stop(False, f"WATCHER_REAL_PROBE_REQUIRED at {ctx.current}: {node.op}")

            hit, detail, recognition = _run_mock_watcher_probe(node, ctx.plan, self_check=ctx.self_check, skip_wait=ctx.skip_wait, watcher_states=ctx.watcher_states)
            recognition = _apply_scope_gate_to_recognition(recognition, gate)
            if ctx.self_check:
                detail += " | forced_success_by_self_check"
    else:
        hit = False
        recognition = _make_scope_mismatch_recognition(node, gate)
        detail = (
            f"scope={gate.get('effective_scope', '') or '-'} active_scope={gate.get('active_scope', '') or '-'} "
            f"scope_policy={gate.get('scope_policy', '')} scope_gate_accepted=False reason={gate.get('rejection_reason', '') or 'scope_mismatch'}"
        )
    outcome = "success" if hit else "failure"
    ctx.recognition_results[ctx.current] = dict(recognition)
    # Publish watcher detections before downstream monitor nodes only
    # when a V4.30.2+ Monitor DetectionBus prototype is explicitly enabled.
    # Publish-only V4.30.1 behavior remains unchanged.
    if bool(
        ctx.detection_bus_v2_monitor_query_claim
        or ctx.detection_bus_v2_monitor_ack_on_legacy_accept
        or ctx.detection_bus_v2_monitor_result_projection
        or ctx.detection_bus_v2_monitor_shadow_route_decision
        or ctx.detection_bus_v2_monitor_wait_event_dynamic_query_claim
        or ctx.detection_bus_v2_monitor_wait_event_result_projection
        or ctx.detection_bus_v2_monitor_wait_event_guarded_ack
        or ctx.detection_bus_v2_monitor_wait_event_shadow_route_decision
    ):
        _publish_detection_event_for_recognition(ctx, ctx.current, ctx.recognition_results[ctx.current])
    ctx.data_outputs[ctx.current] = _probe_data_outputs(ctx.recognition_results[ctx.current])
    ctx.data_outputs[ctx.current]["watcher_name"] = str(node.params.get("watcher_name", ctx.current))
    ctx.data_outputs[ctx.current]["watcher_v2"] = True
    ctx.data_outputs[ctx.current]["watcher_outcome"] = recognition.get("watcher_outcome", "found" if hit else "timeout")
    ctx.data_outputs[ctx.current]["watcher_attempts"] = recognition.get("watcher_attempts", 1)
    ctx.data_outputs[ctx.current]["watcher_elapsed_ms"] = recognition.get("watcher_elapsed_ms", 0)
    ctx.data_outputs[ctx.current]["stable_hits_required"] = recognition.get("stable_hits_required", 1)
    ctx.data_outputs[ctx.current]["stable_hits_current"] = recognition.get("stable_hits_current", 1 if hit else 0)
    ctx.data_outputs[ctx.current]["watcher_cooldown"] = recognition.get("watcher_cooldown", 0.0)
    ctx.data_outputs[ctx.current]["cooldown_ms"] = recognition.get("cooldown_ms", 0)
    ctx.data_outputs[ctx.current]["cooldown_remaining_ms"] = recognition.get("cooldown_remaining_ms", 0)
    ctx.data_outputs[ctx.current]["rearm_on_disappear"] = recognition.get("rearm_on_disappear", False)
    ctx.data_outputs[ctx.current]["armed"] = recognition.get("armed", True)
    ctx.data_outputs[ctx.current]["suppressed_by_cooldown"] = recognition.get("suppressed_by_cooldown", False)
    ctx.data_outputs[ctx.current]["suppressed_by_disarmed"] = recognition.get("suppressed_by_disarmed", False)
    ctx.data_outputs[ctx.current]["rearmed_by_disappear"] = recognition.get("rearmed_by_disappear", False)
    ctx.data_outputs[ctx.current]["scope"] = recognition.get("scope", "")
    ctx.data_outputs[ctx.current]["declared_scope"] = recognition.get("declared_scope", "")
    ctx.data_outputs[ctx.current]["incoming_scope"] = recognition.get("incoming_scope", "")
    ctx.data_outputs[ctx.current]["effective_scope"] = recognition.get("effective_scope", "")
    ctx.data_outputs[ctx.current]["active_scope"] = recognition.get("active_scope", "")
    ctx.data_outputs[ctx.current]["scope_policy"] = recognition.get("scope_policy", "explicit_or_any")
    ctx.data_outputs[ctx.current]["scope_gate"] = dict(gate)
    ctx.data_outputs[ctx.current]["scope_gate_accepted"] = bool(gate.get("accepted", True))
    ctx.data_outputs[ctx.current]["scope_gate_rejection_reason"] = str(gate.get("rejection_reason", "") or "")
    prefix = "[SELF_CHECK] watcher bypass" if ctx.self_check else "[WATCHER]"
    ctx.logs.append(f"{prefix} {ctx.current} {node.op} {detail}")
    return _StepResult(outcome=outcome, detail=detail)


def yolo(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    request = build_yolo_backend_request(node, ctx.plan)
    _yolo_hit, _yolo_detail, recognition = _execute_yolo_node(ctx, node)
    prefix = "[SELF_CHECK] YOLO" if ctx.self_check else "[YOLO]"
    outcome = "success" if bool(recognition.get("matched", False)) else "failure"
    evaluated_recognition_miss = (
        not ctx.self_check and recognition.get("backend_ok") is True and bool(recognition.get("frame_id"))
    )
    ctx.recognition_results[ctx.current] = dict(recognition)
    detection_event = _publish_detection_event_for_recognition(ctx, ctx.current, ctx.recognition_results[ctx.current])
    ctx.data_outputs[ctx.current] = _probe_data_outputs(ctx.recognition_results[ctx.current])
    ctx.data_outputs[ctx.current].update({
        "yolo_request": request.to_dict(),
        "detection_event": detection_event,
        "detections": list(recognition.get("detections", [])),
        "detection_count": int(recognition.get("detection_count", 0) or 0),
        "label": str(recognition.get("label", "") or ""),
        "class_id": int(recognition.get("class_id")) if recognition.get("class_id") is not None else -1,
    })
    detail = (
        f"backend={recognition.get('backend', '-') or '-'} ok={recognition.get('backend_ok', False)} "
        f"matched={recognition.get('matched', False)} detections={int(recognition.get('detection_count', 0) or 0)} "
        f"label={recognition.get('label', '') or '-'} confidence={float(recognition.get('confidence', 0.0) or 0.0):.3f} "
        f"selection={request.selection_mode}"
    )
    if _yolo_detail:
        detail += f" {_yolo_detail}"
    ctx.logs.append(f"{prefix} {ctx.current} {detail}")
    ctx.emit_runtime_event(
        "yolo_result",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        matched=bool(recognition.get("matched", False)),
        confidence=float(recognition.get("confidence", 0.0) or 0.0),
        detection_count=int(recognition.get("detection_count", 0) or 0),
        label=str(recognition.get("label", "") or ""),
        backend=str(recognition.get("backend", "") or ""),
        read_only=True,
    )
    return _StepResult(outcome=outcome, detail=detail, evaluated_recognition_miss=evaluated_recognition_miss)


def ocr(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    request = build_ocr_backend_request(node, ctx.plan)
    _ocr_hit, _ocr_detail, recognition = _execute_ocr_node(ctx, node)
    prefix = "[SELF_CHECK] OCR" if ctx.self_check else "[OCR]"
    outcome = "success" if bool(recognition.get("matched", False)) else "failure"
    evaluated_recognition_miss = (
        not ctx.self_check and recognition.get("backend_ok") is True and bool(recognition.get("frame_id"))
    )
    ctx.recognition_results[ctx.current] = dict(recognition)
    detection_event = _publish_detection_event_for_recognition(ctx, ctx.current, ctx.recognition_results[ctx.current])
    ctx.data_outputs[ctx.current] = _probe_data_outputs(ctx.recognition_results[ctx.current])
    ctx.data_outputs[ctx.current]["ocr_request"] = request.to_dict()
    ctx.data_outputs[ctx.current]["detection_event"] = detection_event
    if outcome == "failure":
        expected = bounded_failure_summary_text(request.expected_text)[:160]
        actual = bounded_failure_summary_text(recognition.get("text", ""))[:160]
        ctx.data_outputs[ctx.current]["detail"] = f'expected="{expected}" actual="{actual}"'
    detail = (
        f"backend={recognition.get('backend', '-') or '-'} ok={recognition.get('backend_ok', False)} "
        f"matched={recognition.get('matched', False)} confidence={float(recognition.get('confidence', 0.0) or 0.0):.3f} "
        f"text_len={len(str(recognition.get('text', '') or ''))} mode={request.match_mode} "
        f"reason={recognition.get('predicate_reason', '') or '-'}"
    )
    if _ocr_detail:
        detail += f" {_ocr_detail}"
    ctx.logs.append(f"{prefix} {ctx.current} {detail}")
    ctx.emit_runtime_event(
        "ocr_result",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        matched=bool(recognition.get("matched", False)),
        confidence=float(recognition.get("confidence", 0.0) or 0.0),
        text_length=len(str(recognition.get("text", "") or "")),
        backend=str(recognition.get("backend", "") or ""),
        read_only=True,
    )
    return _StepResult(outcome=outcome, detail=detail, evaluated_recognition_miss=evaluated_recognition_miss)


def probe(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    evaluated_recognition_miss = False
    if ctx.self_check:
        hit, detail, recognition = ctx.mock_probe(node, ctx.plan)
        detail += " | forced_success_by_self_check"
        recognition["matched"] = True
        recognition["hit"] = True
        recognition["forced_success_by_self_check"] = True
        ctx.recognition_results[ctx.current] = dict(recognition)
        _publish_detection_event_for_recognition(ctx, ctx.current, ctx.recognition_results[ctx.current])
        ctx.data_outputs[ctx.current] = _probe_data_outputs(recognition)
        ctx.logs.append(f"[SELF_CHECK] probe bypass node={ctx.current} op={node.op} {detail}")
        outcome = "success"
    elif ctx.probe_executor is not None:
        try:
            probe_result = ctx.probe_with_health(node, ctx.plan)
        except Exception as exc:
            return _Stop(False, f"real probe exception at {ctx.current}: {exc}",
            )

        detail = probe_result.detail or f"matched={probe_result.matched}"
        outcome = "success" if probe_result.ok and probe_result.matched else "failure"
        if probe_result.recognition_result:
            rec_payload = dict(probe_result.recognition_result)
            evaluated_recognition_miss = probe_result.ok and bool(rec_payload.get("frame_id"))
            if node.op.startswith("wait_") and not probe_result.matched and probe_result.ok:
                rec_payload.setdefault("timed_out", True)
                rec_payload.setdefault("observation_window_completed", True)
            ctx.recognition_results[ctx.current] = rec_payload
            ctx.record_orchestrator_observation(node, rec_payload)
            _publish_detection_event_for_recognition(ctx, ctx.current, ctx.recognition_results[ctx.current])
            ctx.data_outputs[ctx.current] = _probe_data_outputs(rec_payload)
        ctx.logs.append(f"[PROBE_REAL] {ctx.current} {node.op} outcome={outcome} {detail}".rstrip())
    else:
        if ctx.real_observation:
            return _Stop(False, f"REAL_PROBE_REQUIRED at {ctx.current}: {node.op}",
            )

        hit, detail, recognition = ctx.mock_probe(node, ctx.plan)
        outcome = "success" if hit else "failure"
        ctx.recognition_results[ctx.current] = dict(recognition)
        _publish_detection_event_for_recognition(ctx, ctx.current, ctx.recognition_results[ctx.current])
        ctx.data_outputs[ctx.current] = _probe_data_outputs(recognition)
        ctx.logs.append(f"[PROBE] {ctx.current} {node.op} {detail}")
    return _StepResult(outcome=outcome, detail=detail, evaluated_recognition_miss=evaluated_recognition_miss)
