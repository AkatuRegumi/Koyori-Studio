from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.demo import make_blank_project
from automation_studio.learning_workflow_authoring_forms import (
    inspect_project_learning_environment_contract,
)
from automation_studio.semantic_observation_product_contract import (
    project_semantic_transition_choices,
    semantic_fact_human_label,
)


ROOT = Path(__file__).resolve().parents[1]
ENVIRONMENT_SEED = (
    ROOT
    / "examples"
    / "phase13d_learned_behavior_reuse_product_gate"
    / "environment_seed.blueprint_v2.json"
)


def _observation(
    source: Path,
    *,
    frame_id: str,
    meter_value: float,
    matched: bool,
    mode: str,
    fresh: bool = True,
) -> dict:
    return {
        "ok": True,
        "reason": "OBSERVED",
        "source_blueprint_path": str(source.resolve(strict=False)),
        "scene_state": {
            "fresh": fresh,
            "frame_id": frame_id,
            "measurements": {
                "boss_hp": {
                    "value": meter_value,
                    "unit": "ratio",
                    "evidence_ids": ["evidence.meter"],
                }
            },
            "observations": {
                "template_target": {
                    "matched": matched,
                }
            },
            "facts": {
                "mode": mode,
            },
        },
    }


def test_oc5_transition_choices_only_project_changed_declared_fresh_facts(tmp_path: Path) -> None:
    source = tmp_path / "observation.blueprint_v2.json"
    before = _observation(
        source,
        frame_id="frame.before",
        meter_value=0.80,
        matched=False,
        mode="battle",
    )
    after = _observation(
        source,
        frame_id="frame.after",
        meter_value=0.55,
        matched=True,
        mode="battle",
    )

    projection = project_semantic_transition_choices(
        declared_scene_paths=(
            "measurements.boss_hp",
            "observations.template_target.matched",
            "facts.mode",
            "facts.not_present",
        ),
        before_observation=before,
        after_observation=after,
        expected_source_blueprint_path=source,
    )

    assert projection["ready"] is True
    assert projection["choice_count"] == 2
    by_path = {item["scene_path"]: item for item in projection["choices"]}
    assert by_path["measurements.boss_hp.value"]["before_expected"] == 0.80
    assert by_path["measurements.boss_hp.value"]["after_expected"] == 0.55
    assert by_path["observations.template_target.matched"]["before_expected"] is False
    assert by_path["observations.template_target.matched"]["after_expected"] is True
    assert "facts.mode" not in by_path
    assert all(item["human_confirmation_required"] is True for item in by_path.values())
    assert all(item["semantic_truth_claimed"] is False for item in by_path.values())
    assert projection["automatic_semantic_grounding"] is False
    assert projection["review_authority"] is False
    assert projection["verification_authority"] is False
    assert projection["runner_authority"] is False
    assert projection["input_authority"] is False


def test_oc5_transition_choices_fail_closed_on_source_or_freshness_mismatch(tmp_path: Path) -> None:
    source = tmp_path / "observation.blueprint_v2.json"
    other = tmp_path / "other.blueprint_v2.json"
    before = _observation(
        source,
        frame_id="frame.before",
        meter_value=1.0,
        matched=False,
        mode="battle",
    )
    after_other = _observation(
        other,
        frame_id="frame.after",
        meter_value=0.5,
        matched=True,
        mode="battle",
    )

    mismatch = project_semantic_transition_choices(
        declared_scene_paths=("measurements.boss_hp",),
        before_observation=before,
        after_observation=after_other,
        expected_source_blueprint_path=source,
    )
    assert mismatch["ready"] is False
    assert mismatch["choices"] == []

    stale_after = deepcopy(before)
    stale_after["scene_state"]["frame_id"] = "frame.after.stale"
    stale_after["scene_state"]["fresh"] = False
    stale_after["scene_state"]["measurements"]["boss_hp"]["value"] = 0.4
    stale = project_semantic_transition_choices(
        declared_scene_paths=("measurements.boss_hp",),
        before_observation=before,
        after_observation=stale_after,
        expected_source_blueprint_path=source,
    )
    assert stale["ready"] is False
    assert stale["choices"] == []

    same_frame = deepcopy(before)
    same_frame["scene_state"]["measurements"]["boss_hp"]["value"] = 0.25
    duplicate = project_semantic_transition_choices(
        declared_scene_paths=("measurements.boss_hp",),
        before_observation=before,
        after_observation=same_frame,
        expected_source_blueprint_path=source,
    )
    assert duplicate["ready"] is False
    assert duplicate["choices"] == []


def test_oc5_semantic_fact_label_is_shared_normal_user_vocabulary() -> None:
    assert semantic_fact_human_label("measurements.boss_hp.value") == "Meter · boss_hp"
    assert (
        semantic_fact_human_label("observations.template_target.matched")
        == "Template · target · 是否出现"
    )
    assert (
        semantic_fact_human_label("observations.yolo_enemy.matched")
        == "检测 · enemy · 是否识别"
    )
    assert semantic_fact_human_label("facts.menu_open") == "事实 · menu_open"


def test_oc5_project_environment_context_reuses_existing_formal_contract(tmp_path: Path) -> None:
    assert ENVIRONMENT_SEED.is_file()
    result = inspect_project_learning_environment_contract([ENVIRONMENT_SEED])

    assert result["status"] == "READY"
    assert result["environment_contract_id"] == "phase13d.learned_text_entry_window.v1"
    assert result["formal_existing_contract_reused"] is True
    assert result["contract_invented"] is False
    assert result["mutation_authority"] is False

    blank_path = tmp_path / "blank.blueprint_v2.json"
    save_blueprint_v2(make_blank_project(), blank_path)
    missing = inspect_project_learning_environment_contract([blank_path])
    assert missing["status"] == "MISSING"
    assert missing["environment_contract_id"] == ""
    assert missing["contract_invented"] is False


