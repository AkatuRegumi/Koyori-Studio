from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from automation_studio.blueprint_runtime_product import (
    CANONICAL_TERMINAL_CLEANUP_DIAGNOSTIC_KEY,
    RuntimeServiceBundle,
    run_saved_blueprint_product,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_RESERVATION_EXPIRED,
    APPLICATION_RUN_BUSY,
    APPLICATION_SAFETY_QUARANTINED,
    CanonicalApplicationAdmissionError,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.canonical_product_run_service_v4254 import V4254_MINIMAL_PROJECT
from automation_studio.game_control_profile import (
    SemanticControlAction,
    default_wasd_game_control_profile,
)
from automation_studio.generic_input_product import ProductSemanticInputDriver
from automation_studio.io_transport_resources import OutputTransportResource
from automation_studio.services.input_service import InputResult
from automation_studio.supervised_desktop_io import (
    SupervisedDesktopIOPolicy,
    SupervisedDesktopInputRuntime,
)

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / V4254_MINIMAL_PROJECT


def _request(run_id: str = "") -> CanonicalApplicationRunRequest:
    return CanonicalApplicationRunRequest(
        project_path=PROJECT,
        execution_mode="dry_run",
        requested_run_id=run_id,
        skip_wait=True,
        max_steps=32,
    )


def test_phase15a_single_active_reservation_fails_closed_with_canonical_busy_error() -> None:
    service = CanonicalApplicationRunService()
    first = service.reserve(_request("phase15a_busy_a"))

    with pytest.raises(CanonicalApplicationAdmissionError) as caught:
        service.reserve(_request("phase15a_busy_b"))

    assert caught.value.code == APPLICATION_RUN_BUSY
    assert service.active_run_ids() == (first.run_id,)
    aborted = service.abort_reservation(first)
    assert aborted.accepted is True
    assert aborted.terminalized is True
    assert service.active_run_ids() == ()

    second = service.reserve(_request("phase15a_busy_b"))
    assert second.run_id == "phase15a_busy_b"
    service.abort_reservation(second)


def test_phase15a_abandoned_reservation_expires_and_unblocks_next_admission() -> None:
    clock = [100.0]
    service = CanonicalApplicationRunService(
        reservation_timeout_ms=1_000,
        monotonic_fn=lambda: clock[0],
    )
    first = service.reserve(_request("phase15a_expire_a"))
    clock[0] += 1.1

    assert service.active_run_ids() == ()
    snapshot = service.snapshot(first.run_id)
    assert snapshot is not None
    assert snapshot.terminal is True
    assert snapshot.terminal_reason == APPLICATION_RESERVATION_EXPIRED

    second = service.reserve(_request("phase15a_expire_b"))
    assert second.run_id == "phase15a_expire_b"
    service.abort_reservation(second)


def test_phase15a_same_service_reuses_canonical_path_for_100_sequential_runs() -> None:
    service = CanonicalApplicationRunService(completed_retention=8)
    before = {
        thread.name
        for thread in threading.enumerate()
        if thread.name.startswith(("application-view-observer-", "product-run-observer"))
    }
    run_ids: set[str] = set()

    for index in range(100):
        outcome = service.run(_request(f"phase15a_seq_{index:03d}"))
        assert outcome.receipt.ok is True, outcome.receipt.error
        cleanup = dict(outcome.service_diagnostics[CANONICAL_TERMINAL_CLEANUP_DIAGNOSTIC_KEY])
        assert cleanup["cleanup_complete"] is True
        assert cleanup["terminal_input_release_confirmed"] is True
        assert service.active_run_ids() == ()
        assert service.application_safety_snapshot()["state"] == "SAFE"
        run_ids.add(outcome.run_id)

    after = {
        thread.name
        for thread in threading.enumerate()
        if thread.name.startswith(("application-view-observer-", "product-run-observer"))
    }
    assert len(run_ids) == 100
    assert after == before
    assert len(service._completed) <= 8  # bounded application retention is a Phase15A invariant


class _FakeRuntime:
    def __init__(
        self,
        name: str,
        calls: list[str],
        *,
        close_raises: bool = False,
        summary_raises: bool = False,
        input_ok: bool = True,
    ) -> None:
        self.name = name
        self.calls = calls
        self.close_raises = close_raises
        self.summary_raises = summary_raises
        self.input_ok = input_ok
        self.observer_registry = {}
        self.latest_scene_state_peek = lambda: None
        # Mirror the formal CaptureBackendProductRuntime handoff contract.
        # This cleanup fake does not own SceneState handoff state, so it must
        # fail closed/no-op rather than omitting the runtime capability.
        self.scene_state_prefetcher = lambda *_args, **_kwargs: False
        self.scene_state_provider = lambda *_args, **_kwargs: None
        self.observation_barrier_awaiter = lambda *_args, **_kwargs: None
        self.executor = lambda *_args, **_kwargs: None
        self.execute = lambda *_args, **_kwargs: None
        self.registry = {}
        self.real_input = False

    def close(self) -> None:
        self.calls.append(f"close:{self.name}")
        if self.close_raises:
            raise RuntimeError(f"synthetic close failure:{self.name}")

    def summary(self) -> dict[str, object]:
        self.calls.append(f"summary:{self.name}")
        if self.summary_raises:
            raise RuntimeError(f"synthetic summary failure:{self.name}")
        payload: dict[str, object] = {"name": self.name, "closed": not self.close_raises}
        if self.name in {"supervised", "generic"}:
            payload["input_clean"] = self.input_ok
            payload["terminal_input_release_confirmed"] = self.input_ok
        return payload


def _fake_actuation_runtime(
    *,
    generic: _FakeRuntime | None = None,
    supervised: _FakeRuntime | None = None,
) -> SimpleNamespace:
    # Phase15A predates DA1. Its cleanup contract is about the child runtime
    # participants, so adapt those fakes at the current canonical
    # DesktopActuationProduct boundary rather than teaching old fakes DA1/DA4
    # provider metadata that this historical test never intended to verify.
    return SimpleNamespace(
        generic_runtime=generic,
        atomic_runtime=None,
        supervised_runtime=supervised,
        goal_dispatch_executor=None,
        goal_dispatch_executor_real_input=False,
        input_executor=None,
        release_for_pause=lambda: True,
        summary=lambda: {
            "schema": "phase15a_historical_cleanup_actuation_fixture",
            "family_count": int(generic is not None) + int(supervised is not None),
        },
    )


@pytest.mark.parametrize(
    ("failed_name", "failure_phase"),
    [
        (name, phase)
        for name in ("controller", "supervised", "generic", "capture", "model")
        for phase in ("close", "summary")
    ],
)
def test_phase15a_cleanup_is_non_short_circuit_for_every_participant(
    monkeypatch: pytest.MonkeyPatch,
    failed_name: str,
    failure_phase: str,
) -> None:
    calls: list[str] = []

    def runtime(name: str) -> _FakeRuntime:
        return _FakeRuntime(
            name,
            calls,
            close_raises=name == failed_name and failure_phase == "close",
            summary_raises=name == failed_name and failure_phase == "summary",
        )

    model = runtime("model")
    capture = runtime("capture")
    generic = runtime("generic")
    supervised = runtime("supervised")
    controller = runtime("controller")

    import automation_studio.read_only_perception_product as perception_module
    import automation_studio.controller_product as controller_module
    import automation_studio.desktop_actuation_product as actuation_module

    # Canonical product execution now enters model/capture through one shared
    # read-only perception façade.  Patch that product boundary directly and
    # return the same child runtimes that terminal cleanup must close/report.
    monkeypatch.setattr(
        perception_module,
        "materialize_read_only_perception_product",
        lambda *_a, **_k: perception_module.ReadOnlyPerceptionProductRuntime(
            capture_runtime=capture,
            model_runtime=model,
        ),
    )
    # DA1 made DesktopActuationProduct the canonical host-owned materialization
    # boundary. Patch that boundary as one unit so the historical cleanup test
    # exercises the same generic/supervised child participants without depending
    # on newer actuation-provider metadata.
    monkeypatch.setattr(
        actuation_module,
        "materialize_desktop_actuation_product",
        lambda *_a, **_k: _fake_actuation_runtime(generic=generic, supervised=supervised),
    )
    monkeypatch.setattr(controller_module, "materialize_controller_product", lambda *_a, **_k: controller)

    observed: list[dict[str, object]] = []
    run = run_saved_blueprint_product(
        PROJECT,
        services=RuntimeServiceBundle(terminal_cleanup_observer=lambda receipt: observed.append(receipt)),
        max_steps=32,
        skip_wait=True,
    )

    receipt_name = {
        "controller": "controller",
        "supervised": "supervised_input",
        "generic": "generic_input",
        "capture": "capture",
        "model": "model",
    }[failed_name]
    assert run.result.ok is False
    assert run.result.error == "CANONICAL_TERMINAL_CLEANUP_INCOMPLETE"
    cleanup = run.service_diagnostics[CANONICAL_TERMINAL_CLEANUP_DIAGNOSTIC_KEY]
    assert cleanup["cleanup_complete"] is False
    assert cleanup["failed_participants"] == [receipt_name]
    assert observed and observed[-1]["cleanup_complete"] is False
    for name in ("controller", "supervised", "generic", "capture", "model"):
        assert f"close:{name}" in calls
        assert f"summary:{name}" in calls
    # The final model participant must still be attempted even when anything
    # earlier in the ordered cleanup chain fails.
    assert f"summary:model" in calls

    if failed_name in {"supervised", "generic"}:
        assert cleanup["terminal_input_release_confirmed"] is False



class _FailingReleaseInputService:
    def backend_spec(self, backend_id: str):
        from automation_studio.services.input_service import InputService
        return InputService().backend_spec(backend_id)

    def execute(self, request: object) -> InputResult:
        action = str(getattr(request, "action", "") or "")
        if action in {"key_up", "mouse_up"}:
            return InputResult(
                ok=False,
                action=action,
                backend=str(getattr(request, "backend", "") or "dry_run"),
                key=str(getattr(request, "key", "") or ""),
                button=str(getattr(request, "button", "") or ""),
                dry_run=True,
                safety_confirmed=False,
                real_input_enabled=False,
                error="synthetic release failure",
            )
        return InputResult(ok=True, action=action, backend="dry_run", dry_run=True, safety_confirmed=True)




def test_phase15a_generic_key_up_failure_preserves_physical_and_logical_uncertainty() -> None:
    driver = ProductSemanticInputDriver(
        profile=default_wasd_game_control_profile(),
        owner="phase15a-generic-release",
        input_service=_FailingReleaseInputService(),
        sleep_fn=lambda _seconds: None,
    )
    binding = driver.profile.resolve(SemanticControlAction.MOVE_LEFT)
    assert driver.ownership.key_down(driver.owner, binding.binding) is True
    driver._physical_keys_down.add(binding.binding)

    confirmed = driver._key_up(binding, binding.binding, reason="phase15a_test")

    assert confirmed is False
    assert driver.input_clean is False
    assert driver.unconfirmed_physical_keys == (binding.binding,)
    assert binding.binding in driver.ownership.held_keys
    assert driver.release_all("phase15a_terminal_retry") is False
    assert driver.unconfirmed_physical_keys == (binding.binding,)

def _supervised_policy() -> SupervisedDesktopIOPolicy:
    return SupervisedDesktopIOPolicy.from_dict(
        {
            "schema": "supervised_desktop_io_policy_resource_v0_1",
            "policy_id": "phase15a-release-policy",
            "mode": "supervised_broad_desktop_real",
            "capture_scope": "virtual_desktop",
            "allowed_actions": ["key_down", "key_up"],
            "allowed_coordinate_spaces": ["screen"],
            "max_actions": 10,
            "max_total_duration_ms": 10_000,
            "max_actions_per_second": 10,
            "max_action_burst": 2,
            "max_target_age_ms": 1500,
            "require_fresh_action_target": True,
            "require_operator_presence": True,
            "require_emergency_stop": True,
            "allow_human_takeover": True,
        }
    )


def test_phase15a_supervised_release_failure_preserves_uncertainty_instead_of_logical_clean() -> None:
    runtime = SupervisedDesktopInputRuntime(
        resource_id="phase15a-release",
        policy=_supervised_policy(),
        authorization=None,
        run_id="phase15a-release",
        real_input=False,
        input_service=_FailingReleaseInputService(),
        backend_id="dry_run",
        owner="supervised_desktop_io:phase15a-release",
        output_transport=OutputTransportResource(
            transport_id="transport:phase15a-release", backend_id="dry_run", settings={},
        ).to_compiled_dict(),
        now_ms=lambda: 1_000,
    )
    assert runtime.ownership.key_down(runtime.owner, "a") is True

    confirmed = runtime.release_all("phase15a_test")
    summary = runtime.summary()

    assert confirmed is False
    assert summary["terminal_input_release_confirmed"] is False
    assert summary["input_clean"] is False
    assert summary["held_keys"] == ["a"]
    assert summary["terminal_release_attempts"][-1]["confirmed"] is False


def test_phase15a_structured_compile_failure_releases_application_admission(tmp_path: Path) -> None:
    service = CanonicalApplicationRunService()
    failed = service.run(
        CanonicalApplicationRunRequest(
            project_path=tmp_path / "missing_phase15a.blueprint_v2.json",
            execution_mode="dry_run",
            requested_run_id="phase15a_compile_failure",
            skip_wait=True,
        )
    )

    assert failed.receipt.ok is False
    assert failed.receipt.phase == "compile"
    assert service.active_run_ids() == ()
    assert service.application_safety_snapshot()["state"] == "SAFE"

    succeeded = service.run(_request("phase15a_after_compile_failure"))
    assert succeeded.receipt.ok is True
    assert service.active_run_ids() == ()


def test_phase15a_application_quarantines_on_non_input_cleanup_uncertainty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    controller = _FakeRuntime("controller", calls, close_raises=True)

    import automation_studio.controller_product as controller_module

    monkeypatch.setattr(
        controller_module,
        "materialize_controller_product",
        lambda *_a, **_k: controller,
    )

    service = CanonicalApplicationRunService()
    outcome = service.run(_request("phase15a_cleanup_quarantine_a"))
    cleanup = outcome.service_diagnostics[CANONICAL_TERMINAL_CLEANUP_DIAGNOSTIC_KEY]

    assert cleanup["cleanup_complete"] is False
    assert cleanup["terminal_input_release_confirmed"] is True
    safety = service.application_safety_snapshot()
    assert safety["state"] == "QUARANTINED"
    assert safety["reason"] == "TERMINAL_CLEANUP_INCOMPLETE"
    assert service.active_run_ids() == ()

    with pytest.raises(CanonicalApplicationAdmissionError) as caught:
        service.reserve(_request("phase15a_cleanup_quarantine_b"))
    assert caught.value.code == APPLICATION_SAFETY_QUARANTINED


def test_phase15a_application_quarantines_on_unconfirmed_input_release(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    supervised = _FakeRuntime("supervised", calls, input_ok=False)

    import automation_studio.desktop_actuation_product as actuation_module

    # Patch the canonical DA1 host boundary. The old supervised module symbol
    # is no longer called directly by blueprint_runtime_product.
    monkeypatch.setattr(
        actuation_module,
        "materialize_desktop_actuation_product",
        lambda *_a, **_k: _fake_actuation_runtime(supervised=supervised),
    )

    service = CanonicalApplicationRunService()
    outcome = service.run(_request("phase15a_quarantine_a"))
    cleanup = outcome.service_diagnostics[CANONICAL_TERMINAL_CLEANUP_DIAGNOSTIC_KEY]

    assert cleanup["terminal_input_release_confirmed"] is False
    safety = service.application_safety_snapshot()
    assert safety["state"] == "QUARANTINED"
    assert safety["reason"] == "TERMINAL_INPUT_RELEASE_UNCONFIRMED"

    with pytest.raises(CanonicalApplicationAdmissionError) as caught:
        service.reserve(_request("phase15a_quarantine_b"))
    assert caught.value.code == APPLICATION_SAFETY_QUARANTINED
