"""In-memory authoring proposals for saved Blueprint v2 documents."""

from __future__ import annotations

from base64 import b64decode, b64encode
from collections import Counter, defaultdict
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from math import isfinite
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from automation_studio.architecture_guard import guard_blueprint_payload
from automation_studio.blueprint_v2 import BlueprintV2Project, save_blueprint_v2
from automation_studio.blueprint_v2.serializer import parse_blueprint_v2
from automation_studio.blueprint_v2.validator import BlueprintValidationError
from automation_studio.runtime_plan.diagnostics import bounded_failure_summary_text
from automation_studio.nodes import default_registry
from automation_studio.resident_product_process import ResidentSingleInstanceLock, _atomic_write_json
from automation_studio.resident_run_journal import blueprint_document_sha256
from automation_studio.resource_manager import PATH_KEYS
from automation_studio.run_reports import read_canonical_run_evidence, resolve_canonical_run_evidence_path
from automation_studio.run_storage_settings import resolve_runs_root
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.diagnostics import RuntimePlanCompileError
from automation_studio.task_outline_authoring import FILL_SCHEMA, FILL_SPECS, apply_outline_ai_fill


_AUTHORITY_TYPES = {
    "input_execution_policy", "supervised_desktop_io_policy", "window_binding",
    "capture_source", "capture_transport", "output_transport", "desktop_operator_profile",
}
_AUTHORITY_PREFIXES = ("window_target", "model_resource", "vision_model", "yolo_model")
_AUTHORITY_FIELDS = {
    "settings", "real_input", "execution_scope", "window_binding_id", "target_hwnd", "hwnd",
    "capture_source_id", "capture_transport_id", "output_transport_id",
    "allowed_actions", "side_effect_policy", "approval_status", "artifact_descriptor",
    "model_bindings", "credential", "credentials", "api_key", "access_token", "password",
}
_OPERATIONS = {
    "update_node_params": ("node_id params", ""),
    "update_node_meta": ("node_id", "title position enabled"),
    "add_node": ("node", ""),
    "remove_node": ("node_id", ""),
    "add_edge": ("edge", ""),
    "remove_edge": ("edge_id", ""),
    "update_group": ("group_id", "title color add_node_ids remove_node_ids"),
    "update_resource_value": ("resource_id value", ""),
}
_SCAFFOLD = "task_outline_scaffold"
_HOST_PATH = re.compile(r"(?i)(?:\b[a-z]:[\\/]|\\\\|(?:^|\s)/(?!/))")


def canonical_blueprint_sha256(project: BlueprintV2Project) -> str:
    return blueprint_document_sha256(project)


def _authority_type(name: str) -> bool:
    return name in _AUTHORITY_TYPES or name.startswith(_AUTHORITY_PREFIXES)


def protected_patch_field(name: str) -> bool:
    return (_authority_type(name) or name in _AUTHORITY_FIELDS or name in PATH_KEYS
            or name.endswith(("_path", "_api_key", "_credential", "_password")))


def public_blueprint_fields(value):
    if isinstance(value, dict):
        return {key: public_blueprint_fields(item) for key, item in value.items()
                if not protected_patch_field(key) and not _HOST_PATH.search(key)}
    if isinstance(value, list):
        return [public_blueprint_fields(item) for item in value]
    if isinstance(value, str) and _HOST_PATH.search(value):
        return "<本地路径已隐藏>"
    return value


class _PatchError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _check_shape(value, required: str, optional: str = ""):
    if not isinstance(value, dict):
        raise _PatchError("PATCH_OPERATION_INVALID", "补丁字段必须是对象")
    required_keys = set(required.split())
    extra = value.keys() - required_keys - set(optional.split())
    if any(protected_patch_field(key) for key in extra):
        raise _PatchError("PATCH_SENSITIVE_AUTHORITY_FORBIDDEN", "补丁不能更改权限、绑定或文件路径")
    if extra or not required_keys <= value.keys():
        raise _PatchError("PATCH_OPERATION_INVALID", "补丁操作含未知字段或缺少必填字段")


def _check_payload(value, authority_ids):
    if isinstance(value, dict):
        for key, item in value.items():
            if protected_patch_field(key) or (
                key.endswith("resource_id") and isinstance(item, str) and item in authority_ids
            ):
                raise _PatchError("PATCH_SENSITIVE_AUTHORITY_FORBIDDEN", "补丁不能更改权限、绑定或文件路径")
            _check_payload(item, authority_ids)
    elif isinstance(value, list):
        for item in value:
            _check_payload(item, authority_ids)


def _text_fields(value, required="", optional=""):
    for key in required.split():
        if not isinstance(value[key], str) or not value[key].strip():
            raise _PatchError("PATCH_OPERATION_INVALID", f"{key} 必须是非空字符串")
    for key in optional.split():
        if key in value and not isinstance(value[key], str):
            raise _PatchError("PATCH_OPERATION_INVALID", f"{key} 必须是字符串")


def _node_meta(fields):
    _text_fields(fields, optional="title")
    if "enabled" in fields and type(fields["enabled"]) is not bool:
        raise _PatchError("PATCH_OPERATION_INVALID", "enabled 必须是布尔值")
    if "position" in fields:
        position = fields["position"]
        _check_shape(position, "x y")
        if any(type(axis) not in (int, float) or not isfinite(axis) for axis in position.values()):
            raise _PatchError("PATCH_OPERATION_INVALID", "位置坐标必须是有限数字")


