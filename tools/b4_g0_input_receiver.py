"""Passive Windows timing fixture. Never runs a Blueprint or sends input.

Open the supplied Saved Blueprints in the ordinary Workbench. This window only
records messages delivered to itself. Receipt/authorization truth stays in Koyori.
"""
from __future__ import annotations

import ctypes
import json
import platform
import sys
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QPushButton, QVBoxLayout, QWidget

ROOT = Path(__file__).resolve().parents[1]
CASES = ("tap_10hz", "tap_20hz", "tap_20hz_key_press", "hold", "move_action", "mouse", "keyboard_mouse", "stop_cancel", "terminal_failure")
MESSAGES = {0x100: "key_down", 0x101: "key_up", 0x104: "syskey_down", 0x105: "syskey_up",
            0x201: "mouse_left_down", 0x202: "mouse_left_up", 0x204: "mouse_right_down", 0x205: "mouse_right_up",
            0x207: "mouse_middle_down", 0x208: "mouse_middle_up", 0x7: "focus_gained", 0x8: "focus_lost"}
KEY_NAMES = {0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x10: "Shift", 0x11: "Ctrl",
             0x12: "Alt", 0x1B: "Esc", 0x20: "Space", 0x25: "Left", 0x26: "Up",
             0x27: "Right", 0x28: "Down", 0x2E: "Delete"}


def _key_name(code):
    if 0x30 <= code <= 0x39 or 0x41 <= code <= 0x5A:
        return chr(code)
    if 0x70 <= code <= 0x87:
        return f"F{code - 0x6F}"
    return KEY_NAMES.get(code, f"VK 0x{code:02X}")


def summarize_keyboard(events):
    counts, active, completed = {}, {}, []
    for event in events:
        kind = event["kind"]
        if kind not in {"key_down", "key_up", "syskey_down", "syskey_up"}:
            continue
        code, stamp = event["wparam"], event["received_ns"]
        key = counts.setdefault(code, {"key": _key_name(code), "down": 0, "up": 0,
            "auto_repeat": 0, "matched": 0, "unmatched_down": 0, "unmatched_up": 0, "last_hold_ms": None})
        if kind.endswith("_down"):
            key["down"] += 1
            if event["auto_repeat"]:
                key["auto_repeat"] += 1
                active.setdefault(code, None)
            elif code in active:
                key["unmatched_down"] += 1
                active[code] = None  # A second initial Down makes this hold's start ambiguous.
            else:
                active[code] = stamp
        else:
            key["up"] += 1
            if code not in active:
                key["unmatched_up"] += 1
                continue
            start = active.pop(code)
            if start is None:
                key["unmatched_down"] += 1
                key["unmatched_up"] += 1
                continue
            key["matched"] += 1
            key["last_hold_ms"] = (stamp - start) / 1e6
            completed.append((start, stamp, code))
    for code in active:
        counts[code]["unmatched_down"] += 1

    # Only completed, unambiguous Down/Up pairs can contribute an overlap.
    longest = None
    overlapping = []
    for start, end, code in sorted(completed):
        overlapping = [(stop, previous_key) for stop, previous_key in overlapping if stop > start]
        for stop, previous_key in overlapping:
            duration = (min(end, stop) - start) / 1e6
            if duration > 0 and (longest is None or duration > longest["duration_ms"]):
                longest = {"keys": [_key_name(previous_key), _key_name(code)], "duration_ms": duration}
        overlapping.append((end, code))
    keys = list(counts.values())
    return {
        "down_count": sum(key["down"] for key in keys), "up_count": sum(key["up"] for key in keys),
        "keys": keys, "pending_keys": [_key_name(code) for code in active],
        "unmatched_down": sum(key["unmatched_down"] for key in keys),
        "unmatched_up": sum(key["unmatched_up"] for key in keys),
        "longest_overlap": longest,
    }


