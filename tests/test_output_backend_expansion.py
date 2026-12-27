from __future__ import annotations

import json
from pathlib import Path

import pytest

from automation_studio.output_backend_expansion import (
    OUTPUT_BACKEND_AUDIT_SCHEMA,
    OUTPUT_BACKEND_CATALOG_SCHEMA,
    OUTPUT_BACKEND_DEFAULT,
    OUTPUT_BACKEND_EXPANSION_CONTRACT,
    OUTPUT_BACKEND_PREFLIGHT_SCHEMA,
    OutputBackendCatalog,
    OutputBackendProviderDescriptor,
    build_builtin_output_provider_plugin,
    run_output_backend_expansion_self_test,
    validate_output_backend_expansion,
    write_output_backend_expansion,
)
from automation_studio.backend_plugin_contract import BackendPluginRegistry
from automation_studio.runtime_plan.controlled_real_input import CONTROLLED_REAL_INPUT_CONTRACT


def _authorization(*, backend: str = "bound_foreground_pyautogui", action: str = "mouse_click", granted: bool = True) -> dict[str, object]:
    return {
        "contract": CONTROLLED_REAL_INPUT_CONTRACT,
        "eligible": granted,
        "authorization_granted": granted,
        "requested_backend": backend,
        "requested_action": action,
        "rejection_reason": "" if granted else "rejected",
    }


def test_self_test_contract_and_reports(tmp_path: Path) -> None:
    report = run_output_backend_expansion_self_test()
    assert report.ok is True
    assert report.contract == OUTPUT_BACKEND_EXPANSION_CONTRACT
    assert report.schema_version == OUTPUT_BACKEND_AUDIT_SCHEMA
    assert len(report.scenarios) == 17
    assert validate_output_backend_expansion(report) == []
    names = {item.name for item in report.scenarios}
    assert "dry_run_is_stable_default" in names
    assert "existing_authorization_accepted_preflight_only" in names
    assert "plugin_output_catalog_adds_no_dispatch" in names
    json_path, text_path = write_output_backend_expansion(report, tmp_path)
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert payload["catalog"]["schema_version"] == OUTPUT_BACKEND_CATALOG_SCHEMA
    text = text_path.read_text(encoding="utf-8")
    assert "execution_dispatch_added=False" in text
    assert "dry_run_default_preserved=True" in text


def test_catalog_normalizes_current_input_service_backends() -> None:
    catalog = OutputBackendCatalog.from_input_service()
    assert catalog.default_backend_id == OUTPUT_BACKEND_DEFAULT
    assert catalog.provider_ids() == [
        "activate_foreground_pyautogui",
        "bound_foreground_pyautogui",
        "bound_foreground_pynput",
        "bound_foreground_sendinput_scancode",
        "bound_foreground_sendinput_scancode_pyautogui",
        "current_foreground_pyautogui",
        "current_foreground_pynput",
        "current_foreground_sendinput_scancode",
        "dry_run",
        "external_native_capability",
        "foreground_pyautogui",
        "targeted_win32_message",
        "windows_ui_automation",
    ]
    manifest = catalog.manifest()
    assert manifest["schema_version"] == OUTPUT_BACKEND_CATALOG_SCHEMA
    assert manifest["provider_count"] == 13
    mixed = next(
        item
        for item in manifest["providers"]
        if item["backend_id"] == "bound_foreground_sendinput_scancode_pyautogui"
    )
    assert {"mouse", "keyboard", "drag", "scroll", "window_handle"}.issubset(
        set(mixed["capabilities"])
    )
    assert mixed["actuation_target_scope"] == "exact_window"
    external = next(item for item in manifest["providers"] if item["backend_id"] == "external_native_capability")
    assert external["capabilities"] == ["external_capability"]
    assert external["actuation_authority_class"] == "external_native"
    assert external["actuation_ownership_domain"] == "external_capability"
    assert manifest["boundaries"]["preflight_only"] is True
    assert manifest["boundaries"]["dispatch_added"] is False
    assert manifest["boundaries"]["blueprint_v2_changed"] is False
    assert manifest["boundaries"]["runtime_plan_changed"] is False
    assert manifest["boundaries"]["runner_semantics_changed"] is False