def _find(rows, row_id):
    for row in rows:
        if row["id"] == row_id:
            return row
    raise _PatchError("PATCH_OBJECT_NOT_FOUND", f"找不到对象 {row_id}")


def _check_node(node):
    spec = node["spec"]
    if spec.startswith("desktop.") or (spec.startswith("resource.") and _authority_type(spec[9:])):
        raise _PatchError("PATCH_SENSITIVE_AUTHORITY_FORBIDDEN", "补丁不能增删或修改权限与目标绑定节点")


def _check_edge(data, edge):
    # Exec links can activate a desktop handoff. Resource links can replace
    # the input policy, window binding, capture source, or admitted model.
    endpoints = {edge["src_node"], edge["dst_node"]}
    for node in data["nodes"]:
        if node["id"] in endpoints:
            _check_node(node)
    if edge["kind"] == "resource" and any(
        _authority_type(edge[key]) or edge[key] == "model" for key in ("src_port", "dst_port")
    ):
        raise _PatchError("PATCH_SENSITIVE_AUTHORITY_FORBIDDEN", "补丁不能改接权限或模型端口")


def _check_stage_scope(data, action, operation, group, allowed):
    def deny():
        raise _PatchError("PATCH_OUT_OF_STAGE_SCOPE", "操作超出当前阶段，或触及受保护的骨架与共享资源")

    def removable(edge):
        if edge["id"].startswith(f"{_SCAFFOLD}:") or not ({edge["src_node"], edge["dst_node"]} & allowed):
            deny()

    if action in {"update_node_params", "update_node_meta", "remove_node"}:
        node_id = operation["node_id"]
        if node_id not in allowed:
            deny()
        node = _find(data["nodes"], node_id)
        if _SCAFFOLD in node["ui"] and (action != "update_node_meta" or "enabled" in operation):
            deny()
        if action == "remove_node":
            for edge in data["edges"]:
                if node_id in (edge["src_node"], edge["dst_node"]):
                    removable(edge)
            if any(other is not group and node_id in other["node_ids"] for other in data["groups"]):
                deny()
    elif action == "add_edge":
        edge = operation["edge"]
        if not isinstance(edge, dict):
            return  # The typed edge contract will reject this shape.
        src, dst = edge.get("src_node"), edge.get("dst_node")
        if not isinstance(src, str) or not isinstance(dst, str):
            return
        if (stage_id := group["ui"].get(_SCAFFOLD)) and edge.get("kind") == "exec":
            anchors = {node["id"] for node in data["nodes"] if node["ui"].get(_SCAFFOLD) == stage_id}
            if (src in anchors and src != f"{stage_id}__outline_body") or (
                dst in anchors and not dst.startswith(f"{stage_id}__outline_exit_")
            ):
                deny()
        if src in allowed and dst in allowed:
            return
        if edge.get("kind") == "resource" and dst in allowed:
            if any(node["id"] == src and node["spec"].startswith("resource.") for node in data["nodes"]):
                return
        deny()
    elif action == "remove_edge":
        removable(_find(data["edges"], operation["edge_id"]))
    elif action == "update_group":
        if operation["group_id"] != group["id"]:
            deny()
        for field in ("add_node_ids", "remove_node_ids"):
            ids = operation.get(field, [])
            if isinstance(ids, list) and any(isinstance(member, str) and member not in allowed for member in ids):
                deny()
        removed = operation.get("remove_node_ids", [])
        if isinstance(removed, list) and any(
            node["id"] in removed and _SCAFFOLD in node["ui"] for node in data["nodes"]
        ):
            deny()
    elif action == "update_resource_value":
        deny()


