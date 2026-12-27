"""Saved training model selection through the Workbench and exact RM1 review."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest
from PySide6.QtWidgets import QComboBox, QDialog, QFileDialog, QPlainTextEdit, QPushButton

from automation_studio.blueprint_v2 import BlueprintV2Project, load_blueprint_v2, save_blueprint_v2, validate_blueprint_v2
from automation_studio.model_resource_registry import MODEL_RESOURCE_SCHEMA
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_model_admission_product import (
    RuntimeModelAdmissionError, inspect_runtime_model_admission_context, submit_runtime_model_admission,
)
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.ui_qt.widgets.guided_resource_editor import GuidedResourceEditor
from tests.support.runtime_model_admission import admit_all_ready_runtime_model_bindings
from tests.test_scene_entity_resources import build_project, card, resource
from tests.test_subblueprint_product_authoring_qt import editor


REGRESSION_META = {"tiers": ("focused",), "area": "runtime_model_admission", "serial": True,
                   "parallel_safe": False, "source_chain": True, "writes": ("tmp_path",)}


def saved_model(root, name, status="approved"):
    job = root / "Assets" / "TrainingJobs" / f"job_{name}"
    path = job / "model_resource" / "model_resource.blueprint_v2.json"
    weight = path.parent / "models" / "best.pt"
    weight.parent.mkdir(parents=True)
    data = f"isolated fixture {name}".encode()
    weight.write_bytes(data)
    digest = sha256(data).hexdigest()
    model = resource(
        f"metadata_{name}", "model_resource", schema=MODEL_RESOURCE_SCHEMA,
        model_resource_id=f"model_resource:{name}", model_role="detector", scope={},
        approval_status=status, approval_source="manual" if status == "approved" else "",
        resource_revision=f"rev-{digest[:16]}", compatible_observer_types=["yolo_detect"],
        artifact_descriptor={"kind": "yolo_local_artifact_v0_1", "path": "models/best.pt", "sha256": digest,
                             "device": "cpu", "class_map": {"0": 0}, "training_job_id": f"job_{name}",
                             "dataset_snapshot_hash": "sha256:" + "f" * 64},
    )
    model.name = f"门检测 · {name}"
    save_blueprint_v2(BlueprintV2Project(name=name, entry_node="", resources=[model]), path)
    (job / "training_job.json").write_text(json.dumps({
        "job_id": f"job_{name}", "class_names": ["door"],
        "metrics": {"metrics/mAP50(B)": .93, "metrics/precision(B)": .9, "metrics/recall(B)": .8},
    }), encoding="utf-8")
    return path, weight, model


def project_model(model, weight, root):
    projected = deepcopy(model)
    projected.value["artifact_descriptor"]["path"] = weight.relative_to(root).as_posix()
    return projected


def admit(path, row):
    return submit_runtime_model_admission(
        path, action="admit", observer_profile_id=row["observer_profile_id"], observer_id=row["observer_id"],
        expected_target_blueprint_sha256=row["target_blueprint_sha256"],
        expected_model_resource_id=row["model_resource_id"], expected_resource_revision=row["resource_revision"],
        expected_artifact_sha256=row["artifact_sha256"], expected_admission_revision=row["admission_revision"],
    )


@pytest.mark.parametrize("status", ["approved", "draft"])
def test_workbench_select_saved_training_model_and_sync_yolo(editor, status):
    window, _, _, parent, errors = editor
    path = parent.with_name("model-target.blueprint_v2.json")
    root = path.parent
    _, old_weight, old = saved_model(root, "old")
    new_path, new_weight, new = saved_model(root, "new", status)
    _, alt_weight, alternate = saved_model(root, "alternate")
    initial = project_model(old, old_weight, root)
    other = project_model(alternate, alt_weight, root)
    yolo = resource("door_yolo", "yolo_model", model_resource_id=initial.value["model_resource_id"],
                    path=initial.value["artifact_descriptor"]["path"], labels=["door"])
    second = resource("spare_yolo", "yolo_model", model_resource_id=initial.value["model_resource_id"],
                      path=initial.value["artifact_descriptor"]["path"], labels=["door"])
    entity = card("forward_door", "door", "yolo", yolo_model=yolo.id, label="door")
    save_blueprint_v2(build_project([entity], [initial, yolo, second, other]), path)
    admit_all_ready_runtime_model_bindings(path)
    window.load_project(path, replace_active=True, quiet=True)
    window._on_resource_selected(initial.id)
    form = window.details._guided_resource_editor
    combo = form.findChild(QComboBox, "localModelResourcePicker")
    index = combo.findData(str(new_path))
    assert index > 0 and combo.isEditable()
    assert all(part in combo.itemText(index) for part in ("door", status, "mAP50 0.930", "P 0.900", "R 0.800", "rev-", "job_new"))
    source_bytes = new_path.read_bytes()
    combo.setCurrentIndex(index)
    form.findChild(QComboBox, "modelResourceDevice").setCurrentText("0")
    form.tabs.setCurrentIndex(1)
    assert json.loads(form.raw_edit.toPlainText())["approval_status"] == status
    form.tabs.setCurrentIndex(0)
    window.details._emit_apply_resource_update()
    assert not errors and window.active_document.dirty
    assert all(resource_id in window.status.currentMessage() for resource_id in (yolo.id, second.id))
    window.undo()
    assert next(item for item in window.project.resources if item.id == yolo.id).value == yolo.value
    window.redo()
    window.save_project()
    assert not errors and not window.active_document.dirty
    saved = load_blueprint_v2(path)
    values = {resource.id: resource.value for resource in saved.resources}
    expected = project_model(new, new_weight, root).value
    expected["artifact_descriptor"]["device"] = "0"
    assert values[initial.id] == expected
    assert next(item for item in saved.resources if item.id == initial.id).name == new.name
    for linked in (yolo, second):
        assert values[linked.id]["model_resource_id"] == expected["model_resource_id"]
        assert values[linked.id]["path"] == expected["artifact_descriptor"]["path"]
        assert values[linked.id]["labels"] == ["door"]
    assert new_path.read_bytes() == source_bytes
    assert validate_blueprint_v2(saved, default_registry(), source_path=path).ok

    [row] = inspect_runtime_model_admission_context(path)["bindings"]
    assert row["observer_id"] == "forward_door"
    assert row["resource_revision"] == expected["resource_revision"]
    assert row["artifact_sha256"] == expected["artifact_descriptor"]["sha256"]
    assert row["approval_status"] == status and row["admission_state"] == "none"
    assert not Path(row["fact_path"]).exists()
    if status == "approved":
        plan = compile_blueprint_v2_to_runtime_plan(saved, default_registry(), source_path=path)
        assert plan.node_map()["observe"].params["compiled_model_bindings"][0]["model_resource_id"] == expected["model_resource_id"]
        assert row["can_admit"]
        window._on_resource_selected(yolo.id)
        choices = window.details.findChild(QComboBox, "yoloModelResourcePicker")
        choices.setCurrentIndex(choices.findData(other.value["model_resource_id"]))
        window.details._emit_apply_resource_update()
        assert not errors
        linked = next(item for item in window.project.resources if item.id == yolo.id)
        assert linked.value["model_resource_id"] == other.value["model_resource_id"]
        assert linked.value["path"] == other.value["artifact_descriptor"]["path"]
    else:
        assert not row["can_admit"]
        assert "MODEL_BINDING_DIAG_MODEL_NOT_APPROVED" in row["binding_issue_codes"]
        with pytest.raises(RuntimeModelAdmissionError, match="RUNTIME_MODEL_ADMISSION_BINDING_NOT_READY"):
            admit(path, row)
        with pytest.raises(ValueError, match="MODEL_RESOURCE_NOT_APPROVED"):
            compile_blueprint_v2_to_runtime_plan(saved, default_registry(), source_path=path)


def test_browse_external_model_keeps_original_weight_location(editor, tmp_path, monkeypatch):
    _, _, _, blueprint, _ = editor
    source, artifact, model = saved_model(tmp_path / "external", "browsed")
    target = blueprint.parent / "separate" / blueprint.name
    form = GuidedResourceEditor("model_resource", "model", {}, project_path=target)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(source), ""))
    form._browse_local_model()
    value, issues = form.candidate_value()
    assert not issues and value["artifact_descriptor"]["path"] == str(artifact)
    assert value["artifact_descriptor"]["sha256"] == model.value["artifact_descriptor"]["sha256"]
    declaration = resource("model", "model_resource", **value)
    yolo = resource("yolo", "yolo_model", model_resource_id=value["model_resource_id"], labels=["door"])
    entity = card("door", "door", "yolo", yolo_model=yolo.id, label="door")
    save_blueprint_v2(build_project([entity], [declaration, yolo]), target)
    [row] = inspect_runtime_model_admission_context(target)["bindings"]
    assert not row["can_admit"] and "MODEL_BINDING_DIAG_ARTIFACT_PATH_INVALID" in row["binding_issue_codes"]


def test_rm1_displays_both_hashes_and_defaults_to_pending_slot(editor, monkeypatch):
    window, _, _, parent, errors = editor
    path = parent.with_name("pending-models.blueprint_v2.json")
    resources, cards = [], []
    for name in ("another_door", "forward_door"):
        _, weight, model = saved_model(path.parent, name)
        model = project_model(model, weight, path.parent)
        yolo = resource(f"yolo_{name}", "yolo_model", model_resource_id=model.value["model_resource_id"], labels=["door"])
        resources.extend((model, yolo))
        cards.append(card(name, "door", "yolo", yolo_model=yolo.id, label="door"))
    save_blueprint_v2(build_project(cards, resources), path)
    window.load_project(path, replace_active=True, quiet=True)
    window.save_project()
    assert not errors and not window.active_document.dirty
    first, pending = inspect_runtime_model_admission_context(path)["bindings"]
    admit(path, first)

    def inspect_dialog(dialog):
        text = dialog.findChild(QPlainTextEdit).toPlainText()
        assert f"蓝图文件：{path}" in text
        assert f"蓝图文件 SHA-256：{sha256(path.read_bytes()).hexdigest()}" in text
        for row in (first, pending):
            for label, key in (("模型权重 SHA-256", "artifact_sha256"), ("模型版本", "resource_revision"),
                               ("模型权重文件", "artifact_path"), ("训练任务", "training_job_id")):
                assert f"{label}：{row[key]}" in text
            assert f"observe / {row['observer_id']} · {row['model_resource_name']}" in text
        assert "已放行" in text and "待放行" in text
        picker = dialog.findChild(QComboBox, "workbenchAdmissionSlot")
        assert picker.currentData()["observer_id"] == pending["observer_id"]
        assert dialog.findChild(QPushButton, "workbenchAdmitModel").isEnabled()
        assert not Path(pending["fact_path"]).exists()
        return QDialog.Rejected

    monkeypatch.setattr(QDialog, "exec", inspect_dialog)
    window.open_runtime_model_admission()
    assert not errors and not Path(pending["fact_path"]).exists()
