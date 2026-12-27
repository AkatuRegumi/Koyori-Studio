from __future__ import annotations

import importlib.util
import ast
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

import pytest

from automation_studio.external_integration import (
    EXTERNAL_INTEGRATION_CONTRACT,
    EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE,
    EXTERNAL_RESULT_FAILED,
    EXTERNAL_RESULT_SUCCEEDED,
    ExternalAuthorityScope,
    ExternalInvocationRequest,
)
from automation_studio.external_integration_host import (
    BOUNDED_EXTERNAL_INTEGRATION_HOST_CONTRACT,
    BoundedExternalIntegrationHost,
    ExternalCapabilityPolicyRule,
    ExternalIntegrationWorkerSpec,
)
from automation_studio.integrations.mcp import (
    MCP_PROTOCOL_REVISION,
    MCP_PYTHON_SDK_VERSION,
    MCP_TASK_EXTENSION_SUPPORTED_BY_PINNED_SDK,
)
from automation_studio.integrations.mcp.adapter import project_tool_result, project_tools


ROOT = Path(__file__).resolve().parents[1]


def _worker(name: str) -> tuple[str, ...]:
    return (sys.executable, str(ROOT / "integration_workers" / name))


def _math_spec() -> ExternalIntegrationWorkerSpec:
    return ExternalIntegrationWorkerSpec(
        provider_id="provider.fixture.math",
        adapter_id="adapter.fixture.process",
        worker_argv=_worker("phase18h_fixture_math_worker.py"),
        endpoint_identity="fixture.math",
        capability_policy=(
            ExternalCapabilityPolicyRule(
                capability_id="external.fixture.add",
                external_name="math.add",
                side_effect_class="OBSERVE",
                allow_invoke=True,
            ),
        ),
        working_directory=str(ROOT),
        termination_grace_ms=80,
    )


def _lookup_spec() -> ExternalIntegrationWorkerSpec:
    return ExternalIntegrationWorkerSpec(
        provider_id="provider.fixture.lookup",
        adapter_id="adapter.fixture.process",
        worker_argv=_worker("phase18h_fixture_lookup_worker.py"),
        endpoint_identity="fixture.lookup",
        capability_policy=(
            ExternalCapabilityPolicyRule(
                capability_id="external.fixture.lookup",
                external_name="lookup.get",
                side_effect_class="OBSERVE",
                allow_invoke=True,
            ),
        ),
        working_directory=str(ROOT),
        termination_grace_ms=80,
    )


