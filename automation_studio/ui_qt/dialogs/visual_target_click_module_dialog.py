from __future__ import annotations

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
    QInputDialog,
)

from automation_studio.services import WindowService
from automation_studio.visual_target_click_module_authoring import VisualTargetClickModuleRequest

VISUAL_TARGET_CLICK_MODULE_DIALOG_CONTRACT = (
    "qt_visual_target_click_composite_authoring_standard_blueprint_child_only_v0_1"
)


class VisualTargetClickModuleDialog(QDialog):
    """Wizard for one canonical visual-target click child definition.

    The dialog creates an authoring request only. It owns no RuntimePlan, Runner,
    capture session or input authority.
    """

    def __init__(
        self,
        *,
        window_service: WindowService | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.window_service = window_service
        self._rgb = (110, 190, 235)
        self.setObjectName("VisualTargetClickModuleDialog")
        self.setWindowTitle("创建视觉目标点击模块")
        self.setModal(True)
        self.resize(690, 650)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)
        boundary = QLabel(
            "将生成一个可双击展开的 Canonical 子蓝图。内部仍是普通 Blueprint v2 节点、正式资源、标准编译器与唯一 Runner。",
            self,
        )
        boundary.setWordWrap(True)
        root.addWidget(boundary)

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        root.addLayout(form, 1)

        self.module_id_edit = QLineEdit("visual_target_click", self)
        self.module_id_edit.setPlaceholderText("ASCII 稳定 ID，例如 visual_target_click")
        form.addRow("模块 ID", self.module_id_edit)

        self.display_name_edit = QLineEdit("视觉目标点击循环", self)
        form.addRow("显示名称", self.display_name_edit)

        window_row = QHBoxLayout()
        self.choose_window_button = QPushButton("选择当前窗口…", self)
        self.choose_window_button.clicked.connect(self._choose_window)
        window_row.addWidget(self.choose_window_button)
        window_row.addStretch(1)
        form.addRow("目标窗口", window_row)

        self.title_mode_combo = QComboBox(self)
        for mode in ("contains", "exact", "prefix", "suffix"):
            self.title_mode_combo.addItem(mode, mode)
        form.addRow("标题匹配", self.title_mode_combo)

        self.title_value_edit = QLineEdit(self)
        self.title_value_edit.setPlaceholderText("建议保留稳定关键词，不要固定标签页数量等易变后缀")
        form.addRow("标题内容", self.title_value_edit)

        self.window_class_edit = QLineEdit(self)
        form.addRow("窗口类", self.window_class_edit)

        self.process_edit = QLineEdit(self)
        form.addRow("进程文件", self.process_edit)

        color_row = QHBoxLayout()
        self.color_preview = QLabel(self)
        self.color_preview.setFixedSize(56, 28)
        self.color_button = QPushButton("选择目标颜色…", self)
        self.color_button.clicked.connect(self._choose_color)
        color_row.addWidget(self.color_preview)
        color_row.addWidget(self.color_button)
        color_row.addStretch(1)
        form.addRow("目标颜色", color_row)
        self._refresh_color_preview()

        self.tolerance_spin = QSpinBox(self)
        self.tolerance_spin.setRange(0, 255)
        self.tolerance_spin.setValue(12)
        form.addRow("颜色容差", self.tolerance_spin)

        self.min_pixels_spin = QSpinBox(self)
        self.min_pixels_spin.setRange(1, 10_000_000)
        self.min_pixels_spin.setValue(48)
        form.addRow("最小总像素", self.min_pixels_spin)

        self.multi_instance_check = QCheckBox("输出独立连通目标实例", self)
        self.multi_instance_check.setChecked(True)
        form.addRow("多目标实例", self.multi_instance_check)

        self.component_min_spin = QSpinBox(self)
        self.component_min_spin.setRange(1, 1_000_000)
        self.component_min_spin.setValue(48)
        form.addRow("单实例最小像素", self.component_min_spin)

        self.max_instances_spin = QSpinBox(self)
        self.max_instances_spin.setRange(1, 512)
        self.max_instances_spin.setValue(64)
        form.addRow("最大实例数", self.max_instances_spin)

        self.click_count_spin = QSpinBox(self)
        self.click_count_spin.setRange(1, 100_000)
        self.click_count_spin.setValue(30)
        form.addRow("完成点击数", self.click_count_spin)

        self.max_elapsed_spin = QSpinBox(self)
        self.max_elapsed_spin.setRange(100, 3_600_000)
        self.max_elapsed_spin.setValue(120_000)
        self.max_elapsed_spin.setSuffix(" ms")
        form.addRow("最大运行时长", self.max_elapsed_spin)

        self.wait_spin = QDoubleSpinBox(self)
        self.wait_spin.setRange(0.0, 10.0)
        self.wait_spin.setDecimals(3)
        self.wait_spin.setSingleStep(0.001)
        self.wait_spin.setValue(0.005)
        self.wait_spin.setSuffix(" s")
        form.addRow("无目标等待", self.wait_spin)

        self.capture_combo = QComboBox(self)
        self.capture_combo.addItem("Native WGC GPU Surface", "native_wgc_gpu_surface")
        self.capture_combo.addItem("WGC Window", "wgc_window")
        self.capture_combo.addItem("MSS Window Client", "mss_window_client")
        form.addRow("截图后端", self.capture_combo)

        buttons = QDialogButtonBox(parent=self)
        create_button = buttons.addButton("创建", QDialogButtonBox.AcceptRole)
        create_button.setObjectName("createVisualTargetClickModuleButton")
        buttons.addButton(QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _choose_window(self) -> None:
        if self.window_service is None:
            QMessageBox.information(self, "窗口选择不可用", "当前没有 WindowService，可手动填写匹配条件。")
            return
        try:
            windows = self.window_service.list_windows(include_noise=False)
            if not windows:
                windows = self.window_service.list_windows(include_noise=True)
        except Exception as exc:
            QMessageBox.warning(self, "窗口枚举失败", str(exc))
            return
        if not windows:
            QMessageBox.information(self, "没有可用窗口", "请确认目标窗口可见且未最小化。")
            return
        labels = [item.display_label() for item in windows]
        choice, ok = QInputDialog.getItem(self, "选择目标窗口", "窗口：", labels, 0, False)
        if not ok or not choice:
            return
        selected = windows[labels.index(choice)]
        self.title_value_edit.setText(str(selected.title or ""))
        self.window_class_edit.setText(str(selected.class_name or ""))
        self.process_edit.setText(str(selected.process_executable or ""))
        # A browser title often contains volatile tab-count/profile suffixes.
        # Keep the mode visible and user-editable instead of guessing a hidden
        # substring or persisting HWND/PID.
        self.title_mode_combo.setCurrentIndex(max(0, self.title_mode_combo.findData("contains")))

    def _choose_color(self) -> None:
        current = QColor(*self._rgb)
        color = QColorDialog.getColor(current, self, "选择目标颜色")
        if not color.isValid():
            return
        self._rgb = (color.red(), color.green(), color.blue())
        self._refresh_color_preview()

    def _refresh_color_preview(self) -> None:
        r, g, b = self._rgb
        self.color_preview.setText(f"{r},{g},{b}")
        self.color_preview.setStyleSheet(
            f"background: rgb({r},{g},{b}); border: 1px solid #808080; color: "
            f"{'#111' if (r + g + b) > 420 else '#fff'};"
        )

    def request(self) -> VisualTargetClickModuleRequest:
        click_count = int(self.click_count_spin.value())
        return VisualTargetClickModuleRequest(
            module_id=self.module_id_edit.text().strip(),
            display_name=self.display_name_edit.text().strip() or self.module_id_edit.text().strip(),
            title_match_mode=str(self.title_mode_combo.currentData() or "contains"),
            title_match_value=self.title_value_edit.text().strip(),
            window_class=self.window_class_edit.text().strip(),
            process_executable=self.process_edit.text().strip(),
            target_rgb=tuple(int(item) for item in self._rgb),
            tolerance=int(self.tolerance_spin.value()),
            min_pixels=int(self.min_pixels_spin.value()),
            multi_instance=bool(self.multi_instance_check.isChecked()),
            component_min_pixels=int(self.component_min_spin.value()),
            component_max_instances=int(self.max_instances_spin.value()),
            click_count=click_count,
            max_cycles=max(5000, click_count * 120),
            max_elapsed_ms=int(self.max_elapsed_spin.value()),
            wait_seconds=float(self.wait_spin.value()),
            capture_provider_id=str(self.capture_combo.currentData() or "native_wgc_gpu_surface"),
        )

    def _validate_and_accept(self) -> None:
        try:
            self.request().validate()
        except Exception as exc:
            QMessageBox.warning(self, "无法创建模块", str(exc))
            return
        self.accept()


__all__ = [
    "VISUAL_TARGET_CLICK_MODULE_DIALOG_CONTRACT",
    "VisualTargetClickModuleDialog",
]
