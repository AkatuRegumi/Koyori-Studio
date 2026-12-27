from automation_studio.framebus_capture_service_shadow_preflight import (
    CaptureServiceShadowEnvelope,
    ExistingCaptureServiceShadowPreflight,
    run_framebus_capture_service_shadow_preflight,
    validate_framebus_capture_service_shadow_preflight,
)
from automation_studio.framebus_real_service_adapter_dryrun import default_service_adapter_requests


def test_capture_service_shadow_preflight_accepts_default_envelopes():
    payload = run_framebus_capture_service_shadow_preflight(self_test=True, frames=5)
    ok, errors = validate_framebus_capture_service_shadow_preflight(payload)
    assert ok, errors
    assert payload["preflight_stats"]["checked"] == 4
    assert payload["preflight_stats"]["accepted"] == 4
    assert payload["preflight_stats"]["rejected"] == 0
    assert payload["adapter_payload_summary"]["service_stats"]["fallback_legacy_requests"] == 0


def test_capture_service_shadow_preflight_rejects_unsafe_envelope():
    request = default_service_adapter_requests()[0]
    envelope = CaptureServiceShadowEnvelope.from_service_request(request)
    unsafe = CaptureServiceShadowEnvelope(
        request_id=envelope.request_id,
        existing_surface=envelope.existing_surface,
        legacy_service_entrypoint=envelope.legacy_service_entrypoint,
        request_kind=envelope.request_kind,
        resource_ref=envelope.resource_ref,
        roi=envelope.roi,
        resize_to=envelope.resize_to,
        coordinate_space="window",
        allow_real_capture=True,
    )
    preflight = ExistingCaptureServiceShadowPreflight((unsafe,))
    result = preflight.run()[0]
    assert result.accepted is False
    assert result.route == "blocked_before_route"
    assert "coordinate_space_not_screen" in result.reason
    assert "allow_real_capture_must_be_false" in result.reason


def test_capture_service_shadow_preflight_negative_frame_checks_are_fail_closed():
    payload = run_framebus_capture_service_shadow_preflight(self_test=True, frames=3, max_age_ms=10.0)
    negative = payload["negative_preflight_checks"]
    assert negative["expired_latest_is_none"] is True
    assert negative["backend_generation_mismatch_rejected"]["accepted"] is False
    assert negative["coordinate_space_mismatch_rejected"]["accepted"] is False


def test_capture_service_shadow_preflight_preserves_safety_flags():
    payload = run_framebus_capture_service_shadow_preflight(self_test=True, frames=2)
    for key in [
        "real_capture_allowed",
        "real_capture_performed",
        "real_input",
        "continuous_real_input",
        "ordinary_runner_integration",
        "live_window_required",
        "ready_for_live_dispatch",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ]:
        assert payload[key] is False
