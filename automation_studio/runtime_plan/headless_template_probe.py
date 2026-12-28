from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .capture_contract import FrameSnapshot, HEADLESS_FRAME_SCHEMA
from .models import explicit_float_value
from automation_studio.services.opencv_image_io import decode_cv_image_file

HEADLESS_TEMPLATE_PROBE_SCHEMA = "headless_template_probe_v0_1"
TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE = "template_match_headless_probe_prototype_v0_1"
HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD = "headless_template_coordinate_parity_guard_v0_1"
HEADLESS_TEMPLATE_COORDINATE_CONTRACT = "screen_center_from_frame_region_offset_v0_1"
HEADLESS_TEMPLATE_PROBE_JSON = "headless_template_probe.json"
HEADLESS_TEMPLATE_PROBE_TXT = "headless_template_probe.txt"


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


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _frame_evidence_origin(frame: FrameSnapshot) -> str:
    metadata = dict(getattr(frame, "metadata", {}) or {})
    source = str(getattr(frame, "source", "") or "").lower()
    provider = str(getattr(frame, "provider_id", "") or "").lower()
    if (
        bool(metadata.get("synthetic"))
        or bool(metadata.get("synthetic_test"))
        or bool(metadata.get("synthetic_self_test"))
        or source.startswith("synthetic")
        or provider.startswith("synthetic")
    ):
        return "synthetic"
    return "real_capture"


@dataclass(frozen=True)
class HeadlessTemplateProbeResult:
    ok: bool
    matched: bool
    score: float = 0.0
    threshold: float = 0.85
    center: tuple[int, int] | None = None
    box: dict[str, int] = field(default_factory=dict)
    detail: str = ""
    error: str = ""
    template_path: str = ""
    provider_id: str = ""
    recognition_result: dict[str, Any] = field(default_factory=dict)
    frame_manifest: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        if self.center is not None:
            payload["center"] = {"x": int(self.center[0]), "y": int(self.center[1])}
        return _jsonable(
            {
                "schema_version": HEADLESS_TEMPLATE_PROBE_SCHEMA,
                "prototype": TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE,
                **payload,
            }
        )


def _imports() -> tuple[Any | None, Any | None, str]:
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
        return cv2, np, ""
    except Exception as exc:  # pragma: no cover - depends on optional packages
        return None, None, str(exc)


def _frame_to_bgr(frame: FrameSnapshot, np: Any, cv2: Any) -> tuple[Any | None, str]:
    width = int(frame.width or 0)
    height = int(frame.height or 0)
    if width <= 0 or height <= 0:
        return None, "invalid frame size"
    data = frame.data or b""
    fmt = str(frame.pixel_format or "bgra8").lower()
    fmt = {"rgb": "rgb8", "bgr": "bgr8", "rgba": "rgba8", "bgra": "bgra8", "gray": "gray8",
           "rgb24": "rgb8", "bgr24": "bgr8", "rgba32": "rgba8", "bgra32": "bgra8"}.get(fmt, fmt)
    channels = {"bgra8": 4, "rgba8": 4, "bgr8": 3, "rgb8": 3, "gray8": 1}.get(fmt)
    if channels is None:
        return None, f"unsupported pixel_format={frame.pixel_format}"
    stride = int(frame.bytes_per_line or width * channels)
    if stride < width * channels:
        return None, "invalid frame row stride"
    required = stride * height
    if len(data) < required:
        return None, f"frame data too small: got={len(data)} required={required}"
    packed = data[:required] if stride == width * channels else b"".join(
        data[y*stride:y*stride+width*channels] for y in range(height)
    )
    arr = np.frombuffer(packed, dtype=np.uint8).reshape((height, width, channels)) if channels > 1 else np.frombuffer(packed, dtype=np.uint8).reshape((height, width))
    if fmt == "bgra8":
        return cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR), ""
    if fmt == "rgba8":
        return cv2.cvtColor(arr, cv2.COLOR_RGBA2BGR), ""
    if fmt == "rgb8":
        return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR), ""
    if fmt == "gray8":
        return cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR), ""
    return arr, ""


