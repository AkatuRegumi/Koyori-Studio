from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SURFACE = ROOT / "automation_studio" / "training_models_product_surface.py"


def test_current_project_model_is_presented_separately_from_training_job_history() -> None:
    source = SURFACE.read_text(encoding="utf-8")

    assert 'QGroupBox("项目默认识别模型", jobs_page)' in source
    assert 'project_model_status = QLabel("当前项目尚未选择识别模型"' in source
    assert 'project_model_id_value = QLineEdit(project_model_group)' in source
    assert 'project_model_path_value = QLineEdit(project_model_group)' in source
    assert (
        'QPushButton("打开项目模型蓝图", project_model_group)'
        in source
    )
    assert "refresh_current_project_model_card(current_defaults)" in source
    assert "open_current_project_model()" in source

    # Explain the durable semantics directly to the user instead of making a
    # Project Context reference look like a synthetic TrainingJob.
    assert (
        "此处显示项目选择的默认模型"
        in source
    )
    assert "下方只列出实际训练记录" in source

    # No fake job identity is injected into the real job browser.
    assert "project.current_model" not in source
    assert "CURRENT PROJECT MODEL" not in source
    assert 'rows.insert(0, project_model_row)' not in source
    assert 'row["project_context_current"] = True' not in source


def test_project_model_continuity_uses_project_truth_not_persisted_jobs_root() -> None:
    source = SURFACE.read_text(encoding="utf-8")

    assert "def _fresh_project_context_defaults()" in source
    assert "project_training_models_workbench_defaults(" in source
    assert "current_defaults = _fresh_project_context_defaults()" in source
    assert 'current_defaults.get("model_resource_path"' in source
    assert 'current_defaults.get("model_resource_asset_kind"' in source

    # The current Project model card is refreshed from durable Project Context
    # whenever Project defaults are applied.
    apply_anchor = source.index("def apply_project_context_defaults()")
    apply_body = source[apply_anchor : apply_anchor + 1400]
    assert "refresh_current_project_model_card(current_defaults)" in apply_body

    # Adopting a model in the same open window refreshes Project presentation
    # and then refreshes the genuine TrainingJob list separately.
    adoption = source[source.index("def set_selected_model_as_project_model()") : source.index("def open_selected_model()")]
    assert "apply_project_context_defaults()\n            load_jobs()" in adoption

    # The fix must not auto-rewrite Jobs root to the external ModelResource
    # location or invent a filesystem-derived Project relationship.
    assert "jobs_root.setText(model_path)" not in source
    assert "jobs_root.setText(Path(model_path" not in source


def test_training_surface_populates_project_model_card_and_real_jobs_on_open() -> None:
    source = SURFACE.read_text(encoding="utf-8")

    assert "open_project_model_blueprint.clicked.connect(open_current_project_model)" in source
    assert "load_jobs()" in source

    # Initial Project Context application happens before signal wiring and
    # initial job-list population; it fills the separate Project model card and
    # Vision fields without manufacturing a TrainingJob.
    initial_apply = source.index("    apply_project_context_defaults()")
    initial_load = source.index(
        "    # Populate only genuine TrainingJob records on open.",
        initial_apply,
    )
    assert initial_apply < initial_load
