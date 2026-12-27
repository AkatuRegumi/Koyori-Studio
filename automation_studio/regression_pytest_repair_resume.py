from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Iterable

from automation_studio.app_version import APP_VERSION

SCHEMA = "regression_pytest_repair_resume_v0_1"
CONTRACT = "completed_full_pytest_failure_log_exact_nodeid_replay_before_post_pytest_resume_v0_1"
DEFAULT_MAX_FAILED_NODEIDS = 128
DEFAULT_LOG_CANDIDATES = (
    Path("runs/latest/local_regression_parallel_latest.log"),
    Path("runs/latest/local_regression_latest.log"),
)
DEFAULT_RECEIPT = Path("runs/latest/pytest_repair_resume_receipt.json")

_FAILED_LINE_RE = re.compile(r"^(?:FAILED|ERROR)\s+(tests[/\\].+)$")
_SUMMARY_RE = re.compile(r"(?P<failed>\d+)\s+failed(?:,|\s)")
_ERROR_SUMMARY_RE = re.compile(r"(?P<errors>\d+)\s+errors?(?:,|\s)")


class RepairResumeEvidenceError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _normalize_nodeid(text: str) -> str:
    # Pytest short-summary lines use " - " before the failure synopsis.
    nodeid = text.split(" - ", 1)[0].strip().replace("\\", "/")
    if not nodeid.startswith("tests/") or "::" not in nodeid:
        raise RepairResumeEvidenceError(f"unsupported failed nodeid: {text!r}")
    return nodeid


def parse_completed_failed_pytest_log(path: Path, *, max_failed_nodeids: int = DEFAULT_MAX_FAILED_NODEIDS) -> dict:
    path = Path(path)
    if not path.is_file():
        raise RepairResumeEvidenceError(f"regression log not found: {path}")
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()

    if "[100%]" not in text:
        raise RepairResumeEvidenceError("prior pytest did not reach 100%")
    completed_pytest_modes = ("PYTEST_SERIAL_WATCHDOG", "PYTEST_SERIAL_DEFAULT", "PYTEST")
    if not any(f"[FAILED] {mode} exit=1" in text for mode in completed_pytest_modes):
        raise RepairResumeEvidenceError("prior local regression did not stop at a completed failed pytest section")
    if "short test summary info" not in text:
        raise RepairResumeEvidenceError("pytest short failure summary is missing")

    nodeids: list[str] = []
    seen: set[str] = set()
    for line in lines:
        match = _FAILED_LINE_RE.match(line.strip())
        if not match:
            continue
        nodeid = _normalize_nodeid(match.group(1))
        if nodeid not in seen:
            seen.add(nodeid)
            nodeids.append(nodeid)

    summary_failed: int | None = None
    summary_errors = 0
    for line in reversed(lines):
        failed_match = _SUMMARY_RE.search(line)
        error_match = _ERROR_SUMMARY_RE.search(line)
        if failed_match or error_match:
            summary_failed = int(failed_match.group("failed")) if failed_match else 0
            summary_errors = int(error_match.group("errors")) if error_match else 0
            break

    if summary_failed is None or summary_failed + summary_errors <= 0:
        raise RepairResumeEvidenceError("failed/error-count summary is missing or zero")
    if not nodeids:
        raise RepairResumeEvidenceError("no failed/error pytest nodeids were recovered")
    expected_nonpassing = summary_failed + summary_errors
    if len(nodeids) != expected_nonpassing:
        raise RepairResumeEvidenceError(
            f"failed/error nodeid count does not match pytest summary: nodeids={len(nodeids)} summary={expected_nonpassing}"
        )
    if len(nodeids) > int(max_failed_nodeids):
        raise RepairResumeEvidenceError(
            f"failed nodeid set is too broad for repair resume: {len(nodeids)} > {max_failed_nodeids}"
        )

    return {
        "schema": SCHEMA,
        "contract": CONTRACT,
        "log_path": path.as_posix(),
        "log_sha256": _sha256(path),
        "failed_count": summary_failed,
        "error_count": summary_errors,
        "replay_count": len(nodeids),
        "failed_nodeids": nodeids,
        "pytest_reached_100_percent": True,
        "local_regression_stopped_at_pytest": True,
    }


