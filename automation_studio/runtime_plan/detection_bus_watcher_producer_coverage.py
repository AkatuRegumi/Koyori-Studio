from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

DETECTION_BUS_WATCHER_PRODUCER_COVERAGE_SCHEMA = (
    "detection_bus_watcher_vision_producer_coverage_matrix_report_v0_1"
)
DETECTION_BUS_WATCHER_PRODUCER_COVERAGE_CONTRACT = (
    "detection_bus_watcher_vision_producer_coverage_matrix_v0_1"
)
DETECTION_BUS_WATCHER_PRODUCER_COVERAGE_JSON = (
    "detection_bus_watcher_producer_coverage.json"
)
DETECTION_BUS_WATCHER_PRODUCER_COVERAGE_TXT = (
    "detection_bus_watcher_producer_coverage.txt"
)

_EXPECTED: dict[str, dict[str, Any]] = {
    "template": {
        "source": "watcher.template_match",
        "source_op": "watcher_template_match",
        "source_node": "watch_template",
        "legacy_result_type": "watcher_template_match",
    },
    "multi_template": {
        "source": "watcher.multi_template_match",
        "source_op": "watcher_multi_template_match",
        "source_node": "watch_multi_template",
        "legacy_result_type": "watcher_multi_template_match",
    },
    "color": {
        "source": "watcher.color_match",
        "source_op": "watcher_color_match",
        "source_node": "watch_color",
        "legacy_result_type": "watcher_color_match",
    },
    "multi_color": {
        "source": "watcher.multi_color_match",
        "source_op": "watcher_multi_color_match",
        "source_node": "watch_multi_color",
        "legacy_result_type": "watcher_multi_color_match",
    },
}


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _type_identity(kind: str, payload: dict[str, Any]) -> bool:
    if kind == "template":
        return (
            bool(payload.get("matched", False))
            and isinstance(payload.get("point"), Mapping)
            and isinstance(payload.get("box"), Mapping)
            and str(payload.get("matched_template", "")) == ""
            and int(payload.get("candidate_count", 0) or 0) == 0
            and payload.get("candidates", []) == []
            and "color" not in payload
        )
    if kind == "multi_template":
        return (
            bool(payload.get("matched", False))
            and bool(payload.get("matched_template"))
            and isinstance(payload.get("candidates"), list)
            and int(payload.get("candidate_count", 0) or 0) == len(payload.get("candidates", []))
            and bool(payload.get("selection_mode"))
        )
    if kind == "color":
        return (
            bool(payload.get("matched", False))
            and bool(payload.get("color"))
            and bool(payload.get("observed_color"))
            and int(payload.get("point_count", 0) or 0) == 1
            and int(payload.get("matched_count", 0) or 0) == 1
            and int(payload.get("failed_count", 0) or 0) == 0
            and "match_mode" not in payload
        )
    if kind == "multi_color":
        return (
            bool(payload.get("matched", False))
            and bool(payload.get("match_mode"))
            and bool(payload.get("anchor_name"))
            and isinstance(payload.get("anchor_point"), Mapping)
            and isinstance(payload.get("points"), list)
            and int(payload.get("point_count", 0) or 0) == len(payload.get("points", []))
            and int(payload.get("point_count", 0) or 0) > 1
        )
    return False


