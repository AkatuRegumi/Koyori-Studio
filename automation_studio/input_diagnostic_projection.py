from __future__ import annotations

from copy import deepcopy
from itertools import islice
from pathlib import PureWindowsPath
from typing import Any

from automation_studio.action_effect_verification import terminal_receipt_truth
from automation_studio.output_dispatch_lifecycle import output_dispatch_lifecycle_snapshot

INPUT_DIAGNOSTIC_PROJECTION_SCHEMA = "input_diagnostic_projection_v0_1"
INPUT_DIAGNOSTIC_PROJECTION_CONTRACT = (
    "canonical_service_diagnostics_to_readonly_input_summary_projection_v0_1"
)


def project_input_diagnostics(payload: Any) -> dict[str, Any]:
    """Project authoritative canonical service diagnostics into read-only UI facts.

    This function has no input authority. It never authorizes or dispatches input;
    it only reads already-materialized product diagnostics after a canonical run.
    """

    root = payload if isinstance(payload, dict) else {}
    service_diagnostics = (
        root.get("service_diagnostics")
        if isinstance(root.get("service_diagnostics"), dict)
        else {}
    )
    generic_input = (
        service_diagnostics.get("generic_input_product")
        if isinstance(service_diagnostics.get("generic_input_product"), dict)
        else {}
    )
    supervised_input = (
        service_diagnostics.get("supervised_desktop_io")
        if isinstance(service_diagnostics.get("supervised_desktop_io"), dict)
        else {}
    )
    input_projection = generic_input or supervised_input
    generic_external = (
        generic_input.get("external_bounded_input")
        if isinstance(generic_input.get("external_bounded_input"), dict)
        else {}
    )
    policy_projection = (
        generic_external.get("policy")
        if generic_input and isinstance(generic_external.get("policy"), dict)
        else (
            supervised_input.get("policy")
            if isinstance(supervised_input.get("policy"), dict)
            else {}
        )
    )
    transport_projection = (
        generic_input.get("output_transport")
        if generic_input and isinstance(generic_input.get("output_transport"), dict)
        else (
            supervised_input.get("output_transport")
            if isinstance(supervised_input.get("output_transport"), dict)
            else {}
        )
    )
    authorization_projection = (
        generic_external.get("authorization")
        if generic_input and isinstance(generic_external.get("authorization"), dict)
        else (
            supervised_input.get("authorization")
            if isinstance(supervised_input.get("authorization"), dict)
            else {}
        )
    )
    backend = str(
        root.get("input_backend_default", "")
        or transport_projection.get("backend_id", "")
        or policy_projection.get("backend", "")
        or input_projection.get("backend", "")
        or "-"
    )
    real_enabled = (
        bool(root.get("real_input_enabled"))
        if "real_input_enabled" in root
        else bool(input_projection.get("real_input", False))
    )
    real_confirmed = (
        bool(root.get("real_input_confirmed"))
        if "real_input_confirmed" in root
        else bool(
            input_projection.get("real_input", False)
            and authorization_projection.get("operator_confirmed", False)
        )
    )
    return {
        "schema": INPUT_DIAGNOSTIC_PROJECTION_SCHEMA,
        "contract": INPUT_DIAGNOSTIC_PROJECTION_CONTRACT,
        "backend": backend,
        "real_input_enabled": real_enabled,
        "real_input_confirmed": real_confirmed,
        "generic_input": deepcopy(generic_input),
        "supervised_input": deepcopy(supervised_input),
        "behavior_authority": False,
        "input_authority": False,
    }


