from __future__ import annotations

import ast
from pathlib import Path

from automation_studio.human_evidence_projection import (
    human_evidence_authority_facts,
)
from automation_studio.koyori_project_asset_adoption import (
    project_asset_adoption_authority_facts,
)
from automation_studio.koyori_project_asset_index import (
    asset_index_authority_facts,
)
from automation_studio.koyori_project_asset_resolution import (
    asset_resolution_authority_facts,
)
from automation_studio.koyori_project_context import (
    project_context_authority_facts,
)
from automation_studio.koyori_project_home import (
    project_home_authority_facts,
)
from automation_studio.koyori_project_manifest import (
    project_manifest_authority_facts,
)
from automation_studio.koyori_project_packaging import (
    project_packaging_authority_facts,
)
from automation_studio.koyori_project_recovery import (
    project_recovery_authority_facts,
)
from automation_studio.koyori_project_workbench_context import (
    project_workbench_context_authority_facts,
)
from automation_studio.koyori_task_guide import (
    task_guide_authority_facts,
)


ROOT = Path(__file__).resolve().parents[1]


def test_project_system_cend_chapter_authority_matrix_has_no_second_execution_fact() -> None:
    fact_sets = {
        "manifest": project_manifest_authority_facts(),
        "asset_index": asset_index_authority_facts(),
        "asset_resolution": asset_resolution_authority_facts(),
        "project_context": project_context_authority_facts(),
        "workbench_context": project_workbench_context_authority_facts(),
        "human_evidence": human_evidence_authority_facts(),
        "project_home": project_home_authority_facts(),
        "task_guide": task_guide_authority_facts(),
        "asset_adoption": project_asset_adoption_authority_facts(),
        "project_recovery": project_recovery_authority_facts(),
        "project_packaging": project_packaging_authority_facts(),
    }

    forbidden_true_keys = {
        "runner_authority",
        "runtime_plan_authority",
        "runtime_execution_authority",
        "runtime_plan_compile_authority",
        "capture_authority",
        "input_authority",
        "input_ownership_authority",
        "model_approval_authority",
        "runtime_model_admission_authority",
        "learned_capability_promotion_authority",
        "window_runtime_lease_authority",
        "automatic_backend_selection",
        "silent_fallback",
        "project_store_authority",
        "resource_store_authority",
        "domain_asset_semantic_authority",
    }
    for name, facts in fact_sets.items():
        for key in forbidden_true_keys & set(facts):
            assert facts[key] is False, f"{name} unexpectedly owns {key}"


def test_project_system_cend_chapter_product_surfaces_keep_normal_path_and_advanced_escape_hatch() -> None:
    shell = (ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(
        encoding="utf-8"
    )
    training = (
        ROOT / "automation_studio" / "training_models_product_surface.py"
    ).read_text(encoding="utf-8")
    gameplay = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")

    # Home / Project entry exists and the task guide is the normal-user seam.
    assert "コヨリ 主页 · 项目中心" in shell
    assert 'QPushButton("我想教 Koyori…", home_frame)' in shell
    assert "load_task_oriented_teach_guide(" in shell
    assert "检查 / 修复 Project" in shell

    # Direct engineering surfaces remain available rather than being deleted.
    assert "Advanced / Developer Tools" in shell
    assert "open_training_models_control_center" in shell
    assert "open_gameplay_trial_workbench" in shell

    # Real Workbenches consume Project context/adoption seams; Project does not
    # replace their existing product services.
    assert "project_training_models_workbench_defaults" in training
    assert "adopt_annotation_project(" in training
    assert "adopt_approved_model_resource_blueprint(" in training
    assert "adopt_observation_blueprint(" in training
    assert "load_koyori_project_workbench_context" in gameplay


def test_project_system_cend_chapter_human_evidence_precedes_raw_without_hiding_raw() -> None:
    gameplay = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")

    assert 'diagnostics_tabs.addTab(human_summary_output, "结果")' in gameplay
    assert 'diagnostics_tabs.addTab(technical_details_output, "详情")' in gameplay
    assert 'diagnostics_tabs.addTab(raw_run_output, "JSON")' in gameplay
    assert gameplay.index("diagnostics_tabs.addTab(human_summary_output") < gameplay.index("diagnostics_tabs.addTab(raw_run_output")
    assert "project_gameplay_preflight_human_evidence(" in gameplay
    assert "project_canonical_run_human_evidence(" in gameplay
    assert "project_verified_gameplay_skill_human_evidence(" in gameplay
    assert "raw_run_output.setPlainText" in gameplay


def test_project_system_cend_chapter_projection_modules_do_not_import_execution_core() -> None:
    paths = (
        ROOT / "automation_studio" / "koyori_project_manifest.py",
        ROOT / "automation_studio" / "koyori_project_asset_index.py",
        ROOT / "automation_studio" / "koyori_project_asset_resolution.py",
        ROOT / "automation_studio" / "koyori_project_context.py",
        ROOT / "automation_studio" / "koyori_project_workbench_context.py",
        ROOT / "automation_studio" / "human_evidence_projection.py",
        ROOT / "automation_studio" / "koyori_project_home.py",
        ROOT / "automation_studio" / "koyori_task_guide.py",
        ROOT / "automation_studio" / "koyori_project_asset_adoption.py",
        ROOT / "automation_studio" / "koyori_project_recovery.py",
        ROOT / "automation_studio" / "koyori_project_packaging.py",
    )
    forbidden_fragments = (
        "runtime_plan.runner",
        "runtime_session",
        "guarded_game_pilot",
        "input_service",
        "input_ownership",
        "capture_backend_product",
        "runtime_model_admission_product",
        "approved_model_runtime_product",
        "learned_capability_repository",
    )

    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        bad = sorted(
            module
            for module in imported
            if any(fragment in module for fragment in forbidden_fragments)
        )
        assert not bad, f"{path.name} imports execution authority: {bad}"