def _apply_operation(data, operation, authority_ids, group=None, allowed=None):
    action = operation.get("op") if isinstance(operation, dict) else None
    if not isinstance(action, str) or not action:
        raise _PatchError("PATCH_OPERATION_INVALID", "op 必须是非空操作名")
    if action not in _OPERATIONS:
        raise _PatchError("PATCH_OPERATION_UNKNOWN", "不支持此补丁操作")
    required, optional = _OPERATIONS[action]
    _check_shape(operation, f"op {required}", optional)
    _text_fields(operation, " ".join(key for key in required.split() if key.endswith("_id")))
    if group is not None:
        _check_stage_scope(data, action, operation, group, allowed)

    if action in {"update_node_params", "update_node_meta", "remove_node"}:
        node_id = operation["node_id"]
        node = _find(data["nodes"], node_id)
        _check_node(node)
        if action == "update_node_params":
            params = operation["params"]
            if not isinstance(params, dict):
                raise _PatchError("PATCH_OPERATION_INVALID", "params 必须是对象")
            _check_payload(params, authority_ids)
            node.setdefault("params", {}).update(params)
        elif action == "update_node_meta":
            fields = {key: operation[key] for key in optional.split() if key in operation}
            _node_meta(fields)
            node.update(fields)
        else:
            if node_id == data["entry_node"] or any(
                node_id in (watcher["watch_node"], watcher["target_node"]) for watcher in data["watchers"]
            ):
                raise _PatchError("PATCH_NODE_IN_USE", "不能删除入口或仍被 Watcher 引用的节点")
            linked = [edge for edge in data["edges"] if node_id in (edge["src_node"], edge["dst_node"])]
            for edge in linked:
                _check_edge(data, edge)
            data["edges"] = [edge for edge in data["edges"] if edge not in linked]
            data["nodes"].remove(node)
            for group in data["groups"]:
                group["node_ids"] = [member for member in group["node_ids"] if member != node_id]
    elif action == "add_node":
        node = operation["node"]
        _check_shape(node, "id spec", "title position params enabled")
        _text_fields(node, "id spec")
        if group is not None:
            stage_id = group["ui"].get(_SCAFFOLD)
            occupied = ({existing["id"] for existing in data["nodes"]} |
                        {instance["instance_id"] for instance in data.get("subblueprint_instances", [])})
            if node["id"] in occupied or (stage_id and node["id"].startswith(f"{stage_id}__outline")):
                raise _PatchError("PATCH_OUT_OF_STAGE_SCOPE", "新增节点 ID 已被占用或属于大纲保留骨架")
        _check_node(node)
        _node_meta(node)
        params = node.get("params", {})
        if not isinstance(params, dict):
            raise _PatchError("PATCH_OPERATION_INVALID", "params 必须是对象")
        _check_payload(params, authority_ids)
        if "position" not in node:
            positions = [existing["position"] for existing in data["nodes"]
                         if group is None or existing["id"] in group["node_ids"]]
            if positions:
                rightmost = max(positions, key=lambda point: point["x"])
                node["position"] = {"x": rightmost["x"] + 290, "y": rightmost["y"]}
            elif group is not None:
                node["position"] = {"x": group["position"]["x"] + 24, "y": group["position"]["y"] + 64}
        data["nodes"].append(node)
        if group is not None:
            group["node_ids"].append(node["id"])
            allowed.add(node["id"])
            if stage_id:
                node["ui"] = {"task_outline_body": stage_id}
    elif action == "add_edge":
        edge = operation["edge"]
        _check_shape(edge, "id kind src_node src_port dst_node dst_port", "binding_options")
        _text_fields(edge, "id kind src_node src_port dst_node dst_port")
        if group is not None and (
            edge["id"].startswith(f"{_SCAFFOLD}:") or any(row["id"] == edge["id"] for row in data["edges"])
        ):
            raise _PatchError("PATCH_OUT_OF_STAGE_SCOPE", "新增连线 ID 已被占用或属于大纲保留骨架")
        options = edge.get("binding_options", {})
        if not isinstance(options, dict):
            raise _PatchError("PATCH_OPERATION_INVALID", "binding_options 必须是对象")
        _check_payload(options, authority_ids)
        _check_edge(data, edge)
        data["edges"].append(edge)
    elif action == "remove_edge":
        edge = _find(data["edges"], operation["edge_id"])
        _check_edge(data, edge)
        data["edges"].remove(edge)
    elif action == "update_group":
        group = _find(data["groups"], operation["group_id"])
        _text_fields(operation, optional="title color")
        for key in ("title", "color"):
            if key in operation:
                group[key] = operation[key]
        added = operation.get("add_node_ids", [])
        removed = operation.get("remove_node_ids", [])
        for ids in (added, removed):
            if not isinstance(ids, list) or any(not isinstance(member, str) or not member for member in ids):
                raise _PatchError("PATCH_OPERATION_INVALID", "分组成员必须是节点或子蓝图实例 ID 列表")
        group["node_ids"] = list(dict.fromkeys(
            [member for member in group["node_ids"] if member not in removed] + added
        ))
    else:  # update_resource_value
        resource = _find(data["resources"], operation["resource_id"])
        value = operation["value"]
        if _authority_type(resource["resource_type"]):
            raise _PatchError("PATCH_SENSITIVE_AUTHORITY_FORBIDDEN", "补丁不能修改权限、目标或模型资源")
        if not isinstance(value, dict):
            raise _PatchError("PATCH_OPERATION_INVALID", "value 必须是对象")
        _check_payload(value, authority_ids)
        resource["value"].update(value)


def _changes(before, after, nested_field=None):
    changes = {}
    for key in sorted(before.keys() | after.keys()):
        if key in before and key in after and before[key] == after[key]:
            continue
        if key == nested_field:
            changes[key] = _changes(before.get(key, {}), after.get(key, {}))
        else:
            changes[key] = {"before": before.get(key), "after": after.get(key)}
            if key not in before or key not in after:
                changes[key]["presence"] = "added" if key in after else "removed"
    return changes


def _diff(before, after):
    result = {}
    summary = []
    for section, label, nested in (
        ("nodes", "节点", "params"), ("edges", "连线", None),
        ("groups", "分组", None), ("resources", "资源", "value"),
    ):
        old = {row["id"]: row for row in before[section]}
        new = {row["id"]: row for row in after[section]}
        result[section] = changes = {
            "added": [row for key, row in new.items() if key not in old],
            "removed": [row for key, row in old.items() if key not in new],
            "modified": [
                {"id": key, "changes": _changes(old[key], row, nested)}
                for key, row in new.items() if key in old and old[key] != row
            ],
        }
        counts = " · ".join(
            f"{symbol}{len(changes[key])}" for key, symbol in (
                ("added", "+"), ("removed", "−"), ("modified", "~")
            ) if changes[key]
        )
        if counts:
            summary.append(f"{label} {counts}")
    param_count = sum(
        len(node["changes"].get("params", {})) for node in result["nodes"]["modified"]
    )
    if param_count:
        summary.append(f"参数 ~{param_count}")
    result["summary_lines"] = [*summary, "校验与编译通过"]
    return result


