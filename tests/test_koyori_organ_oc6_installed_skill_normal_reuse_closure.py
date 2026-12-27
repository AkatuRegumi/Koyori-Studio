from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.installed_skill_product import (
    AMBIGUOUS,
    MATCHED,
    NO_MATCH,
    exact_skill_goal_request,
    match_installed_skill_request,
    project_installed_skill_catalog,
)


ROOT = Path(__file__).resolve().parents[1]


def _registry_match(
    *,
    entry_key: str,
    capability_id: str,
    display_name: str,
    intent_family: str,
    side_effect_policy: str = "SEND_INPUT",
) -> dict:
    return {
        "entry": {
            "entry_key": entry_key,
            "capability_id": capability_id,
            "revision": "r1",
            "content_hash": "sha256:" + ("a" * 64),
            "display_name": display_name,
            "description": f"已安装能力：{display_name}",
            "intent_family": intent_family,
            "semantic_tags": [display_name, intent_family],
            "side_effect_policy": side_effect_policy,
            "applicability": {"composition_family": "ui_interaction"},
        }
    }


def _semantic_entry(*, entry_key: str, scene_path: str, expected: object) -> dict:
    return {
        "entry_key": entry_key,
        "planning_eligible": True,
        "semantic_relationship_eligible": True,
        "provided_effects": [
            {
                "kind": "verified_scene_state_effect",
                "scene_path": scene_path,
                "operator": "eq",
                "expected": expected,
            }
        ],
        "context_constraints": [
            {
                "key": "composition_family",
                "operator": "eq",
                "expected": "ui_interaction",
            }
        ],
    }


def test_oc6_catalog_is_human_projection_over_existing_authority_snapshots() -> None:
    catalog = project_installed_skill_catalog(
        registry_matches=[
            _registry_match(
                entry_key="entry.open_inventory",
                capability_id="learned.capability.open_inventory",
                display_name="打开背包",
                intent_family="open_inventory",
            ),
            _registry_match(
                entry_key="entry.blocked",
                capability_id="learned.capability.blocked",
                display_name="打开商店",
                intent_family="open_shop",
            ),
        ],
        eligibility={
            "items": [
                {
                    "entry_key": "entry.open_inventory",
                    "status": "AVAILABLE_FOR_CURRENT_CONTEXT",
                    "blocking_reasons": [],
                    "deferred_constraints": [],
                },
                {
                    "entry_key": "entry.blocked",
                    "status": "BLOCKED",
                    "blocking_reasons": ["CURRENT_ENVIRONMENT_ID_UNAVAILABLE"],
                    "deferred_constraints": [],
                },
            ]
        },
        semantic_index_snapshot={
            "entries": [
                _semantic_entry(
                    entry_key="entry.open_inventory",
                    scene_path="facts.inventory_open",
                    expected=True,
                ),
                _semantic_entry(
                    entry_key="entry.blocked",
                    scene_path="facts.shop_open",
                    expected=True,
                ),
            ]
        },
    )

    assert catalog["count"] == 2
    assert catalog["reusable_candidate_count"] == 1
    assert catalog["read_only"] is True
    assert catalog["source_of_truth"] == (
        "existing_learned_behavior_library_registry_semantic_index"
    )
    assert catalog["second_registry_truth"] is False
    assert catalog["planner_authority"] is False
    assert catalog["materialization_authority"] is False
    assert catalog["execution_authority"] is False
    assert catalog["runner_authority"] is False
    assert catalog["input_authority"] is False
    assert catalog["admission_authority"] is False

    by_key = {item["entry_key"]: item for item in catalog["items"]}
    available = by_key["entry.open_inventory"]
    assert available["display_name"] == "打开背包"
    assert available["human_label"] == "打开背包"
    assert available["currently_reusable_candidate"] is True
    assert available["normal_user_internal_identity_hidden"] is True
    assert available["provided_effects"][0]["scene_path"] == "facts.inventory_open"

    blocked = by_key["entry.blocked"]
    assert blocked["currently_reusable_candidate"] is False
    assert "无法确认游戏环境" in blocked["blocking_summary"]


