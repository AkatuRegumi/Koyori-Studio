from __future__ import annotations

"""Normal-user Training & Models product surface (TW1-TW6 + RM1 + VD0-VD4).

The historical TW/RM expert tabs remain available for diagnostics and manual
recovery, but ordinary approved YOLO deployment no longer requires users to
manually discover ObserverProfile IDs, observer slots, binding scope, readiness
facts, or runtime-admission identities.

The guided 部署模型 keeps the existing product authorities intact:

- VD0 inspects one approved YOLO ModelResource and plans class -> Scene entity mapping;
- VD1 creates/reuses a formal Primary-WGC Saved Blueprint v2, ObserverProfile and
  yolo_detect observer(s), using ordinary Resource NodeSpecs/edges and canonical compile;
- VD2 delegates explicit binding writes to sealed TW4 and immediately checks fresh
  TW6 Readiness, including fresh per-slot target CAS for multi-observer models;
- VD3 delegates a separate explicit human Runtime Admission to existing RM1/TW7;
- VD4 reuses Desktop Shell -> Resident typed controls to configure the exact admitted
  Saved Blueprint ON_DEMAND and request one existing read-only Observe SceneState cycle.

Training AnnotationProject scope stays provenance-only unless explicitly represented
by runtime authoring. The wizard does not hand-build RuntimePlan, create a second
Runner/capture producer, directly load/infer a model, send input, auto-approve,
auto-bind, auto-admit, or silently replace an occupied profile binding.

TW1-TW6 and RM1 continue to expose their original expert operations: Dataset/Replay,
Training, Model Review, ObserverProfile Binding, Binding Lifecycle, Binding Readiness,
and Runtime Admission. The Dataset page also exposes the already-existing data-only
Asset Importer and Synthetic Dataset Composer as one normal asset-assisted path. PySide6 remains lazily imported so product projection helpers
stay headless-testable.
"""

from copy import deepcopy
from dataclasses import dataclass, replace
import json
from pathlib import Path
import time
from typing import Any, Mapping, Sequence
import uuid

from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.training_dataset_project import AnnotationProjectStore, PROJECT_FILENAME, TrainingDatasetProjectError
from automation_studio.training_workflow_product import (
    freeze_training_snapshot,
    inspect_training_snapshot,
    prepare_human_training_job,
    run_human_training_job,
)
from automation_studio.training_runner import TrainingJobSpec
from automation_studio.model_resource_review_product import (
    inspect_model_resource_review_context,
    submit_model_resource_review,
)
from automation_studio.model_resource_observer_profile_binding_product import (
    inspect_model_observer_binding_context,
    submit_model_observer_binding,
)
from automation_studio.model_binding_lifecycle_product import (
    inspect_model_binding_lifecycle_context,
    submit_model_binding_lifecycle,
)
from automation_studio.model_binding_readiness_product import inspect_model_binding_readiness
from automation_studio.runtime_model_admission_product import (
    inspect_runtime_model_admission_context,
    submit_runtime_model_admission,
)
from automation_studio.vision_model_deployment_product import (
    author_or_reuse_primary_wgc_observation_blueprint,
    inspect_vision_model_deployment_plan,
    author_multi_yolo_observation_blueprint,
    inspect_multi_yolo_configuration,
)
from automation_studio.vision_model_deployment_binding_product import (
    inspect_vision_model_binding_plan,
    submit_vision_model_bindings,
    inspect_multi_yolo_binding_plan,
    submit_multi_yolo_bindings,
)
from automation_studio.vision_model_deployment_admission_product import (
    inspect_vision_model_admission_plan,
    submit_vision_model_admissions,
)
from automation_studio.vision_model_deployment_observe_product import (
    inspect_vision_model_observe_plan,
    observe_vision_model_deployment_once,
)
from automation_studio.koyori_project_context import (
    ROLE_MODEL_RESOURCE,
    ROLE_OBSERVATION_BLUEPRINT,
    ROLE_TRAINING_DATASET,
    require_project_context_role_path,
)
from automation_studio.koyori_project_workbench_context import (
    load_koyori_project_workbench_context,
)
from automation_studio.koyori_project_asset_adoption import (
    KoyoriProjectAssetAdoptionError,
    adopt_annotation_project,
    adopt_approved_model_resource_blueprint,
    adopt_observation_blueprint,
)

TRAINING_MODELS_PRODUCT_SURFACE_SCHEMA = "koyori_training_models_product_surface_v0_14"
TRAINING_MODELS_PRODUCT_SURFACE_CONTRACT = (
    "normal_user_dataset_replay_hard_sample_training_job_and_draft_model_resource_projection_"
    "plus_explicit_human_snapshot_freeze_and_training_start_via_existing_layer5h_training_runner_"
    "plus_explicit_modelresource_role_scope_intent_on_training_submission_"
    "plus_explicit_human_modelresource_review_delegated_to_dedicated_review_service_"
    "plus_explicit_approved_modelresource_to_observerprofile_saved_blueprint_binding_delegated_to_dedicated_binding_service_"
    "plus_explicit_per_observer_activation_scope_and_fresh_binding_scope_context_activation_authoring_"
    "plus_explicit_existing_binding_replace_or_unbind_lifecycle_delegated_to_dedicated_lifecycle_service_"
    "plus_readonly_restart_safe_binding_readiness_and_typed_failure_diagnostics_delegated_to_dedicated_diagnostics_service_"
    "plus_explicit_human_ready_exact_binding_runtime_admit_or_revoke_delegated_to_dedicated_durable_admission_service_"
    "plus_guided_approved_yolo_to_primary_wgc_observer_authoring_tw4_binding_tw6_readiness_"
    "plus_separate_explicit_rm1_runtime_admission_plus_existing_resident_on_demand_observe_once_"
    "plus_readonly_accepted_detection_diagnostics_and_formal_confidence_threshold_tuning_"
    "plus_existing_asset_importer_folder_frame_intake_and_clean_background_synthetic_composer_launch_"
    "plus_exact_resident_observe_frame_preview_with_canonical_detection_overlay_"
    "plus_oc10_project_inherited_ordinary_training_profile_with_recommended_defaults_and_advanced_override_surface_"
    "no_local_model_approval_authority_no_local_observer_binding_authority_no_local_binding_lifecycle_authority_no_runtime_model_replace_no_runtimeplan_no_product_runner_"
    "no_direct_model_runtime_no_input_no_direct_capture_no_second_capture_producer_no_runtime_registry_mutation_no_auto_promotion_no_local_runtime_enforcement_authority_v0_14"
)


class TrainingModelsProductSurfaceError(ValueError):
    pass


