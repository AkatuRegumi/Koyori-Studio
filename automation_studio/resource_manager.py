from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2, validate_blueprint_v2
from automation_studio.blueprint_v2.models import BlueprintV2Project
from automation_studio.nodes import default_registry

RESOURCE_AUDIT_SCHEMA = "resource_audit_v1"
PROJECT_BUNDLE_SCHEMA = "project_bundle_manifest_v1"

PATH_KEYS = {
    "path",
    "template",
    "template_path",
    "image_path",
    "model_path",
    "weights_path",
    "file",
    "filename",
}
RESOURCE_ID_KEYS = {"resource_id"}
RESOURCE_NODE_SPECS = {
    "resource.point",
    "resource.template_image",
    "resource.region",
    "resource.color_point_set",
    "resource.capture_source",
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _normalize_slashes(value: str) -> str:
    return value.replace("\\", "/")


def _is_probably_path(value: str) -> bool:
    if not value or value.startswith("__"):
        return False
    normalized = _normalize_slashes(value)
    if normalized.startswith(("http://", "https://", "data:")):
        return False
    if "/" in normalized:
        return True
    suffixes = (
        ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif",
        ".onnx", ".pt", ".pth", ".engine", ".yaml", ".json", ".txt",
    )
    return normalized.lower().endswith(suffixes)


def _path_exists(base_dir: Path, path_value: str) -> tuple[bool, Path]:
    p = Path(path_value)
    if not p.is_absolute():
        p = base_dir / Path(_normalize_slashes(path_value))
    return p.exists(), p


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class ResourceIssue:
    severity: str
    code: str
    message: str
    location: str = ""

    def format(self) -> str:
        loc = f" {self.location}" if self.location else ""
        return f"[{self.severity}] {self.code}{loc}: {self.message}"


@dataclass
class ResourceReference:
    owner_kind: str
    owner_id: str
    field_path: str
    value: str
    reference_kind: str
    exists: bool | None = None
    resolved_path: str = ""
    resource_type: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ResourceAuditReport:
    project_path: str
    project_name: str
    schema_version: str = RESOURCE_AUDIT_SCHEMA
    resource_count: int = 0
    resource_node_count: int = 0
    path_reference_count: int = 0
    resource_id_reference_count: int = 0
    copied_file_count: int = 0
    references: list[ResourceReference] = field(default_factory=list)
    issues: list[ResourceIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[ResourceIssue]:
        return [i for i in self.issues if i.severity == "ERROR"]

    @property
    def warnings(self) -> list[ResourceIssue]:
        return [i for i in self.issues if i.severity == "WARN"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, code: str, message: str, location: str = "") -> None:
        self.issues.append(ResourceIssue("ERROR", code, message, location))

    def warn(self, code: str, message: str, location: str = "") -> None:
        self.issues.append(ResourceIssue("WARN", code, message, location))

    def summary_line(self) -> str:
        return (
            f"resources={self.resource_count} resource_nodes={self.resource_node_count} "
            f"path_refs={self.path_reference_count} resource_id_refs={self.resource_id_reference_count} "
            f"errors={len(self.errors)} warnings={len(self.warnings)}"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "project_path": self.project_path,
            "project_name": self.project_name,
            "summary": {
                "resources": self.resource_count,
                "resource_nodes": self.resource_node_count,
                "path_references": self.path_reference_count,
                "resource_id_references": self.resource_id_reference_count,
                "copied_files": self.copied_file_count,
                "errors": len(self.errors),
                "warnings": len(self.warnings),
            },
            "references": [r.to_dict() for r in self.references],
            "issues": [asdict(i) for i in self.issues],
        }


def _walk_values(value: Any, prefix: str = "") -> Iterable[tuple[str, str, str]]:
    """Yield (field_path, key, string_value) for nested dict/list string values."""
    if isinstance(value, dict):
        for key, sub in value.items():
            sub_prefix = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(sub, str):
                yield sub_prefix, str(key), sub
            else:
                yield from _walk_values(sub, sub_prefix)
    elif isinstance(value, list):
        for idx, sub in enumerate(value):
            sub_prefix = f"{prefix}[{idx}]" if prefix else f"[{idx}]"
            if isinstance(sub, str):
                yield sub_prefix, "", sub
            else:
                yield from _walk_values(sub, sub_prefix)


def audit_project_resources(project_path: str | Path, *, strict_missing: bool = False) -> ResourceAuditReport:
    project_path = Path(project_path)
    project = load_blueprint_v2(project_path)
    base_dir = project_path.resolve().parent
    report = ResourceAuditReport(
        project_path=str(project_path),
        project_name=project.name,
        resource_count=len(project.resources),
        resource_node_count=sum(1 for n in project.nodes if n.spec in RESOURCE_NODE_SPECS),
    )

    registry = default_registry()
    validation = validate_blueprint_v2(project, registry)
    for err in validation.errors:
        report.error("BLUEPRINT_VALIDATE_ERROR", err, str(project_path))
    for warn in validation.warnings:
        report.warn("BLUEPRINT_VALIDATE_WARNING", warn, str(project_path))

    resource_by_id = {r.id: r for r in project.resources}
    used_resource_ids: set[str] = set()
    path_values: dict[str, list[str]] = {}

    def record_path(owner_kind: str, owner_id: str, field_path: str, value: str) -> None:
        exists, resolved = _path_exists(base_dir, value)
        ref = ResourceReference(
            owner_kind=owner_kind,
            owner_id=owner_id,
            field_path=field_path,
            value=value,
            reference_kind="path",
            exists=exists,
            resolved_path=str(resolved),
        )
        report.references.append(ref)
        path_values.setdefault(_normalize_slashes(value), []).append(f"{owner_kind}:{owner_id}:{field_path}")
        if not exists:
            msg = f"path reference does not exist: {value}"
            if strict_missing:
                report.error("RESOURCE_PATH_MISSING", msg, f"{owner_kind}:{owner_id}.{field_path}")
            else:
                report.warn("RESOURCE_PATH_MISSING", msg, f"{owner_kind}:{owner_id}.{field_path}")

    def record_resource_id(owner_kind: str, owner_id: str, field_path: str, value: str) -> None:
        if not value:
            return
        resource = resource_by_id.get(value)
        report.references.append(
            ResourceReference(
                owner_kind=owner_kind,
                owner_id=owner_id,
                field_path=field_path,
                value=value,
                reference_kind="resource_id",
                exists=resource is not None,
                resource_type=resource.resource_type if resource else "",
            )
        )
        used_resource_ids.add(value)
        if resource is None:
            report.error("RESOURCE_ID_MISSING", f"resource_id does not exist: {value}", f"{owner_kind}:{owner_id}.{field_path}")

    for node in project.nodes:
        for field_path, key, value in _walk_values(node.params):
            if key in RESOURCE_ID_KEYS:
                record_resource_id("node", node.id, f"params.{field_path}", value)
            if key in PATH_KEYS or _is_probably_path(value):
                record_path("node", node.id, f"params.{field_path}", value)

    for resource in project.resources:
        for field_path, key, value in _walk_values(resource.value):
            if key in PATH_KEYS or _is_probably_path(value):
                record_path("resource", resource.id, f"value.{field_path}", value)

    report.path_reference_count = sum(1 for r in report.references if r.reference_kind == "path")
    report.resource_id_reference_count = sum(1 for r in report.references if r.reference_kind == "resource_id")

    for resource_id in sorted(set(resource_by_id) - used_resource_ids):
        report.warn("RESOURCE_UNUSED", f"blueprint_v2.resources item is not referenced by any resource node: {resource_id}", f"resource:{resource_id}")

    for value, locations in sorted(path_values.items()):
        if len(locations) > 1:
            report.warn("RESOURCE_PATH_DUPLICATE", f"path is referenced {len(locations)} times: {value}", ", ".join(locations[:5]))

    return report


def render_resource_audit_text(report: ResourceAuditReport) -> str:
    lines = [
        "Resource Audit v1",
        "=================",
        f"schema_version={report.schema_version}",
        f"project={report.project_path}",
        f"summary={report.summary_line()}",
        "",
        "References:",
    ]
    if not report.references:
        lines.append("  - none")
    for ref in report.references:
        if ref.reference_kind == "path":
            lines.append(f"  - path {ref.owner_kind}:{ref.owner_id}.{ref.field_path} value={ref.value} exists={ref.exists}")
        else:
            lines.append(f"  - resource_id {ref.owner_kind}:{ref.owner_id}.{ref.field_path} value={ref.value} exists={ref.exists}")
    lines.append("")
    lines.append("Issues:")
    if not report.issues:
        lines.append("  - none")
    for issue in report.issues:
        lines.append("  - " + issue.format())
    return "\n".join(lines) + "\n"


def write_resource_audit(report: ResourceAuditReport, output_dir: str | Path = "runs/latest") -> tuple[Path, Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "resource_audit.json"
    txt_path = output_dir / "resource_audit.txt"
    json_path.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_resource_audit_text(report), encoding="utf-8")
    return json_path, txt_path


def _safe_bundle_relpath(original: str, index: int) -> Path:
    normalized = _normalize_slashes(original).lstrip("/")
    if ":" in normalized[:3]:
        normalized = normalized.replace(":", "")
    parts = [p for p in Path(normalized).parts if p not in ("..", ".", "")]
    if not parts:
        parts = [f"resource_{index}"]
    return Path("resources") / Path(*parts)


def _rewrite_paths_in_value(value: Any, rewrite_map: dict[str, str]) -> Any:
    if isinstance(value, dict):
        new = {}
        for key, sub in value.items():
            if isinstance(sub, str) and (key in PATH_KEYS or _is_probably_path(sub)):
                new[key] = rewrite_map.get(sub, rewrite_map.get(_normalize_slashes(sub), sub))
            else:
                new[key] = _rewrite_paths_in_value(sub, rewrite_map)
        return new
    if isinstance(value, list):
        return [_rewrite_paths_in_value(x, rewrite_map) for x in value]
    return value


def _copy_project(project: BlueprintV2Project) -> BlueprintV2Project:
    return copy.deepcopy(project)


def export_project_bundle(project_path: str | Path, output: str | Path, *, strict_missing: bool = False) -> tuple[dict[str, Any], ResourceAuditReport]:
    project_path = Path(project_path)
    output = Path(output)
    project = load_blueprint_v2(project_path)
    audit = audit_project_resources(project_path, strict_missing=strict_missing)
    if strict_missing and not audit.ok:
        raise ValueError("resource audit failed before bundle export:\n" + "\n".join(i.format() for i in audit.errors))

    if output.suffix.lower() == ".zip":
        bundle_dir = output.with_suffix("")
        if bundle_dir.exists():
            shutil.rmtree(bundle_dir)
        bundle_dir.mkdir(parents=True, exist_ok=True)
        zip_output = output
    else:
        bundle_dir = output
        if bundle_dir.exists():
            shutil.rmtree(bundle_dir)
        bundle_dir.mkdir(parents=True, exist_ok=True)
        zip_output = None

    base_dir = project_path.resolve().parent
    rewrite_map: dict[str, str] = {}
    copied: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    seen_sources: set[str] = set()

    path_refs = [r for r in audit.references if r.reference_kind == "path"]
    for idx, ref in enumerate(path_refs, start=1):
        source = Path(ref.resolved_path)
        source_key = str(source.resolve()) if source.exists() else ref.value
        if source_key in seen_sources:
            continue
        seen_sources.add(source_key)
        if not source.exists():
            missing.append(ref.to_dict())
            continue
        target_rel = _safe_bundle_relpath(ref.value, idx)
        target_abs = bundle_dir / target_rel
        target_abs.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target_abs)
        rel_text = _normalize_slashes(str(target_rel))
        rewrite_map[ref.value] = rel_text
        rewrite_map[_normalize_slashes(ref.value)] = rel_text
        copied.append({
            "original": ref.value,
            "resolved_path": str(source),
            "bundle_path": rel_text,
            "size_bytes": target_abs.stat().st_size,
            "sha256": _sha256(target_abs),
        })

    bundled_project = _copy_project(project)
    for node in bundled_project.nodes:
        node.params = _rewrite_paths_in_value(node.params, rewrite_map)
    for resource in bundled_project.resources:
        resource.value = _rewrite_paths_in_value(resource.value, rewrite_map)
    bundled_project.meta = dict(bundled_project.meta)
    bundled_project.meta["project_bundle"] = {
        "schema_version": PROJECT_BUNDLE_SCHEMA,
        "exported_at": _now(),
        "source_project": str(project_path),
        "resource_files_copied": len(copied),
    }

    save_blueprint_v2(bundled_project, bundle_dir / "project.blueprint_v2.json")
    (bundle_dir / "resource_audit.json").write_text(json.dumps(audit.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (bundle_dir / "resource_audit.txt").write_text(render_resource_audit_text(audit), encoding="utf-8")

    manifest = {
        "schema_version": PROJECT_BUNDLE_SCHEMA,
        "exported_at": _now(),
        "source_project": str(project_path),
        "project_file": "project.blueprint_v2.json",
        "project_name": project.name,
        "resource_audit": {
            "json": "resource_audit.json",
            "txt": "resource_audit.txt",
            "summary": audit.to_dict()["summary"],
        },
        "files": copied,
        "missing_files": missing,
        "boundary": {
            "runtime_semantics_changed": False,
            "runner_reads_bundle_directly": False,
            "blueprint_v2_is_copied_with_rewritten_relative_paths": True,
        },
    }
    (bundle_dir / "project_bundle_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if zip_output is not None:
        if zip_output.exists():
            zip_output.unlink()
        shutil.make_archive(str(zip_output.with_suffix("")), "zip", root_dir=bundle_dir)

    audit.copied_file_count = len(copied)
    return manifest, audit


def _bundle_dir_from_path(path: str | Path) -> Path:
    path = Path(path)
    if path.suffix.lower() == ".zip":
        extract_dir = path.with_suffix("")
        if extract_dir.exists():
            shutil.rmtree(extract_dir)
        shutil.unpack_archive(str(path), str(extract_dir), "zip")
        return extract_dir
    return path


def check_project_bundle(bundle: str | Path, *, strict_missing: bool = False) -> tuple[dict[str, Any], list[ResourceIssue]]:
    bundle_dir = _bundle_dir_from_path(bundle)
    issues: list[ResourceIssue] = []
    manifest_path = bundle_dir / "project_bundle_manifest.json"
    project_path = bundle_dir / "project.blueprint_v2.json"
    if not manifest_path.exists():
        issues.append(ResourceIssue("ERROR", "BUNDLE_MANIFEST_MISSING", "project_bundle_manifest.json is missing", str(bundle_dir)))
        return {}, issues
    if not project_path.exists():
        issues.append(ResourceIssue("ERROR", "BUNDLE_PROJECT_MISSING", "project.blueprint_v2.json is missing", str(bundle_dir)))
        return {}, issues
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != PROJECT_BUNDLE_SCHEMA:
        issues.append(ResourceIssue("ERROR", "BUNDLE_SCHEMA_INVALID", f"invalid schema: {manifest.get('schema_version')!r}", str(manifest_path)))
    for file_info in manifest.get("files", []):
        rel = file_info.get("bundle_path", "")
        if not rel:
            issues.append(ResourceIssue("ERROR", "BUNDLE_FILE_PATH_EMPTY", "file entry has no bundle_path", str(manifest_path)))
            continue
        p = bundle_dir / rel
        if not p.exists():
            issues.append(ResourceIssue("ERROR", "BUNDLE_FILE_MISSING", f"bundled file is missing: {rel}", str(p)))
        elif file_info.get("sha256") and _sha256(p) != file_info.get("sha256"):
            issues.append(ResourceIssue("ERROR", "BUNDLE_FILE_HASH_MISMATCH", f"sha256 mismatch: {rel}", str(p)))
    project = load_blueprint_v2(project_path)
    validation = validate_blueprint_v2(project, default_registry())
    for error in validation.errors:
        issues.append(ResourceIssue("ERROR", "BUNDLE_PROJECT_INVALID", error, str(project_path)))
    audit = audit_project_resources(project_path, strict_missing=strict_missing)
    for issue in audit.issues:
        if issue.severity == "ERROR":
            issues.append(issue)
    return manifest, issues


def import_project_bundle(bundle: str | Path, output: str | Path) -> tuple[dict[str, Any], list[ResourceIssue]]:
    source_dir = _bundle_dir_from_path(bundle)
    output = Path(output)
    if output.exists():
        shutil.rmtree(output)
    shutil.copytree(source_dir, output)
    return check_project_bundle(output)


def run_project_bundle_self_test(root: str | Path = ".") -> tuple[dict[str, Any], list[ResourceIssue]]:
    root = Path(root)
    project = root / "examples" / "state_machine_scope_watcher_monitor_demo.blueprint_v2.json"
    if not project.exists():
        from automation_studio.blueprint_v2 import make_state_machine_scope_watcher_monitor_demo_project

        save_blueprint_v2(make_state_machine_scope_watcher_monitor_demo_project(), project)
    out = root / "runs" / "latest" / "project_bundle_self_test"
    manifest, _audit = export_project_bundle(project, out, strict_missing=False)
    _manifest, issues = check_project_bundle(out, strict_missing=False)
    imported = root / "runs" / "latest" / "project_bundle_self_test_imported"
    _imported_manifest, import_issues = import_project_bundle(out, imported)
    issues.extend(import_issues)
    return manifest, issues


def print_resource_audit(projects: list[str], *, check: bool = False, output_dir: str = "runs/latest", strict_missing: bool = False) -> int:
    if not projects:
        projects = ["examples/state_machine_scope_watcher_monitor_demo.blueprint_v2.json"]
    exit_code = 0
    last_report: ResourceAuditReport | None = None
    for project in projects:
        report = audit_project_resources(project, strict_missing=strict_missing)
        last_report = report
        print(render_resource_audit_text(report), end="")
        if check and not report.ok:
            exit_code = 1
    if last_report is not None:
        write_resource_audit(last_report, output_dir=output_dir)
    if exit_code == 0:
        print(f"[OK] resource audit passed: projects={len(projects)}")
    else:
        print(f"[ERROR] resource audit failed: projects={len(projects)}")
    return exit_code


def print_project_bundle_result(
    *,
    export_project: str = "",
    output: str = "runs/latest/project_bundle",
    check_bundle: str = "",
    import_bundle: str = "",
    self_test: bool = False,
    strict_missing: bool = False,
) -> int:
    issues: list[ResourceIssue] = []
    if self_test:
        manifest, issues = run_project_bundle_self_test(Path("."))
        print("Project Bundle v1")
        print("=================")
        print(f"schema_version={PROJECT_BUNDLE_SCHEMA}")
        print(f"self_test_output=runs/latest/project_bundle_self_test")
        print(f"files={len(manifest.get('files', []))} missing_files={len(manifest.get('missing_files', []))}")
    elif export_project:
        manifest, audit = export_project_bundle(export_project, output, strict_missing=strict_missing)
        print("Project Bundle v1")
        print("=================")
        print(f"schema_version={PROJECT_BUNDLE_SCHEMA}")
        print(f"export_project={export_project}")
        print(f"output={output}")
        print(f"files={len(manifest.get('files', []))} missing_files={len(manifest.get('missing_files', []))}")
        issues.extend(audit.errors)
    elif check_bundle:
        manifest, issues = check_project_bundle(check_bundle, strict_missing=strict_missing)
        print("Project Bundle v1")
        print("=================")
        print(f"schema_version={PROJECT_BUNDLE_SCHEMA}")
        print(f"check={check_bundle}")
        print(f"files={len(manifest.get('files', [])) if manifest else 0} missing_files={len(manifest.get('missing_files', [])) if manifest else 0}")
    elif import_bundle:
        manifest, issues = import_project_bundle(import_bundle, output)
        print("Project Bundle v1")
        print("=================")
        print(f"schema_version={PROJECT_BUNDLE_SCHEMA}")
        print(f"import={import_bundle}")
        print(f"output={output}")
        print(f"files={len(manifest.get('files', [])) if manifest else 0}")
    else:
        print("Project Bundle v1")
        print("=================")
        print("No action selected. Use --export, --check, --import, or --self-test.")
        return 1
    for issue in issues:
        print(issue.format())
    if issues:
        print(f"[ERROR] project bundle failed: errors={len([i for i in issues if i.severity == 'ERROR'])} warnings={len([i for i in issues if i.severity == 'WARN'])}")
        return 1 if any(i.severity == "ERROR" for i in issues) else 0
    print("[OK] project bundle passed")
    return 0
