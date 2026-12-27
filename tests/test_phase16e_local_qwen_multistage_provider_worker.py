from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
from typing import Any

from automation_studio.bounded_capability_gap_replanning import replan_capability_gaps_bounded
from automation_studio.constrained_multi_stage_goal_decomposition import (
    decompose_natural_language_multi_stage_goal,
)
from automation_studio.goal_model_provider_host import (
    BoundedGoalModelProviderHost,
    GoalModelProviderWorkerSpec,
)
from automation_studio.nodes.builtin import default_registry

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "provider_workers" / "ollama_goal_model_worker.py"
PROVIDER_ID = "provider.ollama.local"
MODEL_ID = "qwen2.5:7b-instruct"


def _candidate(catalog_revision: str, *, middle: str = "core.log") -> dict[str, Any]:
    return {
        "schema": "constrained_multi_stage_decomposition_candidate_v0_1",
        "catalog_revision": catalog_revision,
        "entry_stage_id": "first",
        "stages": [
            {"stage_id": "first", "object_id": "first_node", "capability_id": "core.log"},
            {"stage_id": "middle", "object_id": "middle_node", "capability_id": middle},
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


class _Server(ThreadingHTTPServer):
    def __init__(self, address, handler, *, first_gap: bool):
        super().__init__(address, handler)
        self.chat_requests: list[dict[str, Any]] = []
        self.first_gap = bool(first_gap)


class _Handler(BaseHTTPRequestHandler):
    server: _Server

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/api/chat":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", "0") or "0")
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        self.server.chat_requests.append(payload)
        fmt = payload.get("format", {})
        properties = fmt.get("properties", {}) if isinstance(fmt, dict) else {}
        revision_schema = properties.get("catalog_revision", {}) if isinstance(properties, dict) else {}
        revision_enum = revision_schema.get("enum", []) if isinstance(revision_schema, dict) else []
        catalog_revision = str(revision_enum[0]) if len(revision_enum) == 1 else "schema_revision_not_bound"
        stages_schema = properties.get("stages", {}) if isinstance(properties, dict) else {}
        stage_item = stages_schema.get("items", {}) if isinstance(stages_schema, dict) else {}
        stage_properties = stage_item.get("properties", {}) if isinstance(stage_item, dict) else {}
        stage_id_schema = stage_properties.get("stage_id", {}) if isinstance(stage_properties, dict) else {}
        stage_ids = stage_id_schema.get("enum", []) if isinstance(stage_id_schema, dict) else []
        if not isinstance(stage_ids, list) or len(stage_ids) < 3:
            stage_ids = ["first", "middle", "finish"]
        candidate = _candidate(catalog_revision, middle="core.log")
        remap = {"first": str(stage_ids[0]), "middle": str(stage_ids[1]), "finish": str(stage_ids[2])}
        candidate["entry_stage_id"] = remap["first"]
        for stage in candidate["stages"]:
            stage["stage_id"] = remap[stage["stage_id"]]
        for connection in candidate["connections"]:
            connection["src_stage_id"] = remap[connection["src_stage_id"]]
            connection["dst_stage_id"] = remap[connection["dst_stage_id"]]
        if self.server.first_gap and len(self.server.chat_requests) == 1:
            candidate["stages"][1]["capability_id"] = "capability.not_present"
        body = {
            "model": MODEL_ID,
            "message": {
                "role": "assistant",
                "content": json.dumps(
                    candidate,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
            },
            "done": True,
            "done_reason": "stop",
        }
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args: Any) -> None:
        return


@contextmanager
def _fake_ollama(*, first_gap: bool = False):
    server = _Server(("127.0.0.1", 0), _Handler, first_gap=first_gap)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join(timeout=2.0)
        server.server_close()


def _host(api_base_url: str) -> BoundedGoalModelProviderHost:
    return BoundedGoalModelProviderHost(
        [
            GoalModelProviderWorkerSpec(
                provider_id=PROVIDER_ID,
                model_id=MODEL_ID,
                worker_argv=(sys.executable, str(WORKER)),
                settings={
                    "api_base_url": api_base_url,
                    "http_timeout_ms": 5000,
                    "keep_alive": "5m",
                },
                env_allowlist=(),
                working_directory=str(ROOT),
                termination_grace_ms=200,
            )
        ],
        project_root=ROOT,
    )


