"""Real Qt controls over isolated Models/Projects; no capture, inference or input."""
from pathlib import Path

import pytest
from PySide6.QtCore import Qt,QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QCheckBox,QWidget,QPushButton,QTableWidget,QLineEdit,QMessageBox,QFileDialog,QLabel,QTabWidget,QScrollArea

from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.training_models_product_surface import open_training_models_control_center
from automation_studio.ui_qt.workbench_windows import workbench_windows
from automation_studio.vision_model_deployment_product import inspect_multi_yolo_configuration
from automation_studio.runtime_model_admission_product import inspect_runtime_model_admission_context
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.koyori_project_asset_adoption import adopt_approved_model_resource_blueprint
from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context
from automation_studio.gameplay_io_profiles import GameplayIOProfileService
from automation_studio.nodes.builtin import default_registry
from tests.test_multi_yolo_deployment import selections
from tests.test_multi_yolo_deployment import authored,bind
from automation_studio.blueprint_v2 import load_blueprint_v2,save_blueprint_v2
from automation_studio.vision_model_deployment_admission_product import submit_vision_model_admissions


@pytest.fixture
def surface(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([]);home=QWidget();home.show()
    rows=selections(tmp_path)
    controller=KoyoriDesktopShellController(project_root=tmp_path,state_dir=tmp_path/'resident')
    controller._request_result=lambda *a,**kw:{'ok':False,'reason':'isolated Resident offline'}
    io=GameplayIOProfileService(project_root=tmp_path,node_registry=default_registry())
    controller.inspect_gameplay_observation_blueprint=io.inspect_observation_blueprint
    messages=[]
    monkeypatch.setattr(QMessageBox,'critical',lambda *a,**kw:messages.append(str(a[2])))
    monkeypatch.setattr(QMessageBox,'warning',lambda *a,**kw:messages.append(str(a[2])))
    monkeypatch.setattr(QMessageBox,'information',lambda *a,**kw:None)
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**kw:QMessageBox.Yes)
    def open_surface():
        d=open_training_models_control_center(home,controller)
        for timer in d.findChildren(QTimer):timer.stop()
        tabs=d.findChild(QTabWidget)
        index=next(i for i in range(tabs.count()) if tabs.tabText(i) == "④ 部署到项目与单次验证")
        QTest.mouseClick(tabs.tabBar(),Qt.LeftButton,pos=tabs.tabBar().tabRect(index).center())
        toggle=d.findChild(QCheckBox, "trainingMultiModelOptions")
        assert not toggle.isChecked()
        toggle.click()
        app.processEvents();return d
    yield app,home,controller,rows,messages,open_surface
    workbench_windows(home).close_all();home.close();app.processEvents()


def button(d,name):return d.findChild(QPushButton,name)
def click(d,name,app):
    target=button(d,name);assert target is not None and target.isEnabled(),name
    scroll=d.findChild(QScrollArea, "trainingDeploymentScroll")
    if scroll:scroll.ensureWidgetVisible(target)
    app.processEvents();assert target.isVisible(),name
    QTest.mouseClick(target,Qt.LeftButton);app.processEvents()


def add_models(d,app,rows,monkeypatch,count):
    mapping=d.findChild(QTableWidget,'multi_yolo_class_mapping')
    for row in rows[:count]:
        monkeypatch.setattr(QFileDialog,'getOpenFileName',lambda *a,_p=row['model_blueprint_path'],**kw:(_p,''))
        click(d,'multi_yolo_browse',app)
        role = mapping.cellWidget(0,2)
        role.setCurrentIndex(role.findData(row['class_mappings'][0]['entity_role']))
        assert role.currentData() == row['class_mappings'][0]['entity_role']
        click(d,'multi_yolo_add',app)


def test_qt_three_model_binding_cancel_admit_reopen_remove_is_copy_only(surface,tmp_path,monkeypatch):
    app,home,controller,rows,errors,open_surface=surface
    d=open_surface();add_models(d,app,rows,monkeypatch,3)
    table=d.findChild(QTableWidget,'multi_yolo_models')
    assert table.rowCount()==3 and d.findChild(QLabel,'multi_yolo_count').text().startswith('3')
    click(d,'multi_yolo_prepare',app)
    path=Path(d.findChild(QLineEdit,'multi_yolo_target').text());assert path.is_file()
    before=path.read_bytes()
    questions=[]
    def cancel(*args,**kwargs):questions.append(args[2]);return QMessageBox.No
    monkeypatch.setattr(QMessageBox,'question',cancel)
    click(d,'multi_yolo_bind',app)
    assert all(row['model_resource_id'] in questions[-1] for row in rows)
    assert path.read_bytes()==before
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**kw:QMessageBox.Yes)
    click(d,'multi_yolo_bind',app)
    assert len(inspect_runtime_model_admission_context(path)['bindings'])==3
    assert button(d,'multi_yolo_admit').isEnabled()
    before=path.read_bytes()
    monkeypatch.setattr(QMessageBox,'question',cancel)
    click(d,'multi_yolo_admit',app)
    assert all(r['admission_state']!='admitted' for r in inspect_runtime_model_admission_context(path)['bindings'])
    assert path.read_bytes()==before
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**kw:QMessageBox.Yes)
    click(d,'multi_yolo_admit',app)
    assert all(r['admission_state']=='admitted' for r in inspect_runtime_model_admission_context(path)['bindings'])
    d.close();app.processEvents();d=open_surface()
    monkeypatch.setattr(QFileDialog,'getOpenFileName',lambda *a,**kw:(str(path),''))
    click(d,'multi_yolo_open',app)
    table=d.findChild(QTableWidget,'multi_yolo_models')
    assert table.rowCount()==3
    assert 'player' in table.item(0,2).text() and 'target' in table.item(1,2).text()
    assert all('ready' in table.item(i,4).text() for i in range(3))
    d.findChild(QScrollArea).ensureWidgetVisible(table);app.processEvents()
    d.grab().save(str(tmp_path/'multi-yolo-stack.png'))
    QTest.mouseClick(table.viewport(),Qt.LeftButton,pos=table.visualItemRect(table.item(2,0)).center());app.processEvents()
    click(d,'multi_yolo_remove',app)
    assert table.rowCount()==2 and not d.findChild(QLineEdit,'multi_yolo_target').text()
    click(d,'multi_yolo_prepare',app)
    copy=Path(d.findChild(QLineEdit,'multi_yolo_target').text())
    assert copy!=path and path.read_bytes()==before
    assert inspect_multi_yolo_configuration(copy)['model_count']==2
    assert not errors


