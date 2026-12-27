"""Pattern-based serial pytest runner for the parallel experimental regression tier.

This module intentionally belongs to validation infrastructure only. It does not
change Runtime, Runner, Blueprint v2, RuntimePlan, NodeSpec, live boundary,
Capture, model inference, or real input behavior.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def _split_patterns(value: str) -> list[str]:
    parts: list[str] = []
    for raw in value.replace(",", ";").split(";"):
        item = raw.strip().replace("\\", "/")
        if item:
            parts.append(item)
    return parts


def expand_patterns(patterns: list[str], *, root: Path | None = None) -> list[str]:
    base = root or Path.cwd()
    seen: set[str] = set()
    files: list[str] = []
    for pattern in patterns:
        matches = sorted(base.glob(pattern))
        for path in matches:
            if not path.is_file():
                continue
            rel = path.relative_to(base).as_posix()
            if rel not in seen:
                seen.add(rel)
                files.append(rel)
    return files


def _chunked(items: list[str], size: int) -> list[list[str]]:
    return [items[index : index + size] for index in range(0, len(items), size)]


def run_serial_subset(patterns: list[str], pytest_args: list[str], *, chunk_size: int = 80) -> int:
    files = expand_patterns(patterns)
    print("[INFO] pattern-based serial-only pytest manifest active")
    print("[INFO] serial-only patterns: " + ";".join(patterns))
    print(f"[INFO] serial-only file count: {len(files)}")
    if not files:
        print("[INFO] serial-only manifest expanded to zero files; nothing to run")
        return 0

    rc = 0
    chunks = _chunked(files, chunk_size)
    for idx, chunk in enumerate(chunks, start=1):
        command = [sys.executable, "-m", "pytest", "-q", *chunk, *pytest_args]
        print(f"[INFO] serial-only chunk {idx}/{len(chunks)} file_count={len(chunk)}")
        print("Command: " + " ".join(command))
        completed = subprocess.run(command)
        if completed.returncode != 0:
            rc = completed.returncode
            break
    return rc


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run pattern-based serial-only pytest subset.")
    parser.add_argument("--patterns", required=True, help="Semicolon-separated pytest file glob patterns")
    parser.add_argument("pytest_args", nargs=argparse.REMAINDER, help="Arguments passed to pytest after --")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    pytest_args = list(args.pytest_args)
    if pytest_args and pytest_args[0] == "--":
        pytest_args = pytest_args[1:]
    patterns = _split_patterns(args.patterns)
    return run_serial_subset(patterns, pytest_args)


if __name__ == "__main__":
    raise SystemExit(main())