def summarize(events, target_hz=None):
    """Native-message delivery intervals, not proof of application/game effects."""
    downs = [e for e in events if e["kind"] == "key_down" and e["wparam"] == ord("Q") and not e["auto_repeat"]]
    ups = [e for e in events if e["kind"] == "key_up" and e["wparam"] == ord("Q")]
    intervals = [(b["received_ns"] - a["received_ns"]) / 1e6 for a, b in zip(downs, downs[1:])]
    result = {"q_down_count": len(downs), "q_up_count": len(ups), "interval_count": len(intervals),
              "target_hz": target_hz, "performance_tolerance": "UNSPECIFIED", "effect": "UNKNOWN",
              "clock_scope": "receiver process nativeEvent delivery / perf_counter_ns",
              "keyboard": summarize_keyboard(events)}
    def distribution(values):
        ordered = sorted(values)
        def p(f):
            i = (len(ordered) - 1) * f
            lo = int(i)
            return ordered[lo] + (ordered[min(lo + 1, len(ordered) - 1)] - ordered[lo]) * (i - lo)
        return {"min": min(values), "max": max(values), "p50": p(.5), "p95": p(.95), "p99": p(.99)}
    active = None
    holds, unmatched_down, unmatched_up, repeated, focus_losses = [], 0, 0, 0, 0
    for event in events:
        if event["kind"] == "focus_lost" and active is not None:
            focus_losses += 1
        if event["wparam"] != ord("Q"):
            continue
        if event["kind"] == "key_down":
            if event["auto_repeat"]:
                repeated += 1
                continue
            if active is not None:
                unmatched_down += 1
            active = event["received_ns"]
        elif event["kind"] == "key_up":
            if active is None:
                unmatched_up += 1
            else:
                holds.append((event["received_ns"]-active)/1e6)
                active = None
    unmatched_down += int(active is not None)
    result.update(matched_hold_count=len(holds), q_auto_repeat_down_count=repeated,
                  unmatched_down_count=unmatched_down, unmatched_up_count=unmatched_up,
                  hold_focus_loss_count=focus_losses,
                  hold_measurement_scope="receiver native message order; not hardware hold or game acceptance")
    if holds:
        result["hold_intervals_ms"] = distribution(holds)
    if intervals:
        result.update(actual_received_hz=1000 / (sum(intervals) / len(intervals)),
                      intervals_ms=distribution(intervals))
        if target_hz:
            jitter = [v - 1000 / target_hz for v in intervals]
            result.update(signed_jitter_ms=jitter, early=sum(v < 0 for v in jitter), late=sum(v > 0 for v in jitter),
                          expected_taps=100, count_difference=len(downs) - 100)
    if target_hz:
        result.update(expected_taps=100, count_difference=len(downs) - 100,
                      sample_count_complete=len(downs) == len(ups) == 100,
                      count_scope="receiver only; compare Canonical dispatch count and cycle budget; not proof of Windows loss")
    return result


