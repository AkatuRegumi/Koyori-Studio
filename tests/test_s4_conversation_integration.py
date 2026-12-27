"""Formal Resident owners with isolated observation/provider I/O; not Live evidence."""
from copy import deepcopy
from pathlib import Path
import time
from unittest.mock import patch

import pytest

from automation_studio.resident_environment_context import ResidentEnvironmentContext
from automation_studio.learned_capability_manifest import (
    build_promoted_learned_capability_manifest, compute_learned_capability_content_hash,
    learned_capability_revision_id, LearnedCapabilityManifest,
)
from tests.test_s4_grounded_action_preparation import setup, isolated_product_data
from tests.test_v4_473_0_p2s0_resident_learned_skill_dispatch import _register_skill
from tests.test_phase15e_resident_environment_observation_context import _FakeObservationRuntime

ROOT = Path(__file__).resolve().parents[1]
REGRESSION_META = {"tiers": ("focused", "brain_embodiment"), "area": "s4_conversation_integration",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",)}


@pytest.mark.parametrize("scenario", ("document", "desktop"))
def test_approved_library_change_reaches_brain_without_restart_or_republication(tmp_path, scenario):
    service, context, registry, _, family = setup(tmp_path, scenario)
    try:
        before = registry.snapshot(ensure_current=False)
        def approved(**kwargs):
            # Recording admission fixture, never approval of a user Library.
            data = build_promoted_learned_capability_manifest(**kwargs).to_dict()
            data["admission_state"] = "approved"
            data["content_hash"] = compute_learned_capability_content_hash(data)
            data["revision"] = learned_capability_revision_id(capability_id=kwargs["capability_id"],
                behavior_revision_id=kwargs["behavior_revision_id"], content_hash=data["content_hash"])
            return LearnedCapabilityManifest.from_dict(data)
        with patch("tests.test_v4_473_0_p2s0_resident_learned_skill_dispatch.build_promoted_learned_capability_manifest", approved):
            _register_skill(registry.library_repository, capability_id="capability.new." + family,
                display_name="New reviewed " + family, semantic_tag=family, message="inert skill")
        assert registry.snapshot(ensure_current=False)["source_library_revision"] == before["source_library_revision"]
        result = service.proposal(action="snapshot", include_scene=True, prepare_action=True)
        choices = [f for f in result["public_context"] if f["kind"] == "AVAILABLE_CAPABILITY"]
        assert any(f["payload"].get("capability_id") == "capability.new." + family for f in choices)
        assert registry.snapshot(ensure_current=False)["source_library_revision"] == registry.library_repository.load().state["revision"]
        assert not result["proposal"] and not service.session_id
    finally:
        service.close()


@pytest.mark.parametrize("scenario", ("document", "desktop"))
@pytest.mark.parametrize("mode", ("ON_DEMAND", "LOW_FREQUENCY"))
def test_idle_retains_original_history_but_fresh_request_still_reports_no_frame(tmp_path, scenario, mode):
    from tests.test_phase15e_resident_environment_observation_context import _wait_until
    service, context, _, _, family = setup(tmp_path, scenario)
    captured = time.monotonic()
    observed = int(captured * 1000)
    good = {"fresh": True, "observed_at_ms": observed, "expires_at_ms": observed + 1200,
        "facts": {} if scenario == "document" else {"menu_open": True},
        "text": {"primary": {"value": "Document alpha"}} if scenario == "document" else {},
        "perception": {"frame_manifest": {"frame_id": "frame-original", "captured_at_monotonic": captured,
            "materialization_id": scenario, "source_generation": 2, "backend_generation": 1, "device_generation": 1, "window_generation": 3}}}
    idle = {"fresh": True, "observed_at_ms": observed + 5000, "expires_at_ms": observed + 6200,
        "facts": {}, "text": {}, "perception": {"capture_idle": True,
            "capture_idle_reason": "capture_provider_no_new_frame", "frame_manifest": {}}}
    current = [good]
    class Runtime(_FakeObservationRuntime):
        @property
        def scene_state_provider(self):
            return lambda: {"ok": True, "scene_state": deepcopy(current[0])}
    env = ResidentEnvironmentContext(session_factory=lambda path, session_id: Runtime(session_id), minimum_low_frequency_interval_ms=20)
    env.configure(mode=mode, source_blueprint_path=ROOT / "examples/koyori_primary_window_wgc_ocr_observation.blueprint_v2.json", low_frequency_interval_ms=20)
    try:
        if mode == "ON_DEMAND":
            env.observe_once()
        else:
            _wait_until(lambda: env.snapshot().observation_count >= 1)
        prior = env.snapshot().to_dict()
        current[0] = idle
        if mode == "LOW_FREQUENCY":
            _wait_until(lambda: env.snapshot().last_observation_attempt.get("capture_idle") is True)
        attempt = env.observe_fresh_once()
        assert attempt.scene_state["perception"]["capture_idle"] is True
        assert not attempt.scene_state["perception"]["frame_manifest"]
        latest = env.snapshot().to_dict()
        assert latest["last_observation"] == good
        assert latest["last_observation_lineage"] == prior["last_observation_lineage"]
        assert latest["last_observation_attempt"]["capture_idle"] is True
        original = context.current
        def snapshot(**kwargs):
            value = original(**kwargs)
            value["sample"]["observation"] = env.snapshot().to_dict()["last_observation"]
            value["sample"]["environment"] = env.snapshot().to_dict()
            return value
        context.current = snapshot
        result = service.proposal(action="snapshot", include_scene=True, prepare_action=True)
        fact = next(f for f in result["public_context"] if f["ref"] == "resident.current-scene")
        assert fact["freshness"] == "STALE" and fact["payload"]["historical_only"]
        assert fact["payload"]["text"] == good["text"] and fact["payload"]["facts"] == good["facts"]
        assert fact["expires_at_ms"] - fact["observed_at_ms"] == 1200
        env.configure(mode=mode, source_blueprint_path=ROOT / "examples/koyori_primary_window_wgc_context.blueprint_v2.json")
        assert not env.snapshot().last_observation
    finally:
        env.close(); service.close()
