"""Normal editor UI for explicit, finite BA/EBA proposal/preview rounds."""
from copy import deepcopy
import json
import os
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal, Slot, Qt
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,
    QPlainTextEdit,QComboBox,QListWidget,QFileDialog,QMessageBox,QSplitter,QWidget,QTabWidget,QGraphicsView)

from automation_studio.goal_model_provider_host import create_default_bounded_goal_model_provider_host, GOAL_MODEL_PROVIDER_REGISTRY_ENV
from automation_studio.natural_language_blueprint_authoring import NaturalLanguageBlueprintSession,AuthoringPreview
from automation_studio.ui_qt.canvas.graph_canvas_input_profile import BlueprintCanvasView


class ReadOnlyAuthoringCanvas(BlueprintCanvasView):
    """Same canvas renderer; base view navigation without editor mutation signals."""
    def __init__(self):
        super().__init__()
        self.setInteractive(False)

    def mousePressEvent(self,event):QGraphicsView.mousePressEvent(self,event)
    def mouseMoveEvent(self,event):QGraphicsView.mouseMoveEvent(self,event)
    def mouseReleaseEvent(self,event):QGraphicsView.mouseReleaseEvent(self,event)
    def mouseDoubleClickEvent(self,event):event.ignore()
    def contextMenuEvent(self,event):event.ignore()
    def keyPressEvent(self,event):QGraphicsView.keyPressEvent(self,event)


class ProposalWorker(QObject):
    done=Signal(object)
    failed=Signal(str)
    finished=Signal()

    def __init__(self,session,text,provider,identity):
        super().__init__()
        self.session,self.text,self.provider,self.identity=session,text,provider,identity

    @Slot()
    def run(self):
        try:
            self.done.emit(self.session.propose(self.text,provider=self.provider,**self.identity))
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.finished.emit()