def _case(kind: str, report: dict[str, Any]) -> dict[str, Any]:
    expected = _EXPECTED[kind]
    event = _dict(report.get("detection_bus_event"))
    event_payload = _dict(event.get("payload"))
    legacy = _dict(report.get("legacy_event"))
    snapshot = _dict(report.get("detection_bus_snapshot"))
    parity = _dict(report.get("dual_write_parity"))
    input_result = _dict(report.get("legacy_input_result"))

    checks = {
        "report_ok": bool(report.get("ok", False)),
        "legacy_event_count_one": int(report.get("legacy_event_count", 0) or 0) == 1,
        "detection_bus_event_count_one": int(report.get("detection_bus_event_count", 0) or 0) == 1,
        "parity_matched": bool(parity.get("matched", False)),
        "parity_complete": (
            int(parity.get("total", 0) or 0) > 0
            and int(parity.get("passed", 0) or 0) == int(parity.get("total", 0) or 0)
        ),
        "source_exact": str(event.get("source", "")) == expected["source"],
        "source_op_exact": str(event.get("source_op", "")) == expected["source_op"],
        "source_node_exact": str(event.get("source_node", "")) == expected["source_node"],
        "source_type_watcher": str(event.get("source_type", "")) == "watcher",
        "legacy_result_type_exact": str(legacy.get("result_type", "")) == expected["legacy_result_type"],
        "legacy_event_linked": str(event_payload.get("legacy_event_id", "")) == str(legacy.get("event_id", "")) != "",
        "snapshot_event_count_one": int(snapshot.get("event_count", 0) or 0) == 1,
        "snapshot_unclaimed": int(snapshot.get("claimed_event_count", 0) or 0) == 0,
        "snapshot_unacked": int(snapshot.get("acked_event_count", 0) or 0) == 0,
        "legacy_authoritative": bool(report.get("legacy_event_authoritative", False)),
        "legacy_monitor_consumed": bool(report.get("legacy_monitor_event_found", False)),
        "legacy_action_target_exists": bool(_dict(report.get("legacy_action_target"))),
        "legacy_input_dry_run": str(input_result.get("backend", "")) == "dry_run",
        "feature_flag_default_off": report.get("feature_flag_default") is False,
        "explicit_detection_bus_required": bool(report.get("publish_requires_explicit_detection_bus", False)),
        "monitor_does_not_consume_detection_bus": not bool(report.get("monitor_consumes_detection_bus", True)),
        "action_target_does_not_consume_detection_bus": not bool(report.get("action_target_consumes_detection_bus", True)),
        "runtime_plan_schema_unchanged": not bool(report.get("runtime_plan_schema_changed", True)),
        "real_input_disabled": not bool(report.get("real_input", True)),
        "producer_identity_preserved": _type_identity(kind, event_payload),
    }
    return {
        "schema_version": "detection_bus_watcher_producer_coverage_case_v0_1",
        "producer": kind,
        "expected": dict(expected),
        "ok": all(checks.values()),
        "passed": sum(1 for value in checks.values() if value),
        "total": len(checks),
        "checks": checks,
        "failed_checks": [name for name, value in checks.items() if not value],
        "source": str(event.get("source", "")),
        "source_op": str(event.get("source_op", "")),
        "source_node": str(event.get("source_node", "")),
        "legacy_result_type": str(legacy.get("result_type", "")),
        "event_id": str(event.get("event_id", "")),
        "legacy_event_id": str(legacy.get("event_id", "")),
        "parity_passed": int(parity.get("passed", 0) or 0),
        "parity_total": int(parity.get("total", 0) or 0),
        "claimed_event_count": int(snapshot.get("claimed_event_count", 0) or 0),
        "acked_event_count": int(snapshot.get("acked_event_count", 0) or 0),
    }


