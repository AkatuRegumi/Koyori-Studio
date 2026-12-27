from __future__ import annotations

"""Detachable normal-user control surface for PP1/AP1/AP2/LF1/CP1.

This module is deliberately a UI adapter over :class:`KoyoriDesktopShellController`.
It does not own or import Blueprint compilation, RuntimePlan, Runner, Resident
or input implementations.  Standing permission authoring and practice-session
commands are sent through the existing authenticated Resident typed-control
surface; AP2/LF1/CP1 are read-only projections.

PySide6 is imported only inside ``open_practice_control_center`` so the pure
request-building helpers remain importable in headless focused tests.
"""

from copy import deepcopy
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from automation_studio.environment_goal_contract import REQUEST_SIDE_EFFECT_CLASSES
from automation_studio.practice_permission import (
    MAX_PRACTICE_ACTIONS,
    MAX_PRACTICE_FAILURES,
    MAX_PRACTICE_SESSION_DURATION_MS,
    PRACTICE_PERMISSION_PROFILE_CONTRACT,
    PRACTICE_PERMISSION_PROFILE_SCHEMA,
)
from automation_studio.supervised_autonomous_practice import (
    MAX_INTER_GOAL_DELAY_MS,
    PRACTICE_COMPLETION_BUDGET_BOUND,
    PRACTICE_COMPLETION_STEPWISE,
    PRACTICE_COMPLETION_POLICIES,
    PRACTICE_GOAL_SPEC_SCHEMA,
    PRACTICE_SESSION_REQUEST_SCHEMA,
    PracticeSessionRequest,
)

PRACTICE_CONTROL_CENTER_SCHEMA = "koyori_practice_control_center_v0_1"
PRACTICE_CONTROL_CENTER_CONTRACT = (
    "normal_user_pp1_standing_permission_authoring_and_ap1_bounded_session_control_"
    "plus_ap2_lf1_cp1_readonly_provenance_projection_via_existing_desktop_shell_controller_"
    "no_blueprint_compilation_no_runtimeplan_no_runner_no_direct_input_no_inputownership_"
    "no_registry_mutation_no_learning_promotion_no_restart_resume_authority_v0_1"
)

DEFAULT_PRACTICE_BUDGET = {
    "max_session_duration_ms": 60_000,
    "max_actions": 4,
    "max_failures": 1,
}


class PracticeControlCenterError(ValueError):
    pass


def _text(value: Any) -> str:
    return str(value or "").strip()


def _exact_ids(value: str | Sequence[str], *, field_name: str) -> list[str]:
    if isinstance(value, str):
        source = value.replace("\n", ",").split(",")
    else:
        source = [str(item) for item in value]
    items = list(dict.fromkeys(item.strip() for item in source if item.strip()))
    if not items:
        raise PracticeControlCenterError(f"{field_name} requires at least one exact value")
    if any(item in {"*", "any", "ANY"} for item in items):
        raise PracticeControlCenterError(f"{field_name} wildcards are forbidden")
    return items


def parse_json_object(text: str, *, field_name: str) -> dict[str, Any]:
    try:
        raw = json.loads(str(text))
    except Exception as exc:
        raise PracticeControlCenterError(f"{field_name} must be valid JSON: {exc}") from exc
    if not isinstance(raw, Mapping):
        raise PracticeControlCenterError(f"{field_name} must be a JSON object")
    return deepcopy(dict(raw))


def parse_json_value(text: str, *, field_name: str) -> Any:
    try:
        return json.loads(str(text))
    except Exception as exc:
        raise PracticeControlCenterError(f"{field_name} must be valid JSON: {exc}") from exc


def _budget(raw: Mapping[str, Any] | None = None) -> dict[str, int]:
    source = dict(DEFAULT_PRACTICE_BUDGET if raw is None else raw)
    required = ("max_session_duration_ms", "max_actions", "max_failures")
    result: dict[str, int] = {}
    for key in required:
        value = source.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            raise PracticeControlCenterError(f"budget.{key} must be an integer")
        if key == "max_failures":
            if value < 0:
                raise PracticeControlCenterError(f"budget.{key} must be >= 0")
        elif value < 1:
            raise PracticeControlCenterError(f"budget.{key} must be >= 1")
        result[key] = int(value)
    return result


def prefill_practice_permission_from_window_target(
    window_target_snapshot: Mapping[str, Any],
    *,
    profile_id: str,
    display_name: str = "",
    capability_ids: str | Sequence[str],
    allowed_side_effect_policies: str | Sequence[str] = ("SEND_INPUT",),
    budget: Mapping[str, Any] | None = None,
    enabled: bool = True,
    valid_until_ms: int = 0,
    profile_revision: int = 1,
) -> dict[str, Any]:
    """Build a PP1 profile bound to the *exact* current WindowTarget revision.

    This is only an authoring helper.  The Resident-owned PP1 service remains
    the authority that validates, hashes and commits the profile.
    """

    snapshot = dict(window_target_snapshot or {})
    status = _text(snapshot.get("status"))
    target_profile_id = _text(snapshot.get("active_profile_id"))
    active_profile = snapshot.get("active_profile")
    active_profile = dict(active_profile) if isinstance(active_profile, Mapping) else {}
    target_revision = active_profile.get("profile_revision", 0)

    if status != "BOUND_RESOLVED" or not target_profile_id:
        raise PracticeControlCenterError("current WindowTarget must be BOUND_RESOLVED")
    if isinstance(target_revision, bool) or not isinstance(target_revision, int) or target_revision < 1:
        raise PracticeControlCenterError("current WindowTarget active_profile.profile_revision must be >= 1")

    exact_profile_id = _text(profile_id)
    if not exact_profile_id or exact_profile_id in {"*", "any", "ANY"}:
        raise PracticeControlCenterError("profile_id must be an exact non-wildcard value")

    capabilities = _exact_ids(capability_ids, field_name="capability_ids")
    side_effects = _exact_ids(allowed_side_effect_policies, field_name="allowed_side_effect_policies")
    unknown = sorted(set(side_effects) - set(REQUEST_SIDE_EFFECT_CLASSES))
    if unknown:
        raise PracticeControlCenterError(f"unsupported side-effect policies: {unknown}")
    if isinstance(valid_until_ms, bool) or int(valid_until_ms) < 0:
        raise PracticeControlCenterError("valid_until_ms must be >= 0")
    if isinstance(profile_revision, bool) or int(profile_revision) < 1:
        raise PracticeControlCenterError("profile_revision must be >= 1")

    return {
        "schema": PRACTICE_PERMISSION_PROFILE_SCHEMA,
        "contract": PRACTICE_PERMISSION_PROFILE_CONTRACT,
        "profile_id": exact_profile_id,
        "display_name": _text(display_name) or exact_profile_id,
        "target_profile_id": target_profile_id,
        "target_profile_revision": int(target_revision),
        "capability_ids": capabilities,
        "allowed_side_effect_policies": side_effects,
        "budget": _budget(budget),
        "enabled": bool(enabled),
        "valid_until_ms": int(valid_until_ms),
        # PP1 owns the committed revision/hash.  This revision is only the
        # normalized candidate shape sent to the existing PP1 upsert API.
        "profile_revision": int(profile_revision),
        "provenance": "explicit_user_practice_permission",
    }


