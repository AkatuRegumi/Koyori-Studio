import ast
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from shutil import copyfile
from time import monotonic, sleep
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from automation_studio.external_integration import EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE, ExternalInvocationRequest
from automation_studio.external_integration_host import (
    BoundedExternalIntegrationHost, ExternalCapabilityPolicyRule, parse_standard_mcp_servers_json,
)
from automation_studio.activity_ledger import ActivityLedgerService, file_sha256
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.computer_use_action import ComputerUsePolicy, DesktopAction, compose_verified_desktop_blueprint
from automation_studio.deterministic_desktop_operator import DeterministicTargetResolutionService
from automation_studio.external_computer_use_grant import (
    create_external_computer_use_grant, revoke_external_computer_use_grant, save_external_computer_use_grant,
)
from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway, KoyoriMcpGatewayError, koyori_mcp_server_client_config
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetEntry, KoyoriProjectAssetIndexStore, KoyoriProjectAssetLocator, KoyoriProjectStableIdentity,
)
from automation_studio.koyori_project_manifest import load_koyori_project_manifest
from automation_studio.nodes import default_registry
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_local_control import (
    CONTROL_HEALTH, CONTROL_SAFETY_STATUS, ResidentLocalControlServer,
)
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.services.input_service import InputRequest
from automation_studio.ui_qt.dialogs.mcp_registry_dialog import McpRegistryDialog
from dev_harness.recorded_desktop import CrossAppDesktop
from tests.test_blueprint_debug_navigation import app
from tests.test_l2_replay_verification_and_l1_checks import _paint_frames, _save_blueprint


ROOT = Path(__file__).resolve().parents[1]
TOOLS = (
    "koyori_status", "koyori_list_blueprints", "koyori_validate_blueprint",
    "koyori_read_blueprint", "koyori_propose_blueprint_patch", "koyori_get_patch_status",
    "koyori_read_stage_context", "koyori_propose_outline_stage_fill",
    "koyori_run_l2_replay", "koyori_inspect_recent_runs", "koyori_query_learned_capabilities",
    "koyori_computer_use_status", "koyori_computer_use_start", "koyori_computer_use_observe",
    "koyori_computer_use_act", "koyori_computer_use_stop",
    "koyori_authoring_guide", "koyori_query_authoring_catalog",
    "koyori_draft_capability_plan",
    "koyori_propose_new_blueprint", "koyori_export_computer_use_blueprint",
    "koyori_propose_composed_blueprint",
    "koyori_crop_observation_template",
    "koyori_run_saved_blueprint", "koyori_get_run_status", "koyori_stop_run", "koyori_query_evidence_summary",
    "koyori_diagnose_run_repair",
    "koyori_plan_autonomous_goal", "koyori_evaluate_belief_scouting",
    "koyori_propose_observation_environment", "koyori_query_practice_permissions",
    "koyori_start_supervised_goal", "koyori_get_practice_status", "koyori_get_task_agenda_status", "koyori_stop_practice_session",
)


