from __future__ import annotations

import ast
from pathlib import Path
import threading
import time

import pytest

from automation_studio.brain_context_projection import (
    BrainContextProjectionError,
    create_brain_context_source_fact,
    project_brain_context,
)
from automation_studio.brain_provider_host import (
    BRAIN_PROVIDER_HOST_CONTRACT,
    BRAIN_PROVIDER_REGISTRY_SCHEMA,
    BrainProviderHost,
    BrainProviderHostError,
    BrainProviderRegistry,
    BrainProviderSpec,
    brain_provider_host_authority_facts,
)
from automation_studio.brain_embodiment_contract import create_brain_turn_request
from provider_workers.ollama_brain_provider_worker import _loopback_base_url


REGRESSION_META = {
    "tiers": ("focused", "brain_embodiment"),
    "area": "be2_brain_provider_host",
    "serial": True,
    "parallel_safe": False,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

ROOT = Path(__file__).resolve().parents[1]
WORKER = "{project_root}/tools/be2_brain_provider_worker_fixture.py"


def _projection_and_request(*, session_id: str = "brain.session.be2"):
    now = int(time.time() * 1000)
    fact = create_brain_context_source_fact(
        kind="FRESH_EVIDENCE",
        ref="evidence:settings-panel",
        source_schema="test_evidence_v0_1",
        payload={"panel": "settings", "visible": True},
        summary="The settings panel is visible.",
        observed_at_ms=now,
        expires_at_ms=now + 60_000,
        freshness="FRESH",
        priority=95,
        provenance_refs=("frame:be2",),
        relevance_terms=("settings", "panel"),
    )
    projection = project_brain_context(
        goal_ref="goal:be2-settings",
        goal_summary="Inspect the settings panel and propose the next safe step.",
        constraints=("Do not bypass local admission.",),
        source_facts=(fact,),
        now_ms=now,
        projection_id="brain.context.projection.be2",
    )
    request = projection.build_turn_request(
        session_id=session_id,
        request_id=f"brain.request.{session_id}",
        turn_id=f"brain.turn.{session_id}",
        constraints=("Do not bypass local admission.",),
        ttl_ms=60_000,
    )
    return projection, request


def _spec(provider_id: str, model_id: str, **settings: object) -> BrainProviderSpec:
    return BrainProviderSpec.from_dict(
        {
            "provider_id": provider_id,
            "model_id": model_id,
            "worker_argv": ["{python}", WORKER],
            "settings": settings,
            "network_scope": "NONE",
        }
    )


def test_be2_exact_provider_invocation_returns_only_be0_unadmitted_candidate() -> None:
    projection, request = _projection_and_request()
    host = BrainProviderHost(
        (_spec("brain.fixture.a", "model-a", intent_kind="PROPOSE_ACTION", summary_prefix="A"),),
        project_root=ROOT,
    )
    result = host.invoke(
        projection,
        request,
        provider_id="brain.fixture.a",
        model_id="model-a",
        timeout_ms=5_000,
    )
    assert result.status == "COMPLETED"
    assert result.response is not None
    assert result.response.intent is not None
    assert result.response.intent.intent_kind == "PROPOSE_ACTION"
    assert result.response.context_digest == request.context_digest
    wire = result.to_dict()
    assert wire["candidate_only"] is True
    assert wire["local_truth_admitted"] is False
    assert wire["runtime_plan_created"] is False
    assert wire["runner_dispatched"] is False
    assert wire["input_authority"] is False
    assert wire["memory_mutated"] is False
    assert wire["capability_admitted"] is False
    assert wire["provider_fallback_used"] is False
    assert host.active_worker_count() == 0


def test_be2_replaceable_provider_is_exact_identity_only_and_never_falls_back() -> None:
    projection, request = _projection_and_request(session_id="brain.session.replaceable")
    host = BrainProviderHost(
        (
            _spec("brain.fixture.a", "model-a", summary_prefix="provider-A"),
            _spec("brain.fixture.b", "model-b", summary_prefix="provider-B"),
        ),
        project_root=ROOT,
    )
    selected = host.invoke(
        projection,
        request,
        provider_id="brain.fixture.b",
        model_id="model-b",
        timeout_ms=5_000,
    )
    assert selected.status == "COMPLETED"
    assert selected.response is not None
    assert selected.response.provider_id == "brain.fixture.b"
    assert selected.response.model_id == "model-b"
    assert selected.response.summary.startswith("provider-B:")

    missing = host.invoke(
        projection,
        request,
        provider_id="brain.fixture.missing",
        model_id="model-x",
        timeout_ms=5_000,
    )
    assert missing.status == "UNAVAILABLE"
    assert missing.response is None
    assert missing.error_code == "BE2_PROVIDER_NOT_REGISTERED"
    assert missing.to_dict()["provider_fallback_used"] is False


def test_be2_provider_context_digest_tampering_and_authority_injection_fail_closed() -> None:
    projection, request = _projection_and_request(session_id="brain.session.tamper")
    tamper = BrainProviderHost(
        (_spec("brain.fixture.tamper", "model-t", mode="tamper_digest"),),
        project_root=ROOT,
    )
    result = tamper.invoke(
        projection,
        request,
        provider_id="brain.fixture.tamper",
        model_id="model-t",
        timeout_ms=5_000,
    )
    assert result.status == "REJECTED"
    assert result.response is None
    assert result.error_code == "BE2_PROVIDER_CANDIDATE_REJECTED"
    assert "CONTEXT_DIGEST_MISMATCH" in result.detail

    injection = BrainProviderHost(
        (_spec("brain.fixture.inject", "model-i", mode="candidate_extra_authority"),),
        project_root=ROOT,
    )
    injected = injection.invoke(
        projection,
        request,
        provider_id="brain.fixture.inject",
        model_id="model-i",
        timeout_ms=5_000,
    )
    assert injected.status == "REJECTED"
    assert injected.response is None
    assert "ADDITIONAL_FIELD" in injected.detail


def test_be2_worker_protocol_extra_fields_fail_closed_before_be0_candidate_validation() -> None:
    projection, request = _projection_and_request(session_id="brain.session.protocol")
    host = BrainProviderHost(
        (_spec("brain.fixture.protocol", "model-p", mode="protocol_extra_field"),),
        project_root=ROOT,
    )
    result = host.invoke(
        projection,
        request,
        provider_id="brain.fixture.protocol",
        model_id="model-p",
        timeout_ms=5_000,
    )
    assert result.status == "PROTOCOL_ERROR"
    assert result.response is None
    assert result.error_code == "BE2_PROVIDER_PROTOCOL_INVALID"
    assert host.diagnostics()["protocol_failure_count"] == 1


def test_be2_timeout_and_explicit_cancellation_are_host_owned_and_cleanup_workers() -> None:
    projection, request = _projection_and_request(session_id="brain.session.timeout")
    timeout_host = BrainProviderHost(
        (_spec("brain.fixture.slow", "model-s", sleep_ms=2_000),),
        project_root=ROOT,
    )
    timed = timeout_host.invoke(
        projection,
        request,
        provider_id="brain.fixture.slow",
        model_id="model-s",
        timeout_ms=100,
    )
    assert timed.status == "TIMED_OUT"
    assert timed.response is None
    assert timed.error_code == "BE2_PROVIDER_TIMEOUT"
    assert timeout_host.active_worker_count() == 0

    projection2, request2 = _projection_and_request(session_id="brain.session.cancel")
    cancel_host = BrainProviderHost(
        (_spec("brain.fixture.cancel", "model-c", sleep_ms=5_000),),
        project_root=ROOT,
    )
    holder: dict[str, object] = {}

    def run() -> None:
        holder["result"] = cancel_host.invoke(
            projection2,
            request2,
            provider_id="brain.fixture.cancel",
            model_id="model-c",
            timeout_ms=10_000,
        )

    thread = threading.Thread(target=run, name="be2-cancel-test")
    thread.start()
    deadline = time.monotonic() + 3.0
    while cancel_host.active_worker_count() == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert cancel_host.active_worker_count() == 1
    assert cancel_host.cancel_request(request2.request_id, reason="focused_test_cancel") is True
    thread.join(timeout=5.0)
    assert not thread.is_alive()
    cancelled = holder["result"]
    assert getattr(cancelled, "status") == "CANCELLED"
    assert getattr(cancelled, "response") is None
    assert cancel_host.active_worker_count() == 0


def test_be2_worker_error_is_normalized_without_hidden_provider_fallback() -> None:
    projection, request = _projection_and_request(session_id="brain.session.error")
    host = BrainProviderHost(
        (_spec("brain.fixture.error", "model-e", mode="worker_error"),),
        project_root=ROOT,
    )
    result = host.invoke(
        projection,
        request,
        provider_id="brain.fixture.error",
        model_id="model-e",
        timeout_ms=5_000,
    )
    assert result.status == "UNAVAILABLE"
    assert result.response is None
    assert result.error_code == "FIXTURE_PROVIDER_UNAVAILABLE"
    assert result.detail == "Deterministic provider fixture requested unavailable mode."
    assert host.diagnostics()["last_error"] == result.detail
    assert result.to_dict()["provider_fallback_used"] is False


def test_be2_projection_request_binding_is_verified_before_provider_start() -> None:
    projection, request = _projection_and_request(session_id="brain.session.binding")
    host = BrainProviderHost((_spec("brain.fixture.a", "model-a"),), project_root=ROOT)
    tampered = create_brain_turn_request(
        session_id=request.session_id,
        request_id=request.request_id,
        turn_id=request.turn_id,
        goal_ref=request.goal_ref,
        goal_summary=request.goal_summary,
        context_items=tuple(reversed(request.context_items)),
        constraints=request.constraints,
        created_at_ms=request.created_at_ms,
        ttl_ms=request.expires_at_ms - request.created_at_ms,
    )
    with pytest.raises(BrainContextProjectionError, match="BE1_REQUEST_CONTEXT_BINDING_MISMATCH"):
        host.invoke(
            projection,
            tampered,
            provider_id="brain.fixture.a",
            model_id="model-a",
            timeout_ms=5_000,
        )
    assert host.diagnostics()["started_count"] == 0


def test_be2_registry_rejects_duplicate_identity_and_public_network_scope() -> None:
    base = {
        "provider_id": "brain.fixture.a",
        "model_id": "model-a",
        "worker_argv": ["{python}", WORKER],
    }
    with pytest.raises(BrainProviderHostError, match="NETWORK_SCOPE_UNSUPPORTED"):
        BrainProviderSpec.from_dict({**base, "network_scope": "PUBLIC"})
    with pytest.raises(BrainProviderHostError, match="DUPLICATE_IDENTITY"):
        BrainProviderRegistry.from_dict(
            {
                "schema": BRAIN_PROVIDER_REGISTRY_SCHEMA,
                "providers": [base, base],
            }
        )


def test_be2_authority_facts_and_source_imports_preserve_body_fence() -> None:
    facts = brain_provider_host_authority_facts()
    assert "exact_identity" in BRAIN_PROVIDER_HOST_CONTRACT
    assert facts["provider_invocation_present"] is True
    assert facts["replaceable_provider_adapter_present"] is True
    assert facts["automatic_provider_fallback_present"] is False
    assert facts["long_horizon_scheduler_present"] is False
    assert facts["runtime_plan_creation_present"] is False
    assert facts["runner_dispatch_present"] is False
    assert facts["input_authority"] is False
    assert facts["memory_write_authority"] is False
    assert facts["capability_admission_authority"] is False
    assert facts["trust_authority"] is False
    assert facts["lan_public_network_authority"] is False

    tree = ast.parse((ROOT / "automation_studio" / "brain_provider_host.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    forbidden_prefixes = (
        "automation_studio.runtime_plan",
        "automation_studio.runner",
        "automation_studio.input_service",
        "automation_studio.output_transport",
        "automation_studio.learned_capability",
        "automation_studio.strategy_memory_repository",
        "automation_studio.honeycomb",
    )
    assert not any(name.startswith(forbidden_prefixes) for name in imported), sorted(imported)


def test_be2_ollama_adapter_is_explicitly_loopback_only() -> None:
    assert _loopback_base_url("http://127.0.0.1:11434") == "http://127.0.0.1:11434"
    assert _loopback_base_url("http://localhost:11434/") == "http://localhost:11434"
    with pytest.raises(ValueError, match="LOOPBACK_ONLY"):
        _loopback_base_url("http://192.168.1.50:11434")
    with pytest.raises(ValueError, match="LOOPBACK_ONLY"):
        _loopback_base_url("https://example.com")


def test_be2_provider_timeout_is_host_clamped_to_authoritative_request_ttl() -> None:
    """A provider timeout is an upper bound; BE2 owns the request-TTL intersection.

    This protects every provider/model from a cross-layer millisecond race when a
    caller's configured timeout is equal to or larger than the remaining request
    lifetime.  The host must clamp, never extend the request, and BE0 still rejects
    any candidate that arrives after request expiry.
    """
    projection, _ = _projection_and_request(session_id="brain.session.ttl-clamp-fast")
    fast_request = projection.build_turn_request(
        session_id="brain.session.ttl-clamp-fast",
        request_id="brain.request.ttl-clamp-fast",
        turn_id="brain.turn.ttl-clamp-fast",
        constraints=("Do not bypass local admission.",),
        ttl_ms=2_000,
    )
    fast_host = BrainProviderHost(
        (_spec("brain.fixture.ttl-clamp-fast", "model-fast", sleep_ms=10),),
        project_root=ROOT,
    )
    fast = fast_host.invoke(
        projection,
        fast_request,
        provider_id="brain.fixture.ttl-clamp-fast",
        model_id="model-fast",
        timeout_ms=5_000,
    )
    assert fast.status == "COMPLETED"
    assert fast_host.diagnostics()["request_ttl_clamp_count"] == 1

    projection2, _ = _projection_and_request(session_id="brain.session.ttl-clamp-slow")
    slow_request = projection2.build_turn_request(
        session_id="brain.session.ttl-clamp-slow",
        request_id="brain.request.ttl-clamp-slow",
        turn_id="brain.turn.ttl-clamp-slow",
        constraints=("Do not bypass local admission.",),
        ttl_ms=500,
    )
    slow_host = BrainProviderHost(
        (_spec("brain.fixture.ttl-clamp-slow", "model-slow", sleep_ms=3_000),),
        project_root=ROOT,
    )
    slow = slow_host.invoke(
        projection2,
        slow_request,
        provider_id="brain.fixture.ttl-clamp-slow",
        model_id="model-slow",
        timeout_ms=5_000,
    )
    assert slow.status == "TIMED_OUT"
    assert slow.error_code == "BE2_PROVIDER_TIMEOUT"
    assert slow_host.diagnostics()["request_ttl_clamp_count"] == 1
    assert slow_host.active_worker_count() == 0
