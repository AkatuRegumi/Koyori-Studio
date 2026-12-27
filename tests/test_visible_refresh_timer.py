import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow, QWidget

from automation_studio.ui_qt.visible_refresh_timer import bind_visible_refresh


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("surface_type", [QMainWindow, QDialog])
def test_two_consumers_idle_activate_hide_restore_cleanup(app, surface_type):
    surface = surface_type()
    timer = QTimer(surface)
    timer.setInterval(5)
    calls = []
    timer.timeout.connect(lambda: calls.append(1))
    lifetime = bind_visible_refresh(surface, timer)
    QTest.qWait(25)
    assert calls == [] and not timer.isActive()
    surface.show()
    QTest.qWait(40)
    assert calls and timer.isActive()
    surface.hide()
    before = len(calls)
    QTest.qWait(30)
    assert len(calls) == before and not timer.isActive()
    surface.show()
    QTest.qWait(30)
    assert len(calls) > before
    surface.showMinimized()
    app.processEvents()
    assert not timer.isActive()
    surface.showNormal()
    app.processEvents()
    assert timer.isActive()
    lifetime.close()
    surface.hide()
    surface.show()
    assert not timer.isActive()
    surface.close()


def test_child_panel_follows_parent_visibility(app):
    window = QMainWindow()
    panel = QWidget()
    window.setCentralWidget(panel)
    timer = QTimer(panel)
    timer.setInterval(50)
    lifetime = bind_visible_refresh(panel, timer)
    window.show()
    app.processEvents()
    assert timer.isActive()
    window.hide()
    app.processEvents()
    assert not timer.isActive()
    window.show()
    app.processEvents()
    assert timer.isActive()
    lifetime.close()
    window.close()