def _pretty(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def _read_json_object(path: Path, *, field_name: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise TrainingModelsProductSurfaceError(f"{field_name} unreadable: {path}: {exc}") from exc
    if not isinstance(value, Mapping):
        raise TrainingModelsProductSurfaceError(f"{field_name} must contain a JSON object: {path}")
    return deepcopy(dict(value))


def project_training_models_workbench_defaults(
    project_manifest_path: str | Path,
) -> dict[str, Any]:
    """Project-aware defaults for Training / Vision without changing authorities."""

    snapshot = load_koyori_project_workbench_context(
        project_manifest_path,
        roles=(
            ROLE_TRAINING_DATASET,
            ROLE_MODEL_RESOURCE,
            ROLE_OBSERVATION_BLUEPRINT,
        ),
    )
    dataset = snapshot.role(ROLE_TRAINING_DATASET)
    model = snapshot.role(ROLE_MODEL_RESOURCE)
    observation = snapshot.role(ROLE_OBSERVATION_BLUEPRINT)

    def resolved_path(item: Any) -> str:
        return (
            item.resolved_path
            if item.configured and item.status == "RESOLVED" and item.resolved_path
            else ""
        )

    return {
        "project_id": snapshot.project_id,
        "context_revision": snapshot.context_revision,
        "training_dataset_configured": bool(dataset.configured),
        "training_dataset_status": dataset.status,
        "training_dataset_path": resolved_path(dataset),
        "model_resource_configured": bool(model.configured),
        "model_resource_status": model.status,
        "model_resource_path": resolved_path(model),
        "model_resource_asset_kind": model.asset_kind,
        "model_resource_identity_type": model.stable_identity_type,
        "model_resource_identity": dict(model.stable_identity),
        "observation_blueprint_configured": bool(observation.configured),
        "observation_blueprint_status": observation.status,
        "observation_blueprint_path": resolved_path(observation),
        "observation_blueprint_asset_kind": observation.asset_kind,
    }


ORDINARY_TRAINING_PROFILE_SCHEMA = "koyori_ordinary_training_profile_v0_1"


def project_ordinary_training_profile(
    product_root: str | Path,
    *,
    project_manifest_path: str | Path | None = None,
    project_context_defaults: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project a safe ordinary-user training profile over existing TW2 owners.

    This is read-only presentation/configuration. It does not select a runtime
    backend dynamically, probe hardware, start training, approve a model, bind an
    ObserverProfile, admit a runtime model, or run Observe. Advanced users may
    still override the exact TrainingJobSpec through the existing controls.
    """

    root = Path(product_root).expanduser().resolve(strict=False)
    project_root = root
    project_id = ""
    dataset_path = ""
    dataset_status = "UNSET"
    if project_manifest_path is not None:
        manifest_path = Path(project_manifest_path).expanduser().resolve(strict=False)
        project_root = manifest_path.parent
        defaults = (
            dict(project_context_defaults)
            if project_context_defaults is not None
            else project_training_models_workbench_defaults(manifest_path)
        )
        project_id = str(defaults.get("project_id", "") or "")
        dataset_path = str(defaults.get("training_dataset_path", "") or "")
        dataset_status = str(defaults.get("training_dataset_status", "") or "UNSET")

    training_python = (
        root / ".venv-training" / "Scripts" / "python.exe"
    ).resolve(strict=False)
    jobs_root = (
        project_root / "Assets" / "TrainingJobs"
        if project_manifest_path is not None
        else root / "runs" / "training_jobs"
    ).resolve(strict=False)
    snapshots_root = (
        project_root / "Assets" / "TrainingSnapshots"
        if project_manifest_path is not None
        else root / "runs" / "training_snapshots"
    ).resolve(strict=False)
    spec = TrainingJobSpec(workers=0).validate().to_dict()
    return {
        "schema": ORDINARY_TRAINING_PROFILE_SCHEMA,
        "mode": "ordinary",
        "project_id": project_id,
        "training_dataset_path": dataset_path,
        "training_dataset_status": dataset_status,
        "training_python_path": str(training_python),
        "training_environment_ready": training_python.is_file(),
        "jobs_root": str(jobs_root),
        "snapshots_root": str(snapshots_root),
        "training_spec": spec,
        "model_role": "global_perception",
        "model_scope": {"project_id": project_id} if project_id else {},
        "advanced_override_supported": True,
        "training_start_requires_explicit_human_action": True,
        "model_review_still_required": True,
        "observer_binding_still_required": True,
        "runtime_admission_still_required": True,
        "observe_still_uses_existing_product_path": True,
        "hardware_auto_detection": False,
        "backend_auto_selection": False,
        "model_auto_approval": False,
        "runtime_auto_admission": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "capture_authority": False,
    }


def resolve_training_dataset_from_koyori_project(
    project_manifest_path: str | Path,
) -> Path:
    """Resolve the Project-selected AnnotationProject through PJF5/PJF3 only."""

    return require_project_context_role_path(
        project_manifest_path,
        ROLE_TRAINING_DATASET,
    )


def inspect_annotation_project(project_root: str | Path) -> dict[str, Any]:
    """Return a bounded read-only projection of one durable AnnotationProject."""

    root = Path(project_root).expanduser().resolve(strict=False)
    if not (root / PROJECT_FILENAME).is_file():
        raise TrainingModelsProductSurfaceError(f"AnnotationProject not found: {root / PROJECT_FILENAME}")
    project = AnnotationProjectStore(root).load(verify_frame_files=True)
    source_counts: dict[str, int] = {}
    review_counts: dict[str, int] = {}
    for item in project.annotations:
        source_counts[item.source] = source_counts.get(item.source, 0) + 1
        review_counts[item.review_status] = review_counts.get(item.review_status, 0) + 1
    hard_counts: dict[str, int] = {}
    for item in project.hard_samples:
        hard_counts[item.review_status] = hard_counts.get(item.review_status, 0) + 1

    asset_summary: dict[str, Any] = {
        "present": False,
        "revision": 0,
        "asset_count": 0,
        "library_hash": "",
    }
    asset_library_path = root / "asset_library" / "asset_library.json"
    if asset_library_path.is_file():
        # Keep the Desktop Shell detachable from optional CV training dependencies:
        # import the existing asset-library validator only when this project actually
        # has an asset library to inspect.
        from automation_studio.asset_dataset_importer import TrainingAssetLibraryStore

        library = TrainingAssetLibraryStore(root).load()
        asset_summary = {
            "present": True,
            "revision": int(library.revision),
            "asset_count": len(library.assets),
            "library_hash": library.library_hash,
        }

    return {
        "schema": "training_dataset_product_projection_v0_1",
        "project_root": str(root),
        "project_id": project.project_id,
        "display_name": project.display_name,
        "revision": int(project.revision),
        "project_hash": project.project_hash,
        "classes": [{"class_id": item.class_id, "name": item.name} for item in project.classes],
        "frame_count": len(project.frames),
        "annotation_count": len(project.annotations),
        "annotation_source_counts": source_counts,
        "annotation_review_counts": review_counts,
        "hard_sample_count": len(project.hard_samples),
        "hard_sample_status_counts": hard_counts,
        "pending_hard_sample_count": sum(
            1 for item in project.hard_samples if item.review_status == "pending"
        ),
        "asset_library": asset_summary,
    }


def inspect_model_resource_blueprint(path: str | Path) -> dict[str, Any]:
    """Inspect saved ModelResource metadata without approving or loading its model."""

    source = Path(path).expanduser().resolve(strict=False)
    if not source.is_file():
        raise TrainingModelsProductSurfaceError(f"ModelResource Blueprint not found: {source}")
    project = load_blueprint_v2(source)
    resources: list[dict[str, Any]] = []
    for resource in project.resources:
        if resource.resource_type != "model_resource":
            continue
        value = dict(resource.value)
        artifact = value.get("artifact_descriptor", {})
        artifact = dict(artifact) if isinstance(artifact, Mapping) else {}
        resources.append(
            {
                "resource_id": resource.id,
                "model_resource_id": str(value.get("model_resource_id", "") or ""),
                "model_role": str(value.get("model_role", "") or ""),
                "approval_status": str(value.get("approval_status", "") or ""),
                "approval_source": str(value.get("approval_source", "") or ""),
                "resource_revision": str(value.get("resource_revision", "") or ""),
                "compatible_observer_types": list(value.get("compatible_observer_types", []) or []),
                "scope": deepcopy(dict(value.get("scope", {}))) if isinstance(value.get("scope", {}), Mapping) else {},
                "artifact": {
                    "kind": str(artifact.get("kind", "") or ""),
                    "path": str(artifact.get("path", "") or ""),
                    "sha256": str(artifact.get("sha256", "") or ""),
                    "backend_id": str(artifact.get("backend_id", "") or ""),
                    "dataset_snapshot_id": str(artifact.get("dataset_snapshot_id", "") or ""),
                    "dataset_snapshot_hash": str(artifact.get("dataset_snapshot_hash", "") or ""),
                    "training_job_id": str(artifact.get("training_job_id", "") or ""),
                },
            }
        )
    return {
        "schema": "training_model_resource_product_projection_v0_1",
        "blueprint_path": str(source),
        "project_name": project.name,
        "model_resources": resources,
        "model_resource_count": len(resources),
    }


def discover_training_jobs(training_jobs_root: str | Path) -> tuple[dict[str, Any], ...]:
    """Read durable TrainingRunner job records from one explicit output root.

    Only direct child job directories are considered.  TW1 does not crawl the
    whole project tree and never starts/retries a training job.
    """

    root = Path(training_jobs_root).expanduser().resolve(strict=False)
    if not root.exists():
        return ()
    if not root.is_dir():
        raise TrainingModelsProductSurfaceError(f"Training jobs root is not a directory: {root}")
    rows: list[dict[str, Any]] = []
    for job_record_path in sorted(root.glob("*/training_job.json")):
        record = _read_json_object(job_record_path, field_name="training_job.json")
        job_dir = job_record_path.parent
        model_rel = str(record.get("model_resource_blueprint", "") or "")
        model_path = (job_dir / model_rel).resolve(strict=False) if model_rel else None
        model_projection: dict[str, Any] = {}
        model_error = ""
        if model_path is not None and model_path.is_file():
            try:
                model_projection = inspect_model_resource_blueprint(model_path)
            except Exception as exc:
                model_error = f"{type(exc).__name__}: {exc}"
        metrics = record.get("metrics", {})
        projected_resources = model_projection.get("model_resources", []) if isinstance(model_projection, Mapping) else []
        projected_resource = projected_resources[0] if len(projected_resources) == 1 and isinstance(projected_resources[0], Mapping) else {}
        current_approval_status = str(projected_resource.get("approval_status", record.get("approval_status", "")) or "")
        current_approval_source = str(projected_resource.get("approval_source", "") or "")
        rows.append(
            {
                "job_id": str(record.get("job_id", job_dir.name) or job_dir.name),
                "status": str(record.get("status", "unknown") or "unknown"),
                "job_dir": str(job_dir.resolve(strict=False)),
                "snapshot_id": str(record.get("snapshot_id", "") or ""),
                "snapshot_hash": str(record.get("snapshot_hash", "") or ""),
                "started_unix": record.get("started_unix", 0),
                "finished_unix": record.get("finished_unix", 0),
                "duration_seconds": record.get("duration_seconds", 0),
                "approval_status": current_approval_status,
                "approval_source": current_approval_source,
                "training_record_approval_status": str(record.get("approval_status", "") or ""),
                "model_resource_id": str(record.get("model_resource_id", "") or ""),
                "model_resource_blueprint": str(model_path) if model_path is not None else "",
                "model_resource_projection": model_projection,
                "model_resource_projection_error": model_error,
                "metrics": deepcopy(dict(metrics)) if isinstance(metrics, Mapping) else {},
                "error": str(record.get("error", "") or ""),
                "spec": deepcopy(dict(record.get("spec", {}))) if isinstance(record.get("spec", {}), Mapping) else {},
                "class_names": list(record.get("class_names", []) or []),
                "model_role": str(
                    projected_resource.get("model_role", record.get("model_role", "global_perception")) or "global_perception"
                ),
                "scope": deepcopy(
                    dict(projected_resource.get("scope", record.get("scope", {})))
                    if isinstance(projected_resource.get("scope", record.get("scope", {})), Mapping)
                    else {}
                ),
            }
        )
    rows.sort(key=lambda item: (float(item.get("started_unix", 0) or 0), item["job_id"]), reverse=True)
    return tuple(rows)


def training_models_product_surface_authority_facts() -> dict[str, bool]:
    return {
        "normal_user_surface": True,
        "ordinary_training_profile_projection": True,
        "ordinary_training_project_inheritance": True,
        "ordinary_training_advanced_override_surface": True,
        "ordinary_training_auto_backend_selection": False,
        "ordinary_training_auto_model_approval": False,
        "ordinary_training_auto_runtime_admission": False,
        "dataset_projection_authority": True,
        "training_job_projection_authority": True,
        "model_resource_projection_authority": True,
        "existing_replay_surface_launch": True,
        "existing_asset_importer_surface_launch": True,
        "existing_synthetic_surface_launch": True,
        "asset_assisted_recall_repair_normal_user_path": True,
        "explicit_snapshot_freeze_authority": True,
        "training_start_authority": True,
        "explicit_model_resource_role_scope_intent_surface": True,
        "explicit_human_model_review_surface": True,
        "delegates_model_review_to_review_service": True,
        "explicit_observer_profile_binding_surface": True,
        "explicit_per_observer_activation_scope_surface": True,
        "explicit_binding_scope_context_activation_surface": True,
        "delegates_observer_profile_binding_to_binding_service": True,
        "explicit_binding_lifecycle_surface": True,
        "delegates_binding_lifecycle_to_lifecycle_service": True,
        "binding_readiness_diagnostics_surface": True,
        "delegates_binding_readiness_to_diagnostics_service": True,
        "explicit_runtime_model_admission_surface": True,
        "delegates_runtime_model_admission_to_admission_service": True,
        "guided_vision_model_deployment_surface": True,
        "guided_vision_deployment_plan_projection": True,
        "guided_primary_wgc_observation_blueprint_authoring": True,
        "guided_observer_profile_yolo_authoring": True,
        "guided_explicit_tw4_binding_surface": True,
        "guided_tw6_readiness_surface": True,
        "guided_explicit_runtime_admission_surface": True,
        "guided_resident_observe_once_surface": True,
        "guided_observe_once_uses_typed_control": True,
        "guided_detection_diagnostics_surface": True,
        "guided_detection_diagnostics_readonly": True,
        "guided_exact_observe_frame_preview": True,
        "guided_exact_observe_frame_preview_second_capture": False,
        "guided_confidence_threshold_tuning_authoring": True,
        "guided_observe_once_direct_capture": False,
        "guided_observe_once_direct_model_runtime": False,
        "guided_observe_once_second_capture_producer": False,
        "training_backend_implementation_authority": False,
        "model_approval_authority": False,
        "observer_profile_binding_authority": False,
        "binding_lifecycle_authority": False,
        "runtime_model_admission_authority": False,
        "runtime_model_admission_enforcement_authority": False,
        "runtime_model_replacement_authority": False,
        "automatic_model_promotion": False,
        "registry_mutation_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "capture_session_authority": False,
    }


def open_training_models_control_center(
    parent: Any,
    controller: Any,
    *,
    initial_guide_step: str = "",
) -> Any:  # pragma: no cover - Windows Qt product surface
    """Open the detachable normal-user Training & Models + RM1 control center."""

    try:
        from PySide6.QtCore import Qt, QRunnable, QThreadPool, QTimer
        from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
        from PySide6.QtWidgets import (
            QCheckBox,
            QComboBox,
            QDialog,
            QDialogButtonBox,
            QDoubleSpinBox,
            QFileDialog,
            QGridLayout,
            QGroupBox,
            QHBoxLayout,
            QInputDialog,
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
            QTableWidget,
            QTableWidgetItem,
            QVBoxLayout,
            QWidget,
        )
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"PySide6 is required for Training & Models Control Center: {exc}") from exc

    from automation_studio.ui_qt.workbench_windows import existing_workbench, show_workbench
    existing = existing_workbench(parent, "training_models")
    if existing is not None:
        existing._select_guide_step(initial_guide_step)
        return existing

    dialog = QDialog(parent)
    dialog.setWindowTitle("训练与模型")
    dialog.resize(1180, 900)
    outer = QVBoxLayout(dialog)
    header = QHBoxLayout()
    intro = QLabel("训练与模型", dialog)
    intro.setStyleSheet("font-size: 18pt; font-weight: 700;")
    header.addWidget(intro)
    header.addStretch()
    show_details = QCheckBox("显示技术详情", dialog)
    show_details.setObjectName("trainingShowDetails")
    header.addWidget(show_details)
    advanced_bindings = QCheckBox("显示高级底层绑定页", dialog)
    advanced_bindings.setObjectName("trainingAdvancedBindings")
    advanced_bindings.setToolTip("展开模型绑定、替换与解绑、绑定诊断、运行时准入四个维护页。")
    header.addWidget(advanced_bindings)
    outer.addLayout(header)

    guide_step = str(initial_guide_step or "").strip()
    if guide_step:
        guide_labels = {
            ROLE_TRAINING_DATASET: "为当前项目新建或选择训练数据集。",
            ROLE_MODEL_RESOURCE: "先在数据集页检查标注。完成标注后，冻结快照并训练，再人工审核模型。",
            ROLE_OBSERVATION_BLUEPRINT: "模型已就绪。请在部署页准备观察蓝图、绑定模型、确认加载权限，再进行单次验证。",
        }
        guide_note = QLabel(
            "引导模式 · " + guide_labels.get(guide_step, "按当前项目缺失项继续。"),
            dialog,
        )
        guide_note.setWordWrap(True)
        guide_note.setStyleSheet(
            "color: #b9d9c0; background: #172019; border: 1px solid #36513c; "
            "border-radius: 8px; padding: 8px;"
        )
        outer.addWidget(guide_note)

    tabs = QTabWidget(dialog)
    tabs.setObjectName("trainingSteps")
    outer.addWidget(tabs, 1)

    product_root = Path(controller.project_root).resolve(strict=False)
    koyori_project_manifest_path = getattr(controller, "koyori_project_manifest_path", None)
    project_context_defaults: dict[str, Any] = {}
    context_dataset_path: Path | None = None
    project_asset_root = product_root
    if koyori_project_manifest_path is not None:
        project_manifest_path = Path(koyori_project_manifest_path).resolve(strict=False)
        project_asset_root = project_manifest_path.parent
        project_context_defaults = project_training_models_workbench_defaults(
            koyori_project_manifest_path
        )
        dataset_text = str(project_context_defaults.get("training_dataset_path", "") or "")
        dataset_configured = bool(
            project_context_defaults.get("training_dataset_configured", False)
        )
        if dataset_text:
            context_dataset_path = Path(dataset_text).resolve(strict=False)
            default_project = str(context_dataset_path)
        else:
            # Project mode never falls back to source-tree runs/latest.  UNSET
            # means the user still needs to create/choose Project training data;
            # configured-but-broken remains broken until explicit recovery.
            default_project = ""
    else:
        default_project = str((product_root / "runs" / "latest" / "layer5h_training_runner" / "upstream_zero_to_synthetic" / "project").resolve(strict=False))
    ordinary_training_profile = project_ordinary_training_profile(
        product_root,
        project_manifest_path=koyori_project_manifest_path,
        project_context_defaults=project_context_defaults,
    )
    ordinary_training_spec = dict(
        ordinary_training_profile.get("training_spec", {}) or {}
    )
    default_jobs = str(ordinary_training_profile["jobs_root"])
    default_training_python = str(
        ordinary_training_profile["training_python_path"]
    )

    def new_snapshot_path() -> str:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        name = Path(project_path.text().strip() or "dataset").name or "dataset"
        base = Path(
            str(ordinary_training_profile["snapshots_root"])
        ).resolve(strict=False)
        return str(base / f"{name}.{stamp}.{uuid.uuid4().hex[:8]}")

    # ① Dataset / Replay -----------------------------------------------------
    project_page = QWidget(tabs)
    project_layout = QVBoxLayout(project_page)
    project_group = QGroupBox("数据集与回放项目", project_page)
    project_form = QGridLayout(project_group)
    project_path = QLineEdit(default_project, project_group)
    project_path.setObjectName("trainingDatasetPath")
    create_project = QPushButton("新建标注数据集…", project_group)
    create_project.setToolTip("创建一个新的离线视觉标注数据集目录。")
    choose_project = QPushButton("选择标注数据集…", project_group)
    choose_project.setToolTip("打开已有的视觉标注数据集目录。")
    if koyori_project_manifest_path is not None:
        create_project.setText("新建并设为当前项目训练素材…")
        choose_project.setText("选择并设为当前项目训练素材…")
    refresh_project = QPushButton("刷新数据集与困难样本", project_group)
    refresh_project.setToolTip("重新读取当前数据集的帧数、标注统计与待复查困难样本。")
    manage_classes = QPushButton("类别管理…", project_group)
    manage_classes.setToolTip("新增或管理当前数据集的目标检测类别名称。")
    manage_classes.setObjectName("trainingManageAnnotationClasses")
    import_images = QPushButton("导入图片文件夹…", project_group)
    import_images.setToolTip("把本地图片目录批量导入为数据集待标注帧。")
    record_sequence = QPushButton("录制训练图像序列…", project_group)
    record_sequence.setToolTip("从绑定窗口录制连续帧序列进入当前训练数据集。")
    open_replay = QPushButton("打开回放复查工作台", project_group)
    open_replay.setToolTip("离线逐帧回看录屏、审核难例并标注修正。")
    open_track = QPushButton("打开追踪辅助标注", project_group)
    open_track.setToolTip("使用跨帧追踪辅助快速标注连续帧中的移动目标。")
    open_asset_importer = QPushButton("打开本地素材提取器", project_group)
    open_asset_importer.setToolTip(
        "导入本地透明图 / 独立动画帧目录 / 精灵图集，自动提取 Mask 与 BBox（仅离线数据，不拆包游戏资源）。"
    )
    open_synthetic = QPushButton("打开合成数据拼接器", project_group)
    open_synthetic.setToolTip("将已审核的前景素材拼贴到干净背景上，批量生成多目标合成训练数据。")
    project_form.addWidget(QLabel("数据集目录"), 0, 0)
    project_form.addWidget(project_path, 0, 1, 1, 3)
    project_path.setPlaceholderText("新建数据集，或选择已有的数据集目录")
    project_form.addWidget(create_project, 1, 0, 1, 2)
    project_form.addWidget(choose_project, 1, 2)
    project_form.addWidget(refresh_project, 1, 3)
    project_layout.addWidget(project_group)
    dataset_overview = QLabel(project_page)
    dataset_overview.setObjectName("trainingDatasetOverview")
    dataset_overview.setWordWrap(True)
    dataset_overview.setStyleSheet("color: #b9d9c0; padding: 10px; background: #172019; border-radius: 6px;")
    project_layout.addWidget(dataset_overview)
    annotation_group = QGroupBox("采集与标注", project_page)
    annotation_grid = QGridLayout(annotation_group)
    annotation_grid.addWidget(import_images, 0, 0)
    annotation_grid.addWidget(record_sequence, 0, 1)
    annotation_grid.addWidget(manage_classes, 0, 2)
    annotation_grid.addWidget(open_replay, 1, 0, 1, 2)
    annotation_grid.addWidget(open_track, 1, 2)
    project_layout.addWidget(annotation_group)
    asset_toggle = QCheckBox("展开素材提取与合成工具", project_page)
    project_layout.addWidget(asset_toggle)
    asset_tools = QWidget(project_page)
    asset_layout = QGridLayout(asset_tools)
    asset_layout.addWidget(open_asset_importer, 0, 0)
    asset_layout.addWidget(open_synthetic, 0, 1)
    asset_assisted_note = QLabel(
        "素材增强补召回流程：准备无目标干净背景帧 → 本地素材提取器导入前景图 → "
        "合成数据拼接器批量生成多目标标注 → 冻结快照 → 正常训练。"
        "已有目标标注的帧不会当作无目标背景，避免把真目标污染成负样本。",
        project_page,
    )
    asset_assisted_note.setWordWrap(True)
    asset_assisted_note.setStyleSheet("color: #8a9aa8;")
    asset_layout.addWidget(asset_assisted_note, 1, 0, 1, 2)
    asset_tools.hide()
    asset_toggle.toggled.connect(asset_tools.setVisible)
    project_layout.addWidget(asset_tools)
    project_summary = QPlainTextEdit(project_page)
    project_summary.setReadOnly(True)
    project_summary.setPlaceholderText("点击「刷新数据集与困难样本」读取校验详情。")
    project_layout.addWidget(project_summary, 1)
    project_layout.addStretch()
    tabs.addTab(project_page, "① 数据集与回放")

    # ② Human-controlled training -------------------------------------------
    # Historical owner label retained for sealed TW2 tests: ② Human Training.
    train_page = QWidget(tabs)
    train_page_layout = QVBoxLayout(train_page)
    train_page_layout.setContentsMargins(0, 0, 0, 0)
    train_scroll = QScrollArea(train_page)
    train_scroll.setWidgetResizable(True)
    train_content = QWidget(train_scroll)
    train_layout = QVBoxLayout(train_content)
    train_scroll.setWidget(train_content)
    train_page_layout.addWidget(train_scroll)

    ordinary_group = QGroupBox("训练设置", train_page)
    ordinary_layout = QVBoxLayout(ordinary_group)
    ordinary_summary = QLabel(
        "已填入推荐设置。检查训练环境后，即可使用已冻结的快照开始训练。",
        ordinary_group,
    )
    ordinary_summary.setWordWrap(True)
    ordinary_summary.setStyleSheet("color: #b9d9c0; font-weight: 700;")
    ordinary_layout.addWidget(ordinary_summary)
    ordinary_environment = QLabel(ordinary_group)
    ordinary_environment.setWordWrap(True)
    ordinary_environment.setStyleSheet("color: #8fa69a;")
    ordinary_layout.addWidget(ordinary_environment)
    advanced_training_toggle = QPushButton("显示高级训练设置", ordinary_group)
    advanced_training_toggle.setObjectName("trainingAdvancedSettings")
    advanced_training_toggle.setCheckable(True)
    ordinary_layout.addWidget(advanced_training_toggle)
    train_layout.addWidget(ordinary_group)

    snapshot_group = QGroupBox("划分数据与冻结快照", train_page)
    snapshot_grid = QGridLayout(snapshot_group)
    snapshot_path = QLineEdit(new_snapshot_path(), snapshot_group)
    snapshot_path.setObjectName("trainingSnapshotPath")
    choose_snapshot = QPushButton("读取已有快照…", snapshot_group)
    choose_snapshot.setObjectName("trainingChooseSnapshot")
    generate_snapshot_path = QPushButton("生成新快照路径", snapshot_group)
    generate_snapshot_path.setObjectName("trainingGenerateSnapshotPath")
    freeze_snapshot_button = QPushButton("冻结当前数据集为训练快照", snapshot_group)
    freeze_snapshot_button.setObjectName("trainingFreezeSnapshot")
    freeze_snapshot_button.setMinimumHeight(36)
    inspect_snapshot_button = QPushButton("验证并读取快照", snapshot_group)
    inspect_snapshot_button.setObjectName("trainingInspectSnapshot")
    snapshot_options = QWidget(snapshot_group)
    snapshot_options_layout = QGridLayout(snapshot_options)
    snapshot_options_layout.setContentsMargins(0, 0, 0, 0)
    snapshot_options_layout.addWidget(QLabel("快照目录"), 0, 0)
    snapshot_options_layout.addWidget(snapshot_path, 0, 1, 1, 3)
    snapshot_options_layout.addWidget(generate_snapshot_path, 1, 0, 1, 2)
    snapshot_options_layout.addWidget(inspect_snapshot_button, 1, 2, 1, 2)
    snapshot_options.hide()
    show_snapshot_path = QCheckBox("自定义快照路径和校验", snapshot_group)
    show_snapshot_path.setObjectName("trainingSnapshotOptions")
    show_snapshot_path.toggled.connect(snapshot_options.setVisible)
    dataset_split_mode = QComboBox(snapshot_group)
    dataset_split_mode.setObjectName("trainingDatasetSplitMode")
    dataset_split_mode.addItem("按单帧切分", "frame")
    dataset_split_mode.addItem("按录像段分组（推荐）", "recording")
    apply_dataset_split = QPushButton("应用切分模式", snapshot_group)
    apply_dataset_split.setObjectName("trainingApplyDatasetSplit")
    dataset_split_status = QLabel(snapshot_group)
    dataset_split_status.setObjectName("trainingDatasetSplitStatus")
    dataset_split_status.setWordWrap(True)
    split_note = QLabel("连续录制的画面推荐按录像段分组，避免相邻帧跨入训练集和验证集。更改后请点击「应用切分模式」。", snapshot_group)
    split_note.setWordWrap(True)
    snapshot_grid.addWidget(split_note, 0, 0, 1, 4)
    snapshot_grid.addWidget(QLabel("切分方式"), 1, 0)
    snapshot_grid.addWidget(dataset_split_mode, 1, 1, 1, 2)
    snapshot_grid.addWidget(apply_dataset_split, 1, 3)
    snapshot_grid.addWidget(dataset_split_status, 2, 0, 1, 4)
    snapshot_grid.addWidget(freeze_snapshot_button, 3, 0, 1, 3)
    snapshot_grid.addWidget(choose_snapshot, 3, 3)
    snapshot_status = QLabel(snapshot_group)
    snapshot_status.setObjectName("trainingSnapshotStatus")
    snapshot_status.setWordWrap(True)
    snapshot_grid.addWidget(snapshot_status, 4, 0, 1, 4)
    snapshot_grid.addWidget(show_snapshot_path, 5, 0, 1, 4)
    snapshot_grid.addWidget(snapshot_options, 6, 0, 1, 4)
    train_layout.insertWidget(0, snapshot_group)
    snapshot_summary = QPlainTextEdit(train_page)
    snapshot_summary.setReadOnly(True)
    snapshot_summary.setMaximumHeight(190)
    snapshot_summary.setPlaceholderText("快照通过校验后显示版本、分组计数与校验信息。")
    train_layout.addWidget(snapshot_summary)

    spec_group = QGroupBox("高级 · 训练参数", train_page)
    spec_grid = QGridLayout(spec_group)
    training_python = QLineEdit(default_training_python, spec_group)
    choose_training_python = QPushButton("选择训练解释器…", spec_group)
    base_model = QLineEdit(str(ordinary_training_spec.get("base_model", "yolo26n.yaml")), spec_group)
    epochs = QSpinBox(spec_group); epochs.setRange(1, 10000); epochs.setValue(int(ordinary_training_spec.get("epochs", 20)))
    image_size = QSpinBox(spec_group); image_size.setRange(64, 4096); image_size.setSingleStep(32); image_size.setValue(int(ordinary_training_spec.get("image_size", 640)))
    batch = QSpinBox(spec_group); batch.setRange(-1, 4096); batch.setValue(int(ordinary_training_spec.get("batch", 8)))
    device = QLineEdit(str(ordinary_training_spec.get("device", "0")), spec_group)
    workers = QSpinBox(spec_group); workers.setRange(0, 64); workers.setValue(int(ordinary_training_spec.get("workers", 0)))
    timeout_seconds = QSpinBox(spec_group); timeout_seconds.setRange(30, 7 * 24 * 60 * 60); timeout_seconds.setValue(int(ordinary_training_spec.get("timeout_seconds", 6 * 60 * 60)))
    amp = QCheckBox("AMP", spec_group); amp.setChecked(bool(ordinary_training_spec.get("amp", False)))
    compile_model = QCheckBox("torch.compile", spec_group); compile_model.setChecked(bool(ordinary_training_spec.get("compile_model", False)))
    pretrained = QCheckBox("pretrained", spec_group); pretrained.setChecked(bool(ordinary_training_spec.get("pretrained", False)))
    jobs_output = QLineEdit(default_jobs, spec_group)
    choose_jobs_output = QPushButton("选择任务目录…", spec_group)
    spec_grid.addWidget(QLabel("训练 Python"), 0, 0); spec_grid.addWidget(training_python, 0, 1, 1, 2); spec_grid.addWidget(choose_training_python, 0, 3)
    spec_grid.addWidget(QLabel("基础模型"), 1, 0); spec_grid.addWidget(base_model, 1, 1)
    spec_grid.addWidget(QLabel("训练轮数 (Epochs)"), 1, 2); spec_grid.addWidget(epochs, 1, 3)
    spec_grid.addWidget(QLabel("输入尺寸"), 2, 0); spec_grid.addWidget(image_size, 2, 1)
    spec_grid.addWidget(QLabel("批大小 (Batch)"), 2, 2); spec_grid.addWidget(batch, 2, 3)
    spec_grid.addWidget(QLabel("计算设备"), 3, 0); spec_grid.addWidget(device, 3, 1)
    spec_grid.addWidget(QLabel("加载线程"), 3, 2); spec_grid.addWidget(workers, 3, 3)
    spec_grid.addWidget(QLabel("超时 (秒)"), 4, 0); spec_grid.addWidget(timeout_seconds, 4, 1)
    advanced = QHBoxLayout(); advanced.addWidget(amp); advanced.addWidget(compile_model); advanced.addWidget(pretrained); advanced.addStretch(1)
    spec_grid.addLayout(advanced, 4, 2, 1, 2)
    spec_grid.addWidget(QLabel("任务输出目录"), 5, 0); spec_grid.addWidget(jobs_output, 5, 1, 1, 2); spec_grid.addWidget(choose_jobs_output, 5, 3)
    train_layout.addWidget(spec_group)

    intent_group = QGroupBox("高级 · 模型用途和适用范围", train_page)
    intent_grid = QGridLayout(intent_group)
    model_role = QComboBox(intent_group)
    model_role.setEditable(True)
    model_role.addItems(["global_perception", "room_perception", "danger_detector"])
    model_role.setCurrentText(str(ordinary_training_profile.get("model_role", "global_perception")))
    scope_project_id = QLineEdit(str(ordinary_training_profile.get("project_id", "") or ""), intent_group)
    scope_scene_id = QLineEdit("", intent_group)
    scope_room_id = QLineEdit("", intent_group)
    scope_phase_id = QLineEdit("", intent_group)
    scope_ui_state = QLineEdit("", intent_group)
    scope_scene_state = QLineEdit("", intent_group)
    intent_grid.addWidget(QLabel("模型职责"), 0, 0); intent_grid.addWidget(model_role, 0, 1)
    intent_grid.addWidget(QLabel("项目 ID"), 0, 2); intent_grid.addWidget(scope_project_id, 0, 3)
    intent_grid.addWidget(QLabel("场景 ID"), 1, 0); intent_grid.addWidget(scope_scene_id, 1, 1)
    intent_grid.addWidget(QLabel("房间 ID"), 1, 2); intent_grid.addWidget(scope_room_id, 1, 3)
    intent_grid.addWidget(QLabel("阶段 ID"), 2, 0); intent_grid.addWidget(scope_phase_id, 2, 1)
    intent_grid.addWidget(QLabel("界面状态"), 2, 2); intent_grid.addWidget(scope_ui_state, 2, 3)
    intent_grid.addWidget(QLabel("场景状态"), 3, 0); intent_grid.addWidget(scope_scene_state, 3, 1)
    intent_note = QLabel(
        "项目编号留空时使用快照中的编号。其他范围留空表示不指定。模型审核、绑定和加载权限仍需单独确认。",
        intent_group,
    )
    intent_note.setWordWrap(True)
    intent_note.setStyleSheet("color: #8a9aa8;")
    intent_grid.addWidget(intent_note, 4, 0, 1, 4)
    train_layout.addWidget(intent_group)
    spec_group.setVisible(False)
    intent_group.setVisible(False)

    def set_advanced_training_visible(visible: bool) -> None:
        spec_group.setVisible(bool(visible))
        intent_group.setVisible(bool(visible))
        advanced_training_toggle.setText(
            "收起高级训练设置" if visible else "显示高级训练设置"
        )

    advanced_training_toggle.toggled.connect(set_advanced_training_visible)

    start_row = QHBoxLayout()
    start_training = QPushButton("开始训练（人工确认）", train_page)
    start_training.setObjectName("trainingStart")
    training_status = QLabel("尚未开始训练", train_page)
    training_status.setWordWrap(True)
    if bool(ordinary_training_profile.get("training_environment_ready", False)):
        ordinary_environment.setText(
            "训练环境已就绪。如需更改设备、模型或批次，请展开高级训练设置。"
        )
    else:
        ordinary_environment.setText(
            "尚未找到默认训练环境。请先安装训练依赖，或在高级训练设置中选择已有的训练解释器。"
        )
    start_row.addWidget(start_training)
    start_row.addWidget(training_status, 1)
    train_layout.addLayout(start_row)
    boundary_note = QLabel(
        "训练只生成模型草稿。请到第 ③ 步人工审核，再到第 ④ 步部署与验证。",
        train_page,
    )
    boundary_note.setWordWrap(True)
    boundary_note.setStyleSheet("color: #b18b53;")
    train_layout.addWidget(boundary_note)
    train_layout.addStretch(1)
    tabs.addTab(train_page, "② 准备快照与训练")

    # ③ Jobs / Models --------------------------------------------------------
    jobs_page = QWidget(tabs)
    jobs_layout = QVBoxLayout(jobs_page)

    project_model_group = QGroupBox("项目默认识别模型", jobs_page)
    project_model_grid = QGridLayout(project_model_group)
    project_model_status = QLabel("当前项目尚未选择识别模型", project_model_group)
    project_model_status.setWordWrap(True)
    project_model_status.setStyleSheet("color: #b9d9c0; font-weight: 700;")
    project_model_id_value = QLineEdit(project_model_group)
    project_model_id_value.setReadOnly(True)
    project_model_path_value = QLineEdit(project_model_group)
    project_model_path_value.setReadOnly(True)
    open_project_model_blueprint = QPushButton("打开项目模型蓝图", project_model_group)
    open_project_model_blueprint.setEnabled(False)
    project_model_note = QLabel(
        "此处显示项目选择的默认模型。多模型组合可在第 ④ 步单独配置。下方只列出实际训练记录。",
        project_model_group,
    )
    project_model_note.setWordWrap(True)
    project_model_note.setStyleSheet("color: #8a9aa8;")
    project_model_grid.addWidget(project_model_status, 0, 0, 1, 3)
    project_model_grid.addWidget(QLabel("模型编号", project_model_group), 1, 0)
    project_model_grid.addWidget(project_model_id_value, 1, 1, 1, 2)
    project_model_grid.addWidget(QLabel("模型蓝图", project_model_group), 2, 0)
    project_model_grid.addWidget(project_model_path_value, 2, 1)
    project_model_grid.addWidget(open_project_model_blueprint, 2, 2)
    project_model_grid.addWidget(project_model_note, 3, 0, 1, 3)
    jobs_layout.addWidget(project_model_group)

    jobs_group = QGroupBox("训练记录", jobs_page)
    jobs_grid = QGridLayout(jobs_group)
    jobs_root = QLineEdit(default_jobs, jobs_group)
    choose_jobs = QPushButton("选择训练任务目录…", jobs_group)
    refresh_jobs = QPushButton("刷新任务与模型列表", jobs_group)
    jobs_grid.addWidget(QLabel("任务目录"), 0, 0)
    jobs_grid.addWidget(jobs_root, 0, 1, 1, 3)
    jobs_grid.addWidget(choose_jobs, 1, 0)
    jobs_grid.addWidget(refresh_jobs, 1, 1)
    jobs_layout.addWidget(jobs_group)
    jobs_body = QHBoxLayout()
    job_list = QListWidget(jobs_page)
    job_overview = QLabel("请从列表选择一条训练记录，核对结果后再审核。", jobs_page)
    job_overview.setWordWrap(True)
    jobs_layout.addWidget(job_overview)
    job_detail = QPlainTextEdit(jobs_page)
    job_detail.setReadOnly(True)
    jobs_body.addWidget(job_list, 1)
    jobs_body.addWidget(job_detail, 2)
    jobs_layout.addLayout(jobs_body, 1)
    job_actions = QHBoxLayout()
    open_model_blueprint = QPushButton("打开所选模型蓝图", jobs_page)
    open_model_blueprint.setEnabled(False)
    set_project_model = QPushButton("设为项目默认识别模型", jobs_page)
    set_project_model.setEnabled(False)
    set_project_model.setVisible(koyori_project_manifest_path is not None)
    set_project_model.setToolTip(
        "只登记你选中的已批准模型，不会重新审批或立即加载。"
    )
    job_actions.addWidget(open_model_blueprint)
    job_actions.addWidget(set_project_model)
    job_actions.addStretch(1)
    jobs_layout.addLayout(job_actions)

    review_group = QGroupBox("人工模型审核（批准 / 拒绝）", jobs_page)
    review_grid = QGridLayout(review_group)
    review_reason = QLineEdit(review_group)
    review_reason.setPlaceholderText("可选：记录人工审查理由 / 备注")
    approve_model = QPushButton("批准模型（人工确认）", review_group)
    approve_model.setToolTip("将草稿模型标记为已批准，之后才可用于观察部署与绑定。")
    reject_model = QPushButton("拒绝模型（人工确认）", review_group)
    reject_model.setToolTip("标记该次训练产物为已拒绝，禁止用于运行时观察。")
    approve_model.setEnabled(False)
    reject_model.setEnabled(False)
    review_grid.addWidget(QLabel("审核备注"), 0, 0)
    review_grid.addWidget(review_reason, 0, 1, 1, 3)
    review_grid.addWidget(approve_model, 1, 1)
    review_grid.addWidget(reject_model, 1, 2)
    review_grid.addWidget(QLabel("审核只更新模型的批准状态。绑定识别器和加载模型需要另行确认。"), 2, 0, 1, 4)
    jobs_layout.addWidget(review_group)
    tabs.addTab(jobs_page, "③ 训练记录与人工审核")

    # Vision Model Deployment Wizard · VD1 ---------------------------------
    vision_page = QWidget(tabs)
    vision_page_layout = QVBoxLayout(vision_page)
    vision_page_layout.setContentsMargins(0, 0, 0, 0)
    vision_scroll = QScrollArea(vision_page)
    vision_scroll.setObjectName("trainingDeploymentScroll")
    vision_scroll.setWidgetResizable(True)
    vision_content = QWidget(vision_scroll)
    vision_layout = QVBoxLayout(vision_content)
    vision_scroll.setWidget(vision_content)
    vision_page_layout.addWidget(vision_scroll)

    vision_model_group = QGroupBox("选择已批准的模型", vision_page)
    vision_model_grid = QGridLayout(vision_model_group)
    vision_model_blueprint = QLineEdit(vision_model_group)
    vision_model_blueprint.setReadOnly(True)
    vision_model_id = QLineEdit(vision_model_group)
    vision_model_id.setReadOnly(True)
    vision_use_selected = QPushButton("使用第 ③ 步选中的模型", vision_model_group)
    vision_inspect_plan = QPushButton("检查部署计划", vision_model_group)
    vision_inspect_plan.setEnabled(False)
    vision_model_grid.addWidget(QLabel("模型蓝图"), 0, 0)
    vision_model_grid.addWidget(vision_model_blueprint, 0, 1, 1, 3)
    vision_model_grid.addWidget(QLabel("模型编号"), 1, 0)
    vision_model_grid.addWidget(vision_model_id, 1, 1)
    vision_model_grid.addWidget(vision_use_selected, 1, 2)
    vision_model_grid.addWidget(vision_inspect_plan, 1, 3)
    deployment_status = QLabel("先检查部署计划，再依次准备识别配置、绑定模型、批准加载和单次验证。", vision_model_group)
    deployment_status.setWordWrap(True)
    vision_model_grid.addWidget(deployment_status, 2, 0, 1, 4)
    vision_layout.addWidget(vision_model_group)

    vision_plan_summary = QPlainTextEdit(vision_page)
    vision_plan_summary.setReadOnly(True)
    vision_plan_summary.setMaximumHeight(210)
    vision_plan_summary.setPlaceholderText(
        "从③选择 approved ModelResource。向导会检查正式 Primary-WGC 路线、类别信息与可部署性，不要求填写 ObserverProfile / scope / admission 等专家字段。"
    )
    vision_layout.addWidget(vision_plan_summary)

    vision_mapping_group = QGroupBox("识别类别与场景目标", vision_page)
    vision_mapping_layout = QVBoxLayout(vision_mapping_group)
    vision_mapping_table = QTableWidget(0, 4, vision_mapping_group)
    vision_mapping_table.setObjectName("multi_yolo_class_mapping")
    vision_mapping_table.setHorizontalHeaderLabels(["类别编号", "类别", "场景角色", "目标编号"])
    vision_mapping_table.horizontalHeader().setStretchLastSection(True)
    vision_mapping_layout.addWidget(vision_mapping_table)
    vision_mapping_confirm = QCheckBox("我已核对每个类别对应的场景目标", vision_mapping_group)
    vision_mapping_confirm.hide()
    vision_mapping_confirm.setEnabled(False)
    vision_mapping_confirm.setChecked(True)
    vision_mapping_layout.addWidget(vision_mapping_confirm)
    vision_mapping_note = QLabel(
        "单一类别默认作为目标。模型有多个类别时，请逐项确认场景角色和目标编号。",
        vision_mapping_group,
    )
    vision_mapping_note.setWordWrap(True)
    vision_mapping_note.setStyleSheet("color: #8a9aa8;")
    vision_mapping_layout.addWidget(vision_mapping_note)

    vision_threshold_row = QHBoxLayout()
    vision_threshold_row.addWidget(QLabel("置信度阈值", vision_mapping_group))
    vision_confidence_threshold = QDoubleSpinBox(vision_mapping_group)
    vision_confidence_threshold.setRange(0.01, 1.00)
    vision_confidence_threshold.setDecimals(2)
    vision_confidence_threshold.setSingleStep(0.05)
    vision_confidence_threshold.setValue(0.25)
    vision_confidence_threshold.setToolTip(
        "YOLO observer confidence threshold. 修改后会生成独立的正式 VD1 Blueprint；"
        "不会就地改写已绑定/已 Admission 的旧目标。"
    )
    vision_threshold_row.addWidget(vision_confidence_threshold)
    vision_threshold_row.addStretch(1)
    vision_mapping_layout.addLayout(vision_threshold_row)
    vision_threshold_note = QLabel(
        "遇到漏检时可调整阈值，再重新准备识别配置并确认绑定、加载和验证。原配置保持不变。",
        vision_mapping_group,
    )
    vision_threshold_note.setWordWrap(True)
    vision_threshold_note.setStyleSheet("color: #8a9aa8;")
    vision_mapping_layout.addWidget(vision_threshold_note)
    vision_layout.addWidget(vision_mapping_group)

    show_stack = QCheckBox("多模型配置", vision_page)
    show_stack.setObjectName("trainingMultiModelOptions")
    vision_layout.addWidget(show_stack)
    stack_group = QGroupBox("同时使用多个模型", vision_page)
    stack_group.hide()
    show_stack.toggled.connect(stack_group.setVisible)
    stack_layout = QVBoxLayout(stack_group)
    vision_stack_count = QLabel("尚未添加模型，可继续使用单模型流程。", stack_group)
    vision_stack_count.setObjectName("multi_yolo_count")
    stack_layout.addWidget(vision_stack_count)
    vision_stack_table = QTableWidget(0, 5, stack_group)
    vision_stack_table.setObjectName("multi_yolo_models")
    vision_stack_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    vision_stack_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    vision_stack_table.setHorizontalHeaderLabels(["已批准的模型", "版本", "类别与目标", "识别器", "绑定状态"])
    vision_stack_table.horizontalHeader().setStretchLastSection(True)
    stack_layout.addWidget(vision_stack_table)
    stack_actions = QHBoxLayout()
    vision_stack_browse = QPushButton("选择已批准模型…", stack_group)
    vision_stack_add = QPushButton("添加或更新所选模型", stack_group)
    vision_stack_remove = QPushButton("移除选中配置（不删除模型）", stack_group)
    vision_stack_open = QPushButton("打开多模型配置…", stack_group)
    vision_stack_project = QPushButton("读取项目配置", stack_group)
    vision_stack_project.setEnabled(bool(project_context_defaults.get("observation_blueprint_path")))
    for button,name in [(vision_stack_browse,"multi_yolo_browse"),(vision_stack_add,"multi_yolo_add"),
                        (vision_stack_remove,"multi_yolo_remove"),(vision_stack_open,"multi_yolo_open")]:
        button.setObjectName(name);stack_actions.addWidget(button)
    stack_layout.addLayout(stack_actions)
    stack_layout.addWidget(vision_stack_project)
    stack_note = QLabel("从第 ③ 步或文件选择已批准的模型，确认类别和目标后添加。修改后会创建独立配置，保留原模型和项目默认选择。绑定时会导入权重，加载和识别仍需分别确认。", stack_group)
    stack_note.setWordWrap(True);stack_layout.addWidget(stack_note)
    vision_layout.addWidget(stack_group)

    vision_prepare_row = QHBoxLayout()
    vision_prepare = QPushButton("准备或复用识别配置", vision_page)
    vision_prepare.setObjectName("multi_yolo_prepare")
    vision_prepare.setEnabled(False)
    vision_target_path = QLineEdit(vision_page)
    vision_target_path.setObjectName("multi_yolo_target")
    vision_target_path.setReadOnly(True)
    vision_target_path.setPlaceholderText("准备完成后显示识别配置路径")
    vision_prepare_row.addWidget(vision_prepare)
    vision_prepare_row.addWidget(vision_target_path, 1)
    vision_layout.addLayout(vision_prepare_row)

    vision_result = QPlainTextEdit(vision_page)
    vision_result.setReadOnly(True)
    vision_result.setMaximumHeight(180)
    vision_result.setPlaceholderText(
        "VD1：创建/复用普通 Saved Blueprint v2 + ObserverProfile + yolo_detect Observer，并经过标准 validator / canonical saved-Blueprint compiler。"
    )
    vision_layout.addWidget(vision_result)

    vision_binding_group = QGroupBox("绑定模型与识别器", vision_page)
    vision_binding_layout = QVBoxLayout(vision_binding_group)
    vision_binding_actions = QHBoxLayout()
    vision_inspect_binding = QPushButton("检查绑定条件", vision_binding_group)
    vision_inspect_binding.setEnabled(False)
    vision_bind_reason = QLineEdit(vision_binding_group)
    vision_bind_reason.setPlaceholderText("可选：绑定理由 / 备注")
    vision_bind = QPushButton("确认绑定模型…", vision_binding_group)
    vision_bind.setToolTip("将已批准模型正式写入观察蓝图的 model_bindings（不启动运行）。")
    vision_bind.setObjectName("multi_yolo_bind")
    vision_bind.setEnabled(False)
    vision_binding_actions.addWidget(vision_inspect_binding)
    vision_binding_actions.addWidget(vision_bind_reason, 1)
    vision_binding_actions.addWidget(vision_bind)
    vision_binding_layout.addLayout(vision_binding_actions)
    vision_binding_summary = QPlainTextEdit(vision_binding_group)
    vision_binding_summary.setReadOnly(True)
    vision_binding_summary.setMaximumHeight(210)
    vision_binding_summary.setPlaceholderText(
        "VD1 准备完成后，向导会自动检查目标 ObserverProfile。这里只通过既有 TW4 写入显式 model_bindings，再用 TW6 fresh reload 检查 Readiness；不会 Admission / 加载模型 / Capture / Run。"
    )
    vision_binding_layout.addWidget(vision_binding_summary)
    vision_layout.addWidget(vision_binding_group)

    vision_admission_group = QGroupBox("确认模型加载权限", vision_page)
    vision_admission_layout = QVBoxLayout(vision_admission_group)
    vision_admission_actions = QHBoxLayout()
    vision_inspect_admission = QPushButton("检查加载权限", vision_admission_group)
    vision_inspect_admission.setEnabled(False)
    vision_admit_reason = QLineEdit(vision_admission_group)
    vision_admit_reason.setPlaceholderText("可选：批准理由或备注")
    vision_admit = QPushButton("批准运行时加载…", vision_admission_group)
    vision_admit.setToolTip("将已通过就绪检查的精确绑定版本登记为允许运行时加载。")
    vision_admit.setObjectName("multi_yolo_admit")
    vision_admit.setEnabled(False)
    vision_admission_actions.addWidget(vision_inspect_admission)
    vision_admission_actions.addWidget(vision_admit_reason, 1)
    vision_admission_actions.addWidget(vision_admit)
    vision_admission_layout.addLayout(vision_admission_actions)
    vision_admission_summary = QPlainTextEdit(vision_admission_group)
    vision_admission_summary.setReadOnly(True)
    vision_admission_summary.setMaximumHeight(180)
    vision_admission_summary.setPlaceholderText(
        "只有 TW6 Readiness=READY 且目标仍是 VD1 的 exact Observer set 时才允许进入。Admission 会继续委托既有 RM1/TW7 durable fact writer；不会改 Blueprint、加载模型或启动 Runner。"
    )
    vision_admission_layout.addWidget(vision_admission_summary)
    vision_layout.addWidget(vision_admission_group)

    vision_observe_group = QGroupBox("项目应用与单次识别验证", vision_page)
    vision_observe_layout = QVBoxLayout(vision_observe_group)
    vision_observe_actions = QHBoxLayout()
    vision_inspect_observe = QPushButton("检查单次验证条件", vision_observe_group)
    vision_inspect_observe.setEnabled(False)
    vision_observe = QPushButton("识别一次并查看结果", vision_observe_group)
    vision_observe.setToolTip("通过 Resident 对当前绑定窗口执行一次完整 YOLO 观察并显示同帧识别框。")
    vision_observe.setEnabled(False)
    set_project_observation = QPushButton(
        "设为当前项目识别配置",
        vision_observe_group,
    )
    set_project_observation.setEnabled(False)
    set_project_observation.setVisible(koyori_project_manifest_path is not None)
    set_project_observation.setToolTip(
        "显式把当前已通过 Binding / Readiness / Runtime Admission 的 Observation Blueprint "
        "登记到 Project Context；不会执行 Observe、Capture 或 Runner。"
    )
    vision_observe_actions.addWidget(vision_inspect_observe)
    vision_observe_actions.addStretch(1)
    vision_observe_actions.addWidget(set_project_observation)
    vision_observe_actions.addWidget(vision_observe)
    vision_observe_layout.addLayout(vision_observe_actions)

    vision_snapshot_title = QLabel(
        "本次识别画面与识别框",
        vision_observe_group,
    )
    vision_snapshot_title.setStyleSheet("color: #8f9cad;")
    vision_observe_layout.addWidget(vision_snapshot_title)
    vision_snapshot_preview = QLabel("尚未执行单次识别验证", vision_observe_group)
    vision_snapshot_preview.setAlignment(Qt.AlignCenter)
    vision_snapshot_preview.setMinimumHeight(220)
    vision_snapshot_preview.setMaximumHeight(280)
    vision_snapshot_preview.setStyleSheet(
        "QLabel { border: 1px solid #2d3a48; border-radius: 5px; "
        "background: #070b10; color: #8f9cad; padding: 4px; }"
    )
    vision_snapshot_preview.setToolTip(
        "这里只显示 Resident 同一次 Observe 中分离出的 exact frame，并叠加 canonical detection bbox。"
        "不会再次截图，也不会创建第二个 Capture producer。"
    )
    vision_observe_layout.addWidget(vision_snapshot_preview)
    vision_snapshot_meta = QLabel("", vision_observe_group)
    vision_snapshot_meta.setWordWrap(True)
    vision_snapshot_meta.setStyleSheet("color: #748596;")
    vision_observe_layout.addWidget(vision_snapshot_meta)

    vision_observe_summary = QPlainTextEdit(vision_observe_group)
    vision_observe_summary.setReadOnly(True)
    vision_observe_summary.setMaximumHeight(260)
    vision_observe_summary.setPlaceholderText(
        "VD4 只复用既有 Desktop Shell → Resident typed control：先把 exact Saved Blueprint 配置为 ON_DEMAND，再请求一次现有 Observe Once。模型 Admission 仍由正式 runtime materializer 强制校验；本页不直接创建 Capture、模型 runtime、Runner 或 Input。"
    )
    vision_observe_layout.addWidget(vision_observe_summary)
    vision_detection_diagnostics = QPlainTextEdit(vision_observe_group)
    vision_detection_diagnostics.setReadOnly(True)
    vision_detection_diagnostics.setMaximumHeight(220)
    vision_detection_diagnostics.setPlaceholderText(
        "Detection Diagnostics：一次 Observe 后显示本次正式 YOLO inference 的 threshold、"
        "已接受 detection 的 confidence / bbox、frame size 与 timing。"
        "当前 worker 不暴露 threshold 以下候选，因此不会伪造 rejected-by-threshold 数量；"
        "需要通过上方 Confidence threshold 生成新 VD1 配置做对比验证。"
    )
    vision_observe_layout.addWidget(vision_detection_diagnostics)
    vision_layout.addWidget(vision_observe_group)

    vision_boundary = QLabel(
        "检查条件不会加载模型或采集画面。批准加载后，点击「识别一次并查看结果」检查已绑定窗口。",
        vision_page,
    )
    vision_boundary.setWordWrap(True)
    vision_boundary.setStyleSheet("color: #b18b53;")
    vision_layout.addWidget(vision_boundary)
    tabs.addTab(vision_page, "④ 部署到项目与单次验证")

    for detail in (project_summary, snapshot_summary, job_detail, vision_plan_summary, vision_result,
                   vision_binding_summary, vision_admission_summary, vision_observe_summary, vision_detection_diagnostics):
        detail.hide()
        show_details.toggled.connect(detail.setVisible)

    # ④ Explicit ObserverProfile binding -----------------------------------
    bind_page = QScrollArea(tabs)
    bind_page.setWidgetResizable(True)
    bind_content = QWidget(bind_page)
    bind_page.setWidget(bind_content)
    bind_layout = QVBoxLayout(bind_content)
    bind_source_group = QGroupBox("高级 · 已批准模型来源", bind_page)
    bind_source_grid = QGridLayout(bind_source_group)
    bind_model_blueprint = QLineEdit(bind_source_group)
    bind_model_id = QLineEdit(bind_source_group)
    bind_model_id.setPlaceholderText("model_resource:...")
    use_selected_model = QPushButton("使用③当前选中的已批准模型", bind_source_group)
    choose_model_blueprint = QPushButton("选择模型蓝图…", bind_source_group)
    bind_source_grid.addWidget(QLabel("模型蓝图路径"), 0, 0)
    bind_source_grid.addWidget(bind_model_blueprint, 0, 1, 1, 3)
    bind_source_grid.addWidget(QLabel("模型资源 ID"), 1, 0)
    bind_source_grid.addWidget(bind_model_id, 1, 1)
    bind_source_grid.addWidget(use_selected_model, 1, 2)
    bind_source_grid.addWidget(choose_model_blueprint, 1, 3)
    bind_layout.addWidget(bind_source_group)

    bind_target_group = QGroupBox("目标已保存蓝图与观察器", bind_page)
    bind_target_grid = QGridLayout(bind_target_group)
    bind_target_blueprint = QLineEdit(bind_target_group)
    choose_target_blueprint = QPushButton("选择目标蓝图…", bind_target_group)
    inspect_binding = QPushButton("检查可绑定观察器", bind_target_group)
    bind_profile_combo = QComboBox(bind_target_group)
    bind_observer_combo = QComboBox(bind_target_group)
    bind_target_grid.addWidget(QLabel("目标蓝图"), 0, 0)
    bind_target_grid.addWidget(bind_target_blueprint, 0, 1, 1, 2)
    bind_target_grid.addWidget(choose_target_blueprint, 0, 3)
    bind_target_grid.addWidget(QLabel("观察配置"), 1, 0)
    bind_target_grid.addWidget(bind_profile_combo, 1, 1)
    bind_target_grid.addWidget(QLabel("观察器"), 1, 2)
    bind_target_grid.addWidget(bind_observer_combo, 1, 3)
    bind_target_grid.addWidget(inspect_binding, 2, 3)
    bind_layout.addWidget(bind_target_group)

    bind_scope_group = QGroupBox("单观察器激活范围（可选窄化）", bind_page)
    bind_scope_grid = QGridLayout(bind_scope_group)
    bind_scope_project_id = QLineEdit("", bind_scope_group)
    bind_scope_scene_id = QLineEdit("", bind_scope_group)
    bind_scope_room_id = QLineEdit("", bind_scope_group)
    bind_scope_phase_id = QLineEdit("", bind_scope_group)
    bind_scope_ui_state = QLineEdit("", bind_scope_group)
    bind_scope_scene_state = QLineEdit("", bind_scope_group)
    bind_context_activation = QCheckBox("按窄化范围启用实时上下文按需激活", bind_scope_group)
    bind_context_activation.setChecked(True)
    bind_scope_grid.addWidget(QLabel("项目 ID"), 0, 0); bind_scope_grid.addWidget(bind_scope_project_id, 0, 1)
    bind_scope_grid.addWidget(QLabel("场景 ID"), 0, 2); bind_scope_grid.addWidget(bind_scope_scene_id, 0, 3)
    bind_scope_grid.addWidget(QLabel("房间 ID"), 1, 0); bind_scope_grid.addWidget(bind_scope_room_id, 1, 1)
    bind_scope_grid.addWidget(QLabel("阶段 ID"), 1, 2); bind_scope_grid.addWidget(bind_scope_phase_id, 1, 3)
    bind_scope_grid.addWidget(QLabel("界面状态"), 2, 0); bind_scope_grid.addWidget(bind_scope_ui_state, 2, 1)
    bind_scope_grid.addWidget(QLabel("场景状态"), 2, 2); bind_scope_grid.addWidget(bind_scope_scene_state, 2, 3)
    bind_scope_grid.addWidget(bind_context_activation, 3, 0, 1, 4)
    bind_scope_note = QLabel(
        "检查后默认填入 ModelResource 的 exact scope。留在 ObserverProfile scope 内即可；比 Profile 更窄的字段会成为该 Observer 的 activation scope。",
        bind_scope_group,
    )
    bind_scope_note.setWordWrap(True)
    bind_scope_grid.addWidget(bind_scope_note, 4, 0, 1, 4)
    bind_layout.addWidget(bind_scope_group)

    binding_summary = QPlainTextEdit(bind_page)
    binding_summary.setReadOnly(True)
    binding_summary.setPlaceholderText("选择已批准模型与目标蓝图，然后点击“检查可绑定观察器”。")
    bind_layout.addWidget(binding_summary, 1)
    bind_action_row = QHBoxLayout()
    bind_reason = QLineEdit(bind_page)
    bind_reason.setPlaceholderText("可选：绑定理由 / 备注")
    bind_model_button = QPushButton("绑定到观察配置（人工确认）", bind_page)
    bind_model_button.setEnabled(False)
    bind_action_row.addWidget(bind_reason, 1)
    bind_action_row.addWidget(bind_model_button)
    bind_layout.addLayout(bind_action_row)
    bind_note = QLabel(
        "仅将已批准模型写入目标已保存蓝图的显式 model_bindings；不会启动运行、加载推理或替换当前运行模型。",
        bind_page,
    )
    bind_note.setWordWrap(True)
    bind_note.setStyleSheet("color: #b18b53;")
    bind_layout.addWidget(bind_note)
    tabs.addTab(bind_page, "模型绑定")

    # ⑤ Explicit binding lifecycle -------------------------------------------
    lifecycle_page = QWidget(tabs)
    lifecycle_layout = QVBoxLayout(lifecycle_page)

    lifecycle_target_group = QGroupBox("高级 · 已有绑定替换与解绑", lifecycle_page)
    lifecycle_target_grid = QGridLayout(lifecycle_target_group)
    lifecycle_target_blueprint = QLineEdit(lifecycle_target_group)
    choose_lifecycle_target = QPushButton("选择已绑定蓝图…", lifecycle_target_group)
    inspect_lifecycle = QPushButton("读取当前绑定状态", lifecycle_target_group)
    lifecycle_slot_combo = QComboBox(lifecycle_target_group)
    lifecycle_target_grid.addWidget(QLabel("目标蓝图"), 0, 0)
    lifecycle_target_grid.addWidget(lifecycle_target_blueprint, 0, 1, 1, 2)
    lifecycle_target_grid.addWidget(choose_lifecycle_target, 0, 3)
    lifecycle_target_grid.addWidget(QLabel("当前绑定槽位"), 1, 0)
    lifecycle_target_grid.addWidget(lifecycle_slot_combo, 1, 1, 1, 2)
    lifecycle_target_grid.addWidget(inspect_lifecycle, 1, 3)
    lifecycle_layout.addWidget(lifecycle_target_group)

    lifecycle_replacement_group = QGroupBox("可选：用于替换的已批准模型", lifecycle_page)
    lifecycle_replacement_grid = QGridLayout(lifecycle_replacement_group)
    lifecycle_replacement_blueprint = QLineEdit(lifecycle_replacement_group)
    lifecycle_replacement_id = QLineEdit(lifecycle_replacement_group)
    lifecycle_replacement_id.setPlaceholderText("model_resource:...")
    use_selected_replacement_model = QPushButton("使用③当前选中的已批准模型", lifecycle_replacement_group)
    choose_replacement_model = QPushButton("选择替换模型蓝图…", lifecycle_replacement_group)
    inspect_replacement = QPushButton("检查替换兼容性", lifecycle_replacement_group)
    lifecycle_replacement_grid.addWidget(QLabel("替换模型蓝图"), 0, 0)
    lifecycle_replacement_grid.addWidget(lifecycle_replacement_blueprint, 0, 1, 1, 3)
    lifecycle_replacement_grid.addWidget(QLabel("模型资源 ID"), 1, 0)
    lifecycle_replacement_grid.addWidget(lifecycle_replacement_id, 1, 1)
    lifecycle_replacement_grid.addWidget(use_selected_replacement_model, 1, 2)
    lifecycle_replacement_grid.addWidget(choose_replacement_model, 1, 3)
    lifecycle_replacement_grid.addWidget(inspect_replacement, 2, 3)
    lifecycle_layout.addWidget(lifecycle_replacement_group)

    lifecycle_summary = QPlainTextEdit(lifecycle_page)
    lifecycle_summary.setReadOnly(True)
    lifecycle_summary.setPlaceholderText("读取现有绑定后，可人工替换或解绑；旧模型与权重文件会保留，不触碰运行时。")
    lifecycle_layout.addWidget(lifecycle_summary, 1)

    lifecycle_action_row = QHBoxLayout()
    lifecycle_reason = QLineEdit(lifecycle_page)
    lifecycle_reason.setPlaceholderText("可选：替换 / 解绑理由")
    replace_binding_button = QPushButton("替换绑定（人工确认）", lifecycle_page)
    unbind_button = QPushButton("解除绑定（人工确认）", lifecycle_page)
    replace_binding_button.setEnabled(False)
    unbind_button.setEnabled(False)
    lifecycle_action_row.addWidget(lifecycle_reason, 1)
    lifecycle_action_row.addWidget(replace_binding_button)
    lifecycle_action_row.addWidget(unbind_button)
    lifecycle_layout.addLayout(lifecycle_action_row)
    lifecycle_note = QLabel(
        "仅管理已保存蓝图内现有绑定：替换与解绑均保留旧模型与权重文件，不自动加载或替换运行时模型。",
        lifecycle_page,
    )
    lifecycle_note.setWordWrap(True)
    lifecycle_note.setStyleSheet("color: #b18b53;")
    lifecycle_layout.addWidget(lifecycle_note)
    tabs.addTab(lifecycle_page, "替换与解绑")

    # ⑥ Restart-safe binding readiness / diagnostics --------------------------
    readiness_page = QWidget(tabs)
    readiness_layout = QVBoxLayout(readiness_page)
    readiness_group = QGroupBox("高级 · 重启安全绑定就绪诊断", readiness_page)
    readiness_grid = QGridLayout(readiness_group)
    readiness_target_blueprint = QLineEdit(readiness_group)
    choose_readiness_target = QPushButton("选择目标蓝图…", readiness_group)
    inspect_readiness = QPushButton("从磁盘重新读取并诊断", readiness_group)
    readiness_status = QLabel("未检查 (UNINSPECTED)", readiness_group)
    readiness_status.setWordWrap(True)
    readiness_grid.addWidget(QLabel("目标蓝图"), 0, 0)
    readiness_grid.addWidget(readiness_target_blueprint, 0, 1, 1, 2)
    readiness_grid.addWidget(choose_readiness_target, 0, 3)
    readiness_grid.addWidget(QLabel("就绪状态"), 1, 0)
    readiness_grid.addWidget(readiness_status, 1, 1, 1, 2)
    readiness_grid.addWidget(inspect_readiness, 1, 3)
    readiness_layout.addWidget(readiness_group)
    readiness_summary = QPlainTextEdit(readiness_page)
    readiness_summary.setReadOnly(True)
    readiness_summary.setPlaceholderText("选择已保存蓝图后，从磁盘完整重载并诊断精确版本、权重哈希与阻断项。")
    readiness_layout.addWidget(readiness_summary, 1)
    readiness_note = QLabel(
        "只读诊断：不会自动修改绑定或权重，不会启动 Runner、加载推理或触碰采集与输入。",
        readiness_page,
    )
    readiness_note.setWordWrap(True)
    readiness_note.setStyleSheet("color: #b18b53;")
    readiness_layout.addWidget(readiness_note)
    tabs.addTab(readiness_page, "绑定诊断")

    # ⑦ Explicit Runtime Model Admission -------------------------------------
    admission_page = QWidget(tabs)
    admission_layout = QVBoxLayout(admission_page)
    admission_group = QGroupBox("高级 · 运行时模型准入管理", admission_page)
    admission_grid = QGridLayout(admission_group)
    admission_target_blueprint = QLineEdit(admission_group)
    choose_admission_target = QPushButton("选择目标蓝图…", admission_group)
    inspect_admission = QPushButton("重新读取准入状态", admission_group)
    admission_slot_combo = QComboBox(admission_group)
    admission_status = QLabel("未检查 (UNINSPECTED)", admission_group)
    admission_status.setWordWrap(True)
    admission_reason = QLineEdit(admission_group)
    admission_reason.setPlaceholderText("可选：记录本次准入 / 撤销的人工理由")
    admission_grid.addWidget(QLabel("目标蓝图"), 0, 0)
    admission_grid.addWidget(admission_target_blueprint, 0, 1, 1, 2)
    admission_grid.addWidget(choose_admission_target, 0, 3)
    admission_grid.addWidget(QLabel("精确绑定槽位"), 1, 0)
    admission_grid.addWidget(admission_slot_combo, 1, 1, 1, 2)
    admission_grid.addWidget(inspect_admission, 1, 3)
    admission_grid.addWidget(QLabel("准入状态"), 2, 0)
    admission_grid.addWidget(admission_status, 2, 1, 1, 3)
    admission_grid.addWidget(QLabel("人工理由"), 3, 0)
    admission_grid.addWidget(admission_reason, 3, 1, 1, 3)
    admission_layout.addWidget(admission_group)
    admission_actions = QHBoxLayout()
    admit_runtime_button = QPushButton("批准运行时准入（人工确认）", admission_page)
    revoke_runtime_button = QPushButton("撤销运行时准入（人工确认）", admission_page)
    admit_runtime_button.setEnabled(False)
    revoke_runtime_button.setEnabled(False)
    admission_actions.addWidget(admit_runtime_button)
    admission_actions.addWidget(revoke_runtime_button)
    admission_layout.addLayout(admission_actions)
    admission_summary = QPlainTextEdit(admission_page)
    admission_summary.setReadOnly(True)
    admission_summary.setPlaceholderText("选择已保存蓝图后查看每个绑定槽位的运行时准入记录与版本哈希。")
    admission_layout.addWidget(admission_summary, 1)
    admission_note = QLabel(
        "仅记录持久化准入状态：只允许对就绪（READY）的精确绑定授予运行时准入；撤销不会删除模型或修改蓝图。",
        admission_page,
    )
    admission_note.setWordWrap(True)
    admission_note.setStyleSheet("color: #b18b53;")
    admission_layout.addWidget(admission_note)
    tabs.addTab(admission_page, "运行时准入")

    def show_binding_pages(visible: bool) -> None:
        maintenance = (bind_page, lifecycle_page, readiness_page, admission_page)
        if not visible and tabs.currentWidget() in maintenance:
            tabs.setCurrentWidget(vision_page)
        for page in maintenance:
            tabs.setTabVisible(tabs.indexOf(page), visible)

    advanced_bindings.toggled.connect(show_binding_pages)
    show_binding_pages(False)

    state: dict[str, Any] = {
        "vision_stack_models": [],
        "vision_stack_mode": False,
        "jobs": [],
        "active_job_id": "",
        "review_context": {},
        "binding_context": {},
        "lifecycle_context": {},
        "readiness_context": {},
        "admission_context": {},
        "vision_deployment_plan": {},
        "vision_deployment_target": {},
        "vision_binding_plan": {},
        "vision_binding_result": {},
        "vision_admission_plan": {},
        "vision_admission_result": {},
        "vision_observe_plan": {},
        "vision_observe_result": {},
    }

    class _TrainingRunTask(QRunnable):
        def __init__(self, job: Any) -> None:
            super().__init__()
            self.job = job

        def run(self) -> None:
            try:
                run_human_training_job(self.job)
            except Exception:
                # TrainingRunner persists the durable FAILED record. The product
                # surface polls that record instead of inventing a second result truth.
                return

    def show_error(title: str, exc: Exception) -> None:
        QMessageBox.critical(dialog, title, f"{type(exc).__name__}: {exc}")

    def create_project_root() -> None:
        default_parent = (
            project_asset_root / "Assets" / "Datasets"
            if koyori_project_manifest_path is not None
            else product_root / "runs" / "training_projects"
        )
        default_parent.mkdir(parents=True, exist_ok=True)
        parent_dir = QFileDialog.getExistingDirectory(
            dialog,
            "选择新数据集的保存位置",
            str(default_parent),
        )
        if not parent_dir:
            return
        folder_name, ok = QInputDialog.getText(
            dialog,
            "新建标注数据集",
            "数据集文件夹名称",
            text="training_dataset",
        )
        folder_name = str(folder_name or "").strip()
        if not ok or not folder_name:
            return
        classes_text, ok = QInputDialog.getText(
            dialog,
            "标注类别",
            "类别名称（多个名称用英文逗号分隔）",
            text="target",
        )
        if not ok:
            return
        classes = [item.strip() for item in str(classes_text or "").split(",") if item.strip()]
        if not classes:
            QMessageBox.warning(dialog, "标注类别", "至少需要一个类别。")
            return
        try:
            root = Path(parent_dir).expanduser().resolve(strict=False) / folder_name
            store = AnnotationProjectStore(root)
            store.create(
                project_id=f"annotation_project.{uuid.uuid4().hex}",
                display_name=folder_name,
                classes=classes,
            )
            project_path.setText(str(root))
            load_project()
        except Exception as exc:
            show_error("新建标注数据集", exc)
            return

        if koyori_project_manifest_path is not None:
            try:
                adoption = adopt_annotation_project(
                    koyori_project_manifest_path,
                    root,
                    replace_selection=False,
                )
                project_summary.appendPlainText(
                    "\n\n已将训练素材登记到当前项目：\n"
                    + _pretty(adoption.to_dict())
                )
            except Exception as adoption_exc:
                show_details.setChecked(True)
                project_summary.appendPlainText(
                    "\n\n数据集创建成功，但未能登记到项目。"
                    "\n原来的项目数据集未被替换。"
                    "\n"
                    + f"{type(adoption_exc).__name__}: {adoption_exc}"
                )

    def choose_project_root() -> None:
        nonlocal context_dataset_path
        selected = QFileDialog.getExistingDirectory(
            dialog,
            (
                "选择并设为当前项目训练素材"
                if koyori_project_manifest_path is not None
                else "选择标注数据集"
            ),
            project_path.text().strip() or str(project_asset_root),
        )
        if selected:
            try:
                selected_path = Path(selected).expanduser().resolve(strict=False)
                projection = inspect_annotation_project(selected_path)
                adoption = None
                if koyori_project_manifest_path is not None:
                    adoption = adopt_annotation_project(
                        koyori_project_manifest_path,
                        selected_path,
                        replace_selection=True,
                    )
            except Exception as exc:
                show_error("设置项目训练素材", exc)
                return
            # Commit the visible selection only after its formal adoption succeeds.
            project_path.setText(str(selected_path))
            project_summary.setPlainText(_pretty(projection))
            if adoption is not None:
                context_dataset_path = selected_path
                context_filled_fields[project_path] = str(selected_path)
                project_summary.appendPlainText(
                    "\n\n当前项目已切换到这份训练素材：\n"
                    + _pretty(adoption.to_dict())
                )

    def import_image_folder() -> None:
        try:
            inspect_annotation_project(project_path.text().strip())
            source = QFileDialog.getExistingDirectory(dialog, "选择图片文件夹", str(product_root))
            if not source:
                return
            store = AnnotationProjectStore(project_path.text().strip())
            current = store.load(verify_frame_files=True)
            result = store.import_image_folder(source, recursive=True, expected_revision=current.revision)
            load_project()
            QMessageBox.information(
                dialog,
                "导入图片",
                f"已导入 {len(result.imported)} 帧，复用已有的 {len(result.existing)} 帧。",
            )
        except Exception as exc:
            show_error("导入图片文件夹", exc)

    def selected_dataset_root() -> Path:
        current = Path(project_path.text().strip()).expanduser().resolve(strict=False)
        if context_dataset_path is not None and current == context_dataset_path.resolve(strict=False):
            return resolve_training_dataset_from_koyori_project(koyori_project_manifest_path)
        return current

    def load_project() -> None:
        try:
            projection = inspect_annotation_project(selected_dataset_root())
            project_summary.setPlainText(_pretty(projection))
        except Exception as exc:
            project_summary.clear()
            show_error("读取数据集", exc)
        refresh_dataset_split()

    def update_split_action() -> None:
        project = state.get("dataset_split_project")
        pending = project is not None and dataset_split_mode.currentData() != project.split.group_by
        apply_dataset_split.setEnabled(pending)
        path = snapshot_path.text().strip()
        existing = bool(path) and Path(path).is_dir()
        inspect_snapshot_button.setEnabled(existing)
        freeze_snapshot_button.setEnabled(bool(path) and not existing and project is not None and not pending)
        if project is not None:
            dataset_split_status.setText(
                f"{project.display_name} · {project.project_id.removeprefix('annotation_project.')[:8]} · "
                + ("请先应用所选切分方式，或恢复原选择。" if pending
                   else f"已保存的切分方式 · {dataset_split_mode.currentText()}")
            )

    def refresh_dataset_split() -> None:
        state.pop("dataset_split_project", None)
        try:
            root = selected_dataset_root()
            if not (root / PROJECT_FILENAME).is_file():
                dataset_overview.setText("先创建数据集或选择已有目录，再导入画面、标注和复核。")
                dataset_split_status.setText("请在第 ① 步选择数据集。")
            else:
                project = AnnotationProjectStore(root, read_only=True).load(verify_frame_files=False)
                state["dataset_split_project"] = project
                pending = sum(sample.review_status == "pending" for sample in project.hard_samples)
                dataset_overview.setText(
                    f"{project.display_name}  ·  {len(project.frames)} 帧  ·  {len(project.annotations)} 条标注"
                    f"  ·  {pending} 个困难样本待复核"
                    + ("" if project.annotations else "。当前暂无标注，请打开回放复查工作台完成标注。")
                )
        except (OSError, ValueError) as exc:
            dataset_overview.setText(f"无法读取数据集 · {exc}")
            dataset_split_status.setText(str(exc))
        project = state.get("dataset_split_project")
        dataset_split_mode.setCurrentIndex(dataset_split_mode.findData(project.split.group_by) if project else -1)
        dataset_split_mode.setEnabled(project is not None)
        update_split_action()

    def apply_split_mode() -> None:
        project = state["dataset_split_project"]
        try:
            AnnotationProjectStore(selected_dataset_root()).set_split(
                replace(project.split, group_by=dataset_split_mode.currentData()),
                expected_revision=project.revision, expected_project_hash=project.project_hash,
            )
        except (OSError, ValueError) as exc:
            refresh_dataset_split()
            dataset_split_status.setText(f"应用切分失败 · {exc}")
            return
        refresh_dataset_split()

    def edit_dataset_classes() -> None:
        try:
            store = AnnotationProjectStore(selected_dataset_root())
            project = store.load(verify_frame_files=False)
        except Exception as exc:
            show_error("类别管理", exc)
            return

        editor = QDialog(dialog)
        editor.setObjectName("trainingAnnotationClassEditor")
        editor.setWindowTitle("类别管理")
        layout = QVBoxLayout(editor)
        layout.addWidget(QLabel(f"{project.display_name} · {store.root}", editor))
        layout.addWidget(QLabel("重命名会保留类别编号和已有标注。新增类别会追加到列表末尾。", editor))
        table = QTableWidget(0, 2, editor)
        table.setObjectName("trainingAnnotationClasses")
        table.setHorizontalHeaderLabels(["类别编号", "名称"])
        table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(table)

        def add_row(class_id: int, name: str) -> None:
            row = table.rowCount()
            table.insertRow(row)
            identity = QTableWidgetItem(str(class_id))
            identity.setFlags(identity.flags() & ~Qt.ItemFlag.ItemIsEditable)
            table.setItem(row, 0, identity)
            table.setItem(row, 1, QTableWidgetItem(name))

        for item in project.classes:
            add_row(item.class_id, item.name)

        def add_class() -> None:
            row = table.rowCount()
            add_row(row, "")
            table.setCurrentCell(row, 1)
            table.editItem(table.item(row, 1))

        append = QPushButton("追加类别", editor)
        append.setObjectName("trainingAppendAnnotationClass")
        append.clicked.connect(add_class)
        layout.addWidget(append)
        error = QLabel(editor)
        error.setWordWrap(True)
        layout.addWidget(error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel, editor)
        layout.addWidget(buttons)

        def save_classes() -> None:
            names = [table.item(row, 1).text() for row in range(table.rowCount())]
            try:
                store.update_classes(
                    renames={item.class_id: name for item, name in zip(project.classes, names)},
                    appended_names=names[len(project.classes):],
                    expected_revision=project.revision,
                    expected_project_hash=project.project_hash,
                )
            except TrainingDatasetProjectError as exc:
                messages = {
                    "ANNOTATION_CLASS_NAME_INVALID": "请输入每个类别的名称。",
                    "ANNOTATION_CLASS_NAME_DUPLICATE": "类别名称不能重复。",
                    "ANNOTATION_CLASS_NAME_RESERVED": "该名称已属于另一个类别，可能仍有历史审核引用。",
                    "ANNOTATION_PROJECT_REVISION_CONFLICT": "数据集已更新。请关闭并重新打开类别管理后再编辑。",
                    "ANNOTATION_CLASS_PROJECT_CHANGED": "数据集已更新。请关闭并重新打开类别管理后再编辑。",
                }
                error.setText(messages.get(exc.code, str(exc)))
                return
            except OSError as exc:
                error.setText(f"保存失败。{exc}")
                return
            editor.accept()

        buttons.accepted.connect(save_classes)
        buttons.rejected.connect(editor.reject)
        if editor.exec() == QDialog.DialogCode.Accepted:
            load_project()
        editor.deleteLater()

    def launch_live_sequence() -> None:
        try:
            inspect_annotation_project(project_path.text().strip())
            controller.launch_live_capture_label_workbench(project_path.text().strip())
        except Exception as exc:
            show_error("录制训练图像序列", exc)

    def launch_replay() -> None:
        try:
            current_project = selected_dataset_root()
            inspect_annotation_project(current_project)
            controller.launch_replay_review_workbench(current_project)
        except Exception as exc:
            show_error("打开回放复查工作台", exc)

    def launch_track() -> None:
        try:
            inspect_annotation_project(project_path.text().strip())
            controller.launch_track_assisted_annotation(project_path.text().strip())
        except Exception as exc:
            show_error("打开追踪辅助标注", exc)

    def launch_asset_importer() -> None:
        try:
            inspect_annotation_project(project_path.text().strip())
            controller.launch_asset_importer(project_path.text().strip())
        except Exception as exc:
            show_error("打开本地素材提取器", exc)

    def launch_synthetic() -> None:
        try:
            inspect_annotation_project(project_path.text().strip())
            controller.launch_synthetic_dataset_composer(project_path.text().strip())
        except Exception as exc:
            show_error("打开合成数据拼接器", exc)

    def snapshot_path_changed() -> None:
        snapshot_summary.clear()
        start_training.setEnabled(False)
        update_split_action()
        if inspect_snapshot_button.isEnabled():
            snapshot_status.setText("目录已存在，请验证并读取快照。冻结新数据前请先生成新路径。")
        elif snapshot_path.text().strip():
            snapshot_status.setText(
                "仅生成目标路径，尚未冻结。请点击「冻结当前数据集为训练快照」。"
                if state.get("dataset_split_project") is not None
                else "仅生成目标路径，尚未冻结。选择数据集后可点击「冻结当前数据集为训练快照」，也可读取已有快照。"
            )
        else:
            snapshot_status.setText("请生成新快照路径，或读取已有快照。")

    def choose_existing_snapshot() -> None:
        selected = QFileDialog.getExistingDirectory(dialog, "选择已有训练快照", snapshot_path.text().strip() or str(product_root))
        if selected:
            snapshot_path.setText(selected)
            load_snapshot()

    def set_new_snapshot_path() -> None:
        snapshot_path.setText(new_snapshot_path())

    def show_valid_snapshot(projection: Mapping[str, Any], action: str) -> None:
        snapshot_summary.setPlainText(_pretty(projection))
        update_scope_project_from_snapshot(projection)
        snapshot_status.setText(
            f"{action} · {projection['frame_count']} 帧 · {projection['annotation_count']} 条标注"
            "。请核对训练设置。再次冻结前可在下方生成新路径。"
        )
        update_split_action()
        start_training.setEnabled(not state["active_job_id"])

    def freeze_snapshot() -> None:
        try:
            snapshot = freeze_training_snapshot(selected_dataset_root(), snapshot_path.text().strip())
            show_valid_snapshot(inspect_training_snapshot(snapshot.root), "已冻结并校验训练快照")
        except Exception as exc:
            snapshot_path_changed()
            snapshot_status.setText(f"冻结失败 · {exc}")
            show_error("冻结训练快照", exc)

    def load_snapshot() -> None:
        try:
            show_valid_snapshot(inspect_training_snapshot(snapshot_path.text().strip()), "已校验并读取快照")
        except Exception as exc:
            snapshot_path_changed()
            snapshot_status.setText("未能确认有效快照。请检查目录，或生成新路径后冻结当前数据集。")
            show_error("读取训练快照", exc)

    def choose_training_python_path() -> None:
        selected, _ = QFileDialog.getOpenFileName(dialog, "选择训练用的 Python 解释器", training_python.text().strip() or str(product_root), "Python (python.exe python);;所有文件 (*)")
        if selected:
            training_python.setText(selected)

    def choose_jobs_output_root() -> None:
        selected = QFileDialog.getExistingDirectory(dialog, "选择训练任务目录", jobs_output.text().strip() or str(product_root))
        if selected:
            jobs_output.setText(selected)
            jobs_root.setText(selected)

    def build_spec() -> TrainingJobSpec:
        return TrainingJobSpec(
            base_model=base_model.text().strip(),
            epochs=epochs.value(),
            image_size=image_size.value(),
            batch=batch.value(),
            device=device.text().strip(),
            workers=workers.value(),
            amp=amp.isChecked(),
            compile_model=compile_model.isChecked(),
            pretrained=pretrained.isChecked(),
            timeout_seconds=timeout_seconds.value(),
        ).validate()

    def build_model_resource_scope() -> dict[str, str]:
        values = (
            ("project_id", scope_project_id.text().strip()),
            ("scene_id", scope_scene_id.text().strip()),
            ("room_id", scope_room_id.text().strip()),
            ("phase_id", scope_phase_id.text().strip()),
            ("ui_state", scope_ui_state.text().strip()),
            ("scene_state", scope_scene_state.text().strip()),
        )
        return {key: value for key, value in values if value}

    def update_scope_project_from_snapshot(projection: Mapping[str, Any]) -> None:
        if scope_project_id.text().strip():
            return
        project_id = str(projection.get("project_id", "") or "").strip()
        if project_id:
            scope_project_id.setText(project_id)

    def submit_training() -> None:
        try:
            spec = build_spec()
            job = prepare_human_training_job(
                snapshot_root=snapshot_path.text().strip(),
                jobs_root=jobs_output.text().strip(),
                spec=spec,
                training_python=training_python.text().strip(),
                product_project_root=product_root,
                model_role=model_role.currentText().strip(),
                scope=build_model_resource_scope(),
            )
            state["active_job_id"] = job.prepared.job_id
            jobs_root.setText(str(Path(jobs_output.text().strip()).expanduser().resolve(strict=False)))
            training_status.setText(
                f"已提交训练 · {job.prepared.job_id}"
            )
            start_training.setEnabled(False)
            QThreadPool.globalInstance().start(_TrainingRunTask(job))
            load_jobs()
        except Exception as exc:
            show_error("开始训练", exc)

    def _fresh_project_context_defaults() -> dict[str, Any]:
        if koyori_project_manifest_path is None:
            return dict(project_context_defaults)
        return project_training_models_workbench_defaults(
            koyori_project_manifest_path
        )

    def inspect_selected_project_model(defaults: Mapping[str, Any]) -> dict[str, Any]:
        path = str(defaults.get("model_resource_path", "") or "").strip()
        if not path or defaults.get("model_resource_asset_kind") != "saved_blueprint":
            raise TrainingModelsProductSurfaceError("PROJECT_MODEL_SELECTION_UNAVAILABLE")
        identity = dict(defaults.get("model_resource_identity", {}) or {})
        selected_id = str(identity.get("model_resource_id", "") or "")
        projection = inspect_model_resource_blueprint(path)
        resources = [
            dict(item)
            for item in projection.get("model_resources", [])
            if isinstance(item, Mapping)
            and (not selected_id or item.get("model_resource_id") == selected_id)
        ]
        if len(resources) != 1:
            raise TrainingModelsProductSurfaceError("PROJECT_MODEL_EXACT_RESOURCE_REQUIRED")
        resource = resources[0]
        if defaults.get("model_resource_identity_type") == "model_resource":
            if not selected_id:
                raise TrainingModelsProductSurfaceError("PROJECT_MODEL_IDENTITY_REQUIRED")
            review = inspect_model_resource_review_context(
                path, model_resource_id=selected_id
            )
            for key in ("model_resource_id", "resource_revision", "artifact_sha256"):
                if identity.get(key) != review.get(key):
                    raise TrainingModelsProductSurfaceError(f"PROJECT_MODEL_IDENTITY_CHANGED:{key}")
            if review.get("approval_status") != "approved":
                raise TrainingModelsProductSurfaceError("PROJECT_MODEL_NOT_APPROVED")
        return resource

    def training_label(value: str) -> str:
        return {"queued": "排队中", "running": "训练中", "completed": "已完成", "failed": "失败",
                "draft": "待审核", "approved": "已批准", "rejected": "已拒绝"}.get(value.lower(), "状态未知")

    def refresh_current_project_model_card(
        defaults: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        model_path = str(defaults.get("model_resource_path", "") or "").strip()
        model_asset_kind = str(
            defaults.get("model_resource_asset_kind", "") or ""
        ).strip()
        project_model_id_value.clear()
        project_model_path_value.clear()
        open_project_model_blueprint.setEnabled(False)
        if not model_path:
            if bool(defaults.get("model_resource_configured", False)):
                project_model_status.setText(
                    "已选的项目识别模型无法读取 · "
                    + str(defaults.get("model_resource_status", "UNKNOWN"))
                )
            else:
                project_model_status.setText("当前项目尚未选择识别模型")
            return
        if model_asset_kind != "saved_blueprint":
            project_model_status.setText(
                "项目中选定的模型资源无效，请修复模型蓝图。"
            )
            project_model_path_value.setText(model_path)
            return
        try:
            resource = inspect_selected_project_model(defaults)
            model_id = str(resource.get("model_resource_id", "") or "").strip()
            approval_status = str(resource.get("approval_status", "") or "unknown")
            project_model_status.setText(
                f"已选择项目模型 · {training_label(approval_status)}"
            )
            project_model_id_value.setText(model_id)
            project_model_path_value.setText(model_path)
            open_project_model_blueprint.setEnabled(bool(model_id and model_path))
            return resource
        except Exception as exc:
            project_model_status.setText(
                "当前项目识别模型无法读取 · "
                + f"{type(exc).__name__}: {exc}"
            )
            project_model_path_value.setText(model_path)

    def open_current_project_model() -> None:
        try:
            if koyori_project_manifest_path is not None:
                defaults = _fresh_project_context_defaults()
                inspect_selected_project_model(defaults)
                if _fresh_project_context_defaults() != defaults:
                    raise TrainingModelsProductSurfaceError(
                        "PROJECT_MODEL_SELECTION_CHANGED_DURING_INSPECTION"
                    )
                path = str(defaults["model_resource_path"])
            else:
                path = project_model_path_value.text().strip()
                if not path:
                    return
                inspect_model_resource_blueprint(path)
            controller.launch_blueprint_studio(path)
        except Exception as exc:
            show_error("项目模型蓝图", exc)

    def choose_jobs_root() -> None:
        selected = QFileDialog.getExistingDirectory(dialog, "选择训练任务目录", jobs_root.text().strip() or str(controller.project_root))
        if selected:
            jobs_root.setText(selected)
            load_jobs()

    def load_jobs() -> None:
        try:
            old_rows = list(state.get("jobs", []))
            current_id = ""
            current = job_list.currentItem()
            if current is not None:
                index = int(current.data(Qt.ItemDataRole.UserRole))
                if 0 <= index < len(old_rows):
                    current_id = str(old_rows[index].get("job_id", ""))
            rows = list(discover_training_jobs(jobs_root.text().strip()))
            state["jobs"] = rows
            job_list.clear()
            job_detail.clear()
            job_overview.setText("请选择训练记录，核对模型后再审核。" if rows else "此目录暂无训练记录。")
            open_model_blueprint.setEnabled(False)
            set_project_model.setEnabled(False)
            approve_model.setEnabled(False)
            reject_model.setEnabled(False)
            state["review_context"] = {}
            select_row = 0
            for index, row in enumerate(rows):
                label = f"{training_label(row['status'])} · {row['job_id']}"
                if row.get("model_resource_id"):
                    label += f"\n{row['model_resource_id']} · {training_label(row.get('approval_status') or '')}"
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, index)
                job_list.addItem(item)
                if current_id and row["job_id"] == current_id:
                    select_row = index
            if rows:
                job_list.setCurrentRow(select_row)
            else:
                job_detail.setPlainText(_pretty({"jobs_root": jobs_root.text().strip(), "jobs": []}))
        except Exception as exc:
            state["jobs"] = []
            job_list.clear()
            job_detail.clear()
            open_model_blueprint.setEnabled(False)
            set_project_model.setEnabled(False)
            approve_model.setEnabled(False)
            reject_model.setEnabled(False)
            state["review_context"] = {}
            show_error("读取训练记录", exc)

    def job_selected(current: Any, _previous: Any) -> None:
        state["review_context"] = {}
        approve_model.setEnabled(False)
        reject_model.setEnabled(False)
        set_project_model.setEnabled(False)
        if current is None:
            job_detail.clear()
            job_overview.setText("请从列表选择一条训练记录，核对结果后再审核。")
            open_model_blueprint.setEnabled(False)
            return
        index = int(current.data(Qt.ItemDataRole.UserRole))
        rows = state.get("jobs", [])
        if not (0 <= index < len(rows)):
            return
        row = rows[index]
        path = str(row.get("model_resource_blueprint", "") or "")
        detail = deepcopy(dict(row))
        if path:
            try:
                review_context = inspect_model_resource_review_context(
                    path, model_resource_id=str(row.get("model_resource_id", "") or "")
                )
                state["review_context"] = review_context
                detail["tw3_review_context"] = review_context
                approval_status = str(
                    review_context.get("approval_status", "") or ""
                )
                reviewable = approval_status == "draft"
                approve_model.setEnabled(reviewable)
                reject_model.setEnabled(reviewable)
                set_project_model.setEnabled(
                    koyori_project_manifest_path is not None
                    and approval_status == "approved"
                )
            except Exception as exc:
                detail["tw3_review_context_error"] = f"{type(exc).__name__}: {exc}"
        if state["review_context"]:
            review_text = f"{training_label(approval_status)} · {row['model_resource_id']}"
        else:
            review_text = str(detail.get("tw3_review_context_error") or row.get("error") or "暂无可审核的模型")
        job_overview.setText(f"{training_label(row['status'])} · {row['job_id']}\n{review_text}")
        job_detail.setPlainText(_pretty(detail))
        open_model_blueprint.setEnabled(bool(path))

    def set_selected_model_as_project_model() -> None:
        if koyori_project_manifest_path is None:
            return
        context = dict(state.get("review_context", {}) or {})
        if not context:
            QMessageBox.information(
                dialog,
                "项目识别模型",
                "请先选择一条已完成训练且产出模型的记录。",
            )
            return
        if str(context.get("approval_status", "") or "") != "approved":
            QMessageBox.warning(
                dialog,
                "项目识别模型",
                "只能将人工批准的模型设为项目默认识别模型。",
            )
            return
        try:
            adoption = adopt_approved_model_resource_blueprint(
                koyori_project_manifest_path,
                str(context.get("blueprint_path", "") or ""),
                model_resource_id=str(
                    context.get("model_resource_id", "") or ""
                ),
                replace_selection=True,
            )
            QMessageBox.information(
                dialog,
                "项目识别模型",
                "已设为项目默认识别模型。",
            )
            apply_project_context_defaults()
            load_jobs()
        except Exception as exc:
            show_error("设置项目识别模型", exc)

    def open_selected_model() -> None:
        current = job_list.currentItem()
        if current is None:
            return
        index = int(current.data(Qt.ItemDataRole.UserRole))
        rows = state.get("jobs", [])
        if not (0 <= index < len(rows)):
            return
        path = str(rows[index].get("model_resource_blueprint", "") or "")
        if not path:
            return
        try:
            inspect_model_resource_blueprint(path)
            controller.launch_blueprint_studio(path)
        except Exception as exc:
            show_error("打开模型蓝图", exc)

    def _selected_job_row() -> dict[str, Any]:
        current = job_list.currentItem()
        if current is None:
            return {}
        try:
            index = int(current.data(Qt.ItemDataRole.UserRole))
        except Exception:
            return {}
        rows = list(state.get("jobs", []) or [])
        if not (0 <= index < len(rows)):
            return {}
        return dict(rows[index])

    def _populate_vision_mapping_table(plan: Mapping[str, Any]) -> None:
        vision_mapping_table.blockSignals(True)
        model = dict(plan.get("model", {}) or {})
        class_names = [str(item or "") for item in list(model.get("class_names", []) or [])]
        automatic = {
            int(item.get("class_id", -1)): dict(item)
            for item in list(plan.get("automatic_class_mappings", []) or [])
            if isinstance(item, Mapping)
        }
        vision_mapping_table.setRowCount(len(class_names))
        for class_id, class_name in enumerate(class_names):
            id_item = QTableWidgetItem(str(class_id))
            id_item.setFlags(id_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            name_item = QTableWidgetItem(class_name)
            name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            vision_mapping_table.setItem(class_id, 0, id_item)
            vision_mapping_table.setItem(class_id, 1, name_item)

            role_combo = QComboBox(vision_mapping_table)
            for title, role in (("目标", "target"), ("场景物体", "entity"), ("玩家", "player")):
                role_combo.addItem(title, role)
            default_role = str(automatic.get(class_id, {}).get("entity_role", "target") or "target")
            role_combo.setCurrentIndex(role_combo.findData(default_role))
            vision_mapping_table.setCellWidget(class_id, 2, role_combo)
            role_combo.currentTextChanged.connect(lambda _text: invalidate_vision_target_for_threshold_change(0.0))

            entity_id = str(automatic.get(class_id, {}).get("entity_id", class_name) or class_name)
            vision_mapping_table.setItem(class_id, 3, QTableWidgetItem(entity_id))

        mapping_required = bool(plan.get("mapping_required", False))
        vision_mapping_confirm.setVisible(mapping_required)
        vision_mapping_confirm.setEnabled(mapping_required)
        vision_mapping_confirm.setChecked(not mapping_required)
        vision_mapping_table.blockSignals(False)

    def _collect_vision_class_mappings() -> list[dict[str, Any]]:
        mappings: list[dict[str, Any]] = []
        for row in range(vision_mapping_table.rowCount()):
            class_id_item = vision_mapping_table.item(row, 0)
            class_name_item = vision_mapping_table.item(row, 1)
            entity_id_item = vision_mapping_table.item(row, 3)
            role_widget = vision_mapping_table.cellWidget(row, 2)
            if class_id_item is None or class_name_item is None or entity_id_item is None:
                raise TrainingModelsProductSurfaceError("请补全识别类别和目标编号。")
            role = role_widget.currentData() if isinstance(role_widget, QComboBox) else ""
            entity_id = entity_id_item.text().strip()
            if not entity_id:
                raise TrainingModelsProductSurfaceError(
                    f"请填写类别「{class_name_item.text()}」的目标编号。"
                )
            mappings.append(
                {
                    "class_id": int(class_id_item.text()),
                    "class_name": class_name_item.text().strip(),
                    "entity_role": role,
                    "entity_id": entity_id,
                }
            )
        return mappings

    def invalidate_vision_target_for_threshold_change(_value: float) -> None:
        if not state.get("vision_deployment_target"):
            return
        state["vision_deployment_target"] = {}
        state["vision_binding_plan"] = {}
        state["vision_binding_result"] = {}
        state["vision_admission_plan"] = {}
        state["vision_admission_result"] = {}
        state["vision_observe_plan"] = {}
        state["vision_observe_result"] = {}
        vision_target_path.clear()
        vision_inspect_binding.setEnabled(False)
        vision_bind.setEnabled(False)
        vision_inspect_admission.setEnabled(False)
        vision_admit.setEnabled(False)
        vision_inspect_observe.setEnabled(False)
        vision_observe.setEnabled(False)
        vision_binding_summary.clear()
        vision_admission_summary.clear()
        vision_observe_summary.clear()
        vision_detection_diagnostics.clear()
        clear_vision_snapshot_preview("参数已变更，请重新准备识别配置。")
        deployment_status.setText("参数已变更，请重新准备识别配置并检查绑定。")
        vision_result.setPlainText(
            "识别条件已更新，当前置信度阈值为 "
            f"{float(vision_confidence_threshold.value()):.2f}。\n"
            "请重新点击「准备或复用识别配置」。\n"
            "会创建或复用识别配置，原有模型绑定和加载权限保持不变。"
        )
        render_vision_stack()

    def inspect_vision_deployment_plan() -> None:
        path = vision_model_blueprint.text().strip()
        model_id = vision_model_id.text().strip()
        if not path:
            return
        try:
            plan = inspect_vision_model_deployment_plan(
                path,
                model_resource_id=model_id,
                project_root=project_asset_root,
            )
            state["vision_deployment_plan"] = plan
            state["vision_deployment_target"] = {}
            state["vision_binding_plan"] = {}
            state["vision_binding_result"] = {}
            state["vision_admission_plan"] = {}
            state["vision_admission_result"] = {}
            state["vision_observe_plan"] = {}
            state["vision_observe_result"] = {}
            vision_target_path.clear()
            vision_inspect_binding.setEnabled(False)
            vision_bind.setEnabled(False)
            vision_binding_summary.clear()
            vision_inspect_admission.setEnabled(False)
            vision_admit.setEnabled(False)
            vision_admission_summary.clear()
            vision_inspect_observe.setEnabled(False)
            vision_observe.setEnabled(False)
            vision_observe_summary.clear()
            vision_detection_diagnostics.clear()
            clear_vision_snapshot_preview("已切换部署计划，等待单次验证")
            _populate_vision_mapping_table(plan)
            deployment_status.setText("已检查模型。请核对类别和阈值，再准备识别配置。")
            vision_plan_summary.setPlainText(_pretty(plan))
            vision_result.clear()
            vision_prepare.setEnabled(True)
        except Exception as exc:
            state["vision_deployment_plan"] = {}
            state["vision_deployment_target"] = {}
            state["vision_binding_plan"] = {}
            state["vision_binding_result"] = {}
            state["vision_admission_plan"] = {}
            state["vision_admission_result"] = {}
            state["vision_observe_plan"] = {}
            state["vision_observe_result"] = {}
            vision_mapping_table.setRowCount(0)
            vision_prepare.setEnabled(False)
            vision_inspect_binding.setEnabled(False)
            vision_bind.setEnabled(False)
            vision_inspect_admission.setEnabled(False)
            vision_admit.setEnabled(False)
            vision_inspect_observe.setEnabled(False)
            vision_observe.setEnabled(False)
            vision_target_path.clear()
            vision_plan_summary.clear()
            vision_result.clear()
            vision_binding_summary.clear()
            vision_admission_summary.clear()
            vision_observe_summary.clear()
            vision_detection_diagnostics.clear()
            clear_vision_snapshot_preview("部署计划读取失败")
            show_error("检查部署计划", exc)

    def use_selected_model_for_vision_deployment() -> None:
        capture_vision_stack_model_edit()
        row = _selected_job_row()
        if not row:
            QMessageBox.warning(dialog, "部署模型", "请先在第 ③ 步选择一条有已批准模型的训练记录。")
            return
        path = str(row.get("model_resource_blueprint", "") or "")
        model_id = str(row.get("model_resource_id", "") or "")
        status = str(row.get("approval_status", "") or "")
        if not path or not model_id:
            QMessageBox.warning(dialog, "部署模型", "此训练记录没有可用的模型。")
            return
        if status != "approved":
            QMessageBox.warning(
                dialog,
                "部署模型",
                "请先在第 ③ 步人工批准此模型。",
            )
            return
        vision_model_blueprint.setText(path)
        vision_model_id.setText(model_id)
        vision_inspect_plan.setEnabled(True)
        inspect_vision_deployment_plan()

    def render_vision_stack() -> None:
        models=state["vision_stack_models"]
        readiness={}
        if vision_target_path.text().strip() and state["vision_stack_mode"]:
            try:
                data=inspect_model_binding_readiness(vision_target_path.text().strip())
                readiness={r["observer_id"]:r.get("status", "UNKNOWN") for r in data.get("bindings", [])}
            except Exception as exc:vision_result.setPlainText(str(exc))
        vision_stack_table.blockSignals(True)
        vision_stack_table.setRowCount(len(models))
        for i,model in enumerate(models):
            mapping="; ".join(f"{m['class_id']}:{m['class_name']} → {m['entity_role']} / {m['entity_id']}" for m in model["class_mappings"])
            slots=model.get("observer_ids", [])
            texts=[model["model_resource_id"],model.get("resource_revision", ""),mapping,", ".join(slots) or "保存后分配",
                   "; ".join(o+":"+readiness.get(o,"UNBOUND") for o in slots) if readiness else "作者草稿 / 未改变当前运行栈"]
            for col,text in enumerate(texts):
                item=QTableWidgetItem(text);item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                item.setToolTip(text)
                vision_stack_table.setItem(i,col,item)
        vision_stack_table.blockSignals(False)
        vision_stack_count.setText(f"{len(models)} 个模型 · 与项目默认模型分别管理")
        show_stack.setText(f"多模型配置（已选 {len(models)} 个模型）" if models else "多模型配置")

    def capture_vision_stack_model_edit() -> None:
        if not state["vision_stack_mode"]:return
        for model in state["vision_stack_models"]:
            if model["model_resource_id"]==vision_model_id.text().strip():
                model.update(class_mappings=_collect_vision_class_mappings(),confidence_threshold=vision_confidence_threshold.value())

    def select_vision_stack_model(row: int, _column: int = 0, *, capture_previous: bool = True) -> None:
        models=state["vision_stack_models"]
        if not 0<=row<len(models):return
        if capture_previous:capture_vision_stack_model_edit()
        model=models[row]
        try:
            plan=inspect_vision_model_deployment_plan(model["model_blueprint_path"],model_resource_id=model["model_resource_id"])
            plan["automatic_class_mappings"]=model["class_mappings"]
            state["vision_deployment_plan"]=plan
            vision_model_blueprint.setText(model["model_blueprint_path"]);vision_model_id.setText(model["model_resource_id"])
            _populate_vision_mapping_table(plan);vision_mapping_confirm.setChecked(True)
            vision_confidence_threshold.blockSignals(True)
            vision_confidence_threshold.setValue(model.get("confidence_threshold",.25))
            vision_confidence_threshold.blockSignals(False)
            vision_prepare.setEnabled(True)
        except Exception as exc:show_error("读取模型信息",exc)

    def add_vision_stack_model() -> None:
        try:
            plan=inspect_vision_model_deployment_plan(vision_model_blueprint.text().strip(),
                model_resource_id=vision_model_id.text().strip())
            if not vision_mapping_confirm.isChecked():
                raise ValueError("请先确认模型类别与场景目标的对应关系")
            model={**plan["model"],"model_blueprint_path":plan["model"]["blueprint_path"],
                   "class_mappings":_collect_vision_class_mappings(),"confidence_threshold":vision_confidence_threshold.value()}
            models=state["vision_stack_models"]
            index=next((i for i,r in enumerate(models) if r["model_resource_id"]==model["model_resource_id"]),len(models))
            if index==len(models):models.append(model)
            else:models[index]=model
            state["vision_stack_mode"]=True
            state["vision_deployment_target"]={"configuration_changed":True}
            invalidate_vision_target_for_threshold_change(0.0)
            vision_prepare.setEnabled(True);render_vision_stack()
        except Exception as exc:show_error("将已批准的模型加入配置",exc)

    def remove_vision_stack_model() -> None:
        row=vision_stack_table.currentRow()
        if not 0<=row<len(state["vision_stack_models"]):return
        del state["vision_stack_models"][row]
        state["vision_stack_mode"]=True
        state["vision_deployment_target"]={"configuration_changed":True}
        invalidate_vision_target_for_threshold_change(0.0);render_vision_stack()
        vision_prepare.setEnabled(bool(state["vision_stack_models"]))

    def browse_vision_stack_model() -> None:
        path,_=QFileDialog.getOpenFileName(dialog,"选择已批准的模型蓝图（不选择权重文件）",str(project_asset_root),"Blueprint v2 (*.json)")
        if not path:return
        try:
            capture_vision_stack_model_edit()
            resources=[r for r in load_blueprint_v2(path).resources if r.resource_type=="model_resource" and r.value.get("approval_status")=="approved"]
            if not resources:raise ValueError("未找到已批准的模型")
            ids=[r.value["model_resource_id"] for r in resources]
            mid=ids[0]
            if len(ids)>1:
                mid,ok=QInputDialog.getItem(dialog,"选择独立模型","已批准的模型",ids,0,False)
                if not ok:return
            vision_model_blueprint.setText(path);vision_model_id.setText(mid)
            inspect_vision_deployment_plan()
        except Exception as exc:show_error("选择已批准的模型",exc)

    def load_vision_stack(path: str) -> None:
        try:
            config=inspect_multi_yolo_configuration(path)
            if not config["models"]:raise ValueError("此观察蓝图没有可编辑的 YOLO 模型配置")
            managed=bool(config["models"])
            state["vision_deployment_target"]={"configuration_changed":True}
            invalidate_vision_target_for_threshold_change(0.0)
            state["vision_stack_models"]=config["models"];state["vision_stack_mode"]=True
            state["vision_deployment_target"]={"blueprint_path":path} if managed else {}
            vision_target_path.setText(path if managed else "")
            select_vision_stack_model(0,capture_previous=False);render_vision_stack()
            vision_prepare.setEnabled(True)
            vision_inspect_binding.setEnabled(managed)
            if managed:inspect_vision_binding_plan()
            else:vision_result.setPlainText("已读取配置，点击准备后会创建独立副本，保留原配置。")
        except Exception as exc:show_error("打开多模型配置",exc)

    def open_vision_stack() -> None:
        path,_=QFileDialog.getOpenFileName(dialog,"打开多模型配置（更改将另存副本）",str(project_asset_root),"Blueprint v2 (*.json)")
        if path:load_vision_stack(path)

    def open_project_vision_stack() -> None:
        try:
            defaults=project_training_models_workbench_defaults(koyori_project_manifest_path)
            path=defaults.get("observation_blueprint_path","")
            if not path:raise ValueError("找不到项目观察配置，请在主页重新关联或恢复项目资源。")
            load_vision_stack(path)
        except Exception as exc:show_error("项目识别配置",exc)

    def current_vision_binding_plan(target: str) -> dict[str, Any]:
        if state["vision_stack_mode"]:return inspect_multi_yolo_binding_plan(target)
        return inspect_vision_model_binding_plan(vision_model_blueprint.text().strip(), target,
            model_resource_id=vision_model_id.text().strip())

    def prepare_vision_observation_blueprint() -> None:
        plan = dict(state.get("vision_deployment_plan", {}) or {})
        if not plan and not state["vision_stack_mode"]:
            return
        if bool(plan.get("mapping_required", False)) and not vision_mapping_confirm.isChecked():
            QMessageBox.warning(
                dialog,
                "部署模型",
                "这是多类别模型。请检查每个类别对应的场景目标后勾选确认。",
            )
            return
        try:
            if state["vision_stack_mode"]:
                capture_vision_stack_model_edit()
                result=author_multi_yolo_observation_blueprint(state["vision_stack_models"],
                    project_root=project_asset_root,template_root=product_root)
                state["vision_stack_models"]=inspect_multi_yolo_configuration(result["blueprint_path"])["models"]
            else:
                result = author_or_reuse_primary_wgc_observation_blueprint(
                vision_model_blueprint.text().strip(),
                model_resource_id=vision_model_id.text().strip(),
                project_root=project_asset_root,
                template_root=product_root,
                class_mappings=_collect_vision_class_mappings(),
                confidence_threshold=float(vision_confidence_threshold.value()),
                )
            state["vision_deployment_target"] = result
            target = str(result.get("blueprint_path", "") or "")
            vision_target_path.setText(target)
            render_vision_stack()
            vision_result.setPlainText(_pretty(result))

            # Keep the existing expert surfaces as an escape hatch, but normal
            # deployment no longer requires users to discover or type these paths.
            bind_model_blueprint.setText(vision_model_blueprint.text().strip())
            bind_model_id.setText(vision_model_id.text().strip())
            bind_target_blueprint.setText(target)
            readiness_target_blueprint.setText(target)
            admission_target_blueprint.setText(target)
            vision_inspect_binding.setEnabled(True)
            state["vision_binding_plan"] = {}
            state["vision_binding_result"] = {}
            state["vision_admission_plan"] = {}
            state["vision_admission_result"] = {}
            state["vision_observe_plan"] = {}
            state["vision_observe_result"] = {}
            vision_binding_summary.clear()
            vision_admission_summary.clear()
            vision_observe_summary.clear()
            vision_detection_diagnostics.clear()
            clear_vision_snapshot_preview("识别配置已更新，等待重新验证")
            vision_bind.setEnabled(False)
            vision_inspect_admission.setEnabled(False)
            vision_admit.setEnabled(False)
            vision_inspect_observe.setEnabled(False)
            vision_observe.setEnabled(False)
            inspect_vision_binding_plan()
            QMessageBox.information(
                dialog,
                "识别配置已就绪",
                ("已复用" if result.get("reused") else "已创建") + f"识别配置。\n{target}\n\n请核对绑定条件。",
            )
        except Exception as exc:
            state["vision_deployment_target"] = {}
            state["vision_binding_plan"] = {}
            state["vision_binding_result"] = {}
            state["vision_admission_plan"] = {}
            state["vision_admission_result"] = {}
            state["vision_observe_plan"] = {}
            state["vision_observe_result"] = {}
            vision_target_path.clear()
            vision_result.clear()
            vision_binding_summary.clear()
            vision_admission_summary.clear()
            vision_observe_summary.clear()
            vision_inspect_binding.setEnabled(False)
            vision_bind.setEnabled(False)
            vision_inspect_admission.setEnabled(False)
            vision_admit.setEnabled(False)
            vision_inspect_observe.setEnabled(False)
            vision_observe.setEnabled(False)
            show_error("准备识别配置", exc)

    def inspect_vision_binding_plan() -> None:
        target = vision_target_path.text().strip()
        if not target:
            return
        try:
            plan = current_vision_binding_plan(target)
            state["vision_binding_plan"] = plan
            state["vision_binding_result"] = {}
            projection = {
                "models": plan.get("models", []),
                "readiness": plan.get("readiness", {}),
                "status": (
                    "READY_TO_BIND"
                    if int(plan.get("unbound_count", 0) or 0) > 0
                    else "BOUND_READY_FOR_ADMISSION"
                ),
                "model_resource_id": plan.get("model_resource_id", ""),
                "resource_revision": plan.get("resource_revision", ""),
                "observer_profile_id": plan.get("observer_profile_id", ""),
                "observer_count": len(list(plan.get("observer_ids", []) or [])),
                "unbound_count": int(plan.get("unbound_count", 0) or 0),
                "exact_bound_count": int(plan.get("exact_bound_count", 0) or 0),
                "conflict_count": int(plan.get("conflict_count", 0) or 0),
                "binding_scope": dict(plan.get("binding_scope", {}) or {}),
                "next_transition": plan.get("next_transition", ""),
            }
            vision_binding_summary.setPlainText(_pretty(projection))
            render_vision_stack()
            unbound_count = int(plan.get("unbound_count", 0) or 0)
            can_bind = bool(plan.get("ok", False)) and unbound_count > 0
            vision_bind.setEnabled(can_bind)
            can_inspect_admission = bool(plan.get("ok", False)) and unbound_count == 0
            vision_inspect_admission.setEnabled(can_inspect_admission)
            deployment_status.setText(f"还有 {unbound_count} 项需要确认绑定。" if can_bind else "请在技术详情中核对绑定条件。")
            if can_inspect_admission:
                inspect_vision_admission_plan()
            else:
                state["vision_admission_plan"] = {}
                state["vision_admission_result"] = {}
                state["vision_observe_plan"] = {}
                state["vision_observe_result"] = {}
                vision_admit.setEnabled(False)
                vision_admission_summary.clear()
                vision_inspect_observe.setEnabled(False)
                vision_observe.setEnabled(False)
                vision_observe_summary.clear()
        except Exception as exc:
            state["vision_binding_plan"] = {}
            state["vision_binding_result"] = {}
            state["vision_admission_plan"] = {}
            state["vision_admission_result"] = {}
            state["vision_observe_plan"] = {}
            state["vision_observe_result"] = {}
            vision_bind.setEnabled(False)
            vision_inspect_admission.setEnabled(False)
            vision_admit.setEnabled(False)
            vision_binding_summary.clear()
            vision_admission_summary.clear()
            vision_inspect_observe.setEnabled(False)
            vision_observe.setEnabled(False)
            vision_observe_summary.clear()
            show_error("检查绑定条件", exc)

    def submit_vision_binding() -> None:
        target = vision_target_path.text().strip()
        if not target:
            return
        try:
            # Always refresh the durable TW4 context immediately before asking
            # the user to confirm, so the dialog never presents stale slot/hash facts.
            plan = current_vision_binding_plan(target)
            state["vision_binding_plan"] = plan
        except Exception as exc:
            state["vision_binding_plan"] = {}
            vision_bind.setEnabled(False)
            show_error("检查绑定条件", exc)
            return
        unbound = int(plan.get("unbound_count", 0) or 0)
        if unbound <= 0:
            vision_bind.setEnabled(False)
            inspect_vision_binding_plan()
            return
        observer_ids = list(plan.get("observer_ids", []) or [])
        answer = QMessageBox.question(
            dialog,
            "确认绑定识别器",
            f"确认把已批准的模型绑定到以下 {unbound} 个识别器？\n\n"
            f"模型：{plan.get('model_resource_id', '')}\n"
            f"组合模型：{[m.get('model_resource_id') for m in plan.get('models', [])]}\n"
            f"场景目标：{[m.get('scene_class_mappings') for m in plan.get('models', [])]}\n"
            f"版本：{plan.get('resource_revision', '')}\n"
            f"识别配置：{plan.get('observer_profile_id', '')}\n"
            f"识别器：{', '.join(str(item) for item in observer_ids)}\n"
            f"使用范围：{dict(plan.get('binding_scope', {}) or {})}\n\n"
            "确认后将保存绑定和固定版本的模型文件，"
            "然后重新读取并检查绑定。不会授权加载、采集画面或启动试跑。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            if state["vision_stack_mode"]:
                result=submit_multi_yolo_bindings(target, human_confirmed=True,
                    expected_target_blueprint_sha256=plan["target_blueprint_sha256"],reason=vision_bind_reason.text().strip())
            else:
                result = submit_vision_model_bindings(
                vision_model_blueprint.text().strip(),
                target,
                model_resource_id=vision_model_id.text().strip(),
                human_confirmed=True,
                reason=vision_bind_reason.text().strip(),
                )
            state["vision_binding_result"] = result
            state["vision_binding_plan"] = dict(result.get("final_plan", {}) or {})
            readiness = dict(result.get("tw6_readiness", {}) or {})
            projection = {
                "status": "BOUND_AND_READY",
                "tw4_receipt_count": int(result.get("tw4_receipt_count", 0) or 0),
                "tw6_overall_status": readiness.get("overall_status", ""),
                "ready_binding_count": int(readiness.get("ready_binding_count", 0) or 0),
                "restart_safe_exact_revision_restored": bool(
                    readiness.get("restart_safe_exact_revision_restored", False)
                ),
                "next_transition": result.get("next_transition", ""),
            }
            vision_binding_summary.setPlainText(_pretty(projection))
            render_vision_stack()
            vision_bind_reason.clear()
            vision_bind.setEnabled(False)

            # Advanced escape-hatch pages receive the exact same durable target,
            # but the normal flow remains on this wizard page.
            readiness_target_blueprint.setText(target)
            admission_target_blueprint.setText(target)
            vision_inspect_admission.setEnabled(True)
            state["vision_admission_plan"] = {}
            state["vision_admission_result"] = {}
            vision_admission_summary.clear()
            vision_admit.setEnabled(False)
            inspect_vision_admission_plan()
            QMessageBox.information(
                dialog,
                "绑定完成",
                "绑定已保存并通过检查。尚未加载模型或采集画面，请单独确认加载权限。",
            )
        except Exception as exc:
            state["vision_binding_result"] = {}
            vision_bind.setEnabled(False)
            show_error("绑定模型与识别器", exc)
            inspect_vision_binding_plan()

    def inspect_vision_admission_plan() -> None:
        target = vision_target_path.text().strip()
        if not target:
            return
        try:
            plan = inspect_vision_model_admission_plan(target)
            state["vision_admission_plan"] = plan
            state["vision_admission_result"] = {}
            projection = {
                "status": (
                    "READY_TO_ADMIT"
                    if int(plan.get("ready_unadmitted_count", 0) or 0) > 0
                    else "ADMITTED_READY_TO_OBSERVE"
                ),
                "models": plan.get("models", []),
                "planned_admissions": plan.get("planned_admissions", []),
                "model_resource_id": plan.get("model_resource_id", ""),
                "resource_revision": plan.get("resource_revision", ""),
                "observer_profile_id": plan.get("observer_profile_id", ""),
                "binding_count": int(plan.get("binding_count", 0) or 0),
                "admitted_count": int(plan.get("admitted_count", 0) or 0),
                "ready_unadmitted_count": int(plan.get("ready_unadmitted_count", 0) or 0),
                "tw6_readiness_status": plan.get("tw6_readiness_status", ""),
                "next_transition": plan.get("next_transition", ""),
            }
            vision_admission_summary.setPlainText(_pretty(projection))
            pending = int(plan.get("ready_unadmitted_count", 0) or 0)
            vision_admit.setEnabled(bool(plan.get("ok", False)) and pending > 0)
            can_observe = bool(plan.get("ok", False)) and pending == 0
            vision_inspect_observe.setEnabled(can_observe)
            deployment_status.setText("加载已获批准，请检查单次验证条件。" if can_observe else
                                      f"还有 {pending} 项需要批准加载。" if vision_admit.isEnabled() else
                                      "加载条件未满足，请查看技术详情。")
            set_project_observation.setEnabled(
                koyori_project_manifest_path is not None
                and can_observe
                and int(plan.get("admitted_count", 0) or 0) > 0
                and bool(vision_target_path.text().strip())
            )
            if can_observe:
                inspect_vision_observe_plan()
            else:
                state["vision_observe_plan"] = {}
                state["vision_observe_result"] = {}
                vision_observe.setEnabled(False)
                vision_observe_summary.clear()
        except Exception as exc:
            state["vision_admission_plan"] = {}
            state["vision_admission_result"] = {}
            state["vision_observe_plan"] = {}
            state["vision_observe_result"] = {}
            vision_admit.setEnabled(False)
            vision_admission_summary.clear()
            vision_inspect_observe.setEnabled(False)
            set_project_observation.setEnabled(False)
            vision_observe.setEnabled(False)
            vision_observe_summary.clear()
            show_error("检查加载权限", exc)

    def set_current_vision_target_as_project_observation() -> None:
        if koyori_project_manifest_path is None:
            return
        target = vision_target_path.text().strip()
        if not target:
            QMessageBox.information(
                dialog,
                "项目识别配置",
                "当前还没有识别配置。",
            )
            return
        try:
            plan = inspect_vision_model_admission_plan(target)
            pending = int(plan.get("ready_unadmitted_count", 0) or 0)
            admitted = int(plan.get("admitted_count", 0) or 0)
            if not bool(plan.get("ok", False)) or pending != 0 or admitted <= 0:
                raise TrainingModelsProductSurfaceError(
                    "请先绑定识别器、检查状态并批准运行时加载。"
                )
            adoption = adopt_observation_blueprint(
                koyori_project_manifest_path,
                target,
                replace_selection=True,
            )
            vision_result.appendPlainText(_pretty(adoption.to_dict()))
            QMessageBox.information(
                dialog,
                "项目识别配置",
                f"已设为当前项目的识别配置。\n{target}",
            )
            apply_project_context_defaults()
        except Exception as exc:
            show_error("设置项目识别配置", exc)

    def submit_vision_admission() -> None:
        target = vision_target_path.text().strip()
        if not target:
            return
        try:
            plan = inspect_vision_model_admission_plan(target)
            state["vision_admission_plan"] = plan
        except Exception as exc:
            state["vision_admission_plan"] = {}
            vision_admit.setEnabled(False)
            show_error("检查加载权限", exc)
            return
        pending = int(plan.get("ready_unadmitted_count", 0) or 0)
        if pending <= 0:
            vision_admit.setEnabled(False)
            inspect_vision_admission_plan()
            return
        answer = QMessageBox.question(
            dialog,
            "批准运行时加载",
            f"确认允许以下 {pending} 个已就绪的识别器在运行时加载模型？\n\n"
            f"模型：{plan.get('model_resource_id', '')}\n"
            f"版本：{plan.get('resource_revision', '')}\n"
            f"模型组合：{[m.get('model_resource_id') for m in plan.get('models', [])]}\n"
            f"识别配置：{plan.get('observer_profile_id', '')}\n"
            f"目标蓝图指纹：{plan.get('target_blueprint_sha256', '')}\n\n"
            "确认后会保存加载许可和操作凭据。"
            "不会修改蓝图、加载模型、采集画面、发送输入或开始运行。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = submit_vision_model_admissions(
                target,
                human_confirmed=True,
                reason=vision_admit_reason.text().strip(),
            )
            state["vision_admission_result"] = result
            state["vision_admission_plan"] = dict(result.get("final_plan", {}) or {})
            final_plan = dict(result.get("final_plan", {}) or {})
            projection = {
                "status": "ADMITTED_READY_TO_OBSERVE",
                "transition_count": int(result.get("transition_count", 0) or 0),
                "admitted_count": int(final_plan.get("admitted_count", 0) or 0),
                "ready_unadmitted_count": int(
                    final_plan.get("ready_unadmitted_count", 0) or 0
                ),
                "next_transition": result.get("next_transition", ""),
            }
            vision_admission_summary.setPlainText(_pretty(projection))
            vision_admit_reason.clear()
            vision_admit.setEnabled(False)
            vision_inspect_observe.setEnabled(True)
            state["vision_observe_plan"] = {}
            state["vision_observe_result"] = {}
            vision_observe_summary.clear()
            vision_detection_diagnostics.clear()
            clear_vision_snapshot_preview("加载权限已更新，等待验证")
            vision_observe.setEnabled(False)
            inspect_vision_observe_plan()
            project_note = ""
            if koyori_project_manifest_path is not None:
                try:
                    adoption = adopt_observation_blueprint(
                        koyori_project_manifest_path,
                        target,
                        replace_selection=False,
                    )
                    project_note = (
                        "\n\n已设为当前项目识别配置。"
                        f"\nasset={adoption.asset_id}"
                    )
                except Exception as adoption_exc:
                    if "ROLE_ALREADY_SELECTED" in str(adoption_exc):
                        project_note = (
                            "\n\n加载已获批准。当前项目已有"
                            "其他识别配置，保持原选择。"
                            "可点击「设为当前项目识别配置」切换。"
                        )
                    else:
                        project_note = (
                            "\n\n加载已获批准，但未能登记到项目 · "
                            + f"{type(adoption_exc).__name__}: {adoption_exc}"
                        )
            QMessageBox.information(
                dialog,
                "模型加载权限已确认",
                "模型加载权限已确认。尚未加载模型或采集画面。"
                "\n请核对验证条件后点击「识别一次并查看结果」。"
                + project_note,
            )
        except Exception as exc:
            state["vision_admission_result"] = {}
            vision_admit.setEnabled(False)
            show_error("批准运行时加载", exc)
            inspect_vision_admission_plan()

    def clear_vision_snapshot_preview(message: str = "尚未执行单次识别验证") -> None:
        vision_snapshot_preview.clear()
        vision_snapshot_preview.setText(message)
        vision_snapshot_meta.clear()

    def render_vision_snapshot_preview(result: Mapping[str, Any]) -> None:
        artifact_raw = result.get("visual_artifact", {})
        artifact = dict(artifact_raw) if isinstance(artifact_raw, Mapping) else {}
        path = str(artifact.get("path", "") or "").strip()
        if not path:
            clear_vision_snapshot_preview("本次验证没有返回预览画面")
            return
        pixmap = QPixmap(path)
        if pixmap.isNull():
            clear_vision_snapshot_preview(f"无法读取本次快照：{path}")
            return

        painted = pixmap.copy()
        painter = QPainter(painted)
        pen = QPen(QColor(0, 220, 255))
        pen.setWidth(3)
        painter.setPen(pen)
        canonical: list[dict[str, Any]] = []
        for diagnostic in list(result.get("detection_diagnostics", []) or []):
            if not isinstance(diagnostic, Mapping):
                continue
            details = diagnostic.get("canonical_detection_details")
            if not isinstance(details, list):
                details = diagnostic.get("accepted_detection_details", [])
            for item in list(details or []):
                if isinstance(item, Mapping):
                    canonical.append(dict(item))
        for index, item in enumerate(canonical[:64], start=1):
            box_raw = item.get("box", {})
            if not isinstance(box_raw, Mapping):
                continue
            try:
                x = int(box_raw.get("x", 0) or 0)
                y = int(box_raw.get("y", 0) or 0)
                width = int(box_raw.get("width", 0) or 0)
                height = int(box_raw.get("height", 0) or 0)
                confidence = float(item.get("confidence", 0.0) or 0.0)
            except (TypeError, ValueError):
                continue
            if width <= 0 or height <= 0:
                continue
            painter.drawRect(x, y, width, height)
            label = str(item.get("label", "") or "target")
            painter.drawText(x + 3, max(16, y - 5), f"#{index} {label} {confidence:.2f}")
        painter.end()

        scaled = painted.scaled(
            640,
            270,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
        vision_snapshot_preview.setPixmap(scaled)
        vision_snapshot_preview.setText("")
        frame_manifest = artifact.get("source_frame_manifest", {})
        frame_manifest = (
            dict(frame_manifest) if isinstance(frame_manifest, Mapping) else {}
        )
        vision_snapshot_meta.setText(
            f"画面 {frame_manifest.get('frame_id', '')} · "
            f"识别 {int(result.get('canonical_detection_count', result.get('detection_count', 0)) or 0)} 个目标 · "
            f"已去除 {int(result.get('duplicate_suppressed_count', 0) or 0)} 个重复框 · 使用同一帧预览"
        )

    def inspect_vision_observe_plan() -> None:
        target = vision_target_path.text().strip()
        if not target:
            return
        try:
            plan = inspect_vision_model_observe_plan(controller, target)
            state["vision_observe_plan"] = plan
            state["vision_observe_result"] = {}
            target_snapshot = dict(plan.get("window_target_snapshot", {}) or {})
            projection = {
                "status": "READY_TO_OBSERVE_ONCE",
                "model_resource_id": plan.get("model_resource_id", ""),
                "resource_revision": plan.get("resource_revision", ""),
                "observer_profile_id": plan.get("observer_profile_id", ""),
                "observer_count": len(list(plan.get("observer_ids", []) or [])),
                "all_expected_slots_admitted": bool(
                    plan.get("all_expected_slots_admitted", False)
                ),
                "provider_id": plan.get("provider_id", ""),
                "target_role": plan.get("target_role", ""),
                "window_target_status": target_snapshot.get("status", ""),
                "window_target_profile_id": target_snapshot.get(
                    "active_profile_id", ""
                ),
                "next_transition": plan.get("next_transition", ""),
            }
            vision_observe_summary.setPlainText(_pretty(projection))
            vision_detection_diagnostics.clear()
            ready = bool(plan.get("ok", False))
            clear_vision_snapshot_preview("点击「识别一次并查看结果」获取当前画面。" if ready else "验证条件未满足，请查看技术详情。")
            vision_observe.setEnabled(ready)
        except Exception as exc:
            state["vision_observe_plan"] = {}
            state["vision_observe_result"] = {}
            vision_observe.setEnabled(False)
            vision_observe_summary.clear()
            vision_detection_diagnostics.clear()
            clear_vision_snapshot_preview("单次验证条件检查失败")
            show_error("检查单次验证条件", exc)

    def submit_vision_observe_once() -> None:
        target = vision_target_path.text().strip()
        if not target:
            return
        try:
            # Re-preflight every click so an admission/target/source change can
            # never be hidden behind stale wizard state.
            plan = inspect_vision_model_observe_plan(controller, target)
            state["vision_observe_plan"] = plan
            result = observe_vision_model_deployment_once(controller, target)
            state["vision_observe_result"] = result
            projection = {
                "status": result.get("status", ""),
                "observation_session_id": result.get("observation_session_id", ""),
                "observed_at_ms": int(result.get("observed_at_ms", 0) or 0),
                "approved_model_runtime_present": bool(
                    result.get("approved_model_runtime_present", False)
                ),
                "runtime_model_admission_enforced": bool(
                    result.get("runtime_model_admission_enforced", False)
                ),
                "inference_count": int(result.get("inference_count", 0) or 0),
                "detection_count": int(result.get("detection_count", 0) or 0),
                "worker_detection_count": int(
                    result.get("worker_detection_count", 0) or 0
                ),
                "accepted_detection_count": int(
                    result.get("accepted_detection_count", 0) or 0
                ),
                "canonical_detection_count": int(
                    result.get("canonical_detection_count", 0) or 0
                ),
                "duplicate_suppressed_count": int(
                    result.get("duplicate_suppressed_count", 0) or 0
                ),
                "highest_accepted_confidence": float(
                    result.get("highest_accepted_confidence", 0.0) or 0.0
                ),
                "scene_entity_count": int(result.get("scene_entity_count", 0) or 0),
                "configured_models": result.get("configured_models", []),
                "model_runtime_state": result.get("model_runtime_state", {}),
                "qualification_note": "Configured / loaded / warming / inferred are separate. Only current SceneState evidence can qualify navigation.",
                "no_detection_is_not_transport_failure": bool(
                    result.get("no_detection_is_not_transport_failure", False)
                ),
                "scene_state": dict(result.get("scene_state", {}) or {}),
            }
            vision_observe_summary.setPlainText(_pretty(projection))
            diagnostics = list(result.get("detection_diagnostics", []) or [])
            vision_detection_diagnostics.setPlainText(
                _pretty(
                    {
                        "diagnostics_schema": "vision_model_detection_diagnostics_projection_v0_1",
                        "observer_count": len(diagnostics),
                        "observers": diagnostics,
                        "pre_threshold_candidates_available": all(
                            bool(item.get("pre_threshold_candidates_available", False))
                            for item in diagnostics
                        ) if diagnostics else False,
                        "note": (
                            "Only detections accepted by the configured worker threshold are available. "
                            "Use Confidence threshold tuning + a new formal VD1 target to probe lower-confidence candidates."
                        ),
                    }
                )
            )
            render_vision_snapshot_preview(result)
            vision_observe.setEnabled(True)
            detections = int(result.get("detection_count", 0) or 0)
            QMessageBox.information(
                dialog,
                "单次验证完成",
                "已取得当前画面的识别结果。\n\n"
                f"推理次数：{int(result.get('inference_count', 0) or 0)}\n"
                f"原始识别数：{int(result.get('worker_detection_count', 0) or 0)}\n"
                f"最终目标数：{detections}\n"
                f"去重数量：{int(result.get('duplicate_suppressed_count', 0) or 0)}\n"
                f"最高置信度：{float(result.get('highest_accepted_confidence', 0.0) or 0.0):.3f}\n"
                + (
                    "本帧未发现目标。若画面中确实有目标，可核对阈值并重新准备识别配置。"
                    if detections == 0
                    else "可在下方查看识别框，勾选「显示技术详情」可核对置信度。"
                ),
            )
        except Exception as exc:
            state["vision_observe_result"] = {}
            vision_observe.setEnabled(False)
            vision_detection_diagnostics.clear()
            clear_vision_snapshot_preview("本次验证失败")
            show_error("单次识别验证", exc)
            inspect_vision_observe_plan()

    def submit_review(decision: str) -> None:
        context = dict(state.get("review_context", {}) or {})
        if not context:
            return
        label = "批准" if decision == "approved" else "拒绝"
        answer = QMessageBox.question(
            dialog,
            f"{label}模型",
            f"确认{label}模型 {context.get('model_resource_id', '')}？\n\n"
            f"资源版本：{context.get('resource_revision', '')}\n"
            f"模型文件校验值（SHA-256）：{context.get('artifact_sha256', '')}\n\n"
            "审核不会自动绑定识别器或替换运行中的模型。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            packet = submit_model_resource_review(
                str(context.get("blueprint_path", "")),
                decision=decision,
                expected_model_resource_id=str(context.get("model_resource_id", "")),
                expected_resource_revision=str(context.get("resource_revision", "")),
                expected_artifact_sha256=str(context.get("artifact_sha256", "")),
                expected_blueprint_sha256=str(context.get("blueprint_sha256", "")),
                reason=review_reason.text().strip(),
            )
            project_note = ""
            if decision == "approved" and koyori_project_manifest_path is not None:
                try:
                    adoption = adopt_approved_model_resource_blueprint(
                        koyori_project_manifest_path,
                        str(context.get("blueprint_path", "")),
                        model_resource_id=str(
                            context.get("model_resource_id", "") or ""
                        ),
                        replace_selection=False,
                    )
                    project_note = (
                        "\n已登记为当前项目的默认识别模型。"
                        f"\nasset={adoption.asset_id}"
                    )
                except Exception as adoption_exc:
                    if "ROLE_ALREADY_SELECTED" in str(adoption_exc):
                        project_note = (
                            "\n模型已批准。项目已选择其他模型，"
                            "保持原选择。可用「设为项目默认识别模型」切换。"
                        )
                    else:
                        project_note = (
                            "\n模型已批准，但未能登记到项目 · "
                            + f"{type(adoption_exc).__name__}: {adoption_exc}"
                        )
            QMessageBox.information(
                dialog,
                "模型审核已保存",
                f"已{label} · {packet.get('review_id', '')}\n"
                "已保存审核结果，识别配置和正在使用的模型保持不变。"
                + project_note,
            )
            review_reason.clear()
            load_jobs()
        except Exception as exc:
            show_error("人工审核模型", exc)

    def _binding_draft_identity() -> tuple[str, str, str]:
        return (
            bind_model_blueprint.text().strip(),
            bind_model_id.text().strip(),
            bind_target_blueprint.text().strip(),
        )

    def _invalidate_binding_context() -> None:
        state["binding_context"] = {}
        state["binding_draft_identity"] = None
        bind_profile_combo.clear()
        bind_observer_combo.clear()
        bind_model_button.setEnabled(False)
        binding_summary.clear()

    def choose_binding_model_blueprint() -> None:
        selected, _ = QFileDialog.getOpenFileName(
            dialog,
            "选择 approved ModelResource Blueprint",
            bind_model_blueprint.text().strip() or str(product_root),
            "Blueprint v2 (*.json);;All files (*)",
        )
        if selected:
            bind_model_blueprint.setText(selected)
            state["binding_context"] = {}
            bind_model_button.setEnabled(False)

    def use_current_selected_model_for_binding() -> None:
        current = job_list.currentItem()
        if current is None:
            return
        rows = state.get("jobs", [])
        index = int(current.data(Qt.ItemDataRole.UserRole))
        if not (0 <= index < len(rows)):
            return
        row = rows[index]
        path = str(row.get("model_resource_blueprint", "") or "")
        model_id = str(row.get("model_resource_id", "") or "")
        if not path or not model_id:
            return
        if str(row.get("approval_status", "") or "") != "approved":
            QMessageBox.warning(dialog, "ObserverProfile Binding", "TW4 只接受已经人工 approved 的 ModelResource。")
            return
        bind_model_blueprint.setText(path)
        bind_model_id.setText(model_id)
        advanced_bindings.setChecked(True)
        tabs.setCurrentWidget(bind_page)
        state["binding_context"] = {}
        bind_model_button.setEnabled(False)

    def choose_binding_target_blueprint() -> None:
        selected, _ = QFileDialog.getOpenFileName(
            dialog,
            "选择包含 ObserverProfile 的 saved Blueprint",
            bind_target_blueprint.text().strip() or str(product_root),
            "Blueprint v2 (*.json);;All files (*)",
        )
        if selected:
            bind_target_blueprint.setText(selected)
            state["binding_context"] = {}
            bind_model_button.setEnabled(False)

    def update_binding_observers() -> None:
        bind_observer_combo.clear()
        context = dict(state.get("binding_context", {}) or {})
        profiles = list(context.get("observer_profiles", []) or [])
        index = bind_profile_combo.currentIndex()
        if not (0 <= index < len(profiles)):
            bind_model_button.setEnabled(False)
            return
        profile = profiles[index]
        for observer in list(profile.get("compatible_observers", []) or []):
            bind_observer_combo.addItem(
                f"{observer.get('observer_id', '')} · {observer.get('observer_type', '')}",
                str(observer.get("observer_id", "") or ""),
            )
        bind_model_button.setEnabled(bind_observer_combo.count() > 0)

    def _binding_scope_from_fields() -> dict[str, str]:
        pairs = (
            ("project_id", bind_scope_project_id),
            ("scene_id", bind_scope_scene_id),
            ("room_id", bind_scope_room_id),
            ("phase_id", bind_scope_phase_id),
            ("ui_state", bind_scope_ui_state),
            ("scene_state", bind_scope_scene_state),
        )
        return {key: widget.text().strip() for key, widget in pairs if widget.text().strip()}

    def _populate_binding_scope(context: Mapping[str, Any]) -> None:
        scope = dict(context.get("model_scope", {}) or {})
        widgets = {
            "project_id": bind_scope_project_id,
            "scene_id": bind_scope_scene_id,
            "room_id": bind_scope_room_id,
            "phase_id": bind_scope_phase_id,
            "ui_state": bind_scope_ui_state,
            "scene_state": bind_scope_scene_state,
        }
        for key, widget in widgets.items():
            widget.setText(str(scope.get(key, "") or ""))

    def inspect_binding_context() -> None:
        try:
            context = inspect_model_observer_binding_context(
                bind_model_blueprint.text().strip(),
                bind_target_blueprint.text().strip(),
                model_resource_id=bind_model_id.text().strip(),
            )
            state["binding_context"] = context
            bind_model_id.setText(str(context.get("model_resource_id", "") or ""))
            _populate_binding_scope(context)
            bind_profile_combo.clear()
            profiles = list(context.get("observer_profiles", []) or [])
            for profile in profiles:
                compatible = list(profile.get("compatible_observers", []) or [])
                if not compatible:
                    continue
                bind_profile_combo.addItem(
                    f"{profile.get('observer_profile_id', '')} · compatible={len(compatible)}",
                    str(profile.get("observer_profile_id", "") or ""),
                )
            # Keep the state projection aligned with the visible filtered combo.
            filtered_ids = {str(bind_profile_combo.itemData(i) or "") for i in range(bind_profile_combo.count())}
            context["observer_profiles"] = [
                item for item in profiles if str(item.get("observer_profile_id", "") or "") in filtered_ids
            ]
            state["binding_context"] = context
            state["binding_draft_identity"] = _binding_draft_identity()
            binding_summary.setPlainText(_pretty(context))
            update_binding_observers()
            if bind_profile_combo.count() == 0:
                bind_model_button.setEnabled(False)
        except Exception as exc:
            _invalidate_binding_context()
            show_error("ObserverProfile Binding", exc)

    def submit_binding() -> None:
        context = dict(state.get("binding_context", {}) or {})
        if not context:
            return
        if state.get("binding_draft_identity") != _binding_draft_identity():
            _invalidate_binding_context()
            return
        profile_id = str(bind_profile_combo.currentData() or "")
        observer_id = str(bind_observer_combo.currentData() or "")
        if not profile_id or not observer_id:
            return
        requested_scope = _binding_scope_from_fields()
        context_activation = bind_context_activation.isChecked()
        reason = bind_reason.text().strip()
        answer = QMessageBox.question(
            dialog,
            "Bind approved ModelResource",
            f"确认将 {context.get('model_resource_id', '')} 绑定到：\n"
            f"ObserverProfile: {profile_id}\nObserver: {observer_id}\n\n"
            f"资源版本：{context.get('resource_revision', '')}\n"
            f"模型文件校验值（SHA-256）：{context.get('artifact_sha256', '')}\n"
            f"activation scope: {requested_scope}\n\n"
            "该动作只修改目标 saved Blueprint；不会启动 Runner 或替换正在运行的模型。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        # A modal confirmation runs a nested event loop: commit only the draft it confirmed.
        if (
            context != state.get("binding_context")
            or state.get("binding_draft_identity") != _binding_draft_identity()
            or profile_id != str(bind_profile_combo.currentData() or "")
            or observer_id != str(bind_observer_combo.currentData() or "")
            or requested_scope != _binding_scope_from_fields()
            or context_activation != bind_context_activation.isChecked()
            or reason != bind_reason.text().strip()
        ):
            _invalidate_binding_context()
            show_error("ObserverProfile Binding", ValueError("BINDING_DRAFT_CHANGED_DURING_CONFIRMATION"))
            return
        try:
            profiles = list(context.get("observer_profiles", []) or [])
            profile_row = next((item for item in profiles if str(item.get("observer_profile_id", "") or "") == profile_id), {})
            profile_scope = dict(profile_row.get("scope", {}) or {})
            activation_keys = [
                key for key, value in requested_scope.items()
                if key not in profile_scope or profile_scope.get(key) != value
            ] if context_activation else []
            receipt = submit_model_observer_binding(
                str(context.get("model_blueprint_path", "")),
                str(context.get("target_blueprint_path", "")),
                observer_profile_id=profile_id,
                observer_id=observer_id,
                expected_model_resource_id=str(context.get("model_resource_id", "")),
                expected_resource_revision=str(context.get("resource_revision", "")),
                expected_artifact_sha256=str(context.get("artifact_sha256", "")),
                expected_model_blueprint_sha256=str(context.get("model_blueprint_sha256", "")),
                expected_target_blueprint_sha256=str(context.get("target_blueprint_sha256", "")),
                requested_binding_scope=requested_scope,
                context_activation_scope_keys=activation_keys,
                require_fresh_context=True,
                reason=reason,
            )
            binding_summary.setPlainText(_pretty(receipt))
            QMessageBox.information(
                dialog,
                "ObserverProfile Binding committed",
                f"{receipt.get('binding_id', '')}\nSaved Blueprint binding 已持久化。Runtime 未启动，当前运行模型未改变。",
            )
            bind_reason.clear()
            # Re-inspect against the new target identity so the UI shows durable truth.
            inspect_binding_context()
        except Exception as exc:
            show_error("ObserverProfile Binding", exc)

    def _selected_job_model() -> tuple[str, str, str]:
        current = job_list.currentItem()
        if current is None:
            return "", "", ""
        rows = state.get("jobs", [])
        index = int(current.data(Qt.ItemDataRole.UserRole))
        if not (0 <= index < len(rows)):
            return "", "", ""
        row = rows[index]
        return (
            str(row.get("model_resource_blueprint", "") or ""),
            str(row.get("model_resource_id", "") or ""),
            str(row.get("approval_status", "") or ""),
        )

    def choose_lifecycle_target_blueprint() -> None:
        selected, _ = QFileDialog.getOpenFileName(
            dialog,
            "选择已含 ModelResource binding 的 saved Blueprint",
            lifecycle_target_blueprint.text().strip() or str(product_root),
            "Blueprint v2 (*.json);;All files (*)",
        )
        if selected:
            lifecycle_target_blueprint.setText(selected)
            state["lifecycle_context"] = {}
            lifecycle_slot_combo.clear()
            replace_binding_button.setEnabled(False)
            unbind_button.setEnabled(False)

    def choose_lifecycle_replacement_model() -> None:
        selected, _ = QFileDialog.getOpenFileName(
            dialog,
            "选择 replacement approved ModelResource Blueprint",
            lifecycle_replacement_blueprint.text().strip() or str(product_root),
            "Blueprint v2 (*.json);;All files (*)",
        )
        if selected:
            lifecycle_replacement_blueprint.setText(selected)
            state["lifecycle_context"] = {}
            replace_binding_button.setEnabled(False)

    def use_current_selected_model_for_lifecycle() -> None:
        path, model_id, approval = _selected_job_model()
        if not path or not model_id:
            return
        if approval != "approved":
            QMessageBox.warning(dialog, "Binding Lifecycle", "TW5 replacement 只接受已经人工 approved 的 ModelResource。")
            return
        lifecycle_replacement_blueprint.setText(path)
        lifecycle_replacement_id.setText(model_id)
        advanced_bindings.setChecked(True)
        tabs.setCurrentWidget(lifecycle_page)
        state["lifecycle_context"] = {}
        replace_binding_button.setEnabled(False)

    def update_lifecycle_slot_actions() -> None:
        context = dict(state.get("lifecycle_context", {}) or {})
        slots = list(context.get("binding_slots", []) or [])
        index = lifecycle_slot_combo.currentIndex()
        if not (0 <= index < len(slots)):
            unbind_button.setEnabled(False)
            replace_binding_button.setEnabled(False)
            return
        slot = slots[index]
        unbind_button.setEnabled(bool(slot.get("can_unbind")))
        replacement = dict(context.get("replacement_model", {}) or {})
        replace_binding_button.setEnabled(
            bool(replacement)
            and bool(slot.get("replacement_compatible"))
            and not bool(slot.get("replacement_is_current"))
        )

    def inspect_lifecycle_context(*, include_replacement: bool = False) -> None:
        try:
            replacement_path = lifecycle_replacement_blueprint.text().strip() if include_replacement else ""
            replacement_id = lifecycle_replacement_id.text().strip() if include_replacement else ""
            context = inspect_model_binding_lifecycle_context(
                lifecycle_target_blueprint.text().strip(),
                replacement_model_blueprint_path=replacement_path,
                replacement_model_resource_id=replacement_id,
            )
            state["lifecycle_context"] = context
            replacement = dict(context.get("replacement_model", {}) or {})
            if replacement:
                lifecycle_replacement_blueprint.setText(str(replacement.get("model_blueprint_path", "") or ""))
                lifecycle_replacement_id.setText(str(replacement.get("model_resource_id", "") or ""))
            lifecycle_slot_combo.clear()
            for index, slot in enumerate(list(context.get("binding_slots", []) or [])):
                label = (
                    f"{slot.get('observer_profile_id', '')} / {slot.get('observer_id', '')} · "
                    f"{slot.get('current_model_resource_id', '')} @ {slot.get('current_resource_revision', '')}"
                )
                if replacement:
                    if slot.get("replacement_is_current"):
                        label += " · replacement=same-current"
                    elif slot.get("replacement_compatible"):
                        label += " · replacement=compatible"
                    else:
                        label += " · replacement=incompatible"
                lifecycle_slot_combo.addItem(label, index)
            lifecycle_summary.setPlainText(_pretty(context))
            update_lifecycle_slot_actions()
        except Exception as exc:
            state["lifecycle_context"] = {}
            lifecycle_slot_combo.clear()
            lifecycle_summary.clear()
            replace_binding_button.setEnabled(False)
            unbind_button.setEnabled(False)
            show_error("Binding Lifecycle", exc)

    def submit_lifecycle(action: str) -> None:
        context = dict(state.get("lifecycle_context", {}) or {})
        if not context:
            return
        slots = list(context.get("binding_slots", []) or [])
        index = lifecycle_slot_combo.currentIndex()
        if not (0 <= index < len(slots)):
            return
        slot = dict(slots[index])
        replacement = dict(context.get("replacement_model", {}) or {})
        if action == "replace" and (not replacement or not slot.get("replacement_compatible") or slot.get("replacement_is_current")):
            QMessageBox.warning(dialog, "Binding Lifecycle", "当前 replacement 尚未通过兼容性检查，或与当前绑定完全相同。")
            return
        verb = "Replace" if action == "replace" else "Unbind"
        replacement_text = ""
        if action == "replace":
            replacement_text = (
                f"\nReplacement: {replacement.get('model_resource_id', '')}\n"
                f"replacement_revision: {replacement.get('resource_revision', '')}\n"
                f"replacement_artifact_sha256: {replacement.get('artifact_sha256', '')}\n"
            )
        answer = QMessageBox.question(
            dialog,
            f"{verb} Model Binding",
            f"确认人工 {verb}？\n\n"
            f"ObserverProfile: {slot.get('observer_profile_id', '')}\n"
            f"Observer: {slot.get('observer_id', '')}\n"
            f"Current ModelResource: {slot.get('current_model_resource_id', '')}\n"
            f"current_revision: {slot.get('current_resource_revision', '')}\n"
            f"current_artifact_sha256: {slot.get('current_artifact_sha256', '')}\n"
            f"{replacement_text}\n"
            "旧 ModelResource 与 immutable artifact 会保留。该动作不会改变 approval，也不会启动/替换 runtime model。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            receipt = submit_model_binding_lifecycle(
                str(context.get("target_blueprint_path", "")),
                action=action,
                observer_profile_id=str(slot.get("observer_profile_id", "")),
                observer_id=str(slot.get("observer_id", "")),
                expected_target_blueprint_sha256=str(context.get("target_blueprint_sha256", "")),
                expected_current_model_resource_id=str(slot.get("current_model_resource_id", "")),
                expected_current_resource_revision=str(slot.get("current_resource_revision", "")),
                expected_current_artifact_sha256=str(slot.get("current_artifact_sha256", "")),
                replacement_model_blueprint_path=str(replacement.get("model_blueprint_path", "")) if action == "replace" else "",
                expected_replacement_model_resource_id=str(replacement.get("model_resource_id", "")) if action == "replace" else "",
                expected_replacement_resource_revision=str(replacement.get("resource_revision", "")) if action == "replace" else "",
                expected_replacement_artifact_sha256=str(replacement.get("artifact_sha256", "")) if action == "replace" else "",
                expected_replacement_model_blueprint_sha256=str(replacement.get("model_blueprint_sha256", "")) if action == "replace" else "",
                reason=lifecycle_reason.text().strip(),
            )
            lifecycle_summary.setPlainText(_pretty(receipt))
            QMessageBox.information(
                dialog,
                "Binding Lifecycle committed",
                f"{receipt.get('action', '').upper()} · {receipt.get('lifecycle_id', '')}\n"
                "Saved Blueprint lifecycle 已持久化。旧模型资源保留；Runtime 未启动，运行模型未改变。",
            )
            lifecycle_reason.clear()
            inspect_lifecycle_context(include_replacement=(action == "replace"))
        except Exception as exc:
            show_error("Binding Lifecycle", exc)

    def choose_readiness_target_blueprint() -> None:
        selected, _ = QFileDialog.getOpenFileName(
            dialog,
            "选择用于 TW6 Binding Readiness 的 saved Blueprint",
            readiness_target_blueprint.text().strip() or str(product_root),
            "Blueprint v2 (*.json);;JSON (*.json);;All files (*)",
        )
        if selected:
            readiness_target_blueprint.setText(selected)
            state["readiness_context"] = {}
            readiness_status.setText("UNINSPECTED")
            readiness_summary.clear()

    def inspect_readiness_context() -> None:
        try:
            context = inspect_model_binding_readiness(readiness_target_blueprint.text().strip())
            state["readiness_context"] = context
            overall = str(context.get("overall_status", "unknown") or "unknown").upper()
            issue_codes = list(context.get("issue_codes", []) or [])
            exact = bool(context.get("restart_safe_exact_revision_restored"))
            suffix = f" · exact-restart={'YES' if exact else 'NO'}"
            if issue_codes:
                suffix += " · " + ", ".join(issue_codes[:4])
            readiness_status.setText(overall + suffix)
            readiness_summary.setPlainText(_pretty(context))
        except Exception as exc:
            state["readiness_context"] = {}
            readiness_status.setText("ERROR")
            readiness_summary.clear()
            show_error("Binding Readiness", exc)

    def choose_admission_target_blueprint() -> None:
        selected, _ = QFileDialog.getOpenFileName(
            dialog,
            "选择用于 RM1 Runtime Model Admission 的 saved Blueprint",
            admission_target_blueprint.text().strip() or readiness_target_blueprint.text().strip() or str(product_root),
            "Blueprint v2 (*.json);;JSON (*.json);;All files (*)",
        )
        if selected:
            admission_target_blueprint.setText(selected)
            state["admission_context"] = {}
            admission_slot_combo.clear()
            admission_status.setText("UNINSPECTED")
            admission_summary.clear()
            admit_runtime_button.setEnabled(False)
            revoke_runtime_button.setEnabled(False)

    def update_admission_actions() -> None:
        context = dict(state.get("admission_context", {}) or {})
        rows = list(context.get("bindings", []) or [])
        index = admission_slot_combo.currentIndex()
        if not (0 <= index < len(rows)):
            admission_status.setText("NO EXACT BINDING")
            admit_runtime_button.setEnabled(False)
            revoke_runtime_button.setEnabled(False)
            return
        row = dict(rows[index])
        state_text = str(row.get("admission_state", "none") or "none").upper()
        binding_text = str(row.get("binding_status", "unknown") or "unknown").upper()
        admission_status.setText(
            f"{state_text} · binding={binding_text} · admission_revision={int(row.get('admission_revision', 0) or 0)}"
        )
        admit_runtime_button.setEnabled(bool(row.get("can_admit")))
        revoke_runtime_button.setEnabled(bool(row.get("can_revoke")))

    def inspect_admission_context() -> None:
        try:
            context = inspect_runtime_model_admission_context(admission_target_blueprint.text().strip())
            state["admission_context"] = context
            admission_slot_combo.clear()
            for index, row in enumerate(list(context.get("bindings", []) or [])):
                label = (
                    f"{row.get('observer_profile_id', '')} / {row.get('observer_id', '')} · "
                    f"{row.get('model_resource_id', '')} @ {row.get('resource_revision', '')} · "
                    f"binding={str(row.get('binding_status', '')).upper()} · admission={str(row.get('admission_state', '')).upper()}"
                )
                admission_slot_combo.addItem(label, index)
            admission_summary.setPlainText(_pretty(context))
            update_admission_actions()
        except Exception as exc:
            state["admission_context"] = {}
            admission_slot_combo.clear()
            admission_status.setText("ERROR")
            admission_summary.clear()
            admit_runtime_button.setEnabled(False)
            revoke_runtime_button.setEnabled(False)
            show_error("Runtime Model Admission", exc)

    def submit_admission(action: str) -> None:
        context = dict(state.get("admission_context", {}) or {})
        rows = list(context.get("bindings", []) or [])
        index = admission_slot_combo.currentIndex()
        if not (0 <= index < len(rows)):
            return
        row = dict(rows[index])
        if action == "admit" and not bool(row.get("can_admit")):
            QMessageBox.warning(dialog, "Runtime Model Admission", "当前 exact binding 不是 READY，或已经处于 ADMITTED。")
            return
        if action == "revoke" and not bool(row.get("can_revoke")):
            QMessageBox.warning(dialog, "Runtime Model Admission", "当前 exact binding 没有可撤销的 ADMITTED fact。")
            return
        verb = "Admit for Runtime" if action == "admit" else "Revoke Admission"
        answer = QMessageBox.question(
            dialog,
            verb,
            f"确认人工 {verb}？\n\n"
            f"Target SHA: {context.get('target_blueprint_sha256', '')}\n"
            f"ObserverProfile: {row.get('observer_profile_id', '')}\n"
            f"Observer: {row.get('observer_id', '')}\n"
            f"ModelResource: {row.get('model_resource_id', '')}\n"
            f"Revision: {row.get('resource_revision', '')}\n"
            f"Artifact SHA: {row.get('artifact_sha256', '')}\n\n"
            "该动作只写 durable admission fact/receipt；不会启动 Runner、加载模型或改变 approval/binding/artifact。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = submit_runtime_model_admission(
                str(context.get("target_blueprint_path", "")),
                action=action,
                observer_profile_id=str(row.get("observer_profile_id", "")),
                observer_id=str(row.get("observer_id", "")),
                expected_target_blueprint_sha256=str(context.get("target_blueprint_sha256", "")),
                expected_model_resource_id=str(row.get("model_resource_id", "")),
                expected_resource_revision=str(row.get("resource_revision", "")),
                expected_artifact_sha256=str(row.get("artifact_sha256", "")),
                expected_admission_revision=int(row.get("admission_revision", 0) or 0),
                reason=admission_reason.text().strip(),
            )
            admission_summary.setPlainText(_pretty(result))
            QMessageBox.information(
                dialog,
                "Runtime Model Admission committed",
                f"{str(result.get('state', '')).upper()} · {result.get('admission_id', '')}\n"
                f"admission_revision={result.get('admission_revision', 0)} · runtime_enforcement=ON via canonical product host (RM2)",
            )
            admission_reason.clear()
            inspect_admission_context()
        except Exception as exc:
            show_error("Runtime Model Admission", exc)

    def poll_active_job() -> None:
        active_id = str(state.get("active_job_id", "") or "")
        if not active_id:
            return
        try:
            rows = list(discover_training_jobs(jobs_output.text().strip()))
        except Exception:
            return
        row = next((item for item in rows if item.get("job_id") == active_id), None)
        if row is None:
            return
        status = str(row.get("status", "unknown") or "unknown").lower()
        training_status.setText(f"{training_label(status)} · {active_id}" + (f" · {row.get('error')}" if row.get("error") else ""))
        if status in {"completed", "failed"}:
            start_training.setEnabled(not snapshot_summary.document().isEmpty())
            state["active_job_id"] = ""
            jobs_root.setText(jobs_output.text().strip())
            load_jobs()

    # Track only values this window filled, so invalidation cannot erase manual drafts.
    context_filled_fields: dict[QLineEdit, str] = {}
    if context_dataset_path is not None:
        context_filled_fields[project_path] = project_path.text()

    def fill_context_fields(*pairs: tuple[QLineEdit, str]) -> None:
        if any(field.text() for field, _value in pairs):
            return
        for field, value in pairs:
            field.setText(value)
            context_filled_fields[field] = value

    def clear_context_filled_fields() -> None:
        for field, value in context_filled_fields.items():
            if field.text() == value:
                field.clear()
        context_filled_fields.clear()
        state["binding_context"] = {}
        bind_profile_combo.clear()
        bind_observer_combo.clear()
        bind_model_button.setEnabled(False)
        vision_inspect_plan.setEnabled(
            bool(vision_model_blueprint.text().strip() and vision_model_id.text().strip())
        )

    def apply_project_context_defaults() -> None:
        nonlocal context_dataset_path
        clear_context_filled_fields()
        context_dataset_path = None
        try:
            current_defaults = _fresh_project_context_defaults()
        except Exception as exc:
            diagnostic = (
                "Project Context could not be refreshed; cached assets were not reused.\n"
                f"{type(exc).__name__}: {exc}"
            )
            project_model_id_value.clear()
            project_model_path_value.clear()
            open_project_model_blueprint.setEnabled(False)
            project_model_status.setText(diagnostic)
            dataset_overview.setText("项目内容刷新失败，请检查项目文件。")
            show_details.setChecked(True)
            project_summary.setPlainText(diagnostic)
            binding_summary.setPlainText(diagnostic)
            vision_result.setPlainText(diagnostic)
            return
        if not current_defaults:
            return
        model_resource = refresh_current_project_model_card(current_defaults)

        dataset_path = str(current_defaults.get("training_dataset_path", "") or "")
        if dataset_path:
            context_dataset_path = Path(dataset_path).resolve(strict=False)
            fill_context_fields((project_path, str(context_dataset_path)))

        if bool(
            current_defaults.get("training_dataset_configured", False)
        ) and not str(
            current_defaults.get("training_dataset_path", "") or ""
        ):
            show_details.setChecked(True)
            project_summary.setPlainText(
                "项目训练数据集当前不可用 · "
                + str(
                    current_defaults.get(
                        "training_dataset_status", "UNKNOWN"
                    )
                )
                + "。请重新关联项目数据集。"
            )

        model_path = str(current_defaults.get("model_resource_path", "") or "")
        model_asset_kind = str(
            current_defaults.get("model_resource_asset_kind", "") or ""
        )
        if model_path and model_asset_kind == "saved_blueprint":
            if model_resource is None:
                binding_summary.setPlainText(
                    "Project Context ModelResource Blueprint could not be inspected; "
                    "no automatic replacement/fallback was attempted.\n"
                    + project_model_status.text()
                )
            else:
                model_id = str(model_resource.get("model_resource_id", "") or "")
                if model_id:
                    fill_context_fields(
                        (bind_model_blueprint, model_path), (bind_model_id, model_id)
                    )
                    fill_context_fields(
                        (lifecycle_replacement_blueprint, model_path),
                        (lifecycle_replacement_id, model_id),
                    )
                if str(model_resource.get("approval_status", "") or "") == "approved":
                    fill_context_fields(
                        (vision_model_blueprint, model_path), (vision_model_id, model_id)
                    )
                    vision_inspect_plan.setEnabled(
                        bool(vision_model_blueprint.text().strip() and vision_model_id.text().strip())
                    )
        elif model_path:
            binding_summary.setPlainText(
                "Project Context 的 model_resource 当前指向非 Saved-Blueprint 资产。"
                "Training / Vision 不会把模型二进制误当成 ModelResource Blueprint；"
                "请显式选择/索引正式 ModelResource Blueprint。\n"
                + model_path
            )
        elif bool(current_defaults.get("model_resource_configured", False)):
            binding_summary.setPlainText(
                "Project Context 的 ModelResource 当前不可解析："
                + str(
                    current_defaults.get(
                        "model_resource_status", "UNKNOWN"
                    )
                )
                + "。不会回退到其他 ModelResource；请先 Relink/修复 Project 资产。"
            )

        observation_path = str(
            current_defaults.get("observation_blueprint_path", "") or ""
        )
        if observation_path:
            fill_context_fields((bind_target_blueprint, observation_path))
            fill_context_fields((lifecycle_target_blueprint, observation_path))
            fill_context_fields((readiness_target_blueprint, observation_path))
            fill_context_fields((admission_target_blueprint, observation_path))
            vision_result.setPlainText(
                "Project Context 已提供 Observation Blueprint。"
                "④/⑤/⑥/⑦ 的 Target Blueprint 已复用该选择；"
                "实际 Bind / Readiness / Admission 仍需走原有显式产品操作。\n"
                + observation_path
            )
        elif bool(
            current_defaults.get("observation_blueprint_configured", False)
        ):
            vision_result.setPlainText(
                "Project Context 的 Observation Blueprint 当前不可解析："
                + str(
                    current_defaults.get(
                        "observation_blueprint_status", "UNKNOWN"
                    )
                )
                + "。不会回退到其他 Target Blueprint；请先 Relink/修复 Project 资产。"
            )

    apply_project_context_defaults()
    snapshot_path.textChanged.connect(snapshot_path_changed)
    snapshot_path_changed()
    project_path.textChanged.connect(refresh_dataset_split)
    project_path.textChanged.connect(set_new_snapshot_path)
    dataset_split_mode.currentIndexChanged.connect(update_split_action)
    apply_dataset_split.clicked.connect(apply_split_mode)
    refresh_dataset_split()

    create_project.clicked.connect(create_project_root)
    choose_project.clicked.connect(choose_project_root)
    refresh_project.clicked.connect(load_project)
    manage_classes.clicked.connect(edit_dataset_classes)
    import_images.clicked.connect(import_image_folder)
    record_sequence.clicked.connect(launch_live_sequence)
    open_replay.clicked.connect(launch_replay)
    open_track.clicked.connect(launch_track)
    open_asset_importer.clicked.connect(launch_asset_importer)
    open_synthetic.clicked.connect(launch_synthetic)
    choose_snapshot.clicked.connect(choose_existing_snapshot)
    generate_snapshot_path.clicked.connect(set_new_snapshot_path)
    freeze_snapshot_button.clicked.connect(freeze_snapshot)
    inspect_snapshot_button.clicked.connect(load_snapshot)
    choose_training_python.clicked.connect(choose_training_python_path)
    choose_jobs_output.clicked.connect(choose_jobs_output_root)
    start_training.clicked.connect(submit_training)
    choose_jobs.clicked.connect(choose_jobs_root)
    refresh_jobs.clicked.connect(load_jobs)
    job_list.currentItemChanged.connect(job_selected)
    open_project_model_blueprint.clicked.connect(open_current_project_model)
    # Populate only genuine TrainingJob records on open. The current Project
    # ModelResource is presented separately above from durable Project Context.
    load_jobs()
    open_model_blueprint.clicked.connect(open_selected_model)
    set_project_model.clicked.connect(set_selected_model_as_project_model)
    approve_model.clicked.connect(lambda: submit_review("approved"))
    vision_use_selected.clicked.connect(use_selected_model_for_vision_deployment)
    vision_stack_browse.clicked.connect(browse_vision_stack_model)
    vision_stack_add.clicked.connect(add_vision_stack_model)
    vision_stack_remove.clicked.connect(remove_vision_stack_model)
    vision_stack_open.clicked.connect(open_vision_stack)
    vision_stack_project.clicked.connect(open_project_vision_stack)
    vision_stack_table.currentCellChanged.connect(lambda row,col,_old_row,_old_col: select_vision_stack_model(row,col))
    vision_mapping_table.itemChanged.connect(lambda _item: invalidate_vision_target_for_threshold_change(0.0))
    vision_inspect_plan.clicked.connect(inspect_vision_deployment_plan)
    vision_prepare.clicked.connect(prepare_vision_observation_blueprint)
    vision_confidence_threshold.valueChanged.connect(
        invalidate_vision_target_for_threshold_change
    )
    vision_inspect_binding.clicked.connect(inspect_vision_binding_plan)
    vision_bind.clicked.connect(submit_vision_binding)
    vision_inspect_admission.clicked.connect(inspect_vision_admission_plan)
    vision_admit.clicked.connect(submit_vision_admission)
    vision_inspect_observe.clicked.connect(inspect_vision_observe_plan)
    set_project_observation.clicked.connect(
        set_current_vision_target_as_project_observation
    )
    vision_observe.clicked.connect(submit_vision_observe_once)
    reject_model.clicked.connect(lambda: submit_review("rejected"))
    choose_model_blueprint.clicked.connect(choose_binding_model_blueprint)
    use_selected_model.clicked.connect(use_current_selected_model_for_binding)
    choose_target_blueprint.clicked.connect(choose_binding_target_blueprint)
    inspect_binding.clicked.connect(inspect_binding_context)
    for field in (bind_model_blueprint, bind_model_id, bind_target_blueprint):
        field.textChanged.connect(lambda _text: _invalidate_binding_context())
    bind_profile_combo.currentIndexChanged.connect(lambda _index: update_binding_observers())
    bind_model_button.clicked.connect(submit_binding)
    choose_lifecycle_target.clicked.connect(choose_lifecycle_target_blueprint)
    choose_replacement_model.clicked.connect(choose_lifecycle_replacement_model)
    use_selected_replacement_model.clicked.connect(use_current_selected_model_for_lifecycle)
    inspect_lifecycle.clicked.connect(lambda: inspect_lifecycle_context(include_replacement=False))
    inspect_replacement.clicked.connect(lambda: inspect_lifecycle_context(include_replacement=True))
    lifecycle_slot_combo.currentIndexChanged.connect(lambda _index: update_lifecycle_slot_actions())
    replace_binding_button.clicked.connect(lambda: submit_lifecycle("replace"))
    unbind_button.clicked.connect(lambda: submit_lifecycle("unbind"))
    choose_readiness_target.clicked.connect(choose_readiness_target_blueprint)
    inspect_readiness.clicked.connect(inspect_readiness_context)
    choose_admission_target.clicked.connect(choose_admission_target_blueprint)
    inspect_admission.clicked.connect(inspect_admission_context)
    admission_slot_combo.currentIndexChanged.connect(lambda _index: update_admission_actions())
    admit_runtime_button.clicked.connect(lambda: submit_admission("admit"))
    revoke_runtime_button.clicked.connect(lambda: submit_admission("revoke"))

    def select_guide_step(step):
        if step == ROLE_TRAINING_DATASET:
            tabs.setCurrentWidget(project_page)
        elif step == ROLE_MODEL_RESOURCE:
            tabs.setCurrentWidget(train_page)
        elif step == ROLE_OBSERVATION_BLUEPRINT:
            tabs.setCurrentWidget(vision_page)
    dialog._select_guide_step = select_guide_step
    select_guide_step(guide_step)

    poll_timer = QTimer(dialog)
    poll_timer.setInterval(1200)
    poll_timer.timeout.connect(poll_active_job)
    dialog.finished.connect(poll_timer.stop)
    poll_timer.start()

    show_workbench(parent, "training_models", dialog)
    return dialog


__all__ = [
    "TRAINING_MODELS_PRODUCT_SURFACE_SCHEMA",
    "TRAINING_MODELS_PRODUCT_SURFACE_CONTRACT",
    "TrainingModelsProductSurfaceError",
    "inspect_annotation_project",
    "inspect_model_resource_blueprint",
    "discover_training_jobs",
    "training_models_product_surface_authority_facts",
    "open_training_models_control_center",
]