def test_qt_project_default_selection_is_not_runtime_pool(surface,tmp_path,monkeypatch):
    app,home,controller,rows,errors,open_surface=surface
    projects=KoyoriProjectHomeStore(tmp_path/'home_owner')
    a=projects.create_project(tmp_path/'ProjectA',display_name='A')
    b=projects.create_project(tmp_path/'ProjectB',display_name='B')
    adopt_approved_model_resource_blueprint(a.manifest_path,rows[0]['model_blueprint_path'],model_resource_id=rows[0]['model_resource_id'])
    adopt_approved_model_resource_blueprint(b.manifest_path,rows[1]['model_blueprint_path'],model_resource_id=rows[1]['model_resource_id'])
    before={p:p.read_bytes() for p in [Path(a.manifest_path).parent/'project_context.json',Path(b.manifest_path).parent/'project_context.json']}
    controller.koyori_project_manifest_path=a.manifest_path
    d=open_surface();add_models(d,app,rows,monkeypatch,3);click(d,'multi_yolo_prepare',app)
    assert all(p.read_bytes()==raw for p,raw in before.items())
    config=inspect_multi_yolo_configuration(d.findChild(QLineEdit,'multi_yolo_target').text())
    assert config['model_count']==3
    assert load_koyori_project_workbench_context(b.manifest_path).project_id!=load_koyori_project_workbench_context(a.manifest_path).project_id
    assert not errors


def test_qt_source_picker_cancel_does_not_clear_saved_stack(surface,monkeypatch):
    app,home,controller,rows,errors,open_surface=surface
    d=open_surface();add_models(d,app,rows,monkeypatch,2);click(d,'multi_yolo_prepare',app)
    path=d.findChild(QLineEdit,'multi_yolo_target').text();before=Path(path).read_bytes()
    monkeypatch.setattr(QFileDialog,'getOpenFileName',lambda *a,**kw:('',''))
    click(d,'multi_yolo_open',app);click(d,'multi_yolo_browse',app)
    assert d.findChild(QLineEdit,'multi_yolo_target').text()==path and Path(path).read_bytes()==before
    assert d.findChild(QTableWidget,'multi_yolo_models').rowCount()==2 and not errors


def test_qt_existing_nonwizard_stack_reuses_binding_and_admission(surface,tmp_path,monkeypatch):
    app,home,controller,rows,errors,open_surface=surface
    root=tmp_path/'ordinary';root.mkdir()
    path,_=authored(root,2);bind(path)
    p=load_blueprint_v2(path);p.meta.pop('vision_model_deployment');save_blueprint_v2(p,path)
    submit_vision_model_admissions(path,human_confirmed=True)
    before=path.read_bytes()
    d=open_surface()
    monkeypatch.setattr(QFileDialog,'getOpenFileName',lambda *a,**kw:(str(path),''))
    click(d,'multi_yolo_open',app)
    assert d.findChild(QTableWidget,'multi_yolo_models').rowCount()==2
    assert d.findChild(QLineEdit,'multi_yolo_target').text()==str(path)
    assert not button(d,'multi_yolo_bind').isEnabled() and not button(d,'multi_yolo_admit').isEnabled()
    assert path.read_bytes()==before and not errors


def test_qt_model_selection_keeps_unsaved_mapping_draft(surface,monkeypatch):
    app,home,controller,rows,errors,open_surface=surface
    d=open_surface();add_models(d,app,rows,monkeypatch,2)
    table=d.findChild(QTableWidget,'multi_yolo_models')
    table.setCurrentCell(0,0);app.processEvents()
    mapping=d.findChild(QTableWidget,'multi_yolo_class_mapping')
    mapping.cellWidget(0,2).setCurrentText('场景物体')
    QTest.keyClick(table,Qt.Key_Down);app.processEvents()
    table.setCurrentCell(0,0);app.processEvents()
    assert mapping.cellWidget(0,2).currentText() == '场景物体'
    assert mapping.cellWidget(0,2).currentData() == 'entity'
    assert not errors
