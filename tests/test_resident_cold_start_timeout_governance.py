from __future__ import annotations

import ast
from pathlib import Path

from automation_studio.resident_product_process import (
    RESIDENT_COLD_START_TIMEOUT_S,
    RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S,
)


ROOT = Path(__file__).resolve().parents[1]


def _automated_resident_startup_sources() -> list[Path]:
    sources: set[Path] = set()
    sources.update((ROOT / "automation_studio").glob("phase18*_gate.py"))
    sources.update((ROOT / "tests").glob("test_resident_product_*.py"))
    sources.update((ROOT / "tests").glob("test_hd12*.py"))
    sources.add(ROOT / "tools" / "hd2_real_human_demonstration_smoke.py")
    return sorted(path for path in sources if path.is_file())


def test_automated_real_resident_cold_starts_use_shared_bounded_latency_envelope() -> None:
    """Keep full-regression/product gates from reintroducing tiny cold-start windows.

    Windows cold starts may spend several seconds importing and materializing the
    Resident before RUNNING status is published.  The lifecycle proof itself is
    unchanged: exact RUNNING status, matching lock-owner identity, and a live
    single-instance lock are still required by wait_for_resident_running().
    """

    assert RESIDENT_COLD_START_TIMEOUT_S == 20.0
    violations: list[str] = []
    call_count = 0

    for path in _automated_resident_startup_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Name) or func.id != "wait_for_resident_running":
                continue
            call_count += 1
            timeout_kw = next((kw for kw in node.keywords if kw.arg == "timeout_s"), None)
            if timeout_kw is None:
                violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: missing timeout_s")
                continue
            value = timeout_kw.value
            if not isinstance(value, ast.Name) or value.id != "RESIDENT_COLD_START_TIMEOUT_S":
                violations.append(
                    f"{path.relative_to(ROOT)}:{node.lineno}: timeout_s must use "
                    "RESIDENT_COLD_START_TIMEOUT_S"
                )

    assert call_count > 0
    assert not violations, "\n".join(violations)


def test_automated_real_resident_orderly_stops_use_shared_bounded_latency_envelope() -> None:
    """Keep automated gates from reintroducing tiny orderly-stop wait windows.

    The product shutdown semantics are unchanged.  This envelope only bounds how
    long a Windows validation gate waits for the exact STOPPED lifecycle fact
    after requesting the already-existing orderly shutdown.
    """

    assert RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S == 20.0
    violations: list[str] = []
    call_count = 0

    for path in _automated_resident_startup_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Name) or func.id != "wait_for_resident_stopped":
                continue
            call_count += 1
            timeout_kw = next((kw for kw in node.keywords if kw.arg == "timeout_s"), None)
            if timeout_kw is None:
                violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: missing timeout_s")
                continue
            value = timeout_kw.value
            if not isinstance(value, ast.Name) or value.id != "RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S":
                violations.append(
                    f"{path.relative_to(ROOT)}:{node.lineno}: timeout_s must use "
                    "RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S"
                )

    assert call_count > 0
    assert not violations, "\n".join(violations)
