"""Small review dialog inside the existing Asset Importer, no new workbench."""
from pathlib import Path
import numpy as np
from PIL import Image
from PySide6.QtCore import Qt,QSize,QThread,Signal
from PySide6.QtGui import QPixmap,QIcon,QColor,QPen
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QListWidget,QListWidgetItem,QAbstractItemView,
    QLabel,QPushButton,QComboBox,QLineEdit,QCheckBox,QSpinBox,QMessageBox,QFileDialog,QDoubleSpinBox,QDialogButtonBox,
    QStyledItemDelegate,QStyle)
from automation_studio.reviewed_mask_assets import load_mask_bundle,png,REVIEW_KEY,local_file,read_binary_mask,review_batch_paths


def candidate_preview(bundle,row,*,mask=None,thumbnail=False):
    rgb,raw=bundle.pixels(row);mask=raw if mask is None else mask
    pixels=rgb.copy();selected=mask>0
    pixels[selected]=(pixels[selected]*.55+np.array([255,40,190])*.45).astype(np.uint8)
    image=Image.fromarray(pixels)
    if thumbnail:
        box=Image.fromarray(mask).getbbox()
        if box:image=image.crop((max(0,box[0]-15),max(0,box[1]-15),min(image.width,box[2]+15),min(image.height,box[3]+15)))
        image.thumbnail((220,160))
    return image


class _MaskSelectionDelegate(QStyledItemDelegate):
    """Paint the native selection model, including when the list loses focus."""
    def paint(self,painter,option,index):
        super().paint(painter,option,index)
        if option.state & QStyle.State_Selected:
            painter.save();painter.setPen(QPen(QColor('#39e4ff'),3))
            painter.drawRoundedRect(option.rect.adjusted(2,2,-3,-3),5,5)
            badge=option.rect.adjusted(7,7,-7,-7);badge.setWidth(31);badge.setHeight(26)
            painter.fillRect(badge,QColor('#082c3b'));painter.setPen(QColor('#ffffff'))
            painter.drawText(badge,Qt.AlignCenter,'✓');painter.restore()