def build_practice_goal_spec(
    *,
    goal_spec_id: str,
    scene_path: str = "",
    operator: str = "eq",
    expected: Any = None,
    goal_intent: str,
    composition_family: str,
    side_effect_policy: str,
    capability_ids: str | Sequence[str],
    require_fresh: bool = True,
    verification_policy: Mapping[str, Any] | None = None,
    goal_predicate: Mapping[str, Any] | None = None,
    required_capability_revisions: Mapping[str, str] | None = None,
    required_terminal_entry_key: str = "",
) -> dict[str, Any]:
    exact_goal_id = _text(goal_spec_id)
    intent = _text(goal_intent)
    family = _text(composition_family)
    side_effect = _text(side_effect_policy)
    if not exact_goal_id or exact_goal_id in {"*", "any", "ANY"}:
        raise PracticeControlCenterError("goal_spec_id must be exact")
    if not intent or not family:
        raise PracticeControlCenterError("goal_intent and composition_family are required")
    if side_effect not in REQUEST_SIDE_EFFECT_CLASSES:
        raise PracticeControlCenterError(f"unsupported side_effect_policy: {side_effect}")
    if goal_predicate is not None:
        if not isinstance(goal_predicate, Mapping):
            raise PracticeControlCenterError("goal_predicate must be an object")
        predicate_payload = deepcopy(dict(goal_predicate))
        if _text(predicate_payload.get("kind")) == "semantic_navigation_target":
            from automation_studio.semantic_navigation_target import SemanticNavigationTargetQuery
            try:
                SemanticNavigationTargetQuery.from_dict(predicate_payload)
            except Exception as exc:
                raise PracticeControlCenterError(f"invalid semantic_navigation_target: {exc}") from exc
        elif not _text(predicate_payload.get("scene_path")):
            raise PracticeControlCenterError("scene_path is required")
    else:
        exact_scene_path = _text(scene_path)
        if not exact_scene_path:
            raise PracticeControlCenterError("scene_path is required")
        predicate_payload = {
            "kind": "scene_state_predicate",
            "scene_path": exact_scene_path,
            "operator": _text(operator) or "eq",
            "expected": deepcopy(expected),
            "require_fresh": bool(require_fresh),
        }
    normalized_revisions: dict[str, str] = {}
    if required_capability_revisions:
        if not isinstance(required_capability_revisions, Mapping):
            raise PracticeControlCenterError("required_capability_revisions must be an object")
        for cap_id, rev in required_capability_revisions.items():
            cid = _text(cap_id)
            crev = _text(rev)
            if not cid or not crev or cid in {"*", "any", "ANY"} or crev in {"*", "any", "ANY"}:
                raise PracticeControlCenterError("required_capability_revisions entries must be exact")
            normalized_revisions[cid] = crev
    terminal_key = _text(required_terminal_entry_key)
    return {
        "schema": PRACTICE_GOAL_SPEC_SCHEMA,
        "goal_spec_id": exact_goal_id,
        "goal_predicate": predicate_payload,
        "goal_intent": intent,
        "composition_family": family,
        "side_effect_policy": side_effect,
        "capability_ids": _exact_ids(capability_ids, field_name="capability_ids"),
        **({"required_capability_revisions": normalized_revisions} if normalized_revisions else {}),
        **({"required_terminal_entry_key": terminal_key} if terminal_key else {}),
        **({"verification_policy": deepcopy(dict(verification_policy))} if verification_policy else {}),
    }


def build_practice_session_request_from_profile(
    profile: Mapping[str, Any],
    *,
    goals: Sequence[Mapping[str, Any]],
    requested_budget: Mapping[str, Any] | None = None,
    session_name: str = "Supervised Autonomous Practice",
    inter_goal_delay_ms: int = 0,
    completion_policy: str = PRACTICE_COMPLETION_BUDGET_BOUND,
) -> dict[str, Any]:
    source = dict(profile or {})
    profile_id = _text(source.get("profile_id"))
    revision = source.get("profile_revision", 0)
    content_hash = _text(source.get("content_hash"))
    if not profile_id:
        raise PracticeControlCenterError("committed PP1 profile_id is required")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise PracticeControlCenterError("committed PP1 profile_revision must be >= 1")
    if not content_hash.startswith("sha256:"):
        raise PracticeControlCenterError("committed PP1 content_hash is required")
    exact_goals = [deepcopy(dict(item)) for item in goals if isinstance(item, Mapping)]
    if not exact_goals:
        raise PracticeControlCenterError("at least one exact practice goal is required")
    if isinstance(inter_goal_delay_ms, bool) or not isinstance(inter_goal_delay_ms, int):
        raise PracticeControlCenterError("inter_goal_delay_ms must be an integer")
    if inter_goal_delay_ms < 0 or inter_goal_delay_ms > MAX_INTER_GOAL_DELAY_MS:
        raise PracticeControlCenterError(
            f"inter_goal_delay_ms must be within 0..{MAX_INTER_GOAL_DELAY_MS}"
        )
    exact_completion_policy = _text(completion_policy) or PRACTICE_COMPLETION_BUDGET_BOUND
    if exact_completion_policy not in PRACTICE_COMPLETION_POLICIES:
        raise PracticeControlCenterError("unsupported completion_policy")
    return {
        "schema": PRACTICE_SESSION_REQUEST_SCHEMA,
        "permission_profile_id": profile_id,
        "expected_permission_revision": int(revision),
        "expected_permission_content_hash": content_hash,
        "requested_budget": _budget(requested_budget if requested_budget is not None else source.get("budget", {})),
        "goals": exact_goals,
        "session_name": _text(session_name) or "Supervised Autonomous Practice",
        "inter_goal_delay_ms": int(inter_goal_delay_ms),
        "completion_policy": exact_completion_policy,
    }