def test_phase18h_generic_contract_is_protocol_neutral_and_zero_authority() -> None:
    authority = ExternalAuthorityScope.zero()
    assert authority.is_zero is True
    assert set(authority.to_dict().values()) == {False}
    assert "mcp" not in EXTERNAL_INTEGRATION_CONTRACT.lower()
    source = (ROOT / "automation_studio" / "external_integration.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert not any(name == "mcp" or name.startswith("mcp.") or name == "mcp_types" or name.startswith("mcp_types.") for name in imported)


def test_phase18h_two_independent_external_capabilities_use_same_generic_host() -> None:
    host = BoundedExternalIntegrationHost([_math_spec(), _lookup_spec()], project_root=ROOT)

    math = host.discover("provider.fixture.math", request_id="discover.math", timeout_ms=3000)
    lookup = host.discover("provider.fixture.lookup", request_id="discover.lookup", timeout_ms=3000)
    assert math.ok is True and lookup.ok is True
    assert [item.capability_id for item in math.availability] == ["external.fixture.add"]
    assert [item.capability_id for item in lookup.availability] == ["external.fixture.lookup"]
    assert "input.mouse_click" in math.rejected_external_names
    assert all(item.policy_admitted is True for item in math.availability + lookup.availability)

    add_result = host.invoke(ExternalInvocationRequest(
        request_id="invoke.math",
        run_id="run.fixture",
        provider_id="provider.fixture.math",
        capability_id="external.fixture.add",
        invocation_purpose=EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE,
        arguments={"a": 7, "b": 5},
        timeout_ms=3000,
    ))
    lookup_result = host.invoke(ExternalInvocationRequest(
        request_id="invoke.lookup",
        run_id="run.fixture",
        provider_id="provider.fixture.lookup",
        capability_id="external.fixture.lookup",
        invocation_purpose=EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE,
        arguments={"key": "koyori"},
        timeout_ms=3000,
    ))
    assert add_result.status == EXTERNAL_RESULT_SUCCEEDED
    assert add_result.structured_content == {"sum": 12}
    assert lookup_result.status == EXTERNAL_RESULT_SUCCEEDED
    assert lookup_result.structured_content["value"] == "cat"
    diagnostics = host.diagnostics()
    assert diagnostics["contract"] == BOUNDED_EXTERNAL_INTEGRATION_HOST_CONTRACT
    assert diagnostics["process_isolation"] is True
    assert diagnostics["discovery_is_proposal_not_truth"] is True
    assert diagnostics["core_capability_truth_mutation"] is False
    assert diagnostics["runner_creation"] is False
    assert diagnostics["direct_input"] is False
    assert diagnostics["active_worker_count"] == 0


def test_phase18h_server_advertisement_cannot_grant_unconfigured_authority() -> None:
    host = BoundedExternalIntegrationHost([_math_spec()], project_root=ROOT)
    discovery = host.discover("provider.fixture.math", request_id="discover.reject", timeout_ms=3000)
    assert "input.mouse_click" in discovery.rejected_external_names
    assert all(item.external_name != "input.mouse_click" for item in discovery.availability)

    result = host.invoke(ExternalInvocationRequest(
        request_id="invoke.reject",
        run_id="run.reject",
        provider_id="provider.fixture.math",
        capability_id="input.mouse_click",
        invocation_purpose=EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE,
        arguments={"x": 1, "y": 2},
        timeout_ms=3000,
    ))
    assert result.status == EXTERNAL_RESULT_FAILED
    assert result.error_code == "EXTERNAL_INTEGRATION_CAPABILITY_NOT_ADMITTED"


def test_phase18h_mcp_projection_targets_current_v2_contract_without_sdk_import() -> None:
    assert MCP_PROTOCOL_REVISION == "2026-07-28"
    assert MCP_PYTHON_SDK_VERSION == "2.0.0"
    assert MCP_TASK_EXTENSION_SUPPORTED_BY_PINNED_SDK is False
    projected = project_tools([{
        "name": "demo.lookup",
        "title": "Lookup",
        "description": "demo",
        "inputSchema": {"type": "object"},
        "outputSchema": {"type": "object"},
    }])
    assert projected[0]["external_name"] == "demo.lookup"
    assert projected[0]["input_schema"] == {"type": "object"}

    input_required = project_tool_result({
        "resultType": "input_required",
        "inputRequests": {"choice": {"message": "Choose", "schema": {"type": "string"}}},
        "requestState": "opaque-state",
    }, request_id="req.mrtr")
    assert input_required["status"] == "INPUT_REQUIRED"
    assert input_required["input_required"]["continuation_state"] == "opaque-state"


def test_phase18h_missing_optional_mcp_sdk_fails_only_adapter_request() -> None:
    if importlib.util.find_spec("mcp") is not None:
        pytest.skip("environment already has optional MCP SDK installed")
    spec = ExternalIntegrationWorkerSpec(
        provider_id="provider.mcp.absent",
        adapter_id="adapter.mcp.v2",
        worker_argv=_worker("mcp_bridge_worker.py"),
        endpoint_identity="absent-sdk-fixture",
        settings={"transport": "streamable_http", "url": "http://127.0.0.1:9/mcp"},
        capability_policy=(),
        working_directory=str(ROOT),
        termination_grace_ms=80,
    )
    host = BoundedExternalIntegrationHost([spec], project_root=ROOT)
    result = host.discover("provider.mcp.absent", request_id="discover.no-sdk", timeout_ms=3000)
    assert result.ok is False
    assert result.error_code == "MCP_SDK_UNAVAILABLE"
    assert host.active_worker_count() == 0
    assert host.health().bridge_required_for_core is False


def test_phase18h_core_imports_from_staged_tree_with_mcp_adapter_physically_removed(tmp_path: Path) -> None:
    stage = tmp_path / "stage"
    package = stage / "automation_studio"

    def ignore(directory: str, names: list[str]):
        path = Path(directory)
        ignored: set[str] = {"__pycache__"}
        if path.name == "integrations" and "mcp" in names:
            ignored.add("mcp")
        return ignored

    shutil.copytree(ROOT / "automation_studio", package, ignore=ignore)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(stage)
    probe = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            (
                "import sys; sys.path.insert(0, r'" + str(stage).replace("\\", "\\\\") + "'); "
                "import automation_studio.blueprint_v2; "
                "import automation_studio.runtime_plan.runner; "
                "import automation_studio.canonical_application_run_service; "
                "import automation_studio.resident_product_process; "
                "print('CORE_IMPORT_OK')"
            ),
        ],
        cwd=stage,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert probe.returncode == 0, probe.stderr
    assert "CORE_IMPORT_OK" in probe.stdout
    assert not (package / "integrations" / "mcp").exists()