class MaskAssetReviewDialog(QDialog):
    def __init__(self,store,bundle_path,parent=None,*,source_root=None):
        super().__init__(parent);self.store=store;self.source_root=source_root
        self.batch_paths=review_batch_paths(bundle_path,source_root=source_root)
        self.bundle_path=self.batch_paths[0];self.bundle=load_mask_bundle(self.bundle_path,source_root=source_root);self._full_frames_viewed={}
        self.library=store.load();self.setWindowTitle('候选 Mask 人工审核 → Asset Library');self.resize(1280,850)
        layout=QVBoxLayout(self)
        note=QLabel('机器候选默认未审核。只选择你实际看过的候选；初始人工框、模型评分、邻近帧均不代替审核。\n'
            '合格素材另需明确完整/部分可见及类别名；审核仅写素材库，独立真实 BBox 导入需另行确认；不改源视频或 Project 关联。',self)
        note.setWordWrap(True);layout.addWidget(note)
        self.batch_combo=QComboBox(self)
        for i,path in enumerate(self.batch_paths):self.batch_combo.addItem(f"审核批次 {i+1}/{len(self.batch_paths)} · {path.parent.name}",str(path))
        self.batch_combo.currentIndexChanged.connect(self.switch_batch);layout.addWidget(self.batch_combo)
        scope=QHBoxLayout();self.selection_summary=QLabel(self);self.selection_summary.setObjectName('maskSelectionSummary')
        self.selection_summary.setTextInteractionFlags(Qt.TextSelectableByMouse);scope.addWidget(self.selection_summary,1)
        self.status_filter=QComboBox(self);self.status_filter.setObjectName('maskStatusFilter')
        for text,key in [('全部审核状态',''),('未审核','UNREVIEWED'),('已合格','QUALIFIED'),('待修正','NEEDS_CORRECTION'),('已拒绝','REJECTED')]:self.status_filter.addItem(text,key)
        self.status_filter.currentIndexChanged.connect(lambda:self._apply_filter(clear_selection=True));scope.addWidget(self.status_filter)
        self.selected_frames_button=QPushButton('查看已选帧号…',self);self.selected_frames_button.clicked.connect(self.show_selected_frames);scope.addWidget(self.selected_frames_button)
        self.clear_selection_button=QPushButton('清空选择',self);self.clear_selection_button.clicked.connect(lambda:self.items.clearSelection());scope.addWidget(self.clear_selection_button)
        layout.addLayout(scope)
        help_text=QLabel('普通点击：仅选这一项；Ctrl+点击：增选 / 取消；Shift+点击：范围选择；Ctrl+方向键：只移动预览焦点。青色边框和 ✓ 表示已选；一张预览不代表整组选项已审核。',self)
        help_text.setWordWrap(True);layout.addWidget(help_text)
        body=QHBoxLayout();self.items=QListWidget(self);self.items.setViewMode(QListWidget.IconMode)
        self.items.setIconSize(QSize(220,160));self.items.setGridSize(QSize(245,210))
        self.items.setSelectionMode(QAbstractItemView.ExtendedSelection);self.items.setMinimumWidth(515)
        self.items.setMovement(QListWidget.Static);self.items.setDragEnabled(False);self.items.setSelectionRectVisible(True)
        self.items.setItemDelegate(_MaskSelectionDelegate(self.items))
        self.items.setStyleSheet('QListWidget::item { border: 2px solid transparent; padding: 3px; } '
            'QListWidget::item:selected { background: #154557; color: white; border: 2px solid #39e4ff; } '
            'QListWidget::item:selected:!active { background: #154557; color: white; border: 2px solid #39e4ff; }')
        self.items.currentItemChanged.connect(self.show_candidate);body.addWidget(self.items,1)
        right=QVBoxLayout();self.preview_summary=QLabel('当前预览：无；预览与多选集合独立',self)
        self.preview_summary.setObjectName('maskPreviewSummary');right.addWidget(self.preview_summary)
        self.preview=QLabel('选择候选查看原画面和 Mask',self);self.preview.setMinimumSize(600,380)
        self.preview.setAlignment(Qt.AlignCenter);right.addWidget(self.preview,1)
        self.mask_mode=QComboBox(self);self.mask_mode.addItems(['原始模型 Mask','人工修正 Mask（存在时）'])
        self.mask_mode.currentIndexChanged.connect(lambda:self.show_candidate(self.items.currentItem(),None));right.addWidget(self.mask_mode)
        self.details=QLabel(self);self.details.setWordWrap(True);self.details.setTextInteractionFlags(Qt.TextSelectableByMouse)
        right.addWidget(self.details);body.addLayout(right,1);layout.addLayout(body,1)
        selection=QHBoxLayout();self.first=QSpinBox(self);self.last=QSpinBox(self)
        numbers=[r['frame_one_based'] for r in self.bundle.candidates]
        for spin in (self.first,self.last):spin.setRange(min(numbers),max(numbers))
        self.first.setValue(min(numbers));self.last.setValue(max(numbers))
        selection.addWidget(QLabel('已检查帧区间'));selection.addWidget(self.first);selection.addWidget(self.last)
        choose=QPushButton('选择区间内已有候选',self);choose.clicked.connect(self.select_range);selection.addWidget(choose)
        selection.addWidget(QLabel('不会补帧或选中未展示的邻帧'));layout.addLayout(selection)
        form=QHBoxLayout()
        self.class_label=QLabel('目标类别（不是备注）',self);form.addWidget(self.class_label)
        self.class_name=QComboBox(self);self.class_name.setObjectName('maskTargetClass');self.class_name.setEditable(False)
        self.class_label.setBuddy(self.class_name)
        for c in self.store.annotation_store.load(verify_frame_files=False).classes:self.class_name.addItem(c.name,c.name)
        self.class_name.setToolTip('仅选择目标 Dataset 已登记的类别。动作、姿态和审核备注不能填在这里。')
        self.visibility=QComboBox(self)
        for label,key in [('可见性未选择','UNKNOWN'),('完整主体','COMPLETE'),('部分可见 / 遮挡','PARTIAL')]:self.visibility.addItem(label,key)
        form.addWidget(self.class_name,1);form.addWidget(self.visibility)
        self.correct_class_button=QPushButton('纠正历史误填类别…',self)
        self.correct_class_button.setObjectName('correctHistoricalMaskClass')
        self.correct_class_button.clicked.connect(self.correct_classes);form.addWidget(self.correct_class_button);layout.addLayout(form)
        self.inspected=QCheckBox('我已逐一目视检查当前选中的原画面及有效 Mask；只看预览一张不代表整组选项',self);layout.addWidget(self.inspected)
        self.items.itemSelectionChanged.connect(self._selection_changed)
        buttons=QHBoxLayout()
        for label,decision in [('记录合格','QUALIFIED'),('待修正','NEEDS_CORRECTION'),('拒绝','REJECTED'),('撤销为未审核','UNREVIEWED')]:
            button=QPushButton(label,self);button.clicked.connect(lambda checked=False,d=decision:self.apply_review(d));buttons.addWidget(button)
            if decision=='UNREVIEWED':button.setToolTip('仅撤销候选审核，阻止再次导入。已入库的历史素材保留；删除需走素材库正式入口。')
        correct=QPushButton('载入人工修正 Mask…',self);correct.clicked.connect(self.load_correction);buttons.addWidget(correct)
        self.import_button=QPushButton('确认导入选中合格素材…',self);self.import_button.clicked.connect(self.import_selected);buttons.addWidget(self.import_button)
        self.real_frames_button=QPushButton('导入选中真实场景 BBox…',self)
        self.real_frames_button.setObjectName('importReviewedRealFrames');self.real_frames_button.clicked.connect(self.import_real_frames);buttons.addWidget(self.real_frames_button)
        layout.addLayout(buttons);self.refresh()

    def switch_batch(self,index):
        try:
            bundle=load_mask_bundle(self.batch_paths[index],source_root=self.source_root)
            self.items.clear();self.bundle_path=self.batch_paths[index];self.bundle=bundle;self._full_frames_viewed.clear()
            self.status_filter.blockSignals(True);self.status_filter.setCurrentIndex(0);self.status_filter.blockSignals(False)
            numbers=[r['frame_one_based'] for r in bundle.candidates]
            for spin in (self.first,self.last):spin.setRange(min(numbers),max(numbers))
            self.first.setValue(min(numbers));self.last.setValue(max(numbers))
            self.inspected.setChecked(False);self.preview.clear();self.refresh()
        except Exception as exc:
            self.items.clearSelection();self.batch_combo.blockSignals(True)
            self.batch_combo.setCurrentIndex(self.batch_paths.index(self.bundle_path));self.batch_combo.blockSignals(False)
            QMessageBox.warning(self,'批次未切换',f'{type(exc).__name__}: {exc}')

    def selected_ids(self):
        return [item.data(Qt.UserRole) for item in self.items.selectedItems() if not item.isHidden()]

    def frame_numbers(self,ids):
        return ', '.join(str(r['frame_one_based']) for r in self.bundle.candidates if r['candidate_id'] in ids) or '无'

    def target_text(self,ids):
        return f'本批 {len(ids)} 项；帧号：{self.frame_numbers(ids)}\n目标 Dataset：{self.store.project_root}'

    def show_selected_frames(self):
        QMessageBox.information(self,'当前已选候选（不是仅当前预览）',self.target_text(self.selected_ids()))

    def _preview_selection_summary(self):
        item=self.items.currentItem()
        if item is None or item.isHidden():self.preview_summary.setText('当前预览：无；预览与多选集合独立');return
        row=self.bundle.candidate(item.data(Qt.UserRole))
        self.preview_summary.setText(f"当前预览：Frame {row['frame_one_based']} · {'在选区内' if item.isSelected() else '未选中'}；批量操作以左侧选区为准")

    def _selection_changed(self):
        self.inspected.setChecked(False)
        for item in self.items.selectedItems():
            if item.isHidden():item.setSelected(False)
        ids=self.selected_ids();visible=sum(not self.items.item(i).isHidden() for i in range(self.items.count()))
        self.selection_summary.setText(f'已选 {len(ids)} / 共 {self.items.count()} 项（当前显示 {visible}）')
        self.selection_summary.setToolTip('已选帧号：'+self.frame_numbers(ids))
        self.clear_selection_button.setEnabled(bool(ids));self.selected_frames_button.setEnabled(bool(ids))
        self._preview_selection_summary()

    def _apply_filter(self,*,clear_selection):
        if clear_selection:self.items.clearSelection()
        state=self.status_filter.currentData();reviews=self.library.extras.get(REVIEW_KEY,{})
        for i,row in enumerate(self.bundle.candidates):
            item=self.items.item(i);hidden=bool(state and reviews.get(row['candidate_id'],{}).get('decision','UNREVIEWED')!=state)
            if hidden:item.setSelected(False)
            item.setHidden(hidden)
        if self.items.currentItem() is not None and self.items.currentItem().isHidden():
            self.items.setCurrentRow(-1);self.preview.clear();self.details.clear()
        self._selection_changed()

    def _seen_effective_masks(self,ids):
        reviews=self.library.extras.get(REVIEW_KEY,{})
        return all(self._full_frames_viewed.get(i)==reviews.get(i,{}).get('effective_mask_sha256',self.bundle.candidate(i)['mask_sha256']) for i in ids)

    def refresh(self):
        self.library=self.store.load();reviews=self.library.extras.get(REVIEW_KEY,{})
        if not self.items.count():
            for row in self.bundle.candidates:
                image=candidate_preview(self.bundle,row,thumbnail=True);pixmap=QPixmap();pixmap.loadFromData(png(image))
                item=QListWidgetItem(QIcon(pixmap),'');item.setData(Qt.UserRole,row['candidate_id']);self.items.addItem(item)
        for i,row in enumerate(self.bundle.candidates):
            receipt=reviews.get(row['candidate_id'],{});state=receipt.get('decision','UNREVIEWED')
            self.items.item(i).setText(f"Frame {row['frame_one_based']} · {state}\nPTS {row['pts_us']} us")
        self._apply_filter(clear_selection=False);self.show_candidate(self.items.currentItem(),None)

    def show_candidate(self,current,previous):
        if current is None:self._preview_selection_summary();return
        try:
            row=self.bundle.candidate(current.data(Qt.UserRole));review=self.library.extras.get(REVIEW_KEY,{}).get(row['candidate_id'],{})
            mask=None
            if self.mask_mode.currentIndex()==1 and review.get('correction_relative_path'):
                mask=read_binary_mask(local_file(self.store.project_root,review['correction_relative_path']),(row['width'],row['height']))
            image=candidate_preview(self.bundle,row,mask=mask);pixmap=QPixmap();pixmap.loadFromData(png(image))
            self.preview.setPixmap(pixmap.scaled(self.preview.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation))
            shown_hash=(review['effective_mask_sha256'] if mask is not None else row['mask_sha256'])
            self._full_frames_viewed[row['candidate_id']]=shown_hash
            self._preview_selection_summary()
            self.details.setText(f"{row['frame_id']}\nPTS: {row['pts_us']} us\n来源: {self.bundle.payload['source']['dataset_id']}\n"
                f"候选: {row['candidate_id']}\n审核: {review.get('decision','UNREVIEWED')} / {review.get('visibility','UNKNOWN')}\n"
                f"类别: {review.get('semantic_class_name','未选择')}\n"
                f"教学记录范围内: {row.get('within_teaching_range',True)}；后续帧身份仍须人审。\n原始 Mask 不变；修正单独保存。")
        except Exception as exc:self.preview.clear();self.details.setText(f'{type(exc).__name__}: {exc}')

    def select_range(self):
        self.items.clearSelection()
        for i,row in enumerate(self.bundle.candidates):
            if not self.items.item(i).isHidden() and self.first.value()<=row['frame_one_based']<=self.last.value():self.items.item(i).setSelected(True)

    def apply_review(self,decision,*,correction_path=None):
        try:
            ids=tuple(self.selected_ids());pin=(self.bundle_path,self.bundle.payload['bundle_hash'])
            if not ids:raise ValueError('先选择要处理的候选；当前预览不等于选区')
            if decision!='UNREVIEWED' and not self._seen_effective_masks(ids):
                raise ValueError('请先逐一打开所选候选的有效 Mask；一张预览不能代替批量检查。有修正时切换到人工修正 Mask。')
            if not self.inspected.isChecked():raise ValueError('请明确确认已逐一检查本次选中的候选')
            if len(ids)>1:
                text={'QUALIFIED':'记录合格','NEEDS_CORRECTION':'记录待修正','REJECTED':'记录拒绝','UNREVIEWED':'撤销审核'}[decision]
                if QMessageBox.question(self,text,self.target_text(ids)+'\n仅处理这些候选；不会批准其他帧或删除已入库素材。',
                        QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            if set(ids)!=set(self.selected_ids()) or pin!=(self.bundle_path,self.bundle.payload['bundle_hash']):raise ValueError('选区或批次已变化，请重新检查')
            self.library=self.store.review_mask_candidates(self.bundle_path,ids,decision=decision,
                visibility=self.visibility.currentData(),class_name=self.class_name.currentData() or '',inspected=self.inspected.isChecked(),
                correction_path=correction_path,expected_revision=self.library.revision,source_root=self.source_root)
            self.inspected.setChecked(False);self.refresh()
        except Exception as exc:QMessageBox.warning(self,'审核未保存',f'{type(exc).__name__}: {exc}')

    def correct_classes(self):
        dialog=MaskClassCorrectionDialog(self.store,self)
        dialog.exec();self.refresh()

    def load_correction(self):
        if len(self.selected_ids())!=1:
            QMessageBox.warning(self,'修正 Mask','先只选择一个候选。修正需同尺寸、非空、0/255二值PNG。');return
        path,_=QFileDialog.getOpenFileName(self,'选择人工修正的全帧 Mask（原始 Mask 保留）','','PNG (*.png)')
        if path:self.apply_review('NEEDS_CORRECTION',correction_path=path)

    def import_selected(self):
        try:
            from automation_studio.reviewed_mask_assets import prepare_reviewed_asset
            ids=tuple(self.selected_ids());pin=(self.bundle_path,self.bundle.payload['bundle_hash'])
            if not ids:raise ValueError('先选择候选；当前预览不等于选区')
            library=self.store.load();eligible=[];excluded=[]
            for identity in ids:
                row=self.bundle.candidate(identity);receipt=library.extras.get(REVIEW_KEY,{}).get(identity,{})
                try:
                    if receipt.get('decision') == 'QUALIFIED':
                        self.store.require_mask_class(receipt.get('semantic_class_name', ''), historical=True)
                    prepare_reviewed_asset(self.bundle,row,receipt,self.store.project_root)
                except ValueError as exc:excluded.append((row['frame_one_based'],str(exc)));continue
                source=self.bundle.payload['source']
                duplicate=any((p:=a.extras.get('reviewed_mask_provenance',{})).get('frame_id')==row['frame_id']
                    and p.get('rgb_sha256')==row['rgb_sha256']
                    and p.get('source',{}).get('video_sha256')==source['video_sha256']
                    and all(p.get('review',{}).get(key)==receipt.get(key) for key in
                        ('effective_mask_sha256','semantic_class_name','visibility')) for a in library.assets)
                if duplicate:excluded.append((row['frame_one_based'],'同源帧已入库（相同有效 Mask、类别及可见性）；本次不重复导入'))
                else:eligible.append(identity)
            message=self.target_text(ids)+f'\n可正式导入 {len(eligible)} 项；排除 {len(excluded)} 项。\n'
            from collections import Counter
            counts=Counter(library.extras[REVIEW_KEY][i]['semantic_class_name'] for i in eligible)
            message+='类别：'+('，'.join(f'{name} × {count}' for name,count in sorted(counts.items())) or '无')+'\n'
            message+='导入帧号：'+self.frame_numbers(eligible)+'\n'
            message+='\n'.join(f'排除 Frame {number}：{reason}' for number,reason in excluded)
            message+='\n仅导入上述已审核合格项；不写训练标注，不自动训练。'
            if any('MASK_REVIEW_CLASS_NOT_IN_DATASET' in reason for _,reason in excluded):
                raise ValueError(message+'\n类别不匹配，整次导入停止。请点击“纠正历史误填类别…”预检并确认。')
            if not eligible:QMessageBox.information(self,'无可导入素材',message);return
            if QMessageBox.question(self,'确认导入审核素材',message,QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            if set(ids)!=set(self.selected_ids()) or pin!=(self.bundle_path,self.bundle.payload['bundle_hash']):raise ValueError('选区或批次已变化，请重新检查')
            result=self.store.import_reviewed_masks(self.bundle_path,eligible,expected_revision=library.revision,source_root=self.source_root)
            self.library=result.library;self.refresh()
            QMessageBox.information(self,'素材已提交',f'新增 {len(result.imported_assets)}，已存在 {len(result.deduplicated_asset_ids)}。\n'
                '尚需明确类别映射与真正无目标背景审核，不能直接认定合成资格。')
        except Exception as exc:QMessageBox.warning(self,'导入已拒绝',f'{type(exc).__name__}: {exc}')

    def import_real_frames(self):
        from automation_studio.training_dataset_project import AnnotationProjectStore
        from automation_studio.reviewed_mask_assets import import_reviewed_scene_annotations,require_separate_destination
        import uuid
        ids=self.selected_ids()
        if not ids:return
        if not self._seen_effective_masks(ids):
            QMessageBox.warning(self,'先查看原画面','请逐一打开所选候选的完整原画面，复核受控角色身份及有无漏标；缩略图不能代替整景检查。');return
        path=QFileDialog.getExistingDirectory(self,'选择独立的真实标注 Dataset（可选空目录）',str(self.store.project_root))
        if not path:return
        try:
            destination=Path(path).resolve();require_separate_destination(self.bundle,destination)
            if Path(self.bundle.payload['dataset_locator']).resolve().is_relative_to(destination):raise ValueError('来源与目标 Dataset 必须独立')
            library=self.store.load();reviews=library.extras.get(REVIEW_KEY,{})
            names={reviews.get(i,{}).get('semantic_class_name','') for i in ids}
            if len(names)!=1 or not next(iter(names)):raise ValueError('先将选中候选按同一显式类别审核合格')
            name=next(iter(names));store=AnnotationProjectStore(destination)
            exists=store.path.is_file()
            if not exists and any(destination.iterdir()):raise ValueError('新 Dataset 必须选择空目录；不会接管非空目录')
            dialog=QDialog(self);dialog.setWindowTitle('人工真实标注及来源划分');layout=QVBoxLayout(dialog)
            label=QLabel(f'目标：{destination}\n类别：{name}\n帧号：{self.frame_numbers(ids)}\n{len(ids)} 个完整原场景将复制为 PNG，BBox 使用已审核的有效 Mask。\n'
                '同一视频及其素材衍生图只能属于一个集合。验证/测试须使用另一独立录像；片段号或转码后文件不同不自动证明独立，仍需人工确认原始来源。',dialog);label.setWordWrap(True);layout.addWidget(label)
            partition=QComboBox(dialog);partition.setObjectName('realFramePartition')
            for text,key in [('训练来源','train'),('独立真实验证来源','val'),('独立真实测试来源','test')]:partition.addItem(text,key)
            layout.addWidget(partition)
            checked=QCheckBox('已复核每张整景：Mask 属于受控角色，且该类别全部实例均被覆盖，没有其他漏标目标',dialog)
            checked.setObjectName('realFrameFullSceneReviewed');layout.addWidget(checked)
            buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel,dialog);layout.addWidget(buttons)
            buttons.button(QDialogButtonBox.Ok).setEnabled(False);checked.toggled.connect(buttons.button(QDialogButtonBox.Ok).setEnabled)
            buttons.accepted.connect(dialog.accept);buttons.rejected.connect(dialog.reject)
            if dialog.exec()!=QDialog.Accepted:return
            if not checked.isChecked():return
            # Qualification before creating a new destination: no unreviewed placeholders.
            from automation_studio.reviewed_mask_assets import prepare_reviewed_asset
            for identity in ids:prepare_reviewed_asset(self.bundle,self.bundle.candidate(identity),reviews.get(identity,{}),self.store.project_root)
            if not exists:store.create(project_id='annotation.'+uuid.uuid4().hex,display_name='Reviewed real video frames',classes=[name])
            project=store.load()
            result=import_reviewed_scene_annotations(store,self.store,self.bundle_path,ids,partition=partition.currentData(),
                full_scene_reviewed=True,expected_revision=project.revision,expected_project_hash=project.project_hash,expected_library_revision=library.revision,source_root=self.source_root)
            QMessageBox.information(self,'真实标注已提交',f'新增 {len(result.imported_frame_ids)}，复用 {len(result.reused_frame_ids)}；来源划分：{partition.currentData()}。\n'
                '未训练、未批准模型；缺少独立验证来源时 Snapshot 将拒绝自动凑验证集。')
        except Exception as exc:QMessageBox.warning(self,'真实标注未全部完成',f'{type(exc).__name__}: {exc}\n若已创建独立 Dataset，保留其实际登记，请刷新核对。')


class MaskClassCorrectionDialog(QDialog):
    """Explicit metadata amendment in the existing library, never re-review masks."""
    def __init__(self,store,parent=None):
        super().__init__(parent);self.store=store;self.plan=None
        self.setWindowTitle('历史审核类别纠正（不重做 Mask）');self.resize(900,650)
        layout=QVBoxLayout(self)
        note=QLabel('仅纠正已人工审核合格记录的类别误填；不批准未审核候选。\n'
            '已入库素材新增正确类别版本，旧 asset_id / 原审核 / 像素保留；已有配方、Snapshot、模型不改写。',self)
        note.setWordWrap(True);layout.addWidget(note)
        form=QHBoxLayout();form.addWidget(QLabel('误填的旧类别',self));self.source=QComboBox(self)
        self.source.setObjectName('maskCorrectionSource');self.source.addItem('请选择误填类别',None)
        from collections import Counter
        library=store.load();counts=Counter(r.get('semantic_class_name','') for r in library.extras.get(REVIEW_KEY,{}).values()
            if r.get('decision')=='QUALIFIED')
        for name,n in sorted(counts.items()):self.source.addItem(f'{name} × {n}',name)
        form.addWidget(self.source);form.addWidget(QLabel('正确目标类别（不是备注）',self));self.target=QComboBox(self)
        self.target.setObjectName('maskCorrectionTarget')
        for c in store.annotation_store.load(verify_frame_files=False).classes:self.target.addItem(c.name,c.name)
        form.addWidget(self.target);layout.addLayout(form)
        self.summary=QLabel('先选择旧类别；不会自动迁移其他类别。',self);self.summary.setWordWrap(True);layout.addWidget(self.summary)
        self.rows=QListWidget(self);self.rows.setObjectName('maskCorrectionPreview');layout.addWidget(self.rows,1)
        self.confirmed=QCheckBox('我确认以上全部记录仅类别误填；原有人工身份、Mask 与可见性审核仍有效',self)
        self.confirmed.setObjectName('maskCorrectionConfirmed');layout.addWidget(self.confirmed)
        self.apply_button=QPushButton('确认纠正上述类别…',self);self.apply_button.setObjectName('applyMaskClassCorrection')
        self.apply_button.setEnabled(False);self.apply_button.clicked.connect(self.apply);layout.addWidget(self.apply_button)
        rollback=QPushButton('回退最近一次改类…（仅未产生后续工作时）',self);rollback.clicked.connect(self.rollback);layout.addWidget(rollback)
        cancel=QPushButton('取消 / 关闭',self);cancel.clicked.connect(self.reject);layout.addWidget(cancel)
        self.source.currentIndexChanged.connect(self.preview);self.target.currentIndexChanged.connect(self.preview)
        self.confirmed.toggled.connect(lambda v:self.apply_button.setEnabled(v and self.plan is not None))

    def preview(self):
        self.plan=None;self.confirmed.setChecked(False);self.apply_button.setEnabled(False);self.rows.clear()
        if self.source.currentData() is None:return
        try:
            p=self.store.preview_mask_class_correction(self.source.currentData(),self.target.currentData())
            self.plan=p
            self.summary.setText(f"{p['source_class']} → {p['target_class']} × {p['review_count']} 条审核；"
                f"{len(p['asset_replacements'])} 份素材新增版本，旧素材保留。\n"
                f"历史 Dataset 引用 {len(p['historically_referenced_assets'])} 份旧素材（不改写）。\n目标：{self.store.project_root}")
            by_id={r['candidate_id']:[] for r in p['frames']}
            for r in p['frames']:by_id[r['candidate_id']].append(r)
            for cid in p['candidate_ids']:
                rows=by_id.get(cid,[])
                text='；'.join(f"Frame {r['frame']} · {r['sequence_id']}\n{r['old_asset_id']} → {r['new_asset_id']}" for r in rows)
                self.rows.addItem((text or '未入库审核记录')+'\n'+cid)
        except Exception as exc:self.summary.setText(f'预检拒绝：{type(exc).__name__}: {exc}')

    def apply(self):
        if self.plan is None or not self.confirmed.isChecked():return
        p=self.plan
        text=self.summary.text()+'\n\n先备份元数据，再经 CAS 原子提交。旧像素、原审核及历史引用均保留。是否确认？'
        if QMessageBox.question(self,'确认人工类别纠正',text,QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        try:
            library=self.store.correct_mask_review_classes(p,confirmed=True)
            self.summary.setText(f'类别纠正已提交，素材库 revision {library.revision}。未训练，未修改历史 Dataset / Snapshot。')
            self.plan=None;self.confirmed.setChecked(False);self.apply_button.setEnabled(False)
            QMessageBox.information(self,'类别已纠正',self.summary.text());self.accept()
        except Exception as exc:self.summary.setText(f'未提交：{type(exc).__name__}: {exc}；重新打开以刷新预检。')

    def rollback(self):
        from automation_studio.asset_dataset_importer import MASK_CLASS_CORRECTIONS
        try:
            library=self.store.load();history=library.extras.get(MASK_CLASS_CORRECTIONS,{})
            choices=[(k,h) for k,h in history.items() if h['status']=='APPLIED']
            if not choices:raise ValueError('没有可回退的改类记录')
            key,h=max(choices,key=lambda x:x[1]['committed_revision'])
            message=f"{h['source_class']} ← {h['target_class']}；恢复 {h['review_count']} 条原审核。\n"
            message+='仅允许紧接本次改类、Dataset 未变化且新增素材未被引用时回退。\n不删除任何像素文件；后续工作或引用存在时拒绝。'
            if QMessageBox.question(self,'确认回退类别纠正',message,QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            self.store.rollback_mask_class_correction(key,expected_revision=library.revision,
                expected_hash=library.library_hash,confirmed=True)
            self.accept()
        except Exception as exc:QMessageBox.warning(self,'回退已拒绝',f'{type(exc).__name__}: {exc}')


class _VideoMaskProposalTask(QThread):
    completed=Signal(str)
    failed=Signal(str)

    def __init__(self,operation,parent=None):
        super().__init__(parent);self.operation=operation

    def run(self):
        try:self.completed.emit(str(self.operation(self.isInterruptionRequested)))
        except Exception as exc:self.failed.emit(f'{type(exc).__name__}: {exc}')


class VideoWorkflowResourcesDialog(QDialog):
    """One form over existing Project Index/Context and explicit Recovery."""
    def __init__(self,project_manifest,*,source_root=None,library_root=None,parent=None):
        super().__init__(parent)
        from automation_studio.koyori_project_video_resources import (VIDEO_RESOURCE_ROLES,VIDEO_RESOURCE_LABELS,
            resource_form_paths,ROLE_REPLAY_DATASET,ROLE_REVIEWED_ASSET_LIBRARY)
        self.project_manifest=project_manifest;self.fields={};self.labels={}
        self.setWindowTitle('项目视频素材资源');self.resize(850,600);layout=QVBoxLayout(self)
        self.identity=QLabel(self);self.identity.setWordWrap(True);layout.addWidget(self.identity)
        self.status=QLabel('只记住资源引用；不改变训练 Dataset、不运行模型、不批准或导入候选。SAM2 可稍后配置。',self)
        self.status.setWordWrap(True);layout.addWidget(self.status)
        for role in VIDEO_RESOURCE_ROLES:
            layout.addWidget(QLabel(VIDEO_RESOURCE_LABELS[role],self));row=QHBoxLayout()
            field=QLineEdit(self);field.setObjectName('videoResourcePath_'+role);self.fields[role]=field;row.addWidget(field)
            choose=QPushButton('选择…',self);choose.setObjectName('videoResourceBrowse_'+role)
            choose.clicked.connect(lambda _=False,r=role:self.choose(r));row.addWidget(choose)
            repair=QPushButton('修复已选位置',self);repair.setToolTip('验证已选路径是否为同一资源，通过后更新项目中的引用。')
            repair.clicked.connect(lambda _=False,r=role:self.relink(r));row.addWidget(repair);layout.addLayout(row)
            label=QLabel(self);label.setWordWrap(True);self.labels[role]=label;layout.addWidget(label)
        buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel,self)
        buttons.button(QDialogButtonBox.Save).setObjectName('saveVideoProjectResources')
        buttons.accepted.connect(self.save);buttons.rejected.connect(self.reject);layout.addWidget(buttons)
        self.reload()
        for role,value in ((ROLE_REPLAY_DATASET,source_root),(ROLE_REVIEWED_ASSET_LIBRARY,library_root)):
            if value and not self.fields[role].text():self.fields[role].setText(str(value))

    def manifest(self):return self.project_manifest() if callable(self.project_manifest) else self.project_manifest

    def reload(self):
        from automation_studio.koyori_project_context import load_project_context_store
        from automation_studio.koyori_project_video_resources import resource_form_paths
        store=load_project_context_store(self.manifest());self.context=store.load()
        self.index_revision=store.asset_index_store.load().index.index_revision
        self.scope=(store.manifest_document.manifest_path.resolve(),self.context.project_id)
        self.identity.setText(f'当前 Project：{self.context.project_id}\n{store.project_root}')
        for role,result in resource_form_paths(self.manifest()).items():
            self.fields[role].setText(str(result.path or ''))
            self.labels[role].setText(result.status+(' · '+result.reason if result.reason else ''))

    def check_scope(self):
        from automation_studio.koyori_project_manifest import load_koyori_project_manifest
        d=load_koyori_project_manifest(self.manifest())
        if (d.manifest_path.resolve(),d.manifest.project_id)!=self.scope:raise ValueError('Project 已切换；本窗口不会修改另一项目，请重新打开。')

    def choose(self,role):
        from automation_studio.koyori_project_video_resources import VIDEO_RESOURCE_LABELS,ROLE_VIDEO_MASK_ENVIRONMENT
        picker=QFileDialog(self,'选择'+VIDEO_RESOURCE_LABELS[role],self.fields[role].text())
        picker.setObjectName('videoResourcePicker_'+role);picker.setOption(QFileDialog.DontUseNativeDialog,True)
        picker.setAcceptMode(QFileDialog.AcceptOpen)
        picker.setFileMode(QFileDialog.ExistingFile if role==ROLE_VIDEO_MASK_ENVIRONMENT else QFileDialog.Directory)
        if role==ROLE_VIDEO_MASK_ENVIRONMENT:picker.setNameFilter('JSON (*.json)')
        else:picker.setOption(QFileDialog.ShowDirsOnly,True)
        path=''
        try:
            if picker.exec()==QFileDialog.Accepted:
                selected=picker.selectedFiles()
                if len(selected)!=1:raise ValueError('请选择一个明确的资源路径')
                path=selected[0]
        finally:picker.deleteLater()
        if path:self.fields[role].setText(path);self.labels[role].setText('待核验；点击保存后才更新本项目默认选择。')

    def save(self):
        from automation_studio.koyori_project_video_resources import save_video_resources,VIDEO_RESOURCE_LABELS
        try:
            self.check_scope();paths={r:f.text().strip() for r,f in self.fields.items()}
            text='\n'.join(VIDEO_RESOURCE_LABELS[r]+'：'+(p or '稍后配置') for r,p in paths.items())
            if QMessageBox.question(self,'保存本项目资源选择？',text+'\n不改变训练 Dataset 关联，不运行或批准模型。输出目录将保存一个目录身份标识。',
                    QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            save_video_resources(self.manifest(),paths,expected_project_id=self.context.project_id,
                expected_context_revision=self.context.context_revision,expected_index_revision=self.index_revision)
            self.accept()
        except Exception as exc:self.status.setText(f'配置未保存：{type(exc).__name__}: {exc}；请检查路径或重新打开以刷新修订。')

    def relink(self,role):
        from automation_studio.koyori_project_video_resources import relink_video_resource,inspect_video_resource
        from automation_studio.koyori_project_recovery import commit_project_asset_relink
        try:
            self.check_scope();path=inspect_video_resource(role,self.fields[role].text(),project_id=self.context.project_id)[0]
            preview=relink_video_resource(self.manifest(),role,path)
            if not preview.can_commit:raise ValueError(f'{preview.status}: {preview.reason}')
            commit_project_asset_relink(self.manifest(),role,path,confirmed_preview=preview);self.reload()
        except Exception as exc:self.status.setText(f'未修复引用：{type(exc).__name__}: {exc}')


class VideoMaskAcquisitionDialog(QDialog):
    """Small data acquisition dialog shared by Replay and Asset Importer."""
    def __init__(self,library_store=None,source_root=None,sequence_id='',parent=None,project_manifest=None):
        super().__init__(parent);self.library_store=library_store;self.source_root=Path(source_root) if source_root else None
        self.project_manifest=project_manifest;self._project_scope=None
        self.task=None;self.index_path=None;self._closing=False
        self.setWindowTitle('视频追踪候选 → 多样性挑选 → 人工审核');self.resize(780,560);layout=QVBoxLayout(self)
        note=QLabel('不训练、不产生输入、不自动审核。新推理复用现有离线 SAM2、单个人工首框、最多150帧、Health/显存/温度准入。\n'
            '丢失之后不自动找回资格；异常段保留拒绝，重新出现须在原攻略教学中确认新首框后另开一段。\n'
            '建议分房间/动作/方向采集独立录像；视觉距离不证明动作类别或玩家身份。',self);note.setWordWrap(True);layout.addWidget(note)
        self.seed=QComboBox(self);self.seed.setObjectName('videoMaskSeed');layout.addWidget(self.seed)
        self.source_label=QLabel(str(self.source_root or '未选择录像来源'),self);self.source_label.setWordWrap(True);layout.addWidget(self.source_label)
        self.source_button=QPushButton('选择已有录像 Dataset…',self);self.source_button.clicked.connect(self.choose_source);layout.addWidget(self.source_button)
        if self.source_root:self.load_source(self.source_root,sequence_id)
        self.first=QSpinBox(self);self.last=QSpinBox(self)
        for spin in (self.first,self.last):spin.setRange(1,10000000)
        row=QHBoxLayout();row.addWidget(QLabel('起止帧（真实全局帧号）'));row.addWidget(self.first);row.addWidget(self.last);layout.addLayout(row)
        def seed_changed(*args):
            value=self.seed.currentData()
            if value:self.first.setValue(value[1]);self.last.setValue(min(value[2],value[1]+59))
        self.seed.currentIndexChanged.connect(seed_changed);seed_changed()
        self.maximum=QSpinBox(self);self.maximum.setRange(1,60);self.maximum.setValue(40)
        self.difference=QDoubleSpinBox(self);self.difference.setDecimals(3);self.difference.setRange(.001,1);self.difference.setValue(.008)
        row=QHBoxLayout();row.addWidget(QLabel('最多候选（每批≤20）'));row.addWidget(self.maximum);row.addWidget(QLabel('最低外观差异'));row.addWidget(self.difference);layout.addLayout(row)
        self.assets=QLineEdit(self);self.assets.setPlaceholderText('现有 SAM2 环境 assets.json（不下载或切换模型）');layout.addWidget(self.assets)
        choose_assets=QPushButton('选择现有离线模型配置…',self)
        def assets_path():
            if self.project_manifest is not None and not self.advanced.isChecked():
                self.configure_resources();return
            path,_=QFileDialog.getOpenFileName(self,'选择已验证 SAM2 环境描述','','JSON (*.json)')
            if path:self.assets.setText(path)
        choose_assets.clicked.connect(assets_path);layout.addWidget(choose_assets)
        self.run_button=QPushButton('从所选首框离线传播并挑选…',self);self.run_button.setObjectName('produceVideoMaskCandidates')
        self.saved_button=QPushButton('从已有离线结果按范围挑选…',self);self.saved_button.setObjectName('selectSavedMaskCandidates')
        self.run_button.setEnabled(self.seed.count()>0);self.run_button.clicked.connect(lambda:self.start(False))
        self.saved_button.clicked.connect(lambda:self.start(True));layout.addWidget(self.run_button);layout.addWidget(self.saved_button)
        self.review_button=QPushButton('打开候选批次审核 / 真实 BBox 导入…',self);self.review_button.setEnabled(False);self.review_button.clicked.connect(self.review);layout.addWidget(self.review_button)
        self.status=QLabel('新录像：先在原 Replay → 攻略教学设置范围及人工已审核 player 首框。已有结果可直接读取。',self)
        self.status.setWordWrap(True);self.status.setTextInteractionFlags(Qt.TextSelectableByMouse);layout.addWidget(self.status)
        self.resources_status=QLabel(self);self.resources_status.setWordWrap(True);layout.addWidget(self.resources_status)
        self.resources_button=QPushButton('本项目资源配置 / 重新选择…',self)
        self.resources_button.setObjectName('videoProjectResources');self.resources_button.clicked.connect(self.configure_resources)
        self.resources_button.setEnabled(project_manifest is not None);layout.addWidget(self.resources_button)
        self.advanced=QCheckBox('Advanced：本次手动覆盖路径（不保存为项目配置）',self);layout.addWidget(self.advanced)
        self.advanced.setChecked(project_manifest is None)
        self.assets.setReadOnly(project_manifest is not None)
        self.advanced.toggled.connect(lambda value:self.assets.setReadOnly(not value))
        self.library_override_button=QPushButton('Advanced：本次审核素材库…',self)
        self.library_override_button.setEnabled(self.advanced.isChecked())
        self.advanced.toggled.connect(self.library_override_button.setEnabled)
        self.library_override_button.clicked.connect(self.choose_library_override);layout.addWidget(self.library_override_button)
        self.history=QComboBox(self);self.history.setObjectName('videoCandidateHistory');layout.addWidget(self.history)
        self.history.activated.connect(self.open_history)
        cancel=QPushButton('取消当前工作 / 关闭',self);cancel.clicked.connect(self.reject);layout.addWidget(cancel)
        if project_manifest is not None:self.apply_project_resources()

    def manifest(self):return self.project_manifest() if callable(self.project_manifest) else self.project_manifest

    def apply_project_resources(self):
        from automation_studio.koyori_project_context import load_project_context_store
        from automation_studio.koyori_project_video_resources import (resource_form_paths,candidate_history,
            ROLE_REPLAY_DATASET,ROLE_REVIEWED_ASSET_LIBRARY,ROLE_VIDEO_MASK_ENVIRONMENT,VIDEO_RESOURCE_LABELS)
        try:
            store=load_project_context_store(self.manifest());scope=(str(store.manifest_document.manifest_path),store.load().project_id)
            if self._project_scope is not None and self._project_scope!=scope:raise ValueError('Project 已切换；关闭并重新打开采集窗口。')
            self._project_scope=scope;self.resources=resource_form_paths(self.manifest())
            states={'RESOLVED':'可用','UNSET':'未配置','BLOCKED':'不可用'}
            self.resources_status.setText('本项目 '+scope[1]+'\n'+'\n'.join(VIDEO_RESOURCE_LABELS[r.role]+'：'+states[r.status]+' '+str(r.path or r.reason) for r in self.resources.values()))
            if self.source_root is None and self.resources[ROLE_REPLAY_DATASET].path:self.load_source(self.resources[ROLE_REPLAY_DATASET].path)
            lib=self.resources[ROLE_REVIEWED_ASSET_LIBRARY].path
            if lib:
                from automation_studio.asset_dataset_importer import TrainingAssetLibraryStore
                self.library_store=TrainingAssetLibraryStore(lib)
            elif self.resources[ROLE_REVIEWED_ASSET_LIBRARY].status!='UNSET':self.library_store=None
            self.assets.setText(str(self.resources[ROLE_VIDEO_MASK_ENVIRONMENT].path or ''))
            self.history.clear();self.history.addItem('已保存的本项目候选批次…',None)
            if self.source_root:
                for path in candidate_history(self.manifest(),self.source_root):self.history.addItem(str(path),str(path))
        except Exception as exc:self.resources={};self.resources_status.setText(f'项目资源不可用：{type(exc).__name__}: {exc}')

    def choose_library_override(self):
        path=QFileDialog.getExistingDirectory(self,'本次审核素材库 Dataset 根目录（含 annotation_project.json，不是候选目录）')
        if not path:return
        try:
            from automation_studio.asset_dataset_importer import TrainingAssetLibraryStore
            store=TrainingAssetLibraryStore(path);store.load();self.library_store=store
            self.resources_status.setText('Advanced 本次审核素材库：'+str(store.project_root)+'\n未改变 Project 默认选择。')
        except Exception as exc:self.failed(f'素材库未切换；请选择 Dataset 根目录：{type(exc).__name__}: {exc}')

    def configure_resources(self):
        if self.task is not None and self.task.isRunning():return False
        try:
            d=VideoWorkflowResourcesDialog(self.project_manifest,source_root=self.source_root,
                library_root=self.library_store.project_root if self.library_store else None,parent=self)
            previous=getattr(self,'resources',{}).get('replay_dataset')
            if d.exec()!=QDialog.Accepted:return False
            if str(previous.path if previous else '')!=d.fields['replay_dataset'].text():self.source_root=None
            self.apply_project_resources();return True
        except Exception as exc:self.failed(f'{type(exc).__name__}: {exc}');return False

    def require_resources(self,*,environment=False):
        if self.project_manifest is None:return True
        from automation_studio.koyori_project_context import load_project_context_store
        store=load_project_context_store(self.manifest())
        if self._project_scope!=(str(store.manifest_document.manifest_path),store.load().project_id):
            raise ValueError('Project 已切换；关闭并重新打开采集窗口。')
        if self.advanced.isChecked():return True
        from automation_studio.koyori_project_video_resources import VIDEO_RESOURCE_ROLES
        self.apply_project_resources()
        wanted=[r for r in VIDEO_RESOURCE_ROLES if environment or r!='video_mask_environment']
        if any(r not in self.resources or self.resources[r].path is None for r in wanted):
            if not self.configure_resources():return False
        if any(r not in self.resources or self.resources[r].path is None for r in wanted):raise ValueError('请先完成有效项目资源配置；不会猜测路径或回退到其他 Dataset。')
        return True

    def open_history(self,index):
        path=self.history.itemData(index)
        if path:self.index_path=Path(path);self.review()

    def load_source(self,root,sequence_id=''):
        from automation_studio.training_dataset_project import AnnotationProjectStore
        from automation_studio.gameplay_strategy_teaching import teaching_records,sequence_frames,validate_teaching_reference,frame_position
        root=Path(root).resolve();project=AnnotationProjectStore(root,read_only=True).load();entries=[]
        for record in teaching_records(project):
            if sequence_id and record.sequence_id!=sequence_id:continue
            _lo,hi=validate_teaching_reference(project,record,root=root);frames=sequence_frames(project,record.sequence_id)
            for seed in record.spatial_keyframes:
                if seed.role=='player' and seed.origin=='manual' and seed.review=='human_reviewed':
                    number=frame_position(frames,seed.frame_id)+1
                    if number<=hi:entries.append((record.record_id,number,hi+1))
        self.source_root=root;self.seed.clear()
        self.index_path=None
        if hasattr(self,'review_button'):self.review_button.setEnabled(False)
        for value in entries:self.seed.addItem(f'{value[0]} · 人工 player 首框 Frame {value[1]}',value)
        self.source_label.setText(f'{root}\n{project.project_id} · 已审核人工首框 {len(entries)}')
        if hasattr(self,'run_button'):self.run_button.setEnabled(bool(entries))

    def choose_source(self):
        if self.task is not None and self.task.isRunning():return
        if self.project_manifest is not None and not self.advanced.isChecked():
            self.configure_resources();return
        path=QFileDialog.getExistingDirectory(self,'选择含 annotation_project.json 的真实录像资源目录')
        if path:
            try:self.load_source(path)
            except Exception as exc:
                self.source_root=None;self.seed.clear();self.index_path=None
                self.run_button.setEnabled(False);self.review_button.setEnabled(False)
                self.source_label.setText('录像来源无效；先重新选择有效来源')
                self.failed(f'{type(exc).__name__}: {exc}')

    def start(self,saved):
        from automation_studio.gameplay_spatial_teaching import run_window
        from automation_studio.reviewed_mask_assets import prepare_candidate_batches
        import json,uuid
        if self.task is not None and self.task.isRunning():return
        try:
            if not self.require_resources(environment=not saved):return
            directory=None
            if saved:
                path=QFileDialog.getExistingDirectory(self,'选择含 window.json 与 A2.analysed.json 的离线结果')
                if not path:return
                directory=Path(path);manifest=json.loads((directory/'window.json').read_text('utf-8'))
                if self.source_root:
                    from automation_studio.gameplay_spatial_teaching import validate_prepared
                    validate_prepared(manifest,directory,source_root=self.source_root)
                if not (manifest['frames'][0]['frame_one_based']<=self.first.value()<self.last.value()<=manifest['frames'][-1]['frame_one_based']):
                    self.first.setValue(manifest['frames'][0]['frame_one_based']);self.last.setValue(manifest['frames'][-1]['frame_one_based'])
            else:
                if not self.seed.currentData() or not Path(self.assets.text()).is_file():raise ValueError('请选择有效人工首框及现有 SAM2 环境描述')
                if self.project_manifest is not None:
                    from automation_studio.gameplay_spatial_teaching import inspect_sam2_environment
                    inspect_sam2_environment(self.assets.text(),persistent=True)
            first,last=self.first.value(),self.last.value()
            if not 1<=last-first<=149:raise ValueError('每次选择2–150帧；失败区段需新人工首框另开一段')
            if self.project_manifest is not None and not self.advanced.isChecked():
                from automation_studio.koyori_project_video_resources import new_candidate_output
                output=new_candidate_output(self.manifest(),self.source_root)
            else:
                parent=QFileDialog.getExistingDirectory(self,'选择全新候选输出的父目录（不写来源 Dataset）')
                if not parent:return
                output=Path(parent)/('video-candidates-'+uuid.uuid4().hex[:12])
            seed=self.seed.currentData();assets=self.assets.text();maximum=self.maximum.value();difference=self.difference.value();source_root=self.source_root
            project_id=self._project_scope[1] if self._project_scope else None
            if QMessageBox.question(self,'确认离线候选采集',f'范围 {first}–{last}，最多 {maximum} 个未审核候选。\n输出：{output}\n'
                    +('只读取已保存的离线 Mask，不运行模型。' if saved else '将尝试一次有界 SAM2 推理；Health/资源拒绝即停止，不重试。'),
                    QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            def operation(cancelled):
                if directory is None:
                    run_window(source_root,record_id=seed[0],first_frame=first,last_frame=last,output=output/'tracking',
                        assets_path=assets,frame_budget=60 if last-first<60 else 150,cancelled=cancelled)
                    source=output/'tracking'
                else:source=directory
                return prepare_candidate_batches(source,output/'review' if directory is None else output,
                    first_frame=first,last_frame=last,maximum=maximum,minimum_difference=difference,cancelled=cancelled,project_id=project_id,source_root=source_root)
            self.source_button.setEnabled(False);self.run_button.setEnabled(False);self.saved_button.setEnabled(False);self.review_button.setEnabled(False)
            self.resources_button.setEnabled(False);self.advanced.setEnabled(False)
            self.library_override_button.setEnabled(False)
            self.status.setText('正在离线采集；结果均为未审核候选…')
            self.task=_VideoMaskProposalTask(operation,self);self.task.completed.connect(self.completed);self.task.failed.connect(self.failed)
            self.task.finished.connect(self._task_finished);self.task.start()
        except Exception as exc:self.failed(f'{type(exc).__name__}: {exc}')

    def completed(self,path):
        import json
        self.index_path=Path(path);report=json.loads(self.index_path.read_text('utf-8'))
        self.status.setText(f"候选已保存（UNREVIEWED）：{path}\n"
            f"合格几何候选 {report['eligible']} → 差异挑选 {report['selected']}；异常/失踪后排除 {len(report['excluded'])}。\n"
            '未新增审核素材或训练标注。请打开审核批次；姿态覆盖和身份准确率仍 UNKNOWN。')
        self.review_button.setEnabled(True)
        if self.project_manifest is not None:self.apply_project_resources()

    def failed(self,message):self.status.setText('未完成：'+message+'\n不会自动重试或批准候选。')

    def _task_finished(self):
        self.source_button.setEnabled(True);self.run_button.setEnabled(self.seed.count()>0);self.saved_button.setEnabled(True)
        self.resources_button.setEnabled(self.project_manifest is not None);self.advanced.setEnabled(True)
        self.library_override_button.setEnabled(self.advanced.isChecked())
        if self._closing:super().reject()

    def review(self):
        if not self.index_path:return
        try:
            if not self.require_resources():return
            store=self.library_store
            if store is None:
                from automation_studio.asset_dataset_importer import TrainingAssetLibraryStore
                path=QFileDialog.getExistingDirectory(self,'选择已有独立审核素材库 Dataset（不修改源录像）')
                if not path:return
                store=TrainingAssetLibraryStore(path)
            MaskAssetReviewDialog(store,self.index_path,self,source_root=self.source_root).exec()
        except Exception as exc:self.failed(f'{type(exc).__name__}: {exc}')

    def reject(self):
        if self.task is not None and self.task.isRunning():
            self._closing=True;self.task.requestInterruption();self.status.setText('正在取消并释放离线进程；源数据和审核状态不变…');return
        super().reject()

    def closeEvent(self,event):
        if self.task is not None and self.task.isRunning():self.reject();event.ignore()
        else:super().closeEvent(event)
