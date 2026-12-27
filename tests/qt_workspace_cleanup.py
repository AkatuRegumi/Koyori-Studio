from __future__ import annotations

from typing import Any


def clean_close_window(window: Any, app: Any) -> None:
    """Close a Qt test window without bypassing WorkspaceDocument semantics.

    A dirty formal workspace is cleaned through its public save() contract.
    A dirty pathless workspace is legal only when it is the product's ephemeral
    projection, which the real close path intentionally discards without a
    modal prompt.  Any pathless non-ephemeral workspace is a fixture error and
    must fail closed rather than silently losing edits.
    """

    workspace_document = window._current_workspace_document()
    if workspace_document is not None and workspace_document.dirty:
        if workspace_document.workspace_path is not None:
            workspace_document.save()
        else:
            assert window._workspace_projection_ephemeral, (
                "dirty pathless workspace must be the ephemeral projection"
            )

    for document in window.document_manager.documents:
        document.dirty = False
    window.dirty = False
    window.close()
    app.processEvents()


def clean_close_canvas(canvas: Any, app: Any) -> None:
    """Finish a direct Qt canvas fixture before interpreter teardown."""

    from PySide6.QtCore import QCoreApplication, QEvent

    canvas.close()
    app.processEvents()
    canvas.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def drive_canvas_to_semantic_band(
    canvas: Any,
    app: Any,
    target_band: Any,
    *,
    zoom: float,
    max_camera_revisions: int = 8,
) -> None:
    """Advance one Unified Scene through adjacent semantic bands.

    The production contract intentionally permits at most one adjacent semantic
    transition per camera revision.  Qt tests that need a deep target must model
    successive real camera revisions instead of relying on one synthetic zoom
    assignment to collapse several layers at once.
    """

    for step in range(max(1, int(max_camera_revisions))):
        if canvas.unified_semantic_band is target_band:
            return
        current = canvas._viewport_store.snapshot()
        snapshot = canvas._viewport_store.update(
            center_x=current.center_x + 0.125 + step * 0.001,
            zoom=float(zoom),
        )
        canvas._apply_viewport_snapshot(snapshot)
        canvas._sync_item_visual_state()
        app.processEvents()
    assert canvas.unified_semantic_band is target_band
