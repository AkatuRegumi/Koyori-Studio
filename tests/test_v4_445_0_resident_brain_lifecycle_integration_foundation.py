from __future__ import annotations

import ast
import json
from pathlib import Path
import time

from automation_studio.resident_brain_lifecycle import (
    DEFAULT_CONFIG_RELATIVE_PATH,
    LIFECYCLE_COMPLETED,
    LIFECYCLE_DISABLED,
    LIFECYCLE_STOPPED,
    ResidentBrainLifecycleConfig,
    ResidentBrainLifecycleService,
)
from automation_studio.resident_product_process import PROCESS_STOPPED, ResidentProductProcess


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tools" / "be2_brain_provider_worker_fixture.py"


class _ContextService:
    def __init__(self) -> None:
        self._count = 0

    def current(self, *, refresh_observation: bool = False):
        assert refresh_observation is False
        self._count += 1
        now = int(time.time() * 1000)
        return {
            "schema": "resident_context_ring_v0_1",
            "sample": {
                "schema": "resident_context_sample_v0_1",
                "sample_id": f"resident.context.v445.{self._count}",
                "sampled_at_ms": now,
                "projection": {
                    "schema": "resident_state_projection_v0_1",
                    "state": "IDLE",
                    "observation_mode": "ON_DEMAND",
                    "observation_count": self._count,
                    "revision_signature": f"v445-context-{self._count}",
                },
                "observation": {},
            },
        }


class _VisualContextService:
    def __init__(self) -> None:
        self.calls = 0

    def materialize_cognition_evidence(self):
        self.calls += 1
        monotonic_now = time.monotonic()
        observed_at_ms = int(monotonic_now * 1000)
        return {
            "ok": True,
            "reason": "COGNITION_EVIDENCE_READY",
            "scene_state": {
                "schema": "scene_state_v0_1",
                "fresh": True,
                "frame_id": f"frame.v445.{self.calls}",
                "observed_at_ms": observed_at_ms,
                "coordinate_space": "virtual_desktop",
                "perception": {
                    "frame_manifest": {
                        "captured_at_monotonic": monotonic_now,
                        "frame_id": f"frame.v445.{self.calls}",
                    }
                },
            },
            "artifacts": [],
            "execution_authority": False,
            "input_authority": False,
        }


