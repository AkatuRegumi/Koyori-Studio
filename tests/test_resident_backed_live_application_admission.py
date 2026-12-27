from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_APPROVED_REAL_INPUT,
    APPLICATION_MODE_APPROVED_TARGET_PREPARATION,
    APPLICATION_MODE_DRY_RUN,
    APPLICATION_MODE_LIVE_AUTO,
    APPLICATION_RESIDENT_UNAVAILABLE,
    CanonicalApplicationAdmissionError,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)


ROOT = Path(__file__).resolve().parents[1]
P1A = ROOT / "examples" / "p1a_bound_target_browser_scroll_v4316.blueprint_v2.json"


def _request(*, mode: str, confirmed: bool = False) -> CanonicalApplicationRunRequest:
    return CanonicalApplicationRunRequest(
        project_path=P1A,
        execution_mode=mode,
        operator_confirmed_real_input=confirmed,
        operator_confirmed_target_preparation=(mode == APPLICATION_MODE_APPROVED_TARGET_PREPARATION),
        source_surface="resident_live_admission_hotfix",
        requested_run_id="resident-live-admission-hotfix",
        skip_wait=True,
        max_steps=64,
    )


def test_dead_resident_rejects_live_auto_before_application_reservation() -> None:
    calls = 0

    def dead_probe():
        nonlocal calls
        calls += 1
        raise ConnectionRefusedError("synthetic resident control listener is gone")

    service = CanonicalApplicationRunService(resident_readiness_probe=dead_probe)

    with pytest.raises(CanonicalApplicationAdmissionError) as caught:
        service.reserve(_request(mode=APPLICATION_MODE_LIVE_AUTO, confirmed=True))

    assert caught.value.code == APPLICATION_RESIDENT_UNAVAILABLE
    assert "ConnectionRefusedError" in caught.value.detail
    assert calls == 1
    assert service.active_run_ids() == ()
    assert service.application_safety_snapshot()["active_run_count"] == 0


def test_explicit_live_mode_rejects_unready_resident_before_reservation() -> None:
    service = CanonicalApplicationRunService(
        resident_readiness_probe=lambda: {
            "ready": False,
            "reason": "Resident process is not running",
        }
    )

    with pytest.raises(CanonicalApplicationAdmissionError) as caught:
        service.reserve(_request(mode=APPLICATION_MODE_APPROVED_REAL_INPUT, confirmed=True))

    assert caught.value.code == APPLICATION_RESIDENT_UNAVAILABLE
    assert caught.value.detail == "Resident process is not running"
    assert service.active_run_ids() == ()


def test_target_preparation_also_requires_resident_body_readiness() -> None:
    service = CanonicalApplicationRunService(
        resident_readiness_probe=lambda: False,
    )

    with pytest.raises(CanonicalApplicationAdmissionError) as caught:
        service.reserve(_request(mode=APPLICATION_MODE_APPROVED_TARGET_PREPARATION))

    assert caught.value.code == APPLICATION_RESIDENT_UNAVAILABLE
    assert service.active_run_ids() == ()


def test_dry_run_remains_process_local_and_does_not_probe_resident() -> None:
    calls = 0

    def dead_probe():
        nonlocal calls
        calls += 1
        raise AssertionError("dry-run must not ask for Resident body readiness")

    service = CanonicalApplicationRunService(resident_readiness_probe=dead_probe)
    ticket = service.reserve(_request(mode=APPLICATION_MODE_DRY_RUN))
    try:
        assert calls == 0
        assert ticket.request.execution_mode == APPLICATION_MODE_DRY_RUN
        assert service.active_run_ids() == (ticket.run_id,)
    finally:
        service.abort_reservation(ticket)


def test_ready_resident_allows_live_reservation_without_changing_execution_authority() -> None:
    calls = 0

    def ready_probe():
        nonlocal calls
        calls += 1
        return {
            "ready": True,
            "process_id": 1234,
            "detail": "Resident local control health is reachable",
        }

    service = CanonicalApplicationRunService(resident_readiness_probe=ready_probe)
    ticket = service.reserve(_request(mode=APPLICATION_MODE_LIVE_AUTO, confirmed=True))
    try:
        assert calls == 1
        assert ticket.request.execution_mode == APPLICATION_MODE_APPROVED_REAL_INPUT
        assert service.active_run_ids() == (ticket.run_id,)
    finally:
        service.abort_reservation(ticket)