def test_oc6_natural_language_matching_is_deterministic_unique_ambiguous_or_no_match() -> None:
    first = {
        "entry_key": "entry.inventory",
        "capability_id": "learned.capability.inventory",
        "display_name": "打开背包",
        "description": "打开角色背包",
        "intent_family": "open_inventory",
        "semantic_tags": ["背包"],
    }
    second = {
        "entry_key": "entry.map",
        "capability_id": "learned.capability.map",
        "display_name": "打开地图",
        "description": "打开世界地图",
        "intent_family": "open_map",
        "semantic_tags": ["地图"],
    }
    unique = match_installed_skill_request(
        "帮我打开背包",
        {"items": [first, second]},
    )
    assert unique["status"] == MATCHED
    assert unique["selected"]["entry_key"] == "entry.inventory"
    assert unique["deterministic_matching"] is True
    assert unique["model_selected_capability"] is False
    assert unique["automatic_execution"] is False

    ambiguous = match_installed_skill_request(
        "打开菜单",
        {
            "items": [
                {**first, "entry_key": "entry.menu.a", "display_name": "打开菜单"},
                {**second, "entry_key": "entry.menu.b", "display_name": "打开菜单"},
            ]
        },
    )
    assert ambiguous["status"] == AMBIGUOUS
    assert ambiguous["selected"] == {}

    no_match = match_installed_skill_request(
        "今天天气不错",
        {"items": [first, second]},
    )
    assert no_match["status"] == NO_MATCH
    assert no_match["selected"] == {}


def test_oc6_exact_skill_goal_request_reuses_installed_semantic_effect_without_user_internal_fields(tmp_path) -> None:
    from tests.test_sc4_proposal_existing_composition_product_closure import _capability_asset
    entry = _capability_asset(tmp_path, "learned.capability.inventory", effect_path="facts.inventory_open")
    goal = exact_skill_goal_request(
        {
            "entry_key": entry.entry_key,
            "capability_id": "learned.capability.inventory",
            "revision": entry.revision,
            "content_hash": entry.content_hash,
            "registry_entry": entry.to_dict(),
            "intent_family": "open_inventory",
            "composition_family": "ui_interaction",
            "side_effect_policy": "SEND_INPUT",
            "provided_effects": [
                {
                    "scene_path": "facts.inventory_open",
                    "operator": "eq",
                    "expected": True,
                }
            ],
        }
    )

    assert goal == {
        "goal_predicate": {
            "kind": "scene_state_predicate",
            "scene_path": "facts.inventory_open",
            "operator": "eq",
            "expected": True,
            "require_fresh": True,
        },
        "goal_intent": "open_inventory",
        "composition_family": "ui_interaction",
        "side_effect_policy": "SEND_INPUT",
        "target_capability_id": "learned.capability.inventory",
        "target_entry_key": entry.entry_key,
        "target_revision": entry.revision,
        "target_content_hash": entry.content_hash,
        "confirmed_entry": entry.to_dict(),
    }

    with pytest.raises(
        ValueError,
        match="INSTALLED_SKILL_EXACTLY_ONE_PROVIDED_EFFECT_REQUIRED",
    ):
        exact_skill_goal_request(
            {
                "entry_key": "entry.bad",
                "capability_id": "learned.capability.bad",
                "intent_family": "bad",
                "composition_family": "ui_interaction",
                "side_effect_policy": "SEND_INPUT",
                "provided_effects": [],
            }
        )


def test_oc6_projection_module_has_no_second_registry_planner_materializer_or_execution_owner() -> None:
    source = (ROOT / "automation_studio" / "installed_skill_product.py").read_text(
        encoding="utf-8"
    )

    for forbidden in (
        "LearnedBehaviorLibrary(",
        "LearnedCapabilityRegistryRepository(",
        "LearnedCapabilitySemanticIndexRepository(",
        "CognitionSemanticCompositionActivation(",
        "CognitionSemanticCompositionFinalAdmission(",
        "RuntimePlan(",
        "Runner(",
        "InputService(",
        "ResidentRunSavedBlueprintRequest(",
    ):
        assert forbidden not in source


