"""C-end presentation/geometry and real Qt-Canonical handoff, isolated from Windows I/O."""
from copy import deepcopy
from dataclasses import replace
import time

import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QScrollArea, QWidget

from automation_studio import canonical_application_run_service as canonical
from automation_studio.hierarchical_authoring_compile import BlueprintAuthoringRevision
from automation_studio.product_run_viewmodel import freeze_value
from automation_studio.same_canvas_runtime_projection import describe_debug_outcome, project_critical_failure
from automation_studio.ui_qt.panels.runtime_debug_panel import RuntimeDebugPanel
from tests.test_blueprint_debug_navigation import app, shell, isolated, parse_source, run
from tests.test_runner_failure_attribution import source
from tests.test_s3_physical_text_blueprint import _owner

REGRESSION_META = {'tiers': ('focused',), 'area': 'blueprint_debug_navigation',
    'serial': True, 'parallel_safe': False, 'writes': ('tmp_path',), 'source_chain': True}


@pytest.mark.parametrize('width', [250, 460, 1100])
def test_notice_fits_canvas_and_stays_nonmodal(app, width):
    from automation_studio.ui_qt.widgets.final_workbench_shell import RunFailureNotice
    parent = QWidget()
    parent.resize(width, 480)
    parent.show()
    notice = RunFailureNotice(parent)
    notice.present("运行失败 · 点击目标缺少有效输入",
        "目标端口没有数据连接。请检查上游目标生成节点及数据连接。", can_locate=True)
    app.processEvents()
    assert parent.rect().contains(notice.geometry())
    assert not notice.isWindow() and app.activeModalWidget() is None
    for widget in (notice.message, notice.details_button, notice.locate_button, notice.dismiss_button):
        assert notice.rect().contains(QRect(widget.mapTo(notice, QPoint()), widget.size()))
    parent.resize(300, 480)
    app.processEvents()
    assert parent.rect().contains(notice.geometry())
    parent.close()


def test_error_page_takes_tab_space_and_keeps_raw_diagnostics(app, tmp_path):
    out = run(source(tmp_path), tmp_path)
    raw = "LONG_EXCEPTION_" + "x" * 2500
    receipt = {**out.receipt.to_dict(), "error": raw,
        "failure_provenance": {**out.receipt.failure_provenance, "reason": raw}}
    view = replace(out.view_model, receipt_summary=freeze_value(receipt))
    panel = RuntimeDebugPanel()
    panel.resize(460, 420)
    panel.show_critical_failure(view, source_status="bound")
    panel.show()
    app.processEvents()
    assert panel.tabs.height() > 330
    assert not panel.critical_failure_details.toPlainText()
    panel.focus_run_error()
    detail = panel.critical_failure_details.toPlainText()
    assert raw in detail and out.run_id in detail and "PORT_INPUT_FAILURE" in detail
    assert "run_trace" in detail and "receipt" in detail
    assert panel.critical_failure_details.horizontalScrollBar().maximum() > 0
    assert panel._current_leaf_widget(panel.tabs) is panel.critical_failure_details
    for widget in (panel.failure_repair, panel.task_agenda, panel.skill_review, panel.subblueprint_trace_widget):
        assert panel._focus_in_tabs(panel.tabs, widget)
        assert isinstance(widget.parentWidget().parentWidget(), QScrollArea)
    panel.close()


@pytest.mark.parametrize('mode',['handled','succeeded','fatal','unhandled','cancel','stop'])
def test_flow_and_effect_explanations_follow_formal_receipts(tmp_path,mode):
    path=parse_source(tmp_path,mode)
    out=run(path,tmp_path,mode if mode in {'cancel','stop'} else '')
    before=deepcopy(out.receipt.to_dict());d=describe_debug_outcome(out.view_model)
    assert d['effect']=='实际效果未确认'
    if mode in {'handled','succeeded'}:
        assert d['conclusion']=='流程已正常结束' and '致命运行故障' not in d['conclusion']
        assert not project_critical_failure(out.view_model)['hierarchical_id']
        if mode=='handled': assert '流程已继续' in d['title']
    elif mode=='cancel': assert d['conclusion']=='运行已取消'
    elif mode=='stop': assert d['conclusion']=='运行已停止'
    else: assert d['conclusion']=='运行因未处理故障而终止'
    assert out.receipt.to_dict()==before


@pytest.mark.parametrize('code,title',[
    ('CANONICAL_OCR_REGION_REQUIRED','OCR 缺少识别区域'),
    ('CANONICAL_SUBBLUEPRINT_INSTANCE_REQUIRED_INPUT_UNBOUND','子蓝图必需输入未绑定')])
def test_only_structured_prestart_errors_get_friendly_mapping(tmp_path,code,title):
    out=run(source(tmp_path),tmp_path)
    # Projection unit test; not a claim that an OCR/backend run occurred.
    receipt={**out.receipt.to_dict(),'runner_started':False,'phase':'materialization',
        'failure_provenance':{'error_code':code,'typed_error_code':True}}
    view=replace(out.view_model,receipt_summary=freeze_value(receipt))
    d=describe_debug_outcome(view)
    assert d['title']==title and d['conclusion'].startswith('运行未开始') and not d['location']
    receipt['failure_provenance']={};receipt['error']=code+' at guessed.node'
    view=replace(view,receipt_summary=freeze_value(receipt))
    d=describe_debug_outcome(view)
    assert d['title']=='运行前检查未通过' and not d['location']


