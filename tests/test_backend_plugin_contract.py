from __future__ import annotations

import json
from pathlib import Path

import pytest

from automation_studio.backend_plugin_contract import (
    BACKEND_PLUGIN_CONTRACT,
    BACKEND_PLUGIN_REGISTRATION_MODE,
    BackendPluginManifest,
    BackendPluginRegistry,
    BackendProviderDescriptor,
    BackendProviderStatus,
    StaticBackendPlugin,
    build_builtin_contract_bridge_plugin,
    run_backend_plugin_contract_self_test,
    validate_backend_plugin_contract,
    write_backend_plugin_contract,
)


def _plugin(plugin_id: str = "tests.plugin") -> StaticBackendPlugin:
    manifest = BackendPluginManifest(
        plugin_id=plugin_id,
        label="Tests Plugin",
        version="1.0",
        providers=(
            BackendProviderDescriptor(
                "capture",
                "tests.capture",
                "Capture",
                "capture_provider_split_headless_frame_contract_v0_1",
                ("frame.bytes",),
            ),
            BackendProviderDescriptor(
                "recognition",
                "tests.recognition",
                "Recognition",
                "recognition_result_v1",
                ("recognition.read_only",),
            ),
            BackendProviderDescriptor(
                "output",
                "tests.output",
                "Output",
                "output_backend_spec_v1",
                ("output.dry_run",),
            ),
        ),
    )
    return StaticBackendPlugin(manifest)


def test_self_test_contract_and_reports(tmp_path: Path) -> None:
    report = run_backend_plugin_contract_self_test()
    assert report.ok is True
    assert report.contract == BACKEND_PLUGIN_CONTRACT
    assert len(report.scenarios) == 16
    assert validate_backend_plugin_contract(report) == []
    names = {item.name for item in report.scenarios}
    assert "blueprint_runtime_extension_request_rejected" in names
    assert "builtin_contract_bridge_is_metadata_only" in names
    json_path, text_path = write_backend_plugin_contract(report, tmp_path)
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert "execution_dispatch_added=False" in text_path.read_text(encoding="utf-8")


def test_registry_is_explicit_and_does_not_serialize_plugin_objects() -> None:
    registry = BackendPluginRegistry([_plugin()])
    assert registry.auto_discovery_enabled is False
    assert registry.entry_point_loading_enabled is False
    assert registry.dependency_installation_enabled is False
    assert registry.blueprint_extension_enabled is False
    assert registry.runtime_plan_extension_enabled is False
    assert registry.provider_ids() == [
        "capture:tests.capture",
        "output:tests.output",
        "recognition:tests.recognition",
    ]
    manifest = registry.manifest(include_probe=True)
    assert manifest["registration_mode"] == BACKEND_PLUGIN_REGISTRATION_MODE
    assert manifest["boundaries"]["host_explicit_registration_only"] is True
    assert manifest["boundaries"]["execution_dispatch_added"] is False
    encoded = json.dumps(manifest, ensure_ascii=False)
    assert "StaticBackendPlugin" not in encoded
    assert "_plugins" not in encoded


def test_duplicate_plugin_and_provider_are_rejected() -> None:
    registry = BackendPluginRegistry([_plugin()])
    with pytest.raises(ValueError, match="duplicate backend plugin_id"):
        registry.register(_plugin())

    duplicate_provider = BackendPluginManifest(
        plugin_id="tests.other",
        label="Other",
        version="1",
        providers=(
            BackendProviderDescriptor(
                "capture",
                "tests.capture",
                "Duplicate",
                "capture_provider_split_headless_frame_contract_v0_1",
            ),
        ),
    )
    with pytest.raises(ValueError, match="duplicate backend provider"):
        registry.register(StaticBackendPlugin(duplicate_provider))


def test_forbidden_schema_extension_requests_fail_closed() -> None:
    for metadata in (
        {"runtime_ops": ["plugin.custom"]},
        {"nested": {"node_specs": ["plugin.node"]}},
        {"blueprint_v2_extensions": {"field": "x"}},
        {"entry_points": ["package.module:plugin"]},
        {"execution_dispatch_added": True},
    ):
        manifest = BackendPluginManifest(
            plugin_id="tests.forbidden",
            label="Forbidden",
            version="1",
            providers=(
                BackendProviderDescriptor("recognition", "tests.forbidden", "Forbidden", "recognition_result_v1"),
            ),
            metadata=metadata,
        )
        with pytest.raises(ValueError, match="forbidden host extensions"):
            BackendPluginRegistry([StaticBackendPlugin(manifest)])


def test_probe_exception_and_missing_provider_are_isolated() -> None:
    manifest = BackendPluginManifest(
        plugin_id="tests.failure",
        label="Failure",
        version="1",
        providers=(
            BackendProviderDescriptor("recognition", "tests.failure", "Failure", "recognition_result_v1"),
        ),
    )
    registry = BackendPluginRegistry([StaticBackendPlugin(manifest, probe_exception=RuntimeError("boom"))])
    status = registry.probe("recognition", "tests.failure")
    assert status.available is False
    assert status.error_code == "plugin_probe_failed"
    assert "RuntimeError: boom" in status.detail

    missing = registry.probe("output", "missing")
    assert missing.available is False
    assert missing.error_code == "provider_not_registered"


def test_probe_identity_mismatch_isolated() -> None:
    class _MismatchPlugin:
        def plugin_manifest(self) -> BackendPluginManifest:
            return BackendPluginManifest(
                plugin_id="tests.mismatch",
                label="Mismatch",
                version="1",
                providers=(
                    BackendProviderDescriptor("output", "tests.mismatch", "Mismatch", "output_backend_spec_v1"),
                ),
            )

        def probe_provider(self, category: str, provider_id: str) -> BackendProviderStatus:
            return BackendProviderStatus("wrong", category, provider_id, True)

    registry = BackendPluginRegistry([_MismatchPlugin()])
    status = registry.probe("output", "tests.mismatch")
    assert status.available is False
    assert status.error_code == "plugin_probe_failed"
    assert "identity does not match" in status.detail


def test_builtin_bridge_maps_existing_contracts_without_dispatch() -> None:
    registry = BackendPluginRegistry([build_builtin_contract_bridge_plugin()])
    assert set(registry.provider_ids()) == {
        "capture:host.capture",
        "recognition:host.ocr",
        "recognition:host.yolo",
        "output:host.output",
    }
    manifest = registry.manifest(include_probe=True)
    assert manifest["provider_count"] == 4
    assert manifest["boundaries"]["execution_dispatch_added"] is False
    assert manifest["boundaries"]["runtime_plan_extension_enabled"] is False
    owners = {item["provider_id"]: item["metadata"]["execution_owner"] for item in manifest["providers"]}
    assert owners["host.ocr"] == "OCRBackendRegistry"
    assert owners["host.yolo"] == "YOLOBackendRegistry"
    assert owners["host.output"] == "InputService"


def test_unregister_cleans_provider_index() -> None:
    registry = BackendPluginRegistry([_plugin()])
    assert registry.unregister("tests.plugin") is True
    assert registry.unregister("tests.plugin") is False
    assert registry.provider_ids() == []
    assert registry.manifest()["provider_count"] == 0
