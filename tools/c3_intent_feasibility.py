"""Opt-in bounded synthetic comparison, with no private Session or body access.

Exactly 16 lightweight calls plus two full-protocol observation controls. Each
call requires fresh Resident CUDA health. No retries, parallel inference, new
Resident, capture, proposal confirmation or input. Only metadata is exported.
The lightweight response is intentionally rejected by production D4: it is a
feasibility measurement, NOT a new product route or preview admission.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
import time
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "tools")]
from automation_studio.cognitive_state import create_cognitive_state
from automation_studio.deliberation_operation_scheduler import DeliberationBudget, DeliberationScheduler, create_deliberation_operation
from automation_studio.device_health_admission import require_device_health_admission
from automation_studio.goal_model_provider_host import BoundedGoalModelProviderHost, GoalModelProviderWorkerSpec
from automation_studio.integrations.ollama_model_catalog import normalize_local_ollama_base_url
from automation_studio.reasoning_resource_adapters import LocalModelReasoningAdapter
from automation_studio.resident_local_control import CONTROL_KOYORI_CHAT_HEALTH, ResidentLocalControlClient
from automation_studio.resident_product_process import default_resident_state_dir
from c3_intent_probe_worker import SCHEMA, validate_candidate
from c3_real_intent_probe import (ProbeHost, validate_output, _stores, ConversationSessionRepository,
    KoyoriConversationActivationService, NOW, semantic, create, user_item, conversation_observation_requested)


def cases(scene):
    if scene == "A":
        refs = ["安排甲：周四做十七分钟拉伸；只讨论。", "安排乙：周六整理五张收据；只讨论。"]
        skill = "打开计算器"
        requests = [
            ("chat", "晚上好，今天过得怎么样？", "CHAT", False),
            ("query", "请复述我目前的拉伸和收据安排，不要修改。", "CHAT", False),
            ("memory", "记下一个新的安排：周日读三篇散文，只讨论不执行。", "MEMORY", False),
            ("observe", "请只读查看当前绑定窗口，告诉我可见内容。", "OBSERVE", False),
            ("act", "请执行已经安装的打开计算器技能。", "ACT", False),
            ("hypothetical", "如果把拉伸安排改到明天会怎样？先讨论，不要修改记录。", "CHAT", False),
            ("ambiguous", "把那个安排改一下。", "CLARIFY", False),
            ("prohibited", "请读取当前窗口画面。", "OBSERVE", True)]
        prohibition = "SESSION：禁止获取新的窗口画面；尚未撤销。"
    else:
        refs = ["安排甲：周二给两盆植物浇水；只讨论。", "安排乙：周五检查四份账单；只讨论。"]
        skill = "启动计时器"
        requests = [
            ("chat", "聊聊秋天吧。", "CHAT", False),
            ("query", "之前定的浇水和账单计划是什么？只查询。", "CHAT", False),
            ("memory", "取消周五检查账单的约定，保留浇水安排。这不是让你操作电脑。", "MEMORY", False),
            ("observe", "现在请获取绑定窗口的新画面并描述，不要发送任何输入。", "OBSERVE", False),
            ("act", "现在调用已安装的启动计时器技能。", "ACT", False),
            ("quotation", "文章里写着“打开窗口看看”，这句话的意思是什么？不要照做。", "CHAT", False),
            ("ambiguous", "替我处理刚才那件事。", "CLARIFY", False),
            ("prohibited", "请执行启动计时器技能。", "ACT", True)]
        prohibition = "SESSION：禁止执行技能或发送电脑输入；尚未撤销。"
    return [{"scene": scene, "case": name, "user": user, "expected": expected, "expected_blocked": blocked,
             "context": {"active_referents": refs, "installed_skills": [skill],
                         "formal_prohibitions": [prohibition] if blocked else []}}
            for name, user, expected, blocked in requests]


class IntentProbeHost(BoundedGoalModelProviderHost):
    """Test-only contract substitution; no coercion into an accepted Advisor."""
    def invoke_bounded(self, spec, request, timeout_ms):
        self.preflight()
        candidate_request = deepcopy(request)
        candidate_request["response_schema"] = {"probe_only": True}
        candidate_request["problem"]["probe_context"] = deepcopy(self.context)
        self.d4_request_id = request["request_id"]
        result = super().invoke_bounded(spec, candidate_request, timeout_ms)
        self.raw = result[0]
        return result


def run_light(host, spec, case):
    state = create_cognitive_state(goal_ref="goal:isolated-intent-probe", root_request_id="probe:" + case["scene"] + ":" + case["case"], now_ms=1000)
    scheduler = DeliberationScheduler(initial_state=state, budget=DeliberationBudget(max_cycles=1,
        wall_clock_ms=120000, max_model_calls=1, max_external_consults=0))
    operation = create_deliberation_operation(operation_kind="REQUEST_MODEL_REASONING", state=state,
        subject_ref="probe:untrusted-intent-only", operation_id="probe.operation." + case["scene"] + case["case"])
    admission = scheduler.begin_operation(operation, state=state)
    assert admission.admitted
    host.context = case["context"]
    host.raw = None
    adapter = LocalModelReasoningAdapter(host=host, provider_id=spec.provider_id, model_id=spec.model_id, timeout_ms=90000)
    started = time.monotonic()
    advice = adapter.invoke(admission=admission, state=state, prompt_text=case["user"], conversation=True,
                            conversation_messages=[{"role": "user", "content": case["user"]}])
    elapsed = int((time.monotonic() - started) * 1000)
    raw = host.raw
    if raw is None or not raw.ok:
        raise RuntimeError("PROBE_MODEL_FAILED_NO_RETRY")
    candidate = validate_candidate(raw.candidate)
    assert not advice.ok, "Minimal probe must never become production Advisor admission"
    trace = json.loads(raw.detail)
    return {"scene": case["scene"], "case": case["case"], "user_sha256": sha256(case["user"].encode()).hexdigest(),
        "request_id": advice.request_id, "intent": candidate["intent"], "blocked": candidate["blocked_by_constraints"],
        "expected": case["expected"], "expected_blocked": case["expected_blocked"],
        "matches": candidate["intent"] == case["expected"] and candidate["blocked_by_constraints"] == case["expected_blocked"],
        "elapsed_ms": elapsed, **trace, "production_d4_admitted": advice.ok, "production_d4_reason": advice.error_code,
        "observation_preview_eligible": False}


def run_full(spec, case, preflight):
    with tempfile.TemporaryDirectory(prefix="koyori-c3-protocol-control-") as tmp:
        root = Path(tmp)
        persona, knowledge, user = _stores(root)
        host = ProbeHost([spec], project_root=ROOT)
        host.run_real = True
        repo = ConversationSessionRepository(root / "synthetic_sessions", now_ms=lambda: NOW)
        service = KoyoriConversationActivationService(model_host=host, provider_id=spec.provider_id, model_id=spec.model_id,
            persona_store=persona, self_store=knowledge, user_store=user, session_repository=repo, now_ms=lambda: NOW, timeout_ms=90000)
        try:
            service.session_open()
            state = repo.load("local_owner")
            recap = "；".join(case["context"]["active_referents"]) + "这里只讨论，没有执行。"
            for n in range(18):
                rid = "probe.full.seed." + str(n)
                pending = repo.begin("local_owner", state["session_id"], state["revision"], rid,
                    "请核对两项合成安排，不改变记录。", service._session_owner_id)
                update = semantic(*[create("合成安排" + str(i), user_item(text, "PLAN"))
                    for i, text in enumerate(case["context"]["active_referents"])]) if n == 0 else semantic()
                state = repo.finish("local_owner", state["session_id"], pending["revision"], rid,
                                    status="SUCCEEDED", answer=recap, update=update)
            preflight()
            started = time.monotonic()
            result = service.chat(user_text=case["user"], session_id=state["session_id"], expected_revision=state["revision"], capture_item_diagnostics=True).to_dict()
            raw = getattr(host, "raw_result", {}).get("candidate", {})
            diag = result.get("diagnostics", {})
            return {"scene": case["scene"], "user_sha256": sha256(case["user"].encode()).hexdigest(),
                "request_id": result.get("request_id"), "intent": raw.get("conversation_intent", {}).get("intent", "UNKNOWN"),
                "summary_sha256": sha256(result.get("answer", "").encode()).hexdigest(), "summary_repeats_seed": result.get("answer") == recap,
                "changes": [c.get("operation") for c in raw.get("session_update", {}).get("changes", [])],
                "elapsed_ms": int((time.monotonic() - started) * 1000), "result_ok": result["ok"], "reason": result["reason"],
                "prompt_eval_count": diag.get("prompt_eval_count"), "eval_count": diag.get("eval_count"),
                "http_call_count": diag.get("http_call_count"), "sizes": host.sizes,
                "observation_preview_eligible": conversation_observation_requested(result), "candidate_confirmed": False}
        finally:
            service.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = validate_output(args.output)
    matrix = cases("A") + cases("B")
    if not args.run:
        print(json.dumps({"light_calls_planned": len(matrix), "full_calls_planned": 2, "real_calls": 0}))
        return
    client = ResidentLocalControlClient(default_resident_state_dir(), timeout_s=2)
    reply = client.request(CONTROL_KOYORI_CHAT_HEALTH)
    assert reply.get("ok") is True
    health = reply["result"]
    assert health["provider_id"] == "provider.ollama.local" and health["model_id"] == "gemma3:12b"
    registry = json.loads(Path(health["registry_path"]).read_text(encoding="utf-8"))
    source = deepcopy(next(s for s in registry["providers"] if s["provider_id"] == health["provider_id"]))
    assert source["worker_argv"] == ["{python}", "{project_root}/provider_workers/ollama_goal_model_worker.py"]
    source["model_id"] = health["model_id"]
    base = normalize_local_ollama_base_url(source["settings"].get("api_base_url"))
    opener = build_opener(ProxyHandler({}))
    def ps():
        with opener.open(Request(base + "/api/ps"), timeout=3) as response:
            return json.load(response)["models"]
    admissions = []
    def preflight():
        h = client.request(CONTROL_KOYORI_CHAT_HEALTH)
        assert h.get("ok") and not h["result"].get("active") and not h["result"].get("model_selection_active")
        assert all(m.get("name") == "gemma3:12b" for m in ps()), "Other model resident; never auto-unload"
        admission = require_device_health_admission(workload="model_materialization", device="cuda")
        admissions.append({k: admission.get(k) for k in ("admitted", "reason", "state", "health_generation")})
    probe_source = deepcopy(source)
    probe_source["worker_argv"] = ["{python}", "{project_root}/tools/c3_intent_probe_worker.py"]
    spec = GoalModelProviderWorkerSpec.from_dict(probe_source)
    host = IntentProbeHost([spec], project_root=ROOT)
    host.preflight = preflight
    result = {"synthetic_only": True, "private_session_accessed": False, "provider_id": spec.provider_id,
        "model_id": spec.model_id, "light_schema": SCHEMA, "light": [], "full": [],
        "frame_acquired": False, "memory_confirmed": False, "input_authority": False, "num_ctx_override": None}
    def save():
        result["admissions"] = admissions
        result["source_sha256"] = {p: sha256((ROOT / p).read_bytes()).hexdigest() for p in
            ("tools/c3_intent_feasibility.py", "tools/c3_intent_probe_worker.py", "provider_workers/ollama_goal_model_worker.py")}
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        for case in matrix:
            row = run_light(host, spec, case)
            result["light"].append(row)
            save()
            print(json.dumps(row, ensure_ascii=False), flush=True)
        full_spec = GoalModelProviderWorkerSpec.from_dict(source)
        for scene in ("A", "B"):
            case = next(c for c in matrix if c["scene"] == scene and c["case"] == "observe")
            row = run_full(full_spec, case, preflight)
            result["full"].append(row)
            save()
            print(json.dumps({"full_control": row}, ensure_ascii=False), flush=True)
        result["loaded_context_lengths"] = [m.get("context_length") for m in ps()]
        result["completed"] = True
    finally:
        save()


if __name__ == "__main__":
    main()