def _write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_gateway_core_has_no_mcp_sdk_import():
    tree = ast.parse((ROOT / "automation_studio" / "koyori_mcp_gateway.py").read_text(encoding="utf-8"))
    modules = [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    modules.extend(node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module)
    assert not any(name == "mcp" or name.startswith("mcp.") for name in modules)


def test_gateway_checks_direct_and_nested_paths_before_compiler_or_replay(tmp_path):
    workspace = tmp_path / "workspace"
    examples = workspace / "examples"
    examples.mkdir(parents=True)
    private = tmp_path / "private"
    private.mkdir()
    blueprint = _save_blueprint(examples)
    outside = private / blueprint.name
    copyfile(blueprint, outside)
    gateway = KoyoriMcpGateway(workspace)
    with pytest.raises(KoyoriMcpGatewayError, match="MCP_PATH_OUTSIDE_ALLOWED_ROOTS"):
        gateway.koyori_validate_blueprint(str(outside))
    with pytest.raises(KoyoriMcpGatewayError, match="MCP_PATH_OUTSIDE_ALLOWED_ROOTS"):
        gateway.koyori_validate_blueprint("examples/../examples/scene.blueprint_v2.json")
    with pytest.raises(KoyoriMcpGatewayError, match="MCP_PATH_OUTSIDE_ALLOWED_ROOTS"):
        gateway.koyori_run_l2_replay(str(blueprint), str(private))
    with pytest.raises(KoyoriMcpGatewayError, match="MCP_PATH_OUTSIDE_ALLOWED_ROOTS"):
        gateway.koyori_run_l2_replay(str(blueprint), str(examples), variants_path=str(private / "variants.json"))
    payload = json.loads(blueprint.read_text(encoding="utf-8"))
    template = next(node for node in payload["nodes"] if node["id"] == "template")
    template["params"]["path"] = str(private / "secret.png")
    _write_json(blueprint, payload)
    with pytest.raises(KoyoriMcpGatewayError, match="MCP_PATH_OUTSIDE_ALLOWED_ROOTS"):
        gateway.koyori_validate_blueprint(str(blueprint))
    assert not (workspace / "runs").exists()
    assert not (workspace / "resident_state").exists()
    assert KoyoriMcpGateway(workspace, allowed_roots=[private]).koyori_validate_blueprint(str(outside))["ok"]


def test_gateway_uses_read_only_project_home_resident_and_learned_catalog(tmp_path, monkeypatch):
    requests = []

    class Resident:
        def request(self, operation):
            requests.append(operation)
            return {"ok": True, "result": {"status": "QUARANTINED", "quarantined": True, "token": "secret"}}

    root = tmp_path / "workspace"
    home = KoyoriProjectHomeStore(root / "home")
    recent = home.create_project(tmp_path / "recent", display_name="已登记项目")
    recent_blueprint = _save_blueprint(Path(recent.project_root))
    home_bytes = home.path.read_bytes()
    gateway = KoyoriMcpGateway(root, project_home_store=home, resident_client_factory=Resident)
    status = gateway.koyori_status()
    assert requests == [CONTROL_HEALTH, CONTROL_SAFETY_STATUS]
    assert status["resident_reachable"] and status["safety"]["quarantined"]
    assert status["recent_projects"][0]["display_name"] == "已登记项目"
    assert "secret" not in json.dumps(status)
    assert gateway.koyori_validate_blueprint(str(recent_blueprint))["ok"]
    assert home.path.read_bytes() == home_bytes

    metadata_path = tmp_path / "registry.json"
    _write_json(metadata_path, {})

    class ReadOnlyRegistry:
        path = metadata_path
        root = tmp_path

        def synchronize(self, *, persist):
            assert not persist
            return {"entries": [
                {"capability_id": "adventure.pickup", "revision": "r1", "intent_family": "navigation",
                 "description": "Pick up the nearest item", "semantic_tokens": ["loot"],
                 "display_name": "Nearest item", "applicability": {"genre": "adventure"},
                 "semantic_tags": ["loot"], "side_effect_policy": "USER_VISIBLE",
                 "manifest_relative_path": "manifest.json",
                 "admission_state": "approved", "provenance": {"api_key": "unsafe"}},
            ]}

    monkeypatch.setattr("automation_studio.koyori_mcp_gateway.create_default_learned_capability_registry_repository",
                        ReadOnlyRegistry)
    monkeypatch.setattr("automation_studio.koyori_mcp_gateway.load_learned_capability_manifest",
                        lambda _: SimpleNamespace(typed_inputs=[], typed_outputs=[]))
    assert gateway.koyori_query_learned_capabilities("loot") == {
        "ok": True, "available": True, "capabilities": [{
            "capability_id": "adventure.pickup", "revision": "r1", "intent_family": "navigation",
            "summary": "Pick up the nearest item", "trust_status": "approved",
            "display_name": "Nearest item", "applicability": {"genre": "adventure"},
            "semantic_tags": ["loot"], "side_effect_policy": "USER_VISIBLE", "typed_inputs": [], "typed_outputs": [],
        }],
    }


def test_authoring_catalog_uses_registry_and_protected_resource_refs(tmp_path):
    home = KoyoriProjectHomeStore(tmp_path / "home")
    entry = home.create_project(tmp_path / "project", display_name="Catalog reference")
    examples = Path(entry.project_root)
    asset_index = KoyoriProjectAssetIndexStore(load_koyori_project_manifest(entry.manifest_path))
    if not asset_index.path.exists():
        asset_index.create()
    asset_index.add_asset(KoyoriProjectAssetEntry(
        asset_id="asset.door_anchor", asset_kind="visual_anchor", ownership="internal",
        stable_identity=KoyoriProjectStableIdentity("visual_anchor", {"anchor_id": "door_anchor"}),
        locator=KoyoriProjectAssetLocator("internal", relative_path="Assets/door.png"),
        fingerprint={"sha256": "sha256:" + "1" * 64}, authority="project_visual_anchor",
        display_name="Door anchor",
    ), expected_revision=0)
    asset_bytes = asset_index.path.read_bytes()
    path = _save_blueprint(examples)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["resources"].extend([
        {"id": "search", "resource_type": "region", "name": "search",
         "value": {"x": 1, "y": 2, "width": 32, "height": 64, "space": "window_client"}},
        {"id": "entity", "resource_type": "scene_entity", "name": "player",
         "value": {"anchor": "bottom_center", "offset_y": 7, "credential": "secret"}},
    ])
    payload["nodes"].append({"id": "observe", "spec": "orchestrator.scene_state_source",
                             "params": {"perception_profile": {"coordinate_space": "window_client", "observers": [
                                 {"observer_id": "door", "observer_type": "rgb_region_coverage"},
                             ]}}})
    _write_json(path, payload)
    gateway = KoyoriMcpGateway(tmp_path, project_home_store=home)
    catalog = gateway.koyori_query_authoring_catalog(blueprint_path=str(path), limit=100)
    assert catalog["input_backends"] == catalog["output_backends"]
    assert any(row["backend_id"] == "foreground_pyautogui" for row in catalog["input_backends"])
    assert any(row["provider_id"] == "wgc_window" for row in catalog["capture_backends"])
    assert any(row["observer_type"] == "rgb_patch_template" for row in catalog["observers"])
    node, = gateway.koyori_query_authoring_catalog("input.key_press", "nodes")["nodes"]
    assert any(item["name"] == "duration" for item in node["params"])
    assert any(item["name"] == "exec_in" for item in node["ports"])
    resources = {row["resource_id"]: row for row in catalog["resources"]}
    assert resources["search"]["space"] == "window_client"
    assert resources["observe"]["observers"][0]["observer_type"] == "rgb_region_coverage"
    assert not Path(resources["template"]["asset_ref"]["relative_path"]).is_absolute()
    assert any(row.get("resource_id") == "entity" and row["anchor"] == "bottom_center" for row in catalog["anchors"])
    assert any(row.get("resource_id") == "asset.door_anchor" for row in catalog["anchors"])
    assert asset_index.path.read_bytes() == asset_bytes
    assert "secret" not in json.dumps(catalog)
    next(node for node in payload["nodes"] if node["id"] == "template")["params"]["path"] = "../private.png"
    _write_json(path, payload)
    with pytest.raises(KoyoriMcpGatewayError, match="MCP_PATH_OUTSIDE_ALLOWED_ROOTS"):
        gateway.koyori_query_authoring_catalog(blueprint_path=str(path))


def test_saved_trial_runs_through_resident_and_projects_safety_and_evidence(tmp_path, monkeypatch):
    path = tmp_path / "examples" / "trial.blueprint_v2.json"
    project = BlueprintV2Project("Trial", "start", nodes=[
        BlueprintV2Node("start", "core.start"),
        BlueprintV2Node("wait", "core.wait", params={"seconds": 20}),
    ], edges=[BlueprintV2Edge("start_wait", "exec", "start", "success", "wait", "exec_in")])
    save_blueprint_v2(project, path)
    state = tmp_path / "resident"
    ledger = ActivityLedgerService(state / "activity_ledger")
    application = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=application, activity_ledger_service=ledger)
    inbox = ResidentRequestInbox(host)
    server = ResidentLocalControlServer(host, inbox, state_dir=state, request_process_stop=lambda _reason: None,
                                        started_at_ms=1, activity_ledger_service=ledger)
    gateway = KoyoriMcpGateway(tmp_path, resident_state_dir=state,
                              computer_use_application=CanonicalApplicationRunService())
    server.start()
    try:
        assert not ledger.root.exists()
        empty = gateway.koyori_query_evidence_summary()
        assert empty["ok"] and empty["records"] == [] and not ledger.root.exists()
        with pytest.raises(KoyoriMcpGatewayError, match="EXTERNAL_COMPUTER_USE_NOT_AUTHORIZED"):
            gateway.koyori_run_saved_blueprint(str(path))
        grant = create_external_computer_use_grant(any_visible_window=True, confirmed_real_input=False)
        save_external_computer_use_grant(state, grant)
        with pytest.raises(KoyoriMcpGatewayError, match="COMPUTER_USE_REAL_INPUT_NOT_CONFIRMED"):
            gateway.koyori_run_saved_blueprint(str(path), dry_run=False)
        with pytest.raises(KoyoriMcpGatewayError, match="MCP_BLUEPRINT_FILE_REQUIRED"):
            gateway.koyori_run_saved_blueprint("examples/missing.blueprint_v2.json")
        with pytest.raises(KoyoriMcpGatewayError, match="MCP_PATH_OUTSIDE_ALLOWED_ROOTS"):
            gateway.koyori_run_saved_blueprint(str(tmp_path / "outside.blueprint_v2.json"))
        accepted = gateway.koyori_run_saved_blueprint(str(path))
        assert accepted["ok"] and accepted["dry_run"] and not accepted["real_input_authorized"], accepted
        run_id = accepted["run_id"]
        assert gateway.koyori_get_run_status(run_id)["run_id"] == run_id
        revoke_external_computer_use_grant(state)
        assert gateway.koyori_stop_run(run_id, command="cancel")["ok"]
        deadline = monotonic() + 5
        run = gateway.koyori_get_run_status(run_id)
        while (not run["terminal"] or host.health().run_thread_alive) and monotonic() < deadline:
            sleep(.025)
            run = gateway.koyori_get_run_status(run_id)
        assert run["terminal"] and run["receipt"]["unique_runner"] is True, run
        before = ledger.repository.path.read_bytes()
        evidence = gateway.koyori_query_evidence_summary(scope=run_id, limit=1)
        assert len(evidence["records"]) == 1 and evidence["strategy_memory"]["episode_count"] == 0
        assert not evidence["strategy_memory_mutated"] and ledger.repository.path.read_bytes() == before

        desktop = CrossAppDesktop(monkeypatch)
        desktop.foreground = 101
        monkeypatch.setattr("automation_studio.services.window_service.WindowService", lambda: desktop)
        monkeypatch.setattr("automation_studio.runtime_plan.headless_screen_capture.ScreenMssHeadlessCaptureProvider",
                            lambda: desktop.screen)
        live_grant = create_external_computer_use_grant(
            window_rules=[{"process": "ApplicationFrameHost.exe", "hwnd": 101}],
            monitor_index=1, confirmed_real_input=True,
        )
        save_external_computer_use_grant(state, live_grant)
        prepared = server._external_trial_request({"project_path": str(path), "external_trial": {
            "grant_id": live_grant.grant_id, "sha256": file_sha256(path), "dry_run": False,
        }})
        prepared.execution_admission_check()
        assert prepared.run.operator_confirmed_real_input and prepared.run.human_takeover_priority
        assert prepared.player1_activity_takeover_required
        assert not prepared.strategy_memory_commit_authorized
        assert prepared.desktop_handoff_window_check and prepared.input_dispatch_admission_check
        assert prepared.input_dispatch_admission_check(InputRequest("key_press", hwnd=101, key="left"), 0)["admitted"]
        assert not prepared.input_dispatch_admission_check(InputRequest(
            "mouse_drag", hwnd=101, x=110, y=100, metadata={"to_xy": {"x": 600, "y": 200}},
        ), 0)["admitted"]
        assert prepared.desktop_handoff_window_check(desktop.windows[202]) == "COMPUTER_USE_WINDOW_NOT_ALLOWED"
        revoke_external_computer_use_grant(state)
        with pytest.raises(ValueError, match="EXTERNAL_COMPUTER_USE_GRANT_REVOKED"):
            prepared.execution_admission_check()

        gateway._cu_application.quarantine_application(reason="TERMINAL_INPUT_RELEASE_UNCONFIRMED", run_id="run_local")
        application.quarantine_application(reason="TERMINAL_INPUT_RELEASE_UNCONFIRMED", run_id="run_resident")
        for status in (gateway.koyori_status(), gateway.koyori_computer_use_status()):
            assert status["safety_status"]["local"]["blocked_run_id"] == "run_local"
            resident = status["safety_status"]["resident"]
            assert resident["blocked_run_id"] == "run_resident" and resident["manual_recovery_required"]
            assert resident["reason"] == "TERMINAL_INPUT_RELEASE_UNCONFIRMED"
    finally:
        gateway.close()
        server.close()
        host.shutdown()

