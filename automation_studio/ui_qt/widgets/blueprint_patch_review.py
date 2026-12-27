"""Nonmodal review controls for the active Blueprint document."""

import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from automation_studio.blueprint_live_patch import proposal_template_pngs
from automation_studio.ui_qt.widgets.template_preview_strip import TemplatePreviewStrip


class BlueprintChangeBar(QFrame):
    def __init__(self, parent, name, actions):
        super().__init__(parent)
        self.setObjectName(name)
        self.setFrameShape(QFrame.StyledPanel)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        self.label = QLabel(self)
        self.label.setTextFormat(Qt.PlainText)
        self.label.setWordWrap(True)
        layout.addWidget(self.label, 1)
        for text, callback in actions:
            button = QPushButton(text, self)
            button.clicked.connect(callback)
            layout.addWidget(button)
        self.hide()


def show_blueprint_patch_diff(parent, proposal, *, apply=None, reject=None):
    dialog = QDialog(parent)
    dialog.setAttribute(Qt.WA_DeleteOnClose)
    is_new = proposal.get("proposal_kind") == "new_blueprint"
    dialog.setWindowTitle("审阅新蓝图" if is_new else "外部蓝图提案差异")
    layout = QVBoxLayout(dialog)
    view = QPlainTextEdit(dialog)
    view.setReadOnly(True)
    diff = proposal["diff"]
    lines = [proposal["title"], f"来源 {proposal['source']}", proposal["reason"], *diff["summary_lines"]]
    if repair := proposal.get("repair_evidence"):
        review = repair["offline_review"]
        lines.extend(("", "识别修订证据", json.dumps(repair["evidence"], ensure_ascii=False, indent=2),
                      repair["pixel_review"]))
        if review["status"] == "not_run":
            lines.append("L2 离线复核未做")
        else:
            lines.append("L2 独立录制复核 · 干跑")
            lines.append(json.dumps(review["variants"], ensure_ascii=False, indent=2))
        lines.append("应用并保存源蓝图后，仍须实跑获得 VERIFIED 并人工批准，才能发布新版本。")
    if is_new:
        lines.append(f"保存位置 {proposal['blueprint_path']}")
        lines.extend(("运行设置", json.dumps(proposal["blueprint_payload"].get("settings", {}), ensure_ascii=False)))
        evidence = proposal["step_evidence"]
        lines.append(f"已验证步骤 {sum(row['verified'] for row in evidence)} / {len(evidence)}")
        lines.extend(
            f"⚠️ 第 {row['step']} 步检测到 {row['template_ambiguous_count']} 个相似候选，建议限定搜索区域。"
            for row in evidence if row.get("template_warning") == "TEMPLATE_MATCH_AMBIGUOUS"
        )
        lines.append("资格：候选导出。步骤回执记录已执行事实；发布能力需验证新蓝图的实际效果并人工批准。")
        templates = proposal.get("template_assets", {})
        composed = proposal.get("composition_assets", {})
        if templates or composed:
            lines.append(f"随蓝图保存 {len(templates)} 张模板" if templates else f"随蓝图保存 {len(composed)} 项依赖")
            lines.extend([*templates, *composed])
            templates = TemplatePreviewStrip(dialog)
            try:
                templates.set_templates(list(proposal_template_pngs(proposal)))
            except ValueError as exc:
                lines.append(f"模板预览失败 · {exc}")
            layout.addWidget(templates)
        for row in evidence:
            label = "已验证" if row["verified"] else "作者提议"
            facts = " · ".join(str(row[key]) for key in ("run_id", "frame_id") if row.get(key))
            revision = f" · {row['revision']}" if row.get("revision") else ""
            lines.append(f"第 {row['step']} 步 · {label} · {row['action']}{revision} · {facts}".removesuffix(" · "))
    lines.append("before 为修改前，after 为修改后")
    for section, label in (("nodes", "节点"), ("edges", "连线"), ("groups", "分组"), ("resources", "资源")):
        for key, change in (("added", "新增"), ("removed", "删除"), ("modified", "修改")):
            rows = diff[section][key]
            if rows:
                lines.extend(("", f"{change}{label}", json.dumps(rows, ensure_ascii=False, indent=2)))
    view.setPlainText("\n".join(lines))
    layout.addWidget(view)
    buttons = QDialogButtonBox(QDialogButtonBox.Close, parent=dialog)
    buttons.rejected.connect(dialog.close)
    for title, action in (("确认保存新蓝图" if is_new else "应用到当前画布", apply), ("拒绝", reject)):
        if action is not None:
            button = buttons.addButton(title, QDialogButtonBox.ActionRole)
            button.clicked.connect(lambda _=False, callback=action: dialog.close() if callback() else None)
    layout.addWidget(buttons)
    dialog.resize(760, 540)
    dialog.show()
    return dialog
