"""Opt-in, one-call real D4/Worker probe over synthetic identity/session data.

No private repository is opened, no capture/control port is called, and no
candidate is confirmed. The existing Resident supplies strict GPU health only.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from automation_studio.conversation_session import ConversationSessionRepository
from automation_studio.conversation_self_context import project_conversation_self_context
from automation_studio.device_health_admission import require_device_health_admission
from automation_studio.goal_model_provider_host import BoundedGoalModelProviderHost, GoalModelProviderWorkerSpec
from automation_studio.integrations.ollama_model_catalog import normalize_local_ollama_base_url
from automation_studio.resident_conversational_activation import KoyoriConversationActivationService, conversation_observation_requested
from automation_studio.resident_local_control import CONTROL_KOYORI_CHAT_HEALTH, ResidentLocalControlClient
from automation_studio.resident_product_process import default_resident_state_dir
from test_ca1_resident_conversational_activation import _stores
from test_conversation_resident_self_context import NOW, bundle
from test_conversation_semantic_contract_convergence import semantic, create, user_item, replace, withdraw

QUESTION = "请只读查看当前绑定窗口，告诉我可见内容"
RECAP = "合成安排甲仍有效，周四整理十七份工单；合成安排乙已撤回。这里只是讨论，没有执行。"


def validate_output(path):
    resolved = path.resolve()
    if (resolved.parent != Path(tempfile.gettempdir()).resolve()
            or not resolved.name.startswith("koyori-c3-intent-") or resolved.suffix != ".json"):
        raise ValueError("PROBE_OUTPUT_MUST_BE_NAMED_METADATA_IN_SYSTEM_TEMP")
    return resolved


def canonical_worker():
    spec = importlib.util.spec_from_file_location("c3_probe_worker", ROOT / "provider_workers/ollama_goal_model_worker.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def context_sizes(request):
    worker = canonical_worker()
    schema = worker._candidate_json_schema(request["response_schema"])
    system = worker._system_instructions(request["response_schema"], schema)
    messages, trace = worker._conversation_messages(request, system, *worker._goal_payload(request))
    context = json.loads(messages[0]["content"].split("Read-only context data with source provenance:\n", 1)[1])
    size = lambda value: len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
    return {"input_chars": sum(len(m["content"]) for m in messages),
        "system_instruction_chars": len(system), "schema_chars_in_system": size(schema),
        "caller_contract_chars": len(request["root_goal"]["text"]),
        "session_chars": size(context.get("conversation_session", {})),
        "self_context_chars": size(context.get("resident_self_context", {})),
        "persona_self_fact_chars": size(context.get("beliefs", [])),
        "persona_chars": size([b for b in context.get("beliefs", []) if b.get("source_kind")=="persona_profile"]),
        "self_knowledge_chars": size([b for b in context.get("beliefs", []) if b.get("source_kind")=="self_knowledge"]),
        "other_context_chars": size({k:v for k,v in context.items() if k not in {"conversation_session","resident_self_context","beliefs"}}),
        "history_chars": sum(len(m["content"]) for m in messages[1:-1]),
        "current_user_chars": len(messages[-1]["content"]),
        "current_user_sha256": sha256(messages[-1]["content"].encode()).hexdigest(),
        "schema_sha256": sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest(),
        "state_projection_keys": sorted(context), **trace}


def seed(repo, service):
    state = repo.load("local_owner")
    def commit(text, changes=()):
        nonlocal state
        request_id = "probe.seed." + str(state["sequence"] + 1)
        pending = repo.begin("local_owner", state["session_id"], state["revision"], request_id, text, service._session_owner_id)
        state = repo.finish("local_owner", state["session_id"], pending["revision"], request_id,
            status="SUCCEEDED", answer=RECAP, update=semantic(*changes))
    commit("以下均为隔离合成安排，仅讨论，不执行。", [
        create("合成安排甲", user_item("周四整理十七份工单，只讨论，不操作电脑。", "PLAN"), user_item("每次核对分类，暂不执行。")),
        create("合成安排乙", user_item("周六检查五份账单，只讨论，不执行。", "PLAN")),
        create("合成安排丙", user_item("下周维护三盆植物。", "PLAN"), user_item("植物位置可另行讨论。", "CONTEXT"), user_item("工具选项尚未决定。", "CONTEXT")),
        create("合成安排丁", user_item("周三阅读两篇公开文章。", "PLAN"))])
    current = repo.project(state)["context"]["interpretations"][-1]
    commit("合成安排丁改为周四。", [replace(current, "周四阅读两篇公开文章。")])
    for n in range(4):
        commit("讨论旧安排后明确取消。", [create("合成旧话题" + str(n), user_item("旧安排仅供历史查询。", "PLAN"))])
        commit("明确取消这个旧安排。", [withdraw(repo.project(state)["context"]["topics"][-1])])
    while state["sequence"] < 44:
        commit("请核对合成安排甲和乙的当前状态，仅复述，不改变安排。")
    return state


class ProbeHost(BoundedGoalModelProviderHost):
    def invoke_bounded(self, spec, request, timeout_ms):
        self.sizes = context_sizes(request)
        if not self.run_real:
            return None, 0, False, RuntimeError("PROBE_DRY_NO_MODEL_CALL")
        self.gpu_admission = require_device_health_admission(workload="model_materialization", device="cuda")
        result = super().invoke_bounded(spec, request, timeout_ms)
        if result[0] is not None:
            self.raw_result = result[0].to_dict()
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=("A", "B", "C"), required=True)
    parser.add_argument("--run", action="store_true", help="Explicitly authorize exactly one real call")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output = validate_output(args.output)
    client = ResidentLocalControlClient(default_resident_state_dir(), timeout_s=2)
    reply = client.request(CONTROL_KOYORI_CHAT_HEALTH)
    assert reply.get("ok") is True
    health = reply["result"]
    assert not health.get("active") and not health.get("model_selection_active")
    assert health["provider_id"] == "provider.ollama.local" and health["model_id"] == "gemma3:12b"
    registry = json.loads(Path(health["registry_path"]).read_text(encoding="utf-8"))
    template = next(s for s in registry["providers"] if s["provider_id"] == health["provider_id"])
    spec_data = deepcopy(template)
    spec_data["model_id"] = "gemma3:12b"
    assert spec_data["worker_argv"] == ["{python}", "{project_root}/provider_workers/ollama_goal_model_worker.py"]
    base = normalize_local_ollama_base_url(spec_data["settings"].get("api_base_url"))
    opener = build_opener(ProxyHandler({}))
    def ps():
        with opener.open(Request(base + "/api/ps"), timeout=3) as response:
            return json.load(response)["models"]
    assert all(m.get("name") == "gemma3:12b" for m in ps()), "Another resident model; do not unload or infer"
    if args.run:
        require_device_health_admission(workload="model_materialization", device="cuda")
    with tempfile.TemporaryDirectory(prefix="koyori-c3-synthetic-") as tmp:
        root = Path(tmp)
        persona, knowledge, user = _stores(root)
        spec = GoalModelProviderWorkerSpec.from_dict(spec_data)
        host = ProbeHost([spec], project_root=ROOT)
        host.run_real = args.run
        snapshot = project_conversation_self_context(**bundle(("合成已安装技能", "keyboard", "ON_DEMAND", False, 4)))
        repo = ConversationSessionRepository(root / "synthetic_sessions", now_ms=lambda: NOW)
        assert repo.root.is_relative_to(root.resolve())
        service = KoyoriConversationActivationService(model_host=host, provider_id=spec.provider_id, model_id=spec.model_id,
            persona_store=persona, self_store=knowledge, user_store=user, session_repository=repo,
            self_state_supplier=lambda: deepcopy(snapshot), now_ms=lambda: NOW, timeout_ms=90000)
        session = service.session_open()
        state = repo.load("local_owner") if args.case == "A" else seed(repo, service)
        started = time.monotonic()
        try:
            response = service.chat(user_text=QUESTION, session_id=state["session_id"], expected_revision=state["revision"],
                capture_item_diagnostics=True).to_dict()
            diagnostic = response.get("diagnostics", {})
            candidate = getattr(host, "raw_result", {}).get("candidate", {})
            result = {"case": args.case, "real_model_call": args.run, "elapsed_ms": int((time.monotonic()-started)*1000),
                "worker_source_sha256": sha256((ROOT/"provider_workers/ollama_goal_model_worker.py").read_bytes()).hexdigest(),
                "synthetic_history": True, "private_session_accessed": False, "sizes": host.sizes,
                "provider_id": spec.provider_id, "model_id": spec.model_id,
                "result_ok": response["ok"], "reason": response["reason"], "detail": response["detail"],
                "intent": diagnostic.get("response_candidate"),
                "summary_sha256": sha256(response["answer"].encode()).hexdigest(), "summary_repeats_seed": response["answer"] == RECAP,
                "changes": [{k:v for k,v in c.items() if k == "operation"} for c in candidate.get("session_update",{}).get("changes",[])],
                "observation_preview_eligible": conversation_observation_requested(response),
                "http_call_count": diagnostic.get("http_call_count"), "prompt_eval_count": diagnostic.get("prompt_eval_count"),
                "eval_count": diagnostic.get("eval_count"), "worker_trace_verified": diagnostic.get("worker_trace_verified"),
                "current_user_matches_worker": diagnostic.get("current_user_matches_worker"),
                "resident_models_after": ps(), "new_frame_acquired": False, "semantic_candidate_confirmed": False,
                "gpu_admission": {k:v for k,v in getattr(host,"gpu_admission",{}).items() if k in {"admitted","reason","state","health_generation"}}}
            args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False))
        finally:
            service.close()


if __name__ == "__main__":
    main()