@pytest.mark.parametrize(("failure", "code", "detail"), [
    ("missing", "DESKTOP_OPERATOR_TARGET_NOT_RESOLVED", "window_rebind=window_rebind_not_found"),
    ("ambiguous", "DESKTOP_OPERATOR_TARGET_AMBIGUOUS", "window_rebind=window_rebind_ambiguous"),
    ("exception", "DESKTOP_OPERATOR_RESOLVER_EXCEPTION", "[path redacted]"),
])
def test_saved_trial_status_reports_failed_resolve_node(tmp_path, monkeypatch, failure, code, detail):
    desktop = CrossAppDesktop(monkeypatch)
    monkeypatch.setattr("automation_studio.services.window_service.WindowService", lambda: desktop)
    path = tmp_path / "examples" / "missing_window.blueprint_v2.json"
    window = desktop.windows[202]
    if failure == "ambiguous":
        desktop.windows[303] = replace(window, hwnd=303)
    elif failure == "missing":
        window = replace(window, title="Window absent from replay desktop")
    project = compose_verified_desktop_blueprint(
        [DesktopAction("focus_window", window, {})],
        ComputerUsePolicy((), any_visible_window=True, confirmed_real_input=True),
    )
    save_blueprint_v2(project, path)
    if failure == "exception":
        def fail_with_path(*_args, **_kwargs):
            raise OSError(f"could not read {tmp_path / 'private settings.json'}")

        monkeypatch.setattr(DeterministicTargetResolutionService, "resolve", fail_with_path)

    host = ResidentApplicationHost()
    state = tmp_path / "resident"
    server = ResidentLocalControlServer(host, ResidentRequestInbox(host), state_dir=state,
                                        request_process_stop=lambda _reason: None, started_at_ms=1)
    gateway = KoyoriMcpGateway(tmp_path, resident_state_dir=state)
    save_external_computer_use_grant(state, create_external_computer_use_grant(any_visible_window=True))
    server.start()
    try:
        submitted = gateway.koyori_run_saved_blueprint(str(path))
        assert submitted["ok"], submitted
        run_id = submitted["run_id"]
        deadline = monotonic() + 5
        run = gateway.koyori_get_run_status(run_id)
        while not run["terminal"] and monotonic() < deadline:
            sleep(.025)
            run = gateway.koyori_get_run_status(run_id)
        assert run["terminal"] and run["state"] == "FAILED", run
        assert run["execution_completed"] is False and run["effect_verdict"] == "UNVERIFIED"
        result = run["result"]
        assert result["ok"] is False and result["visited_count"] == result["trace_count"] == 3
        assert isinstance(result["run_elapsed_ms"], int) and "step_001_resolve" in result["error"]
        receipt = run["receipt"]
        assert receipt["ok"] is False and receipt["unique_runner"] and receipt["error"] == result["error"]
        assert receipt["failure_provenance"] == {
            "node_id": "step_001_resolve", "node_op": "desktop_resolve_target", "kind": "ROUTE_TERMINATED",
            "source_port": "failure", "reason": result["error"],
            "node_error_code": code, "node_detail": detail,
        }
        canonical_receipt = dict(host.snapshot(run_id).receipt_summary)
        assert dict(canonical_receipt["failure_provenance"])["node_detail"] == detail
        verification = dict(canonical_receipt["semantic_verification"])
        assert run["semantic_verification"] == {key: verification[key] for key in ("state", "reason", "goal_id")}
        assert run["semantic_verification"]["state"] == "UNVERIFIED"
        assert "private settings.json" not in json.dumps(run)
    finally:
        gateway.close()
        server.close()
        host.shutdown()


