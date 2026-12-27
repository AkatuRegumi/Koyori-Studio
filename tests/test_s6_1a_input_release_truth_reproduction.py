from __future__ import annotations

import json
from pathlib import Path

import pytest

import automation_studio.services.input_service as input_module
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_APPROVED_REAL_INPUT,
    APPLICATION_SAFETY_QUARANTINED,
    CanonicalApplicationAdmissionError,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease
from automation_studio.run_reports import CANONICAL_RUN_EVIDENCE_JSON, read_run_battle_report, write_run_reports
from automation_studio.services.input_service import (
    BoundForegroundSendInputScanCodeBackend,
    InputRequest,
    InputResult,
    InputService,
    TargetedWin32MessageInputBackend,
)


SENDINPUT_BACKEND = "bound_foreground_sendinput_scancode"
TARGETED_BACKEND = "targeted_win32_message"
AFFECTED_BACKENDS = (SENDINPUT_BACKEND, TARGETED_BACKEND)


def _lease() -> ResolvedRuntimeWindowLease:
    return ResolvedRuntimeWindowLease(
        lease_id="window.lease:s6-1a",
        profile_id="window.target:s6-1a",
        profile_content_hash="sha256:s6-1a",
        binding_generation=17,
        window_generation=23,
        resolved_at_ms=1000,
        resolved_hwnd=4242,
        process_id=9001,
        current_title="S6.1a isolated target",
        window_class="S61AReleaseTruthFixture",
        process_executable=r"C:\\fixture\\s6_1a.exe",
        client_rect={"left": 10, "top": 20, "right": 650, "bottom": 500},
        window_rect={"left": 10, "top": 20, "right": 650, "bottom": 500},
        dpi=96,
    )


class _WindowService:
    def is_window_minimized(self, hwnd: int) -> bool:
        assert int(hwnd) == 4242
        return False


def _validator_for(lease: ResolvedRuntimeWindowLease):
    def _validate(candidate: ResolvedRuntimeWindowLease):
        assert candidate == lease
        return lease.to_window_info()

    return _validate


def _transport_settings(backend_id: str) -> dict:
    if backend_id == SENDINPUT_BACKEND:
        return {
            "foreground_activation_mode": "if_needed",
            "foreground_settle_ms": 0,
            "post_action_pause_ms": 0,
        }
    return {"message_timeout_ms": 250}


