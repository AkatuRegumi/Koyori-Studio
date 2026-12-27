"""Session-local facts for one scheduled launch of a Saved Blueprint."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from hashlib import sha256
from pathlib import Path
import sys
from automation_studio.learned_capability_dependency_closure import (
    LearnedCapabilityDependencyClosureError, verify_materialized_dependency_closure,
)


ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


@dataclass(frozen=True)
class WorkbenchScheduledRun:
    blueprint_path: Path
    blueprint_sha256: str
    scheduled_at_epoch_s: float
    approved_real_input: bool
    prevent_system_sleep: bool
    max_overdue_s: int = 600
    dependency_closure: dict | None = None


def next_local_run_time(now_epoch_s: float, at: time) -> float:
    now = datetime.fromtimestamp(now_epoch_s)
    target = datetime.combine(now.date(), at)
    return (target if target > now else target + timedelta(days=1)).timestamp()


def delayed_run_time(now_epoch_s: float, minutes: int) -> float:
    if type(minutes) is not int or not 1 <= minutes <= 1440:
        raise ValueError("定时延迟须为 1 到 1440 分钟")
    return now_epoch_s + minutes * 60


def scheduled_time_text(target_epoch_s: float, now_epoch_s: float) -> str:
    target = datetime.fromtimestamp(target_epoch_s)
    days = (target.date() - datetime.fromtimestamp(now_epoch_s).date()).days
    prefix = {0: "今天 ", 1: "明天 "}.get(days, "")
    return prefix + target.strftime("%Y-%m-%d %H:%M:%S")


def saved_blueprint_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def scheduled_document_rejection(
    plan: WorkbenchScheduledRun, *, current_path: Path | None, dirty: bool,
) -> str:
    if current_path is None or current_path.resolve() != plan.blueprint_path:
        return "当前蓝图已切换"
    if dirty:
        return "当前蓝图有未保存的修改"
    try:
        digest = saved_blueprint_sha256(plan.blueprint_path)
    except OSError:
        return "无法读取计划中的已保存蓝图"
    if digest != plan.blueprint_sha256:
        return "磁盘蓝图已变更，请重新设定计划"
    if plan.dependency_closure:
        try:
            verify_materialized_dependency_closure(plan.blueprint_path, plan.dependency_closure)
        except (LearnedCapabilityDependencyClosureError, OSError) as exc:
            return f"蓝图依赖已变更或不可读，请重新设定计划 · {str(exc).split('path=')[-1]}"
    return ""


def scheduled_run_rejection(
    plan: WorkbenchScheduledRun, *, now_epoch_s: float, current_path: Path | None, dirty: bool,
    run_active: bool, quarantined: bool,
) -> str:
    if now_epoch_s - plan.scheduled_at_epoch_s > plan.max_overdue_s:
        return "已错过计划时刻，计划已过期"
    if quarantined:
        return "运行处于安全隔离，请先检查安全恢复状态"
    if run_active:
        return "已有运行任务正在进行"
    return scheduled_document_rejection(plan, current_path=current_path, dirty=dirty)


def set_scheduled_run_sleep_prevention(enabled: bool) -> None:
    """Set or clear the Studio GUI thread's Windows idle-sleep request."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    set_execution_state = ctypes.WinDLL("kernel32").SetThreadExecutionState
    set_execution_state.argtypes = (wintypes.DWORD,)
    set_execution_state.restype = wintypes.DWORD
    flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if enabled else 0)
    if not set_execution_state(flags):
        raise OSError("SetThreadExecutionState failed")
