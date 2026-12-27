"""Exact saved-source admission through real Qt documents and the product host.

All models, pixels, facts and edits below belong to isolated test projects.
No real model, Capture provider, input backend or user admission is changed.
"""
from hashlib import sha256
import json
from pathlib import Path

import pytest

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.approved_model_runtime_product import ApprovedModelRuntimeError
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_READONLY_LIVE_PERCEPTION,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.runtime_model_admission_product import inspect_runtime_model_admission_context
from automation_studio.vision_model_deployment_admission_product import submit_vision_model_admissions
from tests.test_multi_yolo_deployment import authored, bind, execute_stack
from tests.test_subblueprint_product_authoring_qt import editor


def open_admitted(editor, tmp_path):
    window, app, module, _, errors = editor
    path, _ = authored(tmp_path / 'models', 2)
    bind(path)
    submit_vision_model_admissions(path, human_confirmed=True)
    document = window.load_project(path, replace_active=True, quiet=True)
    app.processEvents()
    assert document is window.active_document and not document.dirty
    assert not errors
    return window, app, path


def fact_bytes(path):
    context = inspect_runtime_model_admission_context(path)
    return {Path(row['fact_path']): Path(row['fact_path']).read_bytes()
            for row in context['bindings']}


@pytest.mark.parametrize("approved", [False, True])
def test_current_workbench_rm1_requires_saved_document_and_explicit_admit(editor, tmp_path, monkeypatch, approved):
    from PySide6.QtWidgets import QComboBox, QDialog, QPlainTextEdit, QPushButton
    from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2

    window, app, _, _, errors = editor
    path, _ = authored(tmp_path / "local-rm1", 1)
    bind(path)
    if not approved:
        project = load_blueprint_v2(path)
        next(r for r in project.resources if r.resource_type == "model_resource").value["approval_status"] = "draft"
        save_blueprint_v2(project, path)
    document = window.load_project(path, replace_active=True, quiet=True)
    context = inspect_runtime_model_admission_context(path)
    fact_path = Path(context["bindings"][0]["fact_path"])
    document.dirty = True
    window.open_runtime_model_admission()
    assert errors and "保存" in errors[-1][-1] and not fact_path.exists()
    document.dirty = False
    errors.clear()

    def inspect_dialog(dialog):
        assert dialog.objectName() == "workbenchRuntimeModelAdmission"
        text = dialog.findChild(QPlainTextEdit).toPlainText()
        assert f"蓝图文件：{path}" in text
        assert f"蓝图文件 SHA-256：{sha256(path.read_bytes()).hexdigest()}" in text
        assert ("已批准 · 绑定就绪" if approved else "草稿 · 绑定受阻") in text
        assert dialog.findChild(QComboBox, "workbenchAdmissionSlot").count() == 1
        button = dialog.findChild(QPushButton, "workbenchAdmitModel")
        assert button.isEnabled() is approved
        assert not fact_path.exists()
        button.click()
        assert fact_path.exists() is approved
        if approved:
            assert "已放行" in dialog.findChild(QPlainTextEdit).toPlainText()
            assert not button.isEnabled()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", inspect_dialog)
    if approved:
        from automation_studio.product_run_viewmodel import ProductRunViewProjector
        from automation_studio.ui_qt.documents.models import RunDocumentBinding
        projector = ProductRunViewProjector(run_id="run_rm1_test", source_blueprint_path=str(path))
        code = "MODEL_RUNTIME_ADMISSION_REQUIRED"
        projector.record_terminal(
            lifecycle_state="FAILED", terminal_reason="product_run_materialization_failed",
            runner_status="NOT_STARTED",
            receipt_summary={"phase": "materialization", "error": code,
                             "failure_provenance": {"error_code": code, "typed_error_code": True}},
        )
        binding = RunDocumentBinding(document.document_id, window.project.name, path, window.canvas, 0)
        window._show_terminal_run_diagnostics(projector.store.snapshot(), binding, error_code=code)
        notice = window.final_workbench_shell.run_failure_notice
        assert not notice.model_admission_button.isHidden()
        notice.model_admission_button.click()
    else:
        window.open_runtime_model_admission()
    assert not errors
    assert inspect_runtime_model_admission_context(path)["admitted_binding_count"] == int(approved)


def test_workbench_temporal_profile_form_and_raw_roundtrip(editor, tmp_path):
    from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
    from PySide6.QtWidgets import QDoubleSpinBox

    window, _, _, _, errors = editor
    path, _ = authored(tmp_path / "temporal-form", 1)
    project = load_blueprint_v2(path)
    node = next(n for n in project.nodes if n.spec == "orchestrator.scene_state_source")
    node.params["temporal_scene_profile"] = {"enabled": True, "loss_tolerance_frames": 4}
    save_blueprint_v2(project, path)
    window.load_project(path, replace_active=True, quiet=True)
    node = next(n for n in window.project.nodes if n.id == node.id)
    details = window.details
    details.show_node(node, window.registry.get(node.spec), window.project.resources, window.project.nodes,
                      window.project.edges)
    _, widget = details._param_widgets["temporal_scene_profile"]
    association = widget.findChild(QDoubleSpinBox, "association_distance_px")
    association.setValue(260.0)
    value = json.loads(widget.raw.toPlainText())
    assert value["association_distance_px"] == 260.0 and value["loss_tolerance_frames"] == 4
    widget.setCurrentIndex(1)
    value.update(max_retained_age_ms=3000, replacement_distance_px=550.0)
    widget.raw.setPlainText(json.dumps(value))
    widget.setCurrentIndex(0)
    assert widget.controls["max_retained_age_ms"].value() == 3000
    details._emit_apply_node_update()
    assert window.active_document.dirty and not errors
    window.save_project()
    reopened = load_blueprint_v2(path)
    assert next(n for n in reopened.nodes if n.id == node.id).params["temporal_scene_profile"] == value