def test_real_stdio_mcp_client_discovers_and_invokes_all_gateway_tools(tmp_path):
    workspace = tmp_path / "workspace"
    runs = workspace / "runs"
    runs.mkdir(parents=True)
    blueprint = _save_blueprint(runs)
    frames = _paint_frames(runs, "frames", present=True)
    variants = runs / "variants.json"
    _write_json(variants, {"variants": [{"id": "strict", "node_params": {"probe": {"threshold": 1.0}}}]})
    config_dir = workspace / "config"
    config_dir.mkdir()
    copyfile(ROOT / "config" / "resident_brain_provider_registry.json", config_dir / "resident_brain_provider_registry.json")
    (runs / ".ignored.blueprint_v2.json").write_text("ignored", encoding="utf-8")
    _write_json(runs / "latest" / "canonical_runs" / "run_test" / "canonical_run_evidence.json", {
        "receipt": {"ok": True, "run_state": "completed", "terminal_cleanup_receipt": {
            "cleanup_complete": True, "terminal_input_release_confirmed": True,
        }},
        "result": {"visited": ["move", "move", "door_seen"], "run_elapsed_ms": 407,
                   "trace": [{"node_id": "move", "outcome": "success"}, {"node_id": "door_seen", "outcome": "false"}],
                   "log_lines": ["api key that must never appear"], "recognition": {"pixels": "secret image"}},
    })
    steps = runs / "b3_fixture" / "steps.jsonl"
    _write_json(steps, {"action_kind": "type_text", "status": "completed", "ok": True, "text": "secret typed text",
                        "cleanup_complete": True, "terminal_input_release_confirmed": True})

    config = koyori_mcp_server_client_config(ROOT)
    server = config["mcpServers"]["koyori"]
    server["args"][-1] = str(workspace)
    server["args"].extend(["--allow-root", str(ROOT / "examples")])
    server["env"] = {
        "AUTOMATION_STUDIO_LEARNED_BEHAVIOR_LIBRARY_ROOT": str(tmp_path / "learned"),
        "AUTOMATION_STUDIO_EXTERNAL_INTEGRATION_REGISTRY": str(tmp_path / "absent-registry.json"),
        "AUTOMATION_STUDIO_RUN_STORAGE_SETTINGS_PATH": str(tmp_path / "absent-run-storage.json"),
    }
    spec, = parse_standard_mcp_servers_json(json.dumps(config))
    spec = replace(spec, capability_policy=tuple(ExternalCapabilityPolicyRule(name, name, "OBSERVE") for name in TOOLS))
    host = BoundedExternalIntegrationHost([spec], project_root=ROOT)
    try:
        discovery = host.discover("koyori", request_id="m2.discover", timeout_ms=30000)
        assert discovery.ok, (discovery.error_code, discovery.detail)
        assert {tool.external_name for tool in discovery.capabilities} == set(TOOLS)
        assert not any("recover" in tool.external_name for tool in discovery.capabilities)

        def invoke(name, arguments=None, *, request_suffix=""):
            result = host.invoke(ExternalInvocationRequest(
                f"m2.{name}{request_suffix}", "m2.stdio", "koyori", name,
                EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE, arguments or {}, 30000,
            ))
            assert result.status == "SUCCEEDED", (result.error_code, result.detail, result.content)
            return result.structured_content

        status = invoke("koyori_status")
        assert status["ok"] and status["vision_models"]
        assert status["resident_reachable"] is False and status["safety"] is None
        listing = invoke("koyori_list_blueprints", {"limit": 2})["blueprints"]
        assert len(listing) == 2 and all(not Path(row["path"]).name.startswith(".") for row in listing)
        validation = invoke("koyori_validate_blueprint", {
            "blueprint_path": str(ROOT / "examples" / "adventure_waypoints_pickup_unstick.blueprint_v2.json"),
        })
        assert validation["ok"] and validation["runtime_plan_node_count"] and not validation["issues"]
        rejected = invoke("koyori_validate_blueprint", {"blueprint_path": str(tmp_path / "secret.blueprint_v2.json")},
                          request_suffix=".rejected")
        assert not rejected["ok"] and not rejected["real_input"]
        assert rejected["error_code"] == "MCP_PATH_OUTSIDE_ALLOWED_ROOTS"
        assert rejected["allowed_roots"] == status["allowed_roots"]
        assert {"label": "examples", "relative_path": "examples"} in status["allowed_roots"]
        assert str(tmp_path) not in json.dumps(rejected)
        blueprint_bytes = blueprint.read_bytes()
        catalog = invoke("koyori_query_authoring_catalog", {"query": "vision.template_match", "kind": "nodes"})
        assert any(row["spec"] == "vision.template_match" for row in catalog["nodes"])
        guide = invoke("koyori_authoring_guide")
        assert guide["ok"] and guide["real_input"] is False and guide["topic"] == "all"
        sections = ("layers", "export_effect", "task_flow", "composition", "visual_aim", "goal_planning")
        for topic in sections:
            scoped = invoke("koyori_authoring_guide", {"topic": topic}, request_suffix=f".{topic}")
            assert scoped == {key: guide[key] for key in ("ok", "real_input", "review", topic)} | {"topic": topic}
        assert invoke("koyori_authoring_guide", {"topic": "invalid"}, request_suffix=".invalid")[
            "error_code"
        ] == "MCP_AUTHORING_GUIDE_TOPIC_INVALID"
        assert [row["level"] for row in guide["layers"]] == ["L1", "L2", "L3", "L4"]
        assert all(tool in TOOLS for row in guide["layers"] for tool in row["tools"])
        nodes = {node["spec_id"]: node["parameter_names"] for node in guide["task_flow"]["nodes"]}
        assert {"task.goal", "perception.verify_action_effect"} <= nodes.keys()
        assert nodes == {
            spec.spec_id: [param.name for param in spec.params] for spec in default_registry().authoring_all()
            if spec.spec_id.startswith(("task.", "watcher.", "vision."))
            or spec.spec_id == "perception.verify_action_effect"
        }
        export = guide["export_effect"]
        assert export["arguments"]["targeting_mode"] == "recognition"
        assert {"template_threshold", "step_settle_ms"} <= export["arguments"].keys()
        assert {example["kind"] for example in export["effect_verification_examples"]} == {
            "template_present", "template_absent", "ocr_text",
        }
        assert guide["composition"]["tools"] == [
            "koyori_query_learned_capabilities", "koyori_propose_composed_blueprint", "koyori_propose_blueprint_patch",
        ]
        assert guide["composition"]["optional_arguments"] == {
            "repeat_count": {"default": 1, "min": 1, "max": 100},
            "round_wait_ms": {"default": 0, "min": 0, "max": 30000},
            "max_recovery_attempts": {"default": 0, "min": 0, "max": 5},
        }
        assert guide["composition"]["optional_step_arguments"]["max_retries"] == {
            "default": 0, "min": 0, "max": 3,
        }
        serialized = json.dumps(guide)
        for private in (tmp_path, tmp_path / "learned", ROOT):
            assert private.as_posix() not in serialized and json.dumps(str(private))[1:-1] not in serialized
        target = blueprint.with_name("new.blueprint_v2.json")
        queued = invoke("koyori_propose_new_blueprint", {
            "target_blueprint_path": str(target), "blueprint_payload": json.loads(blueprint_bytes),
        })
        assert queued["ok"] and queued["status"] == "pending" and not target.exists()
        assert all(not row["verified"] for row in queued["step_evidence"])
        input_example = guide["task_flow"]["input_blueprint_example"]
        output_example = runs / "input-example.blueprint_v2.json"
        proposed = invoke("koyori_propose_new_blueprint", {
            "target_blueprint_path": str(output_example), "blueprint_payload": input_example,
        }, request_suffix=".input-example")
        assert proposed["ok"] and proposed["status"] == "pending", proposed
        assert not output_example.exists()
        invalid = deepcopy(input_example)
        next(row for row in invalid["nodes"] if row["id"] == "mouse")["params"]["dx"] = 2001
        refused = invoke("koyori_propose_new_blueprint", {
            "target_blueprint_path": str(output_example), "blueprint_payload": invalid,
        }, request_suffix=".invalid-input-example")
        assert not refused["ok"]
        assert {"mouse"} <= {row["node_id"] for row in refused["issues"]}
        assert any(row["field"] == "dx" and row["phase"] == "validate" and row["message"]
                   for row in refused["issues"] if row["node_id"] == "mouse")
        assert str(tmp_path) not in json.dumps(refused, ensure_ascii=False)
        missing = deepcopy(input_example)
        next(row for row in missing["nodes"] if row["id"] == "output")["params"]["resource_id"] = "missing"
        missing_resource = invoke("koyori_propose_new_blueprint", {
            "target_blueprint_path": str(output_example), "blueprint_payload": missing,
        }, request_suffix=".missing-output-resource")
        assert not missing_resource["ok"], missing_resource
        assert any(
            row["node_id"] in {"keyboard", "mouse"}
            and row["code"] == "TRANSPORT_RESOURCE_NODE_INVALID"
            and row["port"] == "output_transport"
            and "missing" in row["message"]
            for row in missing_resource["issues"]
        ), missing_resource
        assert invoke("koyori_run_saved_blueprint", {"blueprint_path": str(target)})["error_code"] == "MCP_BLUEPRINT_FILE_REQUIRED"
        assert invoke("koyori_export_computer_use_blueprint")["error_code"] == "EXTERNAL_COMPUTER_USE_SESSION_NOT_FOUND"
        assert invoke("koyori_export_computer_use_blueprint", {
            "effect_verification": {"kind": "ocr_text", "expected_text": "Ready",
                                    "region": {"x": 0, "y": 0, "width": 30, "height": 20}},
            "template_threshold": .87, "step_settle_ms": 240,
        }, request_suffix=".effect")["error_code"] == "EXTERNAL_COMPUTER_USE_SESSION_NOT_FOUND"
        assert invoke("koyori_stop_run", {"run_id": "run_other"})["error_code"] == "MCP_TRIAL_RUN_REQUIRED"
        assert not invoke("koyori_get_run_status", {"run_id": "run_unknown"})["ok"]
        assert invoke("koyori_diagnose_run_repair", {
            "run_id": "run_unknown",
        })["error_code"] == "MCP_RUN_EVIDENCE_NOT_FOUND"
        assert not invoke("koyori_query_evidence_summary", {"scope": "invalid scope"})["ok"]
        document = invoke("koyori_read_blueprint", {"blueprint_path": str(blueprint)})
        proposal = invoke("koyori_propose_blueprint_patch", {
            "blueprint_path": str(blueprint), "base_sha256": document["base_sha256"],
            "operations": [{"op": "update_node_params", "node_id": "probe", "params": {"threshold": .98}}],
        })
        assert proposal["ok"] and proposal["status"] == "pending" and proposal["real_input"] is False, proposal
        review = invoke("koyori_get_patch_status", {"proposal_id": proposal["proposal_id"]})
        assert review["status"] == "pending"
        assert blueprint.read_bytes() == blueprint_bytes
        request = {"blueprint_path": str(blueprint), "frames_path": str(frames)}
        replay = invoke("koyori_run_l2_replay", request)
        assert replay["ok"] and replay["repeat_equal"], replay
        assert replay["real_input"] is False and replay["second_runner"] is False
        assert replay["frames_consumed"] > 0 and replay["dry_run_action_count"] == 1
        assert (Path(replay["report_dir"]) / "replay_report.json").is_file()
        comparison = invoke("koyori_run_l2_replay", {**request, "variants_path": str(variants)}, request_suffix=".variants")
        assert comparison["ok"] and comparison["repeat_equal"], comparison
        assert [row["id"] for row in comparison["variant_summary"]] == ["baseline", "strict"]
        assert (Path(comparison["report_dir"]) / "comparison_report.json").is_file()

        summaries = invoke("koyori_inspect_recent_runs", {"limit": 5})
        rows = {row["kind"]: row for row in summaries["runs"]}
        assert rows["canonical"]["terminal_input_release_confirmed"] is True
        assert rows["canonical"]["node_visits"] == {"move": 2, "door_seen": 1}
        assert rows["canonical"]["navigation_branches"]["door_seen"] == {"false": 1}
        assert rows["computer_use"]["ok"] and rows["l2_replay"]["ok"]
        assert "secret" not in json.dumps(summaries) and "api key" not in json.dumps(summaries)
        assert invoke("koyori_query_learned_capabilities") == {"ok": True, "available": False, "capabilities": []}
        draft = invoke("koyori_draft_capability_plan", {"text": "先整理两次，然后归档"})
        assert not draft["ready"] and draft["steps"][0]["repeat_count"] == 2
        assert draft["steps"][1]["missing"] and not draft["real_input"]
    finally:
        host.close()
    assert host.active_worker_count() == 0


