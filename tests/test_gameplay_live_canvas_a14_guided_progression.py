from __future__ import annotations

from pathlib import Path

from automation_studio.gameplay_guided_progression import (
    ACTION_ADD_GOAL,
    ACTION_CONFIGURE_OBSERVATION,
    ACTION_CREATE_PP1,
    ACTION_NONE,
    ACTION_OBSERVE_SCENE,
    ACTION_OPEN_BODY_VOCABULARY,
    ACTION_PREPARE_GOAL_MEASUREMENT,
    ACTION_RETURN_PROJECT_GUIDE,
    ACTION_RUN_PREFLIGHT,
    ACTION_START_PLAYER1,
    build_gameplay_guided_progression,
    gameplay_guided_progression_authority_facts,
)


ROOT = Path(__file__).resolve().parents[1]


def _project() -> dict:
    return {
        "observation_blueprint_configured": True,
        "observation_blueprint_status": "RESOLVED",
        "observation_blueprint_path": "F:/KoyoriProject/observe.blueprint_v2.json",
        "gameplay_blueprint_configured": False,
        "gameplay_blueprint_status": "UNSET",
        "gameplay_blueprint_path": "",
        "window_target_configured": True,
        "window_target_status": "RESOLVED",
        "window_target_profile_id": "window.dnf",
    }


def _facts(
    *,
    configured_mode: str = "ON_DEMAND",
    observation_count: int = 1,
    target_status: str = "BOUND_RESOLVED",
    target_profile_id: str = "window.dnf",
    session: dict | None = None,
) -> dict:
    return {
        "target": {
            "status": target_status,
            "profile_id": target_profile_id,
        },
        "observation": {
            "ok": observation_count > 0,
            "scene_state": (
                {"fresh": True, "entities": []}
                if observation_count > 0
                else {}
            ),
        },
        "environment": {
            "configured_mode": configured_mode,
            "source_blueprint_path": "F:/KoyoriProject/observe.blueprint_v2.json",
            "observation_count": observation_count,
        },
        "session": dict(session or {"state": "IDLE", "terminal": False}),
        "last_episode": {},
    }


def _installed(selectable: int = 0, choices: int | None = None) -> dict:
    return {
        "selectable_count": selectable,
        "choice_count": selectable if choices is None else choices,
        "choices": [],
    }


def _body(count: int = 0) -> dict:
    return {
        "entry_count": count,
        "entries": [
            {
                "body_action_ref": f"body_action.{index}",
                "usable_in_current_target": True,
            }
            for index in range(count)
        ],
    }


def _pp1(*, ready: bool = False) -> dict:
    if not ready:
        return {}
    return {
        "profile_id": "practice.gameplay.bounded",
        "profile_revision": 3,
        "enabled": True,
        "target_profile_id": "window.dnf",
        "capability_ids": ["capability.gameplay.attack"],
    }


def _ready_preflight(*, goal_ids: list[str] | None = None) -> dict:
    ids = list(goal_ids or ["goal.one"])
    return {
        "ready": True,
        "errors": [],
        "window_target_profile_id": "window.dnf",
        "observation_source_blueprint_path": "F:/KoyoriProject/observe.blueprint_v2.json",
        "permission_profile_id": "practice.gameplay.bounded",
        "permission_revision": 3,
        "goal_spec_ids": ids,
        "goal_count": len(ids),
    }


def _build(
    *,
    project: dict | None = None,
    facts: dict | None = None,
    body: dict | None = None,
    installed: dict | None = None,
    verified: dict | None = None,
    pp1: dict | None = None,
    goals: list[dict] | None = None,
    preflight: dict | None = None,
) -> dict:
    return build_gameplay_guided_progression(
        project_context=_project() if project is None else project,
        runtime_facts=_facts() if facts is None else facts,
        body_vocabulary=_body() if body is None else body,
        installed_capabilities=_installed() if installed is None else installed,
        verified_skill_status={} if verified is None else verified,
        selected_pp1=_pp1() if pp1 is None else pp1,
        goal_drafts=[] if goals is None else goals,
        last_preflight={} if preflight is None else preflight,
    )


