"""Start the public entry points in an empty user profile without optional input/YOLO packages."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from dataclasses import replace
from importlib.util import find_spec

import pytest


ROOT = Path(__file__).resolve().parents[1]
COLD_QT = """
from pathlib import Path
import sys
from unittest.mock import patch

for name in ('pyautogui', 'pynput', 'ultralytics'):
    sys.modules[name] = None

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication
from automation_studio.ui_qt.global_hotkeys import GlobalRuntimeHotkeyManager

app = QApplication([])
root = Path(sys.argv[2])
with patch.object(GlobalRuntimeHotkeyManager, 'register', GlobalRuntimeHotkeyManager.status_snapshot):
    if sys.argv[1] == 'home':
        from automation_studio.koyori_desktop_shell import main
        from automation_studio.koyori_companion_service import KoyoriCompanionService
        from automation_studio.ui_qt.panels.koyori_companion_panel import KoyoriCompanionHubPanel
        found = []
        def inspect():
            for window in app.topLevelWidgets():
                if window.isVisible() and hasattr(window, 'companion_host'):
                    host = window.companion_host
                    found.append(isinstance(host.service, KoyoriCompanionService)
                                 and isinstance(host.panel, KoyoriCompanionHubPanel))
            app.quit()
        QTimer.singleShot(0, inspect)
        rc = main(['--no-autostart-resident', '--project-root', str(root),
                   '--state-dir', str(root / 'state')])
        assert rc == 0 and found == [True], (rc, found)
    else:
        from automation_studio.ui_qt import main_window
        settings = QSettings(str(root / 'studio.ini'), QSettings.Format.IniFormat)
        with patch.object(main_window, 'QSettings', return_value=settings):
            studio = main_window.ModularShellWindow(companion_data_dir=root / 'companion')
            studio.show()
            app.processEvents()
            assert studio.isVisible()
            studio.close()
            app.processEvents()
print('COLD_START_OK')
"""


@pytest.mark.parametrize("surface", ["home", "studio"])
def test_empty_profile_qt_startup_without_optional_packages(surface, tmp_path):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1", PYTHONNOUSERSITE="1",
               APPDATA=str(tmp_path / "roaming"), LOCALAPPDATA=str(tmp_path / "local"),
               USERPROFILE=str(tmp_path), HOME=str(tmp_path),
               AUTOMATION_STUDIO_DATA_ROOT=str(tmp_path / "data"),
               AUTOMATION_STUDIO_RESIDENT_STATE_DIR=str(tmp_path / "state"),
               AUTOMATION_STUDIO_LEARNED_BEHAVIOR_LIBRARY_ROOT=str(tmp_path / "library"))
    run = subprocess.run([sys.executable, "-B", "-c", COLD_QT, surface, str(tmp_path)],
                         env=env, cwd=ROOT, timeout=60, text=True, encoding="utf-8", capture_output=True)
    assert run.returncode == 0 and "COLD_START_OK" in run.stdout, (run.stdout, run.stderr)
    assert "Traceback" not in run.stderr, run.stderr


@pytest.mark.skipif(find_spec("mcp") is None, reason="requires the optional MCP adapter")
def test_clean_stdio_read_only_tools(tmp_path):
    from automation_studio.external_integration import (
        EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE, ExternalInvocationRequest,
    )
    from automation_studio.external_integration_host import (
        BoundedExternalIntegrationHost, ExternalCapabilityPolicyRule, parse_standard_mcp_servers_json,
    )
    from automation_studio.koyori_mcp_gateway import koyori_mcp_server_client_config

    config = koyori_mcp_server_client_config(ROOT)
    server = config["mcpServers"]["koyori"]
    server["args"][-1] = str(tmp_path)
    server["args"].extend(["--allow-root", str(ROOT / "examples")])
    server["env"] = {
        "AUTOMATION_STUDIO_LEARNED_BEHAVIOR_LIBRARY_ROOT": str(tmp_path / "library"),
        "AUTOMATION_STUDIO_DATA_ROOT": str(tmp_path / "data"),
        "AUTOMATION_STUDIO_RESIDENT_STATE_DIR": str(tmp_path / "state"),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    spec, = parse_standard_mcp_servers_json(json.dumps(config))
    names = ("koyori_authoring_guide", "koyori_validate_blueprint")
    policy = tuple(ExternalCapabilityPolicyRule(name, name, "OBSERVE") for name in names)
    host = BoundedExternalIntegrationHost([replace(spec, capability_policy=policy)], project_root=ROOT)
    try:
        discovery = host.discover("koyori", request_id="cold.discover", timeout_ms=30000)
        assert discovery.ok, (discovery.error_code, discovery.detail)
        assert set(names) <= {t.external_name for t in discovery.capabilities}
        path = ROOT / "examples" / "perspective_3d_combat_evasion_demo.blueprint_v2.json"
        for name, args in zip(names, ({"topic": "layers"}, {"blueprint_path": str(path)})):
            result = host.invoke(ExternalInvocationRequest(
                f"cold.{name}", "cold.stdio", "koyori", name,
                EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE, args, 30000,
            ))
            assert result.status == "SUCCEEDED", (result.error_code, result.detail)
            assert result.structured_content["ok"], result.structured_content
        assert result.structured_content["runtime_plan_node_count"] > 0
    finally:
        host.close()
    assert host.active_worker_count() == 0
