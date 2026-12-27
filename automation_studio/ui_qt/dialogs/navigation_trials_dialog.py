"""Normal authoring over existing visual/Observation owners; no direct input or capture."""
from pathlib import Path
import json

from PySide6.QtWidgets import (
    QDialog,QVBoxLayout,QHBoxLayout,QLabel,QLineEdit,QPushButton,QFileDialog,
    QPlainTextEdit,QMessageBox,QDoubleSpinBox,QComboBox,QGroupBox,QFormLayout,QSpinBox,
)
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.continuous_navigation_authoring import (
    inspect_navigation_observation, create_continuous_navigation_trials,
    prepare_training_free_navigation_regions, format_navigation_authoring_error,
)


class NavigationTrialsDialog(QDialog):
    def __init__(self, *, source_path=None, input_template_path=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle('准备只读定位 / 移动与单次动作验证')
        self.resize(800,780);self.result_paths=None
        layout=QVBoxLayout(self)
        layout.addWidget(QLabel('复用已保存 Observation、正式模型和 Compiler。只生成新蓝图，不启动观察、模型或输入。'))
        self.source=QLineEdit(str(source_path or ''));self.template=QLineEdit(str(input_template_path or ''))
        for label,field in [('正式 Observation 蓝图',self.source),('可选输入资源模板（不复制动作）',self.template)]:
            row=QHBoxLayout();row.addWidget(QLabel(label));row.addWidget(field)
            button=QPushButton('选择…');row.addWidget(button);layout.addLayout(row)
            button.clicked.connect(lambda _checked=False,f=field:self.choose_file(f))
        self.left_key=QLineEdit('left');self.right_key=QLineEdit('right')
        row=QHBoxLayout();row.addWidget(QLabel('语义向左键'));row.addWidget(self.left_key)
        row.addWidget(QLabel('语义向右键'));row.addWidget(self.right_key);layout.addLayout(row)
        row=QHBoxLayout();self.plane=QComboBox()
        self.plane.addItem('水平（兼容原模式）','horizontal');self.plane.addItem('二维屏幕平面（八方向）','xy')
        row.addWidget(self.plane);self.up_key=QLineEdit('w');self.down_key=QLineEdit('s')
        row.addWidget(QLabel('向上键'));row.addWidget(self.up_key)
        row.addWidget(QLabel('向下键'));row.addWidget(self.down_key);layout.addLayout(row)
        row=QHBoxLayout();row.addWidget(QLabel('停止半径（客户区像素，须依据实际定位校准）'))
        self.stop_radius=QDoubleSpinBox();self.stop_radius.setRange(0,10000);self.stop_radius.setValue(18)
        row.addWidget(self.stop_radius);layout.addLayout(row)
        self.position_controls={}
        for role,label in [('player','玩家'),('target','目标')]:
            row=QHBoxLayout();anchor=QComboBox()
            for text,value in [('检测原生位置','source'),('框中心','center'),('框底边中心（非物理脚底）','bottom_center')]:anchor.addItem(text,value)
            x=QDoubleSpinBox();y=QDoubleSpinBox()
            for field in (x,y):field.setRange(-10000,10000);field.setDecimals(2)
            row.addWidget(QLabel(label+'锚点'));row.addWidget(anchor)
            row.addWidget(QLabel('X偏移'));row.addWidget(x);row.addWidget(QLabel('Y偏移'));row.addWidget(y)
            layout.addLayout(row);self.position_controls[role]=(anchor,x,y)
        row=QHBoxLayout();self.reacquire=QSpinBox();self.reacquire.setRange(0,120000)
        self.reacquire.setSpecialValueText('关闭（原行为）');self.reacquire.setSuffix(' ms')
        row.addWidget(QLabel('短暂漏检等待（须由 Temporal 保留同身份；不使用旧坐标）'));row.addWidget(self.reacquire);layout.addLayout(row)
        row=QHBoxLayout();row.addWidget(QLabel('移动范围（不会自动授权输入）'))
        self.movement_scope=QComboBox()
        self.movement_scope.addItem('要求已证明的场景身份（原严格模式）','qualified_scene')
        self.movement_scope.addItem('仅当前窗口内水平像素对齐（不证明房间/世界导航）','window_relative_horizontal')
        row.addWidget(self.movement_scope);layout.addLayout(row)
        self.scope_hint=QLabel('');self.scope_hint.setWordWrap(True);layout.addWidget(self.scope_hint)
        self.movement_scope.currentIndexChanged.connect(self.refresh_scope_hint)
        self.plane.currentIndexChanged.connect(self.refresh_scope_hint)
        self.refresh_scope_hint()
        row=QHBoxLayout();row.addWidget(QLabel('本控制器输出通道（模板的其他通道不复制）'))
        self.outputs=QComboBox();row.addWidget(self.outputs);layout.addLayout(row)
        self.after_action=QGroupBox('到达后执行一次语义动作并验证（可选；不会授权输入）')
        self.after_action.setCheckable(True);self.after_action.setChecked(False)
        form=QFormLayout(self.after_action)
        self.action_semantic=QComboBox()
        from automation_studio.game_control_profile import SemanticControlAction
        for action in SemanticControlAction:
            if not action.value.startswith('move_'):
                self.action_semantic.addItem(action.value,action.value)
        self.action_semantic.setEditable(True)
        self.action_semantic.setCurrentIndex(self.action_semantic.findData('interact'))
        self.action_key=QLineEdit();self.effect_path=QComboBox();self.effect_path.setEditable(True)
        self.effect_operator=QComboBox()
        for value in ('changed','eq','ne','gt','gte','lt','lte','gt_before','lt_before'):self.effect_operator.addItem(value,value)
        self.effect_expected=QLineEdit('true')
        self.effect_scope=QComboBox();self.effect_scope.addItem('scene：场景级信号，不保证目标命中','scene')
        form.addRow('正式语义动作',self.action_semantic);form.addRow('游戏内实际按键（显式配置）',self.action_key)
        form.addRow('现有 Observer 的效果路径',self.effect_path)
        form.addRow('正式比较运算',self.effect_operator);form.addRow('期望值（JSON，绝对比较使用）',self.effect_expected)
        form.addRow('验证范围',self.effect_scope)
        self.effect_operator.currentIndexChanged.connect(lambda:self.effect_expected.setEnabled(self.effect_operator.currentData() not in {'changed','gt_before','lt_before'}))
        self.effect_expected.setEnabled(False)
        hint=QLabel('必须先配置并只读验证对应视觉证据，例如 ui.* / measurements.*；不以按键成功替代效果。'
                    '新蓝图策略会包含 key_press；仅一次60ms动作，不重试。只验证所选信号，不推断伤害或击杀；'
                    '条件已满足时可能不发输入，应查看动作计数。仍需单独人工授权。')
        hint.setWordWrap(True);form.addRow(hint);layout.addWidget(self.after_action)
        self.summary=QPlainTextEdit();self.summary.setReadOnly(True);layout.addWidget(self.summary)
        row=QHBoxLayout();self.inspect=QPushButton('检查来源');self.create=QPushButton('创建两份未武装蓝图')
        self.cancel=QPushButton('取消');row.addWidget(self.inspect);row.addWidget(self.create);row.addWidget(self.cancel);layout.addLayout(row)
        self.inspect.clicked.connect(self.inspect_source);self.create.clicked.connect(self.publish);self.cancel.clicked.connect(self.reject)
        self.select_objects=QPushButton('从当前画面选择导航对象 / 免训练定位试验…')
        layout.addWidget(self.select_objects)
        self.select_objects.clicked.connect(self.select_training_free)
        self.preview=QPushButton('启用生成的观察并打开现有 Gameplay 只读预览…')
        self.preview.setEnabled(False);layout.addWidget(self.preview)
        self.preview.clicked.connect(self.preview_training_free)
        self.source.textChanged.connect(lambda:self.summary.setPlainText('来源已改变，请重新检查。尚未启动观察。'))
        self.template.textChanged.connect(self.refresh_outputs)
        self.refresh_outputs()
        if source_path:self.inspect_source()

    def choose_file(self, field):
        path,_=QFileDialog.getOpenFileName(self,'选择正式保存的 Blueprint v2',str(Path.cwd()),'Blueprint v2 (*.json);;所有文件 (*)')
        if path:field.setText(path)

    def refresh_scope_hint(self):
        strict=self.movement_scope.currentData()=='qualified_scene'
        xy=self.plane.currentData()=='xy'
        self.up_key.setEnabled(xy);self.down_key.setEnabled(xy)
        self.movement_scope.setItemText(1,'仅当前窗口内'+('二维' if xy else '水平')+'像素对齐（不证明房间/世界导航）')
        self.scope_hint.setText(
            '严格模式仍要求正式场景身份；视觉场景候选不能授予移动资格。' if strict else
            '仅比较同一新鲜画面的 player/target '+('二维' if xy else '水平')+'距离。仍要求角色选择唯一、Temporal 选中身份与同帧证据一致、窗口 Lease、Health、输入准入和终态释放；不证明避障、房间身份或目标可达。')

    def refresh_outputs(self):
        self.outputs.clear();self.outputs.addItem('尚未选择正式输入模板',None)
        path=self.template.text().strip()
        if not path:return
        try:
            project=load_blueprint_v2(path)
            self.outputs.clear()
            for r in project.resources:
                if r.resource_type=='output_transport':
                    self.outputs.addItem(f'{r.name or r.id} · {r.value.get("backend_id", "")}',r.id)
            if self.outputs.count()>1:
                self.outputs.insertItem(0,'请选择此控制器实际使用的通道',None);self.outputs.setCurrentIndex(0)
        except Exception as exc:
            self.outputs.addItem('模板未能读取：'+format_navigation_authoring_error(exc,stage='read_input_template'),None)

    def inspect_source(self):
        try:
            info=inspect_navigation_observation(self.source.text())
            for role,(anchor,x,y) in self.position_controls.items():
                observers=[o for o in info['profile'].observers if o.enabled and o.output.kind=='entity_position' and o.entity_role==role]
                if len(observers)==1:
                    output=observers[0].output
                    # Preserve supported existing anchors too; do not silently
                    # replace a saved corner anchor with a UI default.
                    if anchor.findData(output.position_anchor)<0:anchor.addItem(output.position_anchor,output.position_anchor)
                    anchor.setCurrentIndex(anchor.findData(output.position_anchor));x.setValue(output.position_offset_x);y.setValue(output.position_offset_y)
            selected=self.effect_path.currentText()
            self.effect_path.clear();self.effect_path.addItem('')
            for observer in info['profile'].observers:
                if observer.enabled and observer.output.scene_path:
                    self.effect_path.addItem(observer.output.scene_path)
            self.effect_path.setCurrentText(selected)
            missing=', '.join(info['missing_or_ambiguous_roles']) or '声明齐全（尚无实机证明）'
            self.summary.setPlainText(
                f'来源：{info["source_path"]}\nSHA-256：{info["source_sha256"]}\n'
                f'玩家定位 Observer：{info["roles"]["player"] or "缺少"}\n'
                f'导航目标 Observer：{info["roles"]["target"] or "缺少"}\n'
                f'声明缺口：{missing}\n\n'
                '文件保存在来源旁，保留原模型相对路径及身份；不会覆盖原 Observation。\n'
                '只读蓝图最多检查20帧，任何位置证据缺失即拒绝，source success 不代表定位成功。\n'
                'MoveTo 保持未武装，需要同帧当前实体、Temporal 唯一选择、窗口、Health 和原输入准入；场景身份要求由明确选择的移动范围决定。\n'
                '支持水平或二维屏幕像素对齐；不证明寻路、避障、跨房间或目标可到达。\n'
                '缺少玩家定位时，可从当前画面初始化免训练模板或稳定色标，也可复用已批准模型；不能把目标改名为玩家。')
        except Exception as exc:
            self.summary.setPlainText('来源未确认：'+format_navigation_authoring_error(exc,stage='inspect_source'))

    def publish(self):
        if self.result_paths:
            self.accept()
            return
        try:options=self.trial_options()
        except Exception as exc:
            QMessageBox.warning(self,'参数未确认',format_navigation_authoring_error(exc,stage='author_parameters'));return
        reply=QMessageBox.question(self,'确认生成独立试验蓝图',
            '将在所选 Observation 同目录创建两个新文件，保留原文件和模型。\n'
            '移动范围：'+self.movement_scope.currentText()+'\n'
            + (f'到达后：{self.action_semantic.currentText().strip()} → {self.action_key.text()}，一次60ms。\n'
               f'新鲜场景级效果：{self.effect_path.currentText()} {self.effect_operator.currentData()}\n'
               '新文件策略包含 key_press；未取得真实输入授权。\n' if self.after_action.isChecked() else '') +
            '只创建、验证和编译；不修改 Project 选择、不启用输入、不运行模型或蓝图。\n是否继续？',
            QMessageBox.Yes|QMessageBox.No,QMessageBox.No)
        if reply!=QMessageBox.Yes:return
        try:
            self.result_paths=create_continuous_navigation_trials(self.source.text(),**options)
            self.accept()
        except Exception as exc:
            QMessageBox.warning(self,'试验蓝图未创建完成',format_navigation_authoring_error(exc,stage='create_trials'))

    def trial_options(self):
        action=None
        if self.after_action.isChecked():
            action=dict(semantic_action=self.action_semantic.currentText().strip(),key=self.action_key.text().strip(),
                verification_path=self.effect_path.currentText().strip(),verification_operator=self.effect_operator.currentData(),
                verification_scope=self.effect_scope.currentData())
            if self.effect_operator.currentData() not in {'changed','gt_before','lt_before'}:
                action['verification_expected']=json.loads(self.effect_expected.text())
        return dict(input_template_path=self.template.text().strip() or None,
            output_transport_resource_id=self.outputs.currentData(),left_key=self.left_key.text().strip(),right_key=self.right_key.text().strip(),
            stop_radius=self.stop_radius.value(),movement_plane=self.plane.currentData(),up_key=self.up_key.text().strip(),down_key=self.down_key.text().strip(),
            movement_scope=('window_relative_xy' if self.plane.currentData()=='xy' and self.movement_scope.currentData()=='window_relative_horizontal' else self.movement_scope.currentData()),
            after_arrival_action=action,reacquire_timeout_ms=self.reacquire.value(),
            position_options={role:dict(position_anchor=a.currentData(),position_offset_x=x.value(),position_offset_y=y.value())
                              for role,(a,x,y) in self.position_controls.items()})

    def select_training_free(self):
        from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
        self.preview_controller=KoyoriDesktopShellController()
        try:
            dialog=TrainingFreeNavigationDialog(self.source.text(),controller=self.preview_controller,
                trial_options=self.trial_options(),parent=self)
        except Exception as exc:
            QMessageBox.warning(self,'参数未确认',format_navigation_authoring_error(exc,stage='author_parameters'));return
        if dialog.exec()==QDialog.Accepted and dialog.result_paths:
            self.result_paths=dialog.result_paths
            self.preview.setEnabled(True);self.create.setText('完成并在编辑器打开只读蓝图')
            self.summary.setPlainText('已保存独立免训练观察：'+self.result_paths['observation']['path']+
                '\n可在现有Gameplay做只读连续预览，也可直接完成。原Project选择未变；定位/场景校准仍PENDING。')

    def preview_training_free(self):
        try:
            if not self.result_paths or 'observation' not in self.result_paths:return
            controller=self.preview_controller
            env=controller.environment_snapshot();target=controller.window_target_status()
            if env.get('active_task') or target.get('status')!='BOUND_RESOLVED':
                raise ValueError('请先停止任务并确认当前正式窗口。')
            current=Path(env.get('source_blueprint_path','')).resolve()
            generated=Path(self.result_paths['observation']['path']).resolve()
            if current not in {Path(self.source.text()).resolve(),generated}:
                raise ValueError('其他Owner已更换观察来源；保留其配置，不自动覆盖。')
            if QMessageBox.question(self,'明确切换只读观察',
                '通过原Observation Owner启用刚保存的免训练观察，然后打开现有Gameplay。'
                '\n不改Project选择，不启动Player-1或移动；关闭预览后该观察仍是当前来源。是否继续？',
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            controller.configure_observation(source_blueprint_path=generated,mode='ON_DEMAND',
                expected_configuration_revision=env['configuration_revision'],require_idle=True,
                expected_window_lease=target['runtime_lease'])
            from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench
            open_gameplay_trial_workbench(self,controller)
        except Exception as exc:
            QMessageBox.warning(self,'只读预览未确认启用',format_navigation_authoring_error(exc,stage='enable_preview')+'\n新文件仍保留；未自动回滚其他Owner。')


class TrainingFreeNavigationDialog(QDialog):
    """Human selection over existing A0.3 pixels, not a capture/preview owner."""
    def __init__(self,source_path,*,controller,trial_options=None,parent=None):
        super().__init__(parent)
        from automation_studio.ui_qt.authoritative_live_canvas import AuthoritativeLiveCanvasWidget,INTERACTION_REGION
        self.controller=controller;self.source_path=Path(source_path).resolve()
        self.trial_options=dict(trial_options or {});self.frame=None;self.selections={};self.methods={};self.result_paths=None
        self.setWindowTitle('免训练定位：从同一正式画面初始化');self.resize(900,660)
        layout=QVBoxLayout(self)
        hint=QLabel('先在原 Gameplay 启用所选 Observation 并绑定窗口。此处只请求原 Owner 的一帧并冻结。'
            '只框选使用模板/颜色的角色及本场景视觉特征（各≤64×64）；保留已有 YOLO 的角色无需框选。'
            '导航使用上一级配置的独立锚点与偏移，框底边不等于真实脚底，也不代表可达性或房间身份已校准。不会请求输入。')
        hint.setWordWrap(True);layout.addWidget(hint)
        self.acquire=QPushButton('读取正式新画面并冻结');layout.addWidget(self.acquire)
        self.canvas=AuthoritativeLiveCanvasWidget(self);self.canvas.set_interaction_mode(INTERACTION_REGION);layout.addWidget(self.canvas)
        row=QHBoxLayout();self.role=QComboBox();self.method=QComboBox()
        for text,value in [('玩家','player'),('导航目标','target'),('本场景视觉特征','context')]:self.role.addItem(text,value)
        self.method.addItem('模板匹配（优先）','template');self.method.addItem('颜色连通区（稳定色标）','color')
        self.method.addItem('保留该角色已有获批准 YOLO（不框选）','yolo')
        info=inspect_navigation_observation(self.source_path)
        self.yolo_roles={role for role in ('player','target') if len(info['roles'][role])==1 and
                         next(o for o in info['profile'].observers if o.observer_id==info['roles'][role][0]).observer_type=='yolo_detect'}
        row.addWidget(self.role);row.addWidget(self.method);layout.addLayout(row)
        self.status=QLabel('尚未读取。默认搜索整幅同尺寸画面；相似或丢失的特征必须拒绝。');self.status.setWordWrap(True);layout.addWidget(self.status)
        row=QHBoxLayout();self.save=QPushButton('确认选区并创建独立蓝图');self.cancel=QPushButton('取消')
        row.addWidget(self.save);row.addWidget(self.cancel);layout.addLayout(row)
        self.acquire.clicked.connect(self.acquire_frame);self.canvas.interactionCommitted.connect(self.selected)
        self.save.clicked.connect(self.publish_selected);self.cancel.clicked.connect(self.reject)
        self.role.currentIndexChanged.connect(self.refresh_method)
        self.method.currentIndexChanged.connect(self.method_changed)
        self.refresh_method()

    def refresh_method(self):
        role=self.role.currentData();self.method.blockSignals(True)
        self.method.model().item(1).setEnabled(role!='context')
        self.method.model().item(2).setEnabled(role in self.yolo_roles)
        self.method.setCurrentIndex(self.method.findData(self.methods.get(role,'template')))
        self.method.blockSignals(False);self.method.setEnabled(role!='context')
        self.canvas.setEnabled(self.method.currentData()!='yolo')

    def method_changed(self):
        role=self.role.currentData();method=self.method.currentData();self.methods[role]=method
        self.canvas.setEnabled(method!='yolo')
        if method=='yolo':
            self.selections.pop(role,None)
            self.status.setText('复用该角色已有 YOLO、模型绑定和审核身份，无需框选。其余角色与场景特征仍需选择。')

    def source_state(self, *, require_last=True):
        from hashlib import sha256
        from automation_studio.authoritative_visual_live_client import window_target_visual_identity
        env=self.controller.environment_snapshot();window=self.controller.window_target_status()
        if env.get('active_task') or window.get('status')!='BOUND_RESOLVED':
            raise ValueError('请先停止任务并通过正式入口绑定窗口。')
        digest='sha256:'+sha256(self.source_path.read_bytes()).hexdigest()
        if (Path(env.get('source_blueprint_path','')).resolve()!=self.source_path
                or env.get('configured_source_identity',{}).get('sha256')!=digest
                or (require_last and env.get('last_observation_source_identity',{}).get('sha256')!=digest)):
            raise ValueError('当前正式观察不是所选文件的最新版本；请在原 Gameplay 启用该观察并获取新帧。')
        return env,window,window_target_visual_identity(window)

    def acquire_frame(self):
        from copy import deepcopy
        from dataclasses import replace
        from automation_studio.authoritative_visual_live_client import AuthoritativeVisualLiveClient
        client=AuthoritativeVisualLiveClient(self.controller)
        try:
            self.frame=None;self.selections.clear();self.canvas.clear_frame()
            _,window,identity=self.source_state(require_last=False)
            client.start()
            observed=self.controller.observe_fresh_once()
            if observed.get('ok') is not True:raise ValueError('正式观察未成功，未冻结画面。')
            frame=client.poll_latest(window_target=window)
            if not frame.updated:raise ValueError(frame.reason)
            observed_manifest=observed.get('scene_state',{}).get('perception',{}).get('frame_manifest',{})
            visual_manifest=frame.projection.get('frame',{})
            if not observed_manifest or any(str(observed_manifest.get(k,''))!=str(visual_manifest.get(k,''))
                    for k in ('frame_id','materialization_id','source_generation','window_generation','backend_generation','device_generation')):
                raise ValueError('正式新观察与共享画面尚未对应同一帧，请重新读取。')
            if self.source_state()[2]!=identity:raise ValueError('窗口身份已改变，请重新读取。')
            self.frame=replace(frame,buffer=bytearray(frame.buffer),projection=deepcopy(frame.projection))
            self.window_identity=identity
            from hashlib import sha256
            self.source_digest=sha256(self.source_path.read_bytes()).hexdigest()
            if not self.canvas.set_live_frame(self.frame):raise ValueError('当前正式画面不能用于选区。')
            self.status.setText('已手动冻结同一正式帧。为非 YOLO 角色与场景视觉特征拖框；更换画面会清空选区。')
        except Exception as exc:
            self.frame=None;self.canvas.clear_frame();self.status.setText(format_navigation_authoring_error(exc,stage='acquire_frame'))
        finally:
            try:client.stop()
            except Exception as exc:
                self.frame=None;self.cleanup_client=client
                self.status.setText('画面订阅释放未确认：'+format_navigation_authoring_error(exc,stage='release_subscription'))

    def done(self, result):
        client=getattr(self,'cleanup_client',None)
        if client is not None:
            try:client.stop()
            except Exception as exc:
                self.status.setText('画面订阅释放仍未确认：'+format_navigation_authoring_error(exc,stage='release_subscription')
                    +'；将由原Owner的有界订阅生命周期回收。')
        super().done(result)

    def selected(self,item):
        if not self.frame:return
        role=self.role.currentData()
        if self.methods.get(role)=='yolo':return
        if item.get('kind')!='region' or not item.get('ok'):return
        self.selections[role]=dict(item)
        self.methods[role]='template' if role=='context' else self.method.currentData()
        try:
            candidates=prepare_training_free_navigation_regions(frozen_frame=self.frame,selections=self.selections,
                current_visual_projection=self.frame.projection)
            labels={'player':'玩家','target':'导航目标','context':'场景特征'}
            sizes=[f'{labels[r]}: {c.frame_local_rect[2]}×{c.frame_local_rect[3]}' for r,c in candidates.items()]
            self.status.setText('已选择（原始像素）：'+'；'.join(sizes)+'。尚未保存，也未证明连续识别。')
        except Exception as exc:
            self.status.setText(format_navigation_authoring_error(exc,stage='selection_preflight'))

    def publish_selected(self):
        from automation_studio.continuous_navigation_authoring import create_training_free_navigation_trials
        try:
            _,_,identity=self.source_state()
            if identity!=getattr(self,'window_identity',None):raise ValueError('窗口身份已改变，请重新冻结。')
            required={r for r in ('player','target') if self.methods.get(r,'template')!='yolo'}|{'context'}
            if self.frame is None or set(self.selections)!=required:
                raise ValueError('请从同一冻结画面选择非 YOLO 角色与本场景视觉特征；复用已有 YOLO 不需要框选。')
            prepare_training_free_navigation_regions(frozen_frame=self.frame,selections=self.selections,
                current_visual_projection=self.controller.authoritative_visual_snapshot())
            if QMessageBox.question(self,'确认保存初始化模板',
                    '将保存所选局部像素与新 Observer、只读检查和 NOT ARMED 蓝图。原文件、模型不变。'
                    '\n场景特征仍需实际正负例校准；不会执行输入。是否继续？',
                    QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            from hashlib import sha256
            if (self.source_state()[2]!=self.window_identity
                    or sha256(self.source_path.read_bytes()).hexdigest()!=self.source_digest):
                raise ValueError('确认期间来源或窗口已变化，请重新读取。')
            self.result_paths=create_training_free_navigation_trials(self.source_path,frozen_frame=self.frame,
                selections=self.selections,methods=self.methods,
                current_visual_projection=self.controller.authoritative_visual_snapshot(),
                human_confirmed=True,**self.trial_options)
            self.accept()
        except Exception as exc:self.status.setText('未创建：'+format_navigation_authoring_error(exc,stage='publish_selected'))