def test_oc6_local_control_preview_reads_existing_truth_and_invoke_reuses_sa1_sa2_canonical_submit() -> None:
    source = (ROOT / "automation_studio" / "resident_local_control.py").read_text(
        encoding="utf-8"
    )
    preview_start = source.index("    def _installed_skill_product_projection(")
    invoke_start = source.index("    def _installed_skill_invoke(", preview_start)
    dispatch_start = source.index("    def _dispatch(", invoke_start)
    preview = source[preview_start:invoke_start]
    invoke = source[invoke_start:dispatch_start]

    assert "self._learned_capability_registry_repository" in preview
    assert ".query(query, ensure_current=True)" in preview
    assert "self._learned_capability_semantic_index_repository" in preview
    assert ".synchronize()" in preview
    assert "project_current_capability_eligibility(" in preview
    assert "project_installed_skill_catalog(" in preview

    for token in (
        "self._installed_skill_preview(",
        "INSTALLED_SKILL_MATCH_CHANGED_RECONFIRM_REQUIRED",
        "self._host.observe_environment_fresh_once()",
        "begin_fresh_cognition_applicability_context",
        "self._cognition_semantic_composition_activation.activate(",
        "claim_latest_proposal(",
        "self._cognition_semantic_composition_final_admission.admit_and_materialize(",
        "self._inbox.submit(",
        "ResidentRunSavedBlueprintRequest(",
        "canonical_product_submission",
    ):
        assert token in invoke

    for forbidden in (
        "RuntimePlanRunner(",
        "InputService(",
        "OutputTransportExecutor(",
        "LearnedBehaviorLibrary(",
        "LearnedCapabilityRegistryRepository(",
    ):
        assert forbidden not in invoke

    read_only_start = source.index("RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS = {")
    read_only_end = source.index("\n}\n", read_only_start) + 3
    read_only_block = source[read_only_start:read_only_end]
    assert "CONTROL_INSTALLED_SKILL_PREVIEW" in read_only_block
    assert "CONTROL_INSTALLED_SKILL_INVOKE" not in read_only_block


def test_oc6_conversation_is_model_first_confirmation_surface_not_skill_authority() -> None:
    source = (
        ROOT / "automation_studio" / "resident_conversation_window.py"
    ).read_text(encoding="utf-8")

    assert source.count("    def request_installed_skill_catalog() -> None:") == 1
    assert source.count("    def dismiss_installed_skill() -> None:") == 1
    assert source.count("    def continue_installed_skill_as_chat() -> None:") == 1
    assert source.count("    def execute_installed_skill() -> None:") == 1
    assert source.count(
        "skills_details.clicked.connect(request_installed_skill_catalog)"
    ) == 1

    assert 'current_request["mode"] = "installed_skill_preview"' in source
    assert "conversation_skill_search_text(result)" in source
    assert "start_identity_chat(text, generation)" in source
    assert "CONTROL_INSTALLED_SKILL_PREVIEW" in source
    assert "CONTROL_INSTALLED_SKILL_INVOKE" in source
    assert 'QMessageBox.question(' in source
    assert 'QMessageBox.No,' in source
    assert '"operator_confirmed_real_input": bool(real_input_confirmed)' in source
    assert "我会做什么" in source
    assert "没有执行任何技能；自然回复已保留" in source
    assert "resident.installed_skill.preview_unavailable" in source
    assert "没有自动重试，也没有改走另一条隐藏执行路径" in source

    for forbidden in (
        "from automation_studio.learned_behavior_library import",
        "from automation_studio.learned_capability_registry import",
        "from automation_studio.cognition_semantic_composition_activation import",
        "from automation_studio.cognition_semantic_composition_final_admission import",
        "RuntimePlanRunner(",
        "InputService(",
    ):
        assert forbidden not in source


def test_oc6_living_checklist_records_single_sealed_history_entry() -> None:
    checklist = (
        ROOT / "TEMP_KOYORI_ORGAN_MATURITY_COMPLETION_CHECKLIST.md"
    ).read_text(encoding="utf-8")
    active, ledger = checklist.split("# Completed Ledger", 1)

    assert "## OC6 — Installed Skill Normal Reuse Closure" not in active
    assert ledger.count("OC6 Installed Skill Normal Reuse Closure — SEALED") == 1