def test_workbench_copies_standard_mcp_config(app, tmp_path):
    dialog = McpRegistryDialog(path=tmp_path / "registry.json")
    dialog.copy_server_config.click()
    data = QApplication.clipboard().text()
    spec, = parse_standard_mcp_servers_json(data)
    assert spec.provider_id == "koyori" and not spec.capability_policy
    assert spec.settings["transport"] == "stdio"
    assert Path(spec.settings["command"]).is_file()
    assert spec.settings["args"][1:3] == [str(ROOT / "integration_workers" / "koyori_mcp_server.py"), "--project-root"]
    assert "已复制" in dialog.status.text()
    assert dialog.import_servers_json(data) is True
    assert dialog.servers.count() == 1 and dialog.provider_id.text() == "koyori"
    assert dialog.import_servers_json(data) is False and "已存在" in dialog.status.text()
    dialog.close()


def test_window_client_policy_allows_key_press_and_surfaces_input_rejection_node_detail(tmp_path):
    from types import SimpleNamespace
    from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project
    from automation_studio.nodes.builtin import default_registry
    from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
    from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
    from automation_studio.services.input_service import InputResult, InputService
    from automation_studio.supervised_desktop_io import (
        SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
        SUPERVISED_DESKTOP_REAL_MODE,
        SupervisedDesktopIOAuthorization,
        SupervisedDesktopIOPolicy,
        SupervisedDesktopInputRuntime,
    )

    resolved_win = SimpleNamespace(
        hwnd=4242, title="OpenRA - Red Alert", class_name="SDL_app",
        process_name="RedAlert.exe", process_id=9001,
        rect=SimpleNamespace(left=0, top=0, right=1280, bottom=720),
        visible=True, minimized=False,
    )

    class StubInputBackend:
        def __init__(self):
            self.calls = []

        def backend_spec(self, backend_id):
            return {
                "backend_id": backend_id,
                "real_input": True,
                "requires_foreground": False,
                "foreground_policy": "none",
                "supports_actions": ["key_press", "mouse_click"],
            }

        def execute(self, request):
            self.calls.append((request.action, request.key, request.coordinate_space))
            return InputResult(
                ok=True, action=request.action, backend=request.backend, dry_run=False,
                key=request.key, button=request.button,
                hwnd=request.hwnd, window_title=request.window_title,
                coordinate_space=request.coordinate_space, target_mode=request.target_mode,
                real_input_enabled=True, safety_confirmed=True,
                metadata=dict(request.metadata or {}),
            )

    policy = SupervisedDesktopIOPolicy.from_dict({
        "schema": SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
        "policy_id": "policy:window_client_only",
        "mode": SUPERVISED_DESKTOP_REAL_MODE,
        "capture_scope": "window",
        "window_binding_id": "wb_openra",
        "allowed_actions": ["key_press", "mouse_click"],
        "allowed_coordinate_spaces": ["window_client"],
        "max_actions": 8,
        "max_total_duration_ms": 10000,
        "require_fresh_action_target": False,
        "require_operator_presence": False,
        "require_emergency_stop": False,
    })
    auth = SupervisedDesktopIOAuthorization(
        authorization_id="auth:window_client_only",
        policy_id=policy.policy_id,
        run_id="run_key_coord_check",
        operator_confirmed=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        allowed_actions=policy.allowed_actions,
        max_actions=policy.max_actions,
        issued_at_ms=500,
        expires_at_ms=20000,
        max_total_duration_ms=policy.max_total_duration_ms,
        max_actions_per_second=policy.max_actions_per_second,
        max_action_burst=policy.max_action_burst,
    )
    backend = StubInputBackend()
    runtime = SupervisedDesktopInputRuntime(
        resource_id="openra_input_policy",
        policy=policy,
        authorization=auth,
        run_id="run_key_coord_check",
        real_input=True,
        input_service=backend,
        backend_id="stub_backend",
        owner="runner",
        now_ms=lambda: 1000,
        output_transport_id="t:stub",
        output_transport={
            "schema": "output_transport_resource_v0_1",
            "transport_id": "t:stub",
            "backend_id": "stub_backend",
            "enabled": True,
        },
        resolved_window=resolved_win,
    )

    key_project = BlueprintV2Project(
        name="key_only_window_client",
        entry_node="press_f",
        nodes=[BlueprintV2Node(id="press_f", spec="input.key_press", params={"key": "f", "duration": 0.05})],
        edges=[],
    )
    registry = default_registry()
    key_plan = compile_blueprint_v2_to_runtime_plan(key_project, registry)
    key_result = run_minimal_runtime_plan(key_plan, input_executor=runtime.execute)
    assert key_result.ok is True, key_result.error
    assert backend.calls == [("key_press", "f", "screen")]

    bad_click_project = BlueprintV2Project(
        name="screen_click_rejected",
        entry_node="pt",
        nodes=[
            BlueprintV2Node(id="pt", spec="target.point", params={"x": 100, "y": 100, "coordinate_space": "screen"}),
            BlueprintV2Node(id="clk", spec="input.click_target", params={"button": "left"}),
        ],
        edges=[
            BlueprintV2Edge(id="e1", kind="exec", src_node="pt", src_port="success", dst_node="clk", dst_port="exec_in"),
            BlueprintV2Edge(id="d1", kind="data", src_node="pt", src_port="target", dst_node="clk", dst_port="target"),
        ],
    )
    bad_plan = compile_blueprint_v2_to_runtime_plan(bad_click_project, registry)
    bad_result = run_minimal_runtime_plan(bad_plan, input_executor=runtime.execute)
    assert bad_result.ok is False
    prov = dict(bad_result.failure_provenance)
    assert prov["node_id"] == "clk" and prov["kind"] == "ROUTE_TERMINATED"
    assert prov["node_error_code"] == "SUPERVISED_DESKTOP_IO_COORDINATE_SPACE_NOT_AUTHORIZED"
    assert prov["node_detail"] == "SUPERVISED_DESKTOP_IO_COORDINATE_SPACE_NOT_AUTHORIZED"


