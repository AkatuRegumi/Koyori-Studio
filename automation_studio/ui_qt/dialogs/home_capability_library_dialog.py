"""Capability library management dialog with human-first overview and formal presentation editing."""
import json
from heapq import nlargest
from pathlib import Path

from PySide6.QtCore import QUrl, Qt, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSplitter,
    QTabWidget, QVBoxLayout, QWidget,
)

from automation_studio.learned_capability_composition import approved_capability_rows, has_sequence_interface
from automation_studio.learned_capability_dependency_closure import (
    load_dependency_closure_manifest, read_materialized_template_pngs,
)
from automation_studio.learned_capability_manifest import load_learned_capability_manifest
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryEntry, create_default_learned_capability_registry_repository,
)
from automation_studio.run_reports import read_canonical_run_evidence, resolve_canonical_run_evidence_path
from automation_studio.run_storage_settings import resolve_canonical_run_output_dir
from automation_studio.runtime_plan.diagnostics import bounded_failure_summary_text
from automation_studio.strategy_memory_repository import create_default_durable_strategy_repository
from automation_studio.ui_qt.widgets.template_preview_strip import TemplatePreviewStrip

_ORIGIN_LABELS = {
    "computer_use_verified_replay": "桌面探索回放",
    "authored_saved_blueprint": "已审阅蓝图",
    "human_demonstration_candidate_admission": "人工演示学习",
    "verified_gameplay_skill_binding": "游戏技能绑定",
    "package_admission": "导入能力包",
}
_ADMISSION_LABELS = {
    "approved": "已批准",
    "promoted": "已晋级",
    "draft": "草稿",
    "rejected": "已拒绝",
    "deprecated": "已弃用",
    "legacy": "旧版",
}
_SIDE_EFFECT_LABELS = {
    "OBSERVE": "仅观察",
    "FOCUS_WINDOW": "聚焦窗口",
    "SEND_INPUT": "键鼠操作",
}
_DEPENDENCY_KIND_LABELS = {
    "template_image": "识别模板",
    "subblueprint_document": "子蓝图",
    "model_artifact": "模型文件",
}


def _short_revision(revision: str) -> str:
    text = str(revision or "").strip()
    return text[-8:] if len(text) > 12 else text


def _origin_label(origin_kind: str) -> str:
    return _ORIGIN_LABELS.get(str(origin_kind or "").strip(), "历史入库")


def _summarize_triggers(manifest: dict) -> str:
    parts: list[str] = []
    intent = manifest.get("intent_signature") or {}
    if isinstance(intent, dict):
        goal = str(intent.get("goal") or "").strip()
        if goal:
            parts.append(goal)
        triggers = intent.get("exact_goal_or_trigger")
        if isinstance(triggers, str) and triggers.strip() and triggers.strip() not in parts:
            parts.append(triggers.strip())
        elif isinstance(triggers, list):
            for item in triggers:
                text = str(item or "").strip()
                if text and text not in parts:
                    parts.append(text)
    for tag in manifest.get("semantic_tags") or []:
        text = str(tag or "").strip()
        if text and text not in parts:
            parts.append(text)
    if not parts and manifest.get("intent_family"):
        parts.append(str(manifest["intent_family"]))
    return "、".join(parts[:6]) + ("…" if len(parts) > 6 else "") if parts else "未声明"


def _summarize_applicability(manifest: dict) -> str:
    items: list[str] = []
    policy = str(manifest.get("side_effect_policy") or "").strip()
    if policy:
        items.append(_SIDE_EFFECT_LABELS.get(policy, policy))
    app = manifest.get("applicability") or {}
    if isinstance(app, dict):
        scope = str(app.get("execution_scope") or "").strip()
        monitor = app.get("monitor_index")
        if scope:
            label = f"{scope} / 显示器 {monitor}" if isinstance(monitor, int) else scope
            items.append(label)
        windows = app.get("window_selectors") or []
        if isinstance(windows, list) and windows:
            names = [str(row[0] if isinstance(row, (list, tuple)) and row else row) for row in windows[:3]]
            items.append("窗口：" + "、".join(names))
        env = str(app.get("environment_contract_id") or "").strip()
        if env:
            items.append(f"环境：{env}")
        learning_scope = str(app.get("learning_scope_id") or "").strip()
        if learning_scope:
            items.append(f"作用域：{learning_scope}")
    return " · ".join(items) if items else "未声明"


def _summarize_verification(manifest: dict) -> str:
    verification = manifest.get("verification") or {}
    if not isinstance(verification, dict) or not verification:
        return "未声明"
    scene_path = str(verification.get("scene_path") or "").strip()
    operator = str(verification.get("operator") or "").strip()
    if scene_path and operator:
        expected = verification.get("expected")
        return f"场景路径 {scene_path} {operator} {expected!r}"
    kind = str(verification.get("kind") or verification.get("mode") or "").strip()
    return kind or "已配置效果验证"


