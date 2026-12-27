from __future__ import annotations

from pathlib import Path

from automation_studio.gameplay_guided_progression import (
    ACTION_OBSERVE_SCENE,
    ACTION_RUN_PREFLIGHT,
    ACTION_START_PLAYER1,
    build_gameplay_guided_progression,
)
from automation_studio.gameplay_trial_workbench import (
    project_gameplay_session_preflight,
)


ROOT = Path(__file__).resolve().parents[1]
BASE = "F:/KoyoriProject/Observation/base.blueprint_v2.json"
LAYER = "F:/KoyoriProject/Observation/Layers/template.merchant.observation_layer.json"
BASE_SHA = "sha256:" + "a" * 64
LAYER_SHA = "sha256:" + "b" * 64
STACK_SHA = "sha256:" + "c" * 64


def _identity(*, layer_sha: str = LAYER_SHA, stack_sha: str = STACK_SHA) -> dict:
    return {
        "schema": "resident_observation_source_identity_v0_1",
        "source_blueprint_path": BASE,
        "sha256": BASE_SHA,
        "observation_layer_stack_sha256": stack_sha,
        "observation_layers": [
            {
                "path": LAYER,
                "sha256": layer_sha,
                "byte_size": 123,
            }
        ],
    }


def _project(*, layer_sha: str = LAYER_SHA) -> dict:
    return {
        "observation_blueprint_configured": True,
        "observation_blueprint_status": "RESOLVED",
        "observation_blueprint_path": BASE,
        "observation_layer_paths": [LAYER],
        "observation_layers": [
            {
                "path": LAYER,
                "sha256": layer_sha,
                "layer_key": "template.merchant",
                "layer_revision": 2,
            }
        ],
        "gameplay_blueprint_configured": False,
        "gameplay_blueprint_status": "UNSET",
        "gameplay_blueprint_path": "",
        "window_target_configured": True,
        "window_target_status": "RESOLVED",
        "window_target_profile_id": "window.dnf",
    }


def _facts(
    *,
    configured_identity: dict | None = None,
    last_identity: dict | None = None,
) -> dict:
    configured = dict(configured_identity or _identity())
    observed = dict(last_identity or configured)
    return {
        "target": {
            "status": "BOUND_RESOLVED",
            "profile_id": "window.dnf",
        },
        "observation": {
            "ok": True,
            "scene_state": {
                "fresh": True,
                "measurements": {
                    "target_meter_empty_coverage": {
                        "value": 0.42,
                        "unit": "ratio",
                    }
                },
            },
        },
        "environment": {
            "configured_mode": "ON_DEMAND",
            "source_blueprint_path": BASE,
            "observation_count": 3,
            "observation_layer_paths": [LAYER],
            "configured_source_identity": configured,
            "last_observation_source_identity": observed,
        },
        "session": {
            "state": "IDLE",
            "terminal": False,
        },
        "last_episode": {},
    }


def _pp1() -> dict:
    return {
        "profile_id": "practice.gameplay.bounded",
        "profile_revision": 3,
        "enabled": True,
        "target_profile_id": "window.dnf",
        "capability_ids": ["capability.attack"],
    }


def _goal() -> dict:
    return {
        "goal_spec_id": "goal.attack",
        "scene_path": "measurements.target_meter_empty_coverage.value",
        "operator": "delta_gt",
        "expected": 0.0,
        "goal_intent": "attack",
        "composition_family": "verified_atomic_side_effect",
        "side_effect_policy": "SEND_INPUT",
        "capability_ids": ["capability.attack"],
    }


def _ready_preflight(*, stack_sha: str = STACK_SHA) -> dict:
    return {
        "ready": True,
        "errors": [],
        "window_target_profile_id": "window.dnf",
        "observation_source_blueprint_path": BASE,
        "observation_layer_paths": [LAYER],
        "observation_layer_stack_sha256": stack_sha,
        "permission_profile_id": "practice.gameplay.bounded",
        "permission_revision": 3,
        "goal_spec_ids": ["goal.attack"],
        "goal_count": 1,
    }


def _guided(
    *,
    project: dict | None = None,
    facts: dict | None = None,
    preflight: dict | None = None,
) -> dict:
    return build_gameplay_guided_progression(
        project_context=_project() if project is None else project,
        runtime_facts=_facts() if facts is None else facts,
        body_vocabulary={},
        installed_capabilities={
            "selectable_count": 1,
            "choice_count": 1,
            "choices": [],
        },
        verified_skill_status={},
        selected_pp1=_pp1(),
        goal_drafts=[_goal()],
        last_preflight={} if preflight is None else preflight,
    )


def test_ol4_layer_backed_goal_advances_to_preflight_then_player1() -> None:
    preflight_step = _guided()
    assert preflight_step["next_action"]["action_id"] == ACTION_RUN_PREFLIGHT

    run_step = _guided(preflight=_ready_preflight())
    assert run_step["next_action"]["action_id"] == ACTION_START_PLAYER1
    preflight_stage = next(
        item for item in run_step["stages"] if item["stage_id"] == "preflight"
    )
    assert preflight_stage["status"] == "COMPLETE"