def test_catalog_requires_unique_backends_and_safe_dry_run() -> None:
    dry = OutputBackendProviderDescriptor(
        backend_id="dry_run",
        description="dry",
        capabilities=("mouse",),
        dry_run=True,
        background=False,
        cursor_seized=False,
        requires_admin=False,
        requires_foreground=False,
        risk_level="safe",
    )
    with pytest.raises(ValueError, match="duplicate output backend_id"):
        OutputBackendCatalog([dry, dry])
    unsafe = OutputBackendProviderDescriptor(
        backend_id="dry_run",
        description="unsafe",
        capabilities=("mouse",),
        dry_run=False,
        background=False,
        cursor_seized=True,
        requires_admin=False,
        requires_foreground=True,
        risk_level="real",
    )
    with pytest.raises(ValueError, match="dry_run output backend must remain safe"):
        OutputBackendCatalog([unsafe])


def test_dry_run_preflight_is_ready_but_never_dispatches() -> None:
    decision = OutputBackendCatalog.from_input_service().preflight(action="mouse_click")
    assert decision.schema_version == OUTPUT_BACKEND_PREFLIGHT_SCHEMA
    assert decision.ok is True
    assert decision.eligible is True
    assert decision.phase == "ready"
    assert decision.preflight_only is True
    assert decision.execution_enabled is False
    assert decision.dispatcher_called is False
    assert decision.real_input_dispatched is False
    assert decision.dry_run_default_preserved is True


def test_real_backend_requires_existing_matching_authorization() -> None:
    catalog = OutputBackendCatalog.from_input_service()
    disabled = catalog.preflight(
        backend_id="bound_foreground_pyautogui",
        action="mouse_click",
    )
    assert disabled.error_code == "output_real_input_not_enabled"

    missing = catalog.preflight(
        backend_id="bound_foreground_pyautogui",
        action="mouse_click",
        real_input_enabled=True,
    )
    assert missing.error_code == "output_authorization_missing"

    mismatch = catalog.preflight(
        backend_id="bound_foreground_pyautogui",
        action="mouse_click",
        real_input_enabled=True,
        authorization=_authorization(backend="foreground_pyautogui"),
    )
    assert mismatch.error_code == "output_authorization_backend_mismatch"

    ready = catalog.preflight(
        backend_id="bound_foreground_pyautogui",
        action="mouse_click",
        real_input_enabled=True,
        authorization=_authorization(),
    )
    assert ready.ok is True
    assert ready.eligible is True
    assert ready.preflight_only is True
    assert ready.execution_enabled is False
    assert ready.real_input_dispatched is False


def test_capability_and_catalog_failures_are_deterministic() -> None:
    catalog = OutputBackendCatalog.from_input_service()
    missing = catalog.preflight(backend_id="missing", action="mouse_click")
    assert (missing.phase, missing.error_code) == ("catalog", "output_backend_not_registered")
    unknown_action = catalog.preflight(action="unknown_action")
    assert (unknown_action.phase, unknown_action.error_code) == ("capability", "output_action_unknown")


def test_builtin_output_plugin_is_metadata_only() -> None:
    catalog = OutputBackendCatalog.from_input_service()
    registry = BackendPluginRegistry([build_builtin_output_provider_plugin(catalog)])
    manifest = registry.manifest(include_probe=True)
    assert manifest["provider_count"] == 13
    assert set(registry.provider_ids()) == {
        "output:host.output.activate_foreground_pyautogui",
        "output:host.output.bound_foreground_pyautogui",
        "output:host.output.bound_foreground_pynput",
        "output:host.output.bound_foreground_sendinput_scancode",
        "output:host.output.bound_foreground_sendinput_scancode_pyautogui",
        "output:host.output.current_foreground_pynput",
        "output:host.output.current_foreground_pyautogui",
        "output:host.output.current_foreground_sendinput_scancode",
        "output:host.output.dry_run",
        "output:host.output.external_native_capability",
        "output:host.output.foreground_pyautogui",
        "output:host.output.targeted_win32_message",
        "output:host.output.windows_ui_automation",
    }
    assert manifest["boundaries"]["execution_dispatch_added"] is False
    assert manifest["boundaries"]["runtime_plan_extension_enabled"] is False
    assert manifest["boundaries"]["runner_extension_enabled"] is False
