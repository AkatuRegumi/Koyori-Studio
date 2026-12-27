"""Shared Computer Use assembly and standalone Qt entry point."""

from pathlib import Path
import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from automation_studio import APP_NAME, APP_VERSION
from automation_studio.brain_provider_host import BrainProviderHost
from automation_studio.canonical_application_run_service import (
    close_canonical_application_run_service,
    get_canonical_application_run_service,
)
from automation_studio.device_health_body import create_default_device_health_body_service
from automation_studio.provider_credentials import WindowsProviderCredentialStore
from automation_studio.resident_brain_lifecycle import DEFAULT_CONFIG_RELATIVE_PATH, ResidentBrainLifecycleConfig
from automation_studio.resident_product_process import default_resident_state_dir
from automation_studio.ui_qt.dialogs.computer_use_dialog import ComputerUseDialog
from automation_studio.ui_qt.styles import apply_modern_theme


def create_computer_use_dialog(parent=None, *, application=None) -> ComputerUseDialog:
    root = Path(__file__).resolve().parents[2]
    config = ResidentBrainLifecycleConfig.from_file(root / DEFAULT_CONFIG_RELATIVE_PATH)
    registry = (config.resolve_registry_path(root) if config.provider_registry_path
                else root / "config/resident_brain_provider_registry.json")
    health = create_default_device_health_body_service(project_root=root,
        state_dir=default_resident_state_dir() / "workbench")
    provider = BrainProviderHost.from_registry_file(registry, project_root=root,
        device_health_service=health, credential_store=WindowsProviderCredentialStore())
    if application is None:
        application = get_canonical_application_run_service()
    return ComputerUseDialog(parent, application=application, provider_host=provider, device_health_service=health)


def main(argv: list[str] | None = None) -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1] if argv is None else [sys.argv[0], *argv])
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    apply_modern_theme(app)
    try:
        try:
            dialog = create_computer_use_dialog()
        except (OSError, ValueError) as exc:
            QMessageBox.critical(None, "Computer Use", f"无法打开 Computer Use：{exc}")
            return 1
        dialog.show()
        return int(app.exec())
    finally:
        close_canonical_application_run_service()


if __name__ == "__main__":
    raise SystemExit(main())