def _write_atomic_blueprint(path: Path, backend_id: str) -> Path:
    payload = {
        "schema": "blueprint_v2",
        "schema_version": 1,
        "name": f"S6.1a release truth reproduction - {backend_id}",
        "entry_node": "key_press",
        "settings": {"real_input": False, "dry_run": True},
        "nodes": [
            {
                "id": "key_press",
                "spec": "input.key_press",
                "title": "Key press",
                "position": {"x": 0, "y": 0},
                "params": {"key": "o", "duration": 0.0},
                "enabled": True,
                "note": "",
                "ui": {},
            },
            {
                "id": "output_transport_node",
                "spec": "resource.output_transport",
                "title": "S6.1a OutputTransport",
                "position": {"x": 0, "y": 180},
                "params": {"resource_id": "s6_1a_output_transport"},
                "enabled": True,
                "note": "",
                "ui": {},
            },
        ],
        "edges": [
            {
                "id": "r_output_key_press",
                "kind": "resource",
                "src_node": "output_transport_node",
                "src_port": "output_transport",
                "dst_node": "key_press",
                "dst_port": "output_transport",
                "enabled": True,
                "label": "",
                "note": "",
            }
        ],
        "resources": [
            {
                "id": "s6_1a_output_transport",
                "resource_type": "output_transport",
                "name": "S6.1a explicit release-truth transport",
                "value": {
                    "schema": "output_transport_resource_v0_1",
                    "transport_id": f"transport:s6-1a:{backend_id}",
                    "backend_id": backend_id,
                    "enabled": True,
                    "fallback_policy": "none",
                    "settings": _transport_settings(backend_id),
                    "resource_revision": "rev-s6-1a-0001",
                },
                "note": "Deterministic S6.1a isolated release-failure reproduction.",
            }
        ],
        "meta": {"s6_1a_reproduction": True},
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


class _PartialReleaseInputService(InputService):
    """Host-bound deterministic fault injector; it never calls a real backend."""

    def __init__(self, backend_id: str) -> None:
        super().__init__()
        self.backend_id = backend_id
        self.requests: list[InputRequest] = []

    def execute(self, request: InputRequest) -> InputResult:
        assert request.backend == self.backend_id
        assert request.action == "key_press"
        validator = getattr(self, "_dispatch_validator", None)
        if callable(validator):
            decision = dict(validator(request, 0.0) or {})
            assert decision.get("admitted") is True, decision
        self.requests.append(request)
        spec = self.backend_spec(self.backend_id)
        release_fact = {
            "schema": "s6_1a_partial_release_fault_v0_1",
            "key_down_accepted": True,
            "key_up_accepted": False,
            "release_confirmed": False,
            "isolated_fault_injection": True,
            "real_os_input_issued": False,
        }
        return InputResult(
            ok=False,
            action=request.action,
            backend=self.backend_id,
            target_mode=request.target_mode,
            coordinate_space=request.coordinate_space,
            key=request.key,
            hwnd=request.hwnd,
            window_title=request.window_title,
            dry_run=False,
            background=bool(spec.get("background", False)),
            cursor_seized=False,
            requires_foreground=bool(spec.get("requires_foreground", False)),
            foreground_activated=bool(spec.get("requires_foreground", False)),
            safety_confirmed=True,
            real_input_enabled=True,
            error="S6_1A_SYNTHETIC_KEYUP_FAILURE_AFTER_ACCEPTED_KEYDOWN",
            metadata={
                **dict(request.metadata or {}),
                "s6_1a_release_fault": release_fact,
                "key_press_release": {
                    "schema": "key_press_release_evidence_v0_1",
                    "state": "release_uncertain",
                    "down_accepted": True,
                    "up_confirmed": False,
                },
            },
        )


def _run_canonical_partial_release(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend_id: str,
    *,
    requested_run_id: str,
    input_service=None,
):
    path = _write_atomic_blueprint(
        tmp_path / f"s6_1a_{backend_id}.blueprint_v2.json",
        backend_id,
    )
    lease = _lease()
    input_service = input_service or _PartialReleaseInputService(backend_id)

    monkeypatch.setattr(
        CanonicalApplicationRunService,
        "_build_application_services",
        staticmethod(
            lambda _request: RuntimeServiceBundle(
                input_service=input_service,
                input_window_service=_WindowService(),
            )
        ),
    )
    service = CanonicalApplicationRunService(
        window_target_lease_provider=lambda role: lease if role == "primary" else None,
        window_target_lease_validator=_validator_for(lease),
    )
    request = CanonicalApplicationRunRequest(
        project_path=path,
        execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT,
        operator_confirmed_real_input=True,
        requested_run_id=requested_run_id,
        skip_wait=True,
        max_steps=16,
    )
    outcome = service.run(request)
    return service, request, outcome, input_service


def test_sendinput_backend_can_fail_after_down_was_accepted_without_real_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[bool] = []

    monkeypatch.setattr(
        input_module,
        "_activate_foreground_window_bounded",
        lambda *_a, **_k: (True, ""),
    )
    monkeypatch.setattr(
        input_module,
        "_exact_foreground_preissue_check",
        lambda *_a, **_k: (True, ""),
    )

    def _event(_key: str, *, key_up: bool):
        calls.append(bool(key_up))
        if key_up:
            raise RuntimeError("S6_1A_SYNTHETIC_SENDINPUT_KEYUP_FAILURE")
        return {
            "schema": "windows_sendinput_scancode_event_v0_1",
            "normalized_key": "o",
            "virtual_key": 79,
            "scan_code": 24,
            "key_up": False,
            "flags": 8,
            "sent_count": 1,
            "last_error": 0,
        }

    monkeypatch.setattr(input_module, "_windows_sendinput_scancode_event", _event)
    result = BoundForegroundSendInputScanCodeBackend().execute(
        InputRequest(
            action="key_press",
            backend=SENDINPUT_BACKEND,
            key="o",
            hwnd=4242,
            target_mode="s6_1a_isolated",
            coordinate_space="window_client",
            metadata={
                "output_transport_id": "transport:s6-1a:sendinput",
                "output_transport_settings": _transport_settings(SENDINPUT_BACKEND),
            },
            safety_confirmed=True,
            real_input_enabled=True,
            requires_foreground=True,
        )
    )

    assert calls == [False, True]
    assert result.ok is False
    assert "S6_1A_SYNTHETIC_SENDINPUT_KEYUP_FAILURE" in result.error
    events = result.metadata["sendinput_scancode"]["events"]
    assert len(events) == 1
    assert events[0]["key_up"] is False
    assert events[0]["sent_count"] == 1


def test_targeted_win32_backend_can_fail_after_down_was_acknowledged_without_real_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = TargetedWin32MessageInputBackend(user32=object(), sleep_fn=lambda _seconds: None)
    calls: list[int] = []

    monkeypatch.setattr(backend, "_is_window", lambda _user32, _hwnd: True)
    monkeypatch.setattr(backend, "_foreground_hwnd", lambda _user32: 777)
    monkeypatch.setattr(backend, "_cursor_position", lambda _user32: (100, 200))
    monkeypatch.setattr(backend, "_focused_target", lambda _user32, hwnd: int(hwnd))

    def _send(_user32, *, hwnd, message, wparam, lparam, timeout_ms, trace):
        del hwnd, wparam, lparam, timeout_ms
        calls.append(int(message))
        trace.append({"message": int(message), "delivery_acknowledged": message == input_module._WM_KEYDOWN})
        if message == input_module._WM_KEYUP:
            raise TimeoutError("S6_1A_SYNTHETIC_TARGETED_KEYUP_FAILURE")

    monkeypatch.setattr(backend, "_send", _send)
    result = backend.execute(
        InputRequest(
            action="key_press",
            backend=TARGETED_BACKEND,
            key="o",
            hwnd=4242,
            target_mode="s6_1a_isolated",
            coordinate_space="window_client",
            metadata={
                "output_transport_id": "transport:s6-1a:targeted",
                "output_transport_settings": _transport_settings(TARGETED_BACKEND),
            },
            safety_confirmed=True,
            real_input_enabled=True,
            requires_foreground=False,
        )
    )

    assert calls == [input_module._WM_KEYDOWN, input_module._WM_KEYUP]
    assert result.ok is False
    assert "S6_1A_SYNTHETIC_TARGETED_KEYUP_FAILURE" in result.error
    trace = result.metadata["targeted_win32_message"]["message_trace"]
    assert trace[0]["message"] == input_module._WM_KEYDOWN
    assert trace[0]["delivery_acknowledged"] is True


@pytest.mark.parametrize("backend_id", AFFECTED_BACKENDS)
def test_s6_1a_partial_release_reaches_canonical_unique_runner_and_fails_action(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend_id: str,
) -> None:
    service, _request, outcome, input_service = _run_canonical_partial_release(
        tmp_path,
        monkeypatch,
        backend_id,
        requested_run_id=f"s6-1a-characterization-{backend_id}",
    )

    assert outcome.unique_runner is True
    assert outcome.second_runner is False
    assert outcome.receipt.runner_started is True
    assert outcome.result is not None
    assert outcome.result.ok is False
    result = outcome.result.input_results["key_press"]
    assert result["ok"] is False
    assert result["error"] == "S6_1A_SYNTHETIC_KEYUP_FAILURE_AFTER_ACCEPTED_KEYDOWN"
    fault = result["metadata"]["s6_1a_release_fault"]
    assert fault["key_down_accepted"] is True
    assert fault["key_up_accepted"] is False
    assert fault["release_confirmed"] is False
    assert fault["real_os_input_issued"] is False
    assert len(input_service.requests) == 1
    assert service.active_run_ids() == ()


@pytest.mark.parametrize("backend_id", AFFECTED_BACKENDS)
def test_s6_1a_partial_release_must_not_be_reported_as_terminally_released(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend_id: str,
) -> None:
    _service, _request, outcome, _input_service = _run_canonical_partial_release(
        tmp_path,
        monkeypatch,
        backend_id,
        requested_run_id=f"s6-1a-release-truth-{backend_id}",
    )

    cleanup = outcome.service_diagnostics["canonical_terminal_cleanup"]
    atomic = outcome.service_diagnostics["atomic_input_product"]
    assert atomic["input_clean"] is True  # logical ledger is already clear
    # Logical cleanup and backend release truth remain independent.
    assert cleanup["terminal_input_release_confirmed"] is False
    reports = write_run_reports(outcome.result, output_dir=tmp_path / "reports", canonical_outcome=outcome,
                                include_project_mirror=False)
    battle = read_run_battle_report(reports[CANONICAL_RUN_EVIDENCE_JSON])
    assert battle["input_release"] is False
    assert battle["state"] == "failed"


@pytest.mark.parametrize("backend_id", AFFECTED_BACKENDS)
def test_s6_1a_partial_release_must_quarantine_next_real_input_admission(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend_id: str,
) -> None:
    service, request, _outcome, _input_service = _run_canonical_partial_release(
        tmp_path,
        monkeypatch,
        backend_id,
        requested_run_id=f"s6-1a-quarantine-{backend_id}",
    )

    safety = service.application_safety_snapshot()
    assert safety["state"] == "QUARANTINED"
    assert safety["reason"] == "TERMINAL_INPUT_RELEASE_UNCONFIRMED"
    with pytest.raises(CanonicalApplicationAdmissionError) as caught:
        service.reserve(
            CanonicalApplicationRunRequest(
                project_path=request.project_path,
                execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT,
                operator_confirmed_real_input=True,
                requested_run_id=f"s6-1a-next-{backend_id}",
                skip_wait=True,
                max_steps=16,
            )
        )
    assert caught.value.code == APPLICATION_SAFETY_QUARANTINED


def _isolated_native_service(monkeypatch, backend_id, fault, *, released_keys=None):
    """Replace only native ports, retaining InputService and backend execution."""
    calls = []
    monkeypatch.setattr(input_module, "_validated_target_process_id_for_integrity_check", lambda _r: (9001, {}))
    monkeypatch.setattr(input_module, "project_process_integrity_parity", lambda _pid: {"status": "compatible"})
    monkeypatch.setattr(input_module, "_activate_foreground_window_bounded", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(input_module, "_exact_foreground_preissue_check", lambda *_a, **_k: (True, ""))
    if fault == "pre_issue":
        monkeypatch.setattr(input_module, "_run_dispatch_final_admission", lambda *_a, **_k: {"reason": "isolated_rejection"})

    def _sleep(_seconds):
        if fault == "hold_failure":
            raise RuntimeError("isolated_hold_failure")
        if fault == "post_release_failure" and calls == [False, True]:
            raise RuntimeError("isolated_post_release_failure")

    if backend_id == SENDINPUT_BACKEND:
        backend = BoundForegroundSendInputScanCodeBackend()

        def _event(key, *, key_up):
            calls.append(bool(key_up))
            if fault == "up_interrupt" and key_up:
                raise KeyboardInterrupt("isolated_up_interrupt")
            if (fault == "up_failure" and key_up) or (fault == "down_failure" and not key_up):
                raise RuntimeError("isolated_native_failure")
            return {"key_up": bool(key_up), "normalized_key": key, "sent_count": 1}

        monkeypatch.setattr(input_module, "_windows_sendinput_scancode_event", _event)
        monkeypatch.setattr(input_module.time, "sleep", _sleep)
    else:
        backend = TargetedWin32MessageInputBackend(user32=object(), sleep_fn=_sleep)
        monkeypatch.setattr(backend, "_is_window", lambda *_a: True)
        monkeypatch.setattr(backend, "_foreground_hwnd", lambda *_a: 777)
        monkeypatch.setattr(backend, "_cursor_position", lambda *_a: (100, 200))
        monkeypatch.setattr(backend, "_focused_target", lambda _u, hwnd: int(hwnd))

        def _send(_u, *, hwnd, message, wparam, lparam, timeout_ms, trace):
            up = message == input_module._WM_KEYUP
            calls.append(up)
            if fault == "up_interrupt" and up:
                raise KeyboardInterrupt("isolated_up_interrupt")
            accepted = not ((fault == "up_failure" and up) or (fault == "down_failure" and not up))
            trace.append({"message": message, "hwnd": hwnd, "delivery_acknowledged": accepted})
            if not accepted:
                raise TimeoutError("isolated_native_failure")
            if up and released_keys is not None:
                released_keys.append(wparam)

        monkeypatch.setattr(backend, "_send", _send)
    service = InputService()
    service.register_backend(backend)
    return service, calls


@pytest.mark.parametrize("backend_id", AFFECTED_BACKENDS)
@pytest.mark.parametrize("fault", ["none", "up_failure", "down_failure", "pre_issue", "hold_failure"])
def test_s6_1b_native_evidence_reaches_canonical_cleanup_and_admission(tmp_path, monkeypatch, backend_id, fault):
    input_service, calls = _isolated_native_service(monkeypatch, backend_id, fault)
    if fault == "hold_failure":
        original_execute = input_service.execute

        def _with_hold(request):
            request.duration = 0.01
            return original_execute(request)

        monkeypatch.setattr(input_service, "execute", _with_hold)
    service, request, outcome, _ = _run_canonical_partial_release(
        tmp_path, monkeypatch, backend_id,
        requested_run_id=f"s6-1b-{backend_id}-{fault}", input_service=input_service,
    )
    assert outcome.unique_runner and not outcome.second_runner
    assert outcome.receipt.runner_started
    assert outcome.result.ok is (fault == "none")
    atomic = outcome.service_diagnostics["atomic_input_product"]
    cleanup = outcome.service_diagnostics["canonical_terminal_cleanup"]
    uncertain = fault == "up_failure"
    assert atomic["input_clean"] is True
    assert atomic["terminal_input_release_confirmed"] is (not uncertain)
    assert cleanup["terminal_input_release_confirmed"] is (not uncertain)
    assert cleanup["cleanup_complete"] is (not uncertain)
    evidence = atomic["last_input_result"]["metadata"]["key_press_release"]
    expected_state = "release_uncertain" if uncertain else ("release_confirmed" if fault in {"none", "hold_failure"} else "no_down_accepted")
    assert evidence["state"] == expected_state
    assert evidence["down_accepted"] is (fault in {"none", "up_failure", "hold_failure"})
    assert evidence["up_confirmed"] is (fault in {"none", "hold_failure"})
    assert calls == ([] if fault == "pre_issue" else ([False] if fault == "down_failure" else [False, True]))
    if uncertain:
        assert service.application_safety_snapshot()["reason"] == "TERMINAL_INPUT_RELEASE_UNCONFIRMED"
        with pytest.raises(CanonicalApplicationAdmissionError) as caught:
            service.reserve(request)
        assert caught.value.code == APPLICATION_SAFETY_QUARANTINED
    else:
        assert service.application_safety_snapshot()["state"] != "QUARANTINED"
        reservation = service.reserve(request)
        service.abort_reservation(reservation)


def test_s6_1b_failure_after_confirmed_up_does_not_quarantine(tmp_path, monkeypatch):
    input_service, calls = _isolated_native_service(monkeypatch, SENDINPUT_BACKEND, "post_release_failure")
    original_execute = input_service.execute

    def _with_pause(request):
        request.metadata["output_transport_settings"]["post_action_pause_ms"] = 1
        return original_execute(request)

    monkeypatch.setattr(input_service, "execute", _with_pause)
    service, _, outcome, _ = _run_canonical_partial_release(
        tmp_path, monkeypatch, SENDINPUT_BACKEND,
        requested_run_id="s6-1b-post-up-failure", input_service=input_service,
    )
    assert calls == [False, True]
    assert not outcome.result.ok
    atomic = outcome.service_diagnostics["atomic_input_product"]
    assert atomic["last_input_result"]["metadata"]["key_press_release"]["state"] == "release_confirmed"
    assert atomic["terminal_input_release_confirmed"] is True
    assert service.application_safety_snapshot()["state"] != "QUARANTINED"


@pytest.mark.parametrize("backend_id", AFFECTED_BACKENDS)
def test_s6_1b_keyboard_validation_rejection_has_no_release_uncertainty(monkeypatch, backend_id):
    service, calls = _isolated_native_service(monkeypatch, backend_id, "none")
    result = service.execute(InputRequest(action="key_press", backend=backend_id, key="invalid_fixture_key", hwnd=4242))
    assert not result.ok
    assert calls == []
    assert result.metadata["key_press_release"]["state"] == "no_down_accepted"


def test_s6_1b_canonical_cleanup_requires_explicit_attestation(tmp_path, monkeypatch):
    from automation_studio.atomic_input_product import AtomicInputProductRuntime

    original_summary = AtomicInputProductRuntime.summary

    def _ledger_only_summary(runtime):
        result = original_summary(runtime)
        result.pop("terminal_input_release_confirmed")
        return result

    monkeypatch.setattr(AtomicInputProductRuntime, "summary", _ledger_only_summary)
    input_service, _ = _isolated_native_service(monkeypatch, SENDINPUT_BACKEND, "none")
    service, _, outcome, _ = _run_canonical_partial_release(
        tmp_path, monkeypatch, SENDINPUT_BACKEND,
        requested_run_id="s6-1b-missing-attestation", input_service=input_service,
    )
    assert outcome.service_diagnostics["atomic_input_product"]["input_clean"] is True
    assert outcome.service_diagnostics["canonical_terminal_cleanup"]["terminal_input_release_confirmed"] is False


@pytest.mark.parametrize("backend_id", AFFECTED_BACKENDS)
def test_s6_1b_interrupted_up_without_result_quarantines_existing_application(tmp_path, monkeypatch, backend_id):
    observed = []
    original_observer = CanonicalApplicationRunService._observe_terminal_cleanup

    def _observe(service, run_id, receipt):
        original_observer(service, run_id, receipt)
        observed.append((service, receipt))

    monkeypatch.setattr(CanonicalApplicationRunService, "_observe_terminal_cleanup", _observe)
    input_service, calls = _isolated_native_service(monkeypatch, backend_id, "up_interrupt")
    with pytest.raises(KeyboardInterrupt, match="isolated_up_interrupt"):
        _run_canonical_partial_release(
            tmp_path, monkeypatch, backend_id,
            requested_run_id=f"s6-1b-interrupt-{backend_id}", input_service=input_service,
        )
    assert calls == [False, True]
    assert len(observed) == 1
    service, receipt = observed[0]
    assert receipt["terminal_input_release_confirmed"] is False
    assert service.application_safety_snapshot()["reason"] == "TERMINAL_INPUT_RELEASE_UNCONFIRMED"
    with pytest.raises(CanonicalApplicationAdmissionError) as caught:
        service.reserve(CanonicalApplicationRunRequest(
            project_path=tmp_path / f"s6_1a_{backend_id}.blueprint_v2.json",
            execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT,
            operator_confirmed_real_input=True,
            requested_run_id=f"s6-1b-interrupt-next-{backend_id}",
        ))
    assert caught.value.code == APPLICATION_SAFETY_QUARANTINED
    assert service.application_safety_snapshot()["reason"] == "TERMINAL_INPUT_RELEASE_UNCONFIRMED"


@pytest.mark.parametrize("backend_id", AFFECTED_BACKENDS)
def test_s6_1b_release_uncertainty_survives_repeated_logical_cleanup(tmp_path, monkeypatch, backend_id):
    from automation_studio.atomic_input_product import AtomicInputProductRuntime

    original_close = AtomicInputProductRuntime.close

    def _close_twice(runtime):
        assert runtime.input_clean is True
        assert runtime.terminal_input_release_confirmed is False
        assert runtime.release_all("isolated_cleanup_repeat") is False
        original_close(runtime)
        original_close(runtime)
        assert runtime.summary()["terminal_input_release_confirmed"] is False

    monkeypatch.setattr(AtomicInputProductRuntime, "close", _close_twice)
    input_service, calls = _isolated_native_service(monkeypatch, backend_id, "up_failure")
    _, _, outcome, _ = _run_canonical_partial_release(
        tmp_path, monkeypatch, backend_id,
        requested_run_id=f"s6-1b-repeat-cleanup-{backend_id}", input_service=input_service,
    )
    assert calls == [False, True]  # cleanup must not issue a retry to a stale target
    assert outcome.service_diagnostics["canonical_terminal_cleanup"]["terminal_input_release_confirmed"] is False
