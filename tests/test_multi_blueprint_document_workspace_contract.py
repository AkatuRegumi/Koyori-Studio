from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MAIN_WINDOW = ROOT / "automation_studio" / "ui_qt" / "main_window.py"
WORKSPACE = ROOT / "automation_studio" / "ui_qt" / "widgets" / "document_workspace.py"
MODELS = ROOT / "automation_studio" / "ui_qt" / "documents" / "models.py"
MANAGER = ROOT / "automation_studio" / "ui_qt" / "documents" / "manager.py"
CANVAS = ROOT / "automation_studio" / "ui_qt" / "canvas" / "graph_canvas.py"
CANVAS_PROFILE = ROOT / "automation_studio" / "ui_qt" / "canvas" / "graph_canvas_input_profile.py"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_multi_blueprint_document_workspace_surface_is_present() -> None:
    main = _read(MAIN_WINDOW)
    workspace = _read(WORKSPACE)
    models = _read(MODELS)
    manager = _read(MANAGER)

    for marker in (
        "DocumentManager()",
        "DocumentWorkspace(self)",
        "def save_all_projects",
        "def close_current_document",
        "def close_other_documents",
        "def close_all_documents",
        '"workspace/open_documents"',
        '"workspace/document_view_states"',
        "def _restore_document_workspace_session",
    ):
        assert marker in main

    assert 'setObjectName("MultiBlueprintDocumentWorkspace")' in workspace
    assert "setTabsClosable(True)" in workspace
    assert "setMovable(True)" in workspace
    assert "class BlueprintDocument" in models
    assert "class RunDocumentBinding" in models
    assert "class DocumentManager" in manager


def test_singleton_editor_state_has_been_replaced_by_active_document_facade() -> None:
    main = _read(MAIN_WINDOW)

    for marker in (
        "def active_document(self) -> BlueprintDocument",
        "return self.document_manager.active_document",
        "def project(self) -> BlueprintV2Project",
        "def project_path(self) -> Path | None",
        "def canvas(self) -> BlueprintCanvasView",
        "def undo_stack(self)",
        "def redo_stack(self)",
    ):
        assert marker in main

    assert "self.project: BlueprintV2Project = make_blank_project()" not in main
    assert "self.canvas = BlueprintCanvasView()" not in main


def test_each_document_owns_canvas_history_selection_and_view_state() -> None:
    models = _read(MODELS)
    main = _read(MAIN_WINDOW)
    canvas_text = _read(CANVAS) + _read(CANVAS_PROFILE)

    for marker in (
        "selected_node_ids",
        "selected_edge_ids",
        "selected_group_id",
        "selected_resource_id",
        "undo_stack",
        "redo_stack",
        "view_state",
        "last_recognition_result",
        "canvas: Any = None",
    ):
        assert marker in models

    assert "canvas = BlueprintCanvasView()" in main
    assert "document.canvas = canvas" in main
    assert "def export_view_state" in canvas_text
    assert "def restore_view_state" in canvas_text


def test_runtime_events_and_reports_are_bound_to_owner_document() -> None:
    main = _read(MAIN_WINDOW)

    for marker in (
        "def _begin_runtime_document_binding",
        "RunDocumentBinding(",
        "document_id=document.document_id",
        "project_name=document.project.name",
        "canvas=document.canvas",
        "canvas = owner.canvas",
        "binding.project_name if binding else self.project.name",
        "binding.document_id if binding else self.active_document.document_id",
        "binding.active",
    ):
        assert marker in main

    # An explicit empty path means an unsaved owner document. It must not fall
    # back to whichever tab happens to be active when the run finishes.
    assert "project_path: str | None = None" in main
    assert 'project_path or "ui_memory_project.blueprint_v2.json"' in main


def test_synchronous_runtime_prevents_document_context_switching() -> None:
    main = _read(MAIN_WINDOW)
    section = main[main.index("def _activate_document_from_workspace") : main.index("def _on_document_order_changed")]

    assert "binding.active" in section
    assert "not self._runtime_worker_is_running()" in section
    assert "document_id != binding.document_id" in section
    assert "activate_document(binding.document_id)" in section


def test_hidden_canvas_signals_cannot_mutate_active_document_state() -> None:
    main = _read(MAIN_WINDOW)
    assert "def _active_canvas_route" in main
    assert "if self.active_document.canvas is not canvas" in main
    assert "canvas.selected_items_changed.connect(route(self._on_canvas_selection_changed))" in main
    assert "def _refresh_active_document_inspector" in main