def test_phase16e_ollama_worker_accepts_phase16_multistage_schema_and_catalog_context() -> None:
    with _fake_ollama() as (server, api_base_url):
        host = _host(api_base_url)
        provider = host.resolve(PROVIDER_ID, MODEL_ID)
        assert provider is not None
        result = decompose_natural_language_multi_stage_goal(
            "依次执行三个现有日志阶段。",
            "zh-CN",
            default_registry(),
            project_name="Phase16E Local Qwen",
            provider=provider,
            provider_id=PROVIDER_ID,
            model_id=MODEL_ID,
            provider_timeout_ms=5000,
        )
        assert result.ok is True, result.to_dict()
        assert result.ready_for_materialization is True
        assert len(server.chat_requests) == 1
        request = server.chat_requests[0]
        assert request["format"]["properties"]["schema"]["enum"] == [
            "constrained_multi_stage_decomposition_candidate_v0_1"
        ]
        assert request["format"]["properties"]["stages"]["minItems"] == 2
        revision_enum = request["format"]["properties"]["catalog_revision"]["enum"]
        assert revision_enum == [result.catalog_revision]
        assert request["format"]["properties"]["catalog_revision"].get("type") == "string"
        stage_ids = request["format"]["properties"]["stages"]["items"]["properties"]["stage_id"]["enum"]
        assert stage_ids == [f"stage_{index:02d}" for index in range(1, 13)]
        assert request["format"]["properties"]["entry_stage_id"]["enum"] == ["stage_01"]
        assert request["format"]["properties"]["connections"]["items"]["properties"]["src_stage_id"]["enum"] == stage_ids
        assert request["format"]["properties"]["connections"]["items"]["properties"]["dst_stage_id"]["enum"] == stage_ids
        assert "Read-only capability catalog" in request["messages"][1]["content"]
        assert "no execution" in request["messages"][0]["content"]
        assert "tools" not in request
        assert host.active_worker_count() == 0


def test_phase16e_ollama_worker_supports_bounded_gap_replanning_request_shape() -> None:
    with _fake_ollama(first_gap=True) as (server, api_base_url):
        host = _host(api_base_url)
        provider = host.resolve(PROVIDER_ID, MODEL_ID)
        assert provider is not None
        initial = decompose_natural_language_multi_stage_goal(
            "依次执行三个现有日志阶段。",
            "zh-CN",
            default_registry(),
            project_name="Phase16E Local Qwen Replan",
            provider=provider,
            provider_id=PROVIDER_ID,
            model_id=MODEL_ID,
            provider_timeout_ms=5000,
        )
        assert initial.ok is True and initial.requires_replanning is True, initial.to_dict()
        replanned = replan_capability_gaps_bounded(
            initial,
            "依次执行三个现有日志阶段。",
            "zh-CN",
            default_registry(),
            project_name="Phase16E Local Qwen Replan",
            provider=provider,
            provider_id=PROVIDER_ID,
            model_id=MODEL_ID,
            provider_timeout_ms=5000,
            max_revisions=2,
        )
        assert replanned.ok is True, replanned.to_dict()
        assert replanned.ready_for_materialization is True
        assert replanned.revisions_used == 1
        assert len(server.chat_requests) == 2
        second = server.chat_requests[1]
        second_user = second["messages"][1]["content"]
        assert "Current typed candidate and exact capability-gap feedback" in second_user
        assert "capability.not_present" in second_user
        second_stage_ids = second["format"]["properties"]["stages"]["items"]["properties"]["stage_id"]["enum"]
        assert second_stage_ids == [f"stage_{index:02d}" for index in range(1, 13)]
        assert second["format"]["properties"]["entry_stage_id"]["enum"] == ["stage_01"]
        assert host.active_worker_count() == 0


def test_phase16e_ollama_worker_binds_caller_owned_capability_sequence_into_schema_and_prompt() -> None:
    with _fake_ollama() as (server, api_base_url):
        host = _host(api_base_url)
        provider = host.resolve(PROVIDER_ID, MODEL_ID)
        assert provider is not None
        result = decompose_natural_language_multi_stage_goal(
            "Use three explicit log stages.",
            "en-US",
            default_registry(),
            project_name="Phase16E Required Sequence",
            provider=provider,
            provider_id=PROVIDER_ID,
            model_id=MODEL_ID,
            provider_timeout_ms=5000,
            max_stages=3,
            required_stage_capability_ids=("core.log", "core.log", "core.log"),
        )
        assert result.ok is True, result.to_dict()
        request = server.chat_requests[0]
        stage_schema = request["format"]["properties"]["stages"]
        assert stage_schema["minItems"] == 3
        assert stage_schema["maxItems"] == 3
        capability_enum = stage_schema["items"]["properties"]["capability_id"]["enum"]
        assert capability_enum == ["core.log"]
        user_message = request["messages"][1]["content"]
        assert "required_stage_capability_ids" in user_message
        assert "Requested Goal" in user_message
        assert host.active_worker_count() == 0