def test_a14_project_prerequisite_break_fails_closed_before_any_inner_gameplay_route() -> None:
    broken = _project()
    broken["window_target_status"] = "MISSING"

    projection = _build(
        project=broken,
        body=_body(1),
        installed=_installed(selectable=1),
        pp1=_pp1(ready=True),
        goals=[{"goal_spec_id": "goal.one"}],
        preflight=_ready_preflight(),
    )

    assert projection["next_action"]["action_id"] == ACTION_RETURN_PROJECT_GUIDE
    assert projection["next_action"]["enabled"] is True
    assert projection["stages"][0]["status"] == "BLOCKED"
    assert "项目窗口" in projection["next_action"]["summary"]
    assert "观察配置" not in projection["next_action"]["summary"]
    assert projection["second_guide_truth"] is False


def test_a14_routes_runtime_observation_setup_then_real_scene_observation_without_skipping() -> None:
    configure = _build(
        facts=_facts(configured_mode="DISABLED", observation_count=0),
        installed=_installed(selectable=1),
        pp1=_pp1(ready=True),
    )
    assert configure["next_action"]["action_id"] == ACTION_CONFIGURE_OBSERVATION

    observe = _build(
        facts=_facts(configured_mode="ON_DEMAND", observation_count=0),
        installed=_installed(selectable=1),
        pp1=_pp1(ready=True),
    )
    assert observe["next_action"]["action_id"] == ACTION_OBSERVE_SCENE


def test_a14_runtime_observation_mismatch_routes_back_to_existing_configuration() -> None:
    facts = _facts(configured_mode="ON_DEMAND", observation_count=3)
    facts["environment"]["source_blueprint_path"] = "F:/Other/observe.blueprint_v2.json"

    projection = _build(
        facts=facts,
        installed=_installed(selectable=1),
        pp1=_pp1(ready=True),
    )

    assert projection["next_action"]["action_id"] == ACTION_CONFIGURE_OBSERVATION
    assert "不一致" in projection["stages"][0]["summary"]


def test_a14_reuses_existing_body_vocabulary_verification_and_review_instead_of_new_teaching_flow() -> None:
    pending = _build(
        body=_body(1),
        verified={"pending_review_count": 1},
    )
    assert pending["next_action"]["action_id"] == ACTION_OPEN_BODY_VOCABULARY
    assert "审核" in pending["next_action"]["label"]

    body_only = _build(body=_body(1))
    assert body_only["next_action"]["action_id"] == ACTION_OPEN_BODY_VOCABULARY
    assert "验证" in body_only["next_action"]["label"]


def test_a14_installed_skill_advances_to_existing_pp1_then_goal_then_preflight_then_player1() -> None:
    pp1_step = _build(installed=_installed(selectable=2))
    assert pp1_step["next_action"]["action_id"] == ACTION_CREATE_PP1

    goal_step = _build(
        installed=_installed(selectable=2),
        pp1=_pp1(ready=True),
    )
    assert goal_step["next_action"]["action_id"] == ACTION_ADD_GOAL

    preflight_step = _build(
        installed=_installed(selectable=2),
        pp1=_pp1(ready=True),
        goals=[{"goal_spec_id": "goal.one"}],
    )
    assert preflight_step["next_action"]["action_id"] == ACTION_RUN_PREFLIGHT

    run_step = _build(
        installed=_installed(selectable=2),
        pp1=_pp1(ready=True),
        goals=[{"goal_spec_id": "goal.one"}],
        preflight=_ready_preflight(),
    )
    assert run_step["next_action"]["action_id"] == ACTION_START_PLAYER1


def test_a14_stale_preflight_ready_never_survives_changed_goal_identity() -> None:
    stale = _ready_preflight(goal_ids=["goal.old"])
    projection = _build(
        installed=_installed(selectable=1),
        pp1=_pp1(ready=True),
        goals=[{"goal_spec_id": "goal.new"}],
        preflight=stale,
    )

    assert projection["next_action"]["action_id"] == ACTION_RUN_PREFLIGHT
    preflight_stage = next(
        item for item in projection["stages"] if item["stage_id"] == "preflight"
    )
    assert preflight_stage["status"] == "READY"
    assert "已变化，请重新预检" in preflight_stage["summary"]