def evaluate_template_pixels(search, template, *, threshold: float, cv2) -> tuple[tuple[int, int] | None, dict[str, Any]]:
    """Measure the best position, the best peak outside its neighborhood, and the qualifying peak count."""
    _, deviation = cv2.meanStdDev(template)
    if deviation.max() < 1e-3:
        return None, {
            "score": 0.0,
            "second_best_score": None,
            "score_margin": None,
            "ambiguous_candidate_count": 0,
            "reason": "TEMPLATE_UNIFORM_OR_LOW_VARIANCE",
        }

    scores = cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED)
    _, score, _, best = cv2.minMaxLoc(scores)
    half_height, half_width = (size // 2 for size in template.shape[:2])
    suppressed = float("-inf")

    def suppress(x, y):
        # Nearby translations of the same footprint count as one candidate.
        scores[max(0, y - half_height):y + half_height + 1,
               max(0, x - half_width):x + half_width + 1] = suppressed

    suppress(*best)
    _, second, _, _ = cv2.minMaxLoc(scores)
    candidate_count = int(score >= threshold)
    if second >= threshold:
        # Rank the remaining threshold hits once, avoiding a full-map scan per peak.
        ys, xs = (scores >= threshold).nonzero()
        for index in (-scores[ys, xs]).argsort(kind="stable"):
            x, y = xs[index], ys[index]
            if float(scores[y, x]) >= threshold:
                candidate_count += 1
                suppress(x, y)

    return best, {
        "score": score,
        "second_best_score": second if second != suppressed else None,
        "score_margin": score - second if second != suppressed else None,
        "ambiguous_candidate_count": candidate_count,
    }


def match_template_on_headless_frame(
    *,
    frame: FrameSnapshot,
    template_path: str | Path,
    threshold: float = 0.85,
    require_unique: bool = False,
    node_id: str = "template_match",
    source: str = "headless_template_probe",
    metadata: dict[str, Any] | None = None,
) -> HeadlessTemplateProbeResult:
    """Run template_match against a pure-data FrameSnapshot.

    V4.20.2 prototype boundary:
      - accepts a pure FrameSnapshot, not QPixmap/QImage/QObject;
      - runs OpenCV/numpy matching only;
      - does not capture the screen by itself;
      - does not wire template_match into Runtime Worker by default.
    """

    cv2, np, import_error = _imports()
    template_path = Path(template_path)
    frame_manifest = frame.to_manifest(include_data=False)
    base_meta = {
        "headless_template_probe_prototype": TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE,
        "headless_frame_schema": HEADLESS_FRAME_SCHEMA,
        "no_qpixmap": True,
        "no_qimage": True,
        "no_qobject": True,
        "no_qt_capture_service": True,
        "worker_safe_candidate": True,
        "headless_template_coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
        "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
        "source": source,
        "node_id": node_id,
        **(dict(metadata or {})),
    }
    if cv2 is None or np is None:
        return HeadlessTemplateProbeResult(False, False, threshold=threshold, error=f"opencv/numpy unavailable: {import_error}", detail="headless template probe unavailable", template_path=str(template_path), provider_id=frame.provider_id, frame_manifest=frame_manifest, metadata=base_meta)
    if not template_path.exists():
        return HeadlessTemplateProbeResult(False, False, threshold=threshold, error=f"template file missing: {template_path}", detail="template file missing", template_path=str(template_path), provider_id=frame.provider_id, frame_manifest=frame_manifest, metadata=base_meta)
    capture_bgr, frame_error = _frame_to_bgr(frame, np, cv2)
    if capture_bgr is None:
        return HeadlessTemplateProbeResult(False, False, threshold=threshold, error=frame_error, detail=frame_error, template_path=str(template_path), provider_id=frame.provider_id, frame_manifest=frame_manifest, metadata=base_meta)
    template_bgr = decode_cv_image_file(template_path, flags=cv2.IMREAD_COLOR, cv2_module=cv2, np_module=np)
    if template_bgr is None:
        return HeadlessTemplateProbeResult(False, False, threshold=threshold, error="template decode failed", detail="template decode failed", template_path=str(template_path), provider_id=frame.provider_id, frame_manifest=frame_manifest, metadata=base_meta)
    fh, fw = capture_bgr.shape[:2]
    th, tw = template_bgr.shape[:2]
    if fw < tw or fh < th:
        err = f"template larger than frame: frame={fw}x{fh} template={tw}x{th}"
        return HeadlessTemplateProbeResult(False, False, threshold=threshold, error=err, detail=err, template_path=str(template_path), provider_id=frame.provider_id, frame_manifest=frame_manifest, metadata=base_meta)
    threshold = float(threshold)
    location, diagnostics = evaluate_template_pixels(capture_bgr, template_bgr, threshold=threshold, cv2=cv2)
    score = diagnostics["score"]
    ok = location is not None
    matched = ok and score >= threshold
    if require_unique and diagnostics["ambiguous_candidate_count"] > 1:
        matched = False
        location = None
        diagnostics["reason"] = "TEMPLATE_MATCH_AMBIGUOUS"
    offset_x = 0
    offset_y = 0
    if frame.region is not None and frame.coordinate_space in {"screen", "window_client"}:
        try:
            offset_x = int(frame.region[0])
            offset_y = int(frame.region[1])
        except Exception:
            offset_x = 0
            offset_y = 0
    center = None
    box, local_center, screen_center = {}, {}, {}
    if location is not None:
        local_left, local_top = location
        left, top = local_left + offset_x, local_top + offset_y
        center = (left + tw // 2, top + th // 2)
        screen_center = {"x": center[0], "y": center[1]}
        local_center = {"x": local_left + tw // 2, "y": local_top + th // 2}
        box = {
            "x": left,
            "y": top,
            "width": tw,
            "height": th,
            "left": left,
            "top": top,
            "right": left + tw,
            "bottom": top + th,
            "center_x": center[0],
            "center_y": center[1],
            "local_x": local_left,
            "local_y": local_top,
            "local_center_x": local_center["x"],
            "local_center_y": local_center["y"],
            "frame_offset_x": offset_x,
            "frame_offset_y": offset_y,
        }
    region_offset = {"x": offset_x, "y": offset_y}
    frame_size = {"width": int(fw), "height": int(fh)}
    template_size = {"width": int(tw), "height": int(th)}
    frame_region = list(frame.region) if frame.region is not None else None
    evidence_origin = _frame_evidence_origin(frame)
    recognition = {
        "schema_version": "recognition_result_v1",
        "schema": "recognition_result_v0",
        "result_type": "template_match",
        "evidence_origin": evidence_origin,
        "ok": ok,
        "matched": matched,
        "hit": matched,
        **diagnostics,
        "threshold": threshold,
        "point": dict(screen_center),
        "center": dict(screen_center),
        "box": box,
        "headless_template_coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
        "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
        "headless_runtime_provider": frame.provider_id,
        "headless_center": screen_center,
        "headless_box": dict(box),
        "headless_local_center": local_center,
        "region_offset": region_offset,
        "frame_size": frame_size,
        "template_size": template_size,
        "frame_region": frame_region,
        "coordinate_space": frame.coordinate_space or "screen",
        "source_node": node_id,
        "source_port": "result",
        "op": "template_match",
        "created_at": _now(),
        "capture_source": {
            "schema_version": "capture_source_ref_v1",
            "source": frame.source or "headless_frame",
            "provider_id": frame.provider_id,
            "coordinate_space": frame.coordinate_space,
            "region": list(frame.region) if frame.region is not None else None,
        },
        "metadata": {
            **base_meta,
            "template_path": str(template_path),
            "template_size": template_size,
            "frame_size": frame_size,
            "frame_region": frame_region,
            "region_offset": region_offset,
            "local_center": local_center,
            ("window_client_center" if frame.coordinate_space == "window_client" else "screen_center"): screen_center,
            "headless_center": screen_center,
            "headless_box": dict(box),
            "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
            "headless_template_coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
            "provider_id": frame.provider_id,
            "frame_manifest": frame_manifest,
            "evidence_origin": evidence_origin,
        },
    }
    reason = diagnostics.get("reason", "")
    detail = reason or (
        f"headless_template_probe matched={matched} score={score:.4f} threshold={threshold:g} "
        f"center=({center[0]},{center[1]}) provider={frame.provider_id or '-'}"
    )
    return HeadlessTemplateProbeResult(
        ok=ok,
        matched=matched,
        score=score,
        threshold=threshold,
        center=center,
        box=box,
        detail=detail,
        error=reason if not ok else "",
        template_path=str(template_path),
        provider_id=frame.provider_id,
        recognition_result=recognition,
        frame_manifest=frame_manifest,
        metadata=base_meta,
    )



def match_multi_template_on_headless_frame(
    *,
    frame: FrameSnapshot,
    candidates: list[dict[str, Any]],
    selection_mode: str = "priority_then_score",
    threshold: float = 0.85,
    node_id: str = "multi_template_match",
    op: str = "multi_template_match",
    source: str = "headless_multi_template_probe",
    metadata: dict[str, Any] | None = None,
) -> HeadlessTemplateProbeResult:
    """Evaluate every candidate on one immutable FrameSnapshot."""

    mode = str(selection_mode or "priority_then_score")
    if mode not in {"first_hit", "best_score", "priority_then_score"}:
        return HeadlessTemplateProbeResult(
            False,
            False,
            threshold=float(threshold),
            detail=f"unsupported multi-template selection_mode={mode}",
            error=f"unsupported multi-template selection_mode={mode}",
            provider_id=frame.provider_id,
            frame_manifest=frame.to_manifest(include_data=False),
            metadata=dict(metadata or {}),
        )

    evidence_origin = _frame_evidence_origin(frame)
    frame_manifest = frame.to_manifest(include_data=False)
    summaries: list[dict[str, Any]] = []
    evaluable_count = 0
    for index, raw_candidate in enumerate(list(candidates or [])):
        raw = dict(raw_candidate or {})
        enabled = bool(raw.get("enabled", True))
        candidate_threshold = explicit_float_value(raw.get("threshold"), float(threshold))
        priority = int(raw.get("priority", 0) or 0)
        name = str(
            raw.get("name", raw.get("resource_id", f"template_{index}"))
            or f"template_{index}"
        )
        path = str(raw.get("path", raw.get("template_path", "")) or "")
        summary: dict[str, Any] = {
            "index": index,
            "name": name,
            "path": path,
            "resource_id": str(raw.get("resource_id", "") or ""),
            "candidate_source": str(raw.get("candidate_source", "") or ""),
            "enabled": enabled,
            "priority": priority,
            "threshold": candidate_threshold,
            "matched": False,
            "score": 0.0,
            "center": {},
            "box": {},
            "evidence_origin": evidence_origin,
        }
        if not enabled:
            summary["error"] = "disabled"
            summaries.append(summary)
            continue
        if not path:
            summary["error"] = "template_path_missing"
            summaries.append(summary)
            continue
        result = match_template_on_headless_frame(
            frame=frame,
            template_path=path,
            threshold=candidate_threshold,
            node_id=node_id,
            source=source,
            metadata={
                **dict(metadata or {}),
                "multi_template_candidate": True,
                "multi_template_candidate_index": index,
                "multi_template_candidate_name": name,
            },
        )
        rec = dict(result.recognition_result or {})
        if result.ok:
            evaluable_count += 1
        summary.update(
            {
                "ok": bool(result.ok),
                "matched": bool(result.ok and result.matched),
                "score": float(result.score or 0.0),
                "center": dict(rec.get("center", {}) or {}),
                "box": dict(rec.get("box", {}) or {}),
                "template_size": dict(rec.get("template_size", {}) or {}),
                "error": str(result.error or ""),
            }
        )
        summaries.append(summary)

    if not summaries or evaluable_count <= 0:
        reason = (
            "multi-template probe has no candidates"
            if not summaries
            else "multi-template probe has no evaluable real candidates"
        )
        return HeadlessTemplateProbeResult(
            False,
            False,
            threshold=float(threshold),
            detail=reason,
            error=reason,
            provider_id=frame.provider_id,
            frame_manifest=frame_manifest,
            metadata={
                **dict(metadata or {}),
                "evidence_origin": evidence_origin,
                "candidates": summaries,
            },
        )

    hits = [item for item in summaries if bool(item.get("matched", False))]
    if mode == "first_hit":
        selected = hits[0] if hits else None
    elif mode == "best_score":
        selected = (
            max(
                hits,
                key=lambda item: (
                    float(item.get("score", 0.0) or 0.0),
                    int(item.get("priority", 0) or 0),
                    -int(item.get("index", 0) or 0),
                ),
            )
            if hits
            else None
        )
    else:
        selected = (
            max(
                hits,
                key=lambda item: (
                    int(item.get("priority", 0) or 0),
                    float(item.get("score", 0.0) or 0.0),
                    -int(item.get("index", 0) or 0),
                ),
            )
            if hits
            else None
        )

    debug_candidate = selected or max(
        summaries, key=lambda item: float(item.get("score", 0.0) or 0.0)
    )
    matched = selected is not None
    center = dict(debug_candidate.get("center", {}) or {})
    box = dict(debug_candidate.get("box", {}) or {})
    selected_threshold = explicit_float_value(debug_candidate.get("threshold"), float(threshold))
    score = float(debug_candidate.get("score", 0.0) or 0.0)
    matched_template = str((selected or {}).get("name", "") or "")
    matched_index = int(
        (selected or {}).get("index", -1) if selected is not None else -1
    )
    capture_source = {
        "schema_version": "capture_source_ref_v1",
        "source": frame.source or "headless_frame",
        "provider_id": frame.provider_id,
        "coordinate_space": frame.coordinate_space,
        "region": list(frame.region) if frame.region is not None else None,
    }
    recognition = {
        "schema_version": "recognition_result_v1",
        "schema": "recognition_result_v0",
        "result_type": "multi_template_match",
        "evidence_origin": evidence_origin,
        "ok": True,
        "matched": matched,
        "hit": matched,
        "score": score,
        "threshold": selected_threshold,
        "point": dict(center),
        "center": dict(center),
        "box": dict(box),
        "coordinate_space": frame.coordinate_space or "screen",
        "source_node": node_id,
        "source_port": "result",
        "op": str(op or "multi_template_match"),
        "matched_template": matched_template,
        "matched_index": matched_index,
        "selection_mode": mode,
        "candidates": summaries,
        "all_candidates_summary": summaries,
        "headless_template_coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
        "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
        "headless_runtime_provider": frame.provider_id,
        "headless_runtime_route": True,
        "capture_source": capture_source,
        "metadata": {
            **dict(metadata or {}),
            "multi_template_real_executor": True,
            "evidence_origin": evidence_origin,
            "candidate_count": len(summaries),
            "evaluable_candidate_count": evaluable_count,
            "matched_template": matched_template,
            "matched_index": matched_index,
            "selection_mode": mode,
            "candidates": summaries,
            "provider_id": frame.provider_id,
            "frame_manifest": frame_manifest,
            "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
            "headless_template_coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
        },
    }
    center_tuple = None
    if center.get("x") is not None and center.get("y") is not None:
        center_tuple = (int(center["x"]), int(center["y"]))
    return HeadlessTemplateProbeResult(
        ok=True,
        matched=matched,
        score=score,
        threshold=selected_threshold,
        center=center_tuple,
        box=box,
        detail=(
            f"headless_multi_template matched={matched} score={score:.4f} "
            f"selected={matched_template or '-'} candidates={len(summaries)} "
            f"origin={evidence_origin}"
        ),
        template_path=str((selected or debug_candidate).get("path", "") or ""),
        provider_id=frame.provider_id,
        recognition_result=recognition,
        frame_manifest=frame_manifest,
        metadata={
            **dict(metadata or {}),
            "evidence_origin": evidence_origin,
            "multi_template_real_executor": True,
        },
    )

def build_synthetic_headless_template_probe(output_dir: str | Path = "runs/latest") -> dict[str, Any]:
    cv2, np, import_error = _imports()
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    if cv2 is None or np is None:
        result = HeadlessTemplateProbeResult(False, False, error=f"opencv/numpy unavailable: {import_error}", detail="self-test unavailable")
        return {"schema_version": HEADLESS_TEMPLATE_PROBE_SCHEMA, "prototype": TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE, "ok": False, "result": result.to_dict()}

    width, height = 96, 64
    # BGR frame for OpenCV; convert to BGRA bytes for FrameSnapshot.
    bgr = np.zeros((height, width, 3), dtype=np.uint8)
    bgr[:, :] = (16, 24, 32)
    left, top, tw, th = 31, 19, 17, 13
    bgr[top : top + th, left : left + tw] = (40, 180, 230)
    # Add a border-like asymmetry to avoid flat-template ambiguity with CCOEFF.
    bgr[top : top + th, left] = (250, 20, 20)
    bgr[top, left : left + tw] = (20, 250, 20)
    template = bgr[top : top + th, left : left + tw].copy()
    template_path = out / "headless_template_probe_template.png"
    cv2.imwrite(str(template_path), template)
    bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
    frame = FrameSnapshot(
        width=width,
        height=height,
        pixel_format="bgra8",
        data=bgra.tobytes(),
        bytes_per_line=width * 4,
        frame_id=1,
        timestamp=_now(),
        source="synthetic",
        provider_id="screen_mss_headless",
        coordinate_space="screen",
        metadata={"synthetic_self_test": True, "expected_box": {"x": left, "y": top, "width": tw, "height": th}},
    )
    result = match_template_on_headless_frame(
        frame=frame,
        template_path=template_path,
        threshold=0.99,
        node_id="template_match_self_test",
        source="headless_template_probe_self_test",
        metadata={"synthetic_self_test": True},
    )
    payload = {
        "schema_version": HEADLESS_TEMPLATE_PROBE_SCHEMA,
        "prototype": TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE,
        "ok": bool(result.ok and result.matched),
        "matched": bool(result.matched),
        "score": float(result.score),
        "expected_box": {"x": left, "y": top, "width": tw, "height": th},
        "result": result.to_dict(),
        "boundary": [
            "V4.20.2 validates a pure FrameSnapshot -> OpenCV template_match path.",
            "No QPixmap/QImage/QObject or Qt CaptureService object is used by the prototype matcher.",
            "The prototype is not wired into normal Runtime Worker template_match routing yet.",
            "Real screen capture, bound window capture, YOLO/OCR and real input remain deferred.",
        ],
    }
    write_headless_template_probe_report(payload, output_dir=out)
    return _jsonable(payload)


def render_headless_template_probe_text(payload: dict[str, Any]) -> str:
    result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
    center = result.get("center") if isinstance(result.get("center"), dict) else {}
    lines = [
        "Automation Studio Headless Template Probe v0.1",
        "================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Prototype: {payload.get('prototype', '')}",
        f"OK: {payload.get('ok')}",
        f"Matched: {payload.get('matched', result.get('matched', False))}",
        f"Score: {payload.get('score', result.get('score', 0.0))}",
        f"Provider: {result.get('provider_id', '-') or '-'}",
        f"Center: ({center.get('x', '-')},{center.get('y', '-')})",
        f"Template: {result.get('template_path', '-') or '-'}",
        f"Error: {result.get('error', '-') or '-'}",
        "",
        "Boundary:",
    ]
    for item in payload.get("boundary", []) or []:
        lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def write_headless_template_probe_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / HEADLESS_TEMPLATE_PROBE_JSON
    txt_path = out / HEADLESS_TEMPLATE_PROBE_TXT
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_headless_template_probe_text(payload), encoding="utf-8")
    return {HEADLESS_TEMPLATE_PROBE_JSON: json_path, HEADLESS_TEMPLATE_PROBE_TXT: txt_path}


def check_headless_template_probe_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HEADLESS_TEMPLATE_PROBE_SCHEMA:
        errors.append(f"schema_version must be {HEADLESS_TEMPLATE_PROBE_SCHEMA}")
    if payload.get("prototype") != TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE:
        errors.append(f"prototype must be {TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE}")
    result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
    if result.get("schema_version") != HEADLESS_TEMPLATE_PROBE_SCHEMA:
        errors.append("result.schema_version missing")
    if not isinstance(result.get("frame_manifest", {}), dict):
        errors.append("result.frame_manifest missing")
    else:
        if result.get("frame_manifest", {}).get("schema_version") != HEADLESS_FRAME_SCHEMA:
            errors.append("frame_manifest schema mismatch")
    return errors