def test_real_materialization_refusal_keeps_runner_unstarted(tmp_path):
    from automation_studio.canonical_product_run_service import CanonicalProductRunRequest, run_canonical_product
    from automation_studio.canonical_ocr_product import CanonicalOCRProductAdmissionError
    def refused(*_):
        raise CanonicalOCRProductAdmissionError('CANONICAL_OCR_REGION_REQUIRED','region missing',node_id='not_for_string_parsing')
    out=run_canonical_product(CanonicalProductRunRequest(source(tmp_path)),compiled_service_materializer=refused)
    assert out.result is None and not out.receipt.runner_started
    d=describe_debug_outcome(out.view_model)
    assert d['title']=='OCR 缺少识别区域' and not d['location']
    assert project_critical_failure(out.view_model)['status']!='CONFIRMED'


def test_real_compile_refusal_keeps_location_unresolved(tmp_path):
    from automation_studio.blueprint_v2 import load_blueprint_v2,save_blueprint_v2
    path=source(tmp_path);p=load_blueprint_v2(path);p.nodes[0].spec='invalid.spec';save_blueprint_v2(p,path)
    out=run(path,tmp_path)
    assert out.result is None and not out.receipt.runner_started
    d=describe_debug_outcome(out.view_model)
    assert d['conclusion'].startswith('运行未开始') and not d['location']


def test_reservation_refusal_has_notice_and_existing_error_report(shell, tmp_path, monkeypatch):
    from automation_studio.ui_qt import main_window

    def refuse(_request):
        raise canonical.CanonicalApplicationAdmissionError("APPLICATION_RUN_BUSY", "raw reservation diagnostic")

    monkeypatch.setattr(main_window, "reserve_canonical_application_run", refuse)
    shell.load_project(source(tmp_path))
    shell.run_runtime_plan()
    workbench = shell.final_workbench_shell
    notice = workbench.run_failure_notice
    assert notice.isVisible() and not notice.locate_button.isVisible()
    assert notice.title.text() == "运行未开始" and "另一项运行仍在进行" in notice.message.text()
    assert "raw reservation diagnostic" not in notice.message.text()
    assert not workbench.is_panel_visible("runtime_debug")
    notice.details_button.click()
    assert workbench.is_panel_visible("runtime_debug")
    panel = shell.runtime_debug
    assert panel._current_leaf_widget(panel.tabs) is panel.error_text
    assert "raw reservation diagnostic" in panel.error_text.toPlainText()


def _wait_for_worker(shell, app):
    deadline = time.monotonic() + 10
    while shell._runtime_worker is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.01)
    assert shell._runtime_worker is None


def test_normal_worker_notice_canvas_navigation_and_details_stay_on_same_run(shell, app, tmp_path, monkeypatch):
    owner = _owner(tmp_path)
    monkeypatch.setattr(canonical, "_DEFAULT_APPLICATION_RUN_SERVICE", owner)
    shell._run_output_dir = tmp_path / "output"
    doc = shell.load_project(source(tmp_path))
    doc.dirty = True
    before = deepcopy(doc.project.to_dict())
    workbench = shell.final_workbench_shell
    notice = workbench.run_failure_notice
    debug = shell.runtime_debug
    try:
        shell.run_runtime_plan()
        binding = shell._runtime_document_binding
        _wait_for_worker(shell, app)
        assert doc.project.to_dict() == before
        assert BlueprintAuthoringRevision.capture(doc.project).presentation_fingerprint == binding.authoring_fingerprint
        assert not workbench.is_panel_visible("runtime_debug") and notice.isVisible()
        assert notice.locate_button.isVisible()
        assert "没有数据连接" in notice.message.text()
        assert all(value not in notice.message.text() for value in (binding.run_id, "PORT_INPUT_FAILURE", "canonical_runs"))
        assert doc.canvas._node_items['consume']._runtime_fault_port[:2] == ('input', 'target')
        notice.locate_button.click()
        assert shell.selected_node_id == "consume" and "端口已定位" in debug.critical_failure_label.text()
        assert not workbench.is_panel_visible("runtime_debug")

        # Editing and zoom remain available while the notification is visible.
        canvas = doc.canvas
        scale = canvas.transform().m11()
        point = canvas.viewport().rect().center()
        modifier = Qt.ControlModifier if canvas.input_profile.wheel_zoom == "ctrl" else Qt.NoModifier
        app.sendEvent(canvas.viewport(), QWheelEvent(
            QPointF(point), QPointF(canvas.viewport().mapToGlobal(point)), QPoint(), QPoint(0, -120),
            Qt.NoButton, modifier, Qt.ScrollUpdate, False))
        assert canvas.transform().m11() != scale
        item = canvas._node_items['consume']
        point = canvas.mapFromScene(item.mapToScene(item.boundingRect().center()))
        canvas.scene().clearSelection()
        QTest.mouseClick(canvas.viewport(), Qt.LeftButton, pos=point)
        assert "consume" in canvas.selected_node_ids()
        added = shell._add_node_at_position(shell.registry.get("core.log"), 1000, 400)
        assert added in doc.project.nodes and doc.dirty
        notice.locate_button.click()
        assert "当前蓝图与运行时版本不同" in notice.message.text()
        assert not notice.locate_button.isVisible()
        notice.details_button.click()
        app.processEvents()
        assert workbench.is_panel_visible("runtime_debug")
        assert debug._current_leaf_widget(debug.tabs) is debug.critical_failure_details
        assert binding.run_id in debug.critical_failure_details.toPlainText()
        assert "expected=sha256:" in debug.critical_failure_details.toPlainText()

        # An already-open Error page follows the new run; closing the notice is visual only.
        shell.run_runtime_plan()
        assert not notice.isVisible()
        latest = shell._runtime_document_binding
        _wait_for_worker(shell, app)
        assert latest.run_id != binding.run_id and workbench.is_panel_visible("runtime_debug")
        assert notice.isVisible()
        refreshed = debug.critical_failure_details.toPlainText()
        assert latest.run_id in refreshed and binding.run_id not in refreshed
        notice.dismiss_button.click()
        assert not notice.isVisible() and debug.critical_failure_details.toPlainText() == refreshed
        workbench.hide_panel("runtime_debug")
        shell.show_runtime_debug_panel(refresh_history=False)
        assert workbench.is_panel_visible("runtime_debug")
        assert debug.critical_failure_details.toPlainText() == refreshed
        from automation_studio.run_reports import resolve_canonical_run_evidence_path

        assert resolve_canonical_run_evidence_path(shell._run_output_dir / "canonical_runs" / binding.run_id).is_file()
    finally:
        owner.close_task_journal()


