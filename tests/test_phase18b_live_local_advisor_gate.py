from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
from typing import Any

from automation_studio.goal_model_provider_host import (
    GOAL_MODEL_PROVIDER_REGISTRY_ENV,
    BoundedGoalModelProviderHost,
    GoalModelProviderWorkerSpec,
)
import automation_studio.phase18b_live_local_advisor_gate as gate


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def _worker() -> Path:
    return _root() / "provider_workers" / "ollama_goal_model_worker.py"


def _advisor_response() -> dict[str, Any]:
    return {
        "schema": "typed_advisor_response_v0_1",
        "summary": "Use the existing harmless logging capability already present in the read-only catalog.",
        "recommendations": ["Suggest core.log and let the normal replanner/catalog validation decide."],
        "suggested_capability_ids": ["core.log"],
        "risks": ["Advice is non-authoritative and must remain subject to normal validation."],
        "confidence": 0.98,
        "needs_clarification": False,
    }


class _Server(ThreadingHTTPServer):
    def __init__(self, address, handler, responses: list[dict[str, Any]] | None = None):
        super().__init__(address, handler)
        self.requests: list[dict[str, Any]] = []
        self.responses = list(responses or [])


class _Handler(BaseHTTPRequestHandler):
    server: _Server

    def do_GET(self) -> None:  # noqa: N802
        if self.path != "/api/tags":
            self.send_error(404)
            return
        raw = json.dumps({"models": [{"name": gate.MODEL_ID, "model": gate.MODEL_ID}]}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/api/chat":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", "0") or 0)
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        self.server.requests.append(payload)
        response_index = len(self.server.requests) - 1
        response_payload = (
            self.server.responses[min(response_index, len(self.server.responses) - 1)]
            if self.server.responses
            else _advisor_response()
        )
        raw = json.dumps({
            "model": gate.MODEL_ID,
            "message": {"role": "assistant", "content": json.dumps(response_payload, separators=(",", ":"))},
            "done": True,
            "done_reason": "stop",
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args: Any) -> None:
        return


@contextmanager
def _fake_server(responses: list[dict[str, Any]] | None = None):
    server = _Server(("127.0.0.1", 0), _Handler, responses=responses)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join(timeout=2.0)
        server.server_close()


def _spec(base_url: str) -> GoalModelProviderWorkerSpec:
    return GoalModelProviderWorkerSpec(
        provider_id=gate.PROVIDER_ID,
        model_id=gate.MODEL_ID,
        worker_argv=(sys.executable, str(_worker())),
        settings={"api_base_url": base_url, "http_timeout_ms": 5000, "keep_alive": "5m"},
        env_allowlist=(),
        working_directory=str(_root()),
        termination_grace_ms=200,
    )


def _registry(tmp_path: Path, base_url: str) -> Path:
    path = tmp_path / "registry.json"
    path.write_text(json.dumps({
        "schema": "goal_model_provider_registry_v0_1",
        "providers": [{
            "provider_id": gate.PROVIDER_ID,
            "model_id": gate.MODEL_ID,
            "worker_argv": [sys.executable, str(_worker())],
            "settings": {"api_base_url": base_url, "http_timeout_ms": 5000, "keep_alive": "5m"},
            "env_allowlist": [],
            "working_directory": str(_root()),
            "termination_grace_ms": 200,
            "max_output_bytes": 1048576,
        }],
    }), encoding="utf-8")
    return path


def test_phase18b_fake_local_ollama_proves_real_worker_advisor_mode_and_full_product_path(tmp_path: Path) -> None:
    with _fake_server() as (server, base_url):
        host = BoundedGoalModelProviderHost([_spec(base_url)], project_root=_root())
        report = gate.run_live_gate(
            _root(), provider_host=host, target_blueprint_path=tmp_path / "generated.blueprint_v2.json"
        )
        assert report["ok"] is True
        assert all(report["checks"].values())
        assert report["pre_advisor_terminal"] == "NO_PROGRESS"
        assert report["final_replanning_terminal"] == "READY"
        assert report["advisor"]["suggested_capability_ids"] == ["core.log"]
        assert report["advisor"]["advice_text_persisted"] is False
        assert report["provider_host_after"]["started_count"] == 1
        assert report["provider_host_after"]["completed_count"] == 1
        assert report["provider_host_after"]["active_worker_count"] == 0
        assert len(server.requests) == 1
        api_request = server.requests[0]
        assert api_request["model"] == gate.MODEL_ID
        assert api_request["think"] is False
        assert api_request["options"]["temperature"] == 0
        assert "tools" not in api_request
        assert api_request["format"]["properties"]["schema"]["enum"] == ["typed_advisor_response_v0_1"]
        prompt = api_request["messages"][0]["content"].lower()
        assert "not the planner" in prompt
        assert "no blueprint mutation" in prompt
        assert "code execution" in prompt


def test_phase18b_readiness_uses_existing_registry_and_exact_local_qwen(tmp_path: Path, monkeypatch) -> None:
    with _fake_server() as (_server, base_url):
        registry = _registry(tmp_path, base_url)
        monkeypatch.setenv(GOAL_MODEL_PROVIDER_REGISTRY_ENV, str(registry))
        monkeypatch.setattr(gate, "DEFAULT_OLLAMA_BASE_URL", base_url)
        report = gate.readiness(_root())
        assert report["ok"] is True
        assert report["checks"]["local_qwen_provider_registered"] is True
        assert report["checks"]["qwen_model_present"] is True


def test_phase18b_validation_planner_does_not_resolve_gap_without_typed_advice() -> None:
    calls = {"decomposition": 0, "pre_advisor_replan": 0, "post_advisor_replan": 0}
    planner = gate._deterministic_planner(calls)
    base_request = {
        "request_id": "req.1",
        "catalog": {"catalog_revision": "catalog.fixture"},
    }
    first = planner(base_request)
    assert first.candidate["stages"][1]["capability_id"] == "capability.not_present"
    pre = planner({
        **base_request,
        "request_id": "req.2",
        "current": {"candidate": first.candidate},
    })
    assert pre.candidate["stages"][1]["capability_id"] == "capability.not_present"
    post_bad = planner({
        **base_request,
        "request_id": "req.3",
        "current": {"candidate": first.candidate},
        "advisory": {"suggested_capability_ids": ["still.not.present"]},
    })
    assert post_bad.candidate["stages"][1]["capability_id"] == "capability.not_present"


def test_phase18b_is_live_acceptance_only_and_does_not_add_runtime_authority() -> None:
    source = (_root() / "automation_studio" / "phase18b_live_local_advisor_gate.py").read_text(encoding="utf-8")
    assert "runtime_plan.runner" not in source
    assert "RuntimeSession" not in source
    assert "shell=True" not in source
    assert "subprocess" not in source
    assert 'product_capability_delta": "NONE"' in source
    assert 'production_source_change_required": True' in source


def test_phase18b_advisor_provider_schema_avoids_fragile_regex_grammar_and_parent_remains_authoritative() -> None:
    import importlib.util
    from automation_studio.typed_advisor_escalation import _strict_response, TypedAdvisorEscalationError

    spec = importlib.util.spec_from_file_location("phase18b_worker_schema_probe", _worker())
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    schema = module._advisor_response_json_schema({
        "max_recommendations": 12,
        "max_suggested_capabilities": 16,
        "max_risks": 12,
    })
    suggested_items = schema["properties"]["suggested_capability_ids"]["items"]
    assert suggested_items == {"type": "string"}
    assert "pattern" not in json.dumps(schema)
    assert schema["properties"]["confidence"] == {
        "type": "number",
        "minimum": 0.0,
        "maximum": 1.0,
    }

    good = _advisor_response()
    assert _strict_response(good)["suggested_capability_ids"] == ["core.log"]
    bad = _advisor_response()
    bad["suggested_capability_ids"] = ["core.log;rm"]
    try:
        _strict_response(bad)
    except TypedAdvisorEscalationError as exc:
        assert exc.code == "ADVISOR_RESPONSE_CAPABILITY_ID_INVALID"
    else:
        raise AssertionError("parent typed-advisor boundary must reject invalid capability-id syntax")


def test_phase18b_advisor_confidence_contract_is_normalized_not_percentage_and_parent_rejects_bad_scalars() -> None:
    import importlib.util
    from automation_studio.typed_advisor_escalation import (
        _strict_response, advisor_response_schema, TypedAdvisorEscalationError,
    )

    contract = advisor_response_schema()
    assert contract["confidence_minimum"] == 0.0
    assert contract["confidence_maximum"] == 1.0

    spec = importlib.util.spec_from_file_location("phase18b_worker_confidence_probe", _worker())
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    schema = module._advisor_response_json_schema(contract)
    assert schema["properties"]["confidence"]["minimum"] == 0.0
    assert schema["properties"]["confidence"]["maximum"] == 1.0
    instructions = module._system_instructions(contract, schema)
    assert "0.0 through 1.0 inclusive" in instructions
    assert "never a percentage" in instructions

    for bad_value in (95, -0.1, 1.1, "0.95", True, float("nan"), float("inf")):
        bad = _advisor_response()
        bad["confidence"] = bad_value
        try:
            _strict_response(bad)
        except TypedAdvisorEscalationError as exc:
            assert exc.code == "ADVISOR_RESPONSE_CONFIDENCE_INVALID"
        else:
            raise AssertionError(f"parent typed-advisor boundary must reject confidence={bad_value!r}")


def test_phase18b_same_worker_allows_one_bounded_advisor_contract_correction_without_normalizing(tmp_path: Path) -> None:
    first = _advisor_response()
    first["confidence"] = 95
    corrected = _advisor_response()
    corrected["confidence"] = 0.98

    with _fake_server([first, corrected]) as (server, base_url):
        host = BoundedGoalModelProviderHost([_spec(base_url)], project_root=_root())
        report = gate.run_live_gate(
            _root(), provider_host=host, target_blueprint_path=tmp_path / "corrected.blueprint_v2.json"
        )
        assert report["ok"] is True
        assert report["provider_host_after"]["started_count"] == 1
        assert report["provider_host_after"]["completed_count"] == 1
        assert report["provider_host_after"]["active_worker_count"] == 0
        # One provider-host consultation; the same isolated worker performs exactly one
        # additional bounded model turn because the first typed response was malformed.
        assert len(server.requests) == 2
        retry_messages = server.requests[1]["messages"]
        assert len(retry_messages) == 4
        assert retry_messages[-2]["role"] == "assistant"
        assert retry_messages[-1]["role"] == "user"
        correction = retry_messages[-1]["content"].lower()
        assert "confidence" in correction
        assert "0.0 through 1.0" in correction
        assert "not a percentage or string" in correction
        assert report["advisor"]["confidence"] == 0.98


def test_phase18b_worker_preflight_identifies_confidence_representation_without_coercion() -> None:
    import importlib.util
    from automation_studio.typed_advisor_escalation import advisor_response_schema

    spec = importlib.util.spec_from_file_location("phase18b_worker_preflight_probe", _worker())
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    contract = advisor_response_schema()

    bad_percentage = _advisor_response()
    bad_percentage["confidence"] = 95
    assert module._advisor_response_mismatch(bad_percentage, contract) == "confidence_out_of_range"

    bad_string = _advisor_response()
    bad_string["confidence"] = "0.98"
    assert module._advisor_response_mismatch(bad_string, contract) == "confidence_not_json_number"

    assert module._advisor_response_mismatch(_advisor_response(), contract) == ""