def ticket_source(path):
    service = CanonicalApplicationRunService()
    request = CanonicalApplicationRunRequest(
        project_path=path, execution_mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION)
    ticket = service.reserve(request)
    assert not ticket.request.operator_confirmed_real_input
    assert Path(ticket.source_blueprint_path) == Path(path).resolve()
    assert Path(ticket.request.project_path) == Path(path).resolve()
    service.abort_reservation(ticket, reason='isolated identity inspection; no execution')
    return Path(ticket.source_blueprint_path)


def trace_materialization(monkeypatch):
    import automation_studio.approved_model_runtime_product as owner
    import automation_studio.read_only_perception_product as host
    original = owner.materialize_approved_model_runtime
    rows = []

    def traced(*args, **kwargs):
        path = Path(kwargs['source_blueprint_path']).resolve()
        context = inspect_runtime_model_admission_context(path)
        rows.append((path, sha256(path.read_bytes()).hexdigest(), context))
        return original(*args, **kwargs)

    monkeypatch.setattr(host, 'materialize_approved_model_runtime', traced)
    return rows


def rejected_before_runner(tmp_path, source, monkeypatch):
    import automation_studio.approved_model_runtime_product as owner
    import automation_studio.blueprint_runtime_product as host
    entered = []

    def forbidden(*args, **kwargs):
        entered.append(True)
        raise AssertionError('unadmitted source must not reach the Runner')

    monkeypatch.setattr(host, 'run_minimal_runtime_plan', forbidden)
    with pytest.raises(ApprovedModelRuntimeError, match='MODEL_RUNTIME_ADMISSION_REQUIRED') as error:
        execute_stack(tmp_path, source, monkeypatch)
    assert not entered and not owner.PersistentUltralyticsYOLOSession.instances
    return str(error.value)


def test_clean_qt_saved_document_keeps_admitted_path_hash_and_readonly_inference(
        editor, tmp_path, monkeypatch):
    window, app, path = open_admitted(editor, tmp_path)
    before = path.read_bytes()
    facts = fact_bytes(path)
    prepared, cleanup = window._prepare_canonical_product_run_path()
    assert prepared == path.resolve() and cleanup == ''
    assert not window.active_document.dirty and path.read_bytes() == before
    source = ticket_source(prepared)
    compiled = compile_saved_blueprint_product(source)
    assert compiled.source_path == source
    assert compiled.plan.meta['source_blueprint_path'] == str(source)
    traces = trace_materialization(monkeypatch)
    run, sessions, capture = execute_stack(tmp_path, source, monkeypatch)
    assert run.result.ok, run.result.error
    assert traces[0][0] == source and traces[0][1] == sha256(before).hexdigest()
    assert traces[0][2]['admitted_binding_count'] == 2
    assert len(sessions) == 2 and all(session.closed for session in sessions)
    assert capture.closed and capture.captures == 1
    assert all(f.read_bytes() == raw for f, raw in facts.items())
    assert path.read_bytes() == before


def test_unsaved_qt_snapshot_cannot_inherit_another_filename_admission(
        editor, tmp_path, monkeypatch):
    window, app, path = open_admitted(editor, tmp_path)
    before = path.read_bytes()
    facts = fact_bytes(path)
    window.project.nodes[0].position.x += 100
    window._mark_dirty('isolated layout edit')
    app.processEvents()
    prepared, cleanup = window._prepare_canonical_product_run_path()
    try:
        assert prepared.parent == path.parent and prepared != path
        assert '.canonical_run_' in prepared.name and cleanup == str(prepared)
        assert path.read_bytes() == before
        source = ticket_source(prepared)
        traces = trace_materialization(monkeypatch)
        error = rejected_before_runner(tmp_path, source, monkeypatch)
        context = traces[0][2]
        assert context['admitted_binding_count'] == 0
        for row in context['bindings']:
            assert row['admission_state'] == 'none'
            assert not Path(row['fact_path']).exists()
        assert str(source) in error
        assert traces[0][1] in error
        assert context['bindings'][0]['admission_id'] in error
        assert context['bindings'][0]['fact_path'] in error
        assert all(f.read_bytes() == raw for f, raw in facts.items())
    finally:
        # Only the snapshot created by this isolated Qt test is removed.
        prepared.unlink(missing_ok=True)


@pytest.mark.parametrize('change', ['layout', 'execution'])
def test_saved_edit_reports_current_identity_and_prior_admitted_hash_without_regrant(
        editor, tmp_path, monkeypatch, change):
    window, app, path = open_admitted(editor, tmp_path)
    before = path.read_bytes()
    prior_hash = sha256(before).hexdigest()
    facts = fact_bytes(path)
    if change == 'layout':
        window.project.nodes[0].position.x += 123
    else:
        window.project.settings['max_steps'] = window.project.settings.get('max_steps', 100) + 1
    window._mark_dirty('isolated saved edit')
    window.save_project()
    app.processEvents()
    prepared, cleanup = window._prepare_canonical_product_run_path()
    assert prepared == path.resolve() and cleanup == ''
    current_hash = sha256(path.read_bytes()).hexdigest()
    assert current_hash != prior_hash
    traces = trace_materialization(monkeypatch)
    error = rejected_before_runner(tmp_path, ticket_source(prepared), monkeypatch)
    context = traces[0][2]
    assert context['admitted_binding_count'] == 0
    assert len(context['historical_admissions']) == 2
    for text in (str(path), current_hash, prior_hash,
                 context['bindings'][0]['admission_id'], context['bindings'][0]['fact_path']):
        assert text in error
    assert all(f.read_bytes() == raw for f, raw in facts.items())
