"""Deterministic repair suggestions from a single canonical Run."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from automation_studio.activity_ledger import file_sha256
from automation_studio.blueprint_live_patch import preview_blueprint_patch
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.learned_behavior_library import resolve_learned_behavior_library_root
from automation_studio.l2_replay_variant_comparison import compare_replay_variants
from automation_studio.nodes import default_registry
from automation_studio.run_storage_settings import resolve_runs_root
from automation_studio.runtime_plan.diagnostics import bounded_failure_summary_text
from automation_studio.runtime_plan.recognition_flight_recorder import (
    public_recognition_health, template_candidates_ambiguous,
)

_TEMPLATE_OPS = {"template_match", "wait_template_match", "multi_template_match", "wait_multi_template_match",
                 "watcher_template_match", "watcher_multi_template_match"}
_EDITABLE_TEMPLATE_SPECS = {"vision.template_match", "vision.wait_template_match"}
LIVE_RECHECK_REQUIRED = "证据不足以离线像素级重验，需实机复核"


def _template_advice(sample):
    score, threshold = sample["score"], sample["threshold"]
    reason = sample.get("reason")
    if reason == "TEMPLATE_UNIFORM_OR_LOW_VARIANCE":
        return "recapture_texture", "重采带清晰纹理的裁片。当前模板方差过低。", None
    if reason == "TEMPLATE_MATCH_AMBIGUOUS" or template_candidates_ambiguous(sample):
        return "restrict_search", "存在相似候选。缩小搜索区域、启用唯一匹配，或重采带周边特征的裁片。", True
    close_to_threshold = abs(score - threshold) <= .08
    first_score = sample.get("wait_first_score")
    if (sample.get("probe_outcome") == "timeout" and sample.get("probe_attempts", 0) >= 2
            and first_score is not None and score - first_score >= .04 and close_to_threshold):
        return "extend_wait", "等待超时前分数上升并接近阈值，可复核是否需要延长等待。", None
    if (sample.get("baseline_avg", 0) >= .90 and close_to_threshold and score >= .70
            and sample.get("ambiguous_candidate_count") in (0, 1)):
        candidate = round(max(.70, min(threshold - .01, score - .01)), 3)
        if candidate < threshold and candidate <= score and candidate > sample.get("second_best_score", -1):
            return "adjust_threshold", "历史命中稳定，偶发分数靠近阈值。可复核小幅下调阈值。", candidate
    return "inspect_template", "核对搜索区域与模板外观，必要时重采模板。", None


def analyze_recognition_repair(run):
    """Project bounded facts and suggest edits without opening or writing files."""
    run_id = bounded_failure_summary_text(run["run_id"])
    health = run.get("recognition_health") or {}
    samples = public_recognition_health(health)["anomalies"]
    ranked = {}
    priorities = {"recapture_texture": 0, "restrict_search": 1, "extend_wait": 2,
                  "adjust_threshold": 3, "inspect_template": 4}
    for index, sample in enumerate(samples):
        if sample["node_op"] not in _TEMPLATE_OPS:
            continue
        kind, message, value = _template_advice(sample)
        evidence = {**sample, "run_id": run_id, "sample_ref": f"recognition_health.anomalies[{index}]",
                    "thumbnail_available": bool(health["anomalies"][index].get("snapshot"))}
        rank = priorities[kind], sample["score"], index
        node_id = sample["node_id"]
        if node_id not in ranked or rank < ranked[node_id][0]:
            ranked[node_id] = rank, {"kind": kind, "message": message, "value": value, "evidence": evidence}
    suggestions = [row for _, row in sorted(ranked.values(), key=lambda pair: pair[0])]
    failure = run.get("failure_provenance") or {}
    prefix = "" if failure.get("node_op") == "ocr_read" else "cause_"
    detail_key = f"{prefix}node_detail"
    if failure.get(f"{prefix}node_op") == "ocr_read" and (detail := bounded_failure_summary_text(failure.get(detail_key))):
        suggestions.insert(0, {
            "kind": "inspect_ocr", "message": "复核实际/期望文本、识别区域和等待条件，保留原效果断言的含义。",
            "value": None, "evidence": {"run_id": run_id, "node_id": bounded_failure_summary_text(failure.get(f"{prefix}node_id")),
                                       "node_op": "ocr_read", "detail": detail,
                                       "sample_ref": f"failure_provenance.{detail_key}"},
        })
    return {"run_id": run_id, "suggestions": suggestions, "pixel_review": LIVE_RECHECK_REQUIRED,
            "offline_review": {"status": "not_run"}}


def read_recognition_repair_source(run):
    """Use only the exact saved source from the run. Published revisions stay immutable."""
    if run.get("evidence_dir"):
        from automation_studio.run_reports import read_canonical_run_summary
        run = read_canonical_run_summary(Path(run["evidence_dir"]))
    path = Path(run["source_blueprint_path"]).resolve()
    if (not path.name.casefold().endswith(".blueprint_v2.json") or not path.is_file()
            or path.is_relative_to(resolve_learned_behavior_library_root())):
        raise ValueError("REPAIR_EDITABLE_SOURCE_REQUIRED")
    expected = run["source_blueprint_sha256"]
    if file_sha256(path) != expected:
        raise ValueError("REPAIR_SOURCE_SHA_MISMATCH")
    project = load_blueprint_v2(path)
    if file_sha256(path) != expected:
        raise ValueError("REPAIR_SOURCE_SHA_MISMATCH")
    return path, project


def recognition_repair_operations(project, suggestion):
    """Map a single suggestion to one declared node parameter on the exact source."""
    evidence = suggestion["evidence"]
    node = project.node_map().get(evidence["node_id"])
    if node is None or node.spec not in _EDITABLE_TEMPLATE_SPECS or node.spec != "vision." + evidence["node_op"]:
        return []
    kind = suggestion["kind"]
    defaults = {param.name: param.default for param in default_registry().get(node.spec).params}
    params = {**defaults, **node.params}
    if kind == "restrict_search" and params["require_unique"] is False:
        changes = {"require_unique": True}
    elif kind == "adjust_threshold" and params["threshold"] == evidence["threshold"]:
        changes = {"threshold": suggestion["value"]}
    elif kind == "extend_wait" and node.spec == "vision.wait_template_match" and 0 < params["timeout"] < 10:
        timeout = params["timeout"]
        changes = {"timeout": round(min(10, max(timeout + .25, timeout * 1.5)), 3)}
    else:
        return []
    return [{"op": "update_node_params", "node_id": node.id, "params": changes}]


def queue_recognition_repair(run, suggestion, store, *, frames=None):
    path, project = read_recognition_repair_source(run)
    operations = recognition_repair_operations(project, suggestion)
    if not operations:
        raise ValueError("REPAIR_MANUAL_EDIT_REQUIRED")
    preview = preview_blueprint_patch(project, operations, source_path=path)
    if not preview["ok"]:
        issues = ", ".join(issue["code"] for issue in preview["issues"][:5])
        raise ValueError(f"REPAIR_PATCH_COMPILE_FAILED: {issues}")
    review = {"status": "not_run"}
    if frames:
        frames = Path(frames).resolve()
        if "flight_recorder" in (part.casefold() for part in frames.parts):
            raise ValueError("REPAIR_L2_THUMBNAIL_NOT_RECORDING")
        runs = resolve_runs_root()
        runs.mkdir(parents=True, exist_ok=True)
        operation, = operations
        with TemporaryDirectory(prefix="repair_l2_", dir=runs) as output:
            comparison = compare_replay_variants(
                path, frames, [{"id": "repair", "node_params": {operation["node_id"]: operation["params"]}}],
                output=output, max_steps=2000, run_timeout_ms=30_000,
            )
        review = {"status": "checked", "qualification": comparison["qualification"], "real_input": False,
                  "variants": [
                      {**{key: row[key] for key in ("id", "ok", "status", "compile_ok", "repeat_equal", "recognition_hits")},
                       "first_fault_node": bounded_failure_summary_text(row["first_fault_node"]),
                       "error_code": bounded_failure_summary_text(row["error_code"])}
                      for row in comparison["variants"]
                  ]}
    if file_sha256(path) != run["source_blueprint_sha256"]:
        raise ValueError("REPAIR_SOURCE_SHA_MISMATCH")
    return store.create_proposal(
        path, operations, preview, title="识别证据修订", reason=suggestion["message"], source="recognition_repair",
        repair_evidence={"kind": suggestion["kind"], "evidence": suggestion["evidence"],
                         "pixel_review": LIVE_RECHECK_REQUIRED, "offline_review": review},
    )