def test_a14_active_player1_session_never_offers_second_start() -> None:
    projection = _build(
        facts=_facts(
            session={
                "session_id": "session.active",
                "state": "RUNNING",
                "terminal": False,
            }
        ),
        installed=_installed(selectable=1),
        pp1=_pp1(ready=True),
        goals=[{"goal_spec_id": "goal.one"}],
        preflight=_ready_preflight(),
    )

    assert projection["next_action"]["action_id"] == ACTION_NONE
    assert projection["next_action"]["enabled"] is False
    assert projection["stages"][-1]["status"] == "ACTIVE"


def test_a14_preflight_failure_routes_only_to_existing_repair_surface() -> None:
    projection = _build(
        installed=_installed(selectable=1),
        pp1=_pp1(ready=True),
        goals=[{"goal_spec_id": "goal.one"}],
        preflight={
            "ready": False,
            "errors": [
                {
                    "code": "PP1_ADMISSION_REJECTED",
                    "detail": "capability.gameplay.attack:SEND_INPUT:blocked",
                }
            ],
        },
    )

    assert projection["next_action"]["action_id"] == ACTION_CREATE_PP1
    assert "核对练习许可" in projection["next_action"]["label"]


def test_a14_authority_surface_is_read_only_navigation_only() -> None:
    assert gameplay_guided_progression_authority_facts() == {
        "read_only": True,
        "persistent_state_created": False,
        "second_guide_truth": False,
        "project_context_mutation_authority": False,
        "gameplay_workflow_mutation_authority": False,
        "training_authority": False,
        "review_authority": False,
        "admission_authority": False,
        "pp1_mutation_authority": False,
        "goal_mutation_authority": False,
        "preflight_authority": False,
        "execution_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
        "automatic_backend_selection": False,
        "silent_fallback": False,
    }

    source = (
        ROOT / "automation_studio" / "gameplay_guided_progression.py"
    ).read_text(encoding="utf-8")
    for forbidden in (
        "RuntimePlanRunner(",
        "InputService(",
        "CaptureService(",
        "ResidentLocalControlClient(",
        "save_blueprint_v2(",
        "start_practice_session(",
        "approve_verified_gameplay_skill(",
        "upsert_practice_permission(",
    ):
        assert forbidden not in source


def test_a14_real_workbench_routes_guide_actions_to_existing_product_callbacks_only() -> None:
    source = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")

    assert 'left_tabs.addTab(guide_group, "向导")' in source
    assert "build_gameplay_guided_progression(" in source
    assert "guide_refresh_button.clicked.connect(_refresh_guided_progression_safe)" in source
    assert "guide_next_button.clicked.connect(_route_guided_next_action)" in source

    for callback in (
        "configure_observation",
        "observe_once",
        "author_body_action",
        "open_body_vocabulary",
        "create_pp1_from_bound_target",
        "add_goal",
        "preflight_safe",
        "start_trial",
    ):
        assert callback in source

    # A0.14 must not add another polling timer or direct execution/capture path.
    guide_widgets = source[source.index("guide_group = QGroupBox("):source.index("outcome_group = QGroupBox(")]
    guide_callbacks = source[source.index("def _render_guided_progression"):source.index("def selected_capture_provider_id")]
    guide_slice = guide_widgets + guide_callbacks
    assert "guide_next_button" in guide_widgets and "callback()" in guide_callbacks
    assert "QTimer(" not in guide_slice
    assert "controller.start_practice_session" not in guide_slice
    assert "controller.observe_once(" not in guide_slice


