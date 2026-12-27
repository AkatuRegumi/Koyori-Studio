"""Explicit Resident timeline or legacy four-phase audit; no extra producer.

Normal product processes inherit a ten-minute diagnostic lease. The collector
reads pointer position (never stores coordinates) and scheduling gaps. Neither
measurement proves physical mouse latency, a GPU stall or a causal relationship.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import uuid
from collections import deque
from hashlib import sha256
import re

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def distribution(values):
    ordered = sorted(values)
    if not ordered:
        return {"count": 0, "max_ms": None, "p95_ms": None}
    return {"count": len(ordered), "max_ms": ordered[-1],
            "p95_ms": ordered[min(len(ordered) - 1, int(len(ordered) * .95))]}


def pointer_reader():
    if os.name != "nt":
        return lambda: None
    from ctypes import wintypes
    get_position = ctypes.WinDLL("user32", use_last_error=True).GetCursorPos
    get_position.argtypes = [ctypes.POINTER(wintypes.POINT)]
    get_position.restype = wintypes.BOOL

    def read():
        point = wintypes.POINT()
        return (point.x, point.y) if get_position(ctypes.byref(point)) else None
    return read


def collect_schedule(seconds, read_pointer, *, monotonic=time.perf_counter,
                     sleep=time.sleep, wall=time.time):
    started = previous = monotonic()
    gaps, slow = [], []
    previous_pointer = None
    changes = reads = 0
    cpu_start = time.process_time()
    while monotonic() - started < seconds:
        sleep(.02)
        now = monotonic()
        gap = (now - previous) * 1000
        gaps.append(gap)
        previous = now
        point = read_pointer()
        if point is not None:
            reads += 1
            changes += int(previous_pointer is not None and point != previous_pointer)
            previous_pointer = point
        if gap >= 40 and len(slow) < 256:
            slow.append({"at": wall(), "gap_ms": gap})
    return {"schedule_gap": distribution(gaps), "expected_interval_ms": 20,
            "slow_intervals": slow, "pointer_reads": reads, "position_change_count": changes,
            "collector_cpu_ms": (time.process_time() - cpu_start) * 1000,
            "meaning": "read-only scheduling/position samples; physical mouse latency UNKNOWN"}


def write_request(directory, phase, *, timing_only=False):
    nonce = uuid.uuid4().hex
    target = directory / "request.json"
    pending = directory / "request.tmp"
    payload = {"nonce": nonce, "phase": phase}
    if timing_only:
        payload['projection'] = 'timing_only'
    pending.write_text(json.dumps(payload), encoding="utf-8")
    pending.replace(target)
    return nonce


def read_reports(directory, nonce):
    reports = []
    for path in directory.glob("*.json"):
        if (not path.stem.isdigit() or path.stem == str(os.getpid())
                or path.stat().st_size > 4_000_000):
            continue
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
            if report.get("nonce") == nonce:
                reports.append(report["diagnostics"])
        except (OSError, ValueError, KeyError):
            continue
    return reports


def safe_owner_state(controller):
    """Allowlist only. Never serialize the full status, paths or error messages."""
    try:
        snapshot = controller.environment_snapshot()
        result = {name: snapshot.get(name) for name in (
            "active_task", "observation_thread_alive", "observation_count",
            "observation_generation", "configuration_revision", "closed")
            if isinstance(snapshot.get(name), (bool, int))}
        for name in ("configured_mode", "effective_mode"):
            mode = snapshot.get(name)
            result[name] = mode if mode in (
                "DISABLED", "ON_DEMAND", "LOW_FREQUENCY", "ACTIVE_TASK", "PAUSED") else "UNKNOWN"
        # Existing status file is a readback, not a telemetry/producer request.
        status = json.loads(controller.status_path.read_text(encoding="utf-8"))
        activity = status.get("player1_physical_activity", {}).get("backend_diagnostics", {})
        result["player1_hooks"] = {name: activity.get(name) for name in (
            "ready", "keyboard_hook_installed", "mouse_hook_installed", "hook_thread_alive")
            if isinstance(activity.get(name), bool)}
        demo = status.get("human_demonstration_recording", {})
        result["recording_active"] = demo.get("active") if isinstance(demo.get("active"), bool) else "UNKNOWN"
        return result
    except Exception as exc:
        return {"readback": "UNAVAILABLE", "error_type": type(exc).__name__}


def phase_summary(reports, start, end, previous):
    output = []
    for report in reports:
        pid = report["process_id"]
        before = previous.get(pid, {})
        rows = []
        events = [event for event in report.get("recent_events", []) if start <= event["wake"] <= end]
        for row in report["sources"]:
            delta = row["wake_count"] - before.get(row["source"], 0)
            if delta:
                samples = [e for e in events if e["source"] == row["source"]]
                rows.append({"source": row["source"], "calls_since_previous_readback": delta,
                             "thread_id": row["thread_id"], "thread_name": row["thread_name"],
                             "main_thread": row["main_thread"],
                             "wall": distribution([e["elapsed_ms"] for e in samples]),
                             "thread_cpu": distribution([e["thread_cpu_ms"] for e in samples]),
                             "start_interval": distribution([e["start_interval_ms"] for e in samples if "start_interval_ms" in e]),
                             "event_loop_late": distribution([e["late_ms"] for e in samples if "late_ms" in e])})
        previous[pid] = {r["source"]: r["wake_count"] for r in report["sources"]}
        output.append({"pid": pid, "sources": rows, "events": events,
                       "dropped_events": report.get("dropped_events", 0),
                       "enabled": report["enabled"],
                       "coverage": "bounded event ring; call deltas include phase preparation; absent work UNKNOWN"})
    return output


def safe_diagnostics(report):
    """Timing/identity allowlist; never export old arbitrary facts or payloads."""
    prefixes = ('device_health_body.', 'resident.', 'resident_temporal_wake.',
        'resident_foreground_context.', 'resident_environment_context.',
        'persistent_yolo_inference.', 'unified_perception.', 'capture_backend_product.',
        'native_wgc_gpu_surface.', 'input.', 'desktop_shell.')
    fields = ('span_id', 'wake', 'started_monotonic_ms', 'ended_monotonic_ms', 'completed_at',
        'elapsed_ms', 'thread_cpu_ms', 'thread_id', 'native_thread_id', 'process_id',
        'failed', 'main_thread', 'start_interval_ms', 'late_ms', 'wake_count',
        'max_elapsed_ms', 'total_elapsed_ms', 'last_elapsed_ms', 'error_count',
        'last_wake', 'last_started_monotonic_ms', 'total_thread_cpu_ms')

    def row(value):
        result = {key: value[key] for key in fields if type(value.get(key)) in (int, float, bool)}
        name = str(value.get('source', 'unknown'))
        result['source'] = (name if name.startswith(prefixes) and re.fullmatch(r'[A-Za-z0-9_.:]{1,160}', name)
                            else 'other_source:'+sha256(name.encode()).hexdigest()[:12])
        result['thread_name'] = ('MainThread' if value.get('main_thread') is True
                                 else 'thread:'+str(value.get('native_thread_id', 'unknown')))
        return result

    result = {key: report[key] for key in ('enabled', 'process_id', 'sampled_at',
        'dropped_events', 'dropped_slow_events', 'dropped_inflight', 'dropped_records',
        'export_errors', 'diagnostic_export_last_ms', 'diagnostic_export_max_ms',
        'diagnostic_lease_remaining_s') if type(report.get(key)) in (int, float, bool)}
    for key, bound in (('sources', 256), ('recent_events', 2048), ('recent_slow_events', 128), ('in_flight', 128)):
        result[key] = [row(r) for r in report.get(key, [])[-bound:]]
    result['in_flight_stacks'] = [{'thread_id': stack.get('thread_id'), 'locations': [
        {k: item[k] for k in ('file', 'function', 'line') if k in item}
        for item in stack.get('locations', [])[:12]
        if str(item.get('file', '')).endswith('.py') and '/' not in str(item.get('file', ''))
        and '\\' not in str(item.get('file', ''))]}
        for stack in report.get('in_flight_stacks', [])[:4]]
    return result


def resident_process_facts(pid, native_threads=()):
    """Reuse existing OS CPU accounting; no psutil dependency or GPU query."""
    from tools.measure_vf1_authorized_continuous_visual import ProcessCounters
    counter = ProcessCounters(pid)
    try:
        result = dict(pid=pid, **counter.read())
        if not counter.handle:
            return result
        from ctypes import wintypes as w
        clock_values = [w.FILETIME() for _ in range(4)]
        if counter.kernel.GetProcessTimes(counter.handle, *(ctypes.byref(v) for v in clock_values)):
            result['created_filetime'] = (clock_values[0].dwHighDateTime << 32)+clock_values[0].dwLowDateTime
            result['exited'] = bool(clock_values[1].dwHighDateTime or clock_values[1].dwLowDateTime)

        class Memory(ctypes.Structure):
            _fields_ = [('cb', w.DWORD), ('faults', w.DWORD)] + [
                (n, ctypes.c_size_t) for n in ('peak_working', 'working', 'peak_paged',
                'paged', 'peak_nonpaged', 'nonpaged', 'pagefile', 'peak_pagefile', 'private')]

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ('read_operations', 'write_operations',
                'other_operations', 'read_bytes', 'write_bytes', 'other_bytes')]

        extra = counter.kernel.OpenProcess(0x1010, False, int(pid))
        handle = extra or counter.handle
        try:
            memory = Memory();memory.cb = ctypes.sizeof(memory)
            read_memory = ctypes.WinDLL('psapi', use_last_error=True).GetProcessMemoryInfo
            read_memory.argtypes = [w.HANDLE, ctypes.c_void_p, w.DWORD]
            if read_memory(handle, ctypes.byref(memory), memory.cb):
                result.update(working_set_bytes=memory.working, private_bytes=memory.private,
                              page_faults=memory.faults)
            io = IO();read_io = counter.kernel.GetProcessIoCounters
            read_io.argtypes = [w.HANDLE, ctypes.POINTER(IO)]
            if read_io(handle, ctypes.byref(io)):
                result['io'] = {name: getattr(io, name) for name, _ in IO._fields_}
        finally:
            if extra:
                counter.kernel.CloseHandle(extra)
        rows = []
        open_thread = counter.kernel.OpenThread
        open_thread.argtypes = [w.DWORD, w.BOOL, w.DWORD];open_thread.restype = w.HANDLE
        times = counter.kernel.GetThreadTimes
        times.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)]*4
        owner = counter.kernel.GetProcessIdOfThread
        owner.argtypes = [w.HANDLE];owner.restype = w.DWORD
        for tid in sorted(set(native_threads))[:64]:
            handle = open_thread(0x0800, False, tid)
            if not handle:
                continue
            try:
                values = [w.FILETIME() for _ in range(4)]
                if owner(handle) == pid and times(handle, *(ctypes.byref(v) for v in values)):
                    rows.append(dict(native_thread_id=tid,
                        cpu_seconds=sum(((v.dwHighDateTime << 32)+v.dwLowDateTime)/1e7 for v in values[2:])))
            finally:
                counter.kernel.CloseHandle(handle)
        result.update(observed_threads=rows,
            thread_coverage='only native IDs from retained spans; other threads UNKNOWN',
            io_meaning='process IO accounting; physical disk latency UNKNOWN')
        return result
    except Exception as exc:
        return {'pid': pid, 'available': False, 'error_type': type(exc).__name__}
    finally:
        counter.close()


def child_process_facts(pid):
    """Bounded Toolhelp census at <=0.2 Hz; executable paths are not retained."""
    if os.name != 'nt':
        return {'available': False}
    from ctypes import wintypes as w

    class Entry(ctypes.Structure):
        _fields_ = [('dwSize', w.DWORD), ('cntUsage', w.DWORD), ('pid', w.DWORD),
            ('heap', ctypes.c_size_t), ('module', w.DWORD), ('threads', w.DWORD),
            ('parent', w.DWORD), ('priority', w.LONG), ('flags', w.DWORD), ('exe', w.WCHAR*260)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateToolhelp32Snapshot
    create.argtypes = [w.DWORD, w.DWORD];create.restype = w.HANDLE
    first, step = kernel.Process32FirstW, kernel.Process32NextW
    for call in (first, step):
        call.argtypes = [w.HANDLE, ctypes.POINTER(Entry)];call.restype = w.BOOL
    close = kernel.CloseHandle;close.argtypes = [w.HANDLE]
    handle = create(2, 0)
    if handle in (0, None, ctypes.c_void_p(-1).value):
        return {'available': False}
    rows = []
    try:
        entry = Entry();entry.dwSize = ctypes.sizeof(entry)
        more = first(handle, ctypes.byref(entry));scanned = 0
        while more and scanned < 4096:
            scanned += 1
            if entry.parent == pid and len(rows) < 16:
                name = entry.exe.lower()
                kind = 'nvidia_smi' if name == 'nvidia-smi.exe' else ('python' if name.startswith('python') else 'other')
                rows.append(dict(pid=int(entry.pid), kind=kind, thread_count=int(entry.threads),
                                 accounting=resident_process_facts(int(entry.pid))))
            more = step(handle, ctypes.byref(entry))
        return dict(available=True, sampled_at=time.time(), children=rows,
            enumeration_complete=not bool(more),
            coverage='point sample; missing short children is not proof of absence')
    finally:
        close(handle)


def safe_health_state(controller):
    """Existing Body projection read only, never a provider sample request."""
    try:
        body = controller._request_result('body_proprioception')
        health = body.get('capabilities', {}).get('device_health', {}).get('facts', {})
        result = {k: health.get(k) for k in ('state', 'fresh', 'health_generation', 'sampled_at_ms', 'age_ms')}
        result['components'] = []
        for item in health.get('components', [])[:32]:
            metrics = [{k: m.get(k) for k in ('metric_id', 'value', 'unit', 'support', 'health_state')}
                for m in item.get('metrics', [])[:32]
                if m.get('metric_id') in ('temperature_core_c', 'temperature_memory_c', 'temperature_package_c',
                    'vram_used_pct', 'utilization_gpu_pct', 'utilization_pct', 'used_pct',
                    'working_set_bytes', 'private_bytes') and type(m.get('value')) in (int, float, bool, type(None))]
            result['components'].append(dict(kind=item.get('component_kind'), metrics=metrics))
        result['coherent'] = body.get('coherent')
        return result
    except Exception as exc:
        return {'available': False, 'error_type': type(exc).__name__}


def collect_resident(seconds, pid, directory, *, read_pointer, keys, metrics=resident_process_facts,
                     children=child_process_facts, health_read=None,
                     monotonic=time.monotonic, sleep=time.sleep, wall=time.time):
    """One foreground collector loop, no product thread/scheduler/input hook."""
    started = previous = monotonic();next_metrics = next_export = next_children = started
    gaps = deque(maxlen=30000);slow_gaps = deque(maxlen=256);samples = deque(maxlen=600)
    marks = deque(maxlen=64);inflight = deque(maxlen=128);latest = {};slow = {};threads = set()
    events = {};dropped_history = 0;last_work_ms = 0.0
    pending = '';seen_reports = set();stopped = 'duration';pointer_changes = 0;last_pointer = None
    missed = 0;acknowledged = True;creation = None;error_type = ''
    next_health = started+10
    try:
        while monotonic()-started < seconds:
            sleep(.02);now = monotonic();gap = (now-previous)*1000;previous = now;gaps.append(gap)
            if gap >= 40:
                slow_gaps.append(dict(at=wall(), monotonic=now, gap_ms=gap,
                                      previous_collector_work_ms=last_work_ms))
            loop_started = monotonic()
            point = read_pointer()
            if point is not None:
                pointer_changes += int(last_pointer is not None and point != last_pointer);last_pointer = point
            key = keys()
            if key in ('q', 'Q'):
                stopped = 'user_stop';break
            if key in ('\r', '\n'):
                marks.append(dict(at=wall(), monotonic=now, kind='user_reported_after_stutter',
                    timing='after recovery/console focus; not exact stall onset'))
                print('已记录卡顿恢复后的人工标记。', flush=True)
            if now >= next_export:
                missed += int(not acknowledged)
                pending = write_request(directory, 'RUN', timing_only=True);next_export = now+5;acknowledged = False
            if pending and now >= next_metrics:
                read_started = monotonic()
                for raw in read_reports(directory, pending)[:8]:
                    if raw.get('process_id') != pid:
                        continue
                    tag = (pid, raw.get('sampled_at'))
                    if tag in seen_reports:
                        continue
                    seen_reports.add(tag);acknowledged = True;report = safe_diagnostics(raw);latest[pid] = report
                    for event in report['recent_events']:
                        events[(pid, event.get('source'), event.get('span_id'), event.get('wake'))] = event
                    while len(events) > 8192:
                        del events[next(iter(events))];dropped_history += 1
                    for event in report['recent_slow_events']:
                        slow[(event.get('process_id'), event.get('source'), event.get('span_id'), event.get('wake'))] = event
                    while len(slow) > 256:
                        del slow[next(iter(slow))]
                    active = [v for v in report['in_flight'] if v.get('elapsed_ms', 0) >= 200]
                    if active:
                        inflight.append(dict(at=report.get('sampled_at'), work=active,
                                             stacks=report['in_flight_stacks']))
                    threads.update(r['native_thread_id'] for r in report['sources'] if r.get('native_thread_id'))
                    threads = set(sorted(threads)[:64])
                report_read_ms = (monotonic()-read_started)*1000
            if now >= next_metrics:
                begin = monotonic();sample = dict(at=wall(), monotonic=now, process=metrics(pid, threads))
                sample['diagnostic_report_read_ms'] = report_read_ms if pending else 0
                if now >= next_children:
                    sample['child_census'] = children(pid);next_children = now+5
                if health_read is not None and now >= next_health:
                    health_started = monotonic()
                    sample['owner_health'] = health_read()
                    sample['health_projection_read_ms'] = (monotonic()-health_started)*1000
                    next_health = monotonic()+10
                sample['collector_read_ms'] = (monotonic()-begin)*1000
                samples.append(sample);next_metrics = monotonic()+1
                current = sample['process'].get('created_filetime')
                if creation is None:
                    creation = current
                if sample['process'].get('exited') or (current and creation and current != creation):
                    stopped = 'resident_exited_or_pid_reused';break
            last_work_ms = (monotonic()-loop_started)*1000
    except KeyboardInterrupt:
        stopped = 'keyboard_interrupt'
    except Exception as exc:
        stopped = 'collector_error';error_type = type(exc).__name__
    finally:
        write_request(directory, 'STOP', timing_only=True)
    return dict(elapsed_seconds=monotonic()-started, stopped=stopped,
        schedule_gap=distribution(list(gaps)), slow_schedule_gaps=list(slow_gaps),
        user_marks=list(marks), pointer_change_count=pointer_changes, os_samples=list(samples),
        product=list(latest.values()), slow_work=list(slow.values()), in_flight_history=list(inflight),
        event_history=list(events.values()), dropped_event_history=dropped_history,
        missing_export_windows=missed+int(not acknowledged),
        error_type=error_type,
        bounds=dict(duration_s=seconds, os_sample_hz=1, child_census_hz=.2,
            request_period_s=5, health_projection_hz=.1,
            max_os_samples=600, max_slow_events=256, max_inflight_snapshots=128, max_history_events=8192),
        clock_notes='Unix wall time and monotonic are separate; duration uses monotonic',
        physical_pointer_latency='UNKNOWN', root_cause='UNKNOWN',
        interpretation='schedule gaps may include collector overhead; correlation is not causation')


def resident_audit(seconds):
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    controller = KoyoriDesktopShellController(project_root=ROOT)
    print('Resident 周期卡顿单次取证：不重复 A/B/C/D，不修改观察/健康配置，不启动任务。')
    print('请先通过正常入口停止 Resident；保留普通桌面程序。')
    try:
        input('按 Enter 检查并通过正式入口启动启用诊断的 Resident；Ctrl+C 取消：')
    except KeyboardInterrupt:
        print('已取消，未启动 Resident 或采集。')
        return 130
    state = controller.status()
    if state.connected or state.process_state not in ('STOPPED', 'OFFLINE'):
        print('Resident 尚未确认停止；不重启、不创建第二实例。正常停止后再运行本入口。')
        return 2
    directory = Path(tempfile.mkdtemp(prefix='koyori-responsiveness-'))
    saved_env = {k: os.environ.get(k) for k in ('KOYORI_BACKGROUND_DIAGNOSTICS', 'KOYORI_BACKGROUND_DIAGNOSTICS_DIR')}
    report = dict(schema='resident_stutter_audit_v1', root_cause='UNKNOWN',
        inherited_evidence='user reports desktop stutter disappears after Resident stop',
        real_input_requested=False, extra_gpu_query=False, etw_collected=False)
    os.environ.update(KOYORI_BACKGROUND_DIAGNOSTICS='1', KOYORI_BACKGROUND_DIAGNOSTICS_DIR=str(directory))
    exit_code = 0
    try:
        state = controller.ensure_resident_running(timeout_s=60)
        diagnostic = controller.background_work_diagnostics()
        if (diagnostic.get('enabled') is not True or diagnostic.get('diagnostic_implementation') != 'bounded_spans_v2'
                or diagnostic.get('diagnostic_session_id') != directory.name
                or diagnostic.get('process_id') != state.process_id):
            raise RuntimeError('DIAGNOSTIC_PROCESS_OR_LEASE_NOT_CONFIRMED')
        report.update(resident_pid=state.process_id, owner_before=safe_owner_state(controller),
                      health_before=safe_health_state(controller), diagnostics_before=safe_diagnostics(diagnostic))
        print(f'开始最多 {seconds} 秒被动记录。正常操作桌面；看到约三次卡顿即可结束。')
        print('恢复后可回本窗口按 Enter 标记；Q 或 Ctrl+C 停止。无需操作游戏、打开 Gameplay 或重做 A/B。')
        import msvcrt
        keys = lambda: msvcrt.getwch() if msvcrt.kbhit() else ''
        report['measurement'] = collect_resident(seconds, state.process_id, directory,
            read_pointer=pointer_reader(), keys=keys, health_read=lambda: safe_health_state(controller))
        if report['measurement'].get('stopped') == 'collector_error':
            exit_code = 2
        report.update(owner_after=safe_owner_state(controller), health_after=safe_health_state(controller))
    except KeyboardInterrupt:
        report['stopped'] = 'keyboard_interrupt'
    except Exception as exc:
        report['error_type'] = type(exc).__name__
        report['error_code'] = (str(exc) if str(exc) == 'DIAGNOSTIC_PROCESS_OR_LEASE_NOT_CONFIRMED' else 'DIAGNOSTIC_FAILED')
        exit_code = 2
    finally:
        try:
            write_request(directory, 'STOP', timing_only=True)
            stop_deadline = time.monotonic()+2
            while True:
                final = controller.background_work_diagnostics()
                report['diagnostics_after'] = safe_diagnostics(final)
                report['stop_acknowledged'] = (final.get('enabled') is False
                    and final.get('diagnostic_session_id') == directory.name)
                if report['stop_acknowledged'] or time.monotonic() >= stop_deadline:
                    break
                time.sleep(.2)
        except Exception:
            report['stop_acknowledged'] = False
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        report['cleanup'] = 'collector exits; no diagnostic thread/child sampler; Resident remains user-owned'
        report['coverage_limits'] = dict(
            input_requests='only instrumented source wakes; missing instrumentation UNKNOWN',
            nvidia_process_time='original _run_fixed span covers creation/run/exit combined; individual phases UNKNOWN',
            gpu_driver_latency='UNKNOWN without ETW; no second GPU probe',
            disk_latency='UNKNOWN; process IO counters are not physical disk queue latency')
        report['missing_stop_ack'] = 'if unacknowledged, process-local diagnostic lease expires <=10 minutes'
        report['next_evidence_if_python_normal'] = 'Windows WPR/ETW: CPU/DPC/ISR, GPU driver, disk IO and thread waits; not collected automatically'
        destination = directory/'resident-stutter-report.json'
        destination.write_text(json.dumps(report, ensure_ascii=True, indent=2), encoding='utf-8')
        print('单份脱敏报告：'+str(destination))
        print('根因 UNKNOWN；报告不证明系统指针延迟或某个 Provider 的因果责任。')
    return exit_code


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=25, choices=range(10, 61), metavar="10..60")
    parser.add_argument('--resident', action='store_true', help='one Resident timeline; no repeated A/B/C/D')
    parser.add_argument('--duration', type=int, default=180, choices=range(60, 601), metavar='60..600')
    args = parser.parse_args(argv)
    if args.resident:
        return resident_audit(args.duration)
    # Import before changing child env: this collector is not a product profiler.
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    controller = KoyoriDesktopShellController(project_root=ROOT)
    print("限时只读取证：不运行蓝图、不抓屏、不请求模型，不修改观察源或健康保护。")
    print("请先正常退出所有 Koyori 窗口和 Resident；不要结束正在执行的任务。")
    print("进入 Gameplay 可能按现有配置启动 Live Canvas；本工具只记录，不关闭其他 Owner 的观察。")
    input("确认已正常退出后按 Enter；Ctrl+C 可随时停止诊断：")
    status = controller.status()
    if status.connected or getattr(status, "process_state", "") in (
            "RUNNING", "UNREACHABLE", "STARTING", "STOPPING"):
        print("Resident 仍在运行或生命周期未确认结束。本工具不重启或创建第二实例，请正常退出后再试。")
        return 2
    directory = Path(tempfile.mkdtemp(prefix="koyori-responsiveness-"))
    original = {key: os.environ.get(key) for key in (
        "KOYORI_BACKGROUND_DIAGNOSTICS", "KOYORI_BACKGROUND_DIAGNOSTICS_DIR")}
    os.environ["KOYORI_BACKGROUND_DIAGNOSTICS"] = "1"
    os.environ["KOYORI_BACKGROUND_DIAGNOSTICS_DIR"] = str(directory)
    results, previous = [], {}
    read_pointer = pointer_reader()
    try:
        for phase, description in (
            ("A", "Koyori 未运行（用户确认）；保持正常移动鼠标"),
            ("B", "仅 Resident 驻留；不要启动观察或动作"),
            ("C", "Qt 主窗口打开后切到其他程序；可从主界面打开蓝图编辑器观察 Minimap"),
            ("D", "由主界面打开 Gameplay 后切到其他程序；不要开始动作或额外观察"),
        ):
            print(f"\n阶段 {phase}：{description}")
            if phase == "B":
                input("按 Enter 通过现有产品启动入口启动 Resident：")
                if not controller.ensure_resident_running().connected:
                    print("Resident 启动未确认；停止，不打印私人错误内容。")
                    return 2
            if phase == "C":
                input("按 Enter 打开正式 Koyori 主界面（附着现有 Resident）：")
                controller._launch_module("automation_studio.koyori_desktop_shell", ["--no-autostart-resident"])
            input(f"准备好阶段 {phase} 并切到其他程序后，回此处按 Enter 开始 {args.seconds} 秒采样：")
            before = safe_owner_state(controller) if phase != "A" else {"state": "user_attested_offline"}
            start = time.time()
            schedule = collect_schedule(args.seconds, read_pointer)
            end = time.time()
            # Readbacks happen outside the measured interval; no periodic IPC polling.
            after = safe_owner_state(controller) if phase != "A" else before
            idle_verified = (phase == "B" and before.get("active_task") is False
                             and after.get("active_task") is False
                             and before.get("observation_thread_alive") is False
                             and after.get("observation_thread_alive") is False
                             and before.get("observation_count") == after.get("observation_count"))
            nonce = write_request(directory, phase)
            time.sleep(3)  # bounded snapshot request, not a product wake/control request
            reports = read_reports(directory, nonce)
            result = {"phase": phase, "started_at": start, "ended_at": end, "collector": schedule,
                      "owner_before": before, "owner_after": after,
                      "resident_idle_endpoints_verified": idle_verified if phase == "B" else None,
                      "product": phase_summary(reports, start, end, previous),
                      "missing_product_reports": not bool(reports) and phase != "A",
                      "user_observed_stutter": input("本阶段桌面/其他程序指针是否卡顿？输入 y/n/unknown：").strip().lower()}
            # Never store arbitrary console text.
            if result["user_observed_stutter"] not in ("y", "n"):
                result["user_observed_stutter"] = "unknown"
            results.append(result)
            if phase == "B" and not idle_verified:
                print("注意：未证明 Resident 无观察/动作，阶段 B 不能作为纯闲置对照；不会自动改配置。")
            (directory / "summary.json").write_text(json.dumps({
                "schema": "background_responsiveness_audit_v1", "phases": results,
                "root_cause": "PENDING", "physical_pointer_latency": "UNKNOWN",
                "no_input_or_capture_authority": True}, ensure_ascii=True, indent=2), encoding="utf-8")
            print("已保存限量耗时证据；缺少报告或环形记录淘汰不能当作零工作。")
    except KeyboardInterrupt:
        print("\n诊断已停止；不停止 Resident、观察 Owner 或运行任务。")
    finally:
        write_request(directory, "STOP")
        for key, value in original.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        print(f"报告目录：{directory}")
        print("诊断会在下一次既有回调读到 STOP 后停止，最迟启动后 10 分钟到期。产品仍正常运行。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
