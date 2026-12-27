from __future__ import annotations

"""GT3 Guided Teaching failure inspection projection over Replay Review Workbench.

This surface reuses the sealed Layer 5B editor.  The extra dock is a read-only
projection of the GT3 manifest; ordinary bbox edits still go through
ReplayReviewSession / AnnotationProject CAS.  Saving Human Correction Evidence
writes a typed evidence sidecar only and never promotes model/capability truth.
"""

import argparse
from dataclasses import dataclass
from pathlib import Path
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from automation_studio import APP_NAME, APP_VERSION
from automation_studio.guided_teaching_failure_inspection import (
    INSPECTION_MANIFEST_FILENAME,
    PROJECT_DIRNAME,
    create_human_correction_evidence,
)
from automation_studio.training_dataset_project import BoundingBox
from .replay_review_workbench import ReplayReviewWorkbenchWindow
from .styles import apply_modern_theme


@dataclass(frozen=True, slots=True)
class _DiagnosticProposal:
    proposal_id: str
    bbox: BoundingBox
    confidence: float
    recommendation: str = "needs_review"
    decision: str = "pending"


class GuidedTeachingFailureInspectionWindow(ReplayReviewWorkbenchWindow):
    def __init__(self, bundle_root: str | Path) -> None:
        self.bundle_root = Path(bundle_root).expanduser().resolve(strict=False)
        self._manifest = self._load_manifest()
        self._diagnostic_proposals = self._proposal_projection()
        super().__init__(self.bundle_root / PROJECT_DIRNAME)
        self.setWindowTitle(f"{APP_NAME} — Guided Teaching Failure Inspection")
        self._install_guided_teaching_dock()
        self._refresh_all()

    def _load_manifest(self) -> dict:
        import json

        path = self.bundle_root / INSPECTION_MANIFEST_FILENAME
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("GT3 inspection manifest must be a JSON object")
        return payload

    def _proposal_projection(self) -> tuple[_DiagnosticProposal, ...]:
        diagnostic = self._manifest.get("diagnostic") if isinstance(self._manifest.get("diagnostic"), dict) else {}
        recognition = diagnostic.get("recognition") if isinstance(diagnostic.get("recognition"), dict) else {}
        confidence = float(recognition.get("confidence", 0.0) or 0.0)
        values = diagnostic.get("candidate_regions") if isinstance(diagnostic.get("candidate_regions"), list) else []
        result: list[_DiagnosticProposal] = []
        for index, raw in enumerate(values):
            if not isinstance(raw, dict):
                continue
            try:
                bbox = BoundingBox.from_dict(raw)
            except Exception:
                continue
            result.append(
                _DiagnosticProposal(
                    proposal_id=f"gt3-diagnostic-candidate.{index}",
                    bbox=bbox,
                    confidence=max(0.0, min(confidence, 1.0)),
                )
            )
        return tuple(result)

    def _install_guided_teaching_dock(self) -> None:
        diagnostic = self._manifest.get("diagnostic") if isinstance(self._manifest.get("diagnostic"), dict) else {}
        recognition = diagnostic.get("recognition") if isinstance(diagnostic.get("recognition"), dict) else {}
        grounding = diagnostic.get("grounding") if isinstance(diagnostic.get("grounding"), dict) else {}
        observer = diagnostic.get("observer") if isinstance(diagnostic.get("observer"), dict) else {}
        dock = QDockWidget("Guided Teaching Failure Context", self)
        dock.setObjectName("GuidedTeachingFailureContextDock")
        panel = QWidget(dock)
        layout = QVBoxLayout(panel)
        summary = QLabel(panel)
        summary.setWordWrap(True)
        summary.setText(
            "\n".join(
                [
                    f"探针结果: {self._manifest.get('probe_outcome', '')}",
                    f"原因: {self._manifest.get('probe_reason', '')}",
                    f"观察器: {recognition.get('observer_type', observer.get('observer_type', ''))}",
                    f"观察器原因: {recognition.get('observer_reason', observer.get('reason', ''))}",
                    f"置信度: {float(recognition.get('confidence', 0.0) or 0.0):.4f}",
                    f"落地确认: {bool(grounding.get('grounded', False))}",
                    f"落地门控: {grounding.get('reason', '')}",
                    f"探针引用: {self._manifest.get('probe_result_ref', '')}",
                    f"证据引用数: {len(self._manifest.get('evidence_refs', []) or [])}",
                    "虚线框仅表示诊断候选，不代表正式标注真值。",
                ]
            )
        )
        layout.addWidget(summary)
        save = QPushButton("保存人工纠偏证据", panel)
        save.setToolTip("仅保存结构化的人工纠偏证据，不会自动触发学习、训练或真实输入。")
        save.clicked.connect(self._save_human_correction_evidence)
        layout.addWidget(save)
        note = QLabel(
            "保存只会生成类型化的人工纠偏证据；后续仍需经真实复查与验证后才可成为学习候选。",
            panel,
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch(1)
        panel.setLayout(layout)
        dock.setWidget(panel)
        self.addDockWidget(Qt.RightDockWidgetArea, dock)

    def _refresh_all(self, *, annotation_base=None) -> None:
        super()._refresh_all(annotation_base=annotation_base)
        if not hasattr(self, "_diagnostic_proposals"):
            return
        if self.session.frame_count and self._displayed_image is not None:
            view = self.session.current_view()
            self.canvas.set_annotations(
                view.annotations,
                self._selected_annotation_id,
                proposals=self._diagnostic_proposals,
            )

    def _annotation_selected(self, current, previous) -> None:
        super()._annotation_selected(current, previous)
        if hasattr(self, "_diagnostic_proposals"):
            view = self.session.current_view()
            self.canvas.set_frame(
                view.image_path,
                view.annotations,
                self._selected_annotation_id,
                proposals=self._diagnostic_proposals,
            )

    def _save_human_correction_evidence(self) -> None:
        try:
            evidence = create_human_correction_evidence(
                self.bundle_root,
                expected_project_revision=self.session.project.revision,
            )
            QMessageBox.information(
                self,
                "Human Correction Evidence saved",
                f"{evidence['correction_evidence_ref']}\n\nGT4 re-observation verification is still required.",
            )
            self.statusBar().showMessage("Typed Human Correction Evidence saved; no learning promotion performed.", 10000)
        except Exception as exc:
            self._show_error("Human Correction Evidence failed", exc)


def run_guided_teaching_failure_inspection_workbench(bundle_root: str | Path) -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    apply_modern_theme(app)
    window = GuidedTeachingFailureInspectionWindow(bundle_root)
    window.show()
    return int(app.exec())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Automation Studio GT3 Guided Teaching Failure Inspection")
    parser.add_argument("--bundle", required=True, help="GT3 failure-inspection bundle root")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return run_guided_teaching_failure_inspection_workbench(args.bundle)


if __name__ == "__main__":
    raise SystemExit(main())
