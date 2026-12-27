from __future__ import annotations

"""Read-only C-end next-step projection for the existing Gameplay product surface.

A0.14 does not create a second guide/workflow.  It consumes already-existing
Project / Gameplay / learning facts and answers one question inside the Gameplay
Workbench: "what should the human do next?"

Every returned action is a navigation hint to an already-existing product
button/surface.  This module owns no mutation, training, review, admission,
RuntimePlan, Runner, Capture, input, PP1, Goal, or scheduler authority.
"""

from copy import deepcopy
import time
from typing import Any, Mapping, Sequence

from automation_studio.scene_state_source import project_scene_state_age_validity


GAMEPLAY_GUIDED_PROGRESSION_SCHEMA = "gameplay_cend_guided_progression_v0_1"
GAMEPLAY_GUIDED_PROGRESSION_CONTRACT = (
    "readonly_next_step_projection_over_existing_project_gameplay_learning_pp1_goal_"
    "preflight_and_session_facts_navigation_only_no_second_guide_no_workflow_truth_"
    "no_mutation_no_review_no_admission_no_runtimeplan_no_runner_no_capture_no_input_"
    "no_scheduler_no_backend_selection_no_silent_fallback_v0_1"
)

STATUS_COMPLETE = "COMPLETE"
STATUS_NEEDS_HUMAN = "NEEDS_HUMAN"
STATUS_READY = "READY"
STATUS_BLOCKED = "BLOCKED"
STATUS_ACTIVE = "ACTIVE"

ACTION_NONE = "none"
ACTION_RETURN_PROJECT_GUIDE = "return_project_guide"
ACTION_CONFIGURE_OBSERVATION = "configure_observation"
ACTION_OBSERVE_SCENE = "observe_scene"
ACTION_PREPARE_GOAL_MEASUREMENT = "prepare_goal_measurement"
ACTION_AUTHOR_BODY_ACTION = "author_body_action"
ACTION_OPEN_BODY_VOCABULARY = "open_body_vocabulary"
ACTION_CREATE_PP1 = "create_pp1"
ACTION_ADD_GOAL = "add_goal"
ACTION_RUN_PREFLIGHT = "run_preflight"
ACTION_START_PLAYER1 = "start_player1"

TERMINAL_GOAL_SUCCESS_REASONS = frozenset(
    {
        "PRACTICE_SESSION_ALL_GOALS_SATISFIED",
        "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS",
    }
)


def _mapping(value: Any) -> dict[str, Any]:
    return deepcopy(dict(value)) if isinstance(value, Mapping) else {}


