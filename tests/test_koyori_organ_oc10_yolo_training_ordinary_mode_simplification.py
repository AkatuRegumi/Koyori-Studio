from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio import training_models_product_surface as surface


ROOT = Path(__file__).resolve().parents[1]


def test_oc10_ordinary_training_profile_uses_existing_tw2_defaults_without_new_authority(
    tmp_path: Path,
) -> None:
    profile = surface.project_ordinary_training_profile(tmp_path)

    assert profile["schema"] == surface.ORDINARY_TRAINING_PROFILE_SCHEMA
    assert profile["mode"] == "ordinary"
    assert profile["training_spec"]["base_model"] == "yolo26n.yaml"
    assert profile["training_spec"]["epochs"] == 20
    assert profile["training_spec"]["image_size"] == 640
    assert profile["training_spec"]["batch"] == 8
    assert profile["training_spec"]["device"] == "0"
    assert profile["training_spec"]["workers"] == 0
    assert profile["model_role"] == "global_perception"
    assert profile["advanced_override_supported"] is True
    assert profile["training_start_requires_explicit_human_action"] is True
    assert profile["model_review_still_required"] is True
    assert profile["observer_binding_still_required"] is True
    assert profile["runtime_admission_still_required"] is True
    assert profile["observe_still_uses_existing_product_path"] is True
    assert profile["hardware_auto_detection"] is False
    assert profile["backend_auto_selection"] is False
    assert profile["model_auto_approval"] is False
    assert profile["runtime_auto_admission"] is False
    assert profile["runner_authority"] is False
    assert profile["runtime_plan_authority"] is False
    assert profile["input_authority"] is False
    assert profile["capture_authority"] is False


def test_oc10_project_profile_inherits_project_scope_and_project_local_output_roots(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifest_path = tmp_path / "project" / "koyori.project.json"
    manifest_path.parent.mkdir(parents=True)
    manifest_path.write_text("{}\n", encoding="utf-8")
    dataset = manifest_path.parent / "Assets" / "Datasets" / "training"
    dataset.mkdir(parents=True)

    monkeypatch.setattr(
        surface,
        "project_training_models_workbench_defaults",
        lambda _path: {
            "project_id": "kproj_" + "a" * 32,
            "training_dataset_status": "RESOLVED",
            "training_dataset_path": str(dataset),
        },
    )

    profile = surface.project_ordinary_training_profile(
        tmp_path,
        project_manifest_path=manifest_path,
    )

    assert profile["project_id"] == "kproj_" + "a" * 32
    assert profile["training_dataset_status"] == "RESOLVED"
    assert Path(profile["training_dataset_path"]).resolve() == dataset.resolve()
    assert Path(profile["jobs_root"]).resolve() == (
        manifest_path.parent / "Assets" / "TrainingJobs"
    ).resolve()
    assert Path(profile["snapshots_root"]).resolve() == (
        manifest_path.parent / "Assets" / "TrainingSnapshots"
    ).resolve()
    assert profile["model_scope"] == {"project_id": "kproj_" + "a" * 32}


def test_oc10_normal_ui_hides_engineering_fields_until_advanced_and_reuses_existing_training_owner() -> None:
    source = (
        ROOT / "automation_studio" / "training_models_product_surface.py"
    ).read_text(encoding="utf-8")

    assert 'QGroupBox("训练设置"' in source
    assert 'QPushButton("显示高级训练设置"' in source
    assert 'spec_group = QGroupBox("高级 · 训练参数"' in source
    assert 'intent_group = QGroupBox("高级 · 模型用途和适用范围"' in source
    assert "spec_group.setVisible(False)" in source
    assert "intent_group.setVisible(False)" in source
    assert 'QPushButton("开始训练（人工确认）"' in source
    assert "prepare_human_training_job(" in source
    assert "run_human_training_job" in source
    assert "submit_model_resource_review" in source
    assert "submit_vision_model_bindings" in source
    assert "submit_vision_model_admissions" in source
    assert "submit_runtime_model_admission" in source
    assert "observe_vision_model_deployment_once" in source
    assert '"model_approval_authority": False' in source
    assert '"runtime_model_admission_authority": False' in source
    assert "runtime_plan.runner" not in source


def test_oc10_authority_facts_declare_ordinary_mode_without_auto_promotion() -> None:
    facts = surface.training_models_product_surface_authority_facts()

    assert facts["ordinary_training_profile_projection"] is True
    assert facts["ordinary_training_project_inheritance"] is True
    assert facts["ordinary_training_advanced_override_surface"] is True
    assert facts["ordinary_training_auto_backend_selection"] is False
    assert facts["ordinary_training_auto_model_approval"] is False
    assert facts["ordinary_training_auto_runtime_admission"] is False
    assert facts["training_start_authority"] is True
    assert facts["model_approval_authority"] is False
    assert facts["observer_profile_binding_authority"] is False
    assert facts["runtime_model_admission_authority"] is False
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["input_authority"] is False


def test_oc10_living_checklist_has_one_active_or_one_sealed_state_after_oc9() -> None:
    checklist = (
        ROOT / "TEMP_KOYORI_ORGAN_MATURITY_COMPLETION_CHECKLIST.md"
    ).read_text(encoding="utf-8")
    active, ledger = checklist.split("# Completed Ledger", 1)

    assert "## OC9 — Player-2 Normal Product Reachability" not in active
    assert ledger.count("OC9 Player-2 Normal Product Reachability — SEALED") == 1

    active_count = active.count("## OC10 — YOLO / Training Ordinary Mode Simplification")
    sealed_count = ledger.count("OC10 YOLO / Training Ordinary Mode Simplification — SEALED")
    assert (active_count, sealed_count) in {(1, 0), (0, 1)}
