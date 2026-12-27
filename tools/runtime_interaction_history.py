"""Explicit bounded history collector, using normal product startup and readbacks.

Does not open a Blueprint, execute it, install hooks, capture, inject input,
change focus, or send RunControl commands. Start the approved run yourself.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.background_responsiveness_audit import read_reports, write_request


class HistoryArchive:
    def __init__(self, directory, *, byte_limit=16_000_000):
        self.directory = directory
        self.byte_limit = byte_limit
        self.bytes_written = 0
        self.last = {}
        self.counts = Counter()
        self.runs = set()
        self.gaps = []
        self.full = False
        self.enabled = {}
        self.contention_drops = {}

    def ingest(self, reports):
        path = self.directory / "history.jsonl"
        with path.open("ab") as stream:
            for report in reports:
                pid = report["process_id"]
                self.enabled[pid] = bool(report["enabled"])
                self.contention_drops[pid] = int(report.get("fact_contention_drops", 0))
                facts = [f for f in report.get("recent_facts", []) if f["sequence"] > self.last.get(pid, 0)]
                if facts and facts[0]["sequence"] != self.last.get(pid, 0) + 1:
                    self.gaps.append({"pid": pid, "after": self.last.get(pid, 0), "next": facts[0]["sequence"]})
                    self.gaps = self.gaps[-64:]
                for fact in facts:
                    encoded = (json.dumps(dict(pid=pid, **fact), ensure_ascii=True) + "\n").encode()
                    if self.bytes_written + len(encoded) > self.byte_limit:
                        self.full = True
                        break
                    stream.write(encoded)
                    self.bytes_written += len(encoded)
                    self.last[pid] = fact["sequence"]
                    self.counts[fact["category"]] += 1
                    if fact.get("run_id"):
                        self.runs.add(fact["run_id"])

    def summary(self):
        return {"schema": "runtime_interaction_history_v1", "root_cause": "PENDING",
            "run_ids": sorted(self.runs), "categories": dict(self.counts),
            "history_bytes": self.bytes_written, "byte_limit": self.byte_limit,
            "history_limit_reached": self.full, "sequence_gaps": self.gaps,
            "process_enabled": self.enabled, "physical_callback_contention_drops": self.contention_drops,
            "runner_seen": bool(self.counts.get("runner_event")),
            "physical_ingress_seen": bool(self.counts.get("physical_input_observed")),
            "missing_or_dropped_evidence": "UNKNOWN, never proof of no ESC or no physical event",
            "windows_acceptance": "only native sent_count; backend ok is not application effect",
            "no_execution_authority": True}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=300, choices=range(30, 541), metavar="30..540")
    args = parser.parse_args(argv)
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    controller = KoyoriDesktopShellController(project_root=ROOT)
    print("外部交互历史诊断：不运行蓝图、不发送输入、不安装钩子，不改变观察或输入权限。")
    print("请先正常结束运行并退出所有 Koyori 窗口及 Resident；不要强制结束进程。")
    input("确认已退出后按 Enter，通过现有产品入口启动本次诊断会话：")
    status = controller.status()
    if status.connected or getattr(status, "process_state", "") in ("RUNNING", "UNREACHABLE", "STARTING", "STOPPING"):
        print("已有 Resident 或生命周期未确认结束；不会启动第二实例。请正常退出后再试。")
        return 2
    directory = Path(tempfile.mkdtemp(prefix="koyori-interaction-history-"))
    archive = HistoryArchive(directory)
    keys = ("KOYORI_BACKGROUND_DIAGNOSTICS", "KOYORI_BACKGROUND_DIAGNOSTICS_DIR", "KOYORI_INTERACTION_DIAGNOSTICS")
    original = {key: os.environ.get(key) for key in keys}
    os.environ.update(KOYORI_BACKGROUND_DIAGNOSTICS="1", KOYORI_BACKGROUND_DIAGNOSTICS_DIR=str(directory),
                      KOYORI_INTERACTION_DIAGNOSTICS="1")
    try:
        if not controller.ensure_resident_running().connected:
            print("未确认 Resident 启动成功；停止，不打印私人诊断内容。")
            return 2
        controller._launch_module("automation_studio.koyori_desktop_shell", ["--no-autostart-resident"])
        print("从这次打开的主界面进入蓝图编辑器，按原有流程自行授权并启动运行。")
        print("出现异常时先不要点击 Koyori 或本工具。历史自动保留；保持数秒，再按你原有方式观察恢复。")
        print("不要求额外按 ESC、随机键或重复干预。工具不会制造任何唤醒输入。")
        print("结束后正常 Stop；再回本工具按 Ctrl+C。诊断最迟每个产品进程启动十分钟后停止。")
        print(f"有界报告目录：{directory}")
        deadline = time.monotonic() + args.seconds
        while time.monotonic() < deadline and not archive.full:
            nonce = write_request(directory, "RUN")
            time.sleep(2)
            archive.ingest(read_reports(directory, nonce))
            (directory / "summary.json").write_text(json.dumps(archive.summary(), ensure_ascii=True, indent=2), encoding="utf-8")
            time.sleep(3)
    except KeyboardInterrupt:
        print("\n停止取证；不会停止或唤醒已有运行。")
    except Exception as exc:
        print("诊断启动或读取失败：" + type(exc).__name__ + "；不输出私人错误内容。")
        return 2
    finally:
        try:
            write_request(directory, "STOP")
            (directory / "summary.json").write_text(json.dumps(archive.summary(), ensure_ascii=True, indent=2), encoding="utf-8")
        except OSError:
            print("诊断文件不可写；产品内诊断仍有十分钟到期限制。")
        for key, value in original.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        print(f"已保留恢复前后历史：{directory}")
        print("报告不证明恢复机制；缺失、丢弃、未启用进程均保持 UNKNOWN。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
