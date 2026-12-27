from __future__ import annotations

import ast
import importlib.util
from pathlib import Path
import sys
import types

import pytest

from automation_studio.external_goal_model_provider_adapter import ExternalGoalModelProviderAdapter
from automation_studio.external_integration_host import (
    BoundedExternalIntegrationHost,
    ExternalCapabilityPolicyRule,
    ExternalIntegrationWorkerSpec,
)
from automation_studio.resident_higher_model_resolution import (
    HIGHER_MODEL_RESOLUTION_REQUEST_SCHEMA,
    HIGHER_MODEL_SOURCE_EXTERNAL_INTEGRATION,
    HIGHER_MODEL_SOURCE_GOAL_MODEL_PROVIDER,
    ResidentHigherModelResolutionPolicy,
    strict_higher_model_response,
)


ROOT = Path(__file__).resolve().parents[1]

REGRESSION_META = {
    "tiers": ["full"],
    "area": "resident_external_integration_higher_model_contract",
    "serial": False,
    "parallel_safe": True,
    "writes": [],
    "source_chain": False,
    "materializes_shared_artifact": False,
}



def _spec() -> ExternalIntegrationWorkerSpec:
    return ExternalIntegrationWorkerSpec(
        provider_id="provider.fixture.phase18i.higher",
        adapter_id="adapter.fixture.process",
        worker_argv=(sys.executable, str(ROOT / "integration_workers" / "phase18i_fixture_higher_model_worker.py")),
        endpoint_identity="fixture.phase18i.higher",
        capability_policy=(
            ExternalCapabilityPolicyRule(
                capability_id="external.higher_model.resolve",
                external_name="higher.resolve",
                side_effect_class="OBSERVE",
                allow_invoke=True,
            ),
        ),
        working_directory=str(ROOT),
        termination_grace_ms=80,
    )


def _request(goal_text: str) -> dict:
    return {
        "schema": HIGHER_MODEL_RESOLUTION_REQUEST_SCHEMA,
        "request_id": "resident.higher_model_resolution.phase18i-test",
        "provider_id": "provider.fixture.phase18i.higher",
        "model_id": "fixture-higher-v0_1",
        "timeout_ms": 3000,
        "root_goal": {"goal_id": "goal.phase18i", "text": goal_text, "locale": "zh-CN"},
        "problem": {},
        "response_schema": {},
        "privacy": {},
        "authority": {},
    }


def _adapter() -> ExternalGoalModelProviderAdapter:
    host = BoundedExternalIntegrationHost([_spec()], project_root=ROOT)
    return ExternalGoalModelProviderAdapter(
        host,
        provider_id="provider.fixture.phase18i.higher",
        model_id="fixture-higher-v0_1",
        capability_id="external.higher_model.resolve",
        candidate_validator=strict_higher_model_response,
    )


def test_phase18i_policy_defaults_to_sealed_phase18g_provider_source() -> None:
    policy = ResidentHigherModelResolutionPolicy(
        enabled=True,
        provider_id="provider.legacy",
        model_id="legacy-model",
        timeout_ms=3000,
        max_attempts=1,
    )
    payload = policy.to_dict()
    assert payload["resolution_source"] == HIGHER_MODEL_SOURCE_GOAL_MODEL_PROVIDER
    assert payload["external_capability_id"] == ""
    assert payload["protocol_specific_source"] is False


def test_phase18i_external_source_requires_generic_capability_not_protocol_fields() -> None:
    with pytest.raises(ValueError, match="EXTERNAL_CAPABILITY_ID_REQUIRED"):
        ResidentHigherModelResolutionPolicy(
            enabled=True,
            provider_id="provider.external",
            model_id="external-model",
            resolution_source=HIGHER_MODEL_SOURCE_EXTERNAL_INTEGRATION,
        )
    policy = ResidentHigherModelResolutionPolicy(
        enabled=True,
        provider_id="provider.external",
        model_id="external-model",
        resolution_source=HIGHER_MODEL_SOURCE_EXTERNAL_INTEGRATION,
        external_capability_id="external.higher_model.resolve",
    )
    payload = policy.to_dict()
    assert payload["resolution_source"] == HIGHER_MODEL_SOURCE_EXTERNAL_INTEGRATION
    assert payload["external_capability_id"] == "external.higher_model.resolve"
    assert not any("mcp" in key.lower() for key in payload)


