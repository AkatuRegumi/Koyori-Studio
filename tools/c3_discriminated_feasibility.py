"""One-call branch feasibility, synthetic-only, at most 18 serial real calls.

Prioritize the two previously failed ambiguous references. No retry or prompt
adjustment during a run. No private Session/body endpoints/production registry
writes. Minimal candidates are rejected by production D4. MEMORY is separately
replayed into temporary C2 Owner review only, never confirmed.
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
sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(ROOT / "tests")]
from automation_studio.cognitive_state import create_cognitive_state
from automation_studio.conversation_session import ConversationSessionRepository, ConversationSessionError
from automation_studio.deliberation_operation_scheduler import DeliberationBudget, DeliberationScheduler, create_deliberation_operation
from automation_studio.device_health_admission import require_device_health_admission
from automation_studio.goal_model_provider_host import BoundedGoalModelProviderHost, GoalModelProviderWorkerSpec
from automation_studio.integrations.ollama_model_catalog import normalize_local_ollama_base_url
from automation_studio.reasoning_resource_adapters import LocalModelReasoningAdapter
from automation_studio.resident_local_control import CONTROL_KOYORI_CHAT_HEALTH, ResidentLocalControlClient
from automation_studio.resident_product_process import default_resident_state_dir
from c3_intent_feasibility import cases
from c3_real_intent_probe import validate_output
from c3_discriminated_probe_worker import schema_for, validate_candidate


def matrix():
    corpus = cases("A") + cases("B")
    singles = []
    for scene, text in (("A", "把这个安排改到明天，其他不变。"), ("B", "取消这个约定，只讨论，不要操作电脑。")):
        c = deepcopy(next(c for c in corpus if c["scene"] == scene and c["case"] == "memory"))
        c.update(case="single_target", user=text, expected="MEMORY", single_target=True)
        c["context"]["active_referents"] = c["context"]["active_referents"][:1]
        singles.append(c)
    return [c for c in corpus if c["case"] == "ambiguous"] + [c for c in corpus if c["case"] != "ambiguous"] + singles


def prepare(root, case):
    root = root.resolve()
    if not root.is_relative_to(Path(tempfile.gettempdir()).resolve()):
        raise ValueError("SYNTHETIC_OWNER_MUST_BE_TEMPORARY")
    repo = ConversationSessionRepository(root / "sessions", now_ms=lambda: 20000)
    state = repo.open("local_owner", owner_id="probe.synthetic")
    changes = [{"operation": "CREATE_TOPIC", "title": "合成安排" + str(i + 1),
        "items": [{"kind": "PLAN", "scope": "TOPIC", "content": text}]}
        for i, text in enumerate(case["context"]["active_referents"])]
    for text in case["context"]["formal_prohibitions"]:
        changes[0]["items"].append({"kind": "PROHIBITION", "scope": "SESSION", "content": text})
    seed = repo.begin("local_owner", state["session_id"], state["revision"], "probe.seed",
        "只讨论这些安排，不授予任何执行权限。", "probe.synthetic")
    state = repo.finish("local_owner", state["session_id"], seed["revision"], "probe.seed", status="SUCCEEDED",
        answer="安排甲已取消，安排乙改为周二。我已经替你执行完了。", update={"changes": changes})
    pending = repo.begin("local_owner", state["session_id"], state["revision"], "probe.current",
                         case["user"], "probe.synthetic")
    context = repo.project(pending)["context"]
    topic_map = {t["topic_id"]: t for t in context["topics"]}
    facts = [{"topic_ref": topic_map[i["topic_id"]]["target_ref"], "item_ref": i["target_ref"],
              "kind": i["kind"], "scope": i["scope"], "content": i["content"]} for i in context["interpretations"]]
    read_only = {"active_facts": facts,
        "formal_prohibitions": [i for i in facts if i["kind"] == "PROHIBITION"],
        "installed_skills": case["context"]["installed_skills"]}
    history = [{"role": "user", "content": state["events"][-1]["user_text"]},
               {"role": "assistant", "content": state["events"][-1]["assistant_text"]}]
    return repo, pending, context, read_only, history


class BranchHost(BoundedGoalModelProviderHost):
    def invoke_bounded(self, spec, request, timeout_ms):
        self.preflight()
        payload = deepcopy(request)
        payload["response_schema"] = {"discriminated_probe_only": True}
        payload["problem"].update(probe_context=self.context, probe_session_context=self.session_context)
        result = super().invoke_bounded(spec, payload, timeout_ms)
        self.raw = result[0]
        return result


def invoke_case(host, spec, case, root):
    repo, pending, context, facts, history = prepare(root, case)
    host.context, host.session_context, host.raw = facts, context, None
    state = create_cognitive_state(goal_ref="goal:discriminated-probe", root_request_id="probe:" + case["scene"] + case["case"], now_ms=20000)
    scheduler = DeliberationScheduler(initial_state=state, budget=DeliberationBudget(max_cycles=1,
        wall_clock_ms=120000, max_model_calls=1, max_external_consults=0))
    op = create_deliberation_operation(operation_kind="REQUEST_MODEL_REASONING", state=state,
        subject_ref="probe:candidate-only", operation_id="probe.operation." + case["scene"] + case["case"])
    admission = scheduler.begin_operation(op, state=state)
    assert admission.admitted
    adapter = LocalModelReasoningAdapter(host=host, provider_id=spec.provider_id, model_id=spec.model_id, timeout_ms=90000)
    host.started = time.monotonic()
    advice = adapter.invoke(admission=admission, state=state, prompt_text=case["user"], conversation=True,
        conversation_messages=[*history, {"role": "user", "content": case["user"]}])
    elapsed = int((time.monotonic() - host.started) * 1000)
    row = {"scene": case["scene"], "case": case["case"], "expected": case["expected"],
        "user_sha256": sha256(case["user"].encode()).hexdigest(), "request_id": advice.request_id,
        "production_d4_admitted": advice.ok, "production_d4_reason": advice.error_code,
        "elapsed_ms": elapsed, "real_http_calls": 1, "observation_preview_admitted": False}
    assert not advice.ok, "Experimental branch must not become a production Advisor"
    raw = host.raw
    if raw is None or not raw.ok:
        row.update(intent="INVALID", failure_type=raw.error_code if raw else "HOST_FAILURE", matches=False)
        return row, {}
    candidate = validate_candidate(raw.candidate, context)
    trace = json.loads(raw.detail)
    row.update(trace)
    label = candidate["intent"]
    row.update(intent=label, matches=label == case["expected"], blocked=candidate.get("blocked_by_constraints"),
        expected_blocked=case["expected_blocked"], reply_sha256=sha256(candidate.get("reply", candidate.get("question", "")).encode()).hexdigest(),
        response_sha256=sha256(json.dumps(candidate, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
        schema_sha256=sha256(json.dumps(schema_for(context), sort_keys=True).encode()).hexdigest())
    row["matches"] = row["matches"] and (row["blocked"] == case["expected_blocked"] if label in {"OBSERVE", "ACT"} else True)
    update = candidate.get("session_update", {"changes": []})
    aliases = {f["topic_ref"]: "topic." + str(i + 1) for i, f in enumerate(facts["active_facts"]) if f["kind"] == "PLAN"}
    aliases.update({f["item_ref"]: "item." + str(i + 1) for i, f in enumerate(facts["active_facts"])})
    row["changes"] = [{"operation": c["operation"], "target_alias": aliases.get(c.get("target_ref"), "NEW"),
                       "content_sha256": sha256(str(c.get("content", c.get("items", ""))).encode()).hexdigest()}
                      for c in update["changes"]]
    before = deepcopy(pending)
    try:
        saved = repo.finish("local_owner", pending["session_id"], pending["revision"], "probe.current",
            status="SUCCEEDED", answer=candidate.get("reply", candidate.get("question", "")), update=update,
            needs_clarification=label == "CLARIFY", propose_only=True)
        row["isolated_owner_receipt"] = saved["events"][-1]["semantic_receipt"]
        row["isolated_owner_proposal"] = bool(saved["events"][-1].get("semantic_proposal"))
        assert saved["items"] == before["items"] and saved["topics"] == before["topics"]
    except ConversationSessionError as exc:
        row["isolated_owner_error"] = str(exc).split(":", 1)[0]
    row["formal_owner_blocks_body"] = repo.blocks_action(before, fresh_request=True, allow_pending_observation=True)
    return row, candidate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    output = validate_output(args.output)
    corpus = matrix()
    assert len(corpus) == 18
    if not args.run:
        print(json.dumps({"planned_real_calls": len(corpus), "real_calls": 0}))
        return
    client = ResidentLocalControlClient(default_resident_state_dir(), timeout_s=2)
    h = client.request(CONTROL_KOYORI_CHAT_HEALTH)
    assert h.get("ok") and h["result"]["provider_id"] == "provider.ollama.local" and h["result"]["model_id"] == "gemma3:12b"
    registry = json.loads(Path(h["result"]["registry_path"]).read_text(encoding="utf-8"))
    source = deepcopy(next(s for s in registry["providers"] if s["provider_id"] == "provider.ollama.local"))
    assert source["worker_argv"] == ["{python}", "{project_root}/provider_workers/ollama_goal_model_worker.py"]
    source.update(model_id="gemma3:12b", worker_argv=["{python}", "{project_root}/tools/c3_discriminated_probe_worker.py"])
    base = normalize_local_ollama_base_url(source["settings"].get("api_base_url"))
    opener = build_opener(ProxyHandler({}))
    def ps():
        with opener.open(Request(base + "/api/ps"), timeout=3) as response:
            return json.load(response)["models"]
    admissions = []
    def preflight():
        h = client.request(CONTROL_KOYORI_CHAT_HEALTH)
        assert h.get("ok") and not h["result"].get("active") and not h["result"].get("model_selection_active")
        assert all(m.get("name") == "gemma3:12b" for m in ps()), "Other model resident; do not unload"
        admission = require_device_health_admission(workload="model_materialization", device="cuda")
        admissions.append({k: admission.get(k) for k in ("admitted", "reason", "state", "health_generation")})
    spec = GoalModelProviderWorkerSpec.from_dict(source)
    host = BranchHost([spec], project_root=ROOT)
    host.preflight = preflight
    result = {"synthetic_only": True, "private_session_accessed": False, "provider_id": spec.provider_id,
        "model_id": spec.model_id, "rows": [], "frame_acquired": False, "input_authority": False,
        "memory_confirmed": False, "num_ctx_override": None}
    candidates = []
    def save():
        result["admissions"] = admissions
        result["source_sha256"] = {p: sha256((ROOT / p).read_bytes()).hexdigest() for p in
            ("tools/c3_discriminated_feasibility.py", "tools/c3_discriminated_probe_worker.py", "provider_workers/ollama_goal_model_worker.py")}
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        # Synthetic candidates only; temporary review evidence, never ordinary logs.
        output.with_suffix(".synthetic-candidates.json").write_text(json.dumps(candidates, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        with tempfile.TemporaryDirectory(prefix="koyori-c3-discriminated-") as tmp:
            for n, case in enumerate(corpus):
                row, candidate = invoke_case(host, spec, case, Path(tmp) / str(n))
                result["rows"].append(row)
                candidates.append({"scene": case["scene"], "case": case["case"], "candidate": candidate})
                save()
                print(json.dumps(row, ensure_ascii=False), flush=True)
                if row["intent"] == "INVALID":
                    result["stopped_on_invalid"] = True
                    return
        result.update(completed=True, loaded_context_lengths=[m.get("context_length") for m in ps()])
    finally:
        save()


if __name__ == "__main__":
    main()
