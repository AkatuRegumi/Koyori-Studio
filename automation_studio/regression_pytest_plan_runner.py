"""Execute conservative pytest plan buckets through the bounded watchdog."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from automation_studio.regression_pytest_watchdog import run_with_watchdog


def _load_plan(path: Path) -> dict[str, object]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("regression plan must be a JSON object")
    return payload


def _manifest_for(plan_path: Path, bucket: str) -> Path:
    name = "parallel_execution_files.txt" if bucket == "parallel" else "serial_execution_files.txt"
    return plan_path.parent / name


def run_plan_bucket(
    *,
    plan_path: Path,
    bucket: str,
    workers: str,
    hard_timeout_seconds: float,
    inactivity_timeout_seconds: float,
    progress_root: Path,
    pytest_args: list[str],
) -> int:
    plan = _load_plan(plan_path)
    key = "parallel_execution_files" if bucket == "parallel" else "serial_execution_files"
    files = plan.get(key)
    if not isinstance(files, list) or not all(isinstance(item, str) for item in files):
        raise ValueError(f"plan field {key} is invalid")
    print(f"[INFO] pytest execution bucket={bucket} file_count={len(files)}")
    if not files:
        print(f"[INFO] pytest {bucket} bucket is empty; no test is implicitly promoted")
        return 0

    manifest = _manifest_for(plan_path, bucket)
    if not manifest.is_file():
        manifest.write_text("".join(f"{item}\n" for item in files), encoding="utf-8")
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "automation_studio.regression_pytest_progress_plugin",
    ]
    if bucket == "parallel":
        command.extend(["-n", workers, "--dist=loadfile"])
    command.append("@" + manifest.as_posix())
    command.extend(pytest_args)
    return run_with_watchdog(
        command,
        hard_timeout_seconds=hard_timeout_seconds,
        inactivity_timeout_seconds=inactivity_timeout_seconds,
        progress_dir=progress_root / bucket,
        label=f"pytest_{bucket}",
    )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run one bucket from a conservative regression plan.")
    parser.add_argument("--plan", required=True)
    parser.add_argument("--bucket", choices=("parallel", "serial"), required=True)
    parser.add_argument("--workers", default="8")
    parser.add_argument("--hard-timeout-seconds", type=float, default=10800.0)
    parser.add_argument("--inactivity-timeout-seconds", type=float, default=1200.0)
    parser.add_argument("--progress-root", default="runs/latest/pytest_progress")
    parser.add_argument("pytest_args", nargs=argparse.REMAINDER)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    pytest_args = list(args.pytest_args)
    if pytest_args and pytest_args[0] == "--":
        pytest_args = pytest_args[1:]
    try:
        return run_plan_bucket(
            plan_path=Path(args.plan),
            bucket=args.bucket,
            workers=args.workers,
            hard_timeout_seconds=args.hard_timeout_seconds,
            inactivity_timeout_seconds=args.inactivity_timeout_seconds,
            progress_root=Path(args.progress_root),
            pytest_args=pytest_args,
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