def test_oc5_project_environment_context_conflict_fails_closed(tmp_path: Path) -> None:
    left = load_blueprint_v2(ENVIRONMENT_SEED)
    right = load_blueprint_v2(ENVIRONMENT_SEED)
    right.meta["self_authoring_environment_contract"]["contract_id"] = (
        "oc5.conflicting.environment.v1"
    )
    left_path = tmp_path / "left.blueprint_v2.json"
    right_path = tmp_path / "right.blueprint_v2.json"
    save_blueprint_v2(left, left_path)
    save_blueprint_v2(right, right_path)

    result = inspect_project_learning_environment_contract([left_path, right_path])

    assert result["status"] == "CONFLICT"
    assert result["environment_contract_id"] == ""
    assert sorted(result["candidate_contract_ids"]) == [
        "oc5.conflicting.environment.v1",
        "phase13d.learned_text_entry_window.v1",
    ]
    assert result["contract_invented"] is False


def test_oc5_observation_inspection_reuses_existing_semantic_declarations() -> None:
    source = (ROOT / "automation_studio" / "gameplay_io_profiles.py").read_text(
        encoding="utf-8"
    )

    assert "semantic_observation_contract_from_plan" in source
    assert "compile_blueprint_authoring_preview(" in source
    assert "self.node_registry" in source
    assert '"declared_semantic_scene_paths"' in source
    assert "semantic_contract.declared_semantic_scene_paths" in source
    for forbidden in (
        "RuntimePlan(",
        "Runner(",
        "InputService(",
        "capture_once(",
    ):
        assert forbidden not in source[source.index("    def inspect_observation_blueprint("):]


def test_oc5_learning_center_ordinary_mode_hides_engineering_fields_and_reuses_project_context() -> None:
    shell = (ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(
        encoding="utf-8"
    )

    assert "current_project_learning_context" in shell
    assert "ROLE_OBSERVATION_BLUEPRINT" in shell
    assert "ROLE_GAMEPLAY_BLUEPRINT" in shell
    assert "ROLE_WINDOW_TARGET" in shell
    assert "inspect_project_learning_environment_contract" in shell
    assert "① 读取动作前状态" in shell
    assert "② 读取动作后状态" in shell
    assert "确认：这个变化代表动作成功" in shell
    assert "project_semantic_transition_choices(" in shell
    assert "controller.observe_fresh_once()" in shell
    assert 'candidate_advanced_frame.setVisible(False)' in shell
    assert 'verification_observation_advanced.setVisible(False)' in shell
    assert "默认沿用项目的观察配置与目标窗口" in shell
    assert "configure_verification_observation_source(observe_after=False)" in shell

    # Existing authorities are still the only mutation path.
    assert "controller.build_hd10c_grounding_template(" in shell
    assert "controller.submit_candidate_grounding(" in shell
    assert "controller.submit_candidate_review(" in shell
    assert "controller.arm_candidate_verification(" in shell
    assert "controller.submit_saved_blueprint(project_path=path, approved_real_input=True)" in shell


def test_oc5_learning_center_does_not_invent_semantics_environment_or_execution_authority() -> None:
    forms = (
        ROOT / "automation_studio" / "learning_workflow_authoring_forms.py"
    ).read_text(encoding="utf-8")
    semantic = (
        ROOT / "automation_studio" / "semantic_observation_product_contract.py"
    ).read_text(encoding="utf-8")
    shell = (ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(
        encoding="utf-8"
    )

    assert '"contract_invented": False' in forms
    assert '"automatic_semantic_grounding": False' in semantic
    assert '"semantic_truth_claimed": False' in semantic
    assert "系统不会自动填写缺失的环境编号" in shell
    assert "Koyori 不会自动替你决定" in shell

    for source in (forms, semantic):
        for forbidden in (
            "submit_candidate_grounding(",
            "submit_candidate_review(",
            "arm_candidate_verification(",
            "submit_saved_blueprint(",
            "RuntimePlan(",
            "Runner(",
            "InputService(",
        ):
            assert forbidden not in source


def test_oc5_changed_sources_parse_cleanly() -> None:
    paths = (
        "automation_studio/semantic_observation_product_contract.py",
        "automation_studio/learning_workflow_authoring_forms.py",
        "automation_studio/gameplay_io_profiles.py",
        "automation_studio/gameplay_trial_workbench.py",
        "automation_studio/koyori_desktop_shell.py",
    )
    for relative in paths:
        ast.parse((ROOT / relative).read_text(encoding="utf-8"))


def test_oc5_living_checklist_has_oc4_and_oc5_sealed_once() -> None:
    checklist = (
        ROOT / "TEMP_KOYORI_ORGAN_MATURITY_COMPLETION_CHECKLIST.md"
    ).read_text(encoding="utf-8")
    active, ledger = checklist.split("# Completed Ledger", 1)

    assert "## OC4 — Teacher → C-end Exact Clickable Handoff" not in active
    assert "## OC5 — Learning UX De-engineering" not in active
    assert ledger.count("OC4 Teacher → C-end Exact Clickable Handoff — SEALED") == 1
    assert ledger.count("OC5 Learning UX De-engineering — SEALED") == 1