def _failure(base, code, message, **scope):
    return {"ok": False, "base_sha256": base, "issues": [
        {"code": code, "message": message, "severity": "ERROR"},
    ], **scope}


def preview_blueprint_patch(project, operations, *, source_path=None, registry=None, scope_group_id=None) -> dict:
    base_sha = canonical_blueprint_sha256(project)
    original = project.to_dict()
    data = deepcopy(original)
    group = next((row for row in data["groups"] if row["id"] == scope_group_id), None)
    scope = {"scope_group_id": scope_group_id,
             "scope_stage_id": group["ui"].get(_SCAFFOLD) if group else None}
    if scope_group_id is not None and group is None:
        return _failure(base_sha, "PATCH_SCOPE_GROUP_NOT_FOUND", "找不到指定阶段分组", **scope)
    allowed = set(group["node_ids"]) if group else None
    authority_ids = {row["id"] for row in data["resources"] if _authority_type(row["resource_type"])}
    if not isinstance(operations, list) or not operations:
        return _failure(base_sha, "PATCH_OPERATIONS_REQUIRED", "需要至少一条补丁操作", **scope)
    for index, operation in enumerate(deepcopy(operations)):
        try:
            _apply_operation(data, operation, authority_ids, group, allowed)
        except _PatchError as exc:
            return {"ok": False, "base_sha256": base_sha, "issues": [
                {"code": exc.code, "message": str(exc), "severity": "ERROR", "operation_index": index},
            ], **scope}
    return _validate_candidate(project, data, source_path, registry, base_sha=base_sha, **scope)


def _validate_candidate(project, data, source_path, registry, *, base_sha, compiled_candidate=None, **scope):
    registry = registry or default_registry()
    guard = guard_blueprint_payload(data, source_path=source_path, registry=registry)
    issues = [
        {"code": issue.code, "message": issue.message, "severity": issue.severity}
        for issue in guard.issues
    ]
    if not guard.ok:
        return {"ok": False, "base_sha256": base_sha, "issues": issues, **scope}
    candidate = compiled_candidate or parse_blueprint_v2(data)
    try:
        if compiled_candidate is None:
            compile_blueprint_v2_to_runtime_plan(candidate, registry, source_path=source_path)
    except RuntimePlanCompileError as exc:
        issues.extend({"code": item.code, "message": item.message, "severity": "ERROR"}
                      for item in exc.diagnostics)
    except (ValueError, OSError) as exc:
        issues.append({"code": "PATCH_COMPILE_FAILED", "message": str(exc), "severity": "ERROR"})
    if any(issue["severity"] == "ERROR" for issue in issues):
        return {"ok": False, "base_sha256": base_sha, "issues": issues, **scope}
    candidate_sha = canonical_blueprint_sha256(candidate)
    return {
        "ok": True, "base_sha256": base_sha, "candidate_sha256": candidate_sha,
        "candidate": candidate, "diff": _diff(project.to_dict(), candidate.to_dict()), "issues": issues, **scope,
    }


def preview_new_blueprint(payload, *, source_path, registry=None, inspect_candidate=None):
    from automation_studio.blueprint_runtime_product import compile_blueprint_product

    if inspect_candidate is not None and isinstance(payload, dict):
        inspect_candidate(payload)
    guard = guard_blueprint_payload(payload, source_path=source_path, registry=registry)
    issues = [{"code": issue.code, "message": bounded_failure_summary_text(issue.message), "severity": issue.severity}
              for issue in guard.issues]
    if any(issue.code != "BLUEPRINT_VALIDATOR_ERROR" for issue in guard.errors):
        return {"ok": False, "issues": issues}
    try:
        candidate = compile_blueprint_product(parse_blueprint_v2(payload), source_path=source_path,
                                              registry=registry).project
    except BlueprintValidationError as exc:
        return {"ok": False, "issues": [{
            "code": item.code, "severity": item.severity.upper(), "phase": item.phase,
            "node_id": bounded_failure_summary_text(item.node_id),
            "field": bounded_failure_summary_text(item.parameter), "port": bounded_failure_summary_text(item.port_id),
            "message": bounded_failure_summary_text(item.message),
        } for item in exc.diagnostics] or issues}
    except RuntimePlanCompileError as exc:
        return {"ok": False, "issues": [{
            "code": item.code, "severity": item.severity.upper(), "phase": item.phase,
            "node_id": bounded_failure_summary_text(item.dst_node or item.source_node_id or item.src_node),
            "port": bounded_failure_summary_text(item.dst_port or item.source_port_id or item.src_port),
            "message": bounded_failure_summary_text(item.message),
        } for item in exc.diagnostics]}
    except ValueError as exc:
        return _failure("", "NEW_BLUEPRINT_COMPILE_FAILED", bounded_failure_summary_text(str(exc)))
    if not guard.ok:
        return {"ok": False, "issues": issues}
    return {
        "ok": True, "base_sha256": "", "candidate_sha256": canonical_blueprint_sha256(candidate),
        "candidate": candidate, "diff": _diff(BlueprintV2Project("", "").to_dict(), candidate.to_dict()),
        "issues": issues,
    }