def discover_prior_failed_pytest_log(candidates: Iterable[Path] = DEFAULT_LOG_CANDIDATES) -> tuple[Path, dict]:
    valid: list[tuple[float, Path, dict]] = []
    errors: list[str] = []
    for candidate in candidates:
        candidate = Path(candidate)
        if not candidate.is_file():
            continue
        try:
            evidence = parse_completed_failed_pytest_log(candidate)
        except RepairResumeEvidenceError as exc:
            errors.append(f"{candidate}: {exc}")
            continue
        valid.append((candidate.stat().st_mtime, candidate, evidence))
    if not valid:
        detail = "; ".join(errors) if errors else "no candidate regression logs exist"
        raise RepairResumeEvidenceError(f"no trustworthy completed failed-pytest log found: {detail}")
    _, path, evidence = max(valid, key=lambda item: item[0])
    return path, evidence


def replay_failed_nodeids(evidence: dict, *, python_executable: str = sys.executable) -> int:
    nodeids = list(evidence.get("failed_nodeids") or [])
    if not nodeids:
        raise RepairResumeEvidenceError("receipt evidence contains no failed nodeids")
    command = [
        python_executable,
        "-m",
        "pytest",
        "-q",
        *nodeids,
        "--durations=20",
        "--durations-min=0.5",
    ]
    print("[INFO] Replaying exact failed nodeids recovered from the completed Full Local Regression:")
    for nodeid in nodeids:
        print(f"  - {nodeid}")
    print(f"[INFO] Exact repair replay count: {len(nodeids)}")
    completed = subprocess.run(command, check=False)
    return int(completed.returncode)


def write_receipt(path: Path, evidence: dict, *, replay_exit_code: int) -> dict:
    path = Path(path)
    receipt = {
        **evidence,
        "app_version": str(APP_VERSION),
        "replay_exit_code": int(replay_exit_code),
        "replay_ok": int(replay_exit_code) == 0,
        "created_unix": time.time(),
        "post_pytest_resume_admitted": int(replay_exit_code) == 0,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return receipt


def recover_and_replay(*, receipt_path: Path = DEFAULT_RECEIPT, python_executable: str = sys.executable) -> int:
    log_path, evidence = discover_prior_failed_pytest_log()
    print(f"[INFO] Recovered prior Full Local Regression pytest evidence: {log_path}")
    print(f"[INFO] Prior regression log SHA-256: {evidence['log_sha256']}")
    rc = replay_failed_nodeids(evidence, python_executable=python_executable)
    receipt = write_receipt(receipt_path, evidence, replay_exit_code=rc)
    if rc != 0:
        print("[FAILED] Exact failed-nodeid repair replay is still red; post-pytest continuation is blocked.")
        return rc or 1
    print(f"[OK] Exact failed/error-nodeid repair replay passed: {receipt['replay_count']} nodeids")
    print(f"[OK] Repair-resume receipt: {receipt_path}")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Recover a completed failed Full Local Regression pytest from its preserved log and replay only the exact failed nodeids.")
    parser.add_argument("--receipt", default=str(DEFAULT_RECEIPT))
    parser.add_argument("--python", dest="python_executable", default=sys.executable)
    parser.add_argument("--print-evidence-only", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.print_evidence_only:
            _, evidence = discover_prior_failed_pytest_log()
            print(json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True))
            return 0
        return recover_and_replay(receipt_path=Path(args.receipt), python_executable=args.python_executable)
    except RepairResumeEvidenceError as exc:
        print(f"[FAILED] {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
