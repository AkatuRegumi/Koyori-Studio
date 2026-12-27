from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Iterable

_TIME_RE = re.compile(r"(?P<h>\d{1,2}):(?P<m>\d{2}):(?P<s>\d{2})(?:[\.,](?P<cs>\d{1,2}))?")


@dataclass(frozen=True)
class TimingRow:
    section: str
    event: str
    date: str
    time_text: str
    seconds: float


@dataclass(frozen=True)
class TimingDuration:
    section: str
    start_date: str
    start_time: str
    finish_date: str
    finish_time: str
    duration_ms: int


def _parse_time_seconds(value: str) -> float:
    match = _TIME_RE.search(value.strip())
    if not match:
        raise ValueError(f"cannot parse Windows %%TIME%% value: {value!r}")
    h = int(match.group("h"))
    m = int(match.group("m"))
    s = int(match.group("s"))
    cs_text = match.group("cs") or "0"
    # Windows %TIME% commonly uses centiseconds. Pad/truncate to two digits.
    centiseconds = int((cs_text + "0")[:2])
    return h * 3600 + m * 60 + s + centiseconds / 100.0


def read_timing_rows(path: str | Path) -> list[TimingRow]:
    timing_path = Path(path)
    if not timing_path.exists():
        return []
    rows: list[TimingRow] = []
    for line in timing_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line or line.startswith("section\t"):
            continue
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        section, event, date, time_text = parts[0], parts[1].upper(), parts[2], parts[3]
        try:
            seconds = _parse_time_seconds(time_text)
        except ValueError:
            continue
        rows.append(TimingRow(section=section, event=event, date=date, time_text=time_text, seconds=seconds))
    return rows


def compute_durations(rows: Iterable[TimingRow]) -> list[TimingDuration]:
    starts: dict[str, TimingRow] = {}
    durations: list[TimingDuration] = []
    for row in rows:
        if row.event == "START":
            starts[row.section] = row
        elif row.event == "FINISH" and row.section in starts:
            start = starts.pop(row.section)
            delta = row.seconds - start.seconds
            if delta < 0:
                delta += 24 * 3600
            durations.append(
                TimingDuration(
                    section=row.section,
                    start_date=start.date,
                    start_time=start.time_text,
                    finish_date=row.date,
                    finish_time=row.time_text,
                    duration_ms=int(round(delta * 1000)),
                )
            )
    return durations


def render_timing_summary(path: str | Path, *, top: int = 20) -> str:
    rows = read_timing_rows(path)
    durations = compute_durations(rows)
    lines = [
        "Local Regression Timing Summary",
        "================================",
        f"timing_file: {Path(path)}",
        f"sections_recorded: {len(durations)}",
    ]
    if not durations:
        lines.append("[WARN] no completed timing sections found")
        return "\n".join(lines)

    total_ms = sum(item.duration_ms for item in durations)
    lines.append(f"total_recorded_ms: {total_ms}")
    lines.append(f"total_recorded_seconds: {total_ms / 1000.0:.2f}")
    lines.append("")
    lines.append(f"Top slow sections (top {top}):")
    for index, item in enumerate(sorted(durations, key=lambda x: x.duration_ms, reverse=True)[:top], start=1):
        lines.append(
            f"  {index:02d}. {item.section}: {item.duration_ms} ms "
            f"({item.duration_ms / 1000.0:.2f}s) "
            f"start={item.start_time} finish={item.finish_time}"
        )
    lines.append("")
    lines.append("Completed sections:")
    for item in durations:
        lines.append(f"  - {item.section}: {item.duration_ms} ms")
    return "\n".join(lines)


def print_timing_summary(path: str | Path, *, top: int = 20) -> int:
    print(render_timing_summary(path, top=top))
    return 0