def test_phase18i_generic_external_adapter_projects_one_structured_candidate() -> None:
    adapter = _adapter()
    result, elapsed, timed_out, exception = adapter.invoke_bounded(_request("resolve normally"), 3000)
    assert exception is None
    assert timed_out is False
    assert elapsed >= 0
    assert result is not None and result.ok is True
    assert result.candidate_count == 1
    assert result.finish_reason == "schema_complete"
    assert result.schema_constrained is True
    assert result.tool_call_count == 0
    assert result.direct_execution is False
    assert result.side_effect_performed is False
    assert result.candidate["resolution_possible"] is True
    assert result.candidate["requires_human"] is False
    assert adapter.diagnostics()["protocol_specific"] is False


def test_phase18i_external_input_required_and_malformed_result_fail_closed() -> None:
    adapter = _adapter()
    input_result, _elapsed, timed_out, exception = adapter.invoke_bounded(_request("NEED_INPUT"), 3000)
    assert exception is None and timed_out is False
    assert input_result is not None and input_result.ok is False
    assert input_result.error_code == "EXTERNAL_GOAL_MODEL_INPUT_REQUIRED"

    malformed, _elapsed, timed_out, exception = adapter.invoke_bounded(_request("MALFORMED"), 3000)
    assert exception is None and timed_out is False
    assert malformed is not None and malformed.ok is False
    assert malformed.error_code.startswith("HIGHER_MODEL_RESPONSE_")


def test_phase18i_generic_resident_adapter_has_no_mcp_import() -> None:
    for relative in (
        "automation_studio/external_goal_model_provider_adapter.py",
        "automation_studio/resident_higher_model_resolution.py",
        "automation_studio/resident_request_inbox.py",
        "automation_studio/resident_product_process.py",
    ):
        source = (ROOT / relative).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imports: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module)
        assert not any(name == "mcp" or name.startswith("mcp.") for name in imports), relative



def test_phase18i_stdio_bridge_wraps_server_parameters_in_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pinned MCP 2.0.0 Client expects a Transport for stdio in practice.

    Keep the SDK-specific compatibility entirely inside the detachable bridge.
    This behavioral guard needs no optional MCP installation.
    """
    worker_path = ROOT / "integration_workers" / "mcp_bridge_worker.py"
    spec = importlib.util.spec_from_file_location("phase18i_mcp_bridge_worker_transport_test", worker_path)
    assert spec is not None and spec.loader is not None
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)

    calls: dict[str, object] = {}

    class FakeStdioServerParameters:
        def __init__(self, *, command: str, args: list[str], env: dict[str, str], cwd: str | None):
            self.command = command
            self.args = args
            self.env = env
            self.cwd = cwd

    transport = object()

    def fake_stdio_client(server: object) -> object:
        calls["server"] = server
        return transport

    fake_mcp = types.ModuleType("mcp")
    fake_mcp.StdioServerParameters = FakeStdioServerParameters
    fake_mcp.stdio_client = fake_stdio_client
    monkeypatch.setitem(sys.modules, "mcp", fake_mcp)

    resolved = worker._trusted_target(
        {
            "transport": "stdio",
            "command": sys.executable,
            "args": ["server.py"],
            "env": {"KOYORI_TEST": "1"},
            "cwd": str(ROOT),
        }
    )

    assert resolved is transport
    server = calls.get("server")
    assert isinstance(server, FakeStdioServerParameters)
    assert server.command == sys.executable
    assert server.args == ["server.py"]
    assert server.env == {"KOYORI_TEST": "1"}
    assert server.cwd == str(ROOT)

def test_phase18i_mcp_sdk_remains_optional_for_core_test_environment() -> None:
    # The dedicated Phase18I live gate requires the optional SDK.  Ordinary core
    # regression must remain legal without it, preserving Phase18H removal semantics.
    assert importlib.util.find_spec("automation_studio.resident_product_process") is not None
