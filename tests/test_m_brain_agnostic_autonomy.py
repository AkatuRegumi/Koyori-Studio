"""M-Series Graduation Exam: Brain-agnostic autonomous goal planning and supervised handoff."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import time

import pytest

from automation_studio.external_computer_use_grant import (
    create_external_computer_use_grant,
    save_external_computer_use_grant,
)
from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway, KoyoriMcpGatewayError
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.resident_local_control import (
    CONTROL_COGNITION_SEMANTIC_COMPOSITION,
    ResidentLocalControlServer,
)
from tests.ic5_fixtures import recording_observation_port
from tests.test_door_exam import prepared_door
from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse


class _InProcessResidentClient:
    """Thin RPC bridge invoking the real ResidentLocalControlServer._dispatch."""

    def __init__(self, server: ResidentLocalControlServer) -> None:
        self._server = server

    def request(self, operation: str, payload: dict | None = None) -> dict:
        try:
            result = self._server._dispatch(operation, dict(payload or {}))
            return {"ok": True, "result": result}
        except Exception as exc:
            return {"ok": False, "reason": str(exc), "result": {"detail": str(exc)}}


def _make_gateway_with_resident(tmp_path: Path, reuse, *, grant_real_input: bool | None = True):
    workspace = tmp_path / "workspace"
    (workspace / "examples").mkdir(parents=True, exist_ok=True)
    state_dir = tmp_path / "resident_state"
    state_dir.mkdir(parents=True, exist_ok=True)
    if grant_real_input is not None:
        grant = create_external_computer_use_grant(
            confirmed_real_input=grant_real_input,
            window_rules=[{"process": "KoyoriTest.exe"}],
            coordinate_grid_overlay=False,
        )
        save_external_computer_use_grant(state_dir, grant)
    server = ResidentLocalControlServer(
        reuse.host,
        reuse.session._inbox,
        state_dir=state_dir,
        request_process_stop=lambda reason: None,
        started_at_ms=1,
        cognition_semantic_composition_activation=reuse.activation,
        practice_permission_service=reuse.permission,
        practice_session_service=reuse.session,
        practice_episode_service=reuse.episodes,
    )
    gateway = KoyoriMcpGateway(
        workspace,
        runs_root=tmp_path / "runs",
        resident_state_dir=state_dir,
        resident_client_factory=lambda: _InProcessResidentClient(server),
    )
    return gateway, server, state_dir


def test_two_brains_share_same_autonomous_plan_and_execution(tmp_path: Path, reuse, prepared_door):
    """Brain A (MCP Gateway) and Brain B (Resident IPC) obtain the exact same multi-step plan."""
    board, ids = prepared_door
    board.reset(0)
    gateway, server, _ = _make_gateway_with_resident(tmp_path, reuse, grant_real_input=True)

    goal_predicate = {
        "kind": "scene_state_predicate",
        "scene_path": board.paths[board.goal],
        "operator": "eq",
        "expected": True,
        "require_fresh": True,
    }

    # Brain A: External MCP Gateway
    mcp_plan = gateway.koyori_plan_autonomous_goal(
        goal_predicate=goal_predicate,
        goal_intent=board.intent,
        composition_family="verified_atomic_side_effect",
        side_effect_policy="SEND_INPUT",
        stepwise=True,
        permitted_ids=sorted(ids.values()),
    )
    # Brain B: Direct Resident IPC (Home / internal Brain)
    ipc_raw = server._dispatch(
        CONTROL_COGNITION_SEMANTIC_COMPOSITION,
        {
            "goal_predicate": goal_predicate,
            "goal_intent": board.intent,
            "composition_family": "verified_atomic_side_effect",
            "side_effect_policy": "SEND_INPUT",
            "stepwise": True,
            "permitted_ids": sorted(ids.values()),
        },
    )
    ipc_plan = ipc_raw["plan_summary"]

    assert mcp_plan["ok"] is True and mcp_plan["activated"] is True
    assert mcp_plan["execution_authority"] is False and mcp_plan["real_input"] is False
    assert ipc_plan["activated"] is True and ipc_plan["execution_authority"] is False
    assert mcp_plan["planned_route"] == ipc_plan["planned_route"]
    assert len(mcp_plan["planned_route"]) == 3
    assert [board.wiring[s["capability_id"][-1]] for s in mcp_plan["planned_route"]] == [0, 1, 2]
    assert not reuse.native_calls

    # Read committed PP1 profile via MCP (read-only)
    perms = gateway.koyori_query_practice_permissions()
    assert perms["ok"] is True and len(perms["profiles"]) >= 1
    pp1 = next(p for p in perms["profiles"] if p["profile_id"] == reuse.request["permission_profile_id"])

    # Execute through Resident AP1 + unique Runner via MCP handoff
    started = gateway.koyori_start_supervised_goal(
        permission_profile_id=pp1["profile_id"],
        expected_permission_revision=pp1["profile_revision"],
        expected_permission_content_hash=pp1["content_hash"],
        goal_predicate=goal_predicate,
        goal_intent=board.intent,
        composition_family="verified_atomic_side_effect",
        side_effect_policy="SEND_INPUT",
        capability_ids=sorted(ids.values()),
        stepwise=True,
    )
    assert started["accepted"] is True and started["real_input_authorized"] is True
    sid = started["session_id"]

    deadline = time.monotonic() + 15.0
    status = {}
    while time.monotonic() < deadline:
        status = gateway.koyori_get_practice_status(session_id=sid, include_episodes=True)
        if status["terminal"]:
            break
        time.sleep(0.05)

    assert status["state"] == "COMPLETED", status
    assert status["reason"] == "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS"
    assert board.goal in board.lit
    assert len(status["episodes"]) == 3
    page = gateway.koyori_get_practice_status(session_id=sid, include_episodes=True, after_seq=0)
    assert page["episodes"] == status["episodes"]
    assert gateway.koyori_get_practice_status(session_id=sid, include_episodes=True,
                                              after_seq=page["next_seq"])["episodes"] == []
    assert all(ep["terminal_input_release_confirmed"] is True for ep in status["episodes"])
    assert all(ep["cleanup_complete"] is True for ep in status["episodes"])
    assert all(ep["postcondition_observed"] is True for ep in status["episodes"])
    # Ensure no raw filesystem paths leaked to MCP caller
    serialized = json.dumps(status, ensure_ascii=False)
    assert "blueprint_path" not in serialized
    assert str(tmp_path) not in serialized


def test_mcp_goal_handoff_enforces_local_grant_and_pp1(tmp_path: Path, reuse, prepared_door):
    board, ids = prepared_door
    board.reset(0)
    goal_predicate = {
        "kind": "scene_state_predicate",
        "scene_path": board.paths[board.goal],
        "operator": "eq",
        "expected": True,
        "require_fresh": True,
    }

    # 1. Missing local grant
    gw_no_grant, _, _ = _make_gateway_with_resident(tmp_path / "no_grant", reuse, grant_real_input=None)
    with pytest.raises(KoyoriMcpGatewayError, match="EXTERNAL_COMPUTER_USE_NOT_AUTHORIZED"):
        gw_no_grant.koyori_start_supervised_goal(
            permission_profile_id=reuse.request["permission_profile_id"],
            expected_permission_revision=reuse.request["expected_permission_revision"],
            expected_permission_content_hash=reuse.request["expected_permission_content_hash"],
            goal_predicate=goal_predicate,
            goal_intent=board.intent,
            composition_family="verified_atomic_side_effect",
            side_effect_policy="SEND_INPUT",
            capability_ids=sorted(ids.values()),
        )

    # 2. Read-only local grant rejects SEND_INPUT
    gw_readonly, _, _ = _make_gateway_with_resident(tmp_path / "readonly", reuse, grant_real_input=False)
    with pytest.raises(KoyoriMcpGatewayError, match="COMPUTER_USE_REAL_INPUT_NOT_CONFIRMED"):
        gw_readonly.koyori_start_supervised_goal(
            permission_profile_id=reuse.request["permission_profile_id"],
            expected_permission_revision=reuse.request["expected_permission_revision"],
            expected_permission_content_hash=reuse.request["expected_permission_content_hash"],
            goal_predicate=goal_predicate,
            goal_intent=board.intent,
            composition_family="verified_atomic_side_effect",
            side_effect_policy="SEND_INPUT",
            capability_ids=sorted(ids.values()),
        )

    # 3. Mismatched PP1 content hash rejected
    gw_ok, _, _ = _make_gateway_with_resident(tmp_path / "mismatch", reuse, grant_real_input=True)
    with pytest.raises(KoyoriMcpGatewayError, match="PRACTICE_PERMISSION_VERSION_MISMATCH"):
        gw_ok.koyori_start_supervised_goal(
            permission_profile_id=reuse.request["permission_profile_id"],
            expected_permission_revision=reuse.request["expected_permission_revision"],
            expected_permission_content_hash="sha256:" + "0" * 64,
            goal_predicate=goal_predicate,
            goal_intent=board.intent,
            composition_family="verified_atomic_side_effect",
            side_effect_policy="SEND_INPUT",
            capability_ids=sorted(ids.values()),
        )

    # 4. Disabled PP1 rejected
    reuse.permission.set_enabled(
        reuse.request["permission_profile_id"],
        enabled=False,
        expected_profile_revision=reuse.request["expected_permission_revision"],
    )
    with pytest.raises(KoyoriMcpGatewayError, match="PRACTICE_PERMISSION_DISABLED"):
        gw_ok.koyori_start_supervised_goal(
            permission_profile_id=reuse.request["permission_profile_id"],
            expected_permission_revision=reuse.request["expected_permission_revision"] + 1,
            expected_permission_content_hash=reuse.permission.get_profile(
                reuse.request["permission_profile_id"]
            ).content_hash,
            goal_predicate=goal_predicate,
            goal_intent=board.intent,
            composition_family="verified_atomic_side_effect",
            side_effect_policy="SEND_INPUT",
            capability_ids=sorted(ids.values()),
        )
    assert not reuse.native_calls


def test_mcp_plan_reports_missing_facts_and_navigation_candidate(tmp_path: Path, reuse, prepared_door):
    board, ids = prepared_door
    board.reset(0)
    gateway, _, _ = _make_gateway_with_resident(tmp_path, reuse, grant_real_input=True)

    # Strip ui facts to trigger MISSING_SCENE_PATH diagnostics
    original = reuse.host._environment_context.observe_fresh_once
    mode = {"strip": True, "nav": False}

    def observe():
        sample = original()
        if mode["strip"]:
            sample.scene_state["ui"] = {"door": {"active": False}}
        if mode["nav"]:
            sample.scene_state["fresh"] = True
            sample.scene_state["frame_id"] = "10"
            sample.scene_state["coordinate_space"] = "window_client"
            sample.scene_state["player"] = {"position": {"x": 100.0, "y": 100.0}}
            sample.scene_state["entities"] = [
                {
                    "entity_id": "portal:near_ok",
                    "track_id": "trk_ok",
                    "role": "portal",
                    "visible": True,
                    "missing_frames": 0,
                    "last_seen_frame_id": "10",
                    "position": {"x": 260.0, "y": 100.0},
                    "confidence": 0.95,
                },
            ]
        return sample

    recording_observation_port(reuse.host, observe)
    missing_plan = gateway.koyori_plan_autonomous_goal(
        goal_predicate={
            "kind": "scene_state_predicate",
            "scene_path": board.paths[board.goal],
            "operator": "eq",
            "expected": True,
            "require_fresh": True,
        },
        goal_intent=board.intent,
        composition_family="verified_atomic_side_effect",
        side_effect_policy="SEND_INPUT",
        stepwise=True,
        permitted_ids=sorted(ids.values()),
    )
    assert missing_plan["activated"] is False
    assert missing_plan["execution_authority"] is False
    assert board.paths[1] in missing_plan["missing_scene_paths"]

    # Now test N-series semantic navigation goal via MCP
    mode["strip"] = False
    mode["nav"] = True
    navigation = dict(
        goal_predicate={
            "kind": "semantic_navigation_target",
            "target_role": "portal",
            "selection_rule": "nearest_to_player",
            "stop_radius_px": 24,
            "arrival_effect_predicate": {
                "scene_path": "facts.portal_reached",
                "operator": "eq",
                "expected": True,
            },
        },
        side_effect_policy="SEND_INPUT",
    )
    step = gateway.koyori_plan_autonomous_goal(**navigation, stepwise=True)
    assert step["reason"] == "NAVIGATION_APPROACH_SKILL_REQUIRED"
    assert not step["activated"] and not step["execution_authority"]
    assert step["runtime_candidate"] is None
    nav_plan = gateway.koyori_plan_autonomous_goal(**navigation, stepwise=False)
    assert nav_plan["activated"] is False
    assert nav_plan["reason"] == "RUNTIME_CANDIDATE_REQUIRES_BINDING"
    assert nav_plan["execution_authority"] is False
    assert nav_plan["target_resolution"]["status"] == "RESOLVED"
    assert nav_plan["target_resolution"]["selected"]["entity_id"] == "portal:near_ok"
    assert nav_plan["runtime_candidate"]["params"]["movement_plane"] == "xy"
    assert not reuse.native_calls

    # Authoring guide documents the L4 goal_planning workflow
    guide = gateway.koyori_authoring_guide("goal_planning")
    assert guide["ok"] is True and "goal_planning" in guide


def test_mcp_stdio_exposes_m_series_tools():
    source = Path("integration_workers/koyori_mcp_server.py").read_text(encoding="utf-8")
    for name in (
        "koyori_plan_autonomous_goal",
        "koyori_query_practice_permissions",
        "koyori_start_supervised_goal",
        "koyori_get_practice_status",
        "koyori_stop_practice_session",
    ):
        assert name in source
