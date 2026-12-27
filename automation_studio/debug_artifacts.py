from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.debug_surface_summary import to_jsonable as _jsonable
from automation_studio.runtime_plan.runner import RuntimeRunResult, RuntimeTraceEvent

ARTIFACT_SCHEMA_VERSION = "debug_artifacts_v1"
DEFAULT_ARTIFACT_DIR = "runs/latest"

RECOGNITION_RESULTS_FILE = "recognition_results.json"
ACTION_TARGETS_FILE = "action_targets.json"
COORDINATE_TRANSFORMS_FILE = "coordinate_transforms.json"
RUNTIME_NODE_RESULTS_FILE = "runtime_node_results.json"
DETECTION_EVENTS_FILE = "detection_events.json"
EVENT_BUS_FILE = "event_bus.json"
STATE_MACHINE_FILE = "state_machine.json"
MONITOR_SCOPE_FILE = "monitor_scope.json"

REQUIRED_ARTIFACT_FILES = (
    RECOGNITION_RESULTS_FILE,
    ACTION_TARGETS_FILE,
    COORDINATE_TRANSFORMS_FILE,
    RUNTIME_NODE_RESULTS_FILE,
    DETECTION_EVENTS_FILE,
    EVENT_BUS_FILE,
    STATE_MACHINE_FILE,
    MONITOR_SCOPE_FILE,
)


@dataclass(frozen=True)
class DebugArtifactIssue:
    severity: str
    code: str
    message: str
    path: str = ""

    def format(self) -> str:
        location = f" {self.path}" if self.path else ""
        return f"[{self.severity}] {self.code}{location}: {self.message}"