class Receiver(QWidget):
    def __init__(self):
        super().__init__()
        self.events = []
        self.setWindowTitle("Koyori B4-G0 Input Receiver")
        self.resize(720, 480)
        self.setFocusPolicy(Qt.StrongFocus)
        layout = QVBoxLayout(self)
        label = QLabel("仅接收本窗口键鼠，不启动执行、不授予输入权限。\n"
                       "在普通 Workbench 打开所选蓝图；每次独立授权后只运行一次。\n"
                       "键鼠目标点 (160,160) 位于本窗口空白区域；不要遮挡/最小化。\n"
                       "运行前点“新样本”，运行结束后点“保存接收记录”。")
        label.setFixedHeight(85)
        layout.addWidget(label)
        layout.addStretch(1)
        self.cases = QComboBox()
        self.cases.addItems(CASES)
        layout.addWidget(self.cases)
        self.path = QLabel()
        self.path.setWordWrap(True)
        layout.addWidget(self.path)
        self.cases.currentTextChanged.connect(self.show_path)
        clear = QPushButton("新样本（只清本窗口尚未保存的记录）")
        clear.clicked.connect(self.start_sample)
        layout.addWidget(clear)
        save = QPushButton("保存接收记录（不触发运行）")
        save.clicked.connect(self.save_sample)
        layout.addWidget(save)
        self.status = QLabel("等待用户操作；Windows REAL 尚未验收")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.show_path()

    def show_path(self, *_):
        self.path.setText(str(ROOT / "examples/b4_g0_control_baseline" / (self.cases.currentText() + ".blueprint_v2.json")))

    def start_sample(self):
        self.events = []
        self.status.setText("新样本开始；请通过 Workbench 原运行热键运行，勿移动鼠标触发人工接管。")
        self.setFocus()

    def nativeEvent(self, event_type, message):
        msg = wintypes.MSG.from_address(int(message))
        if msg.message in MESSAGES:
            self.events.append({"kind": MESSAGES[msg.message], "message": int(msg.message),
                                "received_ns": time.perf_counter_ns(), "wparam": int(msg.wParam),
                                "lparam": int(msg.lParam), "auto_repeat": bool(int(msg.lParam) & (1 << 30)),
                                "windows_message_time_ms": int(msg.time)})
        return super().nativeEvent(event_type, message)

    def save_sample(self):
        case = self.cases.currentText()
        hz = 10 if case == "tap_10hz" else 20 if case in ("tap_20hz", "tap_20hz_key_press") else None
        report = {"tier": "WINDOWS_RECEIVER_MESSAGES / requires matching Canonical Run receipt",
                  "case": case, "platform": platform.platform(), "python": platform.python_version(),
                  "hwnd": int(self.winId()), "summary": summarize(self.events, hz), "events": self.events}
        directory = ROOT / "runs/b4-g0-windows" / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8])
        directory.mkdir(parents=True)
        file = directory / "receiver.json"
        file.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        summary = report["summary"]
        keyboard = summary["keyboard"]
        lines = ["已保存：" + str(file),
                 f"键盘总计 Down/Up：{keyboard['down_count']}/{keyboard['up_count']}"]
        for key in keyboard["keys"][:12]:
            hold = f" · 最近配对保持 {key['last_hold_ms']:.1f} ms" if key["last_hold_ms"] is not None else ""
            repeat = f" · 自动重复 {key['auto_repeat']}" if key["auto_repeat"] else ""
            lines.append(f"{key['key']}：{key['down']}/{key['up']}{repeat}{hold}")
        if len(keyboard["keys"]) > 12:
            lines.append(f"其余 {len(keyboard['keys']) - 12} 种键见接收记录。")
        if keyboard["unmatched_down"] or keyboard["unmatched_up"]:
            lines.append(f"未配对 Down/Up：{keyboard['unmatched_down']}/{keyboard['unmatched_up']}，无法确认全部释放")
        elif keyboard["down_count"]:
            lines.append("有记录的按键均已配对")
        if keyboard["pending_keys"]:
            lines.append("仍未收到 Up：" + "、".join(keyboard["pending_keys"]))
        overlap = keyboard["longest_overlap"]
        if overlap:
            lines.append(f"{' + '.join(overlap['keys'])} · 最长重叠 {overlap['duration_ms']:.1f} ms")
        if summary["q_down_count"] or summary["q_up_count"] or hz:
            lines.extend([
                f"Q 专项 Down/Up：{summary['q_down_count']}/{summary['q_up_count']}；配对：{summary['matched_hold_count']}；自动重复：{summary['q_auto_repeat_down_count']}",
                f"Q 未配对 Down/Up：{summary['unmatched_down_count']}/{summary['unmatched_up_count']}；保持中失焦：{summary['hold_focus_loss_count']}",
            ])
        if "actual_received_hz" in summary:
            lines.append(f"接收频率：{summary['actual_received_hz']:.3f}Hz；样本完整：{summary.get('sample_count_complete', False)}")
        for key, label in (("intervals_ms", "Down间隔"), ("hold_intervals_ms", "配对Down→Up")):
            if key in summary:
                stats = summary[key]
                lines.append(f"{label} P50/P95/P99：{stats['p50']:.3f}/{stats['p95']:.3f}/{stats['p99']:.3f}ms")
        lines.append("仅为窗口消息投递时间；完整原事件保存在文件中，不证明硬件保持精度或游戏效果。")
        self.status.setText("\n".join(lines))


def main():
    app = QApplication(sys.argv)
    receiver = Receiver()
    receiver.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