def test_koyori_get_run_status_stays_bounded_when_full_snapshot_exceeds_ipc_limit(tmp_path):
    from dataclasses import dataclass
    from types import SimpleNamespace
    from automation_studio.product_run_viewmodel import ProductRunSubsystemSummary, freeze_value
    from automation_studio.resident_local_control import (
        CONTROL_RUN_SNAPSHOT,
        DEFAULT_MAX_MESSAGE_BYTES,
        ResidentLocalControlClient,
        ResidentLocalControlServer,
    )

    bp_path = tmp_path / "examples" / "openra_long.blueprint_v2.json"
    bp_path.parent.mkdir(parents=True, exist_ok=True)
    bp_path.write_text("{}", encoding="utf-8")

    @dataclass
    class HugeSnapshot:
        run_id: str = "run_mcp_0123456789abcdef0123456789abcdef"
        source_blueprint_path: str = str(bp_path)
        lifecycle_state: str = "FAILED"
        terminal: bool = True
        terminal_reason: str = "ROUTE_TERMINATED"
        result_summary: tuple = freeze_value({
            "ok": False, "visited_count": 3623, "trace_count": 3623, "run_elapsed_ms": 90012,
            "error": "node outcome failure at deploy_key and no failure edge exists",
            "recognition_health": {},
        })
        receipt_summary: tuple = freeze_value({
            "ok": False, "run_state": "failed", "unique_runner": True,
            "error": "node outcome failure at deploy_key and no failure edge exists",
            "terminal_cleanup_receipt": {
                "cleanup_complete": True, "terminal_input_release_confirmed": True,
            },
            "failure_provenance": {
                "node_id": "deploy_key", "node_op": "key_press", "kind": "ROUTE_TERMINATED",
                "source_port": "failure", "reason": "node outcome failure at deploy_key",
                "node_error_code": "SUPERVISED_DESKTOP_IO_ACTION_NOT_AUTHORIZED",
                "node_detail": "SUPERVISED_DESKTOP_IO_ACTION_NOT_AUTHORIZED",
            },
            "semantic_verification": {"state": "UNVERIFIED", "reason": "no_postcondition", "goal_id": ""},
        })
        input_ownership_summary: ProductRunSubsystemSummary = ProductRunSubsystemSummary(
            status="completed",
            details=freeze_value({"state": "released", "clean": True, "huge_receipts": "r" * DEFAULT_MAX_MESSAGE_BYTES}),
        )
        task_progress: tuple = ()
        run_trace: str = "t" * DEFAULT_MAX_MESSAGE_BYTES

    snap = HugeSnapshot()
    state = tmp_path / "resident"
    server = ResidentLocalControlServer(
        SimpleNamespace(snapshot=lambda rid: snap if rid == snap.run_id else None),
        SimpleNamespace(),
        state_dir=state,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
    )
    gateway = KoyoriMcpGateway(tmp_path, resident_state_dir=state)
    server.start()
    try:
        client = ResidentLocalControlClient(state)
        full = client.request(CONTROL_RUN_SNAPSHOT, {"run_id": snap.run_id})
        assert full["ok"] is False and full["reason"] == "CONTROL_RESPONSE_TOO_LARGE"
        status = gateway.koyori_get_run_status(snap.run_id)
        assert status["ok"] is True and status["terminal"] is True and status["state"] == "FAILED"
        assert status["result"]["visited_count"] == 3623 and status["result"]["trace_count"] == 3623
        assert status["receipt"]["terminal_input_release_confirmed"] is True
        assert status["receipt"]["failure_provenance"]["node_error_code"] == "SUPERVISED_DESKTOP_IO_ACTION_NOT_AUTHORIZED"
        assert status["receipt"]["failure_provenance"]["node_detail"] == "SUPERVISED_DESKTOP_IO_ACTION_NOT_AUTHORIZED"
        assert status["input_ownership"] == {"status": "completed", "state": "released", "clean": True}
    finally:
        gateway.close()
        server.close()