def preview_outline_stage_fill_patch(project, stage_id, fill_payload, *, source_path=None, registry=None):
    base = canonical_blueprint_sha256(project)
    stage = next((stage for stage in _outline_stages(project) if stage["stage_id"] == stage_id), None)
    scope = {"scope_stage_id": stage_id, "scope_group_id": stage["group_id"] if stage else None}
    if stage is None or not any(group.id == stage["group_id"] for group in project.groups):
        return _failure(base, "PATCH_SCOPE_GROUP_NOT_FOUND", "找不到指定大纲阶段", **scope)
    stages = fill_payload.get("stages") if isinstance(fill_payload, dict) else None
    if not isinstance(stages, dict) or set(stages) != {stage_id}:
        return _failure(base, "PATCH_OUT_OF_STAGE_SCOPE", "填充内容只能包含指定阶段", **scope)
    authority_ids = {item.id for item in project.resources if _authority_type(item.resource_type)}
    registry = registry or default_registry()
    try:
        body = stages[stage_id]
        if isinstance(body, dict) and isinstance(body.get("nodes"), list):
            for node in body["nodes"]:
                if isinstance(node, dict):
                    _check_payload(node.get("params", {}), authority_ids)
        candidate = apply_outline_ai_fill(project, fill_payload, registry, source_path=source_path,
                                          scoped_stage=stage_id)
    except _PatchError as exc:
        return _failure(base, exc.code, str(exc), **scope)
    except ValueError as exc:
        return _failure(base, "PATCH_OUTLINE_FILL_INVALID", str(exc), **scope)
    return _validate_candidate(project, candidate.to_dict(), source_path, registry, base_sha=base,
                               compiled_candidate=candidate, **scope)


def _outline_stages(project):
    return project.meta.get("task_outline", {}).get("stages", [])


def _recent_stage_diagnostics(blueprint_path, member_ids, *, runs_root=None):
    if not blueprint_path or not member_ids:
        return None
    try:
        target = str(Path(blueprint_path).resolve()).casefold()
        root = Path(runs_root).resolve() if runs_root is not None else resolve_runs_root()
        canonical_dir = root / "latest" / "canonical_runs"
        if not canonical_dir.is_dir():
            return None
        run_dirs = sorted(
            (entry for entry in canonical_dir.iterdir() if entry.is_dir()),
            key=lambda entry: entry.stat().st_mtime,
            reverse=True,
        )[:15]
    except OSError:
        return None
    for run_dir in run_dirs:
        if not resolve_canonical_run_evidence_path(run_dir).is_file():
            continue
        try:
            evidence = read_canonical_run_evidence(run_dir, expand_shared=False)
        except (OSError, ValueError):
            continue
        receipt = evidence.get("receipt") if isinstance(evidence, dict) else None
        if not isinstance(receipt, dict):
            continue
        src = receipt.get("source_blueprint_path")
        if not isinstance(src, str) or not src.strip():
            continue
        try:
            if str(Path(src).resolve()).casefold() != target:
                continue
        except OSError:
            continue
        result = evidence.get("result") if isinstance(evidence.get("result"), dict) else {}
        trace = result.get("trace") if isinstance(result.get("trace"), list) else []
        counts: dict[str, Counter] = defaultdict(Counter)
        first_failure = ""
        for entry in trace:
            if not isinstance(entry, dict):
                continue
            raw_id = str(entry.get("node_id") or "")
            top_id = raw_id.split("/", 1)[0]
            outcome = str(entry.get("outcome") or "unknown")
            if top_id in member_ids:
                counts[top_id][outcome] += 1
                if not first_failure and outcome in {"failure", "failed", "error", "cancelled_before_issue"}:
                    first_failure = top_id
        run_id = str(evidence.get("run_id") or run_dir.name)
        run_state = str(receipt.get("run_state") or ("completed" if receipt.get("ok") else "unknown"))
        elapsed_ms = int(result.get("run_elapsed_ms") or 0)
        elapsed_text = f"{elapsed_ms / 1000:.1f}s" if elapsed_ms >= 1000 else f"{elapsed_ms}ms"
        stage_outcomes = {
            oid: dict(outcome_counts.most_common(4))
            for oid, outcome_counts in sorted(counts.items(), key=lambda kv: sum(kv[1].values()), reverse=True)[:6]
        }
        parts = [
            f"{oid}({', '.join(f'{k}×{v}' for k, v in outs.items())})"
            for oid, outs in stage_outcomes.items()
        ]
        summary = f"最近运行 {run_id}（{run_state} · {elapsed_text}）"
        if first_failure:
            summary += f" · 本组首故障 {first_failure}"
        if parts:
            summary += " · 本组命中：" + " / ".join(parts)
        else:
            summary += " · 本组节点在最近一次运行中未触发"
        return {
            "run_id": run_id,
            "run_state": run_state,
            "ok": bool(receipt.get("ok")),
            "elapsed_ms": elapsed_ms,
            "first_failure_node": first_failure,
            "stage_outcomes": stage_outcomes,
            "summary_line": summary,
        }
    return None