class NaturalLanguageBlueprintDialog(QDialog):
    def __init__(self,project,source_path,registry,*,project_identity,definitions=(),context_guard=None,host=None,parent=None):
        super().__init__(parent)
        self.setWindowTitle('自然语言编写 / 组合蓝图')
        self.resize(1100,760)
        self.project,self.source_path,self.registry=deepcopy(project),source_path,registry
        self.project_identity,self.context_guard=project_identity,context_guard
        self.definition_paths=list(definitions)
        self.session=None;self.thread=None;self._closing=False
        if host is not None:
            self.host=host
        elif os.environ.get(GOAL_MODEL_PROVIDER_REGISTRY_ENV):
            self.host=create_default_bounded_goal_model_provider_host()
        else:
            # Same trusted product registry loader as ordinary CA1; no default
            # model edit, directory crawl, arbitrary argv, or silent fallback.
            from automation_studio.resident_conversational_activation import _load_local_model_registry
            self.host,_,_,_=_load_local_model_registry(Path(__file__).resolve().parents[3])
        self.candidate=None
        layout=QVBoxLayout(self)
        layout.addWidget(QLabel('当前 Project：'+str(project_identity.get('display_name',''))+' · '+str(project_identity.get('project_id','独立蓝图'))))
        note=QLabel('每次生成一份有界编辑预览；接受后可继续同一目标。取消不会保存原蓝图。只有标准编译通过才可应用／保存；不会自动运行。')
        note.setWordWrap(True);layout.addWidget(note)
        self.providers=QComboBox();self.providers.setObjectName('nlba_provider')
        self.providers.addItem('请选择已配置模型',None)
        for row in self.host.diagnostics()['registered_identities']:
            self.providers.addItem(row['provider_id']+' / '+row['model_id'],row)
        layout.addWidget(self.providers)
        self.definitions=QListWidget();self.definitions.setMaximumHeight(105)
        self.definitions.setObjectName('nlba_definitions')
        layout.addWidget(QLabel('可用的 Project 蓝图／明确添加的普通蓝图（原文件保持不变）：'))
        layout.addWidget(self.definitions)
        self.add=QPushButton('添加已保存蓝图…');self.add.clicked.connect(self.add_definition);layout.addWidget(self.add)
        self.models=QPushButton('刷新已配置 Provider 的可用模型');self.models.clicked.connect(self.refresh_models);layout.addWidget(self.models)
        self.goal=QPlainTextEdit();self.goal.setObjectName('nlba_goal')
        self.goal.setPlaceholderText('描述要创建、组合或修改的蓝图；条件、顺序和数据来源不清楚时，Koyori会请求澄清。')
        self.goal.setMaximumHeight(110);layout.addWidget(self.goal)
        row=QHBoxLayout();layout.addLayout(row)
        self.generate=QPushButton('生成下一步预览');self.generate.setObjectName('nlba_generate');row.addWidget(self.generate)
        self.accept_step=QPushButton('接受本轮编辑');self.accept_step.setObjectName('nlba_accept_step');row.addWidget(self.accept_step)
        self.discard_step=QPushButton('放弃本轮预览');row.addWidget(self.discard_step)
        self.undo_button=QPushButton('撤销本轮');row.addWidget(self.undo_button)
        self.redo_button=QPushButton('重做本轮');row.addWidget(self.redo_button)
        self.resources=QPushButton('组合资源检查／整理…');row.addWidget(self.resources)
        self.state=QLabel();self.state.setWordWrap(True);layout.addWidget(self.state)
        splitter=QSplitter(Qt.Horizontal);layout.addWidget(splitter,1)
        tabs=QTabWidget();splitter.addWidget(tabs)
        self.canvas=ReadOnlyAuthoringCanvas();self.canvas.setObjectName('nlba_canvas_preview');tabs.addTab(self.canvas,'只读画布预览')
        self.canvas.set_project(deepcopy(project),Path(source_path),registry)
        self.preview=QPlainTextEdit();self.preview.setObjectName('nlba_preview');self.preview.setReadOnly(True);tabs.addTab(self.preview,'本轮编辑／诊断')
        self.facts=QPlainTextEdit();self.facts.setReadOnly(True);splitter.addWidget(self.facts)
        bottom=QHBoxLayout();layout.addLayout(bottom)
        self.apply=QPushButton('应用到编辑器（可撤销，尚未保存）');self.apply.setObjectName('nlba_apply');bottom.addWidget(self.apply)
        self.save=QPushButton('确认保存并打开');self.save.setObjectName('nlba_save');bottom.addWidget(self.save)
        self.cancel=QPushButton('取消');bottom.addWidget(self.cancel)
        self.save_requested=False
        self.generate.clicked.connect(self.request_preview)
        self.accept_step.clicked.connect(self.accept_preview)
        self.discard_step.clicked.connect(self.discard_preview)
        self.undo_button.clicked.connect(lambda:self.move_history(False))
        self.redo_button.clicked.connect(lambda:self.move_history(True))
        self.resources.clicked.connect(self.edit_resources)
        self.apply.clicked.connect(lambda:self.complete(False));self.save.clicked.connect(lambda:self.complete(True))
        self.cancel.clicked.connect(self.reject)
        self.refresh()

    def refresh(self):
        self.definitions.clear()
        for path in self.definition_paths:self.definitions.addItem(Path(path).name)
        busy=self.thread is not None
        pending=bool(self.session and self.session.preview)
        self.generate.setEnabled(not busy and not pending)
        self.add.setEnabled(not busy and self.session is None)
        self.providers.setEnabled(not busy)
        self.models.setEnabled(not busy)
        self.resources.setEnabled(not busy and self.session is not None and not pending)
        self.accept_step.setEnabled(not busy and pending)
        self.discard_step.setEnabled(not busy and pending)
        self.undo_button.setEnabled(not busy and bool(self.session and self.session.cursor))
        self.redo_button.setEnabled(not busy and bool(self.session and self.session.cursor+1<len(self.session.history)))
        ready=False
        if self.session and not busy:
            try:
                self.session.check_current()
                ready,diag=self.session.validate()
                self.state.setText(f'已接受 {self.session.cursor} 轮；模型请求 {self.session.requests}/{self.session.max_rounds}。'+
                    ('标准编译通过；仍须确认意图和资源配置。' if ready else '作者草稿尚未编译通过；继续编辑，不能保存为已完成。'))
                projection=self.session.projection()
                self.facts.setPlainText(json.dumps({k:projection[k] for k in ('objects','connections','definitions','resources')},ensure_ascii=False,indent=2)+
                    ('\n不可调用定义（未插入）：\n'+json.dumps(self.session.unavailable_definitions,ensure_ascii=False,indent=2) if self.session.unavailable_definitions else ''))
            except Exception as exc:
                self.state.setText('当前预览已失效，未保存：'+str(exc));ready=False
        elif not self.session:
            self.state.setText('选择模型，确认蓝图范围，再输入自然语言。每次最多16项编辑，整个会话最多16次模型请求。')
        self.apply.setEnabled(not busy and ready and not pending and bool(self.session and self.session.cursor))
        self.save.setEnabled(self.apply.isEnabled())

    def add_definition(self):
        paths,_=QFileDialog.getOpenFileNames(self,'添加普通 Blueprint v2','', 'Blueprint v2 (*.json)')
        for path in paths:
            if Path(path).resolve() not in [Path(p).resolve() for p in self.definition_paths]:self.definition_paths.append(Path(path))
        self.refresh()

    def refresh_models(self):
        try:
            providers={r['provider_id'] for r in self.host.diagnostics()['registered_identities']}
            known={(self.providers.itemData(i) or {}).get('provider_id','')+'\0'+(self.providers.itemData(i) or {}).get('model_id','') for i in range(self.providers.count())}
            for provider in sorted(providers):
                for model in self.host.local_model_catalog(provider):
                    identity={'provider_id':provider,'model_id':model['model_id']}
                    if provider+'\0'+model['model_id'] not in known:self.providers.addItem(provider+' / '+model['model_id'],identity)
            self.state.setText('只读刷新完成；尚未加载或切换模型。明确选择后发起请求时仍经正式资源与健康准入。')
        except Exception as exc:self.show_error('现有 Provider 无法枚举模型：'+str(exc))

    def edit_resources(self):
        from automation_studio.ui_qt.dialogs.composition_authoring_dialogs import CompositionResourcesDialog
        try:
            revision=self.session.revision()
            dialog=CompositionResourcesDialog(self.session.candidate,self.registry,Path(self.source_path),self)
            if dialog.exec()==QDialog.Accepted:
                self.session.accept_resource_editor(dialog.candidate,revision)
                self.canvas.set_project(deepcopy(self.session.candidate),Path(self.source_path),self.registry)
                self.refresh()
        except Exception as exc:self.show_error(str(exc))

    def request_preview(self):
        identity=self.providers.currentData()
        if not identity:
            self.state.setText('请先选择正式 Registry 中已配置的模型；未发送请求。');return
        try:
            if self.session is None:
                self.session=NaturalLanguageBlueprintSession(self.project,self.source_path,self.registry,
                    definitions=self.definition_paths,project_identity=self.project_identity,context_guard=self.context_guard)
            provider=self.host.resolve(identity['provider_id'],identity['model_id'])
            if provider is None:
                self.host.admit_local_model(identity['provider_id'],identity['model_id'])
                provider=self.host.resolve(identity['provider_id'],identity['model_id'])
            if provider is None:raise ValueError('当前 Provider／Model 已不可用，请检查正式模型配置。')
            self.thread=QThread(self)
            self.worker=ProposalWorker(self.session,self.goal.toPlainText(),provider,identity)
            self.worker.moveToThread(self.thread)
            self.thread.started.connect(self.worker.run)
            self.worker.done.connect(self.show_preview)
            self.worker.failed.connect(self.show_error)
            self.worker.finished.connect(self.thread.quit)
            self.worker.finished.connect(self.worker.deleteLater)
            self.thread.finished.connect(self.request_finished)
            self.thread.start();self.state.setText('正在通过正式 Provider Host 请求一份候选；未执行输入。');self.refresh()
        except Exception as exc:self.show_error(str(exc))

    @Slot(object)
    def show_preview(self,result):
        if self._closing:return
        if isinstance(result,AuthoringPreview):
            self.canvas.set_project(deepcopy(result.candidate),Path(self.source_path),self.registry)
            self.preview.setPlainText(result.proposal['summary']+'\n\n'+
                ('标准编译预览：通过' if result.compiled else '尚未编译通过：'+str(result.diagnostics))+'\n\n'+
                json.dumps(result.proposal['edits'],ensure_ascii=False,indent=2))
        else:self.preview.setPlainText(result['status']+'：'+result['summary']+'\n没有修改蓝图。')

    @Slot(str)
    def show_error(self,text):
        detail=''
        if self.session and self.session.last_receipt:
            detail='\n\n本轮请求状态（不等于语义通过）：\n'+json.dumps(self.session.last_receipt,ensure_ascii=False,indent=2)
        if self.session and self.session.last_proposal:
            detail+='\n\n被拒绝的候选（未应用）：\n'+json.dumps(self.session.last_proposal,ensure_ascii=False,indent=2)
        self.preview.setPlainText('本轮未应用、未保存。\n'+text+detail)

    @Slot()
    def request_finished(self):
        old=self.thread;self.thread=None
        if old:old.deleteLater()
        if self._closing:
            if self.session:self.session.close()
            self.show_cleanup_notice()
            super().reject()
        else:self.refresh()

    def accept_preview(self):
        try:self.session.accept_preview();self.preview.setPlainText('本轮编辑已接受到作者草稿，可继续同一目标或撤销。');self.refresh()
        except Exception as exc:self.show_error(str(exc));self.refresh()

    def discard_preview(self):
        if self.session:self.session.discard_preview()
        if self.session:self.canvas.set_project(deepcopy(self.session.candidate),Path(self.source_path),self.registry)
        self.preview.clear();self.refresh()

    def move_history(self,redo):
        try:
            if self.session.preview:self.session.discard_preview()
            self.session.redo() if redo else self.session.undo()
            self.canvas.set_project(deepcopy(self.session.candidate),Path(self.source_path),self.registry)
            self.refresh()
        except Exception as exc:self.show_error(str(exc))

    def complete(self,save):
        try:
            self.session.check_current()
            if not self.session.validate()[0]:raise ValueError('作者草稿尚未通过标准编译。')
            if self.session.preview:raise ValueError('请先接受或放弃本轮预览。')
            self.save_requested=save
            super().accept()
        except Exception as exc:self.show_error(str(exc))

    def reject(self):
        if self.thread is not None:
            self._closing=True
            self.session.cancelled.set()
            self.host.cancel_run(self.session.request_scope,reason='nlba_user_cancel')
            self.state.setText('已取消；等待当前有界请求清理，迟到结果不会应用。')
            return
        if self.session:self.session.close()
        self.show_cleanup_notice()
        super().reject()

    def show_cleanup_notice(self):
        if self.session and self.session.cleanup_preserved_files:
            QMessageBox.warning(self,'已保留发生变化的预览副本',
                '以下新副本已被外部修改或无法清理，未删除、未覆盖，也未写入原蓝图。请核对：\n'+
                '\n'.join(self.session.cleanup_preserved_files))

    def closeEvent(self,event):
        if self.thread is not None:
            event.ignore();self.reject()
        else:self.reject();event.accept()
