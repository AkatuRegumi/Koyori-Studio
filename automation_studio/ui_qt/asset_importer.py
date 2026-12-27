from __future__ import annotations

"""Layer 5F Qt Asset Importer surface.

This window is a data-only editor for the relocatable TrainingAssetLibrary
sidecar. Explicit video proposal acquisition opens the shared bounded offline
dialog; importing assets itself does not run models, capture, or a RuntimePlan/Runner.
"""

import argparse
from pathlib import Path
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from automation_studio import APP_NAME
from automation_studio.asset_dataset_importer import (
    SPRITE_BLEND_MODES,
    AssetImportProfile,
    TrainingAssetLibraryStore,
    TrainingAssetRecord,
)
from .styles import apply_modern_theme


class AssetImporterWindow(QMainWindow):
    def __init__(self, project_root: str | Path, *, koyori_project_manifest_path=None) -> None:
        super().__init__()
        self.koyori_project_manifest_path=koyori_project_manifest_path
        if koyori_project_manifest_path is not None:
            from automation_studio.koyori_project_video_resources import resolve_video_resource,ROLE_REVIEWED_ASSET_LIBRARY
            selected=resolve_video_resource(koyori_project_manifest_path,ROLE_REVIEWED_ASSET_LIBRARY)
            if selected.status=='BLOCKED':raise ValueError(selected.reason)
            if selected.path is not None:project_root=selected.path
        self.store = TrainingAssetLibraryStore(project_root)
        self.library = self.store.load()
        self.setWindowTitle(f"{APP_NAME} — Asset Importer")
        self.resize(1380, 860)
        self._build_ui()
        self._refresh_assets()

    def _build_ui(self) -> None:
        root = QWidget(self)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(8, 8, 8, 8)

        controls = QWidget(root)
        controls.setMaximumWidth(330)
        controls_layout = QVBoxLayout(controls)
        controls_layout.setContentsMargins(0, 0, 0, 0)

        title = QLabel("本地素材提取", controls)
        title.setStyleSheet("font-weight: 600;")
        controls_layout.addWidget(title)
        note = QLabel(
            "仅处理你手动选择的本地图片（单张图、独立帧目录或精灵图集）。"
            "只生成离线素材与 Mask，不拆包、不绕过保护、不执行模型或真实输入。",
            controls,
        )
        note.setWordWrap(True)
        controls_layout.addWidget(note)
        choose_library=QPushButton("选择素材库 Dataset…",controls)
        choose_library.setToolTip("仅切换本窗口的素材库，不改变 Koyori Project 的 Training Dataset 关联。")
        choose_library.clicked.connect(self._choose_library_dataset);controls_layout.addWidget(choose_library)
        resources=QPushButton('本项目视频素材资源…',controls);resources.setObjectName('assetImporterVideoResources')
        resources.setEnabled(self.koyori_project_manifest_path is not None)
        resources.clicked.connect(self._configure_video_resources);controls_layout.addWidget(resources)

        profile_group = QGroupBox("抠图与边界框提取参数", controls)
        form = QFormLayout(profile_group)
        self.mode_combo = QComboBox(profile_group)
        self.mode_combo.addItem("透明通道 (Alpha)", "alpha")
        self.mode_combo.addItem("色度抠图 (Chroma key)", "chroma_key")
        self.mode_combo.currentIndexChanged.connect(self._sync_mode_controls)
        form.addRow("提取模式", self.mode_combo)

        self.alpha_threshold = QSpinBox(profile_group)
        self.alpha_threshold.setRange(0, 255)
        self.alpha_threshold.setValue(1)
        form.addRow("透明阈值 (Alpha)", self.alpha_threshold)

        key_row = QWidget(profile_group)
        key_layout = QHBoxLayout(key_row)
        key_layout.setContentsMargins(0, 0, 0, 0)
        self.key_r = QSpinBox(key_row)
        self.key_g = QSpinBox(key_row)
        self.key_b = QSpinBox(key_row)
        for widget in (self.key_r, self.key_g, self.key_b):
            widget.setRange(0, 255)
            key_layout.addWidget(widget)
        form.addRow("抠除底色 RGB", key_row)

        self.tolerance = QSpinBox(profile_group)
        self.tolerance.setRange(0, 255)
        self.tolerance.setValue(12)
        form.addRow("色差容差", self.tolerance)

        self.min_component = QSpinBox(profile_group)
        self.min_component.setRange(1, 1_000_000)
        self.min_component.setValue(4)
        form.addRow("最小连通像素", self.min_component)

        self.erode = QSpinBox(profile_group)
        self.erode.setRange(0, 16)
        self.erode.setToolTip("Alpha 模式仅收缩标注 Mask，保留素材透明度。")
        form.addRow("腐蚀像素 (Erode)", self.erode)
        self.dilate = QSpinBox(profile_group)
        self.dilate.setRange(0, 16)
        self.dilate.setToolTip("Alpha 模式仅扩张标注 Mask，保留素材透明度。")
        form.addRow("膨胀像素 (Dilate)", self.dilate)
        self.blend_mode = QComboBox(profile_group)
        self.blend_mode.setObjectName("assetImportBlendMode")
        for mode in SPRITE_BLEND_MODES:
            self.blend_mode.addItem(mode.title(), mode)
        form.addRow("混合模式", self.blend_mode)
        controls_layout.addWidget(profile_group)

        import_image = QPushButton("导入单张图片…", controls)
        import_image.setToolTip("选择一张本地 PNG/图片文件并提取前景素材与 Mask。")
        import_image.clicked.connect(self._import_image)
        controls_layout.addWidget(import_image)

        review_masks=QPushButton("审核视频 Mask 候选…",controls)
        review_masks.setToolTip("打开离线候选包；未审核不入库，原视频/原始Mask只读。")
        review_masks.clicked.connect(self._review_video_masks)
        controls_layout.addWidget(review_masks)
        acquire_masks=QPushButton("从真实视频 / 离线结果采集候选…",controls)
        acquire_masks.setToolTip("从本地录屏或离线分割结果中提取待审核的目标素材候选。")
        acquire_masks.setObjectName('acquireVideoMaskCandidates')
        acquire_masks.clicked.connect(self._acquire_video_masks);controls_layout.addWidget(acquire_masks)

        folder_group = QGroupBox("批量导入独立帧目录", controls)
        folder_form = QFormLayout(folder_group)
        self.folder_recursive = QCheckBox("包含子目录", folder_group)
        self.folder_recursive.setChecked(True)
        folder_form.addRow(self.folder_recursive)
        import_folder = QPushButton("导入文件夹…", folder_group)
        import_folder.setToolTip(
            "将所选文件夹内的普通图片批量导入为独立前景素材（原子写入素材库，不拆包压缩档）。"
        )
        import_folder.clicked.connect(self._import_folder)
        folder_form.addRow(import_folder)
        controls_layout.addWidget(folder_group)

        sheet_group = QGroupBox("精灵图集切分 (Sprite Sheet)", controls)
        sheet_form = QFormLayout(sheet_group)
        self.sheet_rows = QSpinBox(sheet_group)
        self.sheet_rows.setRange(1, 64)
        self.sheet_rows.setValue(2)
        sheet_form.addRow("行数", self.sheet_rows)
        self.sheet_columns = QSpinBox(sheet_group)
        self.sheet_columns.setRange(1, 64)
        self.sheet_columns.setValue(2)
        sheet_form.addRow("列数", self.sheet_columns)
        import_sheet = QPushButton("导入精灵图集…", sheet_group)
        import_sheet.setToolTip("按设定的行数与列数网格切分图集，批量提取每个小图素材。")
        import_sheet.clicked.connect(self._import_sheet)
        sheet_form.addRow(import_sheet)
        controls_layout.addWidget(sheet_group)
        controls_layout.addStretch(1)
        layout.addWidget(controls)

        preview_split = QSplitter(Qt.Horizontal, root)
        sprite_panel = QWidget(preview_split)
        sprite_layout = QVBoxLayout(sprite_panel)
        sprite_layout.addWidget(QLabel("提取结果预览", sprite_panel))
        self.sprite_preview = QLabel("请选择右侧素材", sprite_panel)
        self.sprite_preview.setAlignment(Qt.AlignCenter)
        self.sprite_preview.setMinimumSize(380, 380)
        self.sprite_preview.setStyleSheet("background:#0b1016; border:1px solid #283342;")
        sprite_layout.addWidget(self.sprite_preview, 1)
        preview_split.addWidget(sprite_panel)

        mask_panel = QWidget(preview_split)
        mask_layout = QVBoxLayout(mask_panel)
        mask_layout.addWidget(QLabel("遮罩 (Mask) 预览", mask_panel))
        self.mask_preview = QLabel("请选择右侧素材", mask_panel)
        self.mask_preview.setAlignment(Qt.AlignCenter)
        self.mask_preview.setMinimumSize(380, 380)
        self.mask_preview.setStyleSheet("background:#0b1016; border:1px solid #283342;")
        mask_layout.addWidget(self.mask_preview, 1)
        preview_split.addWidget(mask_panel)
        layout.addWidget(preview_split, 1)

        right = QWidget(root)
        right.setMinimumWidth(300)
        right.setMaximumWidth(380)
        right_layout = QVBoxLayout(right)
        right_layout.addWidget(QLabel("素材库列表", right))
        self.asset_list = QListWidget(right)
        self.asset_list.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.asset_list.currentItemChanged.connect(self._asset_selected)
        right_layout.addWidget(self.asset_list, 1)
        delete_selected = QPushButton("删除所选素材", right)
        delete_selected.setToolTip(
            "从素材库移除所选未被引用的素材；若仍有已合成样本引用该素材，系统会阻止删除以防数据损坏。"
        )
        delete_selected.clicked.connect(self._delete_selected_assets)
        right_layout.addWidget(delete_selected)
        self.asset_detail = QLabel("", right)
        self.asset_detail.setWordWrap(True)
        self.asset_detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        right_layout.addWidget(self.asset_detail)
        layout.addWidget(right)

        self.setCentralWidget(root)
        self.status = QLabel(self)
        self.statusBar().addPermanentWidget(self.status, 1)
        self._sync_mode_controls()

    def _sync_mode_controls(self) -> None:
        chroma = self.mode_combo.currentData() == "chroma_key"
        for widget in (self.key_r, self.key_g, self.key_b, self.tolerance):
            widget.setEnabled(chroma)
        self.alpha_threshold.setEnabled(not chroma)

    def _profile(self) -> AssetImportProfile:
        return AssetImportProfile(
            mode=str(self.mode_combo.currentData()),
            alpha_threshold=self.alpha_threshold.value(),
            key_color_rgb=(self.key_r.value(), self.key_g.value(), self.key_b.value()),
            color_tolerance=self.tolerance.value(),
            min_component_area=self.min_component.value(),
            erode_px=self.erode.value(),
            dilate_px=self.dilate.value(),
            blend_mode=self.blend_mode.currentData(),
        )

    def _choose_asset_file(self, title: str) -> Path | None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            title,
            str(Path.cwd()),
            "Images (*.png *.webp *.bmp *.tga *.jpg *.jpeg);;All files (*)",
        )
        return Path(path) if path else None

    def _import_image(self) -> None:
        path = self._choose_asset_file("Import Local Asset")
        if path is None:
            return
        try:
            result = self.store.import_asset(path, profile=self._profile(), expected_revision=self.library.revision)
            self.library = result.library
            self._refresh_assets(select_id=(result.imported_assets[0].asset_id if result.imported_assets else (result.deduplicated_asset_ids[0] if result.deduplicated_asset_ids else "")))
        except Exception as exc:
            self._show_error("Asset import failed", exc)

    def _review_video_masks(self):
        path,_=QFileDialog.getOpenFileName(self,"打开未审核视频 Mask 候选包","","Mask candidates (*.json)")
        if not path:return
        try:
            from .mask_asset_review import MaskAssetReviewDialog
            source=None
            if self.koyori_project_manifest_path is not None:
                from automation_studio.replay_review_workbench import resolve_replay_dataset_from_koyori_project
                source=resolve_replay_dataset_from_koyori_project(self.koyori_project_manifest_path)
            dialog=MaskAssetReviewDialog(self.store,path,self,source_root=source)
            dialog.exec();self._refresh_assets()
        except Exception as exc:self._show_error("视频 Mask 审核未打开",exc)

    def _acquire_video_masks(self):
        try:
            from .mask_asset_review import VideoMaskAcquisitionDialog
            VideoMaskAcquisitionDialog(library_store=self.store,parent=self,
                project_manifest=self.koyori_project_manifest_path).exec();self._refresh_assets()
        except Exception as exc:self._show_error('视频候选入口未打开',exc)

    def _configure_video_resources(self):
        try:
            from .mask_asset_review import VideoWorkflowResourcesDialog
            from automation_studio.koyori_project_video_resources import resolve_video_resource,ROLE_REVIEWED_ASSET_LIBRARY
            dialog=VideoWorkflowResourcesDialog(self.koyori_project_manifest_path,library_root=self.store.project_root,parent=self)
            if dialog.exec()!=QDialog.Accepted:return
            result=resolve_video_resource(self.koyori_project_manifest_path,ROLE_REVIEWED_ASSET_LIBRARY)
            if result.path is None:raise ValueError(result.reason)
            self.store=TrainingAssetLibraryStore(result.path);self._refresh_assets()
        except Exception as exc:self._show_error('项目素材配置未应用',exc)

    def _choose_library_dataset(self):
        path=QFileDialog.getExistingDirectory(self,"选择独立素材库 AnnotationProject",str(self.store.project_root))
        if not path:return
        try:
            store=TrainingAssetLibraryStore(path);library=store.load()
            self.store=store;self.library=library;self.sprite_preview.clear();self.mask_preview.clear();self.asset_detail.clear()
            self._refresh_assets()
        except Exception as exc:self._show_error("素材库来源未切换",exc)

    def _import_folder(self) -> None:
        root = QFileDialog.getExistingDirectory(
            self,
            "Import Folder of Local Asset Frames",
            str(Path.cwd()),
        )
        if not root:
            return
        try:
            result = self.store.import_asset_folder(
                root,
                profile=self._profile(),
                recursive=self.folder_recursive.isChecked(),
                skip_empty=True,
                expected_revision=self.library.revision,
            )
            self.library = result.library
            selected = (
                result.imported_assets[0].asset_id
                if result.imported_assets
                else (
                    result.deduplicated_asset_ids[0]
                    if result.deduplicated_asset_ids
                    else ""
                )
            )
            self._refresh_assets(select_id=selected)
            QMessageBox.information(
                self,
                "Asset folder intake completed",
                f"Candidates: {result.candidate_count}\n"
                f"Imported: {len(result.imported_assets)}\n"
                f"Already present: {len(result.deduplicated_asset_ids)}\n"
                f"Skipped empty: {len(result.skipped_sources)}\n\n"
                "All accepted files were committed through one TrainingAssetLibrary revision.",
            )
        except Exception as exc:
            self._show_error("Asset folder import failed", exc)

    def _import_sheet(self) -> None:
        path = self._choose_asset_file("Import Sprite Sheet")
        if path is None:
            return
        try:
            result = self.store.import_sprite_sheet(
                path,
                rows=self.sheet_rows.value(),
                columns=self.sheet_columns.value(),
                profile=self._profile(),
                skip_empty=True,
                expected_revision=self.library.revision,
            )
            self.library = result.library
            self._refresh_assets(select_id=(result.imported_assets[0].asset_id if result.imported_assets else ""))
        except Exception as exc:
            self._show_error("Sprite sheet import failed", exc)

    def _delete_selected_assets(self) -> None:
        selected_items = self.asset_list.selectedItems()
        asset_ids = tuple(
            str(item.data(Qt.UserRole) or "")
            for item in selected_items
            if str(item.data(Qt.UserRole) or "")
        )
        if not asset_ids:
            QMessageBox.information(
                self,
                "Delete Asset",
                "Select one or more Asset Library entries first.",
            )
            return
        selected_assets = [
            asset
            for asset in self.library.assets
            if asset.asset_id in set(asset_ids)
        ]
        names = "\n".join(f"• {asset.source_name}" for asset in selected_assets[:12])
        if len(selected_assets) > 12:
            names += f"\n… and {len(selected_assets) - 12} more"
        answer = QMessageBox.question(
            self,
            "Delete selected Asset Library entries?",
            f"Remove {len(selected_assets)} selected asset(s)?\n\n{names}\n\n"
            "Only the Asset Library sprite/mask copies are removed. "
            "If any existing synthetic dataset provenance references one of these assets, deletion will be blocked.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = self.store.remove_assets(
                asset_ids,
                expected_revision=self.library.revision,
            )
            self.library = result.library
            self._refresh_assets()
            self.sprite_preview.clear()
            self.sprite_preview.setText("请选择右侧素材")
            self.mask_preview.clear()
            self.mask_preview.setText("请选择右侧素材")
            self.asset_detail.clear()
            message = f"Removed {len(result.removed_assets)} asset(s)."
            if result.orphaned_files:
                message += (
                    "\n\nLibrary truth is clean, but some unreferenced files could not be deleted:\n"
                    + "\n".join(result.orphaned_files[:12])
                )
            QMessageBox.information(self, "Asset removal completed", message)
        except Exception as exc:
            self._show_error("Asset removal failed", exc)

    def _refresh_assets(self, *, select_id: str = "") -> None:
        self.library = self.store.load()
        self.asset_list.blockSignals(True)
        self.asset_list.clear()
        select_row = -1
        active_ids={a.asset_id for a in self.store.active_assets(self.library)}
        for row, asset in enumerate(self.library.assets):
            name=asset.extras.get('reviewed_mask_provenance',{}).get('review',{}).get('semantic_class_name','未指定')
            history=' | 历史版本（已有改类替代）' if asset.asset_id not in active_ids else ''
            item = QListWidgetItem(f"{asset.source_name}\n{asset.sprite_width}×{asset.sprite_height} | {asset.extraction_profile.mode} | 类别：{name}{history}")
            item.setData(Qt.UserRole, asset.asset_id)
            self.asset_list.addItem(item)
            if asset.asset_id == select_id:
                select_row = row
        self.asset_list.blockSignals(False)
        if select_row >= 0:
            self.asset_list.setCurrentRow(select_row)
        elif self.asset_list.count() and self.asset_list.currentRow() < 0:
            self.asset_list.setCurrentRow(0)
        self.status.setText(
            f"Data-only | project={self.library.project_id} | asset revision={self.library.revision} | assets={len(self.library.assets)}"
        )

    def _asset_selected(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current is None:
            return
        asset_id = str(current.data(Qt.UserRole) or "")
        asset = next((item for item in self.library.assets if item.asset_id == asset_id), None)
        if asset is None:
            return
        self._show_asset(asset)

    def _show_asset(self, asset: TrainingAssetRecord) -> None:
        sprite_path = self.store.project_root / asset.sprite_relative_path
        mask_path = self.store.project_root / asset.mask_relative_path
        self._set_pixmap(self.sprite_preview, QPixmap(str(sprite_path)))
        self._set_pixmap(self.mask_preview, QPixmap(str(mask_path)))
        box = asset.source_region
        self.asset_detail.setText(
            f"{asset.asset_id}\n"
            f"source: {asset.source_name}\n"
            f"bbox: [{box.x:.0f}, {box.y:.0f}, {box.width:.0f}, {box.height:.0f}]\n"
            f"mask pixels: {asset.opaque_pixel_count}\n"
            f"blend: {asset.extraction_profile.blend_mode.title()}\n"
            f"sprite: {asset.sprite_relative_path}\n"
            f"mask: {asset.mask_relative_path}"
        )

    @staticmethod
    def _set_pixmap(label: QLabel, pixmap: QPixmap) -> None:
        if pixmap.isNull():
            label.setText("暂无预览")
            return
        label.setPixmap(pixmap.scaled(label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _show_error(self, title: str, exc: Exception) -> None:
        QMessageBox.critical(self, title, str(exc))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Automation Studio Layer 5F Asset Importer")
    parser.add_argument("project_root")
    parser.add_argument('--koyori-project')
    args = parser.parse_args(argv)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    apply_modern_theme(app)
    window = AssetImporterWindow(args.project_root,koyori_project_manifest_path=args.koyori_project)
    window.show()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
