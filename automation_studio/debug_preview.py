from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.runtime_plan.runner import RuntimeRunResult, RuntimeTraceEvent
from automation_studio.debug_artifacts import _safe_project_stem  # shared stable filename helper
from automation_studio.debug_surface_summary import to_jsonable as _jsonable

PREVIEW_SCHEMA_VERSION = "debug_preview_v1"
DEFAULT_PREVIEW_DIR = "runs/latest"

DEBUG_PREVIEW_MANIFEST_JSON = "debug_preview_manifest.json"
ANNOTATED_METADATA_JSON = "annotated_metadata.json"
PREVIEW_INDEX_TXT = "preview_index.txt"

REQUIRED_PREVIEW_FILES = (
    DEBUG_PREVIEW_MANIFEST_JSON,
    ANNOTATED_METADATA_JSON,
    PREVIEW_INDEX_TXT,
)


@dataclass(frozen=True)
class DebugPreviewIssue:
    severity: str
    code: str
    message: str
    path: str = ""

    def format(self) -> str:
        location = f" {self.path}" if self.path else ""
        return f"[{self.severity}] {self.code}{location}: {self.message}"


@dataclass
class DebugPreviewReport:
    issues: list[DebugPreviewIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[DebugPreviewIssue]:
        return [issue for issue in self.issues if issue.severity == "ERROR"]

    @property
    def warnings(self) -> list[DebugPreviewIssue]:
        return [issue for issue in self.issues if issue.severity == "WARN"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(DebugPreviewIssue("ERROR", code, message, str(path)))

    def warn(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(DebugPreviewIssue("WARN", code, message, str(path)))

    def summary_line(self) -> str:
        return f"errors={len(self.errors)} warnings={len(self.warnings)}"


# _jsonable is shared from debug_surface_summary.to_jsonable to avoid per-field dumps probes.


def _trace_by_node(result: RuntimeRunResult) -> dict[str, RuntimeTraceEvent]:
    return {event.node_id: event for event in result.trace}


def _box_from_result(item: dict[str, Any]) -> dict[str, Any]:
    box = item.get("box")
    if isinstance(box, dict):
        return _jsonable(dict(box))
    # Color results can be point-like. Keep a 0x0 box so preview consumers have
    # a uniform optional shape without inventing a screenshot overlay.
    x = item.get("center_x", item.get("x", None))
    y = item.get("center_y", item.get("y", None))
    if x is None or y is None:
        point = item.get("point")
        if isinstance(point, dict):
            x = point.get("x")
            y = point.get("y")
    if x is None or y is None:
        return {}
    try:
        ix = int(float(x))
        iy = int(float(y))
    except Exception:
        return {}
    return {
        "x": ix,
        "y": iy,
        "width": 0,
        "height": 0,
        "left": ix,
        "top": iy,
        "right": ix,
        "bottom": iy,
        "center_x": ix,
        "center_y": iy,
    }


def _point_from_result(item: dict[str, Any]) -> dict[str, Any]:
    point = item.get("point")
    if isinstance(point, dict):
        return _jsonable(dict(point))
    x = item.get("center_x", item.get("x", None))
    y = item.get("center_y", item.get("y", None))
    if x is None or y is None:
        box = item.get("box")
        if isinstance(box, dict):
            x = box.get("center_x")
            y = box.get("center_y")
    if x is None or y is None:
        return {}
    try:
        return {"x": int(float(x)), "y": int(float(y))}
    except Exception:
        return {"x": x, "y": y}


def _recognition_annotations(result: RuntimeRunResult) -> list[dict[str, Any]]:
    trace = _trace_by_node(result)
    annotations: list[dict[str, Any]] = []
    for index, (node_id, recognition) in enumerate(result.recognition_results.items()):
        rec = dict(recognition)
        event = trace.get(node_id)
        metadata = rec.get("metadata") if isinstance(rec.get("metadata"), dict) else {}
        annotations.append(
            _jsonable(
                {
                    "schema_version": "debug_preview_annotation_v1",
                    "preview_id": f"recognition:{node_id}",
                    "kind": "recognition",
                    "sequence": index,
                    "node_id": node_id,
                    "op": event.op if event else rec.get("result_type", ""),
                    "outcome": event.outcome if event else "",
                    "result_type": rec.get("result_type", ""),
                    "matched": bool(rec.get("matched", rec.get("hit", False))),
                    "score": rec.get("score"),
                    "threshold": rec.get("threshold"),
                    "coordinate_space": rec.get("coordinate_space", ""),
                    "capture_source": rec.get("capture_source", metadata.get("capture_source", {})),
                    "source_region": rec.get("source_region", {}),
                    "box": _box_from_result(rec),
                    "point": _point_from_result(rec),
                    "points": _jsonable(rec.get("points", [])),
                    "matched_points": _jsonable(rec.get("matched_points", metadata.get("matched_points", []))),
                    "failed_points": _jsonable(rec.get("failed_points", metadata.get("failed_points", []))),
                    "label": f"{node_id} {rec.get('result_type', '')} score={rec.get('score')} matched={bool(rec.get('matched', rec.get('hit', False)))}",
                    "source_artifact": "recognition_results.json",
                }
            )
        )
    return annotations


def _target_annotations(result: RuntimeRunResult) -> list[dict[str, Any]]:
    trace = _trace_by_node(result)
    annotations: list[dict[str, Any]] = []
    for index, (node_id, target) in enumerate(result.action_targets.items()):
        item = dict(target)
        event = trace.get(node_id)
        annotations.append(
            _jsonable(
                {
                    "schema_version": "debug_preview_annotation_v1",
                    "preview_id": f"target:{node_id}",
                    "kind": "action_target",
                    "sequence": index,
                    "node_id": node_id,
                    "op": event.op if event else "",
                    "outcome": event.outcome if event else "",
                    "x": item.get("x"),
                    "y": item.get("y"),
                    "coordinate_space": item.get("coordinate_space", ""),
                    "source_kind": item.get("source_kind", ""),
                    "source_node": item.get("source_node", item.get("created_by", node_id)),
                    "source_result": item.get("source_result", ""),
                    "metadata": _jsonable(item.get("metadata", {})),
                    "label": f"{node_id} target=({item.get('x')},{item.get('y')}) space={item.get('coordinate_space', '')}",
                    "source_artifact": "action_targets.json",
                }
            )
        )
    return annotations


def _transform_items(result: RuntimeRunResult) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for node_id, outputs in result.data_outputs.items():
        transform = outputs.get("transform")
        if isinstance(transform, dict):
            item = dict(transform)
            item.setdefault("node_id", node_id)
            items.append(item)
            continue
        target = outputs.get("target")
        if isinstance(target, dict):
            metadata = target.get("metadata")
            if isinstance(metadata, dict) and isinstance(metadata.get("coordinate_transform"), dict):
                item = dict(metadata.get("coordinate_transform") or {})
                item.setdefault("node_id", node_id)
                items.append(item)
    return items


def _transform_annotations(result: RuntimeRunResult) -> list[dict[str, Any]]:
    trace = _trace_by_node(result)
    annotations: list[dict[str, Any]] = []
    for index, transform in enumerate(_transform_items(result)):
        node_id = str(transform.get("node_id", ""))
        event = trace.get(node_id)
        annotations.append(
            _jsonable(
                {
                    "schema_version": "debug_preview_annotation_v1",
                    "preview_id": f"transform:{node_id or index}",
                    "kind": "coordinate_transform",
                    "sequence": index,
                    "node_id": node_id,
                    "op": event.op if event else "",
                    "outcome": event.outcome if event else "",
                    "from_space": transform.get("from_space", ""),
                    "to_space": transform.get("to_space", ""),
                    "mode": transform.get("mode", ""),
                    "input": _jsonable(transform.get("input", {})),
                    "output": _jsonable(transform.get("output", {})),
                    "label": f"{node_id} {transform.get('from_space', '')}->{transform.get('to_space', '')} mode={transform.get('mode', '')}",
                    "source_artifact": "coordinate_transforms.json",
                }
            )
        )
    return annotations


def _timeline_annotations(result: RuntimeRunResult) -> list[dict[str, Any]]:
    annotations: list[dict[str, Any]] = []
    for index, event in enumerate(result.trace):
        annotations.append(
            _jsonable(
                {
                    "schema_version": "debug_preview_annotation_v1",
                    "preview_id": f"timeline:{index}:{event.node_id}",
                    "kind": "runtime_timeline",
                    "sequence": index,
                    "node_id": event.node_id,
                    "op": event.op,
                    "outcome": event.outcome,
                    "detail": event.detail,
                    "has_recognition_result": event.node_id in result.recognition_results,
                    "has_action_target": event.node_id in result.action_targets,
                    "data_output_keys": sorted(str(k) for k in result.data_outputs.get(event.node_id, {}).keys()),
                    "source_artifact": "runtime_node_results.json",
                }
            )
        )
    return annotations


def build_annotated_metadata(result: RuntimeRunResult, *, project_path: str = "") -> dict[str, Any]:
    recognition = _recognition_annotations(result)
    targets = _target_annotations(result)
    transforms = _transform_annotations(result)
    timeline = _timeline_annotations(result)
    return {
        "schema_version": PREVIEW_SCHEMA_VERSION,
        "preview_kind": "annotated_metadata",
        "project_path": project_path,
        "mode": result.mode,
        "recognition_annotations": recognition,
        "target_annotations": targets,
        "transform_annotations": transforms,
        "timeline_annotations": timeline,
        "counts": {
            "recognition": len(recognition),
            "action_target": len(targets),
            "coordinate_transform": len(transforms),
            "runtime_timeline": len(timeline),
        },
    }


def build_debug_preview_manifest(result: RuntimeRunResult, *, project_path: str = "") -> dict[str, Any]:
    annotated = build_annotated_metadata(result, project_path=project_path)
    counts = dict(annotated.get("counts", {}))
    return {
        "schema_version": PREVIEW_SCHEMA_VERSION,
        "preview_kind": "debug_preview_manifest",
        "project_path": project_path,
        "mode": result.mode,
        "files": {
            "manifest": DEBUG_PREVIEW_MANIFEST_JSON,
            "annotated_metadata": ANNOTATED_METADATA_JSON,
            "preview_index": PREVIEW_INDEX_TXT,
            "recognition_results": "recognition_results.json",
            "action_targets": "action_targets.json",
            "coordinate_transforms": "coordinate_transforms.json",
            "runtime_node_results": "runtime_node_results.json",
            "run_summary": "run_summary.json",
            "failure_report": "failure_report.json",
            "debug_timeline": "debug_timeline.json",
            "debug_surface_summary": "debug_surface_summary.json",
            "debug_surface_summary_text": "debug_surface_summary.txt",
        },
        "counts": counts,
        "preview_sections": [
            {"name": "RecognitionResult", "count": counts.get("recognition", 0), "source_file": "recognition_results.json"},
            {"name": "ActionTarget", "count": counts.get("action_target", 0), "source_file": "action_targets.json"},
            {"name": "CoordinateTransform", "count": counts.get("coordinate_transform", 0), "source_file": "coordinate_transforms.json"},
            {"name": "RuntimeTimeline", "count": counts.get("runtime_timeline", 0), "source_file": "runtime_node_results.json"},
        ],
    }


def render_preview_index_text(manifest: dict[str, Any], annotated: dict[str, Any]) -> str:
    lines = [
        "Automation Studio Debug Preview Index v1",
        "========================================",
        f"Project: {manifest.get('project_path', '')}",
        f"Mode: {manifest.get('mode', '')}",
        "",
        "Counts:",
    ]
    counts = manifest.get("counts", {}) if isinstance(manifest.get("counts"), dict) else {}
    lines.extend(
        [
            f"  recognition={counts.get('recognition', 0)}",
            f"  action_target={counts.get('action_target', 0)}",
            f"  coordinate_transform={counts.get('coordinate_transform', 0)}",
            f"  runtime_timeline={counts.get('runtime_timeline', 0)}",
            "",
            "Recognition annotations:",
        ]
    )
    for item in annotated.get("recognition_annotations", [])[:12]:
        if isinstance(item, dict):
            lines.append(f"  - {item.get('label', item.get('preview_id'))}")
    lines.append("")
    lines.append("Action target annotations:")
    for item in annotated.get("target_annotations", [])[:12]:
        if isinstance(item, dict):
            lines.append(f"  - {item.get('label', item.get('preview_id'))}")
    lines.append("")
    lines.append("Coordinate transform annotations:")
    for item in annotated.get("transform_annotations", [])[:12]:
        if isinstance(item, dict):
            lines.append(f"  - {item.get('label', item.get('preview_id'))}")
    lines.extend(
        [
            "",
            "Preview files:",
        ]
    )
    files = manifest.get("files", {}) if isinstance(manifest.get("files"), dict) else {}
    for key in sorted(files):
        lines.append(f"  - {key}: {files[key]}")
    return "\n".join(lines).rstrip() + "\n"


def build_debug_preview_payloads(result: RuntimeRunResult, *, project_path: str = "") -> dict[str, Any]:
    annotated = build_annotated_metadata(result, project_path=project_path)
    manifest = build_debug_preview_manifest(result, project_path=project_path)
    return {
        DEBUG_PREVIEW_MANIFEST_JSON: manifest,
        ANNOTATED_METADATA_JSON: annotated,
        PREVIEW_INDEX_TXT: render_preview_index_text(manifest, annotated),
    }


def write_debug_preview(
    result: RuntimeRunResult,
    *,
    project_path: str = "",
    output_dir: str | Path = DEFAULT_PREVIEW_DIR,
    include_project_mirror: bool = True,
    preloaded_into: dict[str, Any] | None = None,
) -> dict[str, Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    payloads = build_debug_preview_payloads(result, project_path=project_path)
    if preloaded_into is not None:
        preloaded_into.update(payloads)
    encoded = {filename: (json.dumps(payload, ensure_ascii=False) + "\n"
        if filename.endswith(".json") else str(payload)) for filename, payload in payloads.items()}
    written: dict[str, Path] = {}
    for filename, body in encoded.items():
        path = output_dir / filename
        path.write_text(body, encoding="utf-8")
        written[filename] = path

    if include_project_mirror:
        run_dir = output_dir / "debug_previews" / _safe_project_stem(project_path, result.mode)
        run_dir.mkdir(parents=True, exist_ok=True)
        for filename, body in encoded.items():
            path = run_dir / filename
            path.write_text(body, encoding="utf-8")
            written[f"debug_previews/{run_dir.name}/{filename}"] = path
    return written


def _load_json(path: Path, report: DebugPreviewReport) -> dict[str, Any] | None:
    if not path.exists():
        report.error("DEBUG_PREVIEW_FILE_MISSING", f"required preview file missing: {path.name}", path)
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        report.error("DEBUG_PREVIEW_JSON_INVALID", f"failed to parse JSON: {exc}", path)
        return None
    if not isinstance(value, dict):
        report.error("DEBUG_PREVIEW_SHAPE_INVALID", "preview root must be an object", path)
        return None
    return value


def check_debug_preview(root: str | Path = ".", preview_dir: str | Path = DEFAULT_PREVIEW_DIR) -> DebugPreviewReport:
    root = Path(root)
    preview_path = Path(preview_dir)
    if not preview_path.is_absolute():
        preview_path = root / preview_path
    report = DebugPreviewReport()

    for filename in REQUIRED_PREVIEW_FILES:
        path = preview_path / filename
        if not path.exists():
            report.error("DEBUG_PREVIEW_FILE_MISSING", f"required preview file missing: {filename}", path)
        elif filename.endswith(".txt") and not path.read_text(encoding="utf-8").strip():
            report.error("DEBUG_PREVIEW_TEXT_EMPTY", f"text preview is empty: {filename}", path)

    manifest = _load_json(preview_path / DEBUG_PREVIEW_MANIFEST_JSON, report)
    annotated = _load_json(preview_path / ANNOTATED_METADATA_JSON, report)

    for filename, payload in ((DEBUG_PREVIEW_MANIFEST_JSON, manifest), (ANNOTATED_METADATA_JSON, annotated)):
        if payload is None:
            continue
        if payload.get("schema_version") != PREVIEW_SCHEMA_VERSION:
            report.error("DEBUG_PREVIEW_SCHEMA_MISMATCH", f"expected schema_version={PREVIEW_SCHEMA_VERSION!r}", preview_path / filename)
        if not payload.get("preview_kind"):
            report.error("DEBUG_PREVIEW_KIND_MISSING", "preview_kind is required", preview_path / filename)

    if manifest is not None:
        files = manifest.get("files")
        counts = manifest.get("counts")
        sections = manifest.get("preview_sections")
        if not isinstance(files, dict):
            report.error("DEBUG_PREVIEW_FILES_INVALID", "manifest files must be an object", preview_path / DEBUG_PREVIEW_MANIFEST_JSON)
        else:
            for key in ("annotated_metadata", "preview_index", "recognition_results", "action_targets", "coordinate_transforms", "run_summary", "failure_report", "debug_surface_summary"):
                if key not in files:
                    report.error("DEBUG_PREVIEW_FILE_REF_MISSING", f"manifest files missing {key!r}", preview_path / DEBUG_PREVIEW_MANIFEST_JSON)
        if not isinstance(counts, dict):
            report.error("DEBUG_PREVIEW_COUNTS_INVALID", "manifest counts must be an object", preview_path / DEBUG_PREVIEW_MANIFEST_JSON)
        if not isinstance(sections, list) or not sections:
            report.error("DEBUG_PREVIEW_SECTIONS_EMPTY", "manifest preview_sections must be a non-empty list", preview_path / DEBUG_PREVIEW_MANIFEST_JSON)

    if annotated is not None:
        for key in ("recognition_annotations", "target_annotations", "transform_annotations", "timeline_annotations"):
            if not isinstance(annotated.get(key), list):
                report.error("DEBUG_PREVIEW_ANNOTATION_LIST_INVALID", f"annotated_metadata {key!r} must be a list", preview_path / ANNOTATED_METADATA_JSON)
        if not annotated.get("recognition_annotations"):
            report.error("DEBUG_PREVIEW_RECOGNITION_EMPTY", "annotated_metadata must include at least one recognition annotation", preview_path / ANNOTATED_METADATA_JSON)
        if not annotated.get("target_annotations"):
            report.error("DEBUG_PREVIEW_TARGET_EMPTY", "annotated_metadata must include at least one action target annotation", preview_path / ANNOTATED_METADATA_JSON)
        if not annotated.get("timeline_annotations"):
            report.error("DEBUG_PREVIEW_TIMELINE_EMPTY", "annotated_metadata must include runtime timeline annotations", preview_path / ANNOTATED_METADATA_JSON)
        for list_name in ("recognition_annotations", "target_annotations", "transform_annotations", "timeline_annotations"):
            for idx, item in enumerate(annotated.get(list_name, []) if isinstance(annotated.get(list_name), list) else []):
                if not isinstance(item, dict):
                    report.error("DEBUG_PREVIEW_ANNOTATION_INVALID", f"{list_name} item #{idx} is not an object", preview_path / ANNOTATED_METADATA_JSON)
                    continue
                for key in ("schema_version", "preview_id", "kind", "node_id", "source_artifact"):
                    if key not in item:
                        report.error("DEBUG_PREVIEW_ANNOTATION_FIELD_MISSING", f"{list_name} item #{idx} missing {key!r}", preview_path / ANNOTATED_METADATA_JSON)
    return report


def print_debug_preview(root: str | Path = ".", *, check: bool = False, preview_dir: str | Path = DEFAULT_PREVIEW_DIR, print_text: bool = False) -> int:
    preview_path = Path(preview_dir)
    if not preview_path.is_absolute():
        preview_path = Path(root) / preview_path
    print("Debug Artifact Preview / Annotated Metadata v1")
    print("===============================================")
    print(f"preview_dir={preview_path}")
    print("Required files:")
    for filename in REQUIRED_PREVIEW_FILES:
        print(f"  - {filename}")
    if print_text:
        path = preview_path / PREVIEW_INDEX_TXT
        print()
        print(f"--- {PREVIEW_INDEX_TXT} ---")
        if path.exists():
            print(path.read_text(encoding="utf-8"), end="")
        else:
            print(f"[MISSING] {path}")
    if not check:
        return 0

    check_report = check_debug_preview(root=root, preview_dir=preview_dir)
    for issue in check_report.issues:
        print(issue.format())
    if check_report.ok:
        print(f"[OK] debug preview passed: {check_report.summary_line()}")
        return 0
    print(f"[ERROR] debug preview failed: {check_report.summary_line()}")
    return 1