def build_detection_bus_watcher_producer_coverage(
    reports: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    normalized = {name: _dict(reports.get(name)) for name in _EXPECTED}
    cases = [_case(name, normalized[name]) for name in _EXPECTED]

    sources = [str(case.get("source", "")) for case in cases]
    source_ops = [str(case.get("source_op", "")) for case in cases]
    source_nodes = [str(case.get("source_node", "")) for case in cases]
    legacy_result_types = [str(case.get("legacy_result_type", "")) for case in cases]
    event_ids = [str(case.get("event_id", "")) for case in cases]
    legacy_event_ids = [str(case.get("legacy_event_id", "")) for case in cases]

    aggregate_checks = {
        "all_four_producers_present": set(normalized) == set(_EXPECTED),
        "all_cases_passed": all(bool(case.get("ok", False)) for case in cases),
        "sources_unique": len(set(sources)) == len(_EXPECTED) and all(sources),
        "source_ops_unique": len(set(source_ops)) == len(_EXPECTED) and all(source_ops),
        "source_nodes_unique": len(set(source_nodes)) == len(_EXPECTED) and all(source_nodes),
        "legacy_result_types_unique": len(set(legacy_result_types)) == len(_EXPECTED) and all(legacy_result_types),
        "event_ids_unique": len(set(event_ids)) == len(_EXPECTED) and all(event_ids),
        "legacy_event_ids_unique": len(set(legacy_event_ids)) == len(_EXPECTED) and all(legacy_event_ids),
    }
    case_passed = sum(1 for case in cases if bool(case.get("ok", False)))
    case_check_count = sum(int(case.get("total", 0) or 0) for case in cases)
    case_passed_checks = sum(int(case.get("passed", 0) or 0) for case in cases)
    aggregate_passed = sum(1 for value in aggregate_checks.values() if value)
    errors: list[str] = []
    for case in cases:
        if not bool(case.get("ok", False)):
            errors.append(
                f"{case.get('producer')} producer coverage failed: {case.get('failed_checks', [])}"
            )
    failed_aggregate = [name for name, value in aggregate_checks.items() if not value]
    if failed_aggregate:
        errors.append(f"aggregate producer isolation failed: {failed_aggregate}")

    return {
        "schema_version": DETECTION_BUS_WATCHER_PRODUCER_COVERAGE_SCHEMA,
        "contract": DETECTION_BUS_WATCHER_PRODUCER_COVERAGE_CONTRACT,
        "ok": not errors,
        "producer_count": len(cases),
        "passed_producer_count": case_passed,
        "case_check_count": case_check_count,
        "passed_case_check_count": case_passed_checks,
        "aggregate_check_count": len(aggregate_checks),
        "passed_aggregate_check_count": aggregate_passed,
        "total_check_count": case_check_count + len(aggregate_checks),
        "passed_total_check_count": case_passed_checks + aggregate_passed,
        "cases": cases,
        "aggregate_checks": aggregate_checks,
        "failed_aggregate_checks": failed_aggregate,
        "legacy_event_authoritative": True,
        "feature_flag_default": False,
        "publish_requires_explicit_detection_bus": True,
        "detection_bus_claimed": 0,
        "detection_bus_acked": 0,
        "monitor_consumes_detection_bus": False,
        "action_target_consumes_detection_bus": False,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "errors": errors,
        "boundary": [
            "The matrix audits the four existing watcher vision DetectionBus producers without adding a new producer or consumer route.",
            "Legacy EventBus and watcher_result remain authoritative for Monitor, ActionTarget and dry-run input.",
            "All producer paths remain default-off and require an explicitly supplied DetectionBus instance.",
            "DetectionBus events remain unclaimed and unacked; query, projection and controlled routing are outside V4.32.2.",
            "No RuntimePlan schema change and no real input dispatch.",
        ],
    }


def check_detection_bus_watcher_producer_coverage(payload: Mapping[str, Any]) -> list[str]:
    data = _dict(payload)
    errors = [str(item) for item in data.get("errors", [])]
    if data.get("schema_version") != DETECTION_BUS_WATCHER_PRODUCER_COVERAGE_SCHEMA:
        errors.append("schema_version mismatch")
    if data.get("contract") != DETECTION_BUS_WATCHER_PRODUCER_COVERAGE_CONTRACT:
        errors.append("contract mismatch")
    if int(data.get("producer_count", 0) or 0) != 4:
        errors.append("producer_count must be 4")
    if int(data.get("passed_producer_count", 0) or 0) != 4:
        errors.append("all four producer cases must pass")
    if int(data.get("passed_total_check_count", 0) or 0) != int(data.get("total_check_count", 0) or 0):
        errors.append("all producer coverage checks must pass")
    if data.get("feature_flag_default") is not False:
        errors.append("producer DetectionBus publish must remain default-off")
    if not bool(data.get("publish_requires_explicit_detection_bus", False)):
        errors.append("producer publish must require explicit DetectionBus injection")
    if int(data.get("detection_bus_claimed", -1) or 0) != 0:
        errors.append("producer coverage must keep DetectionBus events unclaimed")
    if int(data.get("detection_bus_acked", -1) or 0) != 0:
        errors.append("producer coverage must keep DetectionBus events unacked")
    if not bool(data.get("legacy_event_authoritative", False)):
        errors.append("legacy event path must remain authoritative")
    if bool(data.get("monitor_consumes_detection_bus", True)):
        errors.append("Monitor must not consume DetectionBus in V4.32.2")
    if bool(data.get("action_target_consumes_detection_bus", True)):
        errors.append("ActionTarget must not consume DetectionBus in V4.32.2")
    if bool(data.get("runtime_plan_schema_changed", True)):
        errors.append("RuntimePlan schema must not change")
    if bool(data.get("real_input", True)):
        errors.append("real input must remain disabled")
    return list(dict.fromkeys(errors))


def render_detection_bus_watcher_producer_coverage(payload: Mapping[str, Any]) -> str:
    data = _dict(payload)
    lines = [
        "DetectionBus Watcher Vision Producer Coverage Matrix",
        "====================================================",
        f"Schema: {data.get('schema_version')}",
        f"Contract: {data.get('contract')}",
        f"OK: {data.get('ok')}",
        f"Producers: {data.get('passed_producer_count')}/{data.get('producer_count')}",
        f"Case checks: {data.get('passed_case_check_count')}/{data.get('case_check_count')}",
        f"Aggregate checks: {data.get('passed_aggregate_check_count')}/{data.get('aggregate_check_count')}",
        f"Total checks: {data.get('passed_total_check_count')}/{data.get('total_check_count')}",
        f"Feature flag default: {data.get('feature_flag_default')}",
        f"Explicit DetectionBus required: {data.get('publish_requires_explicit_detection_bus')}",
        f"DetectionBus claimed: {data.get('detection_bus_claimed')}",
        f"DetectionBus acked: {data.get('detection_bus_acked')}",
        f"Legacy authoritative: {data.get('legacy_event_authoritative')}",
        f"Real input: {data.get('real_input')}",
        "",
        "Producer cases:",
    ]
    for case in data.get("cases", []):
        item = _dict(case)
        lines.append(
            "  - "
            f"{item.get('producer')}: ok={item.get('ok')} checks={item.get('passed')}/{item.get('total')} "
            f"source={item.get('source')} op={item.get('source_op')} "
            f"parity={item.get('parity_passed')}/{item.get('parity_total')} "
            f"claimed={item.get('claimed_event_count')} acked={item.get('acked_event_count')}"
        )
        if item.get("failed_checks"):
            lines.append(f"    failed={item.get('failed_checks')}")
    lines.extend(["", "Aggregate isolation:"])
    for name, value in _dict(data.get("aggregate_checks")).items():
        lines.append(f"  - {name}: {value}")
    if data.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in data.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_watcher_producer_coverage(
    payload: Mapping[str, Any], *, output_dir: str | Path = "runs/latest"
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_WATCHER_PRODUCER_COVERAGE_JSON
    txt_path = out / DETECTION_BUS_WATCHER_PRODUCER_COVERAGE_TXT
    json_path.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_detection_bus_watcher_producer_coverage(payload), encoding="utf-8")
    return json_path, txt_path