def build_stage_context_packet(project, blueprint_path, *, stage_id=None, group_id=None, registry=None, runs_root=None):
    stage = next((item for item in _outline_stages(project)
                  if item["stage_id"] in (stage_id, group_id) or item["group_id"] == group_id), None)
    target = stage["group_id"] if stage else group_id
    group = next((group for group in project.groups if group.id == target), None)
    if group is None or (stage_id is not None and (stage is None or stage["stage_id"] != stage_id)):
        raise ValueError("PATCH_SCOPE_GROUP_NOT_FOUND")
    ids = set(group.node_ids)
    group_brief = group.ui.get("stage_brief", "")
    payload = public_blueprint_fields({
        "title": stage["title"] if stage else group.title,
        "brief": stage["goal"] if stage else group_brief,
        **({"stage_brief": group_brief} if stage and group_brief else {}),
        "hold_keys": stage["hold_keys"] if stage else [],
        "entry": f"{stage['stage_id']}__outline_entry" if stage else project.entry_node if project.entry_node in ids else "",
        "exits": stage["exits"] if stage else {},
        "nodes": [node.to_dict() for node in project.nodes if node.id in ids],
        "instances": [{"id": instance.instance_id, "definition": instance.definition_ref}
                      for instance in project.subblueprint_instances if instance.instance_id in ids],
        "edges": [edge.to_dict() for edge in project.edges if {edge.src_node, edge.dst_node} <= ids],
        "boundary": [{"node_id": edge.src_node if edge.src_node in ids else edge.dst_node,
                      "port": edge.src_port if edge.src_node in ids else edge.dst_port,
                      "direction": "out" if edge.src_node in ids else "in", "kind": edge.kind}
                     for edge in project.edges if (edge.src_node in ids) != (edge.dst_node in ids)],
        "resources": [{"id": item.id, "resource_type": item.resource_type, "name": item.name}
                      for item in project.resources],
        "resource_refs": [{"id": node.id, "spec": node.spec, "resource_id": node.params.get("resource_id")}
                          for node in project.nodes if node.spec.startswith("resource.")],
    })
    registry = registry or default_registry()
    specs = []
    for spec_id in dict.fromkeys((*FILL_SPECS, *(node["spec"] for node in payload["nodes"]))):
        if registry.has(spec_id):
            spec = registry.get(spec_id)
            ports = [" ".join(f"{port.name}/{port.layer}/{port.port_type}" for port in ports
                              if port.authoring_connectable) for ports in (spec.inputs, spec.outputs)]
            params = ", ".join(f"{p.name}/{p.param_type}" for p in spec.params
                               if not protected_patch_field(p.name) and not p.name.startswith("mock_"))
            specs.append(f"{spec_id} · 入 {ports[0]} · 出 {ports[1]} · 参数 {params}")
    fill = stage is not None and not stage["filled"]
    shape = (
        f'返回 JSON 对象 {{"schema":"{FILL_SCHEMA}","stages":{{"{stage["stage_id"]}":'
        '{"nodes":[{"id":"step","spec":"core.wait","params":{"seconds":1},"resources":{}}],'
        '"entry_node":"step","edges":[],"exit_bindings":{}}}}。'
        "节点连线使用 from/from_port/to/to_port，每个命名出口在 exit_bindings 下连接 [{from,from_port}]。"
        "补齐全部出口，持键由现有大纲管理。"
        if fill else
        '返回 JSON 对象 {"operations":[...]}。操作格式：\n'
        '- update_node_params (node_id, params) / update_node_meta (node_id, title?, position?, enabled?)\n'
        '- add_node (node: id/spec/title?/position?/params?/enabled?) / remove_node (node_id)\n'
        '- add_edge (edge: id/kind/src_node/src_port/dst_node/dst_port/binding_options?) / remove_edge (edge_id)\n'
        '- update_group (group_id, title?, color?, add_node_ids?, remove_node_ids?)\n'
        '每条操作用 op 指定操作名。沿用组内 ID，新增节点自动入组。'
    )
    recent_diag = _recent_stage_diagnostics(blueprint_path, ids, runs_root=runs_root)
    diag_block = f"\n\n## 最近运行诊断（本组）\n{recent_diag['summary_line']}" if recent_diag else ""
    markdown = (
        f"## 阶段 {payload['title']} · {group.id}\n{payload['brief']}\n\n"
        "其他阶段、人工调参、共享资源以及主流程保持原样。\n"
        f"```json\n{json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}\n```"
        f"{diag_block}\n\n"
        "## 可用 NodeSpec\n" + "\n".join(specs) + "\n\n## 输出契约\n" + shape
    )
    path = str(Path(blueprint_path).resolve()) if blueprint_path else None
    base = canonical_blueprint_sha256(project)
    sid = stage["stage_id"] if stage else None
    arguments = {"blueprint_path": path, "base_sha256": base}
    if fill:
        tool = "koyori_propose_outline_stage_fill"
        arguments["stage_id"] = sid
        field = "fill_payload"
    else:
        tool = "koyori_propose_blueprint_patch"
        arguments["scope_group_id"] = group.id
        field = "operations"
    read_args = {"blueprint_path": path, "stage_or_group_id": sid or group.id}
    handoff = (
        f"先调用 koyori_read_stage_context {json.dumps(read_args, ensure_ascii=False)}。\n"
        f"用 {tool} {json.dumps(arguments, ensure_ascii=False)}，另填必需参数 {field}。"
        "若指纹冲突，停下让用户核对。请以待审提案交付，勿直接写入文件。\n\n" + markdown
    )
    compact_lines = [
        f"请通过 Koyori MCP 修改阶段「{payload['title']}」（分组 `{group.id}`），其他阶段、人工调参、共享资源及主流程保持原样。",
    ]
    if payload["brief"]:
        compact_lines.append(f"阶段说明：{payload['brief']}")
    if recent_diag:
        compact_lines.append(f"最近诊断：{recent_diag['summary_line']}")
    compact_lines.extend([
        f"1. 先调用 koyori_read_stage_context {json.dumps(read_args, ensure_ascii=False)} 读取本阶段节点、只读资源与 NodeSpec 契约；",
        f"2. 最后调用 {tool} {json.dumps(arguments, ensure_ascii=False)}，另填必需参数 {field} 提交待审提案。",
        "若指纹冲突请停下让用户核对，勿直接改写文件。",
    ])
    compact_handoff = "\n".join(compact_lines)
    return {**payload, "blueprint_path": path, "base_sha256": base,
            "scope_group_id": group.id, "scope_stage_id": sid,
            "recommended_mode": "outline_stage_fill" if fill else "scoped_patch",
            "recent_diagnostics": recent_diag,
            "context_markdown": markdown,
            "mcp_compact_prompt": compact_handoff,
            "mcp_handoff_prompt": handoff}


