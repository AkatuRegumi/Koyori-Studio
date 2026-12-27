from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
from threading import Thread

from automation_studio.phase18c_resident_autonomous_advisor_gate import (
    ADVISOR_MODEL_ID,
    ADVISOR_PROVIDER_ID,
    PLANNER_MODEL_ID,
    PLANNER_PROVIDER_ID,
    run_live_gate,
)

ROOT = Path(__file__).resolve().parents[1]


class _FakeOllamaHandler(BaseHTTPRequestHandler):
    requests_seen = 0

    def log_message(self, _format: str, *args) -> None:  # pragma: no cover - silence test HTTP logs
        return

    def do_POST(self) -> None:  # noqa: N802
        type(self).requests_seen += 1
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw_request = self.rfile.read(length)
        payload = json.loads(raw_request.decode("utf-8"))
        assert payload["model"] == ADVISOR_MODEL_ID
        assert "tools" not in payload
        response_candidate = {
            "schema": "typed_advisor_response_v0_1",
            "summary": "Use the already registered harmless core.log capability.",
            "recommendations": ["Replace the unresolved stage and revalidate it through the normal catalog."],
            # Deliberately do NOT repeat the exact Phase18B semantic choice.
            # Phase18C isolates autonomous Resident escalation and only requires
            # that a valid typed advisory context reaches the same replanner.
            "suggested_capability_ids": ["strategy.select_approved_strategy"],
            "risks": ["Advice is non-authoritative until the parent contract accepts it."],
            "confidence": 0.97,
            "needs_clarification": False,
        }
        response = {
            "message": {"role": "assistant", "content": json.dumps(response_candidate, ensure_ascii=False)},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 1,
            "eval_count": 1,
        }
        body = json.dumps(response).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_phase18c_gate_runs_actual_resident_process_with_policy_and_provider_host_protocol(tmp_path: Path) -> None:
    _FakeOllamaHandler.requests_seen = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOllamaHandler)
    thread = Thread(target=server.serve_forever, name="phase18c-fake-ollama", daemon=True)
    thread.start()
    try:
        report = run_live_gate(
            output_dir=tmp_path / "gate",
            ollama_base_url=f"http://127.0.0.1:{server.server_address[1]}",
            advisor_timeout_ms=30000,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)

    assert report["ok"] is True, report
    checks = report["checks"]
    assert all(checks.values()), checks
    assert report["resident_policy"]["enabled"] is True
    assert report["resident_policy"]["provider_id"] == ADVISOR_PROVIDER_ID
    assert report["resident_policy"]["model_id"] == ADVISOR_MODEL_ID
    submission = report["submission"]
    assert submission["advisor_activation_source"] == "RESIDENT_POLICY"
    assert submission["advisor_trigger"] == "REPLANNING_NO_PROGRESS"
    assert submission["advisor_consultations_used"] == 1
    assert report["receipt_summary"]["unique_runner"] is True
    assert report["receipt_summary"]["second_runner"] is False
    assert report["provider"]["planner_provider_id"] == PLANNER_PROVIDER_ID
    assert report["provider"]["planner_model_id"] == PLANNER_MODEL_ID
    assert _FakeOllamaHandler.requests_seen == 1


def test_phase18c_gate_source_uses_product_process_and_control_plane_without_runner_import() -> None:
    source = (ROOT / "automation_studio" / "phase18c_resident_autonomous_advisor_gate.py").read_text(encoding="utf-8")
    assert "automation_studio.runtime_plan.runner" not in source
    assert "Runner(" not in source
    assert "CanonicalApplicationRunService(" not in source
    assert "automation_studio.resident_product_process" in source
    assert "ResidentLocalControlClient" in source
    assert "--advisor-policy-enabled" in source
    assert "enable_advisor_escalation" not in source.split("CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL", 1)[-1]


def test_phase18c_fixture_worker_is_external_candidate_only_and_has_no_execution_imports() -> None:
    source = (ROOT / "tools" / "phase18c_deterministic_planner_worker.py").read_text(encoding="utf-8")
    assert "runtime_plan.runner" not in source
    assert "CanonicalApplicationRunService" not in source
    import ast
    tree = ast.parse(source)
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.add(node.module or "")
    assert "subprocess" not in imports
    assert "shell" in source.lower()  # only in the explicit no-authority documentation
    assert '"direct_execution": False' in source
    assert '"side_effect_performed": False' in source


def _run_fixture_worker(*, advisory: dict | None) -> dict:
    current_candidate = {
        "schema": "constrained_multi_stage_decomposition_candidate_v0_1",
        "catalog_revision": "rev",
        "entry_stage_id": "first",
        "stages": [
            {"stage_id": "first", "object_id": "first_node", "capability_id": "core.log"},
            {"stage_id": "middle", "object_id": "middle_node", "capability_id": "capability.not_present"},
            {"stage_id": "finish", "object_id": "finish_node", "capability_id": "core.log"},
        ],
        "connections": [
            {
                "connection_id": "edge_first_middle",
                "kind": "exec",
                "src_stage_id": "first",
                "src_port": "success",
                "dst_stage_id": "middle",
                "dst_port": "exec_in",
            },
            {
                "connection_id": "edge_middle_finish",
                "kind": "exec",
                "src_stage_id": "middle",
                "src_port": "success",
                "dst_stage_id": "finish",
                "dst_port": "exec_in",
            },
        ],
    }
    request = {
        "request_id": "fixture.request",
        "catalog": {"catalog_revision": "rev"},
        "current": {"candidate": current_candidate},
        "advisory": advisory,
    }
    envelope = {
        "schema": "goal_model_provider_worker_request_v0_1",
        "provider_id": PLANNER_PROVIDER_ID,
        "model_id": PLANNER_MODEL_ID,
        "request": request,
    }
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "phase18c_deterministic_planner_worker.py")],
        input=json.dumps(envelope).encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    )
    return json.loads(proc.stdout.decode("utf-8"))


def test_phase18c_fixture_stays_no_progress_until_typed_hashed_advisory_context_arrives() -> None:
    result = _run_fixture_worker(advisory=None)
    assert result["candidate"]["stages"][1]["capability_id"] == "capability.not_present"


def test_phase18c_fixture_revises_after_valid_advisory_context_without_requiring_exact_semantic_suggestion() -> None:
    advisory = {
        "schema": "typed_advisor_context_v0_1",
        "request_id": "typed_advisor_consultation.fixture",
        "request_sha256": "a" * 64,
        "response_sha256": "b" * 64,
        "suggested_capability_ids": ["strategy.select_approved_strategy"],
        "authority": {
            "advisory_only": True,
            "blueprint_mutation": False,
            "runtime_plan": False,
            "runner": False,
            "dispatch": False,
            "real_input": False,
            "shell": False,
            "memory_write": False,
            "direct_execution": False,
            "tool_calls": False,
        },
    }
    result = _run_fixture_worker(advisory=advisory)
    assert result["candidate"]["stages"][1]["capability_id"] == "core.log"
