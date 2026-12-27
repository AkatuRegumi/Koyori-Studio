"""S2: real canonical owners, recording I/O, and fresh OS processes.

The two worlds are a reversible panel and a numeric resource accumulator.
Fixtures supply observations/actions, never effect verdicts or run receipts.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
from automation_studio.game_control_profile import default_wasd_game_control_profile
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_run_journal import ABORTED_HOST_RESTART
from automation_studio.semantic_action_executor import SemanticActionExecutor
from automation_studio.semantic_real_toy_moveto_v4209 import SemanticInputDriver
from automation_studio.strategy_memory_repository import DurableStrategyRepository
from tests.ic5_fixtures import scene
from tests.test_s1_strategy_memory_product_loop import FAMILIES, _saved_task, isolated_product_data

ROOT = Path(__file__).resolve().parents[1]
REGRESSION_META = {"tiers": ("focused", "integration_closure"), "area": "s2_task_continuity",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def _task(folder, family):
    path = _saved_task(folder, family)
    project = load_blueprint_v2(path)
    nodes, edges = deepcopy(project.nodes), deepcopy(project.edges)
    for node in nodes:
        node.id += "_second"
        if node.id == "cycle_gate_second":
            node.params["max_dispatches"] = 2
        if node.id == "rules_source_second":
            for rule in node.params["value"]:
                rule["rule_id"] += ":second"
                candidate = rule["candidate"]
                candidate["dedupe_key"] += ":second"
                candidate["payload"]["verification"]["expected"] = False if family == "panel_open" else 5.0
    for edge in edges:
        edge.id += "_second"
        edge.src_node += "_second"
        edge.dst_node += "_second"
    bridge = deepcopy(next(edge for edge in project.edges if edge.kind == "exec" and edge.src_node == "start"))
    bridge.id = "continue_to_second_stage"
    bridge.src_node, bridge.dst_node = "complete_log", "rules_source_second"
    project.nodes.extend(nodes)
    project.edges.extend([*edges, bridge])
    save_blueprint_v2(project, path)
    return path


class _World:
    def __init__(self, folder, family, mode):
        self.folder, self.family, self.mode = Path(folder), family, mode
        self.field, self.value, _, _, _ = FAMILIES[family]
        self.actions, self.frames = [], 0
        if mode == "continue":
            prior = json.loads((self.folder / "world.json").read_text())
            self.value, self.actions = prior["value"], prior["actions"]

    def pulse(self, action, _duration):
        self.actions.append(action.value)
        if self.mode != "rejected":
            self.value = (not self.value) if self.family == "panel_open" else self.value + (1.5 if len(self.actions) == 1 else 2.5)
        self._log("input_completed")

    def _log(self, phase):
        (self.folder / "world.json").write_text(json.dumps({"phase": phase, "actions": self.actions,
            "value": self.value, "pid": os.getpid()}), encoding="utf-8")

    def observe(self, phase="", **_):
        if len(self.actions) == 1 and phase == "" and self.mode == "between":
            self._log("between")
            threading.Event().wait()
        if len(self.actions) == 2 and phase == "after_action" and self.mode == "during_after":
            self._log("during_after")
            threading.Event().wait()
        self.frames += 1
        observed = scene(False, frame=f"s2-recording-{self.frames}")
        observed["policy"] = {"enabled": True}
        parent, key = self.field.split(".")
        observed[parent] = {key: self.value}
        if len(self.actions) == 2 and phase == "after_action" and self.mode == "unknown":
            observed[parent].pop(key)
        return {"ok": True, "scene_state": observed}


def _host(folder):
    folder = Path(folder)
    service = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(folder / "memory.json"),
        post_p_environment_provider=lambda *_: {"schema": "desktop_operator_environment_v0_1",
            "environment_identity": "s2-recording", "windows": [], "bindings": [], "resources": []})
    return ResidentApplicationHost(application_service=service, journal_path=folder / "journal.json",
        unresolved_work_path=folder / "unresolved.json", window_target_profile_path=folder / "target.json")


def _execute(folder, path, family, mode="complete", host=None, task_id=""):
    owner = host or _host(folder)
    world = _World(folder, family, mode)
    profile = default_wasd_game_control_profile()
    driver = SemanticInputDriver(profile=profile, owner="s2-recording", real_input=False,
        sleep_fn=lambda _: None, after_pulse=world.pulse)
    executor = SemanticActionExecutor(profile=profile, input_sink=driver,
        scene_state_provider=world.observe, sleep_fn=lambda _: None)
    outcome = owner.run(CanonicalApplicationRunRequest(path, task_id=task_id or "task:" + family,
        goal_ref="goal:" + family, goal_revision="1", skip_wait=True, max_steps=180),
        services=RuntimeServiceBundle(scene_state_provider=world.observe, goal_dispatch_executor=executor))
    snapshot = owner.task_continuity_snapshot(task_id=task_id or "task:" + family, project_path=str(path), goal_revision="1")
    assert driver.input_clean
    owner.shutdown()
    return {"receipt": outcome.receipt.to_dict(), "continuity": snapshot, "actions": world.actions, "pid": os.getpid()}


def _fresh(folder, path, family, operation="inspect"):
    result = subprocess.run([sys.executable, "-m", "tests.test_s2_task_continuity", operation,
        str(folder), str(path), family], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=25)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("mode", ["complete", "unknown"])
def test_two_step_effect_receipts_survive_full_process_exit(tmp_path, family, mode):
    path = _task(tmp_path, family)
    first = _fresh(tmp_path, path, family, mode)
    assert len(first["actions"]) == 2
    run = first["continuity"]["runs"][0]
    assert len(run["verified_steps"]) == (2 if mode == "complete" else 1)
    assert len(run["unknown_steps"]) == (0 if mode == "complete" else 1)
    assert not run["identity_blockers"]
    assert run["run"]["cleanup_complete"] and run["run"]["terminal_input_release_confirmed"]
    second = _fresh(tmp_path, path, family)
    assert second["pid"] != first["pid"]
    continuity = second["continuity"]
    assert continuity["previous_host_epoch"] == first["continuity"]["current_host_epoch"]
    assert continuity["current_host_epoch"] != continuity["previous_host_epoch"]
    assert continuity["runs"][0]["run"] == run["run"]
    assert second["actions"] == first["actions"]  # Startup inspection sends nothing.
    if mode == "unknown":
        dispatch = next(step for step in run["run"]["steps"] if step.get("dispatch_receipt") and step["node_id"].endswith("_second"))
        semantic = dispatch["dispatch_receipt"]["payload"]["semantic_action_result"]
        assert semantic["input_ok"] and semantic["input_clean"]
        assert semantic["causal_verification"]["outcome"] == "UNKNOWN"
    else:
        assert first["receipt"]["ok"]


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("interruption", ["between", "during_after", "cancel", "stop"])
def test_interruption_preserves_verified_history_without_replaying_input(tmp_path, family, interruption):
    path = _task(tmp_path, family)
    mode = interruption if interruption in {"between", "during_after"} else "between"
    child = subprocess.Popen([sys.executable, "-m", "tests.test_s2_task_continuity", mode,
        str(tmp_path), str(path), family, interruption], cwd=ROOT,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            log = tmp_path / "world.json"
            try:
                recorded = json.loads(log.read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError):
                recorded = {}
            if recorded.get("phase") == mode or child.poll() is not None:
                break
            time.sleep(.01)
        if interruption in {"cancel", "stop"}:
            stdout, stderr = child.communicate(timeout=15)
            assert child.returncode == 0, stderr
            terminal = json.loads(stdout)["receipt"]
            assert terminal["run_state"] == ("cancelled" if interruption == "cancel" else "stopped")
            assert terminal["terminal_cleanup_receipt"]["terminal_input_release_confirmed"]
        else:
            assert recorded.get("phase") == mode
            child.kill()
            child.wait(timeout=5)
        original = json.loads((tmp_path / "world.json").read_text())
        recovered = _fresh(tmp_path, path, family)
        run = recovered["continuity"]["runs"][0]
        assert len(run["verified_steps"]) == 1
        if interruption in {"between", "during_after"}:
            assert run["unknown_steps"]  # Entered step is never completion evidence.
            assert run["run"]["terminal_reason"] == ABORTED_HOST_RESTART
        assert recovered["actions"] == original["actions"]
        assert len(original["actions"]) == (2 if mode == "during_after" else 1)
        assert not recovered["continuity"]["authorization_restored"]
        assert not recovered["continuity"]["input_ownership_restored"]
        owner = _host(tmp_path)
        drift = owner.task_continuity_snapshot(task_id="task:" + family, goal_revision="2")
        assert drift["runs"][0]["identity_blockers"] == ["GOAL_CHANGED"]
        project = load_blueprint_v2(path)
        project.name += " reviewed continuation"
        save_blueprint_v2(project, path)
        drift = owner.task_continuity_snapshot(task_id="task:" + family, project_path=str(path))
        assert drift["runs"][0]["identity_blockers"] == ["BLUEPRINT_CHANGED"]
        owner.shutdown()
        if interruption == "between":
            # User-reviewed normal Saved Blueprint starts only the remaining
            # stage. No old Runner cursor, variables or authorization are reused.
            project.entry_node = "rules_source_second"
            save_blueprint_v2(project, path)
            continued = _fresh(tmp_path, path, family, "continue")
            assert continued["receipt"]["ok"]
            assert len(continued["actions"]) == 2
            assert len(continued["continuity"]["runs"][-1]["verified_steps"]) == 1
            assert continued["receipt"]["run_id"] != run["run"]["run_id"]
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)


def test_durable_evidence_write_failure_stops_before_next_action_and_cleans_up(tmp_path, monkeypatch):
    from automation_studio.resident_run_journal import ResidentRunJournalRepository
    path = _task(tmp_path, "panel_open")
    original = ResidentRunJournalRepository.record_execution_evidence
    def fail(self, *, host_epoch, evidence):
        if evidence["event"] == "active_goal_dispatch_resolved":
            raise OSError("recording disk write refusal")
        return original(self, host_epoch=host_epoch, evidence=evidence)
    monkeypatch.setattr(ResidentRunJournalRepository, "record_execution_evidence", fail)
    result = _execute(tmp_path, path, "panel_open")
    assert len(result["actions"]) == 1
    assert not result["receipt"]["ok"]
    assert "recording disk write refusal" in result["receipt"]["error"]
    assert result["receipt"]["terminal_cleanup_receipt"]["terminal_input_release_confirmed"]
    run = result["continuity"]["runs"][0]
    assert not run["verified_steps"] and run["unknown_steps"]


@pytest.mark.parametrize("family", FAMILIES)
def test_causal_rejection_stays_distinct_from_unknown_after_restart(tmp_path, family):
    path = _saved_task(tmp_path, family)
    first = _fresh(tmp_path, path, family, "rejected")
    run = first["continuity"]["runs"][0]
    assert len(first["actions"]) == 1
    assert len(run["rejected_steps"]) == 1
    assert not run["verified_steps"] and not run["unknown_steps"]
    restored = _fresh(tmp_path, path, family)["continuity"]["runs"][0]
    assert restored["rejected_steps"] == run["rejected_steps"]


def test_existing_local_control_exposes_read_only_task_history_and_typed_identity(tmp_path):
    from automation_studio.resident_local_control import (ResidentLocalControlServer, ResidentLocalControlClient,
        CONTROL_TASK_CONTINUITY, _run_options)
    from automation_studio.resident_request_inbox import ResidentRequestInbox
    path = _task(tmp_path, "panel_open")
    result = _execute(tmp_path, path, "panel_open")
    owner = _host(tmp_path)
    inbox = ResidentRequestInbox(owner)
    server = ResidentLocalControlServer(owner, inbox, state_dir=tmp_path / "control",
        request_process_stop=lambda _: None, started_at_ms=int(time.time() * 1000))
    server.start()
    try:
        client = ResidentLocalControlClient(tmp_path / "control")
        response = client.request(CONTROL_TASK_CONTINUITY, {"task_id": "task:panel_open", "project_path": str(path)})
        assert response["ok"], response
        assert len(response["result"]["runs"][0]["verified_steps"]) == 2
        assert response["result"]["runs"][0]["run"]["run_id"] == result["receipt"]["run_id"]
        assert not response["result"]["runs"][0]["execution_authority"]
        cli = subprocess.run([sys.executable, "-m", "automation_studio.resident_local_control_cli",
            "--state-dir", str(tmp_path / "control"), "task-continuity", "--task-id", "task:panel_open"],
            cwd=ROOT, capture_output=True, encoding="utf-8", timeout=15)
        assert cli.returncode == 0, cli.stderr
        assert json.loads(cli.stdout)["result"]["runs"][0]["run"]["run_id"] == result["receipt"]["run_id"]
        options = _run_options({"task_id": "task:panel_open", "goal_ref": "goal:panel_open", "goal_revision": "2"})
        canonical = options.to_canonical_request(path)
        assert canonical.task_id == "task:panel_open" and canonical.goal_revision == "2"
        assert not canonical.operator_confirmed_real_input
    finally:
        server.close()
        owner.shutdown()


if __name__ == "__main__":
    operation, folder, path, family = sys.argv[1:5]
    if operation == "inspect":
        owner = _host(folder)
        result = {"pid": os.getpid(), "continuity": owner.task_continuity_snapshot(task_id="task:" + family,
            project_path=path, goal_revision="1"),
            "actions": json.loads((Path(folder) / "world.json").read_text())["actions"]}
        owner.shutdown()
    else:
        if len(sys.argv) > 5 and sys.argv[5] in {"cancel", "stop"}:
            # Cooperative sensor wait lets the real RunControl interrupt the run.
            original_observe = _World.observe
            def cancellable(self, phase="", **kwargs):
                if self.actions and phase == "":
                    self._log("between")
                    host.command(host.health().active_run_id, sys.argv[5], reason="s2_user_interruption")
                    return {"ok": True, "scene_state": scene(False, frame="cancel-boundary")}
                return original_observe(self, phase=phase, **kwargs)
            _World.observe = cancellable
            host = _host(folder)
            result = _execute(folder, path, family, "complete", host=host)
        else:
            result = _execute(folder, path, family, operation)
    print(json.dumps(result), flush=True)