@pytest.mark.parametrize("mode", ["succeeded", "handled", "stop", "cancel"])
def test_nonfatal_terminal_outcomes_do_not_show_notice(shell, tmp_path, mode):
    out = run(parse_source(tmp_path, mode), tmp_path, mode if mode in {"stop", "cancel"} else "")
    shell._show_terminal_run_diagnostics(out.view_model, None)
    assert shell.final_workbench_shell.run_failure_notice.isHidden()
    assert not shell.final_workbench_shell.is_panel_visible("runtime_debug")


def test_terminal_cleanup_reuses_workspace_projection_and_catalog(shell, tmp_path, monkeypatch):
    from automation_studio.ui_qt import project_navigation
    from automation_studio.ui_qt.documents.models import RunDocumentBinding

    for _ in range(4):
        shell.new_blank_project()
    path = parse_source(tmp_path)
    outcome = run(path, tmp_path)
    document = shell.load_project(path)
    binding = RunDocumentBinding(document.document_id, document.project.name, path,
                                 document.canvas, started_at_ms=0, run_id=outcome.run_id)
    shell._runtime_document_binding = binding
    shell._runtime_worker_run_id = outcome.run_id
    assert shell._record_project_run_summary(outcome.view_model)

    original = shell._project_navigation_projects
    calls = []

    def project_workspace():
        projects = original()
        calls.append(projects)
        return projects

    monkeypatch.setattr(shell, "_project_navigation_projects", project_workspace)
    monkeypatch.setattr(project_navigation, "default_registry",
                        lambda: pytest.fail("cleanup rebuilt the Workbench catalog"))
    shell._cleanup_runtime_worker()
    assert len(calls) == 1 and len(calls[0]) >= 5
    assert not binding.active and shell._runtime_document_binding is None
    assert shell.unified_inspector_host.projection is not None
    assert shell._project_run_summaries[document.document_id].run_id == outcome.run_id


def test_overlay_honors_readable_minimum_and_keeps_movable_resizable_host(shell,app):
    host=shell.final_workbench_shell._overlay_hosts['runtime_debug']
    assert host.minimumWidth()==460
    rect=host._constrained_rect(QRect(0,0,310,250))
    assert rect.width()>=460 and rect.height()>=host.minimumHeight()
    shell.final_workbench_shell.show_panel('runtime_debug');app.processEvents()
    assert host.isVisible() and len(host._resize_handles)==8
    assert host.stack.currentWidget() is shell.runtime_debug


def test_unresolved_failure_has_no_guessed_location_or_internal_default(tmp_path,app):
    out=run(source(tmp_path),tmp_path)
    receipt={**out.receipt.to_dict(),'failure_provenance':{},'error':'arbitrary error at invented.node.port'}
    v=replace(out.view_model,receipt_summary=freeze_value(receipt))
    p=RuntimeDebugPanel();p.show_critical_failure(v,source_status='bound')
    assert '无法确认具体故障位置' in p.overview_text.toPlainText()
    assert 'invented' not in p.overview_text.toPlainText() and not p.critical_failure_button.isEnabled()
    p.show()
    p.focus_run_error()
    assert receipt['error'] in p.critical_failure_details.toPlainText()
    p.close()