def _registry(tmp_path: Path, *, sleep_ms: int = 0, mode: str = "resident_lifecycle_observe_then_complete") -> Path:
    path = tmp_path / "brain_provider_registry.json"
    path.write_text(
        json.dumps(
            {
                "schema": "brain_provider_registry_v0_1",
                "providers": [
                    {
                        "provider_id": "fixture.resident-lifecycle",
                        "model_id": "fixture.v445",
                        "worker_argv": ["{python}", str(FIXTURE)],
                        "settings": {
                            "mode": mode,
                            "summary_prefix": "V4.445 Resident lifecycle",
                            "sleep_ms": sleep_ms,
                        },
                        "network_scope": "NONE",
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return path


def _enabled_config(registry_path: Path, *, timeout_ms: int = 8_000) -> ResidentBrainLifecycleConfig:
    return ResidentBrainLifecycleConfig(
        enabled=True,
        provider_registry_path=str(registry_path),
        provider_id="fixture.resident-lifecycle",
        model_id="fixture.v445",
        provider_timeout_ms=timeout_ms,
        max_turns=4,
        max_elapsed_ms=30_000,
        turn_ttl_ms=15_000,
        observation_deadline_ms=5_000,
    )


def test_v445_default_product_config_materializes_disabled_owner_without_provider(tmp_path: Path) -> None:
    config = ResidentBrainLifecycleConfig.from_file(ROOT / DEFAULT_CONFIG_RELATIVE_PATH)
    assert config.enabled is False

    service = ResidentBrainLifecycleService(
        config=config,
        project_root=ROOT,
        context_service=_ContextService(),
        visual_context_service=_VisualContextService(),
    )
    service.start()
    health = service.health()
    assert health["state"] == LIFECYCLE_DISABLED
    assert health["normal_resident_product_owner"] is True
    assert health["validation_owned_lifetime"] is False
    assert health["runtime_plan_authority"] is False
    assert health["runner_authority"] is False
    assert health["input_authority"] is False
    assert health["hidden_scheduler_present"] is False


def test_v445_resident_owner_drives_observation_result_back_to_same_be4_task_next_turn(tmp_path: Path) -> None:
    visual = _VisualContextService()
    service = ResidentBrainLifecycleService(
        config=_enabled_config(_registry(tmp_path)),
        project_root=ROOT,
        context_service=_ContextService(),
        visual_context_service=visual,
    )

    service.start()
    assert service.wait(timeout_s=8.0) is True
    health = service.health()

    assert health["state"] == LIFECYCLE_COMPLETED
    assert health["last_error"] == ""
    assert health["turn_count"] == 2
    assert health["same_be4_session_across_turns"] is True
    assert health["next_brain_turn_after_observation"] is True
    assert health["observation_count"] == 1
    assert visual.calls == 1
    assert health["session"]["status"] == "COMPLETED"
    assert health["session"]["turns_started"] == 2
    assert health["session"]["turns_committed"] == 2
    assert health["last_observation_result"]["ok"] is True
    assert health["last_observation_result"]["status"] == "OBSERVED"
    assert health["provider"]["started_count"] == 2
    assert health["provider"]["completed_count"] == 2
    assert health["provider"]["active_worker_count"] == 0
    assert health["active_perception"]["owner_invocation_count"] == 1
    assert health["normal_resident_product_owner"] is True
    assert health["validation_owned_lifetime"] is False
    assert health["runtime_plan_authority"] is False
    assert health["runner_authority"] is False
    assert health["input_authority"] is False
    assert health["tool_dispatch_authority"] is False
    assert health["memory_write_authority"] is False
    assert health["network_authority"] is False
    assert service.close(timeout_s=1.0) is True



def test_v445_legal_provider_no_action_pauses_without_be3_failure_and_projects_semantics(tmp_path: Path) -> None:
    service = ResidentBrainLifecycleService(
        config=_enabled_config(_registry(tmp_path, mode="no_action")),
        project_root=ROOT,
        context_service=_ContextService(),
        visual_context_service=_VisualContextService(),
    )

    service.start()
    assert service.wait(timeout_s=8.0) is True
    health = service.health()

    assert health["state"] == "PAUSED"
    assert health["last_error"] == ""
    assert health["provider_status"] == "COMPLETED"
    assert health["last_provider_response"]["disposition"] == "NO_ACTION"
    assert health["last_provider_response"]["intent_kind"] == ""
    assert health["last_provider_response"]["error_code"] == ""
    assert health["last_provider_response"]["summary"]
    assert health["session"]["status"] == "PAUSED"
    assert health["session"]["turns_started"] == 1
    assert health["session"]["turns_committed"] == 0
    assert health["last_route_intent"] == ""
    assert health["runtime_plan_authority"] is False
    assert health["runner_authority"] is False
    assert health["input_authority"] is False
    assert service.close(timeout_s=1.0) is True

def test_v445_resident_shutdown_cancels_active_provider_worker_and_leaves_no_worker(tmp_path: Path) -> None:
    service = ResidentBrainLifecycleService(
        config=_enabled_config(_registry(tmp_path, sleep_ms=5_000), timeout_ms=10_000),
        project_root=ROOT,
        context_service=_ContextService(),
        visual_context_service=_VisualContextService(),
    )
    service.start()

    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and service.health()["provider"].get("active_worker_count", 0) < 1:
        time.sleep(0.02)
    assert service.health()["provider"]["active_worker_count"] == 1

    started = time.monotonic()
    assert service.close(timeout_s=2.0) is True
    elapsed = time.monotonic() - started
    health = service.health()
    assert elapsed < 2.5
    assert health["state"] == LIFECYCLE_STOPPED
    assert health["provider"]["active_worker_count"] == 0
    assert health["worker_thread_alive"] is False
    assert health["session"]["status"] == "CANCELLED"


def test_v445_resident_product_status_projects_product_owned_brain_lifecycle(tmp_path: Path) -> None:
    process = ResidentProductProcess(state_dir=tmp_path / "resident")
    service = ResidentBrainLifecycleService(
        config=ResidentBrainLifecycleConfig(),
        project_root=ROOT,
        context_service=_ContextService(),
        visual_context_service=_VisualContextService(),
    )
    process._resident_brain_lifecycle = service  # focused composition seam
    payload = process._status_payload(state=PROCESS_STOPPED, reason="focused")
    assert payload["resident_brain_lifecycle"]["state"] == LIFECYCLE_DISABLED
    assert payload["resident_brain_lifecycle_materialized"] is True
    assert payload["resident_brain_lifecycle_product_owned"] is True
    assert payload["resident_brain_lifecycle_validation_owned"] is False
    assert payload["resident_brain_lifecycle_second_runtime"] is False
    assert payload["resident_brain_lifecycle_second_runner"] is False


def test_v445_source_has_no_second_runtime_runner_or_direct_body_authority() -> None:
    source_path = ROOT / "automation_studio" / "resident_brain_lifecycle.py"
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)

    forbidden_prefixes = (
        "automation_studio.runtime_plan.runner",
        "automation_studio.blueprint_runtime_product",
        "automation_studio.services.input_service",
        "automation_studio.desktop_actuation_product",
        "automation_studio.output_transport",
        "automation_studio.external_integration_host",
    )
    assert not any(name.startswith(forbidden_prefixes) for name in imported)
    assert "BrainRunner" not in source
    assert "AgentRuntime" not in source
    assert "ToolRunner" not in source
    assert "validation_owned_lifetime\": False" in source


def test_v445_validation_launches_normal_product_entry_instead_of_constructing_be_ec_topology() -> None:
    source = (ROOT / "tools" / "resident_brain_lifecycle_integration_foundation_validation.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    forbidden = {
        "automation_studio.brain_provider_host",
        "automation_studio.brain_task_session",
        "automation_studio.brain_active_perception",
        "automation_studio.brain_intent_admission_routing",
        "automation_studio.brain_context_projection",
    }
    assert not imported.intersection(forbidden)
    assert "automation_studio.resident_product_process" in source
    assert '"validation_constructed_brain_topology": False' in source
    assert '"validation_kept_brain_alive": False' in source
