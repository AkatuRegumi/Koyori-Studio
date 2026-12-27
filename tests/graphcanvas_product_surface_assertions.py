from __future__ import annotations


def assert_graphcanvas_only_product_surface(window, app=None) -> None:
    """Assert the V4.301 Hotfix9 normal product surface without old spatial UI."""
    if app is not None:
        app.processEvents()
    document = window.active_document
    canvas = document.canvas
    assert canvas is not None
    assert window.canvas is canvas
    assert window.document_workspace.currentWidget() is canvas
    # QWidget.isVisible() is false when the top-level test window has not been
    # shown yet, even though the active tab is correctly selected and the canvas
    # itself has not been hidden.  The product-surface contract is therefore:
    # selected + not explicitly hidden; once the window is visible, require
    # effective visibility as the stronger runtime assertion.
    assert not canvas.isHidden()
    if window.isVisible():
        assert canvas.isVisible()
    assert window.final_workbench_shell.graphcanvas_only is True
    assert window.final_workbench_shell.base_widget is window.document_workspace
    assert window.project_navigation_overlay.isVisible() is False
    assert window.project_navigation_overlay.unified_scene_canvas is canvas
    assert window.unified_inspector_host is window.final_workbench_shell.inspector_host