def _summarize_provenance(provenance: dict) -> dict:
    if not isinstance(provenance, dict):
        return {}
    compact = {}
    for key in (
        "source_kind", "run_ref", "source_blueprint_path", "source_blueprint_sha256",
        "source_subject_id", "review_id", "proposer", "source_refs",
    ):
        if key in provenance and provenance[key] not in ("", None, [], {}):
            compact[key] = provenance[key]
    evidence = provenance.get("terminal_learning_evidence")
    if isinstance(evidence, dict):
        truth = evidence.get("truth") or {}
        receipt = evidence.get("canonical_terminal_receipt") or {}
        compact["terminal_learning_evidence"] = {
            "run_id": receipt.get("run_id"),
            "run_state": receipt.get("run_state"),
            "effect_state": truth.get("effect_state") or (receipt.get("semantic_verification") or {}).get("state"),
            "verified_learning_eligible": truth.get("verified_learning_eligible"),
        }
    return compact or provenance


def _make_value_label(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return label


class _EditPresentationDialog(QDialog):
    def __init__(self, *, display_name: str, description: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("编辑能力名称与说明")
        self.resize(460, 260)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name_input = QLineEdit(display_name)
        self.name_input.setMaxLength(160)
        self.name_input.setPlaceholderText("输入便于识别的中文或英文名称")
        form.addRow("显示名称", self.name_input)
        self.description_input = QPlainTextEdit(description)
        self.description_input.setPlaceholderText("可选：记录适用场景、使用注意事项等")
        self.description_input.setMaximumHeight(100)
        form.addRow("备注说明", self.description_input)
        layout.addLayout(form)
        hint = QLabel("仅修改显示名称与备注说明，不改动入库蓝图、内容哈希和触发条件；如需修改步骤或触发词，请编辑源蓝图并重新验证发布。")
        hint.setTextFormat(Qt.PlainText)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("保存")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _accept_if_valid(self):
        if not self.name_input.text().strip():
            QMessageBox.warning(self, "名称不能为空", "请输入能力的显示名称。")
            return
        if len(self.description_input.toPlainText().strip()) > 1000:
            QMessageBox.warning(self, "说明过长", "备注说明请控制在 1000 字以内。")
            return
        self.accept()

    def values(self) -> tuple[str, str]:
        return self.name_input.text().strip(), self.description_input.toPlainText().strip()


class HomeCapabilityLibraryDialog(QDialog):
    shortcuts_changed = Signal()

    def __init__(self, controller, parent=None, *, companion_service=None):
        super().__init__(parent)
        self.controller = controller
        self.companion_service = companion_service
        self.registry = create_default_learned_capability_registry_repository()
        self.library = self.registry.library_repository
        self.source_path = ""
        self.current_manifest: dict = {}
        self.setWindowTitle("能力库管理")
        self.resize(940, 620)
        layout = QVBoxLayout(self)

        filters = QHBoxLayout()
        self.search = QLineEdit(placeholderText="搜索名称、说明、标签或能力 ID")
        self.search.setAccessibleName("搜索能力")
        self.search.textChanged.connect(self._filter_entries)
        filters.addWidget(self.search, 1)
        self.status_filter = QComboBox()
        self.status_filter.addItems(["全部状态", "仅已启用", "仅已撤销"])
        self.status_filter.currentIndexChanged.connect(self._filter_entries)
        filters.addWidget(self.status_filter)
        review_run = QPushButton("审阅已验证 Run…")
        review_run.clicked.connect(self._review_run)
        filters.addWidget(review_run)
        self.compose_button = QPushButton("组合为多步蓝图…")
        self.compose_button.clicked.connect(self._compose)
        filters.addWidget(self.compose_button)
        refresh = QPushButton("刷新")
        refresh.clicked.connect(self.refresh)
        filters.addWidget(refresh)
        layout.addLayout(filters)

        splitter = QSplitter(Qt.Horizontal)
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self.count_label = QLabel()
        self.count_label.setTextFormat(Qt.PlainText)
        left_layout.addWidget(self.count_label)
        self.entries = QListWidget()
        self.entries.setSpacing(3)
        self.entries.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.entries.setTextElideMode(Qt.ElideRight)
        self.entries.currentItemChanged.connect(self._selection_changed)
        left_layout.addWidget(self.entries, 1)
        splitter.addWidget(left_panel)

        self.detail_tabs = QTabWidget()
        overview_page = QWidget()
        overview_outer = QVBoxLayout(overview_page)
        overview_outer.setContentsMargins(8, 8, 8, 8)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        overview_body = QWidget()
        overview_layout = QVBoxLayout(overview_body)
        overview_layout.setContentsMargins(6, 6, 6, 6)
        overview_layout.setSpacing(8)

        header_row = QHBoxLayout()
        self.title_label = _make_value_label("未选择能力")
        title_font = QFont(self.title_label.font())
        title_font.setPointSize(max(title_font.pointSize() + 3, 12))
        title_font.setBold(True)
        self.title_label.setFont(title_font)
        header_row.addWidget(self.title_label, 1)
        self.rename_button = QPushButton("编辑名称与说明…")
        self.rename_button.clicked.connect(self._edit_presentation)
        header_row.addWidget(self.rename_button)
        overview_layout.addLayout(header_row)

        self.badge_label = _make_value_label()
        overview_layout.addWidget(self.badge_label)
        self.description_label = _make_value_label()
        overview_layout.addWidget(self.description_label)

        divider = QFrame()
        divider.setFrameShape(QFrame.HLine)
        divider.setFrameShadow(QFrame.Sunken)
        overview_layout.addWidget(divider)

        overview_form = QFormLayout()
        overview_form.setLabelAlignment(Qt.AlignRight | Qt.AlignTop)
        overview_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        overview_form.setVerticalSpacing(10)
        overview_form.setHorizontalSpacing(14)
        self.trigger_value = _make_value_label()
        self.scope_value = _make_value_label()
        self.verification_value = _make_value_label()
        self.dependencies_value = _make_value_label()
        self.source_value = _make_value_label()
        self.memory_value = _make_value_label()
        self.identity_value = _make_value_label()
        overview_form.addRow("触发与标签：", self.trigger_value)
        overview_form.addRow("适用范围：", self.scope_value)
        overview_form.addRow("效果验证：", self.verification_value)
        overview_form.addRow("依赖资源：", self.dependencies_value)
        overview_form.addRow("修订源蓝图：", self.source_value)
        overview_form.addRow("运行经验：", self.memory_value)
        overview_form.addRow("能力标识：", self.identity_value)
        overview_layout.addLayout(overview_form)
        self.check_button = QPushButton("检查规划与执行条件")
        self.check_button.clicked.connect(self._check_asset)
        overview_layout.addWidget(self.check_button)
        self.readiness = _make_value_label()
        overview_layout.addWidget(self.readiness)
        self.repair_button = QPushButton("选择输出后端并提出修订…")
        self.repair_button.clicked.connect(self._propose_output)
        overview_layout.addWidget(self.repair_button)
        self.window_button = QPushButton("转为窗口逐步技能草稿…")
        self.window_button.clicked.connect(self._window_click)
        overview_layout.addWidget(self.window_button)
        self.template_preview = TemplatePreviewStrip(overview_body)
        overview_layout.addWidget(self.template_preview)
        overview_layout.addStretch(1)
        scroll.setWidget(overview_body)
        overview_outer.addWidget(scroll, 1)
        self.detail_tabs.addTab(overview_page, "概览")

        tech_page = QWidget()
        tech_layout = QVBoxLayout(tech_page)
        tech_layout.setContentsMargins(8, 8, 8, 8)
        tech_actions = QHBoxLayout()
        self.preview_button = QPushButton("只读查看入库蓝图")
        self.preview_button.clicked.connect(self._preview_blueprint)
        self.locate_button = QPushButton("打开所在位置")
        self.locate_button.clicked.connect(self._locate)
        self.failures_button = QPushButton("查看近期失败证据…")
        self.failures_button.clicked.connect(self._show_failure)
        self.copy_revision_button = QPushButton("复制修订上下文")
        self.copy_revision_button.clicked.connect(self._copy_revision_context)
        for button in (self.preview_button, self.locate_button, self.failures_button, self.copy_revision_button):
            tech_actions.addWidget(button)
        tech_layout.addLayout(tech_actions)
        self.details = QPlainTextEdit(readOnly=True)
        tech_layout.addWidget(self.details, 1)
        self.detail_tabs.addTab(tech_page, "技术详情与证据")

        splitter.addWidget(self.detail_tabs)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 5)
        splitter.setSizes([290, 620])
        layout.addWidget(splitter, 1)

        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        actions = QDialogButtonBox(QDialogButtonBox.Close)
        actions.button(QDialogButtonBox.Close).setText("关闭")
        actions.rejected.connect(self.reject)
        self.trial_button = actions.addButton("提交干跑试验", QDialogButtonBox.ActionRole)
        self.trial_button.clicked.connect(self._trial)
        self.live_button = actions.addButton("运行此能力（真实输入）…", QDialogButtonBox.ActionRole)
        self.live_button.clicked.connect(lambda: self._trial(real_input=True))
        self.pin_button = actions.addButton("置顶到首页", QDialogButtonBox.ActionRole)
        self.pin_button.clicked.connect(self._toggle_pin)
        self.pin_button.setVisible(companion_service is not None)
        self.source_button = actions.addButton("打开源蓝图…", QDialogButtonBox.ActionRole)
        self.source_button.clicked.connect(self._open_source)
        self.revoke_button = actions.addButton("撤销批准…", QDialogButtonBox.ActionRole)
        self.revoke_button.clicked.connect(self._revoke)
        layout.addWidget(actions)
        self.refresh()

    def _read_strategy_memory(self):
        try:
            status = self.controller.activity_ledger_status(include_strategy_memory=True)
        except (OSError, RuntimeError, ValueError):
            status = {}
        if summary := status.get("strategy_memory"):
            return {"来源": "Resident", **summary}
        repository = create_default_durable_strategy_repository()
        if repository.path.is_file():
            try:
                snapshot = repository.load()
            except OSError:
                return {}
            if snapshot.ok and snapshot.found:
                state = snapshot.state
                return {
                    "来源": "本地 StrategyMemory", "revision": state["revision"],
                    "episode_count": state["episode_count"],
                    "performance_record_count": len(state["performance"]),
                    "commit_receipt_count": len(state["commit_receipts"]),
                }
        return {}

    @staticmethod
    def _membership_key(entry):
        return entry["capability_id"], entry["learned_capability_revision"]

    @staticmethod
    def _manifest(entry):
        if entry["manifest_path"]:
            return load_learned_capability_manifest(entry["manifest_path"]).to_dict()
        return {}

    def refresh(self):
        self.strategy_memory = self._read_strategy_memory()
        self.snapshot = self.library.snapshot(validate_assets=False)
        self.status.clear()
        if not self.snapshot["ok"]:
            self.status.setText(self.snapshot["error_code"])
        try:
            derived = self.registry.synchronize() if self.snapshot["ok"] else {"entries": []}
        except (OSError, ValueError) as exc:
            derived = {"entries": []}
            self.status.setText(f"能力索引同步失败 · {exc}")
        self.indexed = {(row["capability_id"], row["revision"]): row for row in derived["entries"]}
        self.approved = approved_capability_rows(derived)
        self.compose_button.setEnabled(bool(self.approved))
        entries = list(self.snapshot["entries"])
        revision_counts: dict[str, int] = {}
        for entry in entries:
            cid = entry["capability_id"]
            revision_counts[cid] = revision_counts.get(cid, 0) + 1
        entries.sort(key=lambda item: (not bool(item.get("enabled", True)),))
        self.rows = []
        for entry in entries:
            identity = self._membership_key(entry)
            metadata = self.indexed.get(identity)
            if metadata is None:
                try:
                    metadata = self._manifest(entry)
                except (OSError, ValueError):
                    metadata = {}
            name = metadata.get("display_name") or identity[0]
            description = metadata.get("description") or ""
            admission_raw = metadata.get("admission_state", "无索引")
            state = "已启用" if entry["enabled"] else "已撤销"
            origin = _origin_label(entry.get("origin_kind", ""))
            subtitle = f"{state} · {origin}"
            if revision_counts.get(identity[0], 0) > 1:
                subtitle += f" · #{_short_revision(identity[1])}"
            label = f"{name}\n{subtitle}"
            searchable = " ".join([
                name, description, identity[0], identity[1], admission_raw, state, origin,
                entry.get("origin_kind") or "", *metadata.get("semantic_tags", []),
                *metadata.get("semantic_tokens", []),
            ]).casefold()
            self.rows.append((entry, label, searchable, name, admission_raw, state, origin))
        self._filter_entries()

    def _filter_entries(self):
        selected = self.entries.currentItem()
        key = self._membership_key(selected.data(Qt.UserRole)) if selected is not None else None
        self.entries.clear()
        terms = self.search.text().casefold().split()
        mode = self.status_filter.currentIndex()
        row_to_select = 0
        enabled_total = sum(1 for row in self.rows if row[0].get("enabled", True))
        for entry, label, searchable, _name, _admission, _state, _origin in self.rows:
            if mode == 1 and not entry.get("enabled", True):
                continue
            if mode == 2 and entry.get("enabled", True):
                continue
            if not all(term in searchable for term in terms):
                continue
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, entry)
            item.setToolTip(f"{entry['capability_id']} · {entry['learned_capability_revision']}")
            if not entry.get("enabled", True):
                item.setForeground(QColor("#8c8c9e"))
            if self._membership_key(entry) == key:
                row_to_select = self.entries.count()
            self.entries.addItem(item)
        self.count_label.setText(f"共 {self.entries.count()} 项（库内总计 {len(self.rows)}，已启用 {enabled_total}）")
        if self.entries.count():
            self.entries.setCurrentRow(row_to_select)
        self._selection_changed(self.entries.currentItem())

    def _entry(self):
        return self.entries.currentItem().data(Qt.UserRole)

    def _clear_overview(self):
        self.title_label.setText("无匹配能力")
        self.badge_label.setText("")
        self.description_label.setText("调整搜索词或筛选状态，或点击「审阅已验证 Run…」添加已验证能力。")
        for widget in (
            self.trigger_value, self.scope_value, self.verification_value,
            self.dependencies_value, self.source_value, self.memory_value, self.identity_value,
        ):
            widget.setText("—")

    def _selection_changed(self, item):
        entry = item.data(Qt.UserRole) if item is not None else None
        self._project_pin(entry)
        asset_exists = entry is not None and Path(entry["asset_path"]).is_file()
        has_manifest = entry is not None and not bool(entry.get("legacy_asset", False)) and bool(entry.get("manifest_path"))
        self.locate_button.setEnabled(asset_exists)
        self.preview_button.setEnabled(asset_exists)
        self.trial_button.setEnabled(asset_exists and entry["enabled"] and self._membership_key(entry) in self.indexed)
        self.live_button.setEnabled(self.trial_button.isEnabled())
        self.check_button.setEnabled(self.trial_button.isEnabled())
        self.readiness.clear()
        self.window_button.hide()
        self.repair_button.hide()
        self.revoke_button.setEnabled(entry is not None and entry["enabled"])
        self.rename_button.setEnabled(has_manifest)
        self.failures_button.setEnabled(entry is not None)
        self.copy_revision_button.setEnabled(entry is not None)
        self.source_path = ""
        self.current_manifest = {}
        self.template_preview.set_templates([])
        self.source_button.setEnabled(False)
        if entry is None:
            self._clear_overview()
            self.details.setPlainText("无匹配能力")
            return

        identity = self._membership_key(entry)
        indexed_row = self.indexed.get(identity) or {}
        manifest: dict = {}
        manifest_error = ""
        try:
            manifest = self._manifest(entry)
            self.current_manifest = manifest
        except (OSError, ValueError) as exc:
            manifest_error = str(exc)

        name = manifest.get("display_name") or indexed_row.get("display_name") or identity[0]
        description = manifest.get("description") or indexed_row.get("description") or ""
        admission_raw = manifest.get("admission_state") or indexed_row.get("admission_state") or "无索引"
        admission_cn = _ADMISSION_LABELS.get(admission_raw, admission_raw)
        state = "已启用" if entry["enabled"] else "已撤销"
        origin_cn = _origin_label(entry.get("origin_kind", ""))

        self.source_path = (manifest.get("provenance") or {}).get("source_blueprint_path", "")
        if self.source_path:
            source = Path(self.source_path)
            self.source_button.setEnabled(source.is_file() and not source.resolve().is_relative_to(self.library.assets_dir))

        closure_rows = []
        closure_error = ""
        relative = entry.get("dependency_closure_relative_path")
        if relative:
            try:
                closure_path = (self.library.root / relative).resolve()
                if not closure_path.is_relative_to(self.library.root):
                    raise ValueError("能力依赖清单超出能力库目录")
                closure = load_dependency_closure_manifest(closure_path)
                closure_rows = list(closure.get("dependencies") or [])
                blueprint = Path(entry["asset_path"]).resolve()
                if not blueprint.is_relative_to(self.library.assets_dir):
                    raise ValueError("能力蓝图超出入库目录")
                self.template_preview.set_templates(list(read_materialized_template_pngs(blueprint, closure)))
            except (OSError, ValueError) as exc:
                closure_error = str(exc)

        self.title_label.setText(name)
        self.badge_label.setText(f"状态：{state}（{admission_cn}） · 来源：{origin_cn}")
        self.description_label.setText(description or "暂无说明，点击右上角「编辑名称与说明…」可补充备注。")
        self.trigger_value.setText(_summarize_triggers(manifest))
        self.scope_value.setText(_summarize_applicability(manifest))
        self.verification_value.setText(_summarize_verification(manifest))
        if closure_error:
            self.dependencies_value.setText(f"依赖读取失败 · {closure_error}")
        elif closure_rows:
            counts: dict[str, int] = {}
            for row in closure_rows:
                kind = _DEPENDENCY_KIND_LABELS.get(row.get("kind", ""), str(row.get("kind", "")))
                counts[kind] = counts.get(kind, 0) + 1
            self.dependencies_value.setText("、".join(f"{count} 个{kind}" for kind, count in counts.items()))
        else:
            self.dependencies_value.setText("无额外外部依赖")
        self.source_value.setText(
            f"{Path(self.source_path).name}（可打开修改后重发新版）" if self.source_path else "无独立源蓝图（仅入库固定资产）"
        )
        if self.strategy_memory:
            ep = self.strategy_memory.get("episode_count", 0)
            rev = self.strategy_memory.get("revision", 0)
            self.memory_value.setText(f"共记录 {ep} 次运行经验 · 修订 #{rev}")
        else:
            self.memory_value.setText("暂无可读统计")
        self.identity_value.setText(f"{identity[0]} · #{_short_revision(identity[1])}")

        lines = [
            f"{name} · {identity[0]} · {identity[1]} · {admission_raw} / {state} · {entry.get('origin_kind') or '历史入库'}",
            f"来源 {entry.get('source_reference', '未记录')}", "",
            "入库蓝图（不可原地修改）", entry["asset_path"],
        ]
        if self.source_path:
            lines.extend(("", "修订源蓝图", self.source_path))
        if manifest_error:
            lines.extend(("", f"能力清单读取失败 · {manifest_error}"))
        else:
            for label, field in (
                ("语义标签", "semantic_tags"), ("触发意图", "intent_signature"),
                ("适用条件", "applicability"), ("输入接口", "typed_inputs"),
                ("输出接口", "typed_outputs"), ("验证证据", "verification"),
            ):
                if field in manifest:
                    lines.extend(("", label, json.dumps(manifest[field], ensure_ascii=False, indent=2)))
            if "provenance" in manifest:
                lines.extend(("", "来源与运行记录", json.dumps(
                    _summarize_provenance(manifest["provenance"]), ensure_ascii=False, indent=2,
                )))
        if relative:
            if closure_error:
                lines.extend(("", f"依赖闭包读取失败 · {closure_error}"))
            else:
                lines.extend(("", "依赖闭包", relative))
                lines.extend(f"{row['kind']} · {row['relative_locator']} · {row['sha256']}" for row in closure_rows)
        if entry["evidence_ids"]:
            lines.extend(("", "关联证据", *entry["evidence_ids"]))
        lines.extend(("", "StrategyMemory 只读统计",
                      json.dumps(self.strategy_memory, ensure_ascii=False, indent=2)
                      if self.strategy_memory else "暂无可读统计"))
        self.details.setPlainText("\n".join(lines))

    def _check_asset(self):
        from automation_studio.learned_capability_composition import inspect_reuse_asset

        self.repair_button.hide()
        try:
            project, projection, missing = inspect_reuse_asset(
                self.registry, self.indexed[self._membership_key(self._entry())])
        except (ValueError, OSError) as exc:
            self.readiness.setText(f"资产检查未通过 · {exc}")
            return
        lines = ["语义可索引" if projection.planning_eligible else "不可规划 · " + "、".join(projection.ineligibility_reasons)]
        for kind, predicates in (("前置", projection.required_state_predicates), ("效果", projection.provided_effects)):
            lines.extend(f"{kind} · {p.scene_path} {p.operator} {p.expected}" for p in predicates)
        lines.extend(f"{c.key} · {c.expected}" for c in projection.context_constraints)
        lines.append("静态编译通过，实跑准入与效果另验。" if project.entry_node else "子蓝图接口资产，需在组合时编译。")
        if missing:
            lines.append("单键动作缺少 OutputTransport，无法按原子输入实跑。")
            self.repair_button.setVisible(self._membership_key(self._entry()) in self.approved
                                          and len(project.nodes) == 1 and not project.resources and not project.edges
                                          and not project.subblueprint_instances)
        self.readiness.setText("\n".join(lines))
        self.window_button.setVisible(self._membership_key(self._entry()) in self.approved
            and project.settings.get("execution_scope") in {"DISPLAY", "DESKTOP"}
            and "step_001_verify_effect" in project.node_map() and "step_002_goal" not in project.node_map())

    def _window_click(self):
        from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
        from automation_studio.learned_capability_composition import propose_window_click

        row = self.approved[self._membership_key(self._entry())]
        dialog = QDialog(self)
        dialog.setWindowTitle("窗口识别点击 · 新建待审技能")
        form = QFormLayout(dialog)
        title, effect, prior, roi, panel = (QLineEdit() for _ in range(5))
        form.addRow("绑定窗口完整标题", title)
        form.addRow("与观察源一致的效果路径（如 ui.ready）", effect)
        form.addRow("前置为真的路径（可选）", prior)
        form.addRow("按钮搜索区域 x,y,宽,高（客户区，可选）", panel)
        form.addRow("效果区域 x,y,宽,高（客户区，OCR 必填）", roi)
        form.addRow(QLabel("不继承桌面授权或验效。请核对客户区范围，保存后重新实跑并审核。"))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if not dialog.exec():
            return
        target, _ = QFileDialog.getSaveFileName(self, "待审窗口技能", "window.blueprint_v2.json", "*.blueprint_v2.json")
        if not target:
            return
        try:
            propose_window_click(self.registry, row, target, BlueprintPatchProposalStore(self.controller.state_dir),
                title=title.text(), effect_path=effect.text().strip(), prerequisite=prior.text().strip(),
                button_region=[int(v) for v in panel.text().split(",")] if panel.text().strip() else None,
                region=[int(v) for v in roi.text().split(",")] if roi.text().strip() else None)
        except (ValueError, OSError) as exc:
            self.status.setText(str(exc))
            return
        self.status.setText("已送至待审蓝图与补丁。保存并实跑验效、人工发布后，在自主练习控制中心选择目标。")

    def _propose_output(self):
        from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
        from automation_studio.gameplay_io_profiles import GameplayIOProfileService
        from automation_studio.learned_capability_composition import propose_output_revision
        from automation_studio.nodes import default_registry

        row = self.approved[self._membership_key(self._entry())]
        catalog = GameplayIOProfileService(project_root=self.controller.project_root, node_registry=default_registry()).catalog()
        options = [b["backend_id"] for b in catalog["output_backends"] if b["body_key_test_compatible"]
                   and b["readiness"]["resource_ready"]]
        if not options:
            self.status.setText("没有可用的单键输出后端")
            return
        backend, ok = QInputDialog.getItem(self, "修订副本", "选择输出后端（仅提出草稿，不执行）", options, 0, False)
        if not ok:
            return
        target, _ = QFileDialog.getSaveFileName(self, "新建待审副本", "revision.blueprint_v2.json", "*.blueprint_v2.json")
        if not target:
            return
        try:
            propose_output_revision(self.registry, row, target, backend, BlueprintPatchProposalStore(self.controller.state_dir))
        except (ValueError, OSError) as exc:
            self.status.setText(str(exc))
            return
        self.status.setText("已送至「待审蓝图与补丁」。保存后须重新实跑验效，人工审核发布新版。")

    def _edit_presentation(self):
        entry = self._entry()
        current_name = self.current_manifest.get("display_name") or entry["capability_id"]
        current_description = self.current_manifest.get("description") or ""
        dialog = _EditPresentationDialog(
            display_name=current_name, description=current_description, parent=self,
        )
        accepted = dialog.exec() == QDialog.Accepted
        new_name, new_description = dialog.values()
        dialog.deleteLater()
        if not accepted:
            return
        self._apply_presentation(new_name, new_description)

    def _apply_presentation(self, display_name: str, description: str):
        entry = self._entry()
        capability_id, revision = self._membership_key(entry)
        try:
            result = self.library.update_presentation(
                capability_id=capability_id, learned_capability_revision=revision,
                expected_content_hash=entry["learned_capability_content_hash"],
                expected_library_revision=self.snapshot["library_revision"],
                display_name=display_name, description=description, human_confirmed=True,
            )
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法更新名称与说明", str(exc))
            self.refresh()
            return
        self.refresh()
        status = self.status.text()
        message = "已更新名称与说明" if result["changed"] else "名称与说明未变化"
        self.status.setText(f"{message} · {status}" if status else message)

    def _locate(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self._entry()["asset_path"]).parent)))

    def _preview_blueprint(self):
        path = Path(self._entry()["asset_path"])
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法查看入库蓝图", str(exc))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"入库蓝图（只读） · {path.name}")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QPlainTextEdit(text, readOnly=True))
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(760, 540)
        dialog.exec()
        dialog.deleteLater()

    def _trial(self, *, real_input=False):
        from automation_studio.ui_qt.widgets.capability_run_confirmation import confirm_live_capability

        indexed = self.indexed[self._membership_key(self._entry())]
        entry = LearnedCapabilityRegistryEntry.from_dict(indexed)
        if real_input and not confirm_live_capability(self, entry):
            return
        mode = "真实输入" if real_input else "干跑"
        try:
            path = self.registry.resolve_blueprint_path(entry)
            result = self.controller.submit_saved_blueprint(project_path=path, approved_real_input=real_input)
        except (OSError, RuntimeError, ValueError) as exc:
            self.status.setText(f"{mode}未提交 · {exc}")
            return
        if result.get("accepted"):
            self.status.setText(f"已提交{mode} · {result.get('run_id', '')}")
        else:
            self.status.setText(f"{mode}未提交 · {result.get('reason', '')}")

    def _project_pin(self, entry):
        identity = self._membership_key(entry) if entry is not None else None
        service = self.companion_service
        self.pin_button.setEnabled(service is not None and identity in self.approved)
        pinned = service is not None and any(
            (pin["capability_id"], pin["revision"]) == identity for pin in service.settings.pinned_capabilities
        )
        self.pin_button.setText("取消置顶" if pinned else "置顶到首页")

    def _toggle_pin(self):
        entry = self._entry()
        identity = self._membership_key(entry)
        pin = dict(zip(("capability_id", "revision"), identity))
        pins = self.companion_service.settings.pinned_capabilities
        try:
            approved = approved_capability_rows(self.registry.synchronize(persist=False))
            if identity not in approved:
                self.refresh()
                self.status.setText("此版本已不可置顶")
                return
            if pin not in pins and len(pins) >= 12:
                self.status.setText("常用能力最多置顶 12 项")
                return
            self.companion_service.set_pinned_capabilities(
                [item for item in pins if item != pin] if pin in pins else [*pins, pin],
            )
        except (OSError, ValueError) as exc:
            self.status.setText(f"无法更新置顶 · {exc}")
            return
        self._project_pin(entry)
        self.shortcuts_changed.emit()

    def _compose(self):
        from automation_studio.ui_qt.dialogs.compose_capabilities_dialog import ComposeCapabilitiesDialog

        try:
            approved = approved_capability_rows(self.registry.synchronize(persist=False))
            candidates = [
                (identity, row["display_name"]) for identity, row in approved.items()
                if has_sequence_interface(load_learned_capability_manifest(
                    self.registry.root / row["manifest_relative_path"],
                ))
            ]
        except (OSError, ValueError) as exc:
            self.status.setText(f"无法读取组合候选 · {exc}")
            return
        if not candidates:
            self.status.setText("当前没有具备 invoke / completed 接口的已批准能力")
            return
        project = self.controller.koyori_project_manifest_path
        directory = (Path(project).parent if project else Path(__file__).resolve().parents[3]) / "examples"
        dialog = ComposeCapabilitiesDialog(candidates, self.registry, self.controller.launch_blueprint_studio,
                                           directory, self)
        dialog.exec()
        dialog.deleteLater()

    def _review_run(self):
        from automation_studio.ui_qt.widgets.authored_skill_review_panel import show_authored_skill_run_review

        try:
            rows = self.controller.completed_run_summaries()
        except (OSError, RuntimeError, ValueError) as exc:
            self.status.setText(f"未能读取 Resident 本轮 Run · {exc}")
            rows = []
        manual = "手动输入 Canonical Run ID…"
        choices = {}
        for row in sorted(rows, key=lambda item: not (
            item["effect_state"] == "VERIFIED" and item["real_input"]
            and not item["dry_run"] and item["cleanup_complete"]
        )):
            mode = "实跑" if row["real_input"] and not row["dry_run"] else "干跑" if row["dry_run"] else "观察"
            label = f'{row["project_name"]} · {mode} · {row["effect_state"]} · {row["run_state"]} · {row["run_id"]}'
            choices[label] = row["run_id"]
        selected, accepted = QInputDialog.getItem(
            self, "审阅已验证 Run", "Resident 本轮最近终态 Run", [*choices, manual], editable=False,
        )
        if not accepted:
            return
        if selected == manual:
            run_id, accepted = QInputDialog.getText(self, "审阅已验证 Run", "Canonical Run ID")
        else:
            run_id = choices[selected]
        if not accepted or not run_id.strip():
            return
        show_authored_skill_run_review(self.controller, run_id.strip(), self)
        self.refresh()

    def _open_source(self):
        try:
            self.controller.launch_blueprint_studio(self.source_path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法打开源蓝图", str(exc))

    def _revision_context(self):
        entry = self._entry()
        paths = {Path(entry["asset_path"]).resolve()}
        if self.source_path:
            paths.add(Path(self.source_path).resolve())
        runs = (resolve_canonical_run_output_dir() / "canonical_runs").glob("*")
        recent = nlargest(50, (path for path in runs if path.is_dir()), key=lambda path: path.stat().st_mtime_ns)
        failures = []
        for path in recent:
            report = resolve_canonical_run_evidence_path(path)
            if not report.is_file():
                continue
            try:
                receipt = read_canonical_run_evidence(report, max_bytes=8_388_608, expand_shared=False).get("receipt", {})
            except (OSError, ValueError):
                continue
            source = receipt.get("source_blueprint_path")
            if receipt.get("run_state") != "failed" or not source or Path(source).resolve() not in paths:
                continue
            failure = receipt.get("failure_provenance") or {}
            failures.append({
                "run_id": receipt["run_id"], "blueprint_sha256": receipt.get("source_blueprint_sha256"),
                "failure_provenance": {key: bounded_failure_summary_text(failure[key])
                                       for key in ("node_id", "node_op", "kind", "source_port", "reason",
                                                   "node_error_code", "node_detail") if key in failure},
            })
            if len(failures) == 5:
                break
        return {"capability_id": entry["capability_id"], "revision": entry["learned_capability_revision"],
                "source_blueprint_path": self.source_path, "recent_failures": failures}

    def _show_failure(self):
        context = self._revision_context()
        self.detail_tabs.setCurrentIndex(1)
        self.details.appendPlainText("\n近期失败证据\n" +
                                     (json.dumps(context, ensure_ascii=False, indent=2)
                                      if context["recent_failures"] else "最近 50 次运行中未找到关联失败。"))

    def _copy_revision_context(self):
        QApplication.clipboard().setText(json.dumps(self._revision_context(), ensure_ascii=False, indent=2))
        self.status.setText("已复制修订上下文")

    def _revoke(self):
        entry = self._entry()
        capability_id, revision = self._membership_key(entry)
        library_revision = self.snapshot["library_revision"]
        answer = QMessageBox.question(
            self, "确认撤销批准",
            f"撤销「{self.title_label.text()}」（#{_short_revision(revision)}）的批准？入库资产与验证证据会保留。",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            self.library.revoke_membership(
                capability_id=capability_id, learned_capability_revision=revision,
                expected_content_hash=entry["learned_capability_content_hash"],
                expected_library_revision=library_revision, human_confirmed=True,
                reason="Koyori Home · 能力库管理",
            )
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法撤销批准", str(exc))
            self.refresh()
            return
        self.refresh()
        status = self.status.text()
        self.status.setText(f"已撤销批准 · {status}" if status else "已撤销批准")
        self.shortcuts_changed.emit()