def test_ol4_layer_revision_drift_invalidates_old_ready_preflight() -> None:
    stale = _ready_preflight(stack_sha="sha256:" + "d" * 64)
    projection = _guided(preflight=stale)

    assert projection["next_action"]["action_id"] == ACTION_RUN_PREFLIGHT
    stage = next(
        item for item in projection["stages"] if item["stage_id"] == "preflight"
    )
    assert stage["status"] == "READY"
    assert "观察配置（含图层）" in stage["summary"]


def test_ol4_changed_layer_requires_fresh_observation_before_preflight() -> None:
    configured = _identity(
        layer_sha="sha256:" + "e" * 64,
        stack_sha="sha256:" + "f" * 64,
    )
    old_observed = _identity()
    project = _project(layer_sha="sha256:" + "e" * 64)
    facts = _facts(
        configured_identity=configured,
        last_identity=old_observed,
    )

    projection = _guided(project=project, facts=facts)

    assert projection["next_action"]["action_id"] == ACTION_OBSERVE_SCENE
    perception = next(
        item for item in projection["stages"] if item["stage_id"] == "perception"
    )
    assert perception["status"] == "NEEDS_HUMAN"


def _preflight_inputs(*, runtime_layer_sha: str = LAYER_SHA) -> dict:
    return {
        "window_target": {
            "status": "BOUND_RESOLVED",
            "active_profile_id": "window.dnf",
            "active_profile": {"profile_revision": 7},
        },
        "environment": {
            "configured_mode": "ON_DEMAND",
            "source_blueprint_path": BASE,
            "observation_layer_paths": [LAYER],
            "configured_source_identity": _identity(layer_sha=runtime_layer_sha),
        },
        "profile": {
            "profile_id": "practice.gameplay.bounded",
            "profile_revision": 3,
            "content_hash": "sha256:pp1",
            "target_profile_id": "window.dnf",
            "target_profile_revision": 7,
            "enabled": True,
            "capability_ids": ["capability.attack"],
            "allowed_side_effect_policies": ["SEND_INPUT"],
            "budget": {
                "max_session_duration_ms": 30_000,
                "max_actions": 1,
                "max_failures": 0,
            },
        },
        "request": {
            "permission_profile_id": "practice.gameplay.bounded",
            "goals": [_goal()],
            "requested_budget": {
                "max_session_duration_ms": 30_000,
                "max_actions": 1,
                "max_failures": 0,
            },
        },
        "permission_admissions": [
            {
                "capability_id": "capability.attack",
                "side_effect_policy": "SEND_INPUT",
                "admitted": True,
                "reason": "ADMITTED",
            }
        ],
        "expected_observation_source_blueprint_path": BASE,
        "expected_observation_layer_stack": {
            "base_observation_path": BASE,
            "layer_paths": [LAYER],
            "layers": [
                {
                    "path": LAYER,
                    "sha256": LAYER_SHA,
                    "layer_key": "template.merchant",
                    "layer_revision": 2,
                }
            ],
        },
    }


def test_ol4_preflight_pins_exact_project_layer_revision() -> None:
    ready = project_gameplay_session_preflight(**_preflight_inputs())
    assert ready["ready"] is True
    assert ready["observation_source_blueprint_path"] == BASE
    assert ready["observation_layer_paths"] == [LAYER]
    assert ready["observation_layer_stack_sha256"] == STACK_SHA

    drift = project_gameplay_session_preflight(
        **_preflight_inputs(runtime_layer_sha="sha256:" + "9" * 64)
    )
    assert drift["ready"] is False
    assert any(
        item["code"] == "OBSERVATION_LAYER_REVISION_MISMATCH"
        for item in drift["errors"]
    )


def test_ol4_workbench_rechecks_preflight_immediately_before_real_player1_and_retires_stale_scene() -> None:
    source = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")

    start = source.index("def start_trial()")
    end = source.index("def evaluate_vertical_slice()", start)
    start_section = source[start:end]
    assert start_section.index("run_assembly_preflight()") < start_section.index(
        "controller.start_practice_session"
    )

    meter_start = source.index("def _complete_canvas_meter_layer_authoring")
    meter_end = source.index("def _complete_canvas_template_layer_authoring", meter_start)
    meter = source[meter_start:meter_end]
    assert 'state["observation"] = {}' in meter
    assert 'state["last_preflight"] = {}' in meter

    template_start = source.index("def _complete_canvas_template_layer_authoring")
    template_end = source.index("def _report_canvas_authoring_error", template_start)
    template = source[template_start:template_end]
    assert 'state["observation"] = {}' in template
    assert 'state["last_preflight"] = {}' in template

    configure_start = source.index("def configure_observation()")
    configure_end = source.index("def start_trial()", configure_start)
    configure = source[configure_start:configure_end]
    assert 'state["observation"] = {}' in configure
    assert 'state["last_preflight"] = {}' in configure