def test_a14_terminal_failed_session_never_mislabeled_by_successful_latest_episode() -> None:
    projection = _build(
        facts={
            **_facts(),
            "session": {
                "session_id": "session.failed",
                "state": "FAILED",
                "reason": "PRACTICE_SESSION_FAILURE_BUDGET_EXHAUSTED",
                "terminal": True,
            },
            "last_episode": {
                "outcome_class": "success",
                "outcome_reason": "canonical_action_succeeded",
            },
        },
        installed=_installed(selectable=1),
        pp1=_pp1(ready=True),
        goals=[{"goal_spec_id": "goal.one"}],
        preflight=_ready_preflight(),
    )

    player1 = projection["stages"][-1]
    assert player1["status"] == "READY"
    assert "上次试跑已结束 · FAILED" in player1["summary"]
    assert "latest_episode=success" in player1["summary"]
    assert projection["next_action"]["label"] == "再试一次"


def test_a14_existing_meter_layer_missing_postrun_measurement_routes_to_reobserve_not_reauthor() -> None:
    project = _project()
    project["observation_layers"] = [
        {
            "layer_key": "meter.target_meter_empty_coverage",
            "enabled": True,
            "layer_revision": 3,
            "path": "F:/KoyoriProject/Observation/Layers/meter.target_meter_empty_coverage.observation_layer.json",
            "sha256": "sha256:" + "a" * 64,
        }
    ]
    facts = _facts(observation_count=1)
    facts["observation"]["scene_state"] = {"fresh": True, "entities": []}

    projection = _build(
        project=project,
        facts=facts,
        installed=_installed(selectable=1),
        pp1=_pp1(ready=True),
        goals=[
            {
                "goal_spec_id": "goal.damage",
                "scene_path": "measurements.target_meter_empty_coverage.value",
                "operator": "delta_gt",
                "expected": 0.0,
            }
        ],
    )

    assert projection["next_action"]["action_id"] == ACTION_OBSERVE_SCENE
    assert projection["next_action"]["action_id"] != ACTION_PREPARE_GOAL_MEASUREMENT
    goal = next(item for item in projection["stages"] if item["stage_id"] == "goal")
    assert "已有数值条图层" in goal["summary"]
    assert "无需重复标定" in goal["summary"]


def test_a14_terminal_first_observed_success_is_not_retroactively_blocked_by_postrun_scene() -> None:
    project = _project()
    project["observation_layers"] = [
        {
            "layer_key": "meter.target_meter_empty_coverage",
            "enabled": True,
            "layer_revision": 3,
            "path": "F:/KoyoriProject/Observation/Layers/meter.target_meter_empty_coverage.observation_layer.json",
            "sha256": "sha256:" + "a" * 64,
        }
    ]
    facts = _facts(
        observation_count=1,
        session={
            "session_id": "session.success",
            "state": "COMPLETED",
            "reason": "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS",
            "terminal": True,
        },
    )
    facts["observation"]["scene_state"] = {"fresh": True, "entities": []}
    facts["last_episode"] = {
        "outcome_class": "success",
        "outcome_reason": "PRACTICE_SESSION_POSTCONDITION_OBSERVED",
        "canonical_lifecycle_state": "SUCCEEDED",
    }

    projection = _build(
        project=project,
        facts=facts,
        installed=_installed(selectable=1),
        pp1=_pp1(ready=True),
        goals=[
            {
                "goal_spec_id": "goal.damage",
                "scene_path": "measurements.target_meter_empty_coverage.value",
                "operator": "delta_gt",
                "expected": 0.0,
            }
        ],
        preflight=_ready_preflight(goal_ids=["goal.damage"]),
    )

    goal = next(item for item in projection["stages"] if item["stage_id"] == "goal")
    preflight = next(item for item in projection["stages"] if item["stage_id"] == "preflight")
    player1 = next(item for item in projection["stages"] if item["stage_id"] == "player1")
    assert goal["status"] == "COMPLETE"
    assert preflight["status"] == "COMPLETE"
    assert player1["status"] == "COMPLETE"
    assert "本次实跑已验证目标达成" in goal["summary"]
    assert "已验证本次试跑达到目标" in player1["summary"]
    assert projection["next_action"]["action_id"] == ACTION_NONE
    assert projection["next_action"]["enabled"] is False
