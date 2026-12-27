"""BE2 DeepSeek protocol and child-only credential binding, no real network/key."""
from dataclasses import replace
import importlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from urllib import error

import pytest

from automation_studio.brain_provider_host import BrainProviderHost, BrainProviderRegistry, BrainProviderSpec
from automation_studio.brain_embodiment_contract import validate_brain_provider_candidate
from automation_studio.brain_intent_admission_routing import BrainIntentAdmissionRouter, BrainIntentAdmissionScope
from tests.test_v4_431_0_be2_brain_provider_host_replaceable_adapter import _projection_and_request

ROOT = Path(__file__).resolve().parents[1]
REGRESSION_META = {"tiers": ("focused", "brain_embodiment"), "area": "s4_deepseek_brain_worker",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}
DUMMY = "isolated-s4-test-not-a-real-key"


@pytest.fixture
def wire(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "provider_workers"))
    worker = importlib.import_module("deepseek_brain_provider_worker")
    monkeypatch.setenv("DEEPSEEK_API_KEY", DUMMY)
    projection, request = _projection_and_request()
    turn = BrainProviderHost._provider_turn_input(projection, request)
    envelope = {"schema": "brain_provider_worker_request_v0_1", "provider_id": "provider.deepseek.api",
        "model_id": "deepseek-flash", "network_scope": "OFFICIAL_HTTPS", "turn": turn,
        "settings": {"api_base_url": "https://api.deepseek.com", "http_timeout_ms": 90000}}
    semantics = {"disposition": "CANDIDATE", "summary": "Inspect the public state before doing anything.",
        "intent": {"intent_kind": "RESPOND", "summary": "Please review the current task.",
            "capability_handle": "", "confidence": .8, "arguments": {}}, "error_code": ""}
    response = {"model": "deepseek-flash", "choices": [{"finish_reason": "stop",
        "message": {"content": json.dumps(semantics)}}]}
    return worker, envelope, response, projection, request


@pytest.mark.parametrize("kind", ["RESPOND", "ASK_USER", "WAIT", "CANCEL", "COMPLETE"])
def test_actual_be0_schema_and_identity_are_bound_after_valid_model_semantics(wire, monkeypatch, kind):
    worker, envelope, response, _, request = wire
    semantics = json.loads(response["choices"][0]["message"]["content"])
    semantics["intent"]["intent_kind"] = kind
    response["choices"][0]["message"]["content"] = json.dumps(semantics)
    seen = []
    def http(path, key, timeout, body):
        seen.append(body)
        assert path == "/chat/completions" and key == DUMMY and 0 < timeout <= 90
        assert body["response_format"] == {"type": "json_object"}
        assert DUMMY not in json.dumps(body)
        return response
    monkeypatch.setattr(worker, "_http", http)
    result = worker.handle(envelope)
    assert result["ok"], result
    candidate = result["candidate"]
    assert candidate["schema"] == "brain_provider_candidate_v0_1"
    assert candidate["request_id"] == request.request_id and candidate["context_digest"] == request.context_digest
    assert candidate["intent"]["schema"] == "brain_intent_candidate_v0_1"
    assert candidate["intent"]["intent_kind"] == kind
    parsed = validate_brain_provider_candidate(request, candidate, provider_id="provider.deepseek.api", model_id="deepseek-flash")
    assert parsed.intent.intent_kind == kind and parsed.request_id == request.request_id
    router = BrainIntentAdmissionRouter()
    admitted = router.admit(request, parsed, current_scope=BrainIntentAdmissionScope.from_request(request))
    assert admitted.admitted and admitted.ticket.to_dict()["route_owner_invoked"] is False
    assert router.admit(request, parsed, current_scope=BrainIntentAdmissionScope.from_request(request)).reason == "BE3_ROUTE_REPLAY_REJECTED"
    assert "brain_authoring" not in json.dumps(seen)
    assert DUMMY not in json.dumps(result)


@pytest.mark.parametrize("failure", ["model", "length", "tool", "function", "typed_edit", "key_echo", "http401", "timeout"])
def test_incomplete_wrong_protocol_or_failed_api_never_becomes_candidate(wire, monkeypatch, failure):
    worker, envelope, response, _, _ = wire
    if failure == "model": response["model"] = "another-model"
    if failure == "length": response["choices"][0]["finish_reason"] = "length"
    if failure in {"tool", "function"}:
        response["choices"][0]["message"]["tool_calls" if failure == "tool" else "function_call"] = {"name": "unapproved"}
    if failure == "typed_edit": response["choices"][0]["message"]["content"] = '{"operations":[{"op":"SET_PARAM"}]}'
    if failure == "key_echo": response["choices"][0]["message"]["content"] = DUMMY
    def http(*_):
        if failure == "http401": raise error.HTTPError("https://api.deepseek.com", 401, "unauthorized", {}, None)
        if failure == "timeout": raise TimeoutError()
        return response
    monkeypatch.setattr(worker, "_http", http)
    result = worker.handle(envelope)
    assert not result["ok"] and result["candidate"] is None and result["error_code"]
    assert DUMMY not in json.dumps(result)


def test_private_local_identity_is_rejected_before_any_http_call(wire, monkeypatch):
    worker, envelope, _, _, _ = wire
    envelope["turn"]["goal_summary"] = "Read C:\\private\\notes.txt"
    monkeypatch.setattr(worker, "_http", lambda *_: pytest.fail("Private path was sent"))
    result = worker.handle(envelope)
    assert not result["ok"] and result["error_code"] == "DEEPSEEK_LOCAL_IDENTITY_NOT_FOR_CLOUD"


def test_registered_cloud_worker_gets_only_its_endpoint_bound_child_credential(monkeypatch):
    registry = BrainProviderRegistry.from_file(ROOT / "config/resident_brain_provider_registry.json")
    reads = []
    store = SimpleNamespace(read=lambda provider, endpoint: reads.append((provider, endpoint)) or DUMMY)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    host = BrainProviderHost(registry, project_root=ROOT, credential_store=store)
    approved = host.resolve("provider.deepseek.api", "deepseek-flash")
    assert host._sanitized_environment(approved)["DEEPSEEK_API_KEY"] == DUMMY
    assert "DEEPSEEK_API_KEY" not in os.environ
    assert reads == [("provider.deepseek.api", "https://api.deepseek.com")]
    local = host.resolve("provider.ollama.local", "qwen2.5:7b-instruct")
    assert "DEEPSEEK_API_KEY" not in host._sanitized_environment(local)
    assert len(reads) == 1
    for field, value in [("worker_argv", ["{python}", "unapproved.py"]),
                         ("settings", {"api_base_url": "https://unapproved.example"})]:
        other = BrainProviderHost((replace(approved, **{field: value}),), project_root=ROOT, credential_store=store)
        with pytest.raises(ValueError): other._sanitized_environment(other.resolve(approved.provider_id, approved.model_id))
    assert len(reads) == 1


def test_be2_host_requires_cloud_consent_before_key_read_or_worker_start():
    registry = BrainProviderRegistry.from_file(ROOT / "config/resident_brain_provider_registry.json")
    store = SimpleNamespace(read=lambda *_: pytest.fail("Unconsented credential read"))
    host = BrainProviderHost(registry, project_root=ROOT, credential_store=store)
    projection, request = _projection_and_request()
    result = host.invoke(projection, request, provider_id="provider.deepseek.api", model_id="deepseek-flash", timeout_ms=1000)
    assert result.error_code == "BE2_CLOUD_PROJECTION_NOT_AUTHORIZED"
    assert host.active_worker_count() == 0
