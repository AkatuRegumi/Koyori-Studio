from __future__ import annotations

"""Layer 5G Qt synthetic dataset composer surface."""

import argparse
from io import BytesIO
from pathlib import Path
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QPen, QPixmap,QImage
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
    QFileDialog,
    QScrollArea,
)

from automation_studio import APP_NAME
from automation_studio.asset_dataset_importer import SPRITE_BLEND_MODES, TrainingAssetLibraryStore
from automation_studio.synthetic_dataset_composer import (
    ANNOTATED_BACKGROUND, TARGET_FREE_BACKGROUND, SyntheticCompositionProfile, SyntheticDatasetComposer,
    SyntheticDatasetComposerError,
    target_free_review_matches, _load_rgb,
)
from automation_studio.training_dataset_project import (
    ANNOTATED_BACKGROUND_REVIEW_KEY, TARGET_FREE_BACKGROUND_REVIEW_KEY, AnnotationProjectStore,
    TrainingDatasetProjectError,
    annotated_background_review_matches, background_annotation_sets,
)
from .styles import apply_modern_theme


class SyntheticDatasetComposerWindow(QMainWindow):
    def __init__(self, project_root: str | Path) -> None:
        super().__init__()
        self.project_root = Path(project_root).expanduser().resolve(strict=False)
        self.annotation_store = AnnotationProjectStore(self.project_root)
        self.asset_store = TrainingAssetLibraryStore(self.project_root)
        self.composer = SyntheticDatasetComposer(self.project_root)
        self.project = self.annotation_store.load(verify_frame_files=False)
        self.library = self.asset_store.load()
        self._selected_background_ids_state: set[str] = set()
        self.setWindowTitle(f"{APP_NAME} — Synthetic Dataset Composer")
        self.resize(1460, 900)
        self._build_ui()
        self._refresh_all()

    def _build_ui(self) -> None:
        root = QWidget(self)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(8, 8, 8, 8)

        left = QWidget(root)
        left.setMaximumWidth(360)
        left_layout = QVBoxLayout(left)
        title = QLabel("合成数据拼接", left)
        title.setStyleSheet("font-weight:600;")
        left_layout.addWidget(title)
        note = QLabel(
            "使用独立 Dataset 的背景与已审核素材，正式提交合成图片和 BBox 标签。"
            "无标注或空 Mask 都不证明背景没有目标；背景需要人工确认。"
            "本入口不训练、不推理模型、不产生输入；当前输出为 YOLO Detect BBox，不是 YOLO-Seg。",
            left,
        )
        note.setWordWrap(True)
        left_layout.addWidget(note)
        self.root_label=QLabel(str(self.project_root),left);self.root_label.setWordWrap(True)
        self.root_label.setTextInteractionFlags(Qt.TextSelectableByMouse);left_layout.addWidget(self.root_label)
        choose_root=QPushButton("选择独立素材库 Dataset…",left)
        choose_root.setToolTip("仅切换本工作台，不改变 Koyori Project 的 Training Dataset 关联。")
        choose_root.clicked.connect(self._choose_project_root);left_layout.addWidget(choose_root)
        import_backgrounds=QPushButton("导入待审核背景图片…",left)
        import_backgrounds.clicked.connect(self._import_backgrounds);left_layout.addWidget(import_backgrounds)

        facts = QGroupBox("输入素材与背景", left)
        facts_form = QFormLayout(facts)
        self.background_count = QLabel("0", facts)
        self.excluded_background_count = QLabel("0", facts)
        self.asset_count = QLabel("0", facts)
        self.asset_count.setWordWrap(True)
        self.asset_count.setObjectName('composerAssetEligibilitySummary')
        self.selected_background_count = QLabel("0", facts)
        self.class_combo = QComboBox(facts)
        self.background_mode = QComboBox(facts)
        self.background_mode.setObjectName("composerBackgroundMode")
        self.background_mode.addItem("无目标背景 · Target-free", TARGET_FREE_BACKGROUND)
        self.background_mode.addItem("已标注背景增强 · Annotated", ANNOTATED_BACKGROUND)
        facts_form.addRow("背景模式", self.background_mode)
        facts_form.addRow("背景候选", self.background_count)
        facts_form.addRow("不同模式或不符合条件", self.excluded_background_count)
        facts_form.addRow("已选背景", self.selected_background_count)
        choose_backgrounds = QPushButton("选择 / 审核背景…", facts)
        choose_backgrounds.setToolTip(
            "人工勾选本次合成允许使用的背景帧，并确认背景内没有漏标的同类目标。"
        )
        choose_backgrounds.clicked.connect(self._choose_backgrounds)
        facts_form.addRow("", choose_backgrounds)
        facts_form.addRow("可用素材", self.asset_count)
        facts_form.addRow("目标类别", self.class_combo)
        self.class_combo.currentIndexChanged.connect(self._target_class_changed)
        self.background_mode.currentIndexChanged.connect(self._background_mode_changed)
        left_layout.addWidget(facts)

        asset_select_box = QGroupBox("参与合成的目标素材", left)
        asset_select_layout = QVBoxLayout(asset_select_box)
        asset_select_note = QLabel(
            "仅勾选与当前目标类别通过正式校验的素材。灰色项不可选，可查看类别和拒绝原因；"
            "历史版本不参与全选，原数据保留。通用无类别素材仍需显式映射。",
            asset_select_box,
        )
        asset_select_note.setWordWrap(True)
        asset_select_layout.addWidget(asset_select_note)
        self.asset_selection = QListWidget(asset_select_box)
        self.asset_selection.setMaximumHeight(180)
        self.asset_selection.itemChanged.connect(
            lambda _item: self._update_generate_enabled()
        )
        asset_select_layout.addWidget(self.asset_selection)
        asset_button_row = QHBoxLayout()
        select_all_assets = QPushButton("全选可用", asset_select_box)
        select_all_assets.setToolTip("勾选所有当前类别下校验通过的素材。")
        clear_assets = QPushButton("清空勾选", asset_select_box)
        clear_assets.setToolTip("取消勾选列表中的所有素材。")
        select_all_assets.clicked.connect(self._select_all_assets)
        clear_assets.clicked.connect(self._clear_asset_selection)
        asset_button_row.addWidget(select_all_assets)
        asset_button_row.addWidget(clear_assets)
        asset_select_layout.addLayout(asset_button_row)
        left_layout.addWidget(asset_select_box)

        profile_box = QGroupBox("确定性合成参数", left)
        form = QFormLayout(profile_box)
        self.sample_count = QSpinBox(profile_box)
        self.sample_count.setRange(1, 10000)
        self.sample_count.setValue(16)
        form.addRow("生成张数", self.sample_count)
        self.seed = QSpinBox(profile_box)
        self.seed.setRange(-2_000_000_000, 2_000_000_000)
        self.seed.setValue(20260810)
        form.addRow("随机种子", self.seed)
        self.min_objects = QSpinBox(profile_box)
        self.min_objects.setRange(1, 16)
        self.min_objects.setValue(1)
        form.addRow("单帧最少目标", self.min_objects)
        self.max_objects = QSpinBox(profile_box)
        self.max_objects.setRange(1, 16)
        self.max_objects.setValue(2)
        form.addRow("单帧最多目标", self.max_objects)
        self.min_scale = QDoubleSpinBox(profile_box)
        self.min_scale.setRange(0.05, 8.0)
        self.min_scale.setSingleStep(0.05)
        self.min_scale.setValue(0.70)
        form.addRow("最小缩放", self.min_scale)
        self.max_scale = QDoubleSpinBox(profile_box)
        self.max_scale.setRange(0.05, 8.0)
        self.max_scale.setSingleStep(0.05)
        self.max_scale.setValue(1.30)
        form.addRow("最大缩放", self.max_scale)
        self.flip_probability = QDoubleSpinBox(profile_box)
        self.flip_probability.setRange(0.0, 1.0)
        self.flip_probability.setSingleStep(0.05)
        self.flip_probability.setValue(0.50)
        form.addRow("水平翻转概率", self.flip_probability)

        self.blend_mode = QComboBox(profile_box)
        self.blend_mode.setObjectName("composerBlendMode")
        self.blend_mode.addItem("沿用素材默认混合模式", None)
        for mode in SPRITE_BLEND_MODES:
            self.blend_mode.addItem(mode.title(), mode)
        form.addRow("混合模式", self.blend_mode)

        self.placement_mode = QComboBox(profile_box)
        self.placement_mode.addItem("地面下半区分布", "grounded_band")
        self.placement_mode.addItem("全画面随机分布", "full_frame")
        form.addRow("放置区域", self.placement_mode)

        self.anchor_y_min = QDoubleSpinBox(profile_box)
        self.anchor_y_min.setRange(0.0, 1.0)
        self.anchor_y_min.setSingleStep(0.05)
        self.anchor_y_min.setValue(0.55)
        form.addRow("地面 Y 下限", self.anchor_y_min)
        self.anchor_y_max = QDoubleSpinBox(profile_box)
        self.anchor_y_max.setRange(0.0, 1.0)
        self.anchor_y_max.setSingleStep(0.05)
        self.anchor_y_max.setValue(0.90)
        form.addRow("地面 Y 上限", self.anchor_y_max)

        self.max_iou = QDoubleSpinBox(profile_box)
        self.max_iou.setRange(0.0, 1.0)
        self.max_iou.setSingleStep(0.05)
        self.max_iou.setValue(0.25)
        self.max_iou.setToolTip("限制新增框与其他框的 IoU。已标注背景中也用同一上限限制单个素材对原目标的覆盖比例。")
        form.addRow("最大重叠 IoU", self.max_iou)
        left_layout.addWidget(profile_box)

        recall_preset = QPushButton("多目标高召回预设", left)
        recall_preset.setToolTip(
            "套用通用的多目标高召回合成参数：每帧 1–6 个目标、适度缩放多样性、低重叠，适合多单位场景。"
        )
        recall_preset.clicked.connect(self._apply_multi_instance_recall_preset)
        left_layout.addWidget(recall_preset)
        self.allow_partial=QCheckBox("明确允许部分可见素材（保留 PARTIAL 标记）",left)
        self.allow_partial.stateChanged.connect(lambda:self._update_generate_enabled());left_layout.addWidget(self.allow_partial)
        self.readiness=QLabel(left);self.readiness.setWordWrap(True);left_layout.addWidget(self.readiness)

        self.generate_button = QPushButton("生成合成批次", left)
        self.generate_button.setToolTip("按当前参数与已选素材/背景生成新的合成图片与 BBox 标注。")
        self.generate_button.clicked.connect(self._generate)
        left_layout.addWidget(self.generate_button)
        self.export_button = QPushButton("导出 YOLO 检测数据集…", left)
        self.export_button.setToolTip("将当前数据集导出为标准 YOLO Detect（BBox）目录，供后续训练使用。")
        self.export_button.clicked.connect(self._export)
        left_layout.addWidget(self.export_button)
        left_layout.addStretch(1)
        scroll=QScrollArea(root);scroll.setWidgetResizable(True);scroll.setWidget(left);scroll.setMinimumWidth(350);scroll.setMaximumWidth(390)
        side=QWidget(root);side.setMinimumWidth(350);side.setMaximumWidth(390);side_layout=QVBoxLayout(side)
        side_layout.setContentsMargins(0,0,0,0);side_layout.addWidget(scroll,1)
        for widget in (self.readiness,self.generate_button,self.export_button):
            left_layout.removeWidget(widget);side_layout.addWidget(widget)
        layout.addWidget(side)

        center = QWidget(root)
        center_layout = QVBoxLayout(center)
        center_layout.addWidget(QLabel("合成画面预览", center))
        self.preview = QLabel("请先生成一批合成样本以预览效果", center)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(720, 600)
        self.preview.setStyleSheet("background:#0b1016; border:1px solid #283342;")
        center_layout.addWidget(self.preview, 1)
        self.preview_detail = QLabel("", center)
        self.preview_detail.setWordWrap(True)
        center_layout.addWidget(self.preview_detail)
        layout.addWidget(center, 1)

        right = QWidget(root)
        right.setMinimumWidth(330)
        right.setMaximumWidth(420)
        right_layout = QVBoxLayout(right)
        right_layout.addWidget(QLabel("已生成的合成帧", right))
        right_split = QSplitter(Qt.Vertical, right)
        self.frame_list = QListWidget(right_split)
        self.frame_list.setMinimumHeight(260)
        self.frame_list.currentItemChanged.connect(self._frame_selected)
        right_split.addWidget(self.frame_list)

        self.detail = QPlainTextEdit(right_split)
        self.detail.setReadOnly(True)
        self.detail.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.detail.setMinimumHeight(160)
        self.detail.setPlaceholderText("选择右侧任意合成帧以查看其确定性合成配方。")
        right_split.addWidget(self.detail)
        right_split.setStretchFactor(0, 3)
        right_split.setStretchFactor(1, 2)
        right_split.setSizes([520, 260])
        right_layout.addWidget(right_split, 1)
        remove_recipe = QPushButton("删除所选配方整批合成帧", right)
        remove_recipe.setToolTip(
            "删除与当前选中帧属于同一配方的全部合成帧；已被追踪或难例引用的帧会受保护，不会静默删除。"
        )
        remove_recipe.clicked.connect(self._delete_selected_recipe)
        right_layout.addWidget(remove_recipe)
        layout.addWidget(right)

        self.setCentralWidget(root)
        self.status = QLabel(self)
        self.statusBar().addPermanentWidget(self.status, 1)

    def _non_synthetic_frames(self):
        return tuple(
            item
            for item in self.project.frames
            if item.source_kind != "synthetic_composite"
        )

    def _background_frames(self):
        if self.background_mode.currentData() == ANNOTATED_BACKGROUND:
            annotated = {item.frame_id for item in self.project.annotations if item.review_status != "rejected"}
            return tuple(item for item in self._non_synthetic_frames() if item.frame_id in annotated)
        annotated = {item.frame_id for item in self.project.annotations}
        return tuple(
            item
            for item in self._non_synthetic_frames()
            if str(item.frame_id) not in annotated
        )

    def _refresh_background_selection(self) -> None:
        eligible = self._background_frames()
        self.background_count.setText(str(len(eligible)))
        self.excluded_background_count.setText(str(len(self._non_synthetic_frames()) - len(eligible)))
        self._selected_background_ids_state.intersection_update(frame.frame_id for frame in eligible)
        self.selected_background_count.setText(str(len(self._selected_background_ids_state)))

    def _background_mode_changed(self) -> None:
        self._refresh_background_selection()
        self._update_generate_enabled()

    def _class_name(self):
        return next((c.name for c in self.project.classes if c.class_id==self.class_combo.currentData()),"")

    def _choose_project_root(self):
        path=QFileDialog.getExistingDirectory(self,"选择独立素材库 Dataset",str(self.project_root))
        if not path:return
        try:
            root=Path(path).resolve();store=AnnotationProjectStore(root);project=store.load(verify_frame_files=False)
            assets=TrainingAssetLibraryStore(root);library=assets.load()
            self.project_root=root;self.annotation_store=store;self.asset_store=assets;self.composer=SyntheticDatasetComposer(root)
            self.project=project;self.library=library;self._selected_background_ids_state.clear();self.asset_selection.clear()
            self.preview.clear();self.preview.setText("请选择已确认背景和素材");self.preview_detail.clear();self.detail.clear()
            self.allow_partial.setChecked(False);self._refresh_all()
        except Exception as exc:QMessageBox.critical(self,"Dataset 来源未切换",f"{type(exc).__name__}: {exc}")

    def _import_backgrounds(self):
        paths,_=QFileDialog.getOpenFileNames(self,"导入背景候选（不自动确认无目标）",str(self.project_root),
            "Images (*.png *.jpg *.jpeg *.bmp *.webp)")
        if not paths:return
        imported=[]
        try:
            for path in paths:
                source=Path(path);result=self.annotation_store.import_detached_frame(source.read_bytes(),suffix=source.suffix,
                    source_kind="user_background_candidate",source_name=source.name,expected_revision=self.project.revision)
                self.project=result.project;imported.append(result.frame.frame_id)
            self._refresh_all();self._selected_background_ids_state=set(imported)
            self.selected_background_count.setText(str(len(self._selected_background_ids())));self._update_generate_enabled()
            self.status.setText(f"已导入 {len(imported)} 项背景候选；尚未确认无目标。")
            self._choose_backgrounds()
        except Exception as exc:
            self._refresh_all()
            QMessageBox.critical(self,"背景导入未全部完成",f"{type(exc).__name__}: {exc}\n"
                f"已提交 {len(imported)} 项候选；它们未被自动确认为可信背景。")

    def _selected_background_ids(self) -> tuple[str, ...]:
        eligible_ids = {str(item.frame_id) for item in self._background_frames()}
        return tuple(
            frame_id
            for frame_id in sorted(self._selected_background_ids_state)
            if frame_id in eligible_ids
        )

    def _background_pixmap(self,frame):
        # Exactly the RGB interpretation used by Composer, including transparent input.
        payload = self.annotation_store.read_frame_bytes(frame.frame_id, expected_project_hash=self.project.project_hash)
        image = _load_rgb(BytesIO(payload))
        rgb=QImage(image.tobytes(),image.width,image.height,image.width*3,QImage.Format_RGB888).copy()
        return QPixmap.fromImage(rgb)

    def _choose_backgrounds(self) -> None:
        self.project = self.annotation_store.load(verify_frame_files=False)
        self._refresh_background_selection()
        self._update_generate_enabled()
        augment = self.background_mode.currentData() == ANNOTATED_BACKGROUND
        review_key = ANNOTATED_BACKGROUND_REVIEW_KEY if augment else TARGET_FREE_BACKGROUND_REVIEW_KEY
        labels = background_annotation_sets(self.project) if augment else {}
        eligible = list(self._background_frames())
        origin_store = self.annotation_store
        origin_root = self.project_root
        origin_project_id = self.project.project_id
        dialog = QDialog(self)
        dialog.setWindowTitle("选择并审核已标注背景" if augment else "选择背景并确认无未标注目标")
        dialog.resize(1050, 780)
        layout = QVBoxLayout(dialog)

        instructions = (
            f"当前类别：{self._class_name() or '未选择'}。先查看所选背景的完整画面，再确认不存在该类别目标（包括未标注目标）。"
            "无标注和空 Mask 都不能代替此确认。"
        )
        if augment:
            instructions = ("检查每张勾选背景的完整画面和现有框。确认当前 Dataset 所有类别的可见目标均已标注，"
                            "且原有框均已审核确认。合成图会保留这些框，并为新增素材生成标注。")
        note = QLabel(instructions, dialog)
        note.setWordWrap(True)
        layout.addWidget(note)

        filter_edit = QLineEdit(dialog)
        filter_edit.setPlaceholderText("按来源文件名 / 来源类型 / 帧 ID 过滤…")
        layout.addWidget(filter_edit)

        frame_list = QListWidget(dialog);frame_list.setObjectName("background_candidates")
        frame_by_id = {}
        reviews = {}

        def review_matches(frame):
            review = reviews.get(frame.frame_id, {})
            if augment:
                return annotated_background_review_matches(review, frame, self.project, labels[frame.frame_id])
            return target_free_review_matches(review, frame, self.project, {self.class_combo.currentData()})

        def save_review(ids, inspected):
            hashes = {i: frame_by_id[i].content_sha256 for i in ids}
            version = dict(expected_revision=self.project.revision, expected_project_hash=self.project.project_hash)
            if augment:
                return self.annotation_store.review_annotated_backgrounds(hashes, inspected=inspected, **version)
            return self.annotation_store.review_target_free_backgrounds(
                hashes, [self._class_name()], inspected=inspected, target_free=inspected, **version,
            )

        def populate_candidates(checked_ids):
            nonlocal reviews
            eligible[:] = self._background_frames()
            frame_by_id.clear();frame_by_id.update({f.frame_id:f for f in eligible})
            reviews = self.project.extras.get(review_key, {})
            frame_list.blockSignals(True)
            try:
                frame_list.clear()
                for frame in sorted(eligible, key=lambda f: (str(f.source_name).lower(), str(f.source_kind), f.frame_id)):
                    state = "已确认" if review_matches(frame) else "待审核"
                    if augment and any(item.review_status != "confirmed" for item in labels[frame.frame_id]):
                        state = "请先在标注工作台确认所有框"
                    item = QListWidgetItem(f"{frame.source_name or '(unnamed)'} | {frame.width}x{frame.height} | {state} | {frame.frame_id}")
                    item.setData(Qt.UserRole,frame.frame_id)
                    item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                    item.setCheckState(Qt.Checked if frame.frame_id in checked_ids else Qt.Unchecked)
                    frame_list.addItem(item)
            finally:
                frame_list.blockSignals(False)
        populate_candidates(set(self._selected_background_ids()))
        preview=QLabel("选择一项查看完整背景",dialog);preview.setMinimumSize(480,320);preview.setAlignment(Qt.AlignCenter)
        split=QSplitter(Qt.Horizontal,dialog);split.addWidget(frame_list);split.addWidget(preview);layout.addWidget(split,1)
        def preview_frame(current,previous):
            preview.clear()
            if current is not None:
                frame = frame_by_id[current.data(Qt.UserRole)]
                try:
                    pixmap = self._background_pixmap(frame)
                except (TrainingDatasetProjectError, SyntheticDatasetComposerError) as exc:
                    preview.setText(str(exc))
                    return
                if augment:
                    painter = QPainter(pixmap)
                    names = {item.class_id: item.name for item in self.project.classes}
                    for item in labels[frame.frame_id]:
                        painter.setPen(QPen(Qt.yellow if item.review_status == "confirmed" else Qt.red, 2))
                        box = item.bbox
                        painter.drawRect(round(box.x), round(box.y), round(box.width), round(box.height))
                        painter.drawText(round(box.x), max(12, round(box.y) - 3), names[item.class_id])
                    painter.end()
                preview.setPixmap(pixmap.scaled(preview.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation))
        frame_list.currentItemChanged.connect(preview_frame)
        inspected = QCheckBox(
            "我已逐张核对，确认所有目标均已标注并审核"
            if augment else "我已查看每张勾选背景，确认没有上述类别目标（含未标注目标）", dialog,
        )
        inspected.setObjectName("background_inspected");layout.addWidget(inspected)

        def apply_filter(text: str) -> None:
            needle = str(text or "").strip().lower()
            for row in range(frame_list.count()):
                item = frame_list.item(row)
                item.setHidden(bool(needle) and needle not in item.text().lower())

        filter_edit.textChanged.connect(apply_filter)

        selection_row = QHBoxLayout()
        select_visible = QPushButton("全选当前可见", dialog)
        clear_visible = QPushButton("取消当前可见", dialog)

        def set_visible(check_state: Qt.CheckState) -> None:
            frame_list.blockSignals(True)
            try:
                for row in range(frame_list.count()):
                    item = frame_list.item(row)
                    if not item.isHidden():
                        item.setCheckState(check_state)
            finally:
                frame_list.blockSignals(False)
            inspected.setChecked(False);sync_confirmation()

        select_visible.clicked.connect(lambda: set_visible(Qt.Checked))
        clear_visible.clicked.connect(lambda: set_visible(Qt.Unchecked))
        selection_row.addWidget(select_visible)
        selection_row.addWidget(clear_visible)
        selection_row.addStretch(1)
        layout.addLayout(selection_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            dialog,
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        def sync_confirmation(*args):
            checked=[frame_by_id[frame_list.item(i).data(Qt.UserRole)] for i in range(frame_list.count())
                if frame_list.item(i).checkState()==Qt.Checked]
            prior = all(review_matches(f) for f in checked)
            can_review = not augment or all(
                item.review_status == "confirmed" for frame in checked for item in labels[frame.frame_id]
            )
            buttons.button(QDialogButtonBox.Ok).setEnabled(prior or (can_review and inspected.isChecked()))
        def changed(*args):inspected.setChecked(False);sync_confirmation()
        frame_list.itemChanged.connect(changed);inspected.toggled.connect(sync_confirmation);sync_confirmation()
        if frame_list.count():frame_list.setCurrentRow(0)
        revoke=QPushButton("撤销勾选背景的确认",dialog)
        def revoke_reviews():
            nonlocal reviews
            ids=[frame_list.item(i).data(Qt.UserRole) for i in range(frame_list.count()) if frame_list.item(i).checkState()==Qt.Checked]
            if not ids:return
            if QMessageBox.question(dialog,"撤销背景确认",f"撤销 {len(ids)} 张背景的审核确认？",
                    QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
            try:
                self.project = save_review(ids, False)
                reviews = self.project.extras.get(review_key, {})
                for i in range(frame_list.count()):
                    item=frame_list.item(i)
                    if item.data(Qt.UserRole) in ids:item.setText(item.text().replace("已确认","待审核"))
                inspected.setChecked(False);sync_confirmation();self._update_generate_enabled()
            except Exception as exc:QMessageBox.warning(dialog,"撤销未保存",f"{type(exc).__name__}: {exc}")
        revoke.clicked.connect(revoke_reviews);layout.insertWidget(layout.count()-1,revoke)

        remove = QPushButton("从 Dataset 移除勾选的背景候选…",dialog)
        remove.setObjectName("background_candidate_remove")
        remove.setToolTip("仅移除用户导入且无依赖的候选；不能删除录像、合成帧或被配方使用的背景。确认后立即持久化。")
        def remove_candidates():
            result = None
            try:
                def check_origin():
                    if (self.annotation_store is not origin_store or self.project_root != origin_root
                            or self.project.project_id != origin_project_id):
                        raise ValueError("BACKGROUND_CANDIDATE_REMOVE_DATASET_CHANGED：请重新打开背景对话框")
                check_origin()
                ids = [frame_list.item(i).data(Qt.UserRole) for i in range(frame_list.count())
                       if frame_list.item(i).checkState() == Qt.Checked]
                if not ids:
                    raise ValueError("请先勾选要移除的背景候选。")
                removal = origin_store.preview_background_candidate_removal(ids,
                    expected_revision=self.project.revision, expected_project_hash=self.project.project_hash)
                names = {f.frame_id:f.source_name or f.frame_id for f in removal.frames}
                if not removal.can_remove:
                    reason = "\n".join(f"{names[i]}：{label}（{count}）" for i,label,count in removal.references)
                    raise ValueError("存在正式依赖，整批未移除：\n" + reason)
                listing = "\n".join(f"• {f.source_name or f.frame_id}\n  {f.relative_path}" for f in removal.frames)
                text = (f"从当前 Dataset 移除 {len(removal.frames)} 个用户背景候选？\n{listing}\n\n"
                    "依赖检查：无引用。将提交 Dataset 登记移除，再清理上述副本文件；不删除外部导入原图。"
                    "候选自身已撤销的审核记录一并移除。已有合成样本及素材不变；取消不会写入。")
                if QMessageBox.question(dialog,"确认移除背景候选",text,
                        QMessageBox.Yes | QMessageBox.No,QMessageBox.No) != QMessageBox.Yes:
                    return
                check_origin()
                result = origin_store.remove_background_candidates(removal)
                self.project = result.project
                self._refresh_all()
                populate_candidates(set(ids) - {f.frame_id for f in result.removed_frames})
                apply_filter(filter_edit.text())
                preview.clear();preview.setText("选择一项查看完整背景")
                inspected.setChecked(False);sync_confirmation()
                message = f"已移除 {len(result.removed_frames)} 个候选登记；Dataset revision {self.project.revision}。"
                if result.orphaned_files:
                    message += "文件未全部清理（orphaned_files）：\n" + "\n".join(result.orphaned_files)
                    QMessageBox.warning(dialog,"候选登记已移除，文件待清理",message)
                self.status.setText(message)
            except Exception as exc:
                title = "候选登记已移除，刷新未完成" if result is not None and result.committed else "背景候选未移除"
                QMessageBox.warning(dialog,title,f"{type(exc).__name__}: {exc}")
        remove.clicked.connect(remove_candidates)
        layout.insertWidget(layout.count()-1,remove)
        remove.setVisible(not augment)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        selected: set[str] = set()
        for row in range(frame_list.count()):
            item = frame_list.item(row)
            if item.checkState() == Qt.Checked:
                frame_id = str(item.data(Qt.UserRole) or "")
                if frame_id:
                    selected.add(frame_id)
        try:
            pending = {fid for fid in selected if not review_matches(frame_by_id[fid])}
            if pending:
                if not inspected.isChecked():
                    raise ValueError("BACKGROUND_REVIEW_EXPLICIT_INSPECTION_REQUIRED")
                self.project = save_review(pending, True)
        except Exception as exc:
            QMessageBox.warning(self,"背景确认未保存",f"{type(exc).__name__}: {exc}");self._refresh_all();return
        self._selected_background_ids_state = selected
        self.selected_background_count.setText(str(len(self._selected_background_ids())))
        self._update_generate_enabled()
        self.status.setText(
            f"Background selection updated | selected={len(self._selected_background_ids())} | "
            f"eligible={len(eligible)}"
        )

    def _checked_asset_ids(self) -> tuple[str, ...]:
        selected: list[str] = []
        for row in range(self.asset_selection.count()):
            item = self.asset_selection.item(row)
            if item.checkState() == Qt.Checked:
                asset_id = str(item.data(Qt.UserRole) or "")
                if asset_id:
                    selected.append(asset_id)
        return tuple(selected)

    def _selected_asset_ids(self) -> tuple[str, ...]:
        if getattr(self,'_asset_filter_target',None)!=self.class_combo.currentData():return ()
        allowed=getattr(self,'_compatible_asset_ids',frozenset())
        return tuple(a for a in self._checked_asset_ids() if a in allowed)

    def _asset_mapping_rejection(self,asset):
        target=self.class_combo.currentData()
        if target not in {c.class_id for c in self.project.classes}:return '请选择有效目标类别'
        try:
            self.composer._validate_reviewed_asset_mapping(self.project,(asset,),{asset.asset_id:target})
        except Exception as exc:return f'{type(exc).__name__}: {exc}'
        return ''

    def _refresh_asset_choices(self):
        checked=set(self._checked_asset_ids())
        active=self.asset_store.active_assets(self.library)
        compatible=set();different=invalid=0
        self.asset_selection.blockSignals(True)
        try:
            self.asset_selection.clear()
            for asset in active:
                reason=self._asset_mapping_rejection(asset)
                proof=asset.extras.get('reviewed_mask_provenance')
                name=proof.get('review',{}).get('semantic_class_name','未登记') if proof is not None else '未登记（通用素材，按显式映射）'
                item=QListWidgetItem(f'{asset.source_name}\n{asset.sprite_width}x{asset.sprite_height} | 正式类别：{name}'
                    +('\n不可选：类别不兼容或审核无效' if reason else ''))
                item.setData(Qt.UserRole,asset.asset_id)
                item.setToolTip(f'{asset.asset_id}\n正式类别：{name}\n目标：{self._class_name()}\n'+(reason or '类别校验通过；背景、可见性及配方仍须正式准入'))
                if reason:
                    different+=int('SYNTHETIC_REVIEWED_ASSET_CLASS_MISMATCH' in reason)
                    invalid+=int('SYNTHETIC_REVIEWED_ASSET_CLASS_MISMATCH' not in reason)
                    item.setFlags(item.flags() & ~(Qt.ItemIsEnabled|Qt.ItemIsUserCheckable|Qt.ItemIsSelectable))
                    item.setCheckState(Qt.Unchecked)
                else:
                    compatible.add(asset.asset_id);item.setFlags(item.flags()|Qt.ItemIsUserCheckable)
                    item.setCheckState(Qt.Checked if asset.asset_id in checked else Qt.Unchecked)
                self.asset_selection.addItem(item)
        finally:self.asset_selection.blockSignals(False)
        self._compatible_asset_ids=frozenset(compatible)
        self._asset_filter_target=self.class_combo.currentData()
        self._asset_filter_counts=(len(compatible),different,invalid,len(self.library.assets)-len(active))
        self._update_asset_summary()

    def _update_asset_summary(self):
        compatible,different,invalid,history=getattr(self,'_asset_filter_counts',(0,0,0,0))
        self.asset_count.setText(f'{compatible} 可选 / {len(self.library.assets)} 含历史；'
            f'类别不兼容 {different}；审核无效 {invalid}；历史 {history}；已选 {len(self._selected_asset_ids())}')

    def _target_class_changed(self):
        self._refresh_asset_choices()
        self._update_generate_enabled()

    def _select_all_assets(self) -> None:
        if getattr(self,'_asset_filter_target',None)!=self.class_combo.currentData():self._refresh_asset_choices()
        self.asset_selection.blockSignals(True)
        try:
            for row in range(self.asset_selection.count()):
                item=self.asset_selection.item(row)
                item.setCheckState(Qt.Checked if item.data(Qt.UserRole) in self._compatible_asset_ids else Qt.Unchecked)
        finally:
            self.asset_selection.blockSignals(False)
        self._update_generate_enabled()

    def _clear_asset_selection(self) -> None:
        self.asset_selection.blockSignals(True)
        try:
            for row in range(self.asset_selection.count()):
                self.asset_selection.item(row).setCheckState(Qt.Unchecked)
        finally:
            self.asset_selection.blockSignals(False)
        self._update_generate_enabled()

    def _update_generate_enabled(self) -> None:
        self._update_asset_summary()
        enabled = (
            bool(self._selected_background_ids())
            and bool(self._selected_asset_ids())
            and bool(self.project.classes)
        )
        reason="请选择背景、素材和类别。" if not enabled else ""
        assets=[a for a in self.library.assets if a.asset_id in self._selected_asset_ids()]
        if enabled:
            try:self.composer._validate_reviewed_asset_mapping(self.project,assets,{a.asset_id:self.class_combo.currentData() for a in assets})
            except Exception as exc:enabled=False;reason=str(exc)
        if enabled:
            selected = set(self._selected_background_ids())
            backgrounds = [frame for frame in self._background_frames() if frame.frame_id in selected]
            if self.background_mode.currentData() == ANNOTATED_BACKGROUND:
                reviews = self.project.extras.get(ANNOTATED_BACKGROUND_REVIEW_KEY, {})
                labels = background_annotation_sets(self.project)
                if any(not annotated_background_review_matches(
                    reviews.get(frame.frame_id, {}), frame, self.project, labels[frame.frame_id],
                ) for frame in backgrounds):
                    enabled = False
                    reason = "请在「选择 / 审核背景…」中确认所有原始目标均已标注。"
            else:
                reviews = self.project.extras.get(TARGET_FREE_BACKGROUND_REVIEW_KEY, {})
                if any(not target_free_review_matches(
                    reviews.get(frame.frame_id, {}), frame, self.project, {self.class_combo.currentData()},
                ) for frame in backgrounds):
                    enabled = False
                    reason = "背景尚未按当前类别确认无目标；请点「选择 / 审核背景…」。"
        if enabled and not self.allow_partial.isChecked() and any(
            a.extras.get("reviewed_mask_provenance", {}).get("review", {}).get("visibility") == "PARTIAL"
            for a in assets
        ):
            enabled = False
            reason = "选中了部分可见素材，请明确允许并保留 PARTIAL 标记。"
        self.generate_button.setEnabled(enabled)
        self.readiness.setText(reason or "输入已就绪：仍将经过正式 Composer 校验。")

    def _apply_multi_instance_recall_preset(self) -> None:
        self.sample_count.setValue(256)
        self.min_objects.setValue(1)
        self.max_objects.setValue(6)
        self.min_scale.setValue(0.85)
        self.max_scale.setValue(1.15)
        self.flip_probability.setValue(0.50)
        self.placement_mode.setCurrentIndex(
            max(0, self.placement_mode.findData("grounded_band"))
        )
        self.anchor_y_min.setValue(0.55)
        self.anchor_y_max.setValue(0.90)
        self.max_iou.setValue(0.15)
        self.status.setText(
            "Recall preset ready | 256 samples | 1-6 objects/frame | "
            "native-ish scale 0.85-1.15 | grounded Y 0.55-0.90 | clean backgrounds"
        )

    def _profile(self) -> SyntheticCompositionProfile:
        return SyntheticCompositionProfile(
            sample_count=self.sample_count.value(),
            seed=self.seed.value(),
            min_objects_per_frame=self.min_objects.value(),
            max_objects_per_frame=max(self.min_objects.value(), self.max_objects.value()),
            min_scale=self.min_scale.value(),
            max_scale=max(self.min_scale.value(), self.max_scale.value()),
            horizontal_flip_probability=self.flip_probability.value(),
            max_pairwise_iou=self.max_iou.value(),
            placement_mode=str(self.placement_mode.currentData()),
            anchor_x_min_ratio=0.05,
            anchor_x_max_ratio=0.95,
            anchor_y_min_ratio=min(self.anchor_y_min.value(), self.anchor_y_max.value()),
            anchor_y_max_ratio=max(self.anchor_y_min.value(), self.anchor_y_max.value()),
            require_annotation_free_backgrounds=True,
            blend_mode=self.blend_mode.currentData(),
            background_mode=self.background_mode.currentData(),
            extras={"allow_partial_reviewed_assets":True} if self.allow_partial.isChecked() else {},
        )

    def _refresh_all(self, *, select_frame_id: str = "") -> None:
        self.project = self.annotation_store.load(verify_frame_files=False)
        self.library = self.asset_store.load()
        self.root_label.setText(f"当前独立 Dataset：{self.project_root}\n{self.project.project_id}\nDataset revision: {self.project.revision}")
        self._refresh_background_selection()
        current_class = self.class_combo.currentData()
        self.class_combo.blockSignals(True)
        self.class_combo.clear()
        select_index = 0
        for index, item in enumerate(self.project.classes):
            self.class_combo.addItem(f"{item.class_id}: {item.name}", item.class_id)
            if item.class_id == current_class:
                select_index = index
        if self.class_combo.count():
            self.class_combo.setCurrentIndex(select_index)
        self.class_combo.blockSignals(False)
        self._refresh_asset_choices()

        synthetic = [item for item in self.project.frames if item.source_kind == "synthetic_composite"]
        self.frame_list.blockSignals(True)
        self.frame_list.clear()
        selected_row = -1
        annotations_by_frame: dict[str, int] = {}
        for ann in self.project.annotations:
            if ann.review_status != "rejected":
                annotations_by_frame[ann.frame_id] = annotations_by_frame.get(ann.frame_id, 0) + 1
        for row, frame in enumerate(synthetic):
            recipe = frame.extras.get("synthetic_recipe", {})
            sample_index = recipe.get("sample_index", "?") if isinstance(recipe, dict) else "?"
            item = QListWidgetItem(f"sample {sample_index} | objects={annotations_by_frame.get(frame.frame_id, 0)}\n{frame.frame_id}")
            item.setData(Qt.UserRole, frame.frame_id)
            self.frame_list.addItem(item)
            if frame.frame_id == select_frame_id:
                selected_row = row
        self.frame_list.blockSignals(False)
        if selected_row >= 0:
            self.frame_list.setCurrentRow(selected_row)
        elif self.frame_list.count():
            self.frame_list.setCurrentRow(self.frame_list.count() - 1)
        self._update_generate_enabled()
        self.status.setText(
            f"Data-only | project revision={self.project.revision} | background candidates={self.background_count.text()} | "
            f"selected backgrounds={len(self._selected_background_ids())} | "
            f"assets={len(self.library.assets)} | selected assets={len(self._selected_asset_ids())} | synthetic={len(synthetic)}"
        )

    def _generate(self) -> None:
        eligible_backgrounds = self._background_frames()
        selected_background_ids = set(self._selected_background_ids())
        backgrounds = tuple(
            item
            for item in eligible_backgrounds
            if str(item.frame_id) in selected_background_ids
        )
        selected_asset_ids = self._selected_asset_ids()
        if not backgrounds or not selected_asset_ids:
            QMessageBox.warning(
                self,
                "Synthetic Composer",
                "请先选择并审核当前模式的背景，再至少勾选一个素材。",
            )
            return
        try:
            class_id = int(self.class_combo.currentData())
            result = self.composer.compose(
                background_frame_ids=[item.frame_id for item in backgrounds],
                asset_class_map={
                    asset_id: class_id
                    for asset_id in selected_asset_ids
                },
                profile=self._profile(),
                expected_project_revision=self.project.revision,
            )
            self._refresh_all(select_frame_id=(result.generated_frame_ids[-1] if result.generated_frame_ids else ""))
            verb = "Committed" if result.commit.committed else "Already present"
            self.status.setText(f"{verb} | recipe={result.recipe_id} | frames={len(result.generated_frame_ids)}")
        except Exception as exc:
            QMessageBox.critical(self, "Synthetic generation failed", str(exc))
            self._refresh_all()

    def _delete_selected_recipe(self) -> None:
        current = self.frame_list.currentItem()
        if current is None:
            QMessageBox.information(
                self,
                "Delete Synthetic Batch",
                "Select one generated synthetic frame first.",
            )
            return
        frame_id = str(current.data(Qt.UserRole) or "")
        frame = next((item for item in self.project.frames if item.frame_id == frame_id), None)
        if frame is None:
            return
        recipe = frame.extras.get("synthetic_recipe", {})
        recipe_id = str(recipe.get("recipe_id", "") or "") if isinstance(recipe, dict) else ""
        if not recipe_id:
            QMessageBox.warning(
                self,
                "Delete Synthetic Batch",
                "The selected frame has no synthetic recipe identity.",
            )
            return
        frame_count = sum(
            1
            for item in self.project.frames
            if item.source_kind == "synthetic_composite"
            and isinstance(item.extras.get("synthetic_recipe", {}), dict)
            and str(item.extras.get("synthetic_recipe", {}).get("recipe_id", "") or "") == recipe_id
        )
        answer = QMessageBox.question(
            self,
            "Delete selected recipe batch?",
            f"Remove {frame_count} synthetic frame(s) generated by:\n{recipe_id}\n\n"
            "Only annotations on those generated frames will be removed. "
            "The operation fails closed if referenced by tracks or hard-sample records.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = self.composer.remove_recipe(
                recipe_id,
                expected_project_revision=self.project.revision,
            )
            self._refresh_all()
            self.preview.clear()
            self.preview.setText("请先生成一批合成样本以预览效果")
            self.preview_detail.clear()
            self.detail.clear()
            message = (
                f"Removed {len(result.removed_frame_ids)} frame(s) / "
                f"{len(result.removed_annotation_ids)} annotation(s)."
            )
            if result.orphaned_files:
                message += (
                    "\n\nProject truth is clean, but some unreferenced frame files could not be deleted:\n"
                    + "\n".join(result.orphaned_files[:12])
                )
            QMessageBox.information(self, "Synthetic batch removed", message)
        except Exception as exc:
            QMessageBox.critical(self, "Synthetic batch removal failed", str(exc))
            self._refresh_all()

    def _frame_selected(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current is None:
            return
        frame_id = str(current.data(Qt.UserRole) or "")
        frame = next((item for item in self.project.frames if item.frame_id == frame_id), None)
        if frame is None:
            return
        try:
            pixmap = self._background_pixmap(frame)
        except (TrainingDatasetProjectError, SyntheticDatasetComposerError) as exc:
            self.preview.setText(str(exc))
            self.preview_detail.clear()
            self.detail.clear()
            return
        painter = QPainter(pixmap)
        annotations = [item for item in self.project.annotations if item.frame_id == frame_id and item.review_status != "rejected"]
        for annotation in annotations:
            painter.setPen(QPen(Qt.yellow if annotation.source == "background_inherited" else Qt.cyan, 3))
            box = annotation.bbox
            painter.drawRect(int(round(box.x)), int(round(box.y)), int(round(box.width)), int(round(box.height)))
        painter.end()
        self.preview.setPixmap(pixmap.scaled(self.preview.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        recipe = frame.extras.get("synthetic_recipe", {})
        inherited = sum(item.source == "background_inherited" for item in annotations)
        self.preview_detail.setText(
            f"{frame.frame_id} | {frame.width}×{frame.height} | 原有={inherited} · 新增={len(annotations) - inherited} | "
            f"background={recipe.get('background_frame_id', '') if isinstance(recipe, dict) else ''}"
        )
        self.detail.setPlainText(jsonish(recipe))

    def _export(self) -> None:
        try:
            self.project=self.annotation_store.load()
            reviews=self.project.extras.get(TARGET_FREE_BACKGROUND_REVIEW_KEY,{})
            annotated={a.frame_id for a in self.project.annotations}
            pending=[f for f in self.project.frames if f.source_kind=="user_background_candidate" and f.frame_id not in annotated
                and not target_free_review_matches(
                    reviews.get(f.frame_id, {}), f, self.project, {self.class_combo.currentData()},
                )]
            if pending:raise ValueError("有未确认的背景候选，请先审核或通过正式入口移除；不能将其作为无目标训练图导出。")
        except Exception as exc:
            QMessageBox.warning(self,"YOLO Detect 导出未准入",f"{type(exc).__name__}: {exc}");return
        path = QFileDialog.getExistingDirectory(self, "Choose parent directory for YOLO export", str(self.project_root))
        if not path:
            return
        output = Path(path) / "synthetic_yolo_dataset"
        if output.exists():
            QMessageBox.warning(self, "Export YOLO", f"Output already exists:\n{output}")
            return
        try:
            receipt = self.annotation_store.export_yolo_detect(output)
            QMessageBox.information(self, "Export YOLO", f"Exported {receipt.image_count} images / {receipt.annotation_count} annotations to:\n{output}")
        except Exception as exc:
            QMessageBox.critical(self, "YOLO export failed", str(exc))


def jsonish(value: object) -> str:
    import json
    try:
        return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
    except Exception:
        return str(value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Automation Studio Layer 5G Synthetic Dataset Composer")
    parser.add_argument("project_root")
    args = parser.parse_args(argv)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    apply_modern_theme(app)
    window = SyntheticDatasetComposerWindow(args.project_root)
    window.show()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