def proposal_template_pngs(record):
    """Read inline PNG assets from the proposal record's save namespace."""
    for relative, encoded in record.get("template_assets", {}).items():
        if not re.fullmatch(r"replay_templates/[a-f0-9]{32}_\d{3,}\.png", relative):
            raise ValueError("NEW_BLUEPRINT_TEMPLATE_PATH_INVALID")
        yield relative, b64decode(encoded, validate=True)
    yield from _proposal_composition_files(record, png_only=True)


def _proposal_composition_files(record, *, png_only=False):
    for relative, asset in record.get("composition_assets", {}).items():
        if png_only and Path(relative).suffix.casefold() != ".png":
            continue
        data = b64decode(asset["data"], validate=True)
        if sha256(data).hexdigest() != asset["sha256"]:
            raise ValueError("NEW_BLUEPRINT_COMPOSITION_ASSET_SHA_MISMATCH")
        yield relative, data


def _create_bundle_directory(path, rollback):
    if not path.is_dir():
        _create_bundle_directory(path.parent, rollback)
        path.mkdir()
        rollback.callback(path.rmdir)


def save_new_blueprint_bundle(target, payload, candidate_sha, assets, rollback, *, validate_staged=False):
    """Validate against staged dependencies, then publish every file exclusively."""
    if target.resolve() != target or target.exists():
        raise ValueError("NEW_BLUEPRINT_TARGET_EXISTS_OR_CHANGED")
    _create_bundle_directory(target.parent, rollback)
    with TemporaryDirectory(prefix=".review-", dir=target.parent) as staging:
        stage = Path(staging).resolve()
        candidate_path = stage / target.name
        for relative, data in assets.items():
            locator = Path(relative)
            destination = target.parent / locator
            if (locator.anchor or ".." in locator.parts or ":" in relative
                    or destination.resolve() != destination or destination == target):
                raise ValueError("NEW_BLUEPRINT_ASSET_PATH_INVALID")
            staged_asset = stage / locator
            staged_asset.parent.mkdir(parents=True, exist_ok=True)
            staged_asset.write_bytes(data)
        preview = preview_new_blueprint(payload, source_path=candidate_path if validate_staged else target)
        if not preview["ok"]:
            raise ValueError("NEW_BLUEPRINT_REVIEW_VALIDATION_FAILED")
        if preview["candidate_sha256"] != candidate_sha:
            raise ValueError("PATCH_CANDIDATE_SHA_MISMATCH")
        save_blueprint_v2(preview["candidate"], candidate_path)
        for relative in assets:
            destination = target.parent / relative
            _create_bundle_directory(destination.parent, rollback)
            os.link(stage / relative, destination)
            rollback.callback(destination.unlink)
        os.link(candidate_path, target)
        rollback.callback(target.unlink)