def _pretty(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def open_practice_control_center(parent: Any, controller: Any) -> Any:  # pragma: no cover - exercised on Windows Qt
    """Open the detachable normal-user Autonomous Practice Control Center."""

    try:
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtWidgets import (
            QCheckBox,
            QComboBox,
            QDialog,
            QFileDialog,
            QFormLayout,
            QFrame,
            QGridLayout,
            QGroupBox,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QListWidget,
            QListWidgetItem,
            QMessageBox,
            QPlainTextEdit,
            QPushButton,
            QScrollArea,
            QSpinBox,
            QTabWidget,
            QVBoxLayout,
            QWidget,
        )
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"PySide6 is required for Practice Control Center: {exc}") from exc

    from automation_studio.ui_qt.workbench_windows import existing_workbench, show_workbench
    existing = existing_workbench(parent, "practice_control")
    if existing is not None:
        return existing

    dialog = QDialog(parent)
    dialog.setWindowTitle("コヨリ · 自主练习控制中心")
    dialog.resize(1120, 820)
    root = QVBoxLayout(dialog)

    intro = QLabel(
        "PP1 定义精确、可撤销的自主练习许可；AP1 在许可范围内提出并执行有界练习。"
        "每一个真实动作仍必须经过标准已保存蓝图 → 正式运行链 → 唯一 Runner。"
        "AP2 / LF1 / CP1 仅用于只读展示证据与反馈，不会自动准入、修改策略记忆或写入训练集。",
        dialog,
    )
    intro.setWordWrap(True)
    intro.setStyleSheet("color: #8f9cad;")
    root.addWidget(intro)

    tabs = QTabWidget(dialog)
    root.addWidget(tabs, 1)

    # ------------------------------------------------------------------ PP1
    permission_tab = QWidget(tabs)
    permission_layout = QVBoxLayout(permission_tab)

    target_group = QGroupBox("当前目标窗口绑定状态（以 Resident 为准）", permission_tab)
    target_layout = QVBoxLayout(target_group)
    target_output = QPlainTextEdit(target_group)
    target_output.setReadOnly(True)
    target_output.setMaximumBlockCount(3000)
    target_output.setMinimumHeight(110)
    target_buttons = QHBoxLayout()
    target_refresh = QPushButton("读取当前目标窗口", target_group)
    target_refresh.setToolTip("从 Resident 读取当前已绑定的精确目标窗口快照。")
    profile_refresh = QPushButton("刷新许可配置列表", target_group)
    profile_refresh.setToolTip("重新读取 Resident 中已保存的所有 PP1 练习许可配置。")
    target_buttons.addWidget(target_refresh)
    target_buttons.addWidget(profile_refresh)
    target_buttons.addStretch(1)
    target_layout.addLayout(target_buttons)
    target_layout.addWidget(target_output)
    permission_layout.addWidget(target_group)

    author_group = QGroupBox("PP1 常驻练习许可配置", permission_tab)
    author_form = QFormLayout(author_group)
    profile_id_edit = QLineEdit("practice.local.bounded", author_group)
    display_name_edit = QLineEdit("本地有界练习许可", author_group)
    capability_edit = QLineEdit(author_group)
    capability_edit.setPlaceholderText("精确 capability_id，多个用逗号分隔；禁止 * / any")
    side_effect_combo = QComboBox(author_group)
    side_effect_combo.addItems(sorted(REQUEST_SIDE_EFFECT_CLASSES))
    side_effect_combo.setCurrentText("SEND_INPUT")
    duration_spin = QSpinBox(author_group)
    duration_spin.setRange(1, MAX_PRACTICE_SESSION_DURATION_MS)
    duration_spin.setValue(DEFAULT_PRACTICE_BUDGET["max_session_duration_ms"])
    action_spin = QSpinBox(author_group)
    action_spin.setRange(1, MAX_PRACTICE_ACTIONS)
    action_spin.setValue(DEFAULT_PRACTICE_BUDGET["max_actions"])
    failure_spin = QSpinBox(author_group)
    failure_spin.setRange(0, MAX_PRACTICE_FAILURES)
    failure_spin.setValue(DEFAULT_PRACTICE_BUDGET["max_failures"])
    expected_revision_spin = QSpinBox(author_group)
    expected_revision_spin.setRange(0, 2_147_483_647)
    expected_revision_spin.setValue(0)
    profile_select = QComboBox(author_group)
    profile_select.setEditable(False)

    author_form.addRow("配置 ID (Profile ID)", profile_id_edit)
    author_form.addRow("显示名称", display_name_edit)
    author_form.addRow("允许能力白名单", capability_edit)
    author_form.addRow("副作用级别", side_effect_combo)
    author_form.addRow("单次最长时长 (ms)", duration_spin)
    author_form.addRow("最大动作次数", action_spin)
    author_form.addRow("最大允许失败次数", failure_spin)
    author_form.addRow("期望版本号（0=新建）", expected_revision_spin)
    author_form.addRow("已保存的许可配置", profile_select)
    permission_layout.addWidget(author_group)

    permission_buttons = QHBoxLayout()
    prefill_button = QPushButton("按当前目标窗口生成 PP1 JSON", permission_tab)
    prefill_button.setToolTip("根据 Resident 当前绑定的精确窗口身份预填 PP1 许可配置 JSON。")
    load_profile_button = QPushButton("载入选中配置", permission_tab)
    load_profile_button.setToolTip("将下拉框中选中的已保存许可配置载入编辑器。")
    upsert_button = QPushButton("显式保存 / 更新 PP1", permission_tab)
    upsert_button.setToolTip("按 CAS 版本号显式提交并持久化当前 PP1 许可配置。")
    enable_button = QPushButton("启用许可", permission_tab)
    enable_button.setToolTip("显式启用当前已提交的 PP1 练习许可。")
    disable_button = QPushButton("停用许可", permission_tab)
    disable_button.setToolTip("显式停用并撤销当前 PP1 练习许可。")
    for button in (prefill_button, load_profile_button, upsert_button, enable_button, disable_button):
        permission_buttons.addWidget(button)
    permission_layout.addLayout(permission_buttons)

    permission_json = QPlainTextEdit(permission_tab)
    permission_json.setMinimumHeight(130)
    permission_json.setPlaceholderText("PP1 JSON；先输入精确 capability_id，再按当前目标窗口生成。")
    permission_layout.addWidget(permission_json, 1)
    permission_result = QPlainTextEdit(permission_tab)
    permission_result.setReadOnly(True)
    permission_result.setMinimumHeight(110)
    permission_result.setMaximumHeight(160)
    permission_layout.addWidget(permission_result)
    permission_scroll = QScrollArea()
    permission_scroll.setWidgetResizable(True)
    permission_scroll.setWidget(permission_tab)
    tabs.addTab(permission_scroll, "① PP1 精确许可")

    # ------------------------------------------------------------------ AP1
    session_tab = QWidget(tabs)
    session_layout = QVBoxLayout(session_tab)

    observation_group = QGroupBox("实时画面观察源（可选配置）", session_tab)
    observation_grid = QGridLayout(observation_group)
    observation_path = QLineEdit(observation_group)
    observation_path.setPlaceholderText("观察蓝图路径；AP1 每轮仍由 Resident 实时采样")
    observation_browse = QPushButton("选择…", observation_group)
    observation_browse.setToolTip("选择已保存的观察蓝图文件。")
    observation_configure = QPushButton("配置按需观察蓝图", observation_group)
    observation_configure.setToolTip("将上方观察蓝图以按需模式（ON_DEMAND）挂载到 Resident。")
    observation_once = QPushButton("执行一次实时观察", observation_group)
    observation_once.setToolTip("请求 Resident 采集一帧并读取最新 SceneState。")
    observation_grid.addWidget(observation_path, 0, 0, 1, 3)
    observation_grid.addWidget(observation_browse, 0, 3)
    observation_grid.addWidget(observation_configure, 1, 0, 1, 2)
    observation_grid.addWidget(observation_once, 1, 2, 1, 2)
    observation_output = QPlainTextEdit(observation_group)
    observation_output.setReadOnly(True)
    observation_output.setMaximumHeight(130)
    observation_grid.addWidget(observation_output, 2, 0, 1, 4)
    session_layout.addWidget(observation_group)

    goal_group = QGroupBox("通用练习目标构造器 (GoalSpec)", session_tab)
    goal_form = QFormLayout(goal_group)
    goal_id_edit = QLineEdit("practice.goal.1", goal_group)
    scene_path_edit = QLineEdit(goal_group)
    scene_path_edit.setPlaceholderText("例如 ui.indicator.active")
    operator_combo = QComboBox(goal_group)
    operator_combo.addItems(["eq", "ne", "gt", "gte", "lt", "lte", "contains"])
    expected_edit = QLineEdit("true", goal_group)
    expected_edit.setPlaceholderText("JSON 值，例如 true / 1 / \"ready\"")
    goal_intent_edit = QLineEdit(goal_group)
    composition_edit = QLineEdit("ui_interaction", goal_group)
    goal_side_effect_combo = QComboBox(goal_group)
    goal_side_effect_combo.addItems(sorted(REQUEST_SIDE_EFFECT_CLASSES))
    goal_side_effect_combo.setCurrentText("SEND_INPUT")
    goal_capabilities_edit = QLineEdit(goal_group)
    goal_capabilities_edit.setPlaceholderText("精确 capability_id；多个用逗号分隔")
    goal_request = QLineEdit(goal_group)
    goal_request.setPlaceholderText("目标名称或触发词，留空可选择期望效果")
    fill_goal = QPushButton("从能力库填入目标", goal_group)
    fill_goal.setToolTip("按目标名称从当前 PP1 允许的能力库中自动填充场景断言与期望效果。")
    goal_form.addRow(goal_request, fill_goal)
    goal_form.addRow("目标 ID", goal_id_edit)
    goal_form.addRow("场景状态路径", scene_path_edit)
    goal_form.addRow("比较运算", operator_combo)
    goal_form.addRow("期望值 (JSON)", expected_edit)
    goal_form.addRow("目标意图", goal_intent_edit)
    goal_form.addRow("组合类型", composition_edit)
    goal_form.addRow("副作用级别", goal_side_effect_combo)
    goal_form.addRow("允许能力 ID", goal_capabilities_edit)
    session_layout.addWidget(goal_group)

    session_options = QFrame(session_tab)
    session_options_grid = QGridLayout(session_options)
    session_name_edit = QLineEdit("受控自主练习会话", session_options)
    session_delay_spin = QSpinBox(session_options)
    session_delay_spin.setRange(0, MAX_INTER_GOAL_DELAY_MS)
    session_delay_spin.setValue(0)
    session_duration_spin = QSpinBox(session_options)
    session_duration_spin.setRange(1, MAX_PRACTICE_SESSION_DURATION_MS)
    session_duration_spin.setValue(DEFAULT_PRACTICE_BUDGET["max_session_duration_ms"])
    session_action_spin = QSpinBox(session_options)
    session_action_spin.setRange(1, MAX_PRACTICE_ACTIONS)
    session_action_spin.setValue(DEFAULT_PRACTICE_BUDGET["max_actions"])
    session_failure_spin = QSpinBox(session_options)
    session_failure_spin.setRange(0, MAX_PRACTICE_FAILURES)
    session_failure_spin.setValue(DEFAULT_PRACTICE_BUDGET["max_failures"])
    session_options_grid.addWidget(QLabel("练习会话名称"), 0, 0)
    session_options_grid.addWidget(session_name_edit, 0, 1, 1, 3)
    session_options_grid.addWidget(QLabel("目标间隔 (ms)"), 1, 0)
    session_options_grid.addWidget(session_delay_spin, 1, 1)
    session_options_grid.addWidget(QLabel("安全预算（时长/动作/失败）"), 1, 2)
    budget_row = QHBoxLayout()
    budget_row.addWidget(session_duration_spin)
    budget_row.addWidget(session_action_spin)
    budget_row.addWidget(session_failure_spin)
    session_options_grid.addLayout(budget_row, 1, 3)
    stepwise = QCheckBox("单目标逐步执行 · 已验证单键与识别点击可混合，每步消耗一次动作预算，核验后重规划")
    session_options_grid.addWidget(stepwise, 2, 0, 1, 4)
    pending_path = QLineEdit()
    pending_path.setPlaceholderText("处理中标志路径（可选，false 表示可操作）")
    remaining_path = QLineEdit()
    remaining_path.setPlaceholderText("剩余数量路径（可选，归零时应达成目标）")
    remaining_path.setToolTip("观察源若识别到已完成数/总数（如 2/5），可填 text.观察字段名.remaining。仅在画面确实表示此含义时使用。")
    item_path = QLineEdit()
    item_path.setPlaceholderText("当前项 ID 路径（配合剩余数量，拒绝重复处理）")
    session_options_grid.addWidget(item_path, 4, 2, 1, 2)
    item_path.hide()
    stepwise.toggled.connect(item_path.setVisible)
    read_observers = QPushButton("读取当前观察器")
    observer_hint = QLabel("按需观察 · 勾选 1–16 项限定范围。留空沿用原观察配置。")
    observers = QListWidget()
    observers.setMaximumHeight(105)
    observers.setObjectName("practice_observers")
    session_options_grid.addWidget(read_observers, 5, 0)
    session_options_grid.addWidget(observer_hint, 5, 1, 1, 3)
    session_options_grid.addWidget(observers, 6, 0, 1, 4)
    for widget in (read_observers, observer_hint, observers):
        widget.hide()
        stepwise.toggled.connect(widget.setVisible)
    window_ms = QSpinBox()
    window_ms.setRange(100, 30000)
    window_ms.setValue(2500)
    window_ms.setSuffix(" ms")
    for column, widget in enumerate((QLabel("补充观察与验效窗口"), window_ms, pending_path, remaining_path)):
        session_options_grid.addWidget(widget, 3, column)
        widget.hide()
        stepwise.toggled.connect(widget.setVisible)
    session_layout.addWidget(session_options)

    session_build_buttons = QHBoxLayout()
    build_session_button = QPushButton("生成练习会话 JSON", session_tab)
    build_session_button.setToolTip("根据当前 PP1 许可与上方 GoalSpec 构造正式 PracticeSessionRequest JSON。")
    start_session_button = QPushButton("开始有界练习 (AP1)", session_tab)
    start_session_button.setToolTip("提交下方会话 JSON，在 PP1 安全边界内启动自主练习。")
    refresh_session_button = QPushButton("刷新会话状态", session_tab)
    refresh_session_button.setToolTip("读取当前或最近一次练习会话的运行状态。")
    session_build_buttons.addWidget(build_session_button)
    session_build_buttons.addWidget(start_session_button)
    session_build_buttons.addWidget(refresh_session_button)
    session_layout.addLayout(session_build_buttons)

    session_json = QPlainTextEdit(session_tab)
    session_json.setPlaceholderText("练习会话请求 JSON (PracticeSessionRequest)")
    session_layout.addWidget(session_json, 1)

    session_controls = QHBoxLayout()
    pause_button = QPushButton("暂停（中止当前运行）", session_tab)
    pause_button.setToolTip("暂停练习会话并中止当前正在执行的单步运行。")
    resume_button = QPushButton("继续（新一轮观察）", session_tab)
    resume_button.setToolTip("以新鲜场景观察恢复已暂停的练习会话。")
    takeover_button = QPushButton("人工接管", session_tab)
    takeover_button.setToolTip("立即交还键鼠控制权给人工，终止自主动作。")
    cancel_button = QPushButton("取消会话", session_tab)
    cancel_button.setToolTip("取消当前练习会话并等待终态释键确认。")
    emergency_button = QPushButton("紧急停止", session_tab)
    emergency_button.setToolTip("立即紧急停止并执行安全释键隔离。")
    for button in (pause_button, resume_button, takeover_button, cancel_button, emergency_button):
        session_controls.addWidget(button)
    session_layout.addLayout(session_controls)

    session_status = QPlainTextEdit(session_tab)
    session_status.setReadOnly(True)
    session_status.setMaximumHeight(190)
    session_layout.addWidget(session_status)
    session_scroll = QScrollArea()
    session_scroll.setWidgetResizable(True)
    session_scroll.setWidget(session_tab)
    tabs.addTab(session_scroll, "② AP1 目标与逐步执行")

    # ------------------------------------------------------------ evidence
    evidence_tab = QWidget(tabs)
    evidence_layout = QVBoxLayout(evidence_tab)
    evidence_note = QLabel(
        "AP2 是自主练习的持久化执行证据；LF1 是由 AP2 汇总的学习反馈；"
        "CP1 是只追加的来源溯源账本。本页全部为只读展示。",
        evidence_tab,
    )
    evidence_note.setWordWrap(True)
    evidence_layout.addWidget(evidence_note)
    evidence_buttons = QHBoxLayout()
    ap2_refresh = QPushButton("近期练习记录 (AP2)", evidence_tab)
    ap2_refresh.setToolTip("查看最近 50 条自主练习回合的持久化证据。")
    lf1_refresh = QPushButton("学习反馈快照 (LF1)", evidence_tab)
    lf1_refresh.setToolTip("查看基于 AP2 汇总的成功率与效果反馈快照。")
    cp1_refresh = QPushButton("行为账本记录 (CP1)", evidence_tab)
    cp1_refresh.setToolTip("查看最近 100 条行为溯源账本记录。")
    refresh_all = QPushButton("刷新全部", evidence_tab)
    refresh_all.setToolTip("一次性刷新 AP2、LF1 与 CP1 全部只读快照。")
    for button in (ap2_refresh, lf1_refresh, cp1_refresh, refresh_all):
        evidence_buttons.addWidget(button)
    evidence_layout.addLayout(evidence_buttons)

    evidence_output = QPlainTextEdit(evidence_tab)
    evidence_output.setReadOnly(True)
    evidence_output.setMaximumBlockCount(15000)
    evidence_layout.addWidget(evidence_output, 1)

    query_row = QHBoxLayout()
    cp1_query_kind = QComboBox(evidence_tab)
    cp1_query_kind.addItems(["why", "what_changed", "why_no_action", "capability_provenance", "resume_lineage", "lineage"])
    cp1_subject = QLineEdit(evidence_tab)
    cp1_subject.setPlaceholderText("溯源对象引用，例如 goal:... / run:... / practice-episode:...")
    cp1_query_button = QPushButton("查询溯源 (CP1)", evidence_tab)
    cp1_query_button.setToolTip("按所选查询类型检索目标对象的因果与来源链路。")
    query_row.addWidget(cp1_query_kind)
    query_row.addWidget(cp1_subject, 1)
    query_row.addWidget(cp1_query_button)
    evidence_layout.addLayout(query_row)
    tabs.addTab(evidence_tab, "③ 证据与溯源 (AP2 / LF1 / CP1)")

    state: dict[str, Any] = {
        "window_target": {},
        "profiles": [],
        "selected_profile": {},
        "session_id": "",
    }

    def fail(title: str, exc: Exception) -> None:
        QMessageBox.critical(dialog, title, f"{type(exc).__name__}: {exc}")

    def read_target() -> dict[str, Any]:
        snapshot = controller.window_target_status()
        state["window_target"] = dict(snapshot)
        target_output.setPlainText(_pretty(snapshot))
        return dict(snapshot)

    def refresh_profiles() -> list[dict[str, Any]]:
        profiles = controller.practice_permission_profiles()
        state["profiles"] = [dict(item) for item in profiles]
        profile_select.clear()
        for item in profiles:
            label = f"{_text(item.get('profile_id'))} @ r{int(item.get('profile_revision', 0) or 0)}"
            profile_select.addItem(label, _text(item.get("profile_id")))
        permission_result.setPlainText(_pretty({"profiles": profiles}))
        return state["profiles"]

    def load_selected_profile() -> dict[str, Any]:
        profile_id = _text(profile_select.currentData())
        if not profile_id:
            raise PracticeControlCenterError("select a PP1 profile first")
        for item in state.get("profiles", []):
            if _text(item.get("profile_id")) == profile_id:
                profile = dict(item)
                state["selected_profile"] = profile
                permission_json.setPlainText(_pretty(profile))
                profile_id_edit.setText(profile_id)
                display_name_edit.setText(_text(profile.get("display_name")))
                capability_edit.setText(", ".join(str(x) for x in profile.get("capability_ids", [])))
                expected_revision_spin.setValue(int(profile.get("profile_revision", 0) or 0))
                session_duration_spin.setValue(int(dict(profile.get("budget", {})).get("max_session_duration_ms", 60_000)))
                session_action_spin.setValue(int(dict(profile.get("budget", {})).get("max_actions", 4)))
                session_failure_spin.setValue(int(dict(profile.get("budget", {})).get("max_failures", 1)))
                return profile
        raise PracticeControlCenterError(f"profile not found: {profile_id}")

    def prefill_profile() -> None:
        try:
            snapshot = read_target()
            profile = prefill_practice_permission_from_window_target(
                snapshot,
                profile_id=profile_id_edit.text(),
                display_name=display_name_edit.text(),
                capability_ids=capability_edit.text(),
                allowed_side_effect_policies=[side_effect_combo.currentText()],
                budget={
                    "max_session_duration_ms": duration_spin.value(),
                    "max_actions": action_spin.value(),
                    "max_failures": failure_spin.value(),
                },
                profile_revision=max(1, expected_revision_spin.value() or 1),
            )
            permission_json.setPlainText(_pretty(profile))
            permission_result.setPlainText("已按 Resident 当前 exact WindowTarget 生成候选。保存仍需显式 Upsert。")
        except Exception as exc:
            fail("生成 PP1", exc)

    def upsert_profile() -> None:
        try:
            profile = parse_json_object(permission_json.toPlainText(), field_name="PP1 profile")
            result = controller.upsert_practice_permission(
                profile=profile,
                expected_profile_revision=expected_revision_spin.value(),
            )
            committed = result.get("profile") if isinstance(result.get("profile"), Mapping) else result
            committed = dict(committed)
            state["selected_profile"] = committed
            permission_json.setPlainText(_pretty(committed))
            permission_result.setPlainText(_pretty(result))
            revision = int(committed.get("profile_revision", 0) or 0)
            if revision > 0:
                expected_revision_spin.setValue(revision)
            refresh_profiles()
        except Exception as exc:
            fail("保存 PP1", exc)

    def set_enabled(enabled: bool) -> None:
        try:
            profile = parse_json_object(permission_json.toPlainText(), field_name="PP1 profile")
            profile_id = _text(profile.get("profile_id"))
            revision = int(profile.get("profile_revision", 0) or 0)
            if not profile_id or revision < 1:
                raise PracticeControlCenterError("load a committed PP1 profile first")
            result = controller.set_practice_permission_enabled(
                profile_id=profile_id,
                expected_profile_revision=revision,
                enabled=enabled,
            )
            committed = result.get("profile") if isinstance(result.get("profile"), Mapping) else result
            committed = dict(committed)
            state["selected_profile"] = committed
            permission_json.setPlainText(_pretty(committed))
            permission_result.setPlainText(_pretty(result))
            expected_revision_spin.setValue(int(committed.get("profile_revision", revision) or revision))
            refresh_profiles()
        except Exception as exc:
            fail("更新 PP1", exc)

    def browse_observation() -> None:
        path, _ = QFileDialog.getOpenFileName(
            dialog,
            "选择 Observation Blueprint",
            str(Path.cwd()),
            "Blueprint v2 (*.json *.blueprint_v2.json);;All Files (*)",
        )
        if path:
            observation_path.setText(path)

    def configure_observation() -> None:
        try:
            path = _text(observation_path.text())
            if not path:
                raise PracticeControlCenterError("choose an Observation Blueprint first")
            result = controller.configure_observation(source_blueprint_path=path, mode="ON_DEMAND")
            observers.clear()
            observation_output.setPlainText(_pretty(result))
        except Exception as exc:
            fail("配置 Observation", exc)

    def observe_once() -> None:
        try:
            observation_output.setPlainText(_pretty(controller.observe_once()))
        except Exception as exc:
            fail("读取 Fresh SceneState", exc)

    def load_observers() -> None:
        observers.clear()
        ids = controller.practice_observer_ids()
        if not ids:
            raise PracticeControlCenterError("当前观察源未声明已启用的观察器。")
        for key in ids:
            item = QListWidgetItem(key, observers)
            item.setCheckState(Qt.CheckState.Unchecked)

    read_observers.clicked.connect(lambda: _guarded(load_observers, "读取当前观察器", fail))

    def selected_profile_for_session() -> dict[str, Any]:
        if state.get("selected_profile"):
            return dict(state["selected_profile"])
        profile = parse_json_object(permission_json.toPlainText(), field_name="PP1 profile")
        if not _text(profile.get("content_hash")):
            raise PracticeControlCenterError("PP1 must be committed first so revision/content_hash are authoritative")
        return profile

    def fill_from_library() -> None:
        from PySide6.QtWidgets import QInputDialog
        from automation_studio.learned_capability_registry import (
            LearnedCapabilityRegistryRepository, LearnedCapabilityRegistryEntry,
        )
        from automation_studio.learned_capability_composition import goal_from_entry, resolve_goal_request
        from automation_studio.learned_capability_semantic_contract import LearnedCapabilitySemanticContractError

        try:
            profile = selected_profile_for_session()
            allowed = _exact_ids(profile.get("capability_ids", ()), field_name="PP1 capability_ids")
            library = controller.learned_skill_library_snapshot(limit=1)
            registry = LearnedCapabilityRegistryRepository(library["root"])
            if goal_request.text().strip():
                request = resolve_goal_request(goal_request.text(), registry, permitted_ids=allowed)
            else:
                options = {}
                for row in registry.synchronize(persist=False)["entries"]:
                    if row["admission_state"] != "approved" or row["capability_id"] not in allowed:
                        continue
                    try:
                        item = goal_from_entry(LearnedCapabilityRegistryEntry.from_dict(row))
                    except LearnedCapabilitySemanticContractError:
                        continue
                    p = item["goal_predicate"]
                    label = f"{row['display_name']} · {p['scene_path']} {p['operator']} {p['expected']} · {row['entry_key']}"
                    options[label] = item
                if not options:
                    raise ValueError("当前 PP1 范围内没有可描述为场景效果的已批准目标")
                choice, ok = QInputDialog.getItem(dialog, "期望效果", "仅选择目标，执行步骤由规划器决定",
                                                  list(options), 0, False)
                if not ok:
                    return
                request = options[choice]
            predicate = request["goal_predicate"]
            if "scene_path" not in predicate or operator_combo.findText(predicate["operator"]) < 0:
                raise ValueError("此目标无法表示为当前练习的场景断言")
            scene_path_edit.setText(predicate["scene_path"])
            operator_combo.setCurrentText(predicate["operator"])
            expected_edit.setText(json.dumps(predicate["expected"], ensure_ascii=False))
            goal_intent_edit.setText(request["goal_intent"])
            composition_edit.setText(request["composition_family"])
            if request["composition_family"] == "verified_visual_click":
                stepwise.setChecked(True)
                goal_side_effect_combo.setCurrentText("SEND_INPUT")
            goal_capabilities_edit.setText(", ".join(allowed))
        except (ValueError, RuntimeError, OSError) as exc:
            fail("填入目标", exc)

    fill_goal.clicked.connect(fill_from_library)

    def build_session() -> None:
        try:
            profile = selected_profile_for_session()
            goal = build_practice_goal_spec(
                goal_spec_id=goal_id_edit.text(),
                scene_path=scene_path_edit.text(),
                operator=operator_combo.currentText(),
                expected=parse_json_value(expected_edit.text(), field_name="goal expected"),
                goal_intent=goal_intent_edit.text(),
                composition_family=composition_edit.text(),
                side_effect_policy=goal_side_effect_combo.currentText(),
                capability_ids=goal_capabilities_edit.text() or capability_edit.text(),
            )
            if stepwise.isChecked():
                policy = {"verification_window_ms": window_ms.value(),
                          "sample_interval_ms": min(200, window_ms.value() // 3)}
                if pending_path.text().strip():
                    policy["availability"] = [dict(scene_path=pending_path.text().strip(), operator="eq", expected=False)]
                goal["verification_policy"] = policy
                if remaining_path.text().strip():
                    goal["remaining_path"] = remaining_path.text().strip()
                if item_path.text().strip():
                    goal["item_id_path"] = item_path.text().strip()
            request = build_practice_session_request_from_profile(
                profile,
                goals=[goal],
                requested_budget={
                    "max_session_duration_ms": session_duration_spin.value(),
                    "max_actions": session_action_spin.value(),
                    "max_failures": session_failure_spin.value(),
                },
                session_name=session_name_edit.text(),
                inter_goal_delay_ms=session_delay_spin.value(),
                completion_policy=PRACTICE_COMPLETION_STEPWISE if stepwise.isChecked() else PRACTICE_COMPLETION_BUDGET_BOUND,
            )
            if stepwise.isChecked():
                selected = [observers.item(i).text() for i in range(observers.count())
                            if observers.item(i).checkState() == Qt.CheckState.Checked]
                if selected:
                    request["observer_ids"] = selected
                    PracticeSessionRequest.from_dict(request)
            session_json.setPlainText(_pretty(request))
        except Exception as exc:
            fail("生成 AP1 Session", exc)

    def refresh_session() -> dict[str, Any]:
        status = controller.practice_session_status()
        help_text = ""
        if status.get("state") == "OBSERVATION_UNCERTAIN":
            help_text = "已停止。请核对当前目标、剩余数量和操作回执，确认是否已生效后再继续。\n"
        elif status.get("reason") == "NO_ALTERNATIVE_AFTER_UNOBSERVED_EFFECT":
            help_text = "已无可用路线。请检查目标是否可见、有无相同按钮，以及模板搜索区域。\n"
        session_status.setPlainText(help_text + _pretty(status))
        session_id = _text(status.get("session_id"))
        if session_id:
            state["session_id"] = session_id
        return dict(status)

    def start_session() -> None:
        try:
            request = parse_json_object(session_json.toPlainText(), field_name="PracticeSessionRequest")
            result = controller.start_practice_session(request=request)
            session_status.setPlainText(_pretty(result))
            session = result.get("session") if isinstance(result.get("session"), Mapping) else {}
            session_id = _text(dict(session).get("session_id"))
            if session_id:
                state["session_id"] = session_id
            QTimer.singleShot(250, refresh_session_safe)
        except Exception as exc:
            fail("开始 AP1", exc)

    def current_session_id() -> str:
        session_id = _text(state.get("session_id"))
        if session_id:
            return session_id
        status = refresh_session()
        session_id = _text(status.get("session_id"))
        if not session_id:
            raise PracticeControlCenterError("no active/recent AP1 session_id")
        state["session_id"] = session_id
        return session_id

    def session_command(label: str, method: Any) -> None:
        try:
            result = method(session_id=current_session_id())
            session_status.setPlainText(_pretty(result))
            QTimer.singleShot(150, refresh_session_safe)
        except Exception as exc:
            fail(label, exc)

    def refresh_session_safe() -> None:
        try:
            refresh_session()
        except Exception as exc:
            session_status.setPlainText(f"{type(exc).__name__}: {exc}")

    def show_ap2() -> None:
        try:
            evidence_output.setPlainText(_pretty({
                "status": controller.practice_episode_status(),
                "recent": controller.practice_episode_recent(limit=50),
            }))
        except Exception as exc:
            fail("AP2 Recent", exc)

    def show_lf1() -> None:
        try:
            evidence_output.setPlainText(_pretty({
                "status": controller.practice_learning_feedback_status(),
                "snapshot": controller.practice_learning_feedback_snapshot(limit=200),
            }))
        except Exception as exc:
            fail("LF1 Snapshot", exc)

    def show_cp1() -> None:
        try:
            evidence_output.setPlainText(_pretty({
                "status": controller.activity_ledger_status(),
                "recent": controller.activity_ledger_recent(limit=100),
            }))
        except Exception as exc:
            fail("CP1 Recent", exc)

    def show_all() -> None:
        try:
            evidence_output.setPlainText(_pretty({
                "ap2_status": controller.practice_episode_status(),
                "ap2_recent": controller.practice_episode_recent(limit=50),
                "lf1_status": controller.practice_learning_feedback_status(),
                "lf1_snapshot": controller.practice_learning_feedback_snapshot(limit=200),
                "cp1_status": controller.activity_ledger_status(),
                "cp1_recent": controller.activity_ledger_recent(limit=100),
            }))
        except Exception as exc:
            fail("刷新证据", exc)

    def query_cp1() -> None:
        try:
            subject = _text(cp1_subject.text())
            if not subject:
                raise PracticeControlCenterError("CP1 subject_ref is required")
            result = controller.activity_ledger_query(
                query_kind=cp1_query_kind.currentText(),
                subject_ref=subject,
            )
            evidence_output.setPlainText(_pretty(result))
        except Exception as exc:
            fail("CP1 Query", exc)

    target_refresh.clicked.connect(lambda: _guarded(read_target, "读取 WindowTarget", fail))
    profile_refresh.clicked.connect(lambda: _guarded(refresh_profiles, "刷新 PP1", fail))
    prefill_button.clicked.connect(prefill_profile)
    load_profile_button.clicked.connect(lambda: _guarded(load_selected_profile, "载入 PP1", fail))
    upsert_button.clicked.connect(upsert_profile)
    enable_button.clicked.connect(lambda: set_enabled(True))
    disable_button.clicked.connect(lambda: set_enabled(False))
    observation_browse.clicked.connect(browse_observation)
    observation_configure.clicked.connect(configure_observation)
    observation_once.clicked.connect(observe_once)
    build_session_button.clicked.connect(build_session)
    start_session_button.clicked.connect(start_session)
    refresh_session_button.clicked.connect(refresh_session_safe)
    pause_button.clicked.connect(lambda: session_command("Pause", controller.pause_practice_session))
    resume_button.clicked.connect(lambda: session_command("Resume", controller.resume_practice_session))
    takeover_button.clicked.connect(lambda: session_command("Human Takeover", controller.takeover_practice_session))
    cancel_button.clicked.connect(lambda: session_command("Cancel", controller.cancel_practice_session))
    emergency_button.clicked.connect(lambda: session_command("Emergency Stop", controller.emergency_stop_practice_session))
    ap2_refresh.clicked.connect(show_ap2)
    lf1_refresh.clicked.connect(show_lf1)
    cp1_refresh.clicked.connect(show_cp1)
    refresh_all.clicked.connect(show_all)
    cp1_query_button.clicked.connect(query_cp1)

    # Initial reads are fail-soft: the center can still open while Resident is
    # temporarily restarting and the user can refresh once it becomes healthy.
    try:
        read_target()
    except Exception as exc:
        target_output.setPlainText(f"{type(exc).__name__}: {exc}")
    try:
        refresh_profiles()
    except Exception as exc:
        permission_result.setPlainText(f"{type(exc).__name__}: {exc}")
    refresh_session_safe()

    show_workbench(parent, "practice_control", dialog)
    return dialog


def _guarded(callback: Any, title: str, fail: Any) -> Any:
    try:
        return callback()
    except Exception as exc:
        fail(title, exc)
        return None


__all__ = [
    "PRACTICE_CONTROL_CENTER_SCHEMA",
    "PRACTICE_CONTROL_CENTER_CONTRACT",
    "PracticeControlCenterError",
    "prefill_practice_permission_from_window_target",
    "build_practice_goal_spec",
    "build_practice_session_request_from_profile",
    "parse_json_object",
    "parse_json_value",
    "open_practice_control_center",
]