def _sequence_of_mappings(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    return [deepcopy(dict(item)) for item in value if isinstance(item, Mapping)]


def _text(value: Any) -> str:
    return str(value or "").strip()


def _locator_key(value: Any) -> str:
    return _text(value).replace("\\", "/").casefold()



def _path_list(value: Any) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    return [_text(item) for item in value if _text(item)]


def _normalized_path_list(value: Any) -> list[str]:
    return [_locator_key(item) for item in _path_list(value)]


def _layer_fingerprint_map(value: Any) -> dict[str, str]:
    rows = _sequence_of_mappings(value)
    result: dict[str, str] = {}
    for row in rows:
        path = _locator_key(row.get("path"))
        sha = _text(row.get("sha256"))
        if path and sha:
            result[path] = sha
    return result


def _project_observation_layer_stack_matches(
    project: Mapping[str, Any],
    environment: Mapping[str, Any],
) -> bool:
    expected_paths = _normalized_path_list(project.get("observation_layer_paths", []))
    expected_rows_present = isinstance(project.get("observation_layers"), Sequence)
    if not expected_paths and not expected_rows_present:
        return True

    runtime_paths = _normalized_path_list(environment.get("observation_layer_paths", []))
    if expected_paths != runtime_paths:
        return False

    expected_path_set = set(expected_paths)
    expected_fingerprints = {
        path: sha
        for path, sha in _layer_fingerprint_map(
            project.get("observation_layers", [])
        ).items()
        if path in expected_path_set
    }
    if not expected_fingerprints:
        return True
    configured_identity = _mapping(environment.get("configured_source_identity"))
    runtime_fingerprints = _layer_fingerprint_map(
        configured_identity.get("observation_layers", [])
    )
    return expected_fingerprints == runtime_fingerprints


def _last_observation_matches_configured_source(
    environment: Mapping[str, Any],
) -> bool:
    configured = _mapping(environment.get("configured_source_identity"))
    observed = _mapping(environment.get("last_observation_source_identity"))
    if not configured or not observed:
        # Backward-compatible projection for historical/unit facts that predate
        # exact source-revision identity. Current Resident snapshots always
        # provide both identities once an observation has been published.
        return True
    return bool(
        _locator_key(configured.get("source_blueprint_path"))
        == _locator_key(observed.get("source_blueprint_path"))
        and _text(configured.get("sha256")) == _text(observed.get("sha256"))
        and _text(configured.get("observation_layer_stack_sha256"))
        == _text(observed.get("observation_layer_stack_sha256"))
        and _layer_fingerprint_map(configured.get("observation_layers", []))
        == _layer_fingerprint_map(observed.get("observation_layers", []))
    )


def _stage(stage_id: str, title: str, status: str, summary: str) -> dict[str, Any]:
    return {
        "stage_id": stage_id,
        "title": title,
        "status": status,
        "summary": summary,
    }


def _observation_status(
    facts: Mapping[str, Any], visual: Mapping[str, Any], *, now_ms: float,
    project_ready: bool, target_ready: bool, target_matches: bool,
    source_matches: bool, layers_match: bool, configured: bool,
) -> dict[str, Any]:
    """Human wording over the same read-only facts; never an admission result."""
    environment = _mapping(facts.get("environment"))
    published = _mapping(environment.get("last_observation"))
    scene = _mapping(published.get("scene_state")) or _mapping(_mapping(facts.get("observation")).get("scene_state"))
    age = project_scene_state_age_validity(scene, now_ms=now_ms)
    source_identity_known = bool(environment.get("configured_source_identity")
                                 and environment.get("last_observation_source_identity"))
    source_current = source_identity_known and _last_observation_matches_configured_source(environment)
    mode = _text(environment.get("configured_mode"))
    worker = environment.get("observation_thread_alive") is True
    active_task = environment.get("active_task") is True
    matched = project_ready and source_matches and layers_match
    current = bool(age.is_current and source_current and configured and matched and target_matches)
    view_mode = _text(visual.get("view_mode"))
    overlay = _mapping(visual.get("overlay"))
    read_rejected = view_mode == "LIVE" and visual.get("read_rejected") is True
    if view_mode == "REPLAY":
        pixels = "回放保存画面，不是当前游戏画面"
    elif view_mode == "FROZEN":
        pixels = "已冻结，仅供查看/选取；不是持续更新的实时画面"
    elif view_mode == "STOPPED":
        pixels = "实时画面订阅已停止，不会自动获取新画面"
    elif visual.get("frame_present") is True:
        pixels = "已收到当前授权窗口画面；不等于正式观察或行动已获准"
    else:
        pixels = "当前没有可显示的游戏画面；不会用旧窗口画面代替"
    if active_task:
        running = "观察权限已移交运行任务，独立观察暂停"
    elif not configured:
        running = "未启用"
    elif mode == "LOW_FREQUENCY":
        running = "持续观察正在运行" if worker else "已配置持续观察，但观察服务当前未运行"
    elif mode == "ON_DEMAND":
        running = "按需观察已启用，仅请求时运行（不会一直识别）"
    else:
        running = "运行状态尚未确认"
    if not project_ready:
        membership = "当前项目尚未准备好窗口或观察资源"
    elif not source_matches:
        membership = "不匹配：后台仍在使用其他观察来源，不能当作当前项目观察"
    elif not layers_match:
        membership = "不匹配：已配置来源的识别/测量层与当前项目不同"
    else:
        membership = "已配置来源与当前项目一致（仍需有效的新观察结果）"
    if not matched or not target_matches:
        recognition = "不可用于当前项目：窗口或观察来源不匹配"
    elif not configured:
        recognition = "尚未开始，不能从画面可见推断识别已运行"
    elif not source_identity_known:
        recognition = "最新正式结果的来源身份尚未确认，不能认定为当前项目识别"
    elif not source_current:
        recognition = "最近结果来自旧观察配置，不能用于当前项目"
    elif not age.is_current or _text(overlay.get("state")) == "STALE":
        recognition = "旧识别已过期，不能作为当前目标事实" if age.status == "STALE" or _text(overlay.get("state")) == "STALE" else "尚无时效已确认的正式识别结果"
    elif visual.get("frame_present") is True and _text(overlay.get("state")) == "CURRENT" and overlay.get("overlays"):
        recognition = f"当前画面有 {len(overlay['overlays'])} 个同帧有效识别框"
    else:
        entities = _sequence_of_mappings(scene.get("entities", []))
        recognition = (f"正式观察记录 {len(entities)} 个对象；尚未关联当前画面的有效识别框" if entities
                       else "当前没有可确认的目标识别结果；可能尚未识别或未检出，不等于证明目标消失")
    reason = ""
    if not project_ready:
        reason = "当前项目的窗口/观察资源尚未准备好。"
    elif not target_ready:
        reason = "游戏窗口尚未绑定或已不可用，请先恢复窗口绑定。"
    elif not target_matches:
        reason = "当前绑定窗口不属于此项目，不能沿用其他窗口的观察或动作授权。"
    elif not source_matches or not layers_match:
        reason = "观察来源与当前项目不一致，切换项目不会自动切换观察来源。"
    elif not configured:
        reason = "当前项目的正式观察尚未启用。"
    elif mode == "LOW_FREQUENCY" and not worker and not active_task:
        reason = "持续观察服务当前未运行，保留的画面/识别不能证明它仍在工作。"
    elif read_rejected:
        reason = "当前窗口画面未通过来源或时效校验，旧画面已清除；请重新观察。"
    elif not current and not active_task:
        reason = "当前缺少有效的新识别结果；旧画面和旧识别不能用于本次行动。"
    return {
        "rows": [
            {"label": "游戏窗口", "text": "已绑定" if target_ready else "未绑定或当前不可用"},
            {"label": "实时画面", "text": pixels},
            {"label": "正式观察", "text": running},
            {"label": "项目匹配", "text": membership},
            {"label": "目标识别", "text": recognition},
        ],
        "primary_reason": reason,
        "needs_fresh_observation": bool(project_ready and target_matches and configured and matched and (not current or read_rejected)),
        "worker_stopped": bool(configured and mode == "LOW_FREQUENCY" and not worker and not active_task),
        "current_observation": current,
        "read_only": True,
        "execution_authority": False,
    }


def _action(action_id: str, label: str, summary: str, *, enabled: bool = True) -> dict[str, Any]:
    return {
        "action_id": action_id,
        "label": label,
        "summary": summary,
        "enabled": bool(enabled and action_id != ACTION_NONE),
    }


def _first_preflight_error(preflight: Mapping[str, Any]) -> tuple[str, str]:
    errors = preflight.get("errors", [])
    if not isinstance(errors, list):
        return "", ""
    for raw in errors:
        if isinstance(raw, Mapping):
            return _text(raw.get("code")), _text(raw.get("detail"))
    return "", ""


def _read_scene_path(scene_state: Mapping[str, Any], scene_path: str) -> tuple[bool, Any]:
    current: Any = scene_state
    for segment in [item for item in str(scene_path or "").split(".") if item]:
        if not isinstance(current, Mapping) or segment not in current:
            return False, None
        current = current[segment]
    return True, current


def _measurement_key_from_goal_scene_path(scene_path: str) -> str:
    parts = [item for item in _text(scene_path).split(".") if item]
    if len(parts) == 3 and parts[0] == "measurements" and parts[2] == "value":
        return parts[1]
    return ""


def _project_has_meter_layer(
    project: Mapping[str, Any],
    measurement_key: str,
) -> bool:
    key = _text(measurement_key).lower()
    if not key:
        return False
    expected_layer_key = "meter." + key
    return any(
        _text(item.get("layer_key")).lower() == expected_layer_key
        and bool(item.get("enabled", True))
        for item in _sequence_of_mappings(project.get("observation_layers", []))
    )


def _transition_goal_scene_issues(
    goals: Sequence[Mapping[str, Any]],
    scene_state: Mapping[str, Any] | None,
) -> list[dict[str, str]]:
    scene = dict(scene_state or {})
    issues: list[dict[str, str]] = []
    for raw in goals:
        if not isinstance(raw, Mapping):
            continue
        goal = dict(raw)
        operator = _text(goal.get("operator"))
        if not operator.startswith("delta_"):
            continue
        scene_path = _text(goal.get("scene_path"))
        found, actual = _read_scene_path(scene, scene_path)
        if not found:
            issues.append(
                {
                    "goal_spec_id": _text(goal.get("goal_spec_id")),
                    "scene_path": scene_path,
                    "reason": "TRANSITION_BASELINE_PATH_MISSING",
                }
            )
        elif isinstance(actual, bool) or not isinstance(actual, (int, float)):
            issues.append(
                {
                    "goal_spec_id": _text(goal.get("goal_spec_id")),
                    "scene_path": scene_path,
                    "reason": "TRANSITION_BASELINE_NOT_NUMERIC",
                }
            )
    return issues


def build_gameplay_guided_progression(
    *,
    project_context: Mapping[str, Any] | None,
    runtime_facts: Mapping[str, Any] | None,
    body_vocabulary: Mapping[str, Any] | None,
    installed_capabilities: Mapping[str, Any] | None,
    verified_skill_status: Mapping[str, Any] | None,
    selected_pp1: Mapping[str, Any] | None,
    goal_drafts: Sequence[Mapping[str, Any]] = (),
    last_preflight: Mapping[str, Any] | None = None,
    visual_view: Mapping[str, Any] | None = None,
    now_ms: float | None = None,
) -> dict[str, Any]:
    """Project one normal-user Gameplay path without mutating any product fact."""

    project = _mapping(project_context)
    facts = _mapping(runtime_facts)
    target = _mapping(facts.get("target"))
    observation = _mapping(facts.get("observation"))
    environment = _mapping(facts.get("environment"))
    session = _mapping(facts.get("session"))
    last_episode = _mapping(facts.get("last_episode"))
    vocabulary = _mapping(body_vocabulary)
    installed = _mapping(installed_capabilities)
    verified = _mapping(verified_skill_status)
    pp1 = _mapping(selected_pp1)
    goals = _sequence_of_mappings(goal_drafts)
    preflight = _mapping(last_preflight)

    stages: list[dict[str, Any]] = []
    hard_blocked = False

    observation_project_ready = bool(
        project.get("observation_blueprint_configured", False)
        and _text(project.get("observation_blueprint_status")) == "RESOLVED"
        and _text(project.get("observation_blueprint_path"))
    )
    expected_target_profile = _text(project.get("window_target_profile_id"))
    project_target_ready = bool(
        project.get("window_target_configured", False)
        and _text(project.get("window_target_status")) == "RESOLVED"
        and expected_target_profile
    )
    runtime_target_ready = _text(target.get("status")) == "BOUND_RESOLVED"
    active_target_profile = _text(target.get("profile_id"))
    target_matches_project = bool(
        runtime_target_ready
        and (
            not expected_target_profile
            or active_target_profile == expected_target_profile
        )
    )
    configured_mode = _text(environment.get("configured_mode"))
    expected_observation_path = _text(project.get("observation_blueprint_path"))
    runtime_observation_path = _text(environment.get("source_blueprint_path"))
    observation_source_matches = bool(
        expected_observation_path
        and runtime_observation_path
        and _locator_key(expected_observation_path) == _locator_key(runtime_observation_path)
    )
    observation_layer_stack_matches = _project_observation_layer_stack_matches(
        project,
        environment,
    )
    runtime_observation_ready = bool(
        observation_project_ready
        and configured_mode not in {"", "DISABLED"}
        and observation_source_matches
        and observation_layer_stack_matches
    )
    scene_seen = bool(
        (
            _mapping(observation.get("scene_state"))
            or int(environment.get("observation_count", 0) or 0) > 0
        )
        and _last_observation_matches_configured_source(environment)
    )

    if not observation_project_ready or not project_target_ready:
        missing = []
        if not observation_project_ready:
            missing.append("观察配置")
        if not project_target_ready:
            missing.append("项目窗口")
        stages.append(
            _stage(
                "perception",
                "连接画面与识别",
                STATUS_BLOCKED,
                "项目还缺少：" + " / ".join(missing)
                + "。这只限制项目编辑与执行；只读 Live 可独立观察当前 Resident 已授权窗口。保存资源时请明确选择 Project，再继续 PJF9 引导。",
            )
        )
        hard_blocked = True
        missing_text = " / ".join(missing)
        next_action = _action(
            ACTION_RETURN_PROJECT_GUIDE,
            "打开项目指南",
            "在主页的项目指南中补齐 " + missing_text + "。",
        )
    elif not target_matches_project:
        stages.append(
            _stage(
                "perception",
                "连接画面与识别",
                STATUS_BLOCKED,
                "全局绑定的窗口与项目登记的窗口不一致。可只读查看已授权画面，试跑和保存项目前请先核对窗口。",
            )
        )
        hard_blocked = True
        next_action = _action(
            ACTION_RETURN_PROJECT_GUIDE,
            "核对项目窗口",
            "在项目指南中选择与全局绑定一致的窗口。",
        )
    elif not runtime_observation_ready:
        if not runtime_observation_path or configured_mode in {"", "DISABLED"}:
            detail = "Project Observation 已存在，但 Resident 当前还没有启用这条观察链。"
        elif not observation_source_matches:
            detail = (
                "全局观察配置与当前项目选择不一致。"
                "不会把另一条观察链当成已准备。"
            )
        else:
            detail = (
                "当前识别图层与项目不一致，请重新启用项目的观察配置。"
            )
        stages.append(
            _stage(
                "perception",
                "连接画面与识别",
                STATUS_NEEDS_HUMAN,
                detail,
            )
        )
        next_action = _action(
            ACTION_CONFIGURE_OBSERVATION,
            "启用本项目观察",
            "使用当前项目保存的观察配置。此操作会影响共享观察来源，须由你确认；现在尚未切换。",
        )
    elif not scene_seen:
        stages.append(
            _stage(
                "perception",
                "连接画面与识别",
                STATUS_NEEDS_HUMAN,
                "已配置观察，请读取一次当前画面以确认可以识别。",
            )
        )
        next_action = _action(
            ACTION_OBSERVE_SCENE,
            "观察一次当前游戏",
            "读取当前画面和识别结果，不发送输入。",
        )
    else:
        stages.append(
            _stage(
                "perception",
                "连接画面与识别",
                STATUS_COMPLETE,
                "已确认项目观察配置、目标窗口和实际画面。",
            )
        )
        next_action = _action(ACTION_NONE, "", "", enabled=False)

    usable_body_entries = [
        item
        for item in _sequence_of_mappings(vocabulary.get("entries", []))
        if bool(item.get("usable_in_current_target", False))
    ]
    installed_selectable_count = int(installed.get("selectable_count", 0) or 0)
    installed_choice_count = int(installed.get("choice_count", 0) or 0)
    pending_review_count = int(verified.get("pending_review_count", 0) or 0)
    pp1_capability_ids = [
        _text(item)
        for item in list(pp1.get("capability_ids", []) or [])
        if _text(item)
    ]
    reusable_skill_ready = bool(
        installed_selectable_count > 0
        or pp1_capability_ids
    )

    if reusable_skill_ready:
        stages.append(
            _stage(
                "skill",
                "准备可复用动作",
                STATUS_COMPLETE,
                (
                    f"有 {installed_selectable_count} 个已安装技能可加入练习许可。"
                    if installed_selectable_count > 0
                    else "当前选择的 PP1 已经引用已安装 capability。"
                ),
            )
        )
    elif pending_review_count > 0:
        stages.append(
            _stage(
                "skill",
                "准备可复用动作",
                STATUS_NEEDS_HUMAN,
                f"有 {pending_review_count} 个已验证动作等待人工审核。",
            )
        )
        if next_action["action_id"] == ACTION_NONE and not hard_blocked:
            next_action = _action(
                ACTION_OPEN_BODY_VOCABULARY,
                "审核已验证技能",
                "打开动作列表，逐项审核效果已验证的技能。",
            )
    elif usable_body_entries:
        stages.append(
            _stage(
                "skill",
                "准备可复用动作",
                STATUS_NEEDS_HUMAN,
                f"当前窗口有 {len(usable_body_entries)} 个可用的基础动作，但尚无已安装的试跑技能。",
            )
        )
        if next_action["action_id"] == ACTION_NONE and not hard_blocked:
            next_action = _action(
                ACTION_OPEN_BODY_VOCABULARY,
                "验证动作效果",
                "先试验动作效果，再审核通过验证的技能。",
            )
    elif _text(project.get("gameplay_blueprint_path")):
        stages.append(
            _stage(
                "skill",
                "准备可复用动作",
                STATUS_NEEDS_HUMAN,
                "项目已有试跑蓝图，请先登记基础动作或安装已验证的技能。",
            )
        )
        if next_action["action_id"] == ACTION_NONE and not hard_blocked:
            next_action = _action(
                ACTION_OPEN_BODY_VOCABULARY,
                "复用项目动作",
                "从本项目的试跑蓝图导入动作。",
            )
    else:
        stages.append(
            _stage(
                "skill",
                "准备可复用动作",
                STATUS_NEEDS_HUMAN,
                (
                    "当前没有可复用的已安装技能。"
                    + (
                        f" 能力库中有 {installed_choice_count} 个技能，暂无适用于当前条件的选项。"
                        if installed_choice_count
                        else ""
                    )
                ),
            )
        )
        if next_action["action_id"] == ACTION_NONE and not hard_blocked:
            next_action = _action(
                ACTION_AUTHOR_BODY_ACTION,
                "登记基础动作",
                "登记基础按键动作后，还需实测验证效果。",
            )

    pp1_ready = bool(
        _text(pp1.get("profile_id"))
        and bool(pp1.get("enabled", False))
        and pp1_capability_ids
        and (
            not active_target_profile
            or _text(pp1.get("target_profile_id")) == active_target_profile
        )
    )
    if pp1_ready:
        stages.append(
            _stage(
                "permission",
                "设置练习许可",
                STATUS_COMPLETE,
                f"当前练习许可已启用，允许使用 {len(pp1_capability_ids)} 个技能。",
            )
        )
    else:
        stages.append(
            _stage(
                "permission",
                "设置练习许可",
                STATUS_NEEDS_HUMAN,
                "当前窗口还没有启用包含技能的练习许可。",
            )
        )
        if next_action["action_id"] == ACTION_NONE and reusable_skill_ready and not hard_blocked:
            next_action = _action(
                ACTION_CREATE_PP1,
                "设置练习许可",
                "请从已安装技能中选择，并设置允许的操作与次数。",
            )

    observed_scene = (
        dict(observation.get("scene_state") or {})
        if isinstance(observation.get("scene_state"), Mapping)
        else {}
    )
    transition_goal_issues = _transition_goal_scene_issues(goals, observed_scene)
    session_id = _text(session.get("session_id"))
    session_state = _text(session.get("state")) or "IDLE"
    session_reason = _text(session.get("reason"))
    session_terminal = bool(session.get("terminal", False))
    terminal_goal_success = bool(
        session_id
        and session_terminal
        and session_reason in TERMINAL_GOAL_SUCCESS_REASONS
    )

    if terminal_goal_success and goals:
        stages.append(
            _stage(
                "goal",
                "告诉 Koyori 想完成什么",
                STATUS_COMPLETE,
                "本次实跑已验证目标达成。目标消失后无法读取原数值，不影响本次已有的验证结果。",
            )
        )
    elif goals and transition_goal_issues:
        first_issue = transition_goal_issues[0]
        missing_scene_path = _text(first_issue.get("scene_path"))
        measurement_key = (
            _measurement_key_from_goal_scene_path(missing_scene_path)
            if _text(first_issue.get("reason")) == "TRANSITION_BASELINE_PATH_MISSING"
            else ""
        )
        meter_layer_exists = bool(
            measurement_key
            and _project_has_meter_layer(project, measurement_key)
        )
        if measurement_key and meter_layer_exists:
            goal_summary = (
                "已有数值条图层，但暂时读不到数值。请先恢复目标或血条，再次观察，无需重复标定。"
                f" Advanced path={missing_scene_path}"
            )
        elif measurement_key:
            goal_summary = (
                "本次目标需要动作前的数值。重复观察不会增加缺少的测量，请先冻结画面并标定数值条。"
                f" Advanced path={missing_scene_path}"
            )
        else:
            goal_summary = (
                "本次目标需要比较动作前后的数值变化，当前画面没有可用的动作前基准。"
                "先把游戏切到这个效果实际可测量的场景，再重新观察。"
                f" Advanced path={missing_scene_path or '-'}"
            )
        stages.append(
            _stage(
                "goal",
                "告诉 Koyori 想完成什么",
                STATUS_NEEDS_HUMAN,
                goal_summary,
            )
        )
        if next_action["action_id"] == ACTION_NONE and not hard_blocked:
            if measurement_key and meter_layer_exists:
                next_action = _action(
                    ACTION_OBSERVE_SCENE,
                    "重新观察可测目标",
                    "已有数值条图层。请恢复目标或血条，再次读取当前画面，无需重复标定。",
                )
            elif measurement_key:
                next_action = _action(
                    ACTION_PREPARE_GOAL_MEASUREMENT,
                    "准备目标测量",
                    f"冻结画面并框选区域，再点击「制作数值条测量…」。测量名称 {measurement_key} 将自动带入。",
                )
                next_action["measurement_key"] = measurement_key
            else:
                next_action = _action(
                    ACTION_OBSERVE_SCENE,
                    "重新观察目标场景",
                    "请先让目标出现在画面中，再读取一次当前场景。此操作不会发送输入。",
                )
    elif goals:
        stages.append(
            _stage(
                "goal",
                "告诉 Koyori 想完成什么",
                STATUS_COMPLETE,
                f"当前测试已经有 {len(goals)} 个 Goal。",
            )
        )
    else:
        stages.append(
            _stage(
                "goal",
                "告诉 Koyori 想完成什么",
                STATUS_NEEDS_HUMAN,
                "请至少选择一个可从当前画面验证的目标。",
            )
        )
        if next_action["action_id"] == ACTION_NONE and pp1_ready and not hard_blocked:
            next_action = _action(
                ACTION_ADD_GOAL,
                "添加一个目标",
                "选择已获许可的技能，并明确要验证的效果。",
            )

    current_goal_ids = [
        _text(item.get("goal_spec_id"))
        for item in goals
        if _text(item.get("goal_spec_id"))
    ]
    preflight_goal_ids = [
        _text(item)
        for item in list(preflight.get("goal_spec_ids", []) or [])
        if _text(item)
    ]
    current_layer_paths = _normalized_path_list(
        environment.get("observation_layer_paths", [])
    )
    preflight_layer_paths = _normalized_path_list(
        preflight.get("observation_layer_paths", [])
    )
    configured_identity = _mapping(environment.get("configured_source_identity"))
    current_layer_stack_sha256 = _text(
        configured_identity.get("observation_layer_stack_sha256")
    )
    preflight_layer_stack_sha256 = _text(
        preflight.get("observation_layer_stack_sha256")
    )
    layer_preflight_identity_current = bool(
        current_layer_paths == preflight_layer_paths
        and current_layer_stack_sha256 == preflight_layer_stack_sha256
    )
    preflight_identity_current = bool(
        not hard_blocked
        and runtime_observation_ready
        and target_matches_project
        and pp1_ready
        and bool(goals)
        and not transition_goal_issues
        and _text(preflight.get("window_target_profile_id")) == active_target_profile
        and _locator_key(preflight.get("observation_source_blueprint_path"))
        == _locator_key(expected_observation_path)
        and layer_preflight_identity_current
        and _text(preflight.get("permission_profile_id")) == _text(pp1.get("profile_id"))
        and int(preflight.get("permission_revision", 0) or 0)
        == int(pp1.get("profile_revision", 0) or 0)
        and preflight_goal_ids == current_goal_ids
    )
    preflight_reported_ready = bool(preflight.get("ready", False))
    preflight_ready = bool(preflight_reported_ready and preflight_identity_current)
    preflight_error_code, preflight_error_detail = _first_preflight_error(preflight)
    if terminal_goal_success:
        stages.append(
            _stage(
                "preflight",
                "开始前检查",
                STATUS_COMPLETE,
                "本次试跑已通过预检并验证最终效果。动作后的场景变化不影响本次结果。",
            )
        )
    elif transition_goal_issues:
        stages.append(
            _stage(
                "preflight",
                "开始前检查",
                STATUS_BLOCKED,
                "当前画面缺少动作前的基准值，真实输入保持锁定。",
            )
        )
        if next_action["action_id"] == ACTION_NONE and not hard_blocked:
            first_issue = transition_goal_issues[0]
            missing_scene_path = _text(first_issue.get("scene_path"))
            measurement_key = (
                _measurement_key_from_goal_scene_path(missing_scene_path)
                if _text(first_issue.get("reason")) == "TRANSITION_BASELINE_PATH_MISSING"
                else ""
            )
            meter_layer_exists = bool(
                measurement_key
                and _project_has_meter_layer(project, measurement_key)
            )
            if measurement_key and meter_layer_exists:
                next_action = _action(
                    ACTION_OBSERVE_SCENE,
                    "重新观察可测目标",
                    "已有数值条图层。请恢复目标或血条，再次读取当前画面，无需重复标定。",
                )
            elif measurement_key:
                next_action = _action(
                    ACTION_PREPARE_GOAL_MEASUREMENT,
                    "准备目标测量",
                    f"冻结画面并框选区域，再点击「制作数值条测量…」。测量名称 {measurement_key} 将自动带入。",
                )
                next_action["measurement_key"] = measurement_key
            else:
                next_action = _action(
                    ACTION_OBSERVE_SCENE,
                    "重新观察目标场景",
                    "请先让目标出现在画面中，再读取一次当前场景。此操作不会发送输入。",
                )
    elif preflight_ready:
        stages.append(
            _stage(
                "preflight",
                "开始前检查",
                STATUS_COMPLETE,
                "窗口、观察、练习许可、目标、预算与可用技能均已通过预检。",
            )
        )
    elif preflight_reported_ready and not preflight_identity_current:
        stages.append(
            _stage(
                "preflight",
                "开始前检查",
                STATUS_READY if not hard_blocked and pp1_ready and bool(goals) else STATUS_BLOCKED,
                "窗口、观察配置（含图层）、练习许可或目标已变化，请重新预检。",
            )
        )
        if (
            next_action["action_id"] == ACTION_NONE
            and not hard_blocked
            and pp1_ready
            and bool(goals)
        ):
            next_action = _action(
                ACTION_RUN_PREFLIGHT,
                "重新检查是否可以开始",
                "重新检查当前窗口、技能和目标是否就绪。",
            )
    elif preflight:
        stages.append(
            _stage(
                "preflight",
                "开始前检查",
                STATUS_BLOCKED,
                "上次预检未通过 · "
                + (preflight_error_code or "UNKNOWN")
                + (f" · {preflight_error_detail}" if preflight_error_detail else ""),
            )
        )
        if next_action["action_id"] == ACTION_NONE and not hard_blocked:
            repair_action = ACTION_RUN_PREFLIGHT
            repair_label = "重新检查是否可以开始"
            if preflight_error_code == "OBSERVATION_NOT_CONFIGURED":
                repair_action = ACTION_CONFIGURE_OBSERVATION
                repair_label = "启用当前观察配置"
            elif preflight_error_code == "GAMEPLAY_GOALS_REQUIRED":
                repair_action = ACTION_ADD_GOAL
                repair_label = "添加一个目标"
            elif preflight_error_code.startswith("PP1_") or preflight_error_code.startswith("GOAL_CAPABILITY_"):
                repair_action = ACTION_CREATE_PP1
                repair_label = "核对练习许可"
            elif preflight_error_code in {"WINDOW_TARGET_NOT_RESOLVED", "PRIVILEGE_LEVEL_MISMATCH"}:
                repair_action = ACTION_NONE
                repair_label = "核对窗口与权限"
            next_action = _action(
                repair_action,
                repair_label,
                "请在试跑结果中查看检查未通过的原因。",
                enabled=repair_action != ACTION_NONE,
            )
    else:
        stages.append(
            _stage(
                "preflight",
                "开始前检查",
                STATUS_READY if pp1_ready and bool(goals) else STATUS_BLOCKED,
                (
                    "可开始预检，检查本次试跑的全部条件。"
                    if pp1_ready and goals
                    else "请先准备技能、练习许可和目标。"
                ),
            )
        )
        if next_action["action_id"] == ACTION_NONE and pp1_ready and goals and not hard_blocked:
            next_action = _action(
                ACTION_RUN_PREFLIGHT,
                "检查是否可以开始",
                "只读取现有产品事实，不执行输入。",
            )

    active_session = bool(session_id and not session_terminal and session_state not in {"", "IDLE"})

    if terminal_goal_success:
        stages.append(
            _stage(
                "player1",
                "受控试跑",
                STATUS_COMPLETE,
                f"已验证本次试跑达到目标。请核对右侧结果。{session_reason}",
            )
        )
        next_action = _action(
            ACTION_NONE,
            "本轮试跑已完成",
            "如需再试，请先恢复可以测量目标的场景。",
            enabled=False,
        )
    elif active_session:
        stages.append(
            _stage(
                "player1",
                "受控试跑",
                STATUS_ACTIVE,
                f"试跑正在进行中（{session_state}）。此处只显示进度，不会重复启动。",
            )
        )
        next_action = _action(
            ACTION_NONE,
            "试跑进行中",
            "使用右侧控制区暂停、继续、接管或停止。",
            enabled=False,
        )
    elif preflight_ready:
        previous = ""
        retry_label = "开始试跑"
        retry_summary = "使用已选窗口、许可和目标开始受控试跑。"
        if session_terminal and session_id:
            outcome = _text(last_episode.get("outcome_class")) or "无"
            session_reason = _text(session.get("reason")) or "未提供"
            previous = (
                f"上次试跑已结束 · {session_state}"
                f" · reason={session_reason} · latest_episode={outcome}。"
                "请在右侧分别核对整次试跑和最后一次动作的结果。"
            )
            retry_label = "再试一次"
            retry_summary = (
                "上一轮结果已保留。请先核对右侧的结果和验证结论，再开始新一轮试跑。"
            )
        stages.append(
            _stage(
                "player1",
                "受控试跑",
                STATUS_READY,
                previous or "已完成启动前的检查。",
            )
        )
        if next_action["action_id"] == ACTION_NONE and not hard_blocked:
            next_action = _action(
                ACTION_START_PLAYER1,
                retry_label,
                retry_summary,
            )
    else:
        stages.append(
            _stage(
                "player1",
                "受控试跑",
                STATUS_BLOCKED,
                "通过预检后才可启动试跑。",
            )
        )

    completed_count = sum(1 for item in stages if item["status"] == STATUS_COMPLETE)
    observation_status = _observation_status(
        facts, _mapping(visual_view), now_ms=time.monotonic() * 1000 if now_ms is None else now_ms,
        project_ready=observation_project_ready and project_target_ready,
        target_ready=runtime_target_ready, target_matches=target_matches_project,
        source_matches=observation_source_matches, layers_match=observation_layer_stack_matches,
        configured=configured_mode not in {"", "DISABLED"},
    )
    # A presentation hint may request the existing Observe entry, but never
    # starts it. Terminal results and active-session controls retain priority.
    if (visual_view is not None and not active_session and not session_terminal
            and next_action["action_id"] not in {ACTION_RETURN_PROJECT_GUIDE, ACTION_CONFIGURE_OBSERVATION}):
        if observation_status["worker_stopped"]:
            next_action = _action(ACTION_CONFIGURE_OBSERVATION, "重新启用本项目观察",
                                  "通过原配置入口重新确认；不会自动重启或更换观察来源。")
        elif observation_status["needs_fresh_observation"]:
            next_action = _action(ACTION_OBSERVE_SCENE, "获取一次新的正式观察",
                                  "仅在点击后请求原观察服务；不会发送输入或自动重试。")
    reason = observation_status["primary_reason"]
    if _text(_mapping(visual_view).get("view_mode")) == "REPLAY":
        action_text = "当前是回放保存画面，仅供查看，不能从此状态启动真实动作。"
    elif active_session:
        action_text = "任务正在运行；使用现有暂停/接管/停止按钮。观察状态不代表额外输入授权。"
    elif reason:
        action_text = "暂不能执行：" + reason
    elif next_action["action_id"] == ACTION_START_PLAYER1:
        action_text = "可以进入启动确认；仍须正式授权与最终检查，尚未执行动作。"
    else:
        action_text = "尚未启动动作；下一步：" + (_text(next_action.get("label")) or "请查看任务结果")
    observation_status["rows"].append({"label": "能否行动", "text": action_text})
    return {
        "schema": GAMEPLAY_GUIDED_PROGRESSION_SCHEMA,
        "contract": GAMEPLAY_GUIDED_PROGRESSION_CONTRACT,
        "ok": True,
        "stages": stages,
        "completed_stage_count": completed_count,
        "stage_count": len(stages),
        "next_action": next_action,
        "observation_status": observation_status,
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


def gameplay_guided_progression_authority_facts() -> dict[str, bool]:
    return {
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


__all__ = [
    "ACTION_ADD_GOAL",
    "ACTION_AUTHOR_BODY_ACTION",
    "ACTION_CONFIGURE_OBSERVATION",
    "ACTION_CREATE_PP1",
    "ACTION_NONE",
    "ACTION_OBSERVE_SCENE",
    "ACTION_PREPARE_GOAL_MEASUREMENT",
    "ACTION_OPEN_BODY_VOCABULARY",
    "ACTION_RETURN_PROJECT_GUIDE",
    "ACTION_RUN_PREFLIGHT",
    "ACTION_START_PLAYER1",
    "GAMEPLAY_GUIDED_PROGRESSION_CONTRACT",
    "GAMEPLAY_GUIDED_PROGRESSION_SCHEMA",
    "STATUS_ACTIVE",
    "STATUS_BLOCKED",
    "STATUS_COMPLETE",
    "STATUS_NEEDS_HUMAN",
    "STATUS_READY",
    "build_gameplay_guided_progression",
    "gameplay_guided_progression_authority_facts",
]