class BlueprintPatchProposalStore:
    def __init__(self, state_dir: str | Path):
        self.directory = Path(state_dir) / "pending_blueprint_patches"

    def _path(self, proposal_id):
        if not re.fullmatch(r"[0-9a-f]{32}", proposal_id):
            raise ValueError("PATCH_PROPOSAL_ID_INVALID")
        return self.directory / f"{proposal_id}.json"

    def create_proposal(self, blueprint_path, operations, preview, *, title="", reason="", source="mcp",
                         proposal_kind="patch_ops", fill_payload=None, step_evidence=(), template_assets=None,
                         composition_assets=None, repair_evidence=None):
        if not preview["ok"]:
            raise ValueError("PATCH_PREVIEW_REQUIRED")
        now = datetime.now(timezone.utc).isoformat()
        record = {
            "proposal_id": uuid4().hex, "status": "pending",
            "blueprint_path": str(Path(blueprint_path).resolve()),
            "base_sha256": preview["base_sha256"], "candidate_sha256": preview["candidate_sha256"],
            "title": title, "reason": reason, "source": source, "operations": operations,
            "proposal_kind": proposal_kind, "scope_group_id": preview.get("scope_group_id"),
            "scope_stage_id": preview.get("scope_stage_id"),
            "diff": preview["diff"], "created_at": now, "updated_at": now, "resolution_note": "",
        }
        if proposal_kind == "outline_stage_fill":
            record["fill_payload"] = fill_payload
        if repair_evidence is not None:
            record["repair_evidence"] = repair_evidence
        if proposal_kind == "new_blueprint":
            record["blueprint_payload"] = preview["candidate"].to_dict()
            record["step_evidence"] = list(step_evidence)
            if template_assets:
                record["template_assets"] = {
                    path: b64encode(data).decode("ascii") for path, data in template_assets.items()
                }
            if composition_assets:
                record["composition_assets"] = {
                    path: {"data": b64encode(data).decode("ascii"), "sha256": sha256(data).hexdigest()}
                    for path, data in composition_assets.items()
                }
        _atomic_write_json(self._path(record["proposal_id"]), record, sort_keys=False)
        return record

    def get_proposal(self, proposal_id):
        try:
            return json.loads(self._path(proposal_id).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None

    def _is_pending_file(self, path: Path) -> bool:
        # The store writes status on its own top-level line, before any assets
        # in new records. Older sorted files have the same indentation.
        with path.open("rb") as stream:
            for line in stream:
                if line.startswith(b'  "status": '):
                    return line.rstrip(b",\r\n") == b'  "status": "pending"'
        record = self.get_proposal(path.stem)
        return bool(record and record.get("status") == "pending")

    def count_pending(self):
        return sum(1 for path in self.directory.glob("*.json") if self._is_pending_file(path))

    def list_pending(self, blueprint_path=None, *, scope_group_id=None, scope_stage_id=None):
        target = Path(blueprint_path).resolve() if blueprint_path is not None else None
        records = [
            self.get_proposal(path.stem)
            for path in self.directory.glob("*.json")
            if self._is_pending_file(path)
        ]
        return sorted(
            (record for record in records if record and record["status"] == "pending"
             and (target is None or Path(record["blueprint_path"]) == target)
             and (scope_group_id is None or record.get("scope_group_id") == scope_group_id)
             and (scope_stage_id is None or record.get("scope_stage_id") == scope_stage_id)),
            key=lambda record: (record["created_at"], record["proposal_id"]),
        )

    def retarget_pending_new_blueprint(self, proposal_id, new_blueprint_path):
        """Change the target save path of a pending new_blueprint proposal before human approval."""
        target = Path(new_blueprint_path).expanduser().resolve()
        if not target.name.endswith(".blueprint_v2.json") or target.exists():
            raise ValueError("NEW_BLUEPRINT_TARGET_EXISTS_OR_CHANGED")
        path = self._path(proposal_id)
        lock = ResidentSingleInstanceLock(self.directory / ".review.lock",
                                          owner_path=self.directory / ".review.owner")
        if not lock.acquire():
            raise ValueError("PATCH_PROPOSAL_REVIEW_BUSY")
        try:
            record = self.get_proposal(proposal_id)
            if record is None or record["status"] != "pending":
                raise ValueError("PATCH_PROPOSAL_NOT_PENDING")
            if record.get("proposal_kind") != "new_blueprint":
                raise ValueError("PATCH_PROPOSAL_RETARGET_UNSUPPORTED")
            preview = preview_new_blueprint(record["blueprint_payload"], source_path=target)
            if not preview["ok"]:
                raise ValueError("NEW_BLUEPRINT_REVIEW_VALIDATION_FAILED")
            if preview["candidate_sha256"] != record["candidate_sha256"]:
                raise ValueError("PATCH_CANDIDATE_SHA_MISMATCH")
            record.update(
                blueprint_path=str(target),
                updated_at=datetime.now(timezone.utc).isoformat(),
            )
            _atomic_write_json(path, record, sort_keys=False)
            return record
        finally:
            lock.release()

    def mark_status(self, proposal_id, status, note="", *, reviewed_path=None):
        if status not in {"applied", "rejected", "superseded"}:
            raise ValueError("PATCH_PROPOSAL_STATUS_INVALID")
        path = self._path(proposal_id)
        lock = ResidentSingleInstanceLock(self.directory / ".review.lock",
                                          owner_path=self.directory / ".review.owner")
        if not lock.acquire():
            raise ValueError("PATCH_PROPOSAL_REVIEW_BUSY")
        try:
            with ExitStack() as rollback:
                record = self.get_proposal(proposal_id)
                if record is None or record["status"] != "pending":
                    raise ValueError("PATCH_PROPOSAL_NOT_PENDING")
                if status == "applied" and record.get("proposal_kind") == "new_blueprint":
                    if reviewed_path is not None and str(reviewed_path) != record["blueprint_path"]:
                        raise ValueError("NEW_BLUEPRINT_REVIEW_TARGET_CHANGED · 保存路径已变更，请刷新后重新审阅。")
                    self._save_new_blueprint(record, rollback)
                record.update(status=status, resolution_note=note,
                              updated_at=datetime.now(timezone.utc).isoformat())
                _atomic_write_json(path, record, sort_keys=False)
                rollback.pop_all()
            return record
        finally:
            lock.release()

    @staticmethod
    def _save_new_blueprint(record, rollback):
        from PIL import Image

        target = Path(record["blueprint_path"])
        assets = dict(_proposal_composition_files(record))
        for relative, data in proposal_template_pngs(record):
            with Image.open(BytesIO(data), formats=("PNG",)) as image:
                image.verify()
            assets[relative] = data
        save_new_blueprint_bundle(
            target, record["blueprint_payload"], record["candidate_sha256"], assets, rollback,
            validate_staged=bool(record.get("composition_assets")),
        )
