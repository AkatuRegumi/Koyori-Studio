"""Home and tray shortcuts projected from the current approved Library index."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from automation_studio.learned_capability_composition import approved_capability_rows
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryEntry
from automation_studio.ui_qt.widgets.capability_run_confirmation import confirm_live_capability


class PinnedCapabilityShortcuts(QWidget):
    status_changed = Signal(str)

    def __init__(self, repository, settings, submit, parent=None):
        super().__init__(parent)
        self.setObjectName("KoyoriHomePinnedCapabilities")
        self.repository = repository
        self.settings = settings
        self.submit = submit
        self.entries = {}
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status_changed.connect(self.status.setText)
        self.choices = QComboBox()
        self.choices.setAccessibleName("常用能力")
        run = QPushButton("运行…")
        run.clicked.connect(lambda: self._run(self.choices.currentData()))
        row = QHBoxLayout()
        row.addWidget(QLabel("常用能力"))
        row.addWidget(self.choices, 1)
        row.addWidget(run)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(row)
        layout.addWidget(self.status)
        self.hide()

    def refresh(self):
        pins = self.settings().pinned_capabilities
        try:
            approved = approved_capability_rows(self.repository.synchronize(persist=False)) if pins else {}
        except (OSError, ValueError):
            approved = {}
        entries = {
            identity: approved[identity] for pin in pins
            if (identity := (pin["capability_id"], pin["revision"])) in approved
        }
        if entries != self.entries:
            selected = self.choices.currentData()
            self.choices.clear()
            for identity, row in entries.items():
                self.choices.addItem(f"{row['display_name']} · {row['revision'][-8:]}", identity)
            if selected in entries:
                self.choices.setCurrentIndex(list(entries).index(selected))
            self.entries = entries
        self.setVisible(bool(entries))

    def attach_tray_menu(self, menu):
        submenu = menu.addMenu("常用能力")
        submenu.setObjectName("KoyoriTrayPinnedCapabilities")

        def populate():
            self.refresh()
            submenu.clear()
            for identity, row in self.entries.items():
                action = submenu.addAction(f"{row['display_name']} · {row['revision'][-8:]}")
                action.triggered.connect(lambda _checked=False, key=identity: self._run(key))
            if not self.entries:
                submenu.addAction("暂无已批准的置顶能力").setEnabled(False)

        submenu.aboutToShow.connect(populate)
        return submenu

    def _run(self, identity):
        self.refresh()
        row = self.entries.get(identity)
        if row is None:
            self.status_changed.emit("该置顶能力已不可用")
            return
        entry = LearnedCapabilityRegistryEntry.from_dict(row)
        if not confirm_live_capability(self.window(), entry):
            return
        try:
            path = self.repository.resolve_blueprint_path(entry)
            result = self.submit(project_path=path, approved_real_input=True)
        except (OSError, RuntimeError, ValueError) as exc:
            self.status_changed.emit(f"未提交 · {exc}")
            return
        if result.get("accepted"):
            self.status_changed.emit(f"已提交 {entry.display_name} · {result.get('run_id', '')}")
        else:
            self.status_changed.emit(f"未提交 · {result.get('reason', '')}")