@dataclass
class DebugArtifactReport:
    issues: list[DebugArtifactIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[DebugArtifactIssue]:
        return [issue for issue in self.issues if issue.severity == "ERROR"]

    @property
    def warnings(self) -> list[DebugArtifactIssue]:
        return [issue for issue in self.issues if issue.severity == "WARN"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(DebugArtifactIssue("ERROR", code, message, str(path)))

    def warn(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(DebugArtifactIssue("WARN", code, message, str(path)))

    def summary_line(self) -> str:
        return f"errors={len(self.errors)} warnings={len(self.warnings)}"


def _utc_fallback(value: Any) -> str:
    return str(value or "")


def _safe_project_stem(project_path: str | Path | None, mode: str) -> str:
    if not project_path:
        return f"runtime_{mode}"
    stem = Path(str(project_path).replace("\\", "/")).stem
    if stem.endswith(".blueprint_v2"):
        stem = stem[: -len(".blueprint_v2")]
    safe = "".join(ch if ch.isalnum() or ch in {"_", "-"} else "_" for ch in stem)
    return f"{safe}_{mode}"


# _jsonable is shared from debug_surface_summary.to_jsonable to avoid duplicate per-field dumps probes.


def _artifact_envelope(kind: str, items: list[dict[str, Any]], *, project_path: str = "", mode: str = "normal") -> dict[str, Any]:
    return {
        "schema_version": ARTIFACT_SCHEMA_VERSION,
        "artifact_kind": kind,
        "project_path": project_path,
        "mode": mode,
        "count": len(items),
        "items": items,
    }


def _recognition_items(result: RuntimeRunResult) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for node_id, recognition in result.recognition_results.items():
        item = dict(recognition)
        item.setdefault("node_id", node_id)
        item.setdefault("source_node", node_id)
        item.setdefault("schema_version", item.get("schema_version", "recognition_result_v1"))
        items.append(_jsonable(item))
    return items


def _action_target_items(result: RuntimeRunResult) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for node_id, target in result.action_targets.items():
        item = dict(target)
        item.setdefault("node_id", node_id)
        item.setdefault("created_by", node_id)
        item.setdefault("schema_version", item.get("schema_version", "action_target_v1"))
        items.append(_jsonable(item))
    return items


def _coordinate_transform_items(result: RuntimeRunResult) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for node_id, outputs in result.data_outputs.items():
        transform = outputs.get("transform")
        if isinstance(transform, dict):
            item = dict(transform)
            item.setdefault("node_id", node_id)
            item.setdefault("schema_version", item.get("schema_version", "coordinate_transform_v1"))
            items.append(_jsonable(item))
            continue
        target = outputs.get("target")
        if isinstance(target, dict):
            metadata = target.get("metadata")
            if isinstance(metadata, dict) and isinstance(metadata.get("coordinate_transform"), dict):
                item = dict(metadata.get("coordinate_transform") or {})
                item.setdefault("node_id", node_id)
                item.setdefault("schema_version", item.get("schema_version", "coordinate_transform_v1"))
                items.append(_jsonable(item))
    return items


def _detection_event_items(result: RuntimeRunResult) -> list[dict[str, Any]]:
    return [_jsonable(dict(item)) for item in result.detection_events if isinstance(item, dict)]


def _runtime_node_items(result: RuntimeRunResult) -> list[dict[str, Any]]:
    trace_by_node: dict[str, RuntimeTraceEvent] = {event.node_id: event for event in result.trace}
    ordered_ids = list(dict.fromkeys([*result.visited, *trace_by_node.keys()]))

    items: list[dict[str, Any]] = []
    for node_id in ordered_ids:
        event = trace_by_node.get(node_id)
        item: dict[str, Any] = {
            "schema_version": "runtime_node_result_v1",
            "node_id": node_id,
            "op": event.op if event else "",
            "outcome": event.outcome if event else "visited",
            "trace_message": event.detail if event else "",
            "data_outputs": _jsonable(result.data_outputs.get(node_id, {})),
            "recognition_result": _jsonable(result.recognition_results.get(node_id, {})),
            "action_target": _jsonable(result.action_targets.get(node_id, {})),
            "input_result": _jsonable(result.input_results.get(node_id, {})),
        }
        items.append(item)
    return items


def build_debug_artifact_payloads(result: RuntimeRunResult, *, project_path: str = "") -> dict[str, dict[str, Any]]:
    mode = result.mode
    return {
        RECOGNITION_RESULTS_FILE: _artifact_envelope("recognition_results", _recognition_items(result), project_path=project_path, mode=mode),
        ACTION_TARGETS_FILE: _artifact_envelope("action_targets", _action_target_items(result), project_path=project_path, mode=mode),
        COORDINATE_TRANSFORMS_FILE: _artifact_envelope("coordinate_transforms", _coordinate_transform_items(result), project_path=project_path, mode=mode),
        RUNTIME_NODE_RESULTS_FILE: _artifact_envelope("runtime_node_results", _runtime_node_items(result), project_path=project_path, mode=mode),
        DETECTION_EVENTS_FILE: _artifact_envelope("detection_events", _detection_event_items(result), project_path=project_path, mode=mode),
        EVENT_BUS_FILE: _artifact_envelope("event_bus", [_jsonable(dict(result.event_bus or {}))], project_path=project_path, mode=mode),
        STATE_MACHINE_FILE: _artifact_envelope("state_machine", [_jsonable(dict(result.state_machine or {}))], project_path=project_path, mode=mode),
        MONITOR_SCOPE_FILE: _artifact_envelope("monitor_scope", [_jsonable(dict(result.monitor_scope or {}))], project_path=project_path, mode=mode),
    }


def write_debug_artifacts(
    result: RuntimeRunResult,
    *,
    project_path: str = "",
    output_dir: str | Path = DEFAULT_ARTIFACT_DIR,
    include_project_mirror: bool = True,
    preloaded_into: dict[str, Any] | None = None,
) -> dict[str, Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    payloads = build_debug_artifact_payloads(result, project_path=project_path)
    if preloaded_into is not None:
        preloaded_into.update(payloads)
    encoded: dict[str, str] = {}
    for filename, payload in payloads.items():
        items = payload.get("items") if isinstance(payload, dict) else None
        # Keep pretty indent for small files while encoding large canonical traces once and compactly.
        if isinstance(items, list) and len(items) > 100:
            encoded[filename] = json.dumps(payload, ensure_ascii=False) + "\n"
        else:
            encoded[filename] = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    written: dict[str, Path] = {}
    for filename, body in encoded.items():
        path = output_dir / filename
        path.write_text(body, encoding="utf-8")
        written[filename] = path

    if include_project_mirror:
        run_dir = output_dir / "debug_artifacts" / _safe_project_stem(project_path, result.mode)
        run_dir.mkdir(parents=True, exist_ok=True)
        for filename, body in encoded.items():
            path = run_dir / filename
            path.write_text(body, encoding="utf-8")
            written[f"debug_artifacts/{run_dir.name}/{filename}"] = path
    return written


def _load_json(path: Path, report: DebugArtifactReport) -> dict[str, Any] | None:
    if not path.exists():
        report.error("DEBUG_ARTIFACT_FILE_MISSING", f"required artifact missing: {path.name}", path)
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        report.error("DEBUG_ARTIFACT_JSON_INVALID", f"failed to parse JSON: {exc}", path)
        return None
    if not isinstance(value, dict):
        report.error("DEBUG_ARTIFACT_SHAPE_INVALID", "artifact root must be an object", path)
        return None
    return value


def check_debug_artifacts(root: str | Path = ".", artifact_dir: str | Path = DEFAULT_ARTIFACT_DIR) -> DebugArtifactReport:
    root = Path(root)
    artifact_path = Path(artifact_dir)
    if not artifact_path.is_absolute():
        artifact_path = root / artifact_path
    report = DebugArtifactReport()

    payloads: dict[str, dict[str, Any]] = {}
    for filename in REQUIRED_ARTIFACT_FILES:
        payload = _load_json(artifact_path / filename, report)
        if payload is not None:
            payloads[filename] = payload
            if payload.get("schema_version") != ARTIFACT_SCHEMA_VERSION:
                report.error("DEBUG_ARTIFACT_SCHEMA_MISMATCH", f"expected schema_version={ARTIFACT_SCHEMA_VERSION!r}", artifact_path / filename)
            if not isinstance(payload.get("items"), list):
                report.error("DEBUG_ARTIFACT_ITEMS_INVALID", "artifact items must be a list", artifact_path / filename)

    recognition_items = payloads.get(RECOGNITION_RESULTS_FILE, {}).get("items", [])
    target_items = payloads.get(ACTION_TARGETS_FILE, {}).get("items", [])
    transform_items = payloads.get(COORDINATE_TRANSFORMS_FILE, {}).get("items", [])
    node_items = payloads.get(RUNTIME_NODE_RESULTS_FILE, {}).get("items", [])
    detection_event_items = payloads.get(DETECTION_EVENTS_FILE, {}).get("items", [])

    if not recognition_items:
        report.error("DEBUG_ARTIFACT_RECOGNITION_EMPTY", "recognition_results.json must contain at least one RecognitionResult", artifact_path / RECOGNITION_RESULTS_FILE)
    if recognition_items and not detection_event_items:
        report.error("DEBUG_ARTIFACT_DETECTION_EVENTS_EMPTY", "detection_events.json must mirror recognition results as DetectionEvent v1 items", artifact_path / DETECTION_EVENTS_FILE)
    if not target_items:
        report.error("DEBUG_ARTIFACT_TARGET_EMPTY", "action_targets.json must contain at least one ActionTarget", artifact_path / ACTION_TARGETS_FILE)
    if not transform_items:
        report.error("DEBUG_ARTIFACT_TRANSFORM_EMPTY", "coordinate_transforms.json must contain at least one CoordinateTransform", artifact_path / COORDINATE_TRANSFORMS_FILE)
    if not node_items:
        report.error("DEBUG_ARTIFACT_NODE_RESULTS_EMPTY", "runtime_node_results.json must contain runtime node results", artifact_path / RUNTIME_NODE_RESULTS_FILE)

    for idx, item in enumerate(recognition_items if isinstance(recognition_items, list) else []):
        if not isinstance(item, dict):
            report.error("DEBUG_ARTIFACT_RECOGNITION_ITEM_INVALID", f"recognition item #{idx} is not an object", artifact_path / RECOGNITION_RESULTS_FILE)
            continue
        for key in ("schema_version", "result_type", "matched", "score", "coordinate_space", "source_node"):
            if key not in item:
                report.error("DEBUG_ARTIFACT_RECOGNITION_FIELD_MISSING", f"recognition item #{idx} missing {key!r}", artifact_path / RECOGNITION_RESULTS_FILE)

    for idx, item in enumerate(target_items if isinstance(target_items, list) else []):
        if not isinstance(item, dict):
            report.error("DEBUG_ARTIFACT_TARGET_ITEM_INVALID", f"target item #{idx} is not an object", artifact_path / ACTION_TARGETS_FILE)
            continue
        for key in ("schema_version", "x", "y", "coordinate_space", "source_kind", "created_by"):
            if key not in item:
                report.error("DEBUG_ARTIFACT_TARGET_FIELD_MISSING", f"target item #{idx} missing {key!r}", artifact_path / ACTION_TARGETS_FILE)

    for idx, item in enumerate(transform_items if isinstance(transform_items, list) else []):
        if not isinstance(item, dict):
            report.error("DEBUG_ARTIFACT_TRANSFORM_ITEM_INVALID", f"transform item #{idx} is not an object", artifact_path / COORDINATE_TRANSFORMS_FILE)
            continue
        for key in ("schema_version", "from_space", "to_space", "mode"):
            if key not in item:
                report.error("DEBUG_ARTIFACT_TRANSFORM_FIELD_MISSING", f"transform item #{idx} missing {key!r}", artifact_path / COORDINATE_TRANSFORMS_FILE)

    return report


def print_debug_artifacts(root: str | Path = ".", *, check: bool = False, artifact_dir: str | Path = DEFAULT_ARTIFACT_DIR) -> int:
    artifact_path = Path(artifact_dir)
    if not artifact_path.is_absolute():
        artifact_path = Path(root) / artifact_path
    print("Debug Artifacts v1")
    print("==================")
    print(f"artifact_dir={artifact_path}")
    print("Required files:")
    for filename in REQUIRED_ARTIFACT_FILES:
        print(f"  - {filename}")
    if not check:
        return 0

    report = check_debug_artifacts(root=root, artifact_dir=artifact_dir)
    for issue in report.issues:
        print(issue.format())
    if report.ok:
        print(f"[OK] debug artifacts passed: {report.summary_line()}")
        return 0
    print(f"[ERROR] debug artifacts failed: {report.summary_line()}")
    return 1
