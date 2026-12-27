"""Evaluate authored G3 overlays against one recorded clip through L2."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from hashlib import file_digest
from itertools import zip_longest
import json
import os
from pathlib import Path
from shutil import copyfileobj

from automation_studio.approved_model_runtime_product import MODEL_RUNTIME_ADMISSION_REQUIRED
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationAdmissionError
from automation_studio.controller_product import ControllerProductError, _validate_authorable_continuous_move_to_params
from automation_studio.model_binding_readiness_product import READY, inspect_model_binding_readiness
from automation_studio.nodes.builtin import default_registry
from automation_studio.nodes.task_flow import (
    TASK_MODULE_REFERENCE_SPEC_ID, TIMED_DIRECTIONAL_BEHAVIOR, resolve_timed_directional_controller_params,
)
from automation_studio.replay_capture_provider import verify_blueprint_replay, write_replay_report
from automation_studio.resource_manager import _rewrite_paths_in_value, audit_project_resources
from automation_studio.run_health_summary import MINIMAP_FAILURES, MINIMAP_HITS
from automation_studio.weighted_action_pool import (
    POOL_TYPE, apply_weighted_action_pool_strategy_overrides, normalize_engagement_overrides, parse_actions,
)

_GROUPS = ("controller_params", "movement_params", "action_pool_params")
_TIMING_FIELDS = ("hold_ms", "tap_hold_ms", "tap_gap_ms")
_DIRECTION_FIELDS = {"direction", "directions"}
_MOVE_SPEC = "controller.continuous_move_to_task"
_MOVE_TUNABLE = {"pulse_ms", "stop_radius", "axis_deadzone", "unstick_max_attempts", "reacquire_timeout_ms"}
_NODE_TUNABLE = {
    _MOVE_SPEC: _MOVE_TUNABLE,
    "core.wait": {"seconds"},
    "vision.template_match": {"threshold", "require_unique"},
    "vision.wait_template_match": {"threshold", "require_unique", "timeout"},
}
_METRICS = ("frames_consumed", "recognition_hits", "node_coverage", "steps", "dry_run_action_count", "minimap_steps")
L2_VARIANT_QUALIFICATION = "REPLAY_L2_OFFLINE_VARIANT_COMPARISON"


def blueprint_file_sha256(path):
    with Path(path).open("rb") as stream:
        return "sha256:" + file_digest(stream, "sha256").hexdigest()


def generate_safe_tuning_variants(blueprint, *, health_summary=None, max_variants=8):
    """Sample local, one-field changes to saved movement and action pacing."""
    if type(max_variants) is not int or not 1 <= max_variants <= 32:
        raise ValueError("REPLAY_VARIANT_LIMIT_INVALID")
    project = load_blueprint_v2(blueprint)
    registry = default_registry()
    metrics = (health_summary or {}).get("metrics", {})
    recovery_nodes = metrics.get("orthogonal_recovery_nodes")
    priority, movement, timing, weights = [], [], [], []
    bindings = {}

    def scaled(current, spec):
        for factor in (0.8, 1.2):
            proposed = current * factor
            proposed = round(proposed) if spec.param_type == "int" else round(proposed, 3)
            if (proposed != current and (spec.min_value is None or proposed >= spec.min_value)
                    and (spec.max_value is None or proposed <= spec.max_value)):
                yield proposed

    def add_node(bucket, node, name, value):
        bucket.append({"id": f"{node.id}.{name}.{value}", "node_params": {node.id: {name: value}}})

    for node in project.nodes:
        if not node.enabled:
            continue
        move = node.spec == _MOVE_SPEC
        timed = node.spec == TASK_MODULE_REFERENCE_SPEC_ID and node.params.get("behavior") == TIMED_DIRECTIONAL_BEHAVIOR
        if not (move or timed):
            continue
        specs = {param.name: param for param in registry.get(node.spec).params}
        if move:
            xy = node.params.get("movement_plane") == "xy"
            tracked = node.params.get("target_mode", "scene_path") == "scene_path" and node.params.get("require_entity_evidence")
            fields = ["pulse_ms", "stop_radius"] + (["axis_deadzone"] if xy else [])
            if tracked:
                fields.append("reacquire_timeout_ms")
            current_attempts = node.params.get("unstick_max_attempts", 0)
            if xy and node.params.get("hold_mode") == "continuous_differential" and not current_attempts:
                hinted = (node.id in recovery_nodes if recovery_nodes is not None
                          else metrics.get("move_branches", {}).get("target_lost", 0) >= 2)
                for value in (1, 2):
                    add_node(priority if hinted else movement, node, "unstick_max_attempts", value)
        else:
            fields = _TIMING_FIELDS if node.params.get("action_mode") == "double_tap_hold" else ("hold_ms",)
        for name in fields:
            spec = specs[name]
            current = node.params.get(name, spec.default)
            if name == "reacquire_timeout_ms" and current == 0:
                add_node(movement, node, name, 200)
            for value in scaled(current, spec):
                if move:
                    try:
                        _validate_authorable_continuous_move_to_params({**node.params, name: value})
                    except ControllerProductError:
                        continue
                add_node(movement if move else timing, node, name, value)

    for pool in project.resources:
        if pool.resource_type != POOL_TYPE:
            continue
        enabled = [item for item in parse_actions(pool.value) if item["enabled"] and item["weight"] > 0]
        if len(enabled) < 2:
            continue
        bindings["action_pool_params"] = pool.id
        for action in enabled:
            action_id = action["action_id"]
            for factor in (0.8, 1.2):
                override = {"weight_overrides": {action_id: action["weight"] * factor}}
                try:
                    apply_weighted_action_pool_strategy_overrides(enabled, override)
                except ValueError:
                    continue
                weights.append({"id": f"{pool.id}.{action_id}.weight.{factor}", "action_pool_params": override})
        break
    candidates = priority + [row for group in zip_longest(movement, timing, weights) for row in group if row is not None]
    return {"bindings": bindings, "variants": candidates[:max_variants]}


def _candidates(config):
    if isinstance(config, (str, Path)):
        config = json.loads(Path(config).read_text(encoding="utf-8"))
    bindings = config.get("bindings", {}) if isinstance(config, dict) else {}
    rows = config.get("variants", config) if isinstance(config, dict) else config
    if isinstance(rows, list):
        if any(not isinstance(row, dict) or "id" not in row for row in rows):
            raise ValueError("REPLAY_VARIANTS_REQUIRE_IDS")
        pairs = [(row["id"], {key: value for key, value in row.items() if key != "id"}) for row in rows]
    elif isinstance(rows, dict):
        # G3 publishes its baseline strategy ID with an empty override.
        pairs = [(name, values) for name, values in rows.items() if values != {}]
    else:
        raise ValueError("REPLAY_VARIANTS_CONFIG_INVALID")
    if (not isinstance(bindings, dict) or set(bindings) - {*_GROUPS, "strategy_rule"}
            or not 1 <= len(pairs) <= 32
            or any(not isinstance(name, str) or not name.strip() or name == "baseline" for name, _ in pairs)
            or len({name for name, _ in pairs}) != len(pairs)):
        raise ValueError("REPLAY_VARIANTS_CONFIG_INVALID: expected 1–32 distinct candidates")
    return bindings, pairs


def _one_binding(items, name, bindings):
    target = bindings.get(name)
    matches = [item for item in items if target is None or item.id == target]
    if len(matches) != 1:
        raise ValueError(f"REPLAY_VARIANT_BINDING_REQUIRED: {name} needs a unique explicit target")
    return matches[0]


def _apply_candidate(project, candidate, bindings, registry):
    if not isinstance(candidate, dict) or set(candidate) - {*_GROUPS, "node_params"}:
        raise ValueError("REPLAY_VARIANT_OVERRIDE_FIELDS_INVALID")
    for value in candidate.values():
        if not isinstance(value, dict):
            raise ValueError("REPLAY_VARIANT_OVERRIDE_OBJECT_REQUIRED")
    rule = None
    if bindings.get("strategy_rule") is not None and set(candidate).intersection(_GROUPS):
        rule_binding = bindings["strategy_rule"]
        if not isinstance(rule_binding, dict) or set(rule_binding) != {"resource_id", "rule_id"}:
            raise ValueError("REPLAY_VARIANT_STRATEGY_RULE_INVALID")
        resource = next((r for r in project.resources if r.id == rule_binding["resource_id"]
                         and r.resource_type == "behavior_profile"), None)
        rules = resource.value.get("candidate_rules", ()) if resource else ()
        rule = next((item for item in rules if item["rule_id"] == rule_binding["rule_id"]), None)
        if rule is None:
            raise ValueError("REPLAY_VARIANT_STRATEGY_RULE_NOT_FOUND")

    changes = {}
    if "controller_params" in candidate:
        raw = candidate["controller_params"]
        if set(raw) - set(_TIMING_FIELDS) - _DIRECTION_FIELDS:
            raise ValueError("REPLAY_VARIANT_CONTROLLER_PARAM_UNSUPPORTED")
        if rule is not None:
            baseline = rule["candidate"].get("payload", {}).get("controller_params", {})
        else:
            timed = _one_binding([n for n in project.nodes if n.spec == TASK_MODULE_REFERENCE_SPEC_ID
                                  and n.params.get("behavior") == TIMED_DIRECTIONAL_BEHAVIOR], "controller_params", bindings)
            baseline = timed.params
        # G3 copies the saved group's direction verbatim even though it only samples timing.
        if set(raw).intersection(_DIRECTION_FIELDS):
            effective, _ = resolve_timed_directional_controller_params({}, raw)
            saved_directions = {key: baseline[key] for key in _DIRECTION_FIELDS if key in baseline}
            saved, _ = resolve_timed_directional_controller_params({}, saved_directions or {"direction": "左上"})
            if effective["directions"] != saved["directions"]:
                raise ValueError("REPLAY_VARIANT_CONTROLLER_DIRECTION_CHANGED")
            raw = {key: value for key, value in raw.items() if key in _TIMING_FIELDS}
        _, changes["controller_params"] = resolve_timed_directional_controller_params(baseline, raw)
    if "movement_params" in candidate:
        changes["movement_params"] = normalize_engagement_overrides(candidate["movement_params"])
    if "action_pool_params" in candidate:
        pool = _one_binding([r for r in project.resources if r.resource_type == POOL_TYPE], "action_pool_params", bindings)
        _, changes["action_pool_params"] = apply_weighted_action_pool_strategy_overrides(
            parse_actions(pool.value), candidate["action_pool_params"])

    patched_moves = set()
    if rule is not None:
        payload = rule["candidate"].setdefault("payload", {})
        for group, override in changes.items():
            merged = dict(payload.get(group, {}), **override)
            if group == "action_pool_params" and "weight_overrides" in override:
                merged["weight_overrides"] = dict(payload.get(group, {}).get("weight_overrides", {}),
                                                  **override["weight_overrides"])
            payload[group] = merged
        # Evaluate exactly this authored rule overlay via its normal candidate flow.
        rule.pop("parameter_search", None)
    else:
        if "controller_params" in changes:
            timed.params.update(changes["controller_params"])
        if "movement_params" in changes:
            move = _one_binding([n for n in project.nodes if n.spec == _MOVE_SPEC], "movement_params", bindings)
            move.params.update(changes["movement_params"])
            patched_moves.add(move.id)
        if "action_pool_params" in changes:
            params = changes["action_pool_params"]
            weights = params.get("weight_overrides", {})
            for action in pool.value["actions"]:
                if action["action_id"] in weights:
                    action["weight"] = weights[action["action_id"]]
                if "enabled_action_ids" in params:
                    action["enabled"] = action["enabled"] and action["action_id"] in params["enabled_action_ids"]

    nodes = project.node_map()
    for node_id, overrides in candidate.get("node_params", {}).items():
        node = nodes.get(node_id)
        if node is None or not registry.has(node.spec) or not isinstance(overrides, dict):
            raise ValueError(f"REPLAY_VARIANT_NODE_INVALID: {node_id}")
        allowed = _NODE_TUNABLE.get(node.spec, ())
        if node.spec == TASK_MODULE_REFERENCE_SPEC_ID and node.params.get("behavior") == TIMED_DIRECTIONAL_BEHAVIOR:
            allowed = _TIMING_FIELDS
            resolve_timed_directional_controller_params(node.params, overrides)
        if set(overrides) - set(allowed):
            raise ValueError(f"REPLAY_VARIANT_PARAM_NOT_TUNABLE: {node_id}")
        node.params.update(overrides)
        if node.spec == _MOVE_SPEC:
            patched_moves.add(node_id)
    return patched_moves


def _relocate(project, source, destination, paths):
    for node in project.nodes:
        node.params = _rewrite_paths_in_value(node.params, paths)
    for resource in project.resources:
        # The RM1 artifact descriptor requires a path confined to the copy's directory.
        descriptor = resource.value.get("artifact_descriptor") if resource.resource_type == "model_resource" else None
        resource.value = _rewrite_paths_in_value(resource.value, paths)
        if descriptor is not None:
            resource.value["artifact_descriptor"] = descriptor
    for ref in project.subblueprints:
        ref.path = Path(os.path.relpath((source.parent / ref.path).resolve(), destination.parent)).as_posix()


def _resource_locations(project, source):
    paths = {row.value: Path(row.resolved_path).resolve().as_posix()
             for row in audit_project_resources(source).references if row.reference_kind == "path" and row.exists}
    artifacts = {}
    if any(resource.resource_type == "model_resource" for resource in project.resources):
        artifacts = {Path(row["artifact"]["relative_path"]): Path(row["artifact"]["path"])
                     for row in inspect_model_binding_readiness(source)["bindings"] if row["status"] == READY}
    return paths, artifacts


def _copy_model_artifacts(directory, artifacts):
    for relative, original in artifacts.items():
        artifact = directory / relative
        artifact.parent.mkdir(parents=True, exist_ok=True)
        if not artifact.is_file():
            with original.open("rb") as source, artifact.open("xb") as destination:
                copyfileobj(source, destination)
        elif artifact.resolve() != original.resolve() and blueprint_file_sha256(artifact) != blueprint_file_sha256(original):
            raise ValueError(f"REPLAY_VARIANT_MODEL_ARTIFACT_CONFLICT: {relative}")


def save_relocated_variant(source, destination):
    """Save a new document using the ordinary L2 resource relocation rules."""
    if destination.exists():
        raise FileExistsError(destination)
    project = load_blueprint_v2(source)
    paths, artifacts = _resource_locations(project, source)
    _relocate(project, source, destination, paths)
    _copy_model_artifacts(destination.parent, artifacts)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as stream:
        json.dump(project.to_dict(), stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def _replay_navigation(replay, compiled):
    moves = {node.id for node in compiled.project.nodes if node.spec == _MOVE_SPEC}
    moves.update(node.id for node in compiled.plan.nodes if node.op == "continuous_move_to_task")
    branches = Counter(port for event, node, port in replay["branch_trace"] if event == "node_exit" and node in moves)
    minimap = Counter(row["outcome"] for row in replay["minimap_trace"])
    return {"move_branches": dict(branches), "target_lost": branches["target_lost"],
            "arrived": branches["arrived"] + branches["success"],
            "minimap_hits": sum(minimap[port] for port in MINIMAP_HITS),
            "minimap_failures": sum(minimap[port] for port in MINIMAP_FAILURES)}


def replay_variant_prescreen_reason(row, baseline):
    if not row["compile_ok"] or row["status"] != "completed":
        return row["status"]
    if not row["repeat_equal"]:
        return "repeat_not_equal"
    if row["id"] == "baseline":
        return ""
    if replay_variant_prescreen_reason(baseline, baseline):
        return "baseline_not_admitted"
    if baseline["ok"] and not row["ok"]:
        return "ok_regressed"
    if row["recognition_hits"] < baseline["recognition_hits"]:
        return "recognition_hits_regressed"
    if row["target_lost"] > baseline["target_lost"]:
        return "target_lost_regressed"
    return ""


def compare_replay_variants(blueprint, frames, variants, *, output, cancellation=None, reuse_prepared=False, **options):
    """Evaluate G3's emitted map or an explicit list of ID-bearing candidates twice.

    The JSON envelope may bind override groups to node or resource IDs via
    `bindings`. For a phase driven by a BehaviorProfile, use
    `bindings.strategy_rule = {"resource_id": ..., "rule_id": ...}`.
    Without a binding, a group requires a unique target of its declared type.
    Reuse the same output after independent RM1 review of its saved copies.
    """
    bindings, candidates = _candidates(variants)
    source = Path(blueprint).resolve()
    output = Path(output).resolve()
    work = output / "variants"
    work.mkdir(parents=True, exist_ok=reuse_prepared)
    project = load_blueprint_v2(source)
    paths, model_artifacts = _resource_locations(project, source)
    registry = default_registry()
    rows = []
    for index, (name, candidate) in enumerate([("baseline", {}), *candidates]):
        if cancellation is not None and cancellation.is_set():
            break
        directory = work / f"{index:02d}"
        directory.mkdir(exist_ok=reuse_prepared)
        path = source if index == 0 else directory / source.name
        row = {"id": name, "blueprint": str(path), "ok": False, "compile_ok": False,
               "status": "compile_failed", "error": "", "error_code": "",
               "first_fault_node": "", **dict.fromkeys(_METRICS, 0), "repeat_equal": False, "repeat_digest": "",
               "blueprint_sha256": "", "move_branches": {}, "target_lost": 0, "arrived": 0,
               "minimap_hits": 0, "minimap_failures": 0}
        rows.append(row)
        try:
            patched_moves = set()
            if index:
                variant = deepcopy(project)
                patched_moves = _apply_candidate(variant, candidate, bindings, registry)
                _relocate(variant, source, path, paths)
                if reuse_prepared and path.is_file():
                    if path.read_text(encoding="utf-8") != json.dumps(variant.to_dict(), ensure_ascii=False, indent=2) + "\n":
                        raise ValueError("REPLAY_VARIANT_PREPARED_BLUEPRINT_CHANGED")
                else:
                    _copy_model_artifacts(directory, model_artifacts)
                    save_blueprint_v2(variant, path)
            row["blueprint_sha256"] = blueprint_file_sha256(path)
            compiled = compile_saved_blueprint_product(path, registry=registry)
            for node_id in patched_moves:
                _validate_authorable_continuous_move_to_params(compiled.plan.node_map()[node_id].params)
        except (ValueError, OSError, ControllerProductError) as exc:
            row["error"] = str(exc)
            diagnostics = getattr(exc, "diagnostics", ())
            locations = (getattr(item, "node_id", "") or getattr(item, "dst_node", "") for item in diagnostics)
            row["first_fault_node"] = next((node for node in locations if node), "")
            continue
        row["compile_ok"] = True
        if cancellation is not None and cancellation.is_set():
            row.update(status="cancelled", error="REPLAY_CANCELLED")
            break
        try:
            replay = verify_blueprint_replay(path, frames, cancellation=cancellation, **options)
        except CanonicalApplicationAdmissionError as exc:
            if exc.code != "APPLICATION_REQUEST_CANCELLED_BEFORE_ADMISSION":
                raise
            row.update(status="cancelled", error="REPLAY_CANCELLED")
            break
        report_file = write_replay_report(replay, directory)
        row.update({key: replay[key] for key in ("ok", "error", "error_code", "first_fault_node", "frames_consumed",
                                                "recognition_hits", "repeat_equal", "repeat_digest")})
        status = "cancelled" if replay["cancelled"] else (
            "rm1_required" if replay["error_code"] == MODEL_RUNTIME_ADMISSION_REQUIRED else "completed"
        )
        if blueprint_file_sha256(path) != row["blueprint_sha256"]:
            status = "blueprint_changed"
        row.update(status=status,
                   steps=len(replay["node_visits"]), node_coverage=len(replay["coverage"]),
                   dry_run_action_count=len(replay["dry_run_actions"]), minimap_steps=len(replay["minimap_trace"]),
                   report_file=report_file.relative_to(output).as_posix(), **_replay_navigation(replay, compiled))
    if rows:
        baseline = rows[0]
        for row in rows:
            reason = replay_variant_prescreen_reason(row, baseline)
            row.update(prescreen_verdict="rejected" if reason else "admitted", prescreen_reason=reason)
            row["delta_from_baseline"] = ({key: row[key] - baseline[key] for key in _METRICS}
                                          if "report_file" in baseline and "report_file" in row else {})
    ranked = sorted((row for row in rows if row["repeat_equal"] and row["status"] == "completed"),
                    key=lambda row: (not row["ok"], -row["recognition_hits"], -row["node_coverage"], row["steps"], row["id"]))
    report = {"qualification": L2_VARIANT_QUALIFICATION, "real_input": False,
              "strategy_memory_mutated": False, "second_runner": False,
              "blueprint": str(source), "recording": str(Path(frames).resolve()),
              "slice": {key: options.get(key, default) for key, default in
                        (("start", 0), ("stop", None), ("stride", 1), ("max_steps", None), ("exhaust", "stop"))},
              "cancelled": bool(cancellation is not None and cancellation.is_set()),
              "ranking_rule": "equal repeats only, then ok, recognition hits descending, node coverage descending, steps ascending, ID",
              "ranking": [row["id"] for row in ranked], "variants": rows,
              "admitted_variants": [{key: row[key] for key in ("id", "blueprint", "blueprint_sha256")}
                                    for row in rows if row["prescreen_verdict"] == "admitted"]}
    write_replay_report(report, output, filename="comparison_report.json")
    return report
