"""The shipped S2 text configurations through canonical execution, recording I/O.

Only raw text observations and an editable buffer are simulated. Product owners
perform dispatch, causal verification, terminal cleanup and journal persistence.
"""
from pathlib import Path
import json

import pytest

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.services.input_service import DryRunInputBackend, InputService
from automation_studio.strategy_memory_repository import DurableStrategyRepository
from tests.ic5_fixtures import scene
from tests.test_s1_strategy_memory_product_loop import isolated_product_data


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples/s2_text_task_continuity"
REGRESSION_META = {
    "tiers": ("focused",), "area": "s2_text_live_blueprints", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True,
    "materializes_shared_artifact": False,
}


class _TextBuffer:
    def __init__(self, value="13579", cursor=4, condition="normal"):
        self.value, self.cursor, self.condition = value, cursor, condition
        self.frames, self.keys = 0, []

    def apply(self, request):
        if request.action not in {"key_down", "key_press"}:
            return
        self.keys.append(request.key)
        if request.key == "backspace":
            self.value = self.value[:self.cursor - 1] + self.value[self.cursor:]
            self.cursor -= 1
        elif request.key == "delete":
            self.value = self.value[:self.cursor] + self.value[self.cursor + 1:]
        else:
            raise AssertionError(request.key)

    def observe(self, phase="", **_):
        self.frames += 1
        observed = scene(False, frame=f"recording-text-{self.frames}")
        observed["perception"]["frame_manifest"]["device_generation"] = 1
        observed["text"] = {"display": {"value": self.value, "confidence": .99,
            "evidence_ids": [f"recording-text:{self.frames}"]}}
        if phase == "after_action" and self.condition == "unknown":
            observed["text"] = {}
        return {"ok": True, "scene_state": observed}


class _TextBackend(DryRunInputBackend):
    def __init__(self, world):
        self.world = world

    def execute(self, request):
        result = super().execute(request)
        self.world.apply(request)
        return result


def _run(tmp_path, world, source="text_two_step.blueprint_v2.json"):
    project = load_blueprint_v2(EXAMPLES / source)
    project.settings.update(real_input=False, dry_run=True)
    for resource in project.resources:
        if resource.resource_type == "output_transport":
            resource.value.update(backend_id="dry_run", settings={})
    path = tmp_path / source
    save_blueprint_v2(project, path)
    compiled = compile_saved_blueprint_product(path)
    assert compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    service = CanonicalApplicationRunService(
        strategy_memory_repository=DurableStrategyRepository(tmp_path / "memory.json"),
        post_p_environment_provider=lambda *_: {"schema": "desktop_operator_environment_v0_1",
            "environment_identity": "recording:text", "windows": [], "bindings": [], "resources": []})
    host = ResidentApplicationHost(application_service=service, journal_path=tmp_path / "journal.json",
        unresolved_work_path=tmp_path / "unresolved.json", window_target_profile_path=tmp_path / "target.json")
    inputs = InputService()
    inputs.register_backend(_TextBackend(world))
    try:
        outcome = host.run(CanonicalApplicationRunRequest(path, max_steps=160, skip_wait=True),
            services=RuntimeServiceBundle(scene_state_provider=world.observe,
                input_service=inputs, input_sleep_fn=lambda _: None))
        snapshot = host.task_continuity_snapshot(project_path=str(path))
        assert service.strategy_memory_context_snapshot()["revision"] == 0
        assert not outcome.result.strategy_episode_receipts
        assert not outcome.result.strategy_memory_commit_receipts
        (tmp_path / "recording-evidence.json").write_text(json.dumps({
            "evidence_level": "RECORDING_ONLY", "receipt": outcome.receipt.to_dict(),
            "keys": world.keys, "text": world.value, "continuity": snapshot}, indent=2), encoding="utf8")
    finally:
        host.shutdown()
    cleanup = outcome.receipt.to_dict()["terminal_cleanup_receipt"]
    assert cleanup["terminal_input_release_confirmed"]
    assert cleanup["cleanup_complete"]
    return outcome, snapshot


@pytest.mark.parametrize("name", ["text_two_step", "text_remaining_step"])
def test_live_config_compiles_and_guards_without_running(name):
    path = EXAMPLES / (name + ".blueprint_v2.json")
    compiled = compile_saved_blueprint_product(path)
    assert not guard_blueprint_file(path).issues
    assert not any(node.op.startswith("strategy_") for node in compiled.plan.nodes)
    assert len([n for n in compiled.plan.nodes if n.op == "scene_state_source"]) == 1


def test_two_step_configuration_keeps_two_causal_verified_receipts(tmp_path):
    world = _TextBuffer()
    outcome, snapshot = _run(tmp_path, world)
    assert outcome.receipt.ok, outcome.receipt
    assert world.keys == ["backspace", "delete"] and world.value == "135"
    run = snapshot["runs"][0]
    assert len(run["verified_steps"]) == 2
    assert not run["unknown_steps"] and not run["identity_blockers"]


def test_unknown_after_first_action_stops_before_second_action(tmp_path):
    world = _TextBuffer(condition="unknown")
    outcome, snapshot = _run(tmp_path, world)
    assert not outcome.receipt.ok
    assert world.keys == ["backspace"] and world.value == "1359"
    assert not snapshot["runs"][0]["verified_steps"]


def test_unrecognized_initial_text_never_dispatches(tmp_path):
    world = _TextBuffer(value="24680")
    outcome, _ = _run(tmp_path, world)
    assert not outcome.receipt.ok and not world.keys


def test_remaining_configuration_only_issues_remaining_action(tmp_path):
    world = _TextBuffer(value="1359", cursor=3)
    outcome, snapshot = _run(tmp_path, world, "text_remaining_step.blueprint_v2.json")
    assert outcome.receipt.ok, outcome.receipt
    assert world.keys == ["delete"] and world.value == "135"
    assert len(snapshot["runs"][0]["verified_steps"]) == 1