def canonical_input_summary(payload: dict[str, Any]) -> list[str]:
    """Display a bounded sample of formal input facts from this Run only."""
    receipt = payload.get("receipt") or {}
    result = payload.get("result") or payload
    diagnostics = payload.get("service_diagnostics") or {}
    supervised = diagnostics.get("supervised_desktop_io") or {}
    atomic = diagnostics.get("atomic_input_product") or {}
    bounded = (diagnostics.get("generic_input_product") or {}).get("external_bounded_input") or {}
    run_id = receipt.get("run_id") or payload.get("run_id")
    state = receipt.get("run_state") or result.get("run_state")
    lines = [f"Run ID：{run_id or '未知'}", f"运行状态：{state or '未知'}"]
    elapsed = result.get("run_elapsed_ms")
    if elapsed is not None:
        lines.append(f"运行耗时：{elapsed} ms")

    for owner in (supervised, bounded, atomic):
        lease = owner.get("product_window_target_lease") or {}
        window = owner.get("resolved_window") or {}
        if not (lease or window):
            continue
        title = window.get("title") or lease.get("current_title") or "（无标题或未记录）"
        executable = lease.get("process_executable") or window.get("process_executable")
        pid = window.get("process_id") or lease.get("runtime_pid")
        identity = PureWindowsPath(executable).name if executable else (f"PID {pid}" if pid else "进程未记录")
        source = "Product Window Target" if lease else "Blueprint WindowBinding"
        line = f"运行时绑定窗口：{title} · {identity}（{source}）"
        if line not in lines:
            lines.append(line)
    authorizations = [owner.get("authorization") or {} for owner in (supervised, bounded, atomic)]
    if any(item.get("operator_confirmed") is True for item in authorizations):
        lines.append("真实输入授权：已确认")
    elif receipt.get("execution_settings", {}).get("real_input") is False:
        lines.append("真实输入授权：未请求（干运行）")
    else:
        lines.append("真实输入授权：未记录确认")

    cleanup = receipt.get("terminal_cleanup_receipt") or {}
    released = cleanup.get("terminal_input_release_confirmed") if cleanup.get("run_id") == run_id else None
    lines.append("终态输入释放：" + {True: "已确认", False: "未确认", None: "未知"}.get(released, "未知"))
    lines.append("实际效果：" + terminal_receipt_truth(receipt)["effect_state"])

    for task in islice((result.get("controller_task_results") or {}).values(), 8):
        controller = task.get("controller_result") or {}
        if controller.get("hold_ms") is not None:
            lines.append(f"配置保持时长：{controller['hold_ms']} ms")

    retained = supervised.get("receipts") or []
    direct_inputs = result.get("input_results") or {}
    if retained:
        rows = (item.get("input_result") or {} for item in islice(reversed(retained), 24))
        inputs = list(reversed(list(rows)))
        total = supervised.get("receipt_lifetime_count", len(retained))
    elif direct_inputs:
        inputs = list(islice(direct_inputs.values(), 24))
        total = len(direct_inputs)
    else:
        inputs = [entry for entry in (atomic.get("last_input_result"),
            (bounded.get("last_receipt") or {}).get("input_result")) if entry]
        total = len(inputs)
    if inputs:
        lines.append("\n输入回执（最多展示 24 项）" if total > 24 else "\n输入回执")
    key_downs: dict[tuple, float] = {}
    for entry in inputs:
        action = str(entry.get("action") or "动作未记录")
        key = str(entry.get("key") or "").upper()
        meta = entry.get("metadata") or {}
        lifecycle = output_dispatch_lifecycle_snapshot(meta)
        issue_at = lifecycle.get("issued_at_monotonic")
        ok = entry.get("ok")
        status = {True: "成功", False: "失败", None: "未知"}.get(ok, "未知")
        dispatch = "模拟" if entry.get("dry_run") is True else (
            "已派发" if issue_at is not None else "未派发" if (
                lifecycle.get("phase") == "CANCELLED_BEFORE_ISSUE" or meta.get("input_not_issued") is True
            ) else "派发未知"
        )
        detail = ""
        pair = (entry.get("hwnd"), key)
        if action == "key_down" and key and ok is True and issue_at is not None:
            key_downs[pair] = issue_at
        elif action == "key_up" and key:
            start = key_downs.pop(pair, None)
            if ok is True and start is not None and issue_at is not None and issue_at >= start:
                detail = f" · Down→Up 派发间隔 {(issue_at - start) * 1000:.1f} ms"
        elif action == "key_press":
            release = meta.get("key_press_release") or {}
            if release:
                facts = {True: "确认", False: "未确认", None: "未知"}
                detail = f" · Down {facts.get(release.get('down_accepted'), '未知')} / Up {facts.get(release.get('up_confirmed'), '未知')}"
        lines.append(f"  {key + ' · ' if key else ''}{action} · {status} · {dispatch}{detail}")
    return lines


__all__ = [
    "INPUT_DIAGNOSTIC_PROJECTION_SCHEMA",
    "INPUT_DIAGNOSTIC_PROJECTION_CONTRACT",
    "project_input_diagnostics",
    "canonical_input_summary",
]
